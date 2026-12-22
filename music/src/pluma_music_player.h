/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/timer.h"
#include "base/weak_ptr.h"
#include "data/data_audio_msg_id.h"
#include "history/history_item.h"
#include "pluma_music/pluma_music_order.h"
#include "pluma_music/pluma_music_report.h"
#include "pluma_music/pluma_music_session.h"

namespace Data {
struct UpdatedFileReferences;
} // namespace Data

namespace Media::Player {
struct TrackState;
} // namespace Media::Player

namespace PlumaMusic {

// How a list starts.
struct PlayOptions {
	// Where to start: stronger than the place the app remembers.
	std::optional<crl::time> position;
	// The list is a station: more of it comes at its end.
	bool radio = false;
	// A list was chosen and not its first track: a lost one is passed by.
	bool anyTrack = false;
	// The rest of a list that is shown by pages, from this offset.
	std::optional<Music::Query> query;
	QString nextOffset;
};

// Plays a queue of the section in the app's own player, each track in a local
// message around its document (as the music of a profile does, SavedMusic).
// The bar over the chats, the media keys and the system's controls are the
// app's: they ask the queue for the next and the previous track, as
// Media::Player::Instance has no playlist of such a message.
//
// The document of a track comes from plumaMusic.getTrackFile. It is asked for
// the current track and, ahead of time, for the next one; while the server
// prepares a file the queue waits, and its status says so.
class Player final : public base::has_weak_ptr {
public:
	enum class Status {
		Idle,
		Preparing,
		Playing,
		Paused,
		Failed,
	};
	struct State {
		TrackId id = 0;
		Status status = Status::Idle;
		Error error = Error::Failed; // Of a failed one.

		friend inline bool operator==(
			const State &,
			const State &) = default;
	};

	explicit Player(not_null<Music*> music);
	~Player();

	void play(std::vector<Track> tracks, int index, PlayOptions options = {});
	// The first one of them that can play; in a random order if shuffled.
	void playAll(
		std::vector<Track> tracks,
		bool shuffled,
		PlayOptions options = {});
	// A track of a shown list: pauses or goes on if it is the current one.
	void toggle(std::vector<Track> tracks, int index, PlayOptions options = {});
	void playNext(const Track &track);
	void append(const Track &track);
	void startRadio(TrackId seed, std::optional<Track> first);
	void cancelPreparing();
	void retry();

	[[nodiscard]] State state() const;
	[[nodiscard]] rpl::producer<State> stateValue() const;
	[[nodiscard]] const Track *current() const;
	// The source turned out to have lost it.
	[[nodiscard]] bool gone(const Track &track) const;
	[[nodiscard]] rpl::producer<> goneChanges() const;

	void clear();

	// The hooks of the app's player and of its loader.
	[[nodiscard]] static Player *Of(const AudioMsgId &id);
	[[nodiscard]] static Player *Of(not_null<const HistoryItem*> item);
	[[nodiscard]] static rpl::producer<> QueueChanges();
	[[nodiscard]] bool canMove(int delta) const;
	bool move(int delta);
	void refreshFileReference(
		not_null<HistoryItem*> item,
		FnMut<void(const Data::UpdatedFileReferences &)> done);
	void streamFailed(FullMsgId itemId);

private:
	using Key = PlayOrder::Key;
	using OwnedItem = std::unique_ptr<HistoryItem, HistoryItem::Destroyer>;
	struct File {
		not_null<DocumentData*> document;
		crl::time received = 0;
	};
	struct Playing {
		OwnedItem item;
		Key key = 0;
		Track track;
		crl::time started = 0;
	};
	struct Load {
		std::optional<crl::time> position;
		// The way the queue went to get here: a lost track is passed by.
		int step = 0;
		bool fresh = false;
	};

	[[nodiscard]] std::vector<Key> addEntries(std::vector<Track> tracks);
	[[nodiscard]] bool canPlay(const Track &track) const;
	[[nodiscard]] bool canPlayKey(Key key) const;
	[[nodiscard]] Playing *lookup(FullMsgId itemId);
	[[nodiscard]] const File *knownFile(TrackId id) const;

	void load(Key key, Load args);
	void requestFile(Key key, Load args, crl::time till);
	void start(Key key, not_null<DocumentData*> document, Load args);
	void fail(Key key, Load args, Error error);
	void fetchNext();
	void requestNext(TrackId id, crl::time till);
	void cancelNext();
	void loadRest(PlayOptions options, int queue);
	void extendRadio();
	void pauseOther();
	void markGone(TrackId id);
	void destroyOldItems();

	void handleUpdate(const Media::Player::TrackState &state);
	void handleStopped();
	void setFailed(Error error);
	void release();

	void report();
	void sendReport(PlaybackReport::Said said);

	const not_null<Music*> _music;

	PlayOrder _order;
	base::flat_map<Key, Track> _entries;
	Key _lastKey = 0;
	int _queue = 0; // Counts the queues: what is late is of an older one.
	bool _radio = false;

	rpl::variable<State> _state;
	base::flat_set<TrackId> _gone;
	rpl::event_stream<> _goneChanges;

	base::flat_map<TrackId, File> _files;
	std::vector<Playing> _playing; // The last one is current.
	Music::RequestId _fileRequestId = 0;
	base::Timer _fileRetryTimer;
	Fn<void()> _fileRetry;
	Music::RequestId _nextRequestId = 0;
	TrackId _nextRequested = 0;
	base::Timer _nextRetryTimer;
	Fn<void()> _nextRetry;
	Music::RequestId _radioRequestId = 0;

	Load _lastLoad;
	crl::time _position = 0;
	bool _starting = false;
	// The entry whose bytes stopped coming and the place it went on from.
	std::optional<std::pair<Key, crl::time>> _recovered;

	PlaybackReport _report;
	base::Timer _reportTimer;

	rpl::lifetime _lifetime;

};

} // namespace PlumaMusic
