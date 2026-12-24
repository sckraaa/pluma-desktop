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
#include "media/player/media_player_instance.h"
#include "pluma_music/pluma_music_order.h"
#include "pluma_music/pluma_music_report.h"
#include "pluma_music/pluma_music_session.h"

namespace Data {
struct UpdatedFileReferences;
} // namespace Data

namespace Main {
class Session;
} // namespace Main

namespace Media::Streaming {
class Instance;
} // namespace Media::Streaming

namespace PlumaMusic {

// How a list starts.
struct PlayOptions {
	// Where to start: stronger than the place the app remembers.
	std::optional<crl::time> position;
	// The list is a station: more of it comes at its end.
	bool radio = false;
	// A list was chosen and not its first track: a lost one is passed by.
	bool anyTrack = false;
	bool paused = false;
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
//
// A track of a message in a chat plays as that message: its document has the
// message as the context, so the bubble shows its progress and the next track
// is the next music of the chat, as with audio files. The queue holds the one
// track then.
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
	// Where the account stopped listening: offered while nothing plays.
	[[nodiscard]] const Place *resting() const;
	[[nodiscard]] rpl::producer<> restingChanges() const;
	// Goes on from there, or from the track so many places on.
	void resume(int offset = 0, bool paused = false);
	// Not offered until something plays again.
	void hideResting();
	// Another device may have been the last.
	void askPlace();
	void retry();
	// The big button of the full player, whatever the state is.
	void playPause();

	// The big button of a message with a track: starts it from its timecode,
	// or pauses and goes on if it is the message that plays.
	void toggleMessage(not_null<HistoryItem*> item);
	// The music of the chat goes on to that message, forward or back; false
	// if it is not one with a track of the section.
	static bool PlayMessage(
		not_null<HistoryItem*> item,
		Media::Player::PlaylistContext context,
		int step);
	// The place the chat goes on from while the server prepares a track: the
	// app's player still has the one before.
	[[nodiscard]] static FullMsgId Awaited(not_null<History*> history);
	// The message whose track the server prepares.
	[[nodiscard]] FullMsgId awaitedMessage() const;
	[[nodiscard]] FullMsgId currentMessage() const;

	// A moment of a track is chosen by ear, in the window that sends it. The
	// track that plays is rewound; another one starts from there, and what
	// played before it comes back at its place with endTrial().
	void tryMoment(const Track &track, crl::time position);
	void endTrial();
	[[nodiscard]] bool trying() const;
	// What the person listens to, not what is tried.
	[[nodiscard]] std::optional<Track> listened() const;
	[[nodiscard]] crl::time listenedPosition() const;

	// The clip of the current track in place of its sound, from the same
	// second, and back. The next track plays its sound again.
	void watch(not_null<DocumentData*> clip);
	void stopWatching();
	[[nodiscard]] bool watching() const;
	[[nodiscard]] Media::Streaming::Instance *clip() const;
	// Another frame of it is to be shown.
	[[nodiscard]] rpl::producer<> clipFrames() const;

	void seek(crl::time position);
	[[nodiscard]] crl::time position() const;
	[[nodiscard]] crl::time duration() const;

	// What is still to play after the current track, in the order it will.
	struct Upcoming {
		int key = 0;
		Track track;
	};
	[[nodiscard]] std::vector<Upcoming> upcoming() const;
	void jumpTo(int key);
	void removeUpcoming(int key);
	void moveUpcoming(int key, int before); // before 0: to the end.
	[[nodiscard]] bool isRadio() const;
	// After the end of a queue similar music plays, a setting of the app.
	[[nodiscard]] static bool Autoplay();
	void setAutoplay(bool autoplay);
	// What the server says of a track now: a clip or a text it has.
	void applyKnown(const Track &track);

	[[nodiscard]] State state() const;
	[[nodiscard]] rpl::producer<State> stateValue() const;
	[[nodiscard]] const Track *current() const;
	// The source turned out to have lost it.
	[[nodiscard]] bool gone(const Track &track) const;
	[[nodiscard]] rpl::producer<> goneChanges() const;

	void clear();

	// The hooks of the app's player and of its loader.
	// The one whose own queue the track is of.
	[[nodiscard]] static Player *Of(const AudioMsgId &id);
	// The one that plays it, from the queue or from a message.
	[[nodiscard]] static Player *Playing(const AudioMsgId &id);
	[[nodiscard]] static Player *Playing(not_null<const HistoryItem*> item);
	// What the track that plays is, for the app's bar over the chats.
	[[nodiscard]] static const Track *PlayingTrack(const AudioMsgId &id);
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
	struct Entry {
		Track track;
		FullMsgId message; // Of a chat, none in a queue of the section.
		std::optional<Media::Player::PlaylistContext> context;
	};
	struct Started {
		OwnedItem item; // None when a message of a chat plays.
		FullMsgId id;
		not_null<DocumentData*> document;
		Key key = 0;
		Entry entry;
		crl::time started = 0;
	};
	struct Load {
		std::optional<crl::time> position;
		// The way the queue went to get here: a lost track is passed by.
		int step = 0;
		bool fresh = false;
		bool paused = false;
	};
	// What a trial put aside.
	struct Before {
		base::flat_map<Key, Entry> entries;
		std::optional<PlayOrder> order;
		bool radio = false;
		AudioMsgId other; // What was not of the section.
		base::weak_ptr<Main::Session> otherSession; // It may have ended.
		std::optional<Media::Player::PlaylistContext> context;
		crl::time position = 0;
		bool paused = false;
	};

	[[nodiscard]] std::vector<Key> addEntries(std::vector<Track> tracks);
	[[nodiscard]] bool canPlay(const Track &track) const;
	[[nodiscard]] bool canPlayKey(Key key) const;
	[[nodiscard]] Started *lookup(FullMsgId itemId);
	[[nodiscard]] const Entry *currentEntry() const;
	void playMessage(
		not_null<HistoryItem*> item,
		std::optional<Media::Player::PlaylistContext> context,
		int step);
	void startOver();
	[[nodiscard]] const File *knownFile(TrackId id) const;

	void load(Key key, Load args);
	void requestFile(Key key, Load args, crl::time till);
	void start(Key key, not_null<DocumentData*> document, Load args);
	void fail(Key key, Load args, Error error);
	void fetchNext();
	void requestNext(TrackId id, crl::time till);
	void cancelNext();
	void loadRest(PlayOptions options, int queue);
	[[nodiscard]] bool needsMore() const;
	void extendRadio();
	void pauseOther();
	void markGone(TrackId id);
	void destroyOldItems();

	void handleUpdate(const Media::Player::TrackState &state);
	void handleStopped();
	void setFailed(Error error);
	void release();

	void keepPlace(bool stopped);
	[[nodiscard]] bool free() const;

	void report();
	void sendReport(PlaybackReport::Said said);

	const not_null<Music*> _music;

	PlayOrder _order;
	base::flat_map<Key, Entry> _entries;
	Key _lastKey = 0;
	int _passed = 0; // Lost tracks of a chat passed by in a row.
	int _queue = 0; // Counts the queues: what is late is of an older one.
	bool _radio = false;
	bool _loadingRest = false;
	base::flat_set<Key> _added; // By the autoplay.

	rpl::variable<State> _state;
	bool _restingHidden = false;
	bool _keepable = false; // Something was heard since the last stop.
	rpl::event_stream<> _restingChanges;
	rpl::event_stream<> _clipFrames;
	rpl::lifetime _clipLifetime;
	base::flat_set<TrackId> _gone;
	rpl::event_stream<> _goneChanges;

	base::flat_map<TrackId, File> _files;
	std::vector<Started> _playing; // The last one is current.
	Music::RequestId _fileRequestId = 0;
	base::Timer _fileRetryTimer;
	Fn<void()> _fileRetry;
	Music::RequestId _nextRequestId = 0;
	TrackId _nextRequested = 0;
	base::Timer _nextRetryTimer;
	Fn<void()> _nextRetry;
	Music::RequestId _radioRequestId = 0;

	std::optional<Before> _before;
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
