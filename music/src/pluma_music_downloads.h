/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/timer.h"
#include "base/weak_ptr.h"
#include "pluma_music/pluma_music_session.h"

namespace Data {
class PhotoMedia;
} // namespace Data

namespace PlumaMusic {

struct DownloadState {
	enum class Status {
		None,
		Queued,
		Loading,
		Done,
		Failed,
	};
	Status status = Status::None;
	float64 progress = 0.;

	friend inline bool operator==(
		const DownloadState &,
		const DownloadState &) = default;
};

// An album or a playlist that was downloaded, with the tracks it had then.
struct DownloadedList {
	std::variant<Album, Playlist> what;
	std::vector<TrackId> tracks;
};

// The music kept on this computer, by the ids of the tracks. It is not the
// app's cache: its files are in a folder of the account next to it, which the
// cleaning of the cache does not touch, and they play without the network and
// after the server dropped its copy. They go when the person deletes them or
// logs out (Storage::Account::reset).
class Downloads final : public base::has_weak_ptr {
public:
	explicit Downloads(not_null<Music*> music);
	~Downloads();

	void add(std::vector<Track> tracks);
	void add(DownloadedList list, std::vector<Track> tracks);
	void cancel(TrackId id);
	void remove(TrackId id);
	void remove(const DownloadedList &list);
	void removeAll();

	[[nodiscard]] DownloadState state(TrackId id) const;
	[[nodiscard]] bool has(TrackId id) const;
	[[nodiscard]] rpl::producer<> changes() const;

	// Of what is here: the last ones first.
	[[nodiscard]] std::vector<Track> tracks() const;
	[[nodiscard]] std::vector<Track> tracks(const DownloadedList &list) const;
	[[nodiscard]] std::vector<Track> unfinished() const;
	[[nodiscard]] const std::vector<DownloadedList> &lists() const;
	[[nodiscard]] const DownloadedList *list(
		Music::Kind kind,
		int64 id) const;
	[[nodiscard]] int64 size() const;

	// Zero is none. What is here already stays when it is lowered.
	[[nodiscard]] int64 limit() const;
	void setLimit(int64 limit);

	// To play from the disk; null when it is not here.
	[[nodiscard]] DocumentData *document(TrackId id);

private:
	struct Saved {
		Track track;
		PhotoId coverId = 0;
		QString file;
		QString mime;
		int64 size = 0;
		TimeId date = 0;
		DocumentData *document = nullptr;
	};
	struct Waiting {
		Track track;
		bool failed = false;
	};
	struct Active {
		Music::RequestId requestId = 0;
		DocumentData *document = nullptr;
		QString file;
		crl::time till = 0;
		crl::time retryAt = 0;
		float64 progress = 0.;
	};

	void read();
	bool readIndex(const QString &name, base::flat_set<QString> &files);
	bool write();
	void changed();
	void startNext();
	void request(TrackId id);
	void load(TrackId id, const Track &track, not_null<DocumentData*> file);
	void tick();
	void finish(TrackId id);
	void fail(TrackId id, const QString &text);
	void saveCovers();
	[[nodiscard]] PhotoData *restoreCover(PhotoId id);
	[[nodiscard]] QString path(const QString &file) const;
	[[nodiscard]] QString coverPath(PhotoId id) const;
	void deleteFile(const Saved &saved);

	const not_null<Music*> _music;
	const QString _folder;

	base::flat_map<TrackId, Saved> _saved;
	std::vector<DownloadedList> _lists;
	std::vector<Waiting> _waiting; // Those that load are here too.
	base::flat_map<TrackId, Active> _active;
	base::flat_map<
		not_null<PhotoData*>,
		std::shared_ptr<Data::PhotoMedia>> _covers;
	int64 _limit = 0;

	base::Timer _tick;
	base::Timer _writeTimer;
	bool _indexUnread = false;
	rpl::event_stream<> _changes;
	rpl::lifetime _coversLifetime;

};

} // namespace PlumaMusic
