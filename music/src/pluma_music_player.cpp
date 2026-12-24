/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_player.h"

#include "base/random.h"
#include "base/unixtime.h"
#include "core/application.h"
#include "core/core_settings.h"
#include "data/data_document.h"
#include "data/data_file_origin.h"
#include "data/data_media_types.h"
#include "data/data_peer.h"
#include "data/data_session.h"
#include "data/data_user.h"
#include "history/history.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "media/audio/media_audio.h"
#include "media/streaming/media_streaming_common.h"
#include "media/streaming/media_streaming_instance.h"
#include "media/streaming/media_streaming_player.h"
#include "media/media_common.h"
#include "pluma_music/pluma_music_downloads.h"
#include "pluma_music/pluma_music_media.h"
#include "pluma_music/pluma_music_place.h"
#include "window/window_controller.h"

namespace PlumaMusic {
namespace {

// The server waits for a copy a while itself before it says that the track is
// being prepared.
constexpr auto kPreparingRetry = crl::time(1500);
constexpr auto kPreparingLimit = 3 * 60 * crl::time(1000);
// How long a document is played without being asked for anew: its reference
// and its copy on the server live longer.
constexpr auto kFileAge = 30 * 60 * crl::time(1000);
// What plays after its bytes stopped coming counts as mended after that.
constexpr auto kRecoveredAfter = 10 * crl::time(1000);
// More of a station is asked for when so many tracks are left.
constexpr auto kRadioAhead = 3;
constexpr auto kAutoplayKey = "pluma-music-autoplay";
constexpr auto kRestPage = 100;
constexpr auto kQueueLimit = 2000;
constexpr auto kPassedLimit = 50;

constexpr auto kSong = AudioMsgId::Type::Song;

[[nodiscard]] rpl::event_stream<> &QueueChangesStream() {
	static auto result = rpl::event_stream<>();
	return result;
}

[[nodiscard]] PlayOrder::Mode ToMode(Media::OrderMode mode) {
	switch (mode) {
	case Media::OrderMode::Default: return PlayOrder::Mode::Default;
	case Media::OrderMode::Reverse: return PlayOrder::Mode::Reverse;
	case Media::OrderMode::Shuffle: return PlayOrder::Mode::Shuffle;
	}
	Unexpected("Mode in ToMode.");
}

void ShowError(Error error) {
	if (const auto window = Core::App().activeWindow()) {
		window->showToast(PlayErrorText(error));
	}
}

} // namespace

Player::Player(not_null<Music*> music)
: _music(music)
, _order([](int bound) { return base::RandomIndex(bound); })
, _fileRetryTimer([=] { if (const auto retry = _fileRetry) retry(); })
, _nextRetryTimer([=] { if (const auto retry = _nextRetry) retry(); })
, _reportTimer([=] { report(); }) {
	const auto instance = Media::Player::instance();
	instance->updatedNotifier(
	) | rpl::filter([](const Media::Player::TrackState &state) {
		return (state.id.type() == kSong);
	}) | rpl::on_next([=](const Media::Player::TrackState &state) {
		handleUpdate(state);
	}, _lifetime);

	instance->tracksFinished(
	) | rpl::filter([](AudioMsgId::Type type) {
		return (type == kSong);
	}) | rpl::on_next([=] {
		handleStopped();
	}, _lifetime);

	instance->closePlayerRequests(
	) | rpl::on_next([=] {
		// The person closed it: the place waits for the next start.
		_restingHidden = true;
		release();
	}, _lifetime);

	_music->place().changes(
	) | rpl::on_next([=] {
		_restingChanges.fire({});
	}, _lifetime);
	_state.changes() | rpl::on_next([=] {
		_restingChanges.fire({});
	}, _lifetime);

	auto &settings = Core::App().settings();
	settings.playerOrderModeValue(
	) | rpl::on_next([=](Media::OrderMode mode) {
		_order.setMode(ToMode(mode));
		fetchNext();
	}, _lifetime);
	settings.playerRepeatModeValue(
	) | rpl::on_next([=](Media::RepeatMode mode) {
		_order.setRepeat(mode == Media::RepeatMode::All);
		fetchNext();
		extendRadio();
	}, _lifetime);
}

Player::~Player() = default;

Player *Player::Of(const AudioMsgId &id) {
	const auto result = Playing(id);
	const auto started = result ? result->lookup(id.contextId()) : nullptr;
	return (started && !started->entry.message) ? result : nullptr;
}

Player *Player::Playing(const AudioMsgId &id) {
	const auto document = id.audio();
	if (!document || !id.contextId()) {
		return nullptr;
	}
	auto &player = document->session().plumaMusic().player();
	const auto started = player.lookup(id.contextId());
	return (started && started->document == document) ? &player : nullptr;
}

Player *Player::Playing(not_null<const HistoryItem*> item) {
	auto &player = item->history()->session().plumaMusic().player();
	return player.lookup(item->fullId()) ? &player : nullptr;
}

const Track *Player::PlayingTrack(const AudioMsgId &id) {
	const auto player = Playing(id);
	return player ? &player->lookup(id.contextId())->entry.track : nullptr;
}

rpl::producer<> Player::QueueChanges() {
	return QueueChangesStream().events();
}

auto Player::lookup(FullMsgId itemId) -> Started* {
	// A message may have been played before: the last start is the live one.
	for (auto i = _playing.rbegin(); i != _playing.rend(); ++i) {
		if (i->id == itemId) {
			return &*i;
		}
	}
	return nullptr;
}

auto Player::state() const -> State {
	return _state.current();
}

auto Player::stateValue() const -> rpl::producer<State> {
	return _state.value();
}

auto Player::currentEntry() const -> const Entry* {
	const auto key = _order.current();
	const auto i = key ? _entries.find(*key) : end(_entries);
	return (i != end(_entries)) ? &i->second : nullptr;
}

const Track *Player::current() const {
	const auto entry = currentEntry();
	return entry ? &entry->track : nullptr;
}

bool Player::gone(const Track &track) const {
	// What is on the disk plays whatever became of its source.
	return (track.unavailable || _gone.contains(track.id))
		&& !_music->downloads().has(track.id);
}

rpl::producer<> Player::goneChanges() const {
	return _goneChanges.events();
}

bool Player::canPlay(const Track &track) const {
	return !gone(track);
}

bool Player::canPlayKey(Key key) const {
	const auto i = _entries.find(key);
	return (i != end(_entries)) && canPlay(i->second.track);
}

std::vector<PlayOrder::Key> Player::addEntries(std::vector<Track> tracks) {
	auto result = std::vector<Key>();
	result.reserve(tracks.size());
	for (auto &track : tracks) {
		result.push_back(++_lastKey);
		_entries.emplace(_lastKey, Entry{ .track = std::move(track) });
	}
	return result;
}

void Player::play(std::vector<Track> tracks, int index, PlayOptions options) {
	Expects(index >= 0 && index < tracks.size());

	if (!canPlay(tracks[index])) {
		ShowError(Error::Gone);
		return;
	}
	_before = std::nullopt;
	startOver();
	_radio = options.radio;
	auto keys = addEntries(std::move(tracks));
	const auto key = keys[index];
	_order.reset(std::move(keys), key);
	load(key, {
		.position = options.position,
		.step = options.anyTrack ? 1 : 0,
		.paused = options.paused,
	});
	if (options.query && !options.nextOffset.isEmpty()) {
		loadRest(std::move(options), _queue);
	}
}

void Player::startOver() {
	++_queue;
	_entries.clear();
	_recovered = std::nullopt;
	_radio = _loadingRest = false;
	_added.clear();
	_music->cancel(base::take(_radioRequestId));
}

void Player::toggleMessage(not_null<HistoryItem*> item) {
	const auto now = state();
	const auto entry = currentEntry();
	if (entry && entry->message == item->fullId()) {
		if (now.status == Status::Preparing) {
			cancelPreparing();
			return;
		} else if (now.status == Status::Playing
			|| now.status == Status::Paused) {
			Media::Player::instance()->playPause(kSong);
			return;
		}
	}
	playMessage(item, std::nullopt, 0);
}

bool Player::PlayMessage(
		not_null<HistoryItem*> item,
		Media::Player::PlaylistContext context,
		int step) {
	const auto media = MessageMedia::Of(item);
	if (!media || !media->track()) {
		return false;
	}
	item->history()->session().plumaMusic().player().playMessage(
		item,
		context,
		step);
	return true;
}

FullMsgId Player::Awaited(not_null<History*> history) {
	const auto &player = history->session().plumaMusic().player();
	const auto id = player.awaitedMessage();
	const auto item = history->owner().message(id);
	return (item && item->history()->migrateToOrMe() == history)
		? id
		: FullMsgId();
}

void Player::playMessage(
		not_null<HistoryItem*> item,
		std::optional<Media::Player::PlaylistContext> context,
		int step) {
	const auto media = MessageMedia::Of(item);
	const auto track = media ? media->track() : nullptr;
	if (!track) {
		return;
	}
	_before = std::nullopt;
	startOver();
	const auto key = ++_lastKey;
	_entries.emplace(key, Entry{
		.track = *track,
		.message = item->fullId(),
		.context = context,
	});
	_order.reset({ key }, key);
	const auto startFrom = media->startFrom();
	const auto args = Load{
		.position = (startFrom
			? std::make_optional(startFrom * crl::time(1000))
			: std::nullopt),
		.step = step,
	};
	if (canPlay(*track)) {
		load(key, args);
	} else {
		_lastLoad = args;
		_state = State{ .id = track->id, .status = Status::Preparing };
		fail(key, args, Error::Gone);
	}
}

FullMsgId Player::awaitedMessage() const {
	return (state().status == Status::Preparing)
		? currentMessage()
		: FullMsgId();
}

FullMsgId Player::currentMessage() const {
	const auto entry = currentEntry();
	return entry ? entry->message : FullMsgId();
}

void Player::tryMoment(const Track &track, crl::time position) {
	const auto now = current();
	const auto status = state().status;
	if (now && now->id == track.id) {
		if (status == Status::Preparing) {
			// It starts from where the line is by then.
			_position = position;
			_lastLoad.position = position;
			return;
		} else if (status == Status::Playing || status == Status::Paused) {
			seek(position);
			return;
		}
	} else if (_before && _before->order) {
		const auto &entries = _before->entries;
		const auto key = _before->order->current();
		const auto i = key ? entries.find(*key) : end(entries);
		if (i != end(entries) && i->second.track.id == track.id) {
			// Back at what played before the trial: it is rewound for real
			// and there is nothing left to bring back.
			_before->position = position;
			_before->paused = false;
			endTrial();
			return;
		}
	}
	if (!canPlay(track)) {
		ShowError(Error::Gone);
		return;
	}
	auto before = base::take(_before);
	if (!before) {
		const auto instance = Media::Player::instance();
		const auto other = instance->getState(kSong);
		before = Before();
		if (now && status != Status::Idle && status != Status::Failed) {
			before->entries = _entries;
			before->order = _order;
			before->radio = _radio;
			before->position = _position;
			before->paused = (status == Status::Paused);
		} else if (other.id
			&& !Media::Player::IsStoppedOrStopping(other.state)) {
			before->other = other.id;
			before->otherSession = base::make_weak(
				&other.id.audio()->session());
			before->context = instance->playlistContext(kSong);
			before->position = (other.frequency > 0)
				? ((other.position * crl::time(1000)) / other.frequency)
				: 0;
			before->paused = Media::Player::IsPausedOrPausing(other.state);
		}
	}
	startOver();
	_before = std::move(before);
	const auto keys = addEntries({ track });
	_order.reset(keys, keys.front());
	load(keys.front(), { .position = position });
}

void Player::endTrial() {
	auto before = base::take(_before);
	if (!before) {
		return;
	}
	startOver();
	const auto instance = Media::Player::instance();
	if (before->order && before->order->current()) {
		_entries = std::move(before->entries);
		_order = std::move(*before->order);
		_radio = before->radio;
		// The buttons of the bar may have changed the order meanwhile.
		auto &settings = Core::App().settings();
		_order.setMode(ToMode(settings.playerOrderMode()));
		_order.setRepeat(
			settings.playerRepeatMode() == Media::RepeatMode::All);
		load(*_order.current(), {
			.position = before->position,
			.paused = before->paused,
		});
	} else if (before->other && before->otherSession) {
		_order.reset({}, std::nullopt);
		_state = State();
		cancelNext();
		_music->cancel(base::take(_fileRequestId));
		_fileRetryTimer.cancel();
		instance->playFrom(
			before->other,
			before->position,
			before->context);
		if (before->paused) {
			instance->pause(kSong);
		}
	} else {
		// Silence: the bar goes, as it was not there.
		instance->stopAndClose();
	}
}

bool Player::trying() const {
	return _before.has_value();
}

std::optional<Track> Player::listened() const {
	if (_before) {
		const auto key = _before->order
			? _before->order->current()
			: std::nullopt;
		const auto i = key
			? _before->entries.find(*key)
			: end(_before->entries);
		return (i != end(_before->entries))
			? i->second.track
			: std::optional<Track>();
	}
	const auto status = state().status;
	const auto now = current();
	return (now && status != Status::Idle && status != Status::Failed)
		? *now
		: std::optional<Track>();
}

crl::time Player::listenedPosition() const {
	return _before ? _before->position : _position;
}

bool Player::free() const {
	const auto other = Media::Player::instance()->getState(kSong);
	return !_order.current()
		&& (!other.id || Media::Player::IsStoppedOrStopping(other.state));
}

const Place *Player::resting() const {
	const auto &place = _music->place().current();
	return (free() && !_restingHidden && place && place->track())
		? &*place
		: nullptr;
}

rpl::producer<> Player::restingChanges() const {
	return _restingChanges.events();
}

void Player::hideResting() {
	_restingHidden = true;
	_restingChanges.fire({});
}

void Player::askPlace() {
	_music->place().ask(crl::guard(this, [=] { return free(); }));
}

void Player::resume(int offset, bool paused) {
	const auto place = resting();
	if (!place) {
		return;
	}
	const auto queue = place->queue;
	const auto index = place->index + offset;
	if (index < 0 || index >= int(queue.size())) {
		return;
	}
	play(queue, index, {
		.position = (offset
			? std::optional<crl::time>()
			: TakeOver(
				place->position * crl::time(1000),
				queue[index].duration * crl::time(1000))),
		.anyTrack = (offset != 0),
		.paused = paused,
	});
}

void Player::keepPlace(bool stopped) {
	const auto now = current();
	if (_before || !now) {
		return;
	}
	auto tracks = std::vector<Track>();
	auto index = 0;
	for (const auto key : _order.playing()) {
		const auto i = _entries.find(key);
		if (i != end(_entries)) {
			if (key == _order.current()) {
				index = int(tracks.size());
			}
			tracks.push_back(i->second.track);
		}
	}
	_music->place().keep(tracks, index, int(_position / 1000), stopped);
}

bool Player::watching() const {
	return clip() != nullptr;
}

Media::Streaming::Instance *Player::clip() const {
	const auto instance = Media::Player::instance();
	return (state().id && Playing(instance->getState(kSong).id) == this)
		? instance->plumaClip()
		: nullptr;
}

rpl::producer<> Player::clipFrames() const {
	return _clipFrames.events();
}

void Player::watch(not_null<DocumentData*> clip) {
	const auto key = _order.current();
	const auto status = state().status;
	if (!key
		|| _playing.empty()
		|| _playing.back().key != *key
		|| (status != Status::Playing && status != Status::Paused)) {
		return;
	}
	const auto &playing = _playing.back();
	const auto instance = Media::Player::instance();
	const auto position = TakeOver(_position, clip->duration());
	_starting = true;
	const auto started = instance->plumaPlayClip(
		AudioMsgId(playing.document, playing.id),
		clip,
		position);
	if (started && status == Status::Paused) {
		instance->pause(kSong);
	}
	_starting = false;
	if (!started) {
		if (const auto window = Core::App().activeWindow()) {
			window->showToast(
				tr::lng_pluma_music_clip_unavailable(tr::now));
		}
		return;
	}
	_position = position;
	_clipLifetime.destroy();
	instance->plumaClip()->player().updates(
	) | rpl::on_next_error([=](Media::Streaming::Update &&update) {
		if (v::is<Media::Streaming::UpdateVideo>(update.data)
			|| v::is<Media::Streaming::Information>(update.data)) {
			// The sound goes on when nobody shows the picture.
			if (const auto now = this->clip()) {
				now->markFrameShown();
			}
			_clipFrames.fire({});
		}
	}, [](Media::Streaming::Error &&) {
		// The app's player tells of it (streamFailed).
	}, _clipLifetime);
	QueueChangesStream().fire({});
}

void Player::stopWatching() {
	const auto key = _order.current();
	const auto now = current();
	if (!key || !now || !watching()) {
		return;
	}
	const auto paused = (state().status == Status::Paused);
	load(*key, {
		.position = TakeOver(_position, now->duration * crl::time(1000)),
		.paused = paused,
	});
}

void Player::seek(crl::time position) {
	const auto status = state().status;
	if (status == Status::Preparing) {
		_position = position;
		_lastLoad.position = position;
		return;
	}
	const auto length = duration();
	if (length > 0) {
		_position = position;
		const auto instance = Media::Player::instance();
		const auto progress = position / float64(length);
		if (status == Status::Paused) {
			// Another moment of a paused track is not a wish to hear it.
			instance->updateSeeking(kSong, progress);
			instance->cancelSeeking(kSong);
			_keepable = true;
		} else {
			instance->finishSeeking(kSong, progress);
		}
	}
}

crl::time Player::position() const {
	return _position;
}

crl::time Player::duration() const {
	const auto now = Media::Player::instance()->getState(kSong);
	if (now.frequency > 0
		&& now.length > 0
		&& now.length != Media::kTimeUnknown
		&& Playing(now.id) == this
		&& state().status != Status::Preparing) {
		return (now.length * crl::time(1000)) / now.frequency;
	}
	const auto track = current();
	return track ? (track->duration * crl::time(1000)) : 0;
}

std::vector<Player::Upcoming> Player::upcoming() const {
	auto result = std::vector<Upcoming>();
	for (const auto key : _order.upcoming()) {
		const auto i = _entries.find(key);
		if (i != end(_entries)) {
			result.push_back({ key, i->second.track });
		}
	}
	return result;
}

void Player::jumpTo(int key) {
	if (_entries.contains(key)) {
		_recovered = std::nullopt;
		load(key, { .step = 1 });
	}
}

void Player::removeUpcoming(int key) {
	if (_order.current() != key && _entries.remove(key)) {
		_order.remove(key);
		QueueChangesStream().fire({});
		fetchNext();
	}
}

void Player::moveUpcoming(int key, int before) {
	if (_order.move(key, before ? std::make_optional(before) : std::nullopt)) {
		QueueChangesStream().fire({});
		fetchNext();
	}
}

bool Player::isRadio() const {
	return _radio;
}

void Player::playAll(
		std::vector<Track> tracks,
		bool shuffled,
		PlayOptions options) {
	if (tracks.empty()) {
		return;
	}
	if (shuffled) {
		for (auto i = int(tracks.size()) - 1; i > 0; --i) {
			std::swap(tracks[i], tracks[base::RandomIndex(i + 1)]);
		}
	}
	const auto i = ranges::find_if(tracks, [&](const Track &track) {
		return canPlay(track);
	});
	if (i == end(tracks)) {
		ShowError(Error::Gone);
		return;
	}
	const auto index = int(i - begin(tracks));
	options.anyTrack = true;
	play(std::move(tracks), index, std::move(options));
}

void Player::toggle(std::vector<Track> tracks, int index, PlayOptions options) {
	Expects(index >= 0 && index < tracks.size());

	const auto now = state();
	if (now.id == tracks[index].id) {
		if (now.status == Status::Preparing) {
			cancelPreparing();
			return;
		} else if (now.status == Status::Playing
			|| now.status == Status::Paused) {
			Media::Player::instance()->playPause(kSong);
			return;
		}
	}
	play(std::move(tracks), index, std::move(options));
}

void Player::playNext(const Track &track) {
	if (!current() || currentMessage()) {
		play({ track }, 0);
		return;
	}
	_order.insertNext(addEntries({ track }));
	QueueChangesStream().fire({});
	fetchNext();
}

void Player::append(const Track &track) {
	if (!current() || currentMessage()) {
		play({ track }, 0);
		return;
	}
	_order.append(addEntries({ track }));
	QueueChangesStream().fire({});
	fetchNext();
}

void Player::startRadio(TrackId seed, std::optional<Track> first) {
	const auto queue = ++_queue;
	_music->cancel(base::take(_radioRequestId));
	_radioRequestId = _music->requestRadio(seed, [=](
			std::vector<Track> tracks) {
		_radioRequestId = 0;
		if (queue != _queue) {
			return;
		}
		if (first) {
			tracks.erase(
				ranges::remove(tracks, first->id, &Track::id),
				end(tracks));
			if (!tracks.empty()) {
				tracks.insert(begin(tracks), *first);
			}
		}
		if (tracks.empty()) {
			if (const auto window = Core::App().activeWindow()) {
				window->showToast(tr::lng_pluma_music_radio_empty(tr::now));
			}
			return;
		}
		playAll(std::move(tracks), false, { .radio = true });
	}, [=](Error error) {
		_radioRequestId = 0;
		if (queue == _queue) {
			ShowError(error);
		}
	});
}

void Player::loadRest(PlayOptions options, int queue) {
	const auto query = *options.query;
	_loadingRest = true;
	_music->requestItems(query, options.nextOffset, kRestPage, [=](
			Items items) {
		if (queue != _queue) {
			return;
		}
		_loadingRest = false;
		if (items.tracks.empty()) {
			extendRadio();
			return;
		}
		_order.append(addEntries(std::move(items.tracks)));
		QueueChangesStream().fire({});
		fetchNext();
		if (!items.nextOffset.isEmpty() && _entries.size() < kQueueLimit) {
			loadRest({
				.query = query,
				.nextOffset = items.nextOffset,
			}, queue);
		} else {
			extendRadio();
		}
	}, [=](Error) {
		// The queue plays what it has; the list itself says what is wrong
		// when the person scrolls to there.
		LOG(("Music Error: the rest of a list did not load."));
		if (queue == _queue) {
			_loadingRest = false;
			extendRadio();
		}
	});
}

bool Player::Autoplay() {
	return Core::App().settings().readPref<bool>(kAutoplayKey, true);
}

void Player::setAutoplay(bool autoplay) {
	if (Autoplay() == autoplay) {
		return;
	}
	Core::App().settings().writePref<bool>(kAutoplayKey, autoplay);
	Core::App().saveSettingsDelayed();
	if (autoplay) {
		extendRadio();
	} else {
		// What it added goes with it, but for what plays already.
		for (const auto key : _order.upcoming()) {
			if (_added.contains(key)) {
				_order.remove(key);
				_entries.remove(key);
			}
		}
		_added.clear();
		fetchNext();
	}
	QueueChangesStream().fire({});
}

bool Player::needsMore() const {
	const auto now = _order.current();
	if (!now) {
		return false;
	} else if (_radio) {
		const auto &listed = _order.listed();
		const auto i = ranges::find(listed, *now);
		return (end(listed) - i <= kRadioAhead + 1);
	}
	// A queue goes on by itself after its last track. The music of a chat
	// ends with the chat, and a repeated queue does not end.
	const auto &settings = Core::App().settings();
	return Autoplay()
		&& !_loadingRest
		&& !_before
		&& !currentMessage()
		&& (settings.playerRepeatMode() == Media::RepeatMode::None)
		&& (settings.playerOrderMode() != Media::OrderMode::Reverse)
		&& _order.upcoming().empty();
}

void Player::extendRadio() {
	if (_radioRequestId || !needsMore()) {
		return;
	}
	const auto queue = _queue;
	const auto radio = _radio;
	const auto last = radio ? _order.listed().back() : *_order.current();
	const auto seed = _entries[last].track.id;
	_radioRequestId = _music->requestRadio(seed, [=](
			std::vector<Track> tracks) {
		_radioRequestId = 0;
		if (queue != _queue || (!radio && !needsMore())) {
			return;
		}
		auto known = base::flat_set<TrackId>();
		for (const auto &[key, entry] : _entries) {
			known.emplace(entry.track.id);
		}
		tracks.erase(ranges::remove_if(tracks, [&](const Track &track) {
			return known.contains(track.id);
		}), end(tracks));
		if (tracks.empty()) {
			return;
		}
		const auto keys = addEntries(std::move(tracks));
		if (!radio) {
			for (const auto key : keys) {
				_added.emplace(key);
			}
		}
		_order.append(keys);
		QueueChangesStream().fire({});
		fetchNext();
	}, [=](Error) {
		// The next track asks again.
		_radioRequestId = 0;
		LOG(("Music Error: a station did not go on."));
	});
}

const Player::File *Player::knownFile(TrackId id) const {
	const auto i = _files.find(id);
	return (i != end(_files) && crl::now() - i->second.received < kFileAge)
		? &i->second
		: nullptr;
}

void Player::load(Key key, Load args) {
	_clipLifetime.destroy();
	_music->cancel(base::take(_fileRequestId));
	_fileRetryTimer.cancel();
	_order.setCurrent(key);
	_lastLoad = args;
	_position = args.position.value_or(0);
	const auto id = _entries[key].track.id;
	if (args.fresh) {
		_files.remove(id);
	} else if (const auto saved = _music->downloads().document(id)) {
		start(key, saved, args);
		return;
	}
	if (const auto file = knownFile(id)) {
		start(key, file->document, args);
		return;
	}
	pauseOther();
	_state = State{ .id = id, .status = Status::Preparing };
	report();
	QueueChangesStream().fire({});
	requestFile(key, args, crl::now() + kPreparingLimit);
}

void Player::requestFile(Key key, Load args, crl::time till) {
	const auto id = _entries[key].track.id;
	if (_nextRequested == id) {
		// It was being fetched ahead: from here it is asked for as current.
		cancelNext();
	}
	_fileRequestId = _music->requestTrackFile(id, [=](
			Track track,
			not_null<DocumentData*> document) {
		_fileRequestId = 0;
		_files.emplace_or_assign(id, File{ document, crl::now() });
		applyKnown(track);
		// The place may have been moved while the server prepared it.
		auto now = args;
		now.position = _lastLoad.position;
		start(key, document, now);
	}, [=](Error error) {
		_fileRequestId = 0;
		if (error == Error::Preparing && crl::now() < till) {
			_fileRetry = [=] { requestFile(key, args, till); };
			_fileRetryTimer.callOnce(kPreparingRetry);
		} else {
			fail(key, args, error);
		}
	});
}

void Player::applyKnown(const Track &track) {
	// Whether it has a clip is found out when it is first played, and the
	// lists were got before that.
	auto changed = false;
	for (auto &[key, entry] : _entries) {
		auto &known = entry.track;
		if (known.id == track.id
			&& (known.hasClip != track.hasClip
				|| known.hasLyrics != track.hasLyrics)) {
			known.hasClip = track.hasClip;
			known.hasLyrics = track.hasLyrics;
			changed = true;
		}
	}
	if (changed) {
		QueueChangesStream().fire({});
	}
}

void Player::fail(Key key, Load args, Error error) {
	ShowError(error);
	if (error == Error::Gone) {
		markGone(_entries[key].track.id);
		if (_entries[key].message) {
			const auto instance = Media::Player::instance();
			if (args.step
				&& ++_passed < kPassedLimit
				&& (args.step > 0
					? instance->next(kSong)
					: instance->previous(kSong))) {
				return;
			}
			_passed = 0;
		} else if (args.step && move(args.step)) {
			return;
		}
	}
	setFailed(error);
}

void Player::markGone(TrackId id) {
	if (_gone.emplace(id).second) {
		_goneChanges.fire({});
		QueueChangesStream().fire({});
	}
}

void Player::start(
		Key key,
		not_null<DocumentData*> document,
		Load args) {
	const auto entry = _entries[key];
	const auto id = entry.track.id;
	auto item = OwnedItem();
	auto itemId = entry.message;
	if (!itemId) {
		const auto user = _music->session().user();
		const auto history = user->owner().history(user);
		item = OwnedItem(history->makeMessage({
			.id = history->nextNonHistoryEntryId(),
			.flags = (MessageFlag::FakeHistoryItem | MessageFlag::HasFromId),
			.from = user->id,
			.date = base::unixtime::now(),
		}, document, TextWithEntities()).get());
		itemId = item->fullId();
	} else if (!_music->session().data().message(itemId)) {
		// Deleted while its track was prepared.
		_state = State();
		report();
		return;
	}
	_passed = 0;
	_playing.push_back({
		.item = std::move(item),
		.id = itemId,
		.document = document,
		.key = key,
		.entry = entry,
		.started = crl::now(),
	});

	_restingHidden = false;
	_state = State{ .id = id, .status = Status::Playing };
	_starting = true;
	const auto instance = Media::Player::instance();
	const auto audioId = AudioMsgId(document, itemId);
	if (args.position) {
		instance->playFrom(audioId, *args.position, entry.context);
	} else {
		instance->play(audioId, entry.context);
	}
	if (args.paused) {
		instance->pause(kSong);
		_state = State{ .id = id, .status = Status::Paused };
	}
	_starting = false;
	if (instance->getState(kSong).id.contextId() != itemId) {
		// The app's player cannot read this document.
		fail(key, args, Error::Failed);
		return;
	}
	report();
	QueueChangesStream().fire({});

	// Not from inside of the player, which may still look at the old one.
	crl::on_main(this, [=] {
		destroyOldItems();
		fetchNext();
		extendRadio();
	});
}

void Player::destroyOldItems() {
	const auto current = Media::Player::instance()->current(kSong);
	const auto now = lookup(current.contextId());
	const auto keep = now ? now->key : Key();
	for (auto i = begin(_playing); i != end(_playing);) {
		const auto last = (i + 1 == end(_playing));
		if (last || i->key == keep) {
			++i;
		} else {
			i = _playing.erase(i);
		}
	}
}

void Player::pauseOther() {
	const auto instance = Media::Player::instance();
	const auto state = instance->getState(kSong);
	if (!Media::Player::IsStoppedOrStopping(state.state)
		&& !Media::Player::IsPausedOrPausing(state.state)) {
		instance->pause(kSong);
	}
}

void Player::fetchNext() {
	const auto status = state().status;
	const auto next = _order.step(1, [=](Key key) {
		return canPlayKey(key);
	});
	if (!next || (status != Status::Playing && status != Status::Paused)) {
		cancelNext();
		return;
	}
	const auto id = _entries[*next].track.id;
	if (_music->downloads().has(id) || knownFile(id)) {
		cancelNext();
	} else if (_nextRequested != id) {
		cancelNext();
		_nextRequested = id;
		requestNext(id, crl::now() + kPreparingLimit);
	}
}

void Player::requestNext(TrackId id, crl::time till) {
	_nextRequestId = _music->requestTrackFile(id, [=](
			Track track,
			not_null<DocumentData*> document) {
		_nextRequestId = 0;
		_nextRequested = 0;
		_files.emplace_or_assign(id, File{ document, crl::now() });
	}, [=](Error error) {
		_nextRequestId = 0;
		if (error == Error::Preparing && crl::now() < till) {
			_nextRetry = [=] { requestNext(id, till); };
			_nextRetryTimer.callOnce(kPreparingRetry);
			return;
		}
		_nextRequested = 0;
		if (error == Error::Gone) {
			// Passed by without a word; the list shows it as lost.
			markGone(id);
			fetchNext();
		}
	});
}

void Player::cancelNext() {
	_nextRequested = 0;
	_nextRetryTimer.cancel();
	_music->cancel(base::take(_nextRequestId));
}

void Player::cancelPreparing() {
	if (state().status != Status::Preparing) {
		return;
	}
	_music->cancel(base::take(_fileRequestId));
	_fileRetryTimer.cancel();
	_state = State();
	report();
}

void Player::retry() {
	const auto key = _order.current();
	if (key && state().status == Status::Failed) {
		load(*key, _lastLoad);
	}
}

void Player::playPause() {
	const auto key = _order.current();
	switch (state().status) {
	case Status::Preparing: cancelPreparing(); break;
	case Status::Playing:
	case Status::Paused: Media::Player::instance()->playPause(kSong); break;
	case Status::Failed: retry(); break;
	case Status::Idle: {
		if (key) {
			load(*key, {});
		} else {
			resume();
		}
	} break;
	}
}

bool Player::canMove(int delta) const {
	return _order.step(delta, [=](Key key) {
		return canPlayKey(key);
	}).has_value();
}

bool Player::move(int delta) {
	const auto key = _order.step(delta, [=](Key key) {
		return canPlayKey(key);
	});
	if (!key) {
		return false;
	}
	_recovered = std::nullopt;
	load(*key, { .step = (delta > 0) ? 1 : -1 });
	return true;
}

void Player::refreshFileReference(
		not_null<HistoryItem*> item,
		FnMut<void(const Data::UpdatedFileReferences &)> done) {
	const auto playing = lookup(item->fullId());
	if (!playing) {
		done({});
		return;
	}
	const auto document = playing->document;
	const auto id = playing->entry.track.id;
	const auto finish = std::make_shared<
		FnMut<void(const Data::UpdatedFileReferences &)>>(std::move(done));
	_music->requestTrackFile(id, [=](
			Track track,
			not_null<DocumentData*> fresh) {
		_files.emplace_or_assign(id, File{ fresh, crl::now() });
		auto references = Data::UpdatedFileReferences();
		if (fresh == document) {
			references.data.emplace(
				Data::DocumentFileLocationId{ fresh->id },
				fresh->fileReference());
		}
		// The server may have dropped the copy meanwhile: then it gives a
		// new document, the bytes of the old one end here (streamFailed),
		// and the track goes on from its place with the new one.
		(*finish)(references);
	}, [=](Error error) {
		_files.remove(id);
		(*finish)({});
	});
}

void Player::streamFailed(FullMsgId itemId) {
	const auto playing = lookup(itemId);
	if (!playing || playing->key != _order.current()) {
		return;
	}
	const auto key = playing->key;
	const auto position = _position;
	const auto clip = watching();
	const auto file = _files.find(playing->entry.track.id);
	const auto fresh = (file != end(_files))
		&& (file->second.received > playing->started);
	const auto again = _recovered
		&& (_recovered->first == key)
		&& (position < _recovered->second + kRecoveredAfter);
	// Not from inside of the player, which is about to drop the stream.
	crl::on_main(this, [=] {
		if (_order.current() != key) {
			return;
		} else if (clip) {
			// Its sound goes on from the same second.
			if (const auto window = Core::App().activeWindow()) {
				window->showToast(
					tr::lng_pluma_music_clip_unavailable(tr::now));
			}
			const auto now = current();
			load(key, { .position = TakeOver(
				position,
				now ? (now->duration * crl::time(1000)) : 0) });
			return;
		} else if (again) {
			_lastLoad = { .position = position, .fresh = true };
			ShowError(Error::Failed);
			setFailed(Error::Failed);
			return;
		}
		_recovered = std::pair(key, position);
		load(key, { .position = position, .fresh = !fresh });
	});
}

void Player::handleUpdate(const Media::Player::TrackState &update) {
	using namespace Media::Player;
	if (_starting) {
		return;
	}
	const auto playing = lookup(update.id.contextId());
	if (!playing) {
		if (!IsStoppedOrStopping(update.state)
			&& !IsPausedOrPausing(update.state)
			&& state().id) {
			// Another song took the app's player.
			release();
		}
		return;
	} else if (!_order.current()) {
		if (IsStoppedOrStopping(update.state)) {
			return;
		}
		// The bar was closed, and the media keys started its track again.
		_entries.emplace(playing->key, playing->entry);
		_order.reset({ playing->key }, playing->key);
	} else if (playing->key != _order.current()) {
		if (state().status == Status::Preparing
			&& update.state == Media::Player::State::Playing) {
			// The track before was started again, from the bar over the
			// chats, while the next one was awaited.
			_music->cancel(base::take(_fileRequestId));
			_fileRetryTimer.cancel();
			_order.setCurrent(playing->key);
		} else {
			return;
		}
	}
	if (IsStopped(update.state)) {
		// Its end: the next one starts, or tracksFinished() says that there
		// is none.
		return;
	}
	if (update.frequency > 0 && update.position >= 0) {
		_position = (update.position * crl::time(1000)) / update.frequency;
	}
	const auto status = IsPausedOrPausing(update.state)
		? Status::Paused
		: Status::Playing;
	const auto now = State{ .id = playing->entry.track.id, .status = status };
	const auto stopped = (status == Status::Paused)
		&& (_state.current().status == Status::Playing);
	if (_state.current() != now) {
		_state = now;
		fetchNext();
	}
	if (status == Status::Playing || stopped) {
		keepPlace(stopped);
		_keepable = (status == Status::Playing);
	}
	report();
}

void Player::handleStopped() {
	const auto status = state().status;
	if (status == Status::Playing || status == Status::Paused) {
		if (base::take(_keepable)) {
			// Heard to its end, or cut short by the end of the session: the
			// place is where it was left then.
			const auto now = current();
			_position = TakeOver(
				_position,
				now ? (now->duration * crl::time(1000)) : 0);
			keepPlace(true);
		}
		_position = 0;
		_state = State();
		report();
	}
}

void Player::setFailed(Error error) {
	_state = State{
		.id = state().id,
		.status = Status::Failed,
		.error = error,
	};
	report();
}

void Player::release() {
	if (base::take(_keepable)) {
		// The last second stays.
		keepPlace(true);
	}
	_clipLifetime.destroy();
	++_queue;
	_music->cancel(base::take(_fileRequestId));
	_fileRetryTimer.cancel();
	_music->cancel(base::take(_radioRequestId));
	cancelNext();
	_radio = _loadingRest = false;
	_added.clear();
	_recovered = std::nullopt;
	_before = std::nullopt;
	_entries.clear();
	_order.reset({}, std::nullopt);
	_state = State();
	report();
	crl::on_main(this, [=] {
		destroyOldItems();
	});
}

void Player::clear() {
	release();
	_files.clear();
	_playing.clear();
	_reportTimer.cancel();
}

void Player::report() {
	using Told = PlaybackReport::State;
	const auto now = crl::now();
	const auto id = state().id;
	const auto status = state().status;
	// While the next one is prepared the one before is over. A file at hand
	// follows at once, and the server is told of the new track alone.
	// What is tried in the window that sends it is not listened to.
	const auto told = _before
		? Told::Stopped
		: (status == Status::Playing)
		? Told::Playing
		: (status == Status::Paused)
		? Told::Paused
		: Told::Stopped;
	_report.update({ (told == Told::Stopped) ? 0 : id, told }, now);
	if (const auto said = _report.take(now)) {
		sendReport(*said);
	}
	if (const auto due = _report.dueAt()) {
		_reportTimer.callOnce(std::max(*due - now, crl::time(1)));
	} else {
		_reportTimer.cancel();
	}
}

void Player::sendReport(PlaybackReport::Said said) {
	_music->reportPlayback(said, int(_position / 1000), [=](
			crl::time wait) {
		_report.refused(said, crl::now() + wait);
		report();
	});
}

} // namespace PlumaMusic
