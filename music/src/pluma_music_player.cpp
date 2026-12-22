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
#include "media/player/media_player_instance.h"
#include "media/media_common.h"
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
constexpr auto kRestPage = 100;
constexpr auto kQueueLimit = 2000;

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
		release();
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
	}, _lifetime);
}

Player::~Player() = default;

Player *Player::Of(const AudioMsgId &id) {
	const auto document = id.audio();
	if (!document || !id.contextId()) {
		return nullptr;
	}
	const auto item = document->owner().message(id.contextId());
	return item ? Of(item) : nullptr;
}

Player *Player::Of(not_null<const HistoryItem*> item) {
	auto &player = item->history()->session().plumaMusic().player();
	return player.lookup(item->fullId()) ? &player : nullptr;
}

rpl::producer<> Player::QueueChanges() {
	return QueueChangesStream().events();
}

auto Player::lookup(FullMsgId itemId) -> Playing* {
	for (auto &entry : _playing) {
		if (entry.item->fullId() == itemId) {
			return &entry;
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

const Track *Player::current() const {
	const auto key = _order.current();
	const auto i = key ? _entries.find(*key) : end(_entries);
	return (i != end(_entries)) ? &i->second : nullptr;
}

bool Player::gone(const Track &track) const {
	return track.unavailable || _gone.contains(track.id);
}

rpl::producer<> Player::goneChanges() const {
	return _goneChanges.events();
}

bool Player::canPlay(const Track &track) const {
	return !gone(track);
}

bool Player::canPlayKey(Key key) const {
	const auto i = _entries.find(key);
	return (i != end(_entries)) && canPlay(i->second);
}

std::vector<PlayOrder::Key> Player::addEntries(std::vector<Track> tracks) {
	auto result = std::vector<Key>();
	result.reserve(tracks.size());
	for (auto &track : tracks) {
		result.push_back(++_lastKey);
		_entries.emplace(_lastKey, std::move(track));
	}
	return result;
}

void Player::play(std::vector<Track> tracks, int index, PlayOptions options) {
	Expects(index >= 0 && index < tracks.size());

	if (!canPlay(tracks[index])) {
		ShowError(Error::Gone);
		return;
	}
	++_queue;
	_entries.clear();
	_recovered = std::nullopt;
	_radio = options.radio;
	_music->cancel(base::take(_radioRequestId));
	auto keys = addEntries(std::move(tracks));
	const auto key = keys[index];
	_order.reset(std::move(keys), key);
	load(key, {
		.position = options.position,
		.step = options.anyTrack ? 1 : 0,
	});
	if (options.query && !options.nextOffset.isEmpty()) {
		loadRest(std::move(options), _queue);
	}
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
	if (!current()) {
		play({ track }, 0);
		return;
	}
	_order.insertNext(addEntries({ track }));
	QueueChangesStream().fire({});
	fetchNext();
}

void Player::append(const Track &track) {
	if (!current()) {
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
	_music->requestItems(query, options.nextOffset, kRestPage, [=](
			Items items) {
		if (queue != _queue || items.tracks.empty()) {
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
		}
	}, [](Error) {
		// The queue plays what it has; the list itself says what is wrong
		// when the person scrolls to there.
		LOG(("Music Error: the rest of a list did not load."));
	});
}

void Player::extendRadio() {
	const auto &listed = _order.listed();
	if (!_radio || _radioRequestId || !_order.current()) {
		return;
	}
	const auto i = ranges::find(listed, *_order.current());
	if (end(listed) - i > kRadioAhead + 1) {
		return;
	}
	const auto queue = _queue;
	const auto seed = _entries[listed.back()].id;
	_radioRequestId = _music->requestRadio(seed, [=](
			std::vector<Track> tracks) {
		_radioRequestId = 0;
		if (queue != _queue) {
			return;
		}
		auto known = base::flat_set<TrackId>();
		for (const auto &[key, track] : _entries) {
			known.emplace(track.id);
		}
		tracks.erase(ranges::remove_if(tracks, [&](const Track &track) {
			return known.contains(track.id);
		}), end(tracks));
		if (tracks.empty()) {
			return;
		}
		_order.append(addEntries(std::move(tracks)));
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
	_music->cancel(base::take(_fileRequestId));
	_fileRetryTimer.cancel();
	_order.setCurrent(key);
	_lastLoad = args;
	_position = args.position.value_or(0);
	const auto id = _entries[key].id;
	if (args.fresh) {
		_files.remove(id);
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
	const auto id = _entries[key].id;
	if (_nextRequested == id) {
		// It was being fetched ahead: from here it is asked for as current.
		cancelNext();
	}
	_fileRequestId = _music->requestTrackFile(id, [=](
			Track track,
			not_null<DocumentData*> document) {
		_fileRequestId = 0;
		_files.emplace_or_assign(id, File{ document, crl::now() });
		start(key, document, args);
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

void Player::fail(Key key, Load args, Error error) {
	ShowError(error);
	if (error == Error::Gone) {
		markGone(_entries[key].id);
		if (args.step && move(args.step)) {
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
	const auto track = _entries[key];
	const auto id = track.id;
	const auto user = _music->session().user();
	const auto history = user->owner().history(user);
	const auto item = history->makeMessage({
		.id = history->nextNonHistoryEntryId(),
		.flags = (MessageFlag::FakeHistoryItem | MessageFlag::HasFromId),
		.from = user->id,
		.date = base::unixtime::now(),
	}, document, TextWithEntities());
	_playing.push_back({ OwnedItem(item.get()), key, track, crl::now() });

	_state = State{ .id = id, .status = Status::Playing };
	_starting = true;
	const auto instance = Media::Player::instance();
	const auto audioId = AudioMsgId(document, item->fullId());
	if (args.position) {
		instance->playFrom(audioId, *args.position);
	} else {
		instance->play(audioId);
	}
	_starting = false;
	if (instance->getState(kSong).id.contextId() != item->fullId()) {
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
	for (auto i = begin(_playing); i != end(_playing);) {
		const auto last = (i + 1 == end(_playing));
		if (last || i->item->fullId() == current.contextId()) {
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
	const auto id = _entries[*next].id;
	if (knownFile(id)) {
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
	const auto media = item->media();
	const auto document = media ? media->document() : nullptr;
	if (!playing || !document) {
		done({});
		return;
	}
	const auto id = playing->track.id;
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
	const auto file = _files.find(playing->track.id);
	const auto fresh = (file != end(_files))
		&& (file->second.received > playing->started);
	const auto again = _recovered
		&& (_recovered->first == key)
		&& (position < _recovered->second + kRecoveredAfter);
	// Not from inside of the player, which is about to drop the stream.
	crl::on_main(this, [=] {
		if (_order.current() != key) {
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
		_entries.emplace(playing->key, playing->track);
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
	const auto now = State{ .id = playing->track.id, .status = status };
	if (_state.current() != now) {
		_state = now;
		fetchNext();
	}
	report();
}

void Player::handleStopped() {
	const auto status = state().status;
	if (status == Status::Playing || status == Status::Paused) {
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
	++_queue;
	_music->cancel(base::take(_fileRequestId));
	_fileRetryTimer.cancel();
	_music->cancel(base::take(_radioRequestId));
	cancelNext();
	_radio = false;
	_recovered = std::nullopt;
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
	const auto told = (status == Status::Playing)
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
