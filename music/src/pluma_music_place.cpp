/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_place.h"

#include "base/unixtime.h"
#include "main/main_session.h"
#include "pluma_music/pluma_music_order.h"
#include "storage/storage_account.h"

#include <QtCore/QDir>
#include <QtCore/QFile>
#include <QtCore/QJsonArray>
#include <QtCore/QJsonDocument>
#include <QtCore/QJsonObject>
#include <QtCore/QSaveFile>

namespace PlumaMusic {
namespace {

// What the server keeps of a queue, and how much of that is before the track.
constexpr auto kMaxTracks = 200;
constexpr auto kMaxBefore = 50;
// How often the second is written while the music plays.
constexpr auto kInterval = crl::time(5000);

[[nodiscard]] bool WriteFile(const QString &path, const QByteArray &bytes) {
	auto file = QSaveFile(path);
	return file.open(QIODevice::WriteOnly)
		&& (file.write(bytes) == bytes.size())
		&& file.commit();
}

} // namespace

PlaceStore::PlaceStore(not_null<Music*> music)
: _music(music)
, _folder(music->session().local().plumaMusicPath()) {
	read();
}

const std::optional<Place> &PlaceStore::current() const {
	return _current;
}

rpl::producer<> PlaceStore::changes() const {
	return _changes.events();
}

void PlaceStore::read() {
	auto file = QFile(_folder + kFile.utf16());
	if (!file.open(QIODevice::ReadOnly)) {
		return;
	}
	const auto root = QJsonDocument::fromJson(file.readAll()).object();
	auto place = Place{
		.index = root.value(u"index"_q).toInt(),
		.position = root.value(u"position"_q).toInt(),
		.date = root.value(u"date"_q).toInt(),
	};
	for (const auto &value : root.value(u"queue"_q).toArray()) {
		place.queue.push_back(TrackFromJson(value.toObject()));
	}
	if (!place.track()) {
		return;
	}
	auto second = QFile(_folder + kSecondFile.utf16());
	if (second.open(QIODevice::ReadOnly)) {
		// Written more often than the queue.
		const auto parts = second.readAll().split(' ');
		if (parts.size() == 2 && parts[1].toInt() > place.date) {
			place.position = parts[0].toInt();
			place.date = parts[1].toInt();
		}
	}
	_current = std::move(place);
}

void PlaceStore::write(bool whole) {
	QDir().mkpath(_folder);
	auto written = false;
	if (whole) {
		auto queue = QJsonArray();
		for (const auto &track : _current->queue) {
			queue.append(ToJson(track));
		}
		written = WriteFile(
			_folder + kFile.utf16(),
			QJsonDocument(QJsonObject{
				{ u"index"_q, _current->index },
				{ u"position"_q, _current->position },
				{ u"date"_q, _current->date },
				{ u"queue"_q, queue },
			}).toJson(QJsonDocument::Compact));
	} else {
		// The queue is the same: a few bytes instead of the whole of it.
		written = WriteFile(
			_folder + kSecondFile.utf16(),
			(QByteArray::number(_current->position)
				+ ' '
				+ QByteArray::number(_current->date)));
	}
	if (!written) {
		// Written again in a few seconds.
		LOG(("Music Error: the place in the music could not be written."));
	}
}

void PlaceStore::ask(Fn<bool()> free) {
	if (_asked) {
		return;
	}
	_asked = true;
	_music->requestPlace(crl::guard(this, [=](Place place) {
		if (place.track()
			&& (!_current || place.date > _current->date)
			&& free()) {
			_current = std::move(place);
			_changes.fire({});
		} else {
			requestCovers();
		}
	}), crl::guard(this, [=](Error) {
		// Asked again when the section is opened the next time.
		_asked = false;
	}));
}

void PlaceStore::requestCovers() {
	// The file has the names of the tracks and not their pictures.
	if (!_current) {
		return;
	}
	const auto ids = _current->queue
		| ranges::views::transform(&Track::id)
		| ranges::to_vector;
	_music->requestTracks(ids, crl::guard(this, [=](
			std::vector<Track> tracks) {
		for (auto &track : _current->queue) {
			const auto i = ranges::find(tracks, track.id, &Track::id);
			if (i != end(tracks)) {
				track = *i;
			}
		}
		_changes.fire({});
	}), [](Error) {
		// It plays all the same, the cover comes with the track then.
	});
}

void PlaceStore::keep(
		const std::vector<Track> &tracks,
		int index,
		int position,
		bool now) {
	if (index < 0 || index >= int(tracks.size())) {
		return;
	}
	const auto time = crl::now();
	const auto known = _current ? _current->track() : nullptr;
	const auto another = !known || (known->id != tracks[index].id);
	if (!another && !now && time - _written < kInterval) {
		return;
	}
	_written = time;
	const auto part = KeptPart(
		int(tracks.size()),
		index,
		kMaxTracks,
		kMaxBefore);
	_current = Place{
		.queue = { begin(tracks) + part.from, begin(tracks) + part.till },
		.index = index - part.from,
		.position = std::max(position, 0),
		.date = base::unixtime::now(),
	};
	write(another || now);
	if (another || now) {
		_music->savePlace(
			_current->queue
				| ranges::views::transform(&Track::id)
				| ranges::to_vector,
			_current->index,
			_current->position);
	}
	if (another) {
		_changes.fire({});
	}
}

} // namespace PlumaMusic
