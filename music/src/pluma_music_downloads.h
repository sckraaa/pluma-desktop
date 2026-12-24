/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/timer.h"
#include "base/weak_ptr.h"
#include "pluma_music/pluma_music_session.h"

#include <map>
#include <unordered_map>
#include <unordered_set>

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

// The tracks with a heart: a list of the library, no object of the server.
struct Liked {
	static constexpr auto id = int64(0);
	PhotoData *cover = nullptr;
};

// An album, a playlist or the liked tracks as a whole, with the tracks it had
// when it was downloaded.
struct DownloadedList {
	std::variant<Album, Playlist, Liked> what;
	std::vector<TrackId> tracks;
};

// The music kept on this computer, by the ids of the tracks. It is not the
// app's cache: its files are in a folder of the account next to it, which the
// cleaning of the cache does not touch, and they play without the network and
// after the server dropped its copy. They go when the person deletes them or
// logs out (Storage::Account::reset).
//
// A list may be of thousands of tracks, which the server gets from the source
// one after another. Such a one is asked for slowly and without a word about
// each track that did not come, and goes on after the app was started again.
class Downloads final : public base::has_weak_ptr {
public:
	explicit Downloads(not_null<Music*> music);
	~Downloads();

	void add(std::vector<Track> tracks);
	void add(DownloadedList list, std::vector<Track> tracks);
	void cancel(TrackId id);
	void remove(TrackId id);
	void remove(const DownloadedList &list);
	// Of a list on its way: what has come stays.
	void stop(const std::vector<TrackId> &tracks);
	// Of the kept liked ones: those with a heart since then come too.
	void updateLiked(std::vector<Track> tracks);
	void removeAll();

	[[nodiscard]] DownloadState state(TrackId id) const;
	[[nodiscard]] bool has(TrackId id) const;
	struct ListState {
		int total = 0;
		int done = 0;
		int waiting = 0;

		// The lost ones are not waited for.
		[[nodiscard]] bool finished() const {
			return (total > 0) && (done >= total);
		}
	};
	[[nodiscard]] ListState state(const std::vector<TrackId> &tracks) const;
	[[nodiscard]] rpl::producer<> changes() const;

	// Of what is here: the last ones first.
	[[nodiscard]] std::vector<Track> tracks() const;
	[[nodiscard]] std::vector<Track> tracks(const DownloadedList &list) const;
	[[nodiscard]] std::vector<Track> unfinished() const;
	[[nodiscard]] const std::vector<DownloadedList> &lists() const;
	[[nodiscard]] const DownloadedList *list(
		Music::Kind kind,
		int64 id) const;
	[[nodiscard]] const DownloadedList *liked() const;
	[[nodiscard]] int count() const;
	[[nodiscard]] int pending() const;
	[[nodiscard]] int64 size() const;

	// Zero is none. What is here already stays when it is lowered.
	[[nodiscard]] int64 limit() const;
	void setLimit(int64 limit);

	// To play from the disk; null when it is not here.
	[[nodiscard]] DocumentData *document(TrackId id);
	// The words of a track that is here; none if they were not kept.
	[[nodiscard]] std::optional<Lyrics> lyrics(TrackId id) const;
	void keepLyrics(TrackId id, const Lyrics &lyrics);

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
		crl::time asked = 0;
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
	void fail(TrackId id, const QString &text, bool lost = false);
	void stopAll(const QString &text);
	void drop(TrackId id);
	void deleteSaved(TrackId id);
	void askLyrics(TrackId id);
	[[nodiscard]] bool longList() const;
	[[nodiscard]] QString lyricsPath(TrackId id) const;
	[[nodiscard]] Waiting *waiting(TrackId id);
	[[nodiscard]] const Waiting *waiting(TrackId id) const;
	void saveCovers();
	[[nodiscard]] PhotoData *restoreCover(PhotoId id);
	[[nodiscard]] QString path(const QString &file) const;
	[[nodiscard]] QString coverPath(PhotoId id) const;
	void deleteFile(const Saved &saved);

	const not_null<Music*> _music;
	const QString _folder;

	base::flat_map<TrackId, Saved> _saved;
	std::vector<DownloadedList> _lists;
	// By the order they were asked for in; those that load are here too.
	std::map<int64, Waiting> _waiting;
	std::unordered_map<TrackId, int64> _waitingOrder;
	int64 _lastOrder = 0;
	int _pending = 0; // Of them, those that did not fail.
	std::unordered_set<TrackId> _lost; // Their source has them no more.
	crl::time _nextAt = 0; // A long list is not asked for faster.
	base::flat_map<TrackId, Active> _active;
	base::flat_map<
		not_null<PhotoData*>,
		std::shared_ptr<Data::PhotoMedia>> _covers;
	int64 _limit = 0;

	base::Timer _tick;
	base::Timer _nextTimer;
	base::Timer _writeTimer;
	bool _indexUnread = false;
	rpl::event_stream<> _changes;
	rpl::lifetime _coversLifetime;

};

} // namespace PlumaMusic
