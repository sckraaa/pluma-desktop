/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_session.h"

#include "api/api_common.h"
#include "apiwrap.h"
#include "base/random.h"
#include "base/unixtime.h"
#include "core/application.h"
#include "core/core_settings.h"
#include "data/data_document.h"
#include "data/data_session.h"
#include "main/main_app_config.h"
#include "main/main_session.h"
#include "pluma_music/pluma_music_downloads.h"
#include "pluma_music/pluma_music_listening.h"
#include "pluma_music/pluma_music_page.h"
#include "pluma_music/pluma_music_place.h"
#include "pluma_music/pluma_music_player.h"
#include "pluma_music/pluma_music_transfers.h"
#include "storage/file_upload.h"
#include "storage/localimageloader.h"

namespace PlumaMusic {
namespace {

constexpr auto kRadioLimit = 30;
constexpr auto kPlaylistPage = 100;

[[nodiscard]] MTPPlumaMusicFilter ToTL(Filter filter) {
	switch (filter) {
	case Filter::All: return MTP_plumaMusicFilterAll();
	case Filter::Tracks: return MTP_plumaMusicFilterTracks();
	case Filter::Albums: return MTP_plumaMusicFilterAlbums();
	case Filter::Artists: return MTP_plumaMusicFilterArtists();
	case Filter::Playlists: return MTP_plumaMusicFilterPlaylists();
	}
	Unexpected("Filter value in ToTL.");
}

[[nodiscard]] MTPPlumaMusicChart ToTL(Chart chart) {
	switch (chart) {
	case Chart::Cis: return MTP_plumaMusicChartCis();
	case Chart::World: return MTP_plumaMusicChartWorld();
	case Chart::Pluma: return MTP_plumaMusicChartPluma();
	}
	Unexpected("Chart value in ToTL.");
}

[[nodiscard]] MTPInputPlumaMusicPlaylist ToTL(const Playlist &playlist) {
	return MTP_inputPlumaMusicPlaylist(
		MTP_long(playlist.id),
		MTP_long(playlist.accessHash));
}

[[nodiscard]] MTPVector<MTPlong> ToTL(const std::vector<TrackId> &ids) {
	auto result = QVector<MTPlong>();
	result.reserve(ids.size());
	for (const auto id : ids) {
		result.push_back(MTP_long(id));
	}
	return MTP_vector<MTPlong>(std::move(result));
}

[[nodiscard]] base::flat_set<int64> ToSet(const MTPVector<MTPlong> &ids) {
	auto result = std::vector<int64>();
	result.reserve(ids.v.size());
	for (const auto &id : ids.v) {
		result.push_back(int64(id.v));
	}
	return base::flat_set<int64>(result.begin(), result.end());
}

[[nodiscard]] std::vector<QString> ToList(const MTPVector<MTPstring> &list) {
	auto result = std::vector<QString>();
	result.reserve(list.v.size());
	for (const auto &entry : list.v) {
		result.push_back(qs(entry));
	}
	return result;
}

[[nodiscard]] std::string AvailableKey(not_null<Main::Session*> session) {
	return "pluma-music-available-" + std::to_string(session->uniqueId());
}

[[nodiscard]] auto FailHandler(Fn<void(Error)> fail) {
	return [=](const MTP::Error &error) {
		if (fail) {
			fail(ParseError(error.type()));
		}
	};
}

} // namespace

Music::Music(not_null<Main::Session*> session)
: _session(session)
, _api(&session->mtp())
, _sectionState(std::make_unique<SectionState>())
, _downloads(std::make_unique<Downloads>(this))
, _listening(std::make_unique<Listening>(this))
, _place(std::make_unique<PlaceStore>(this))
, _transfers(std::make_unique<Transfers>(this))
, _player(std::make_unique<Player>(this)) {
	trackAvailable();
}

Music::~Music() = default;

void Music::trackAvailable() {
	const auto key = AvailableKey(_session);
	const auto config = &_session->appConfig();
	const auto said = [=] {
		const auto name = u"pluma_music"_q;
		return config->get<bool>(name, false)
			|| (config->get<QString>(name, QString()) == u"enabled"_q);
	};
	_available = said() || Core::App().settings().readPref<bool>(key);
	config->received() | rpl::on_next([=] {
		const auto now = said();
		if (_available != now) {
			_available = now;
			Core::App().settings().writePref<bool>(key, now);
			Core::App().saveSettingsDelayed();
		}
	}, _lifetime);
}

bool Music::available() const {
	return _available;
}

Main::Session &Music::session() const {
	return *_session;
}

Player &Music::player() const {
	return *_player;
}

Downloads &Music::downloads() const {
	return *_downloads;
}

Listening &Music::listening() const {
	return *_listening;
}

PlaceStore &Music::place() const {
	return *_place;
}

Transfers &Music::transfers() const {
	return *_transfers;
}

SectionState &Music::sectionState() const {
	return *_sectionState;
}

void Music::clear() {
	_player->clear();
}

const std::optional<std::vector<HomeSection>> &Music::home() const {
	return _home;
}

auto Music::requestHome(Done<bool> done, Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetHome(
		MTP_long(_homeHash)
	)).done([=](const MTPplumaMusic_Home &result) {
		result.match([&](const MTPDplumaMusic_home &data) {
			auto list = std::vector<HomeSection>();
			list.reserve(data.vsections().v.size());
			for (const auto &section : data.vsections().v) {
				list.push_back(ParseHomeSection(&_session->data(), section));
			}
			_home = std::move(list);
			_homeHash = data.vhash().v;
			done(true);
		}, [&](const MTPDplumaMusic_homeNotModified &) {
			done(false);
		});
	}).fail(FailHandler(std::move(fail))).send();
}

auto Music::requestItems(
		const Query &query,
		const QString &offset,
		int limit,
		Done<Items> done,
		Fail fail) -> RequestId {
	const auto apply = [=](const MTPplumaMusic_Items &result) {
		result.match([&](const MTPDplumaMusic_items &data) {
			auto items = ParseItems(&_session->data(), data);
			for (const auto &playlist : items.playlists) {
				if (v::is<LibraryQuery>(query)) {
					_savedPlaylists[playlist.id] = true;
				}
			}
			done(std::move(items));
		}, [&](const MTPDplumaMusic_itemsNotModified &) {
			// No hash was sent, so there is nothing it could be equal to.
			done(Items());
		});
	};
	return v::match(query, [&](const SearchQuery &data) {
		return _api.request(MTPplumaMusic_Search(
			MTP_string(data.text),
			ToTL(data.filter),
			MTP_string(offset),
			MTP_int(limit)
		)).done(apply).fail(FailHandler(std::move(fail))).send();
	}, [&](const ChartQuery &data) {
		return _api.request(MTPplumaMusic_GetChart(
			ToTL(data.chart),
			MTP_string(offset),
			MTP_int(limit),
			MTP_long(0)
		)).done(apply).fail(FailHandler(std::move(fail))).send();
	}, [&](const LibraryQuery &data) {
		return _api.request(MTPplumaMusic_GetLibrary(
			ToTL(data.filter),
			MTP_string(offset),
			MTP_int(limit),
			MTP_long(0)
		)).done(apply).fail(FailHandler(std::move(fail))).send();
	}, [&](const HistoryQuery &) {
		return _api.request(MTPplumaMusic_GetHistory(
			MTP_string(offset),
			MTP_int(limit)
		)).done(apply).fail(FailHandler(std::move(fail))).send();
	}, [&](const PlaylistQuery &data) {
		// Its pages are by number: here the offset is what was got already.
		const auto from = offset.toInt();
		return _api.request(MTPplumaMusic_GetPlaylist(
			ToTL(data.playlist),
			MTP_int(from),
			MTP_int(limit),
			MTP_long(0)
		)).done([=](const MTPplumaMusic_PlaylistFull &result) {
			auto items = Items();
			result.match([&](const MTPDplumaMusic_playlistFull &data) {
				items.count = data.vcount().v;
				items.tracks = ParseTracks(
					&_session->data(),
					data.vtracks());
				const auto till = from + int(items.tracks.size());
				if (!items.tracks.empty() && till < items.count) {
					items.nextOffset = QString::number(till);
				}
			}, [](const MTPDplumaMusic_playlistFullNotModified &) {
			});
			done(std::move(items));
		}).fail(FailHandler(std::move(fail))).send();
	});
}

auto Music::requestHints(
		const QString &text,
		Done<Items> done) -> RequestId {
	return _api.request(MTPplumaMusic_GetHints(
		MTP_string(text)
	)).done([=](const MTPplumaMusic_Items &result) {
		result.match([&](const MTPDplumaMusic_items &data) {
			done(ParseItems(&_session->data(), data));
		}, [&](const MTPDplumaMusic_itemsNotModified &) {
			done(Items());
		});
	}).fail([=] {
		// The search itself says what is wrong; it goes without them.
		done(Items());
	}).send();
}

auto Music::requestAlbum(
		AlbumId id,
		Done<AlbumFull> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetAlbum(
		MTP_long(id)
	)).done([=](const MTPplumaMusic_AlbumFull &result) {
		const auto &data = result.data();
		done({
			.album = ParseAlbum(&_session->data(), data.valbum()),
			.tracks = ParseTracks(&_session->data(), data.vtracks()),
		});
	}).fail(FailHandler(std::move(fail))).send();
}

auto Music::requestArtist(
		ArtistId id,
		Done<ArtistFull> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetArtist(
		MTP_long(id)
	)).done([=](const MTPplumaMusic_ArtistFull &result) {
		const auto &data = result.data();
		auto albums = std::vector<Album>();
		for (const auto &album : data.valbums().v) {
			albums.push_back(ParseAlbum(&_session->data(), album));
		}
		done({
			.artist = ParseArtist(&_session->data(), data.vartist()),
			.topTracks = ParseTracks(&_session->data(), data.vtop_tracks()),
			.albums = std::move(albums),
		});
	}).fail(FailHandler(std::move(fail))).send();
}

auto Music::requestPlaylist(
		const Playlist &playlist,
		Done<PlaylistFull> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetPlaylist(
		ToTL(playlist),
		MTP_int(0),
		MTP_int(kPlaylistPage),
		MTP_long(0)
	)).done([=](const MTPplumaMusic_PlaylistFull &result) {
		result.match([&](const MTPDplumaMusic_playlistFull &data) {
			_session->data().processUsers(data.vusers());
			done({
				.playlist = ParsePlaylist(
					&_session->data(),
					data.vplaylist()),
				.count = data.vcount().v,
				.tracks = ParseTracks(&_session->data(), data.vtracks()),
			});
		}, [&](const MTPDplumaMusic_playlistFullNotModified &) {
			// No hash was sent, so there is nothing it could be equal to.
			done({ .playlist = playlist });
		});
	}).fail(FailHandler(std::move(fail))).send();
}

TrackId Music::ArtistRadio(ArtistId id) {
	return -id;
}

auto Music::requestRadio(
		TrackId seed,
		Done<std::vector<Track>> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetRadio(
		MTP_long(seed),
		MTP_int(kRadioLimit)
	)).done([=](const MTPplumaMusic_Items &result) {
		result.match([&](const MTPDplumaMusic_items &data) {
			done(ParseTracks(&_session->data(), data.vtracks()));
		}, [&](const MTPDplumaMusic_itemsNotModified &) {
			done({});
		});
	}).fail(FailHandler(std::move(fail))).send();
}

auto Music::requestTrackFile(
		TrackId id,
		Done<Track, not_null<DocumentData*>> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetTrackFile(
		MTP_long(id),
		MTP_plumaMusicQualityHigh()
	)).done([=](const MTPplumaMusic_TrackFile &result) {
		const auto &data = result.data();
		const auto document = _session->data().processDocument(
			data.vdocument());
		if (document->isNull() || !document->isAudioFile()) {
			if (fail) {
				fail(Error::Failed);
			}
			return;
		}
		done(ParseTrack(&_session->data(), data.vtrack()), document);
	}).fail(FailHandler(std::move(fail))).send();
}

auto Music::requestTrackClip(
		TrackId id,
		Done<not_null<DocumentData*>> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetTrackClip(
		MTP_long(id)
	)).done([=](const MTPDocument &result) {
		const auto document = _session->data().processDocument(result);
		if (document->isNull() || !document->isVideoFile()) {
			if (fail) {
				fail(Error::Failed);
			}
			return;
		}
		done(document);
	}).fail(FailHandler(std::move(fail))).send();
}

auto Music::requestTracks(
		const std::vector<TrackId> &ids,
		Done<std::vector<Track>> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetTracks(
		ToTL(ids)
	)).done([=](const MTPVector<MTPPlumaMusicTrack> &result) {
		done(ParseTracks(&_session->data(), result));
	}).fail(FailHandler(std::move(fail))).send();
}

auto Music::requestLyrics(
		TrackId id,
		Done<Lyrics> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetLyrics(
		MTP_long(id)
	)).done([=](const MTPplumaMusic_Lyrics &result) {
		const auto &data = result.data();
		auto lyrics = Lyrics{ .synced = data.is_synced() };
		lyrics.lines.reserve(data.vlines().v.size());
		for (const auto &line : data.vlines().v) {
			const auto &fields = line.data();
			const auto time = fields.vtime_ms();
			lyrics.lines.push_back({
				.time = time ? crl::time(time->v) : crl::time(-1),
				.text = qs(fields.vtext()),
			});
		}
		done(std::move(lyrics));
	}).fail(FailHandler(std::move(fail))).send();
}

void Music::reportPlayback(
		PlaybackReport::Said said,
		int position,
		Fn<void(crl::time wait)> limited) {
	using State = PlaybackReport::State;
	// A late report is wrong: it is not repeated by the network layer, the
	// player says anew what is true by then.
	_api.request(MTPplumaMusic_ReportPlayback(
		MTP_long(said.id),
		MTP_int(position),
		((said.state == State::Playing)
			? MTP_plumaMusicPlaybackPlaying()
			: (said.state == State::Paused)
			? MTP_plumaMusicPlaybackPaused()
			: MTP_plumaMusicPlaybackStopped())
	)).fail([=](const MTP::Error &error) {
		const auto prefix = u"FLOOD_WAIT_"_q;
		if (error.type().startsWith(prefix)) {
			const auto seconds = error.type().mid(prefix.size()).toInt();
			limited(std::max(seconds, 1) * crl::time(1000));
		} else {
			LOG(("Music Error: reportPlayback failed: %1").arg(error.type()));
		}
	}).handleFloodErrors().send();
}

void Music::cancel(RequestId id) {
	if (id) {
		_api.request(id).cancel();
	}
}

auto Music::requestPlace(Done<Place> done, Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetPlayer(
	)).done([=](const MTPplumaMusic_Player &result) {
		done(ParsePlace(&_session->data(), result));
	}).fail(FailHandler(std::move(fail))).send();
}

void Music::savePlace(
		const std::vector<TrackId> &queue,
		int index,
		int position) {
	// A failure is made good by the next change; the computer has the place.
	_api.request(MTPplumaMusic_SavePlayer(
		ToTL(queue),
		MTP_int(index),
		MTP_int(position)
	)).send();
}

void Music::upload(
		const QString &name,
		const QString &mime,
		const QByteArray &bytes,
		Fn<void(const MTPInputFile &)> done,
		Fail fail) {
	auto &uploader = _session->uploader();
	if (!std::exchange(_uploadsWatched, true)) {
		// The uploader is not there yet when the section is made.
		uploader.documentReady(
		) | rpl::on_next([=](const Storage::UploadedMedia &data) {
			if (const auto upload = _uploads.take(data.fullId)) {
				upload->done(data.info.file);
			}
		}, _lifetime);
		uploader.documentFailed(
		) | rpl::on_next([=](FullMsgId id) {
			if (const auto upload = _uploads.take(id)) {
				upload->fail(Error::Failed);
			}
		}, _lifetime);
	}
	const auto id = base::RandomValue<DocumentId>();
	const auto file = MakePreparedFile({
		.id = id,
		.type = SendMediaType::File,
	});
	file->filename = name;
	file->filemime = mime;
	file->content = bytes;
	file->filesize = bytes.size();
	file->setFileData(bytes);
	file->document = MTP_document(
		MTP_flags(0),
		MTP_long(id),
		MTP_long(0),
		MTP_bytes(),
		MTP_int(base::unixtime::now()),
		MTP_string(mime),
		MTP_long(bytes.size()),
		MTP_vector<MTPPhotoSize>(),
		MTPVector<MTPVideoSize>(),
		MTP_int(_session->mainDcId()),
		MTP_vector<MTPDocumentAttribute>(
			1,
			MTP_documentAttributeFilename(MTP_string(name))));
	const auto itemId = FullMsgId(
		_session->userPeerId(),
		_session->data().nextLocalMessageId());
	_uploads.emplace(itemId, Upload{ std::move(done), std::move(fail) });
	uploader.upload(itemId, file);
}

auto Music::requestTransfers(
		Done<std::vector<Transfer>> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetTransfers(
	)).done([=](const MTPVector<MTPPlumaMusicTransfer> &result) {
		done(ParseTransfers(&_session->data(), result));
	}).fail(FailHandler(std::move(fail))).send();
}

void Music::startTransfer(
		const QString &link,
		Done<std::vector<Transfer>> done,
		Fail fail) {
	using Flag = MTPplumaMusic_StartTransfer::Flag;
	_api.request(MTPplumaMusic_StartTransfer(
		MTP_flags(Flag::f_link),
		MTP_string(link),
		MTPInputFile()
	)).done([=](const MTPVector<MTPPlumaMusicTransfer> &result) {
		done(ParseTransfers(&_session->data(), result));
	}).fail(FailHandler(std::move(fail))).send();
}

void Music::startTransfer(
		const QString &name,
		const QByteArray &file,
		Done<std::vector<Transfer>> done,
		Fail fail) {
	upload(name, u"application/octet-stream"_q, file, [=](
			const MTPInputFile &file) {
		using Flag = MTPplumaMusic_StartTransfer::Flag;
		_api.request(MTPplumaMusic_StartTransfer(
			MTP_flags(Flag::f_file),
			MTPstring(),
			file
		)).done([=](const MTPVector<MTPPlumaMusicTransfer> &result) {
			done(ParseTransfers(&_session->data(), result));
		}).fail(FailHandler(fail)).send();
	}, fail);
}

auto Music::requestTransferMissing(
		int64 id,
		Done<std::vector<QString>> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetTransferMissing(
		MTP_long(id)
	)).done([=](const MTPVector<MTPstring> &result) {
		done(ToList(result));
	}).fail(FailHandler(std::move(fail))).send();
}

void Music::deleteTransfer(int64 id, Done<> done, Fail fail) {
	_api.request(MTPplumaMusic_DeleteTransfer(
		MTP_long(id)
	)).done([=] {
		done();
	}).fail(FailHandler(std::move(fail))).send();
}

auto Music::requestSignInServices(
		Done<std::vector<QString>> done) -> RequestId {
	return _api.request(MTPplumaMusic_GetSignInServices(
	)).done([=](const MTPVector<MTPstring> &result) {
		done(ToList(result));
	}).fail([=] {
		// The links and the files are there without them.
		done({});
	}).send();
}

auto Music::startSignIn(
		const QString &service,
		Done<SignIn> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_StartSignIn(
		MTP_string(service)
	)).done([=](const MTPPlumaMusicSignIn &result) {
		done(ParseSignIn(result));
	}).fail(FailHandler(std::move(fail))).send();
}

auto Music::finishSignIn(
		const QString &id,
		const QString &ticket,
		Done<SignIn> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_FinishSignIn(
		MTP_string(id),
		MTP_string(ticket)
	)).done([=](const MTPPlumaMusicSignIn &result) {
		done(ParseSignIn(result));
	}).fail(FailHandler(std::move(fail))).send();
}

auto Music::requestSignIn(
		const QString &id,
		Done<SignIn> done,
		Fail fail) -> RequestId {
	return _api.request(MTPplumaMusic_GetSignIn(
		MTP_string(id)
	)).done([=](const MTPPlumaMusicSignIn &result) {
		done(ParseSignIn(result));
	}).fail(FailHandler(std::move(fail))).send();
}

bool Music::saved(Kind kind, int64 id) const {
	if (!_savedRequested) {
		const auto that = const_cast<Music*>(this);
		that->_savedRequested = true;
		that->requestLibraryIds();
	}
	switch (kind) {
	case Kind::Track: return _savedTracks.contains(id);
	case Kind::Album: return _savedAlbums.contains(id);
	case Kind::Artist: return _savedArtists.contains(id);
	case Kind::Playlist: {
		const auto i = _savedPlaylists.find(id);
		return (i != end(_savedPlaylists)) && i->second;
	}
	}
	Unexpected("Kind value in Music::saved.");
}

void Music::requestLibraryIds() {
	if (_savedRequestId) {
		_savedRequestAgain = true;
		return;
	}
	const auto edits = _savedEdits;
	const auto finish = [=] {
		_savedRequestId = 0;
		if (base::take(_savedRequestAgain)) {
			requestLibraryIds();
		}
	};
	_savedRequestId = _api.request(MTPplumaMusic_GetLibraryIds(
		MTP_long(_savedHash)
	)).done([=](const MTPplumaMusic_LibraryIds &result) {
		result.match([&](const MTPDplumaMusic_libraryIds &data) {
			if (edits != _savedEdits) {
				// Counted before a change made meanwhile, which it lacks.
				_savedRequestAgain = true;
				return;
			}
			_savedTracks = ToSet(data.vtracks());
			_savedAlbums = ToSet(data.valbums());
			_savedArtists = ToSet(data.vartists());
			_savedHash = data.vhash().v;
			_savedChanges.fire({});
		}, [](const MTPDplumaMusic_libraryIdsNotModified &) {
		});
		finish();
	}).fail([=](const MTP::Error &error) {
		LOG(("Music Error: getLibraryIds failed: %1").arg(error.type()));
		// Asked again with the next screen.
		_savedRequested = false;
		finish();
	}).send();
}

void Music::applySaved(Kind kind, int64 id, bool saved) {
	const auto apply = [&](base::flat_set<int64> &set) {
		if (saved) {
			set.emplace(id);
		} else {
			set.remove(id);
		}
	};
	switch (kind) {
	case Kind::Track: apply(_savedTracks); break;
	case Kind::Album: apply(_savedAlbums); break;
	case Kind::Artist: apply(_savedArtists); break;
	case Kind::Playlist: _savedPlaylists[id] = saved; break;
	}
	// The hash was of the list before the change.
	_savedHash = 0;
	++_savedEdits;
	_savedChanges.fire({});
}

void Music::setSaved(Kind kind, int64 id, bool saved, Fail fail) {
	Expects(kind != Kind::Playlist);

	sendSaved(kind, id, (kind == Kind::Track)
		? MTP_inputPlumaMusicTrack(MTP_long(id))
		: (kind == Kind::Album)
		? MTP_inputPlumaMusicAlbum(MTP_long(id))
		: MTP_inputPlumaMusicArtist(MTP_long(id)), saved, std::move(fail));
}

void Music::setSaved(const Playlist &playlist, bool saved, Fail fail) {
	sendSaved(
		Kind::Playlist,
		playlist.id,
		MTP_inputPlumaMusicItemPlaylist(ToTL(playlist)),
		saved,
		std::move(fail));
}

void Music::sendSaved(
		Kind kind,
		int64 id,
		const MTPInputPlumaMusicItem &item,
		bool saved,
		Fail fail) {
	// The heart answers at once, and goes back if the server refused.
	applySaved(kind, id, saved);
	using Flag = MTPplumaMusic_SaveToLibrary::Flag;
	_api.request(MTPplumaMusic_SaveToLibrary(
		MTP_flags(saved ? Flag(0) : Flag::f_unsave),
		item
	)).done([=] {
		_libraryChanges.fire({});
	}).fail([=](const MTP::Error &error) {
		applySaved(kind, id, !saved);
		if (fail) {
			fail(ParseError(error.type()));
		}
	}).send();
}

rpl::producer<> Music::savedChanges() const {
	return _savedChanges.events();
}

rpl::producer<> Music::libraryChanges() const {
	return _libraryChanges.events();
}

void Music::applyLibraryUpdate() {
	if (_savedRequested) {
		requestLibraryIds();
	}
	_libraryChanges.fire({});
}

void Music::createPlaylist(
		const QString &title,
		const QString &about,
		const std::vector<TrackId> &tracks,
		Done<Playlist> done,
		Fail fail) {
	using Flag = MTPplumaMusic_CreatePlaylist::Flag;
	_api.request(MTPplumaMusic_CreatePlaylist(
		MTP_flags(about.isEmpty() ? Flag(0) : Flag::f_about),
		MTP_string(title),
		MTP_string(about),
		ToTL(tracks)
	)).done([=](const MTPPlumaMusicPlaylist &result) {
		const auto playlist = ParsePlaylist(&_session->data(), result);
		_savedPlaylists[playlist.id] = true;
		_libraryChanges.fire({});
		done(playlist);
	}).fail(FailHandler(std::move(fail))).send();
}

void Music::editPlaylist(
		const Playlist &playlist,
		const PlaylistEdit &edit,
		Done<Playlist> done,
		Fail fail) {
	using Flag = MTPplumaMusic_EditPlaylist::Flag;
	_api.request(MTPplumaMusic_EditPlaylist(
		MTP_flags((edit.title ? Flag::f_title : Flag(0))
			| (edit.about ? Flag::f_about : Flag(0))
			| (edit.add.empty() ? Flag(0) : Flag::f_add)
			| (edit.remove.empty() ? Flag(0) : Flag::f_remove)
			| (edit.order.empty() ? Flag(0) : Flag::f_order)),
		ToTL(playlist),
		MTP_string(edit.title.value_or(QString())),
		MTP_string(edit.about.value_or(QString())),
		ToTL(edit.add),
		ToTL(edit.remove),
		ToTL(edit.order)
	)).done([=](const MTPPlumaMusicPlaylist &result) {
		const auto playlist = ParsePlaylist(&_session->data(), result);
		_libraryChanges.fire({});
		done(playlist);
	}).fail(FailHandler(std::move(fail))).send();
}

void Music::setPlaylistCover(
		const Playlist &playlist,
		const QByteArray &picture,
		Done<Playlist> done,
		Fail fail) {
	using Flag = MTPplumaMusic_SetPlaylistCover::Flag;
	const auto send = [=](std::optional<MTPInputFile> file) {
		_api.request(MTPplumaMusic_SetPlaylistCover(
			MTP_flags(file ? Flag::f_file : Flag(0)),
			ToTL(playlist),
			file.value_or(MTPInputFile())
		)).done([=](const MTPPlumaMusicPlaylist &result) {
			const auto playlist = ParsePlaylist(&_session->data(), result);
			_libraryChanges.fire({});
			done(playlist);
		}).fail(FailHandler(fail)).send();
	};
	if (picture.isEmpty()) {
		send(std::nullopt);
	} else {
		upload(u"cover.jpg"_q, u"image/jpeg"_q, picture, send, fail);
	}
}

void Music::deletePlaylist(
		const Playlist &playlist,
		Done<> done,
		Fail fail) {
	_api.request(MTPplumaMusic_DeletePlaylist(
		ToTL(playlist)
	)).done([=] {
		_savedPlaylists.remove(playlist.id);
		_libraryChanges.fire({});
		done();
	}).fail(FailHandler(std::move(fail))).send();
}

void Music::clearHistory(Done<> done, Fail fail) {
	_api.request(MTPplumaMusic_ClearHistory(
	)).done([=] {
		_libraryChanges.fire({});
		done();
	}).fail(FailHandler(std::move(fail))).send();
}

} // namespace PlumaMusic
