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
#include "pluma_music/pluma_music_place.h"
#include "pluma_music/pluma_music_player.h"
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
#include <QtCore/QStorageInfo>

namespace PlumaMusic {
namespace {

// One or two at a time: a track the server does not have yet is got from its
// source first.
constexpr auto kParallel = 2;
constexpr auto kTick = crl::time(300);
constexpr auto kPreparingRetry = crl::time(1500);
constexpr auto kPreparingLimit = 3 * 60 * crl::time(1000);
constexpr auto kWriteDelay = crl::time(500);
// More than so many are asked for one at a time, each this long after the one
// before unless the server had that one already: the source counts requests.
constexpr auto kLongList = 50;
constexpr auto kLongListGap = crl::time(10'000);
constexpr auto kKeptAnswer = crl::time(1000);
// The index of thousands of tracks is not written with every one of them.
constexpr auto kLongWriteDelay = crl::time(30'000);
constexpr auto kResumeDelay = crl::time(5000);
constexpr auto kReservedSpace = int64(200 * 1024 * 1024);
constexpr auto kVersion = 1;
constexpr auto kIndex = "index.json"_cs;
constexpr auto kIndexAside = "index.unread.json"_cs;
constexpr auto kCoverQuality = 90;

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
, _nextTimer([=] { startNext(); })
, _writeTimer([=] { write(); }) {
	read();
	if (_pending > 0) {
		_nextTimer.callOnce(kResumeDelay);
	}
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
	auto files = base::flat_set<QString>{
		kIndex.utf16(),
		PlaceStore::kFile.utf16(),
		PlaceStore::kSecondFile.utf16(),
	};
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
		_limit = IdFromJson(root.value(u"limit"_q));
	}
	for (const auto &value : root.value(u"tracks"_q).toArray()) {
		const auto data = value.toObject();
		auto saved = Saved{
			.track = TrackFromJson(data),
			.coverId = PhotoId(IdFromJson(data.value(u"cover"_q))),
			.file = data.value(u"file"_q).toString(),
			.mime = data.value(u"mime"_q).toString(),
			.size = IdFromJson(data.value(u"size"_q)),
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
		files.emplace(QFileInfo(lyricsPath(saved.track.id)).fileName());
		files.emplace(QFileInfo(coverPath(saved.coverId)).fileName());
		const auto id = saved.track.id;
		_saved.emplace(id, std::move(saved));
	}
	for (const auto &value : root.value(u"lists"_q).toArray()) {
		const auto data = value.toObject();
		const auto coverId = PhotoId(IdFromJson(data.value(u"cover"_q)));
		auto list = DownloadedList();
		if (data.value(u"kind"_q).toString() == u"liked"_q) {
			list.what = Liked{ .cover = restoreCover(coverId) };
		} else if (data.value(u"kind"_q).toString() == u"album"_q) {
			list.what = Album{
				.id = IdFromJson(data.value(u"id"_q)),
				.title = data.value(u"title"_q).toString(),
				.performer = data.value(u"performer"_q).toString(),
				.artistId = IdFromJson(data.value(u"artist_id"_q)),
				.year = data.value(u"year"_q).toInt(),
				.cover = restoreCover(coverId),
			};
		} else {
			list.what = Playlist{
				.id = IdFromJson(data.value(u"id"_q)),
				.accessHash = uint64(IdFromJson(data.value(u"access_hash"_q))),
				.title = data.value(u"title"_q).toString(),
				.about = data.value(u"about"_q).toString(),
				.cover = restoreCover(coverId),
				.mine = data.value(u"mine"_q).toBool(),
			};
		}
		for (const auto &id : data.value(u"tracks"_q).toArray()) {
			list.tracks.push_back(IdFromJson(id));
		}
		files.emplace(QFileInfo(coverPath(coverId)).fileName());
		if (!ranges::contains(_lists, KeyOf(list), KeyOf)) {
			_lists.push_back(std::move(list));
		}
	}
	for (const auto &value : root.value(u"waiting"_q).toArray()) {
		auto track = TrackFromJson(value.toObject());
		if (track.id && !has(track.id) && !waiting(track.id)) {
			_waitingOrder.emplace(track.id, ++_lastOrder);
			_waiting.emplace(_lastOrder, Waiting{ std::move(track) });
			++_pending;
		}
	}
	for (const auto &id : root.value(u"lost"_q).toArray()) {
		_lost.emplace(IdFromJson(id));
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
		auto data = ToJson(saved.track);
		data.insert(u"cover"_q, IdToJson(int64(saved.coverId)));
		data.insert(u"file"_q, saved.file);
		data.insert(u"mime"_q, saved.mime);
		data.insert(u"size"_q, IdToJson(saved.size));
		data.insert(u"date"_q, saved.date);
		tracks.append(data);
	}
	auto waiting = QJsonArray();
	for (const auto &[order, entry] : _waiting) {
		if (!entry.failed) {
			waiting.append(ToJson(entry.track));
		}
	}
	auto lost = QJsonArray();
	for (const auto id : _lost) {
		lost.append(IdToJson(id));
	}
	auto lists = QJsonArray();
	for (const auto &list : _lists) {
		auto ids = QJsonArray();
		for (const auto id : list.tracks) {
			ids.append(IdToJson(id));
		}
		auto data = v::match(list.what, [](const Album &album) {
			return QJsonObject{
				{ u"kind"_q, u"album"_q },
				{ u"id"_q, IdToJson(album.id) },
				{ u"title"_q, album.title },
				{ u"performer"_q, album.performer },
				{ u"artist_id"_q, IdToJson(album.artistId) },
				{ u"year"_q, album.year },
				{ u"cover"_q, IdToJson(int64(CoverId(album.cover))) },
			};
		}, [](const Playlist &playlist) {
			return QJsonObject{
				{ u"kind"_q, u"playlist"_q },
				{ u"id"_q, IdToJson(playlist.id) },
				{ u"access_hash"_q, IdToJson(int64(playlist.accessHash)) },
				{ u"title"_q, playlist.title },
				{ u"about"_q, playlist.about },
				{ u"mine"_q, playlist.mine },
				{ u"cover"_q, IdToJson(int64(CoverId(playlist.cover))) },
			};
		}, [](const Liked &liked) {
			return QJsonObject{
				{ u"kind"_q, u"liked"_q },
				{ u"id"_q, IdToJson(liked.id) },
				{ u"cover"_q, IdToJson(int64(CoverId(liked.cover))) },
			};
		});
		data.insert(u"tracks"_q, ids);
		lists.append(data);
	}
	QDir().mkpath(_folder);
	auto file = QSaveFile(path(kIndex.utf16()));
	const auto bytes = QJsonDocument(QJsonObject{
		{ u"version"_q, kVersion },
		{ u"limit"_q, IdToJson(_limit) },
		{ u"tracks"_q, tracks },
		{ u"lists"_q, lists },
		{ u"waiting"_q, waiting },
		{ u"lost"_q, lost },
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
	if (!longList()) {
		_writeTimer.callOnce(kWriteDelay);
	} else if (!_writeTimer.isActive()) {
		_writeTimer.callOnce(kLongWriteDelay);
	}
	_changes.fire({});
}

bool Downloads::longList() const {
	return (_pending > kLongList);
}

auto Downloads::waiting(TrackId id) -> Waiting* {
	const auto i = _waitingOrder.find(id);
	return (i != end(_waitingOrder)) ? &_waiting[i->second] : nullptr;
}

auto Downloads::waiting(TrackId id) const -> const Waiting* {
	return const_cast<Downloads*>(this)->waiting(id);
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
	const auto entry = waiting(id);
	if (!entry) {
		return {};
	} else if (entry->failed) {
		return { Status::Failed };
	}
	const auto j = _active.find(id);
	return (j != end(_active))
		? DownloadState{ Status::Loading, j->second.progress }
		: DownloadState{ Status::Queued };
}

auto Downloads::state(const std::vector<TrackId> &tracks) const
-> ListState {
	auto result = ListState{ .total = int(tracks.size()) };
	for (const auto id : tracks) {
		if (has(id) || _lost.contains(id)) {
			++result.done;
		} else if (const auto entry = waiting(id)) {
			result.waiting += entry->failed ? 0 : 1;
		}
	}
	return result;
}

void Downloads::add(std::vector<Track> tracks) {
	for (auto &track : tracks) {
		if (has(track.id) || track.unavailable) {
			continue;
		}
		_lost.erase(track.id);
		if (const auto entry = waiting(track.id)) {
			_pending += entry->failed ? 1 : 0;
			entry->failed = false;
		} else {
			_waitingOrder.emplace(track.id, ++_lastOrder);
			_waiting.emplace(_lastOrder, Waiting{ std::move(track) });
			++_pending;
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

void Downloads::drop(TrackId id) {
	if (const auto active = _active.take(id)) {
		_music->cancel(active->requestId);
		if (active->document && active->document->loading()) {
			active->document->cancel();
		}
		if (!active->file.isEmpty()) {
			QFile::remove(path(active->file));
		}
	}
	const auto i = _waitingOrder.find(id);
	if (i != end(_waitingOrder)) {
		_pending -= _waiting[i->second].failed ? 0 : 1;
		_waiting.erase(i->second);
		_waitingOrder.erase(i);
	}
}

void Downloads::cancel(TrackId id) {
	drop(id);
	startNext();
	changed();
}

void Downloads::stop(const std::vector<TrackId> &tracks) {
	for (const auto id : tracks) {
		drop(id);
	}
	startNext();
	changed();
}

void Downloads::updateLiked(std::vector<Track> tracks) {
	const auto kept = liked();
	if (!kept) {
		return;
	}
	auto known = std::unordered_set<TrackId>(
		begin(kept->tracks),
		end(kept->tracks));
	auto list = *kept;
	auto fresh = std::vector<Track>();
	auto ids = std::vector<TrackId>();
	for (auto &track : tracks) {
		ids.push_back(track.id);
		if (!known.contains(track.id)) {
			fresh.push_back(std::move(track));
		}
	}
	list.tracks = std::move(ids);
	const auto i = ranges::find(_lists, KeyOf(list), KeyOf);
	*i = std::move(list);
	add(std::move(fresh));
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
	deleteSaved(id);
	// A list without any of its tracks is not here any more.
	_lists.erase(ranges::remove_if(_lists, [&](const DownloadedList &list) {
		return ranges::none_of(list.tracks, [&](TrackId id) {
			return has(id) || waiting(id);
		});
	}), end(_lists));
	changed();
}

void Downloads::deleteSaved(TrackId id) {
	if (const auto saved = _saved.take(id)) {
		deleteFile(*saved);
		QFile::remove(lyricsPath(id));
	}
}

void Downloads::remove(const DownloadedList &list) {
	const auto ids = list.tracks;
	const auto key = KeyOf(list);
	_lists.erase(ranges::remove(_lists, key, KeyOf), end(_lists));
	// What another downloaded list has too stays for it.
	auto shared = std::unordered_set<TrackId>();
	for (const auto &other : _lists) {
		shared.insert(begin(other.tracks), end(other.tracks));
	}
	for (const auto id : ids) {
		if (!shared.contains(id)) {
			drop(id);
			deleteSaved(id);
		}
	}
	startNext();
	changed();
}

void Downloads::removeAll() {
	auto ids = std::vector<TrackId>();
	for (const auto &[id, order] : _waitingOrder) {
		ids.push_back(id);
	}
	for (const auto id : ids) {
		drop(id);
	}
	_lists.clear();
	_lost.clear();
	for (const auto &[id, saved] : base::take(_saved)) {
		deleteFile(saved);
		QFile::remove(lyricsPath(id));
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
	auto result = std::vector<Track>();
	result.reserve(_waiting.size());
	for (const auto &[order, entry] : _waiting) {
		result.push_back(entry.track);
	}
	return result;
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
		}, [](const Liked &) {
			return false;
		});
	});
	return (i != end(_lists)) ? &*i : nullptr;
}

const DownloadedList *Downloads::liked() const {
	const auto i = ranges::find_if(_lists, [](const DownloadedList &list) {
		return v::is<Liked>(list.what);
	});
	return (i != end(_lists)) ? &*i : nullptr;
}

int Downloads::count() const {
	return int(_saved.size());
}

int Downloads::pending() const {
	return _pending;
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
	const auto slow = longList();
	const auto now = crl::now();
	if (slow && _active.empty() && now < _nextAt) {
		_nextTimer.callOnce(_nextAt - now);
	} else if (_pending > int(_active.size())) {
		for (const auto &[order, entry] : _waiting) {
			if (int(_active.size()) >= (slow ? 1 : kParallel)) {
				break;
			} else if (!entry.failed && !_active.contains(entry.track.id)) {
				const auto id = entry.track.id;
				_active.emplace(id, Active{
					.till = now + kPreparingLimit,
					.asked = now,
				});
				request(id);
			}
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
			auto &active = _active[id];
			active.requestId = 0;
			// What the server had at hand cost the source nothing.
			_nextAt = (crl::now() - active.asked < kKeptAnswer)
				? 0
				: (active.asked + kLongListGap);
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
			_nextAt = active.asked + kLongListGap;
			fail(id, PlayErrorText(error), (error == Error::Gone));
		}
	});
	_active[id].requestId = requestId;
}

void Downloads::load(
		TrackId id,
		const Track &track,
		not_null<DocumentData*> document) {
	if (_limit > 0 && size() + document->size > _limit) {
		stopAll(tr::lng_pluma_music_download_limit(tr::now));
		return;
	}
	QDir().mkpath(_folder);
	const auto space = QStorageInfo(_folder).bytesAvailable();
	if (space >= 0 && space - document->size < kReservedSpace) {
		stopAll(tr::lng_pluma_music_download_no_space(tr::now));
		return;
	}
	if (const auto entry = waiting(id)) {
		// The server knows more of it once it has its file.
		entry->track = track;
	}
	if (track.cover) {
		_covers.emplace(track.cover, track.cover->createMediaView());
		saveCovers();
	}
	auto &active = _active[id];
	active.document = document;
	active.file = QString::number(id) + Extension(document->mimeString());
	document->save(Data::FileOrigin(), path(active.file));
	tick();
}

void Downloads::stopAll(const QString &text) {
	// Nothing more fits: the rest would only say the same.
	for (auto &[order, entry] : _waiting) {
		entry.failed = true;
	}
	_pending = 0;
	for (const auto &[other, active] : base::take(_active)) {
		_music->cancel(active.requestId);
		if (active.document && active.document->loading()) {
			active.document->cancel();
		}
	}
	_tick.cancel();
	_nextTimer.cancel();
	changed();
	Toast(text);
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
	const auto entry = waiting(id);
	if (!active || !entry) {
		return;
	}
	const auto track = entry->track;
	drop(id);
	_saved.emplace_or_assign(id, Saved{
		.track = track,
		.coverId = CoverId(track.cover),
		.file = active->file,
		.mime = active->document->mimeString(),
		.size = active->document->size,
		.date = base::unixtime::now(),
	});
	if (track.hasLyrics) {
		askLyrics(id);
	}
	startNext();
	changed();
}

void Downloads::fail(TrackId id, const QString &text, bool lost) {
	const auto active = _active.take(id);
	if (active && !active->file.isEmpty()) {
		QFile::remove(path(active->file));
	}
	const auto listed = ranges::any_of(_lists, [&](const auto &list) {
		return ranges::contains(list.tracks, id);
	});
	if (lost && listed) {
		_lost.emplace(id);
		drop(id);
	} else if (const auto entry = waiting(id)) {
		_pending -= entry->failed ? 0 : 1;
		entry->failed = true;
	}
	if (!listed) {
		// Of a list nobody asked about each track.
		Toast(text);
	}
	startNext();
	changed();
}

QString Downloads::lyricsPath(TrackId id) const {
	return _folder + u"lyrics_"_q + QString::number(id) + u".json"_q;
}

void Downloads::askLyrics(TrackId id) {
	_music->requestLyrics(id, crl::guard(this, [=](Lyrics lyrics) {
		keepLyrics(id, lyrics);
	}), [](Error) {
		// Kept when the person opens them the next time.
	});
}

void Downloads::keepLyrics(TrackId id, const Lyrics &lyrics) {
	if (!has(id) || lyrics.lines.empty()) {
		return;
	}
	auto lines = QJsonArray();
	for (const auto &line : lyrics.lines) {
		lines.append(QJsonObject{
			{ u"time"_q, IdToJson(line.time) },
			{ u"text"_q, line.text },
		});
	}
	auto file = QSaveFile(lyricsPath(id));
	const auto bytes = QJsonDocument(QJsonObject{
		{ u"synced"_q, lyrics.synced },
		{ u"lines"_q, lines },
	}).toJson(QJsonDocument::Compact);
	if (!file.open(QIODevice::WriteOnly)
		|| file.write(bytes) != bytes.size()
		|| !file.commit()) {
		LOG(("Music Error: the words of a track could not be kept."));
	}
}

std::optional<Lyrics> Downloads::lyrics(TrackId id) const {
	auto file = QFile(lyricsPath(id));
	if (!has(id) || !file.open(QIODevice::ReadOnly)) {
		return std::nullopt;
	}
	const auto root = QJsonDocument::fromJson(file.readAll()).object();
	auto result = Lyrics{ .synced = root.value(u"synced"_q).toBool() };
	for (const auto &value : root.value(u"lines"_q).toArray()) {
		const auto data = value.toObject();
		result.lines.push_back({
			.time = crl::time(IdFromJson(data.value(u"time"_q))),
			.text = data.value(u"text"_q).toString(),
		});
	}
	return result.lines.empty()
		? std::optional<Lyrics>()
		: std::move(result);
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
