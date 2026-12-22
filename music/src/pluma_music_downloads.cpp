/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_downloads.h"

#include "base/random.h"
#include "base/unixtime.h"
#include "core/application.h"
#include "core/file_location.h"
#include "data/data_document.h"
#include "data/data_file_origin.h"
#include "data/data_photo.h"
#include "data/data_photo_media.h"
#include "data/data_session.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "storage/storage_account.h"
#include "ui/image/image.h"
#include "ui/image/image_location_factory.h"
#include "window/window_controller.h"

#include <QtCore/QDir>
#include <QtCore/QFile>
#include <QtCore/QFileInfo>
#include <QtCore/QJsonArray>
#include <QtCore/QJsonDocument>
#include <QtCore/QJsonObject>
#include <QtCore/QSaveFile>

namespace PlumaMusic {
namespace {

// One or two at a time: a track the server does not have yet is got from its
// source first.
constexpr auto kParallel = 2;
constexpr auto kTick = crl::time(300);
constexpr auto kPreparingRetry = crl::time(1500);
constexpr auto kPreparingLimit = 3 * 60 * crl::time(1000);
constexpr auto kWriteDelay = crl::time(500);
constexpr auto kVersion = 1;
constexpr auto kIndex = "index.json"_cs;
constexpr auto kIndexAside = "index.unread.json"_cs;
constexpr auto kCoverQuality = 90;

[[nodiscard]] QString FromId(int64 id) {
	// A number of JSON does not hold all of it.
	return QString::number(id);
}

[[nodiscard]] int64 ToId(const QJsonValue &value) {
	return value.toString().toLongLong();
}

[[nodiscard]] QString Extension(const QString &mime) {
	return (mime == u"audio/mpeg"_q)
		? u".mp3"_q
		: (mime == u"audio/ogg"_q)
		? u".ogg"_q
		: (mime == u"audio/flac"_q)
		? u".flac"_q
		: (mime == u"audio/webm"_q)
		? u".weba"_q
		: u".m4a"_q;
}

[[nodiscard]] PhotoId CoverId(PhotoData *photo) {
	return photo ? photo->id : PhotoId();
}

[[nodiscard]] std::pair<int, int64> KeyOf(const DownloadedList &list) {
	return {
		int(list.what.index()),
		v::match(list.what, [](const auto &data) { return int64(data.id); }),
	};
}

void Toast(const QString &text) {
	if (const auto window = Core::App().activeWindow()) {
		window->showToast(text);
	}
}

} // namespace

Downloads::Downloads(not_null<Music*> music)
: _music(music)
, _folder(music->session().local().plumaMusicPath())
, _tick([=] { tick(); })
, _writeTimer([=] { write(); }) {
	read();
}

Downloads::~Downloads() {
	if (_writeTimer.isActive()) {
		write();
	}
	for (const auto &[id, active] : _active) {
		_music->cancel(active.requestId);
		if (active.document && active.document->loading()) {
			active.document->cancel();
		}
	}
}

QString Downloads::path(const QString &file) const {
	return _folder + file;
}

QString Downloads::coverPath(PhotoId id) const {
	return _folder + u"cover_"_q + QString::number(id) + u".jpg"_q;
}

void Downloads::read() {
	auto files = base::flat_set<QString>{ kIndex.utf16() };
	const auto aside = QFile::exists(path(kIndexAside.utf16()));
	_indexUnread = !readIndex(kIndex.utf16(), files);
	const auto asideUnread = aside && !readIndex(kIndexAside.utf16(), files);
	if (_indexUnread || asideUnread) {
		// Nothing is cleaned: the files may be of the list that was not read.
		return;
	}
	// What a download that did not end has left.
	for (const auto &name : QDir(_folder).entryList(QDir::Files)) {
		if (!files.contains(name) && name != kIndexAside.utf16()) {
			QFile::remove(path(name));
		}
	}
	if (aside && write()) {
		QFile::remove(path(kIndexAside.utf16()));
	}
}

// Adds what the list knows to what is known, false when it was not read.
bool Downloads::readIndex(
		const QString &name,
		base::flat_set<QString> &files) {
	auto file = QFile(path(name));
	if (!file.exists()) {
		return true;
	} else if (!file.open(QIODevice::ReadOnly)) {
		LOG(("Music Error: the list of downloads could not be opened."));
		return false;
	}
	auto error = QJsonParseError();
	const auto root = QJsonDocument::fromJson(file.readAll(), &error).object();
	if (error.error != QJsonParseError::NoError
		|| root.value(u"version"_q).toInt() != kVersion) {
		LOG(("Music Error: the list of downloads could not be read."));
		return false;
	}
	if (!_limit) {
		_limit = ToId(root.value(u"limit"_q));
	}
	for (const auto &value : root.value(u"tracks"_q).toArray()) {
		const auto data = value.toObject();
		auto saved = Saved{
			.track = {
				.id = ToId(data.value(u"id"_q)),
				.title = data.value(u"title"_q).toString(),
				.performer = data.value(u"performer"_q).toString(),
				.album = data.value(u"album"_q).toString(),
				.albumId = ToId(data.value(u"album_id"_q)),
				.artistId = ToId(data.value(u"artist_id"_q)),
				.duration = data.value(u"duration"_q).toInt(),
				.explicitContent = data.value(u"explicit"_q).toBool(),
				.hasLyrics = data.value(u"lyrics"_q).toBool(),
			},
			.coverId = PhotoId(ToId(data.value(u"cover"_q))),
			.file = data.value(u"file"_q).toString(),
			.mime = data.value(u"mime"_q).toString(),
			.size = ToId(data.value(u"size"_q)),
			.date = data.value(u"date"_q).toInt(),
		};
		// Only a name, never a way out of the folder.
		const auto info = QFileInfo(path(saved.file));
		if (!saved.track.id
			|| saved.file.isEmpty()
			|| saved.file.contains('/')
			|| saved.file.contains('\\')
			|| !info.isFile()
			|| info.size() != saved.size) {
			continue;
		}
		saved.track.cover = restoreCover(saved.coverId);
		files.emplace(saved.file);
		files.emplace(QFileInfo(coverPath(saved.coverId)).fileName());
		const auto id = saved.track.id;
		_saved.emplace(id, std::move(saved));
	}
	for (const auto &value : root.value(u"lists"_q).toArray()) {
		const auto data = value.toObject();
		const auto coverId = PhotoId(ToId(data.value(u"cover"_q)));
		auto list = DownloadedList();
		if (data.value(u"kind"_q).toString() == u"album"_q) {
			list.what = Album{
				.id = ToId(data.value(u"id"_q)),
				.title = data.value(u"title"_q).toString(),
				.performer = data.value(u"performer"_q).toString(),
				.artistId = ToId(data.value(u"artist_id"_q)),
				.year = data.value(u"year"_q).toInt(),
				.cover = restoreCover(coverId),
			};
		} else {
			list.what = Playlist{
				.id = ToId(data.value(u"id"_q)),
				.accessHash = uint64(ToId(data.value(u"access_hash"_q))),
				.title = data.value(u"title"_q).toString(),
				.about = data.value(u"about"_q).toString(),
				.cover = restoreCover(coverId),
				.mine = data.value(u"mine"_q).toBool(),
			};
		}
		for (const auto &id : data.value(u"tracks"_q).toArray()) {
			list.tracks.push_back(ToId(id));
		}
		files.emplace(QFileInfo(coverPath(coverId)).fileName());
		if (!ranges::contains(_lists, KeyOf(list), KeyOf)) {
			_lists.push_back(std::move(list));
		}
	}
	return true;
}

bool Downloads::write() {
	_writeTimer.cancel();
	if (_indexUnread) {
		// The list that was not read is kept for the next start.
		if (!QFile::exists(path(kIndexAside.utf16()))
			&& !QFile::rename(
				path(kIndex.utf16()),
				path(kIndexAside.utf16()))) {
			LOG(("Music Error: the list of downloads could not be kept."));
			return false;
		}
		_indexUnread = false;
	}
	auto tracks = QJsonArray();
	for (const auto &[id, saved] : _saved) {
		tracks.append(QJsonObject{
			{ u"id"_q, FromId(id) },
			{ u"title"_q, saved.track.title },
			{ u"performer"_q, saved.track.performer },
			{ u"album"_q, saved.track.album },
			{ u"album_id"_q, FromId(saved.track.albumId) },
			{ u"artist_id"_q, FromId(saved.track.artistId) },
			{ u"duration"_q, saved.track.duration },
			{ u"explicit"_q, saved.track.explicitContent },
			{ u"lyrics"_q, saved.track.hasLyrics },
			{ u"cover"_q, FromId(int64(saved.coverId)) },
			{ u"file"_q, saved.file },
			{ u"mime"_q, saved.mime },
			{ u"size"_q, FromId(saved.size) },
			{ u"date"_q, saved.date },
		});
	}
	auto lists = QJsonArray();
	for (const auto &list : _lists) {
		auto ids = QJsonArray();
		for (const auto id : list.tracks) {
			ids.append(FromId(id));
		}
		auto data = v::match(list.what, [](const Album &album) {
			return QJsonObject{
				{ u"kind"_q, u"album"_q },
				{ u"id"_q, FromId(album.id) },
				{ u"title"_q, album.title },
				{ u"performer"_q, album.performer },
				{ u"artist_id"_q, FromId(album.artistId) },
				{ u"year"_q, album.year },
				{ u"cover"_q, FromId(int64(CoverId(album.cover))) },
			};
		}, [](const Playlist &playlist) {
			return QJsonObject{
				{ u"kind"_q, u"playlist"_q },
				{ u"id"_q, FromId(playlist.id) },
				{ u"access_hash"_q, FromId(int64(playlist.accessHash)) },
				{ u"title"_q, playlist.title },
				{ u"about"_q, playlist.about },
				{ u"mine"_q, playlist.mine },
				{ u"cover"_q, FromId(int64(CoverId(playlist.cover))) },
			};
		});
		data.insert(u"tracks"_q, ids);
		lists.append(data);
	}
	QDir().mkpath(_folder);
	auto file = QSaveFile(path(kIndex.utf16()));
	const auto bytes = QJsonDocument(QJsonObject{
		{ u"version"_q, kVersion },
		{ u"limit"_q, FromId(_limit) },
		{ u"tracks"_q, tracks },
		{ u"lists"_q, lists },
	}).toJson(QJsonDocument::Compact);
	if (!file.open(QIODevice::WriteOnly)
		|| file.write(bytes) != bytes.size()
		|| !file.commit()) {
		LOG(("Music Error: the list of downloads could not be written."));
		return false;
	}
	return true;
}

void Downloads::changed() {
	_writeTimer.callOnce(kWriteDelay);
	_changes.fire({});
}

rpl::producer<> Downloads::changes() const {
	return _changes.events();
}

bool Downloads::has(TrackId id) const {
	return _saved.contains(id);
}

DownloadState Downloads::state(TrackId id) const {
	using Status = DownloadState::Status;
	if (has(id)) {
		return { Status::Done, 1. };
	}
	const auto i = ranges::find(_waiting, id, [](const Waiting &waiting) {
		return waiting.track.id;
	});
	if (i == end(_waiting)) {
		return {};
	} else if (i->failed) {
		return { Status::Failed };
	}
	const auto j = _active.find(id);
	return (j != end(_active))
		? DownloadState{ Status::Loading, j->second.progress }
		: DownloadState{ Status::Queued };
}

void Downloads::add(std::vector<Track> tracks) {
	for (auto &track : tracks) {
		if (has(track.id) || track.unavailable) {
			continue;
		}
		const auto i = ranges::find(_waiting, track.id, [](
				const Waiting &waiting) {
			return waiting.track.id;
		});
		if (i == end(_waiting)) {
			_waiting.push_back({ std::move(track) });
		} else {
			i->failed = false;
		}
	}
	startNext();
	changed();
}

void Downloads::add(DownloadedList list, std::vector<Track> tracks) {
	list.tracks = tracks
		| ranges::views::transform(&Track::id)
		| ranges::to_vector;
	const auto i = ranges::find(_lists, KeyOf(list), KeyOf);
	if (i != end(_lists)) {
		*i = list;
	} else {
		_lists.insert(begin(_lists), list);
	}
	v::match(list.what, [&](const auto &data) {
		if (data.cover) {
			_covers.emplace(data.cover, data.cover->createMediaView());
		}
	});
	saveCovers();
	add(std::move(tracks));
}

void Downloads::cancel(TrackId id) {
	if (const auto active = _active.take(id)) {
		_music->cancel(active->requestId);
		if (active->document && active->document->loading()) {
			active->document->cancel();
		}
		if (!active->file.isEmpty()) {
			QFile::remove(path(active->file));
		}
	}
	_waiting.erase(ranges::remove(_waiting, id, [](const Waiting &waiting) {
		return waiting.track.id;
	}), end(_waiting));
	startNext();
	changed();
}

void Downloads::deleteFile(const Saved &saved) {
	if (!QFile::remove(path(saved.file))
		&& QFile::exists(path(saved.file))) {
		// It plays right now on Windows; what is not in the list is deleted
		// with the next start.
		LOG(("Music Info: a downloaded file is in use, left for later."));
	}
	const auto used = [&](const auto &pair) {
		return pair.second.coverId == saved.coverId;
	};
	const auto usedByList = [&](const DownloadedList &list) {
		return v::match(list.what, [&](const auto &data) {
			return CoverId(data.cover) == saved.coverId;
		});
	};
	if (saved.coverId
		&& !ranges::any_of(_saved, used)
		&& !ranges::any_of(_lists, usedByList)) {
		QFile::remove(coverPath(saved.coverId));
	}
}

void Downloads::remove(TrackId id) {
	if (state(id).status != DownloadState::Status::Done) {
		cancel(id);
		return;
	}
	const auto saved = *_saved.take(id);
	deleteFile(saved);
	// A list without any of its tracks is not here any more.
	_lists.erase(ranges::remove_if(_lists, [&](const DownloadedList &list) {
		return ranges::none_of(list.tracks, [&](TrackId id) {
			return has(id) || state(id).status != DownloadState::Status::None;
		});
	}), end(_lists));
	changed();
}

void Downloads::remove(const DownloadedList &list) {
	const auto same = [&](const DownloadedList &other) {
		return (other.what.index() == list.what.index())
			&& v::match(list.what, [&](const auto &data) {
				return data.id == v::match(other.what, [](const auto &data) {
					return data.id;
				});
			});
	};
	const auto ids = list.tracks;
	_lists.erase(ranges::remove_if(_lists, same), end(_lists));
	for (const auto id : ids) {
		// What another downloaded list has too stays for it.
		const auto shared = ranges::any_of(_lists, [&](
				const DownloadedList &other) {
			return ranges::contains(other.tracks, id);
		});
		if (!shared) {
			remove(id);
		}
	}
	changed();
}

void Downloads::removeAll() {
	for (const auto &waiting : base::take(_waiting)) {
		cancel(waiting.track.id);
	}
	_lists.clear();
	for (const auto &[id, saved] : base::take(_saved)) {
		deleteFile(saved);
	}
	changed();
}

std::vector<Track> Downloads::tracks() const {
	auto list = std::vector<const Saved*>();
	for (const auto &[id, saved] : _saved) {
		list.push_back(&saved);
	}
	ranges::sort(list, std::greater<>(), [](const Saved *saved) {
		return std::pair(saved->date, saved->track.id);
	});
	return list | ranges::views::transform([](const Saved *saved) {
		return saved->track;
	}) | ranges::to_vector;
}

std::vector<Track> Downloads::tracks(const DownloadedList &list) const {
	auto result = std::vector<Track>();
	for (const auto id : list.tracks) {
		const auto i = _saved.find(id);
		if (i != end(_saved)) {
			result.push_back(i->second.track);
		}
	}
	return result;
}

std::vector<Track> Downloads::unfinished() const {
	return _waiting | ranges::views::transform(
		&Waiting::track
	) | ranges::to_vector;
}

const std::vector<DownloadedList> &Downloads::lists() const {
	return _lists;
}

const DownloadedList *Downloads::list(Music::Kind kind, int64 id) const {
	const auto i = ranges::find_if(_lists, [&](const DownloadedList &list) {
		return v::match(list.what, [&](const Album &album) {
			return (kind == Music::Kind::Album) && (album.id == id);
		}, [&](const Playlist &playlist) {
			return (kind == Music::Kind::Playlist) && (playlist.id == id);
		});
	});
	return (i != end(_lists)) ? &*i : nullptr;
}

int64 Downloads::size() const {
	auto result = int64();
	for (const auto &[id, saved] : _saved) {
		result += saved.size;
	}
	return result;
}

int64 Downloads::limit() const {
	return _limit;
}

void Downloads::setLimit(int64 limit) {
	if (_limit != limit) {
		_limit = limit;
		changed();
	}
}

void Downloads::startNext() {
	for (const auto &waiting : _waiting) {
		if (int(_active.size()) >= kParallel) {
			break;
		} else if (!waiting.failed && !_active.contains(waiting.track.id)) {
			_active.emplace(waiting.track.id, Active{
				.till = crl::now() + kPreparingLimit,
			});
			request(waiting.track.id);
		}
	}
	if (_active.empty()) {
		_tick.cancel();
	} else if (!_tick.isActive()) {
		_tick.callEach(kTick);
	}
}

void Downloads::request(TrackId id) {
	const auto weak = base::make_weak(this);
	_active[id].retryAt = 0;
	const auto requestId = _music->requestTrackFile(id, [=](
			Track track,
			not_null<DocumentData*> document) {
		if (weak && _active.contains(id)) {
			_active[id].requestId = 0;
			load(id, track, document);
		}
	}, [=](Error error) {
		if (!weak || !_active.contains(id)) {
			return;
		}
		auto &active = _active[id];
		active.requestId = 0;
		if (error == Error::Preparing && crl::now() < active.till) {
			active.retryAt = crl::now() + kPreparingRetry;
		} else {
			fail(id, PlayErrorText(error));
		}
	});
	_active[id].requestId = requestId;
}

void Downloads::load(
		TrackId id,
		const Track &track,
		not_null<DocumentData*> document) {
	if (_limit > 0 && size() + document->size > _limit) {
		// Nothing more fits: the rest would only say the same.
		for (auto &waiting : _waiting) {
			waiting.failed = true;
		}
		for (const auto &[other, active] : base::take(_active)) {
			_music->cancel(active.requestId);
			if (active.document && active.document->loading()) {
				active.document->cancel();
			}
		}
		_tick.cancel();
		changed();
		Toast(tr::lng_pluma_music_download_limit(tr::now));
		return;
	}
	const auto i = ranges::find(_waiting, id, [](const Waiting &waiting) {
		return waiting.track.id;
	});
	if (i != end(_waiting)) {
		// The server knows more of it once it has its file.
		i->track = track;
	}
	if (track.cover) {
		_covers.emplace(track.cover, track.cover->createMediaView());
		saveCovers();
	}
	QDir().mkpath(_folder);
	auto &active = _active[id];
	active.document = document;
	active.file = QString::number(id) + Extension(document->mimeString());
	document->save(Data::FileOrigin(), path(active.file));
	tick();
}

void Downloads::tick() {
	auto loaded = std::vector<TrackId>();
	auto broken = std::vector<TrackId>();
	auto again = std::vector<TrackId>();
	auto moved = false;
	for (auto &[id, active] : _active) {
		if (active.retryAt && crl::now() >= active.retryAt) {
			again.push_back(id);
		} else if (const auto document = active.document) {
			if (document->loading()) {
				const auto progress = document->progress();
				moved = moved || (progress != active.progress);
				active.progress = progress;
				continue;
			}
			const auto info = QFileInfo(path(active.file));
			if (info.isFile() && info.size() == document->size) {
				loaded.push_back(id);
			} else {
				broken.push_back(id);
			}
		}
	}
	for (const auto id : again) {
		request(id);
	}
	for (const auto id : loaded) {
		finish(id);
	}
	for (const auto id : broken) {
		fail(id, tr::lng_pluma_music_download_failed(tr::now));
	}
	if (moved) {
		_changes.fire({});
	}
}

void Downloads::finish(TrackId id) {
	const auto active = _active.take(id);
	const auto i = ranges::find(_waiting, id, [](const Waiting &waiting) {
		return waiting.track.id;
	});
	if (!active || i == end(_waiting)) {
		return;
	}
	const auto track = i->track;
	_waiting.erase(i);
	_saved.emplace_or_assign(id, Saved{
		.track = track,
		.coverId = CoverId(track.cover),
		.file = active->file,
		.mime = active->document->mimeString(),
		.size = active->document->size,
		.date = base::unixtime::now(),
	});
	startNext();
	changed();
}

void Downloads::fail(TrackId id, const QString &text) {
	const auto active = _active.take(id);
	if (active && !active->file.isEmpty()) {
		QFile::remove(path(active->file));
	}
	const auto i = ranges::find(_waiting, id, [](const Waiting &waiting) {
		return waiting.track.id;
	});
	if (i != end(_waiting)) {
		i->failed = true;
	}
	Toast(text);
	startNext();
	changed();
}

void Downloads::saveCovers() {
	for (auto i = begin(_covers); i != end(_covers);) {
		const auto &[photo, view] = *i;
		if (QFile::exists(coverPath(photo->id))) {
			i = _covers.erase(i);
			continue;
		}
		view->wanted(Data::PhotoSize::Large, Data::FileOrigin());
		const auto image = view->image(Data::PhotoSize::Large);
		if (!image) {
			++i;
			continue;
		}
		QDir().mkpath(_folder);
		if (!image->original().save(
				coverPath(photo->id),
				"JPG",
				kCoverQuality)) {
			LOG(("Music Error: a cover could not be saved."));
		}
		i = _covers.erase(i);
	}
	if (_covers.empty()) {
		_coversLifetime.destroy();
	} else if (!_coversLifetime) {
		_music->session().downloaderTaskFinished(
		) | rpl::on_next([=] {
			crl::on_main(this, [=] { saveCovers(); });
		}, _coversLifetime);
	}
}

PhotoData *Downloads::restoreCover(PhotoId id) {
	if (!id) {
		return nullptr;
	}
	const auto photo = _music->session().data().photo(id);
	if (!photo->isNull()) {
		return photo;
	}
	auto file = QFile(coverPath(id));
	if (!file.open(QIODevice::ReadOnly)) {
		return nullptr;
	}
	const auto bytes = file.readAll();
	const auto large = QImage::fromData(bytes);
	if (large.isNull()) {
		return nullptr;
	}
	const auto scaled = [&](int side) {
		return Images::FromImageInMemory(
			large.scaled(
				side,
				side,
				Qt::KeepAspectRatio,
				Qt::SmoothTransformation),
			"JPG");
	};
	return _music->session().data().photo(
		id,
		uint64(0),
		QByteArray(),
		base::unixtime::now(),
		0,
		false,
		QByteArray(),
		scaled(90),
		scaled(320),
		Images::FromImageInMemory(large, "JPG", bytes),
		ImageWithLocation(),
		ImageWithLocation(),
		crl::time(0));
}

DocumentData *Downloads::document(TrackId id) {
	const auto i = _saved.find(id);
	if (i == end(_saved)) {
		return nullptr;
	}
	auto &saved = i->second;
	const auto info = QFileInfo(path(saved.file));
	if (!info.isFile() || info.size() != saved.size) {
		// Deleted from outside of the app.
		remove(id);
		return nullptr;
	}
	if (!saved.document) {
		using Flag = MTPDdocumentAttributeAudio::Flag;
		const auto track = saved.track;
		auto cover = QImage(coverPath(saved.coverId));
		saved.document = _music->session().data().document(
			base::RandomValue<DocumentId>(),
			uint64(0),
			QByteArray(),
			saved.date,
			QVector<MTPDocumentAttribute>{
				MTP_documentAttributeFilename(MTP_string(saved.file)),
				MTP_documentAttributeAudio(
					MTP_flags(Flag::f_title | Flag::f_performer),
					MTP_int(track.duration),
					MTP_string(track.title),
					MTP_string(track.performer),
					MTPstring()),
			},
			saved.mime,
			InlineImageLocation(),
			(cover.isNull()
				? ImageWithLocation()
				: Images::FromImageInMemory(cover, "JPG")),
			ImageWithLocation(),
			false,
			0,
			saved.size);
		saved.document->setLocation(Core::FileLocation(info.filePath()));
	}
	return saved.document;
}

} // namespace PlumaMusic
