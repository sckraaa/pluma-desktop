/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include <algorithm>
#include <cstdint>
#include <functional>
#include <optional>
#include <vector>

namespace PlumaMusic {

// The order the tracks of a queue play in. Standard library only: its test
// (music/tests) is compiled alone, without the app.
//
// An entry is a place in the queue by its own key, so that one track may be
// there twice. The queue keeps its own order next to the playing one: with
// the shuffle turned off again it goes on from the current track as listed.
class PlayOrder final {
public:
	using Key = std::int32_t;
	enum class Mode {
		Default,
		Reverse,
		Shuffle,
	};
	// A number in [0, bound).
	using Random = std::function<int(int bound)>;
	using CanPlay = std::function<bool(Key)>;

	explicit PlayOrder(Random random) : _random(std::move(random)) {
	}

	void reset(std::vector<Key> keys, std::optional<Key> current) {
		_listed = std::move(keys);
		_current = std::move(current);
		rebuild();
	}

	void setMode(Mode mode) {
		if (_mode != mode) {
			_mode = mode;
			rebuild();
		}
	}

	void setRepeat(bool repeat) {
		_repeat = repeat;
	}

	void setCurrent(Key key) {
		_current = key;
	}

	[[nodiscard]] std::optional<Key> current() const {
		return _current;
	}

	[[nodiscard]] const std::vector<Key> &listed() const {
		return _listed;
	}

	// All of them in the order they play.
	[[nodiscard]] const std::vector<Key> &playing() const {
		return _playing;
	}

	// At the end of the queue.
	void append(const std::vector<Key> &keys) {
		_listed.insert(_listed.end(), keys.begin(), keys.end());
		if (_mode == Mode::Reverse) {
			_playing.insert(_playing.begin(), keys.rbegin(), keys.rend());
			return;
		}
		auto added = keys;
		if (_mode == Mode::Shuffle) {
			shuffle(added);
		}
		_playing.insert(_playing.end(), added.begin(), added.end());
	}

	// Right after the current one, whatever the mode.
	void insertNext(const std::vector<Key> &keys) {
		insertAfterCurrent(_listed, keys);
		insertAfterCurrent(_playing, keys);
	}

	// What is after the current one, in the order it plays.
	[[nodiscard]] std::vector<Key> upcoming() const {
		const auto now = _current ? find(_playing, *_current) : -1;
		return (now >= 0)
			? std::vector<Key>(_playing.begin() + now + 1, _playing.end())
			: std::vector<Key>();
	}

	void remove(Key key) {
		_listed.erase(
			std::remove(_listed.begin(), _listed.end(), key),
			_listed.end());
		_playing.erase(
			std::remove(_playing.begin(), _playing.end(), key),
			_playing.end());
	}

	// Moves an upcoming entry before another one, or to the end. What the
	// person sees is the order it plays in; without the shuffle the queue
	// itself is changed the same.
	bool move(Key key, std::optional<Key> before) {
		const auto now = _current ? find(_playing, *_current) : -1;
		const auto from = find(_playing, key);
		const auto to = before
			? find(_playing, *before)
			: int(_playing.size());
		if (from <= now || to <= now || from == to) {
			return false;
		}
		_playing.erase(_playing.begin() + from);
		_playing.insert(
			_playing.begin() + (to > from ? to - 1 : to),
			key);
		if (_mode == Mode::Default) {
			_listed = _playing;
		} else if (_mode == Mode::Reverse) {
			_listed.assign(_playing.rbegin(), _playing.rend());
		}
		return true;
	}

	// The entry one step forward or back that can play; none at the end of a
	// queue that is not repeated, and never the current one again.
	[[nodiscard]] std::optional<Key> step(
			int delta,
			const CanPlay &canPlay) const {
		const auto count = int(_playing.size());
		const auto now = _current ? find(_playing, *_current) : -1;
		if (now < 0 || !delta) {
			return std::nullopt;
		}
		const auto by = (delta > 0) ? 1 : -1;
		for (auto i = 1; i < count; ++i) {
			auto index = now + by * i;
			if (index < 0 || index >= count) {
				if (!_repeat) {
					return std::nullopt;
				}
				index = (index + count) % count;
			}
			if (canPlay(_playing[index])) {
				return _playing[index];
			}
		}
		return std::nullopt;
	}

private:
	[[nodiscard]] static int find(const std::vector<Key> &list, Key key) {
		const auto i = std::find(list.begin(), list.end(), key);
		return (i != list.end()) ? int(i - list.begin()) : -1;
	}

	void insertAfterCurrent(
			std::vector<Key> &list,
			const std::vector<Key> &keys) const {
		const auto now = _current ? find(list, *_current) : -1;
		list.insert(list.begin() + (now + 1), keys.begin(), keys.end());
	}

	void shuffle(std::vector<Key> &list) const {
		for (auto i = int(list.size()) - 1; i > 0; --i) {
			std::swap(list[i], list[_random(i + 1)]);
		}
	}

	void rebuild() {
		_playing = _listed;
		if (_mode == Mode::Reverse) {
			std::reverse(_playing.begin(), _playing.end());
		} else if (_mode == Mode::Shuffle) {
			shuffle(_playing);
			// Everything else is still ahead of the current one.
			const auto now = _current ? find(_playing, *_current) : -1;
			if (now > 0) {
				std::swap(_playing[0], _playing[now]);
			}
		}
	}

	Random _random;
	std::vector<Key> _listed;
	std::vector<Key> _playing;
	std::optional<Key> _current;
	Mode _mode = Mode::Default;
	bool _repeat = false;

};

// The part of a long queue that is kept for another start or another device:
// from and till, with no more than before places in front of the track.
struct QueuePart {
	int from = 0;
	int till = 0;
};
[[nodiscard]] inline QueuePart KeptPart(
		int count,
		int index,
		int limit,
		int before) {
	const auto from = std::max(std::min(index - before, count - limit), 0);
	return { from, std::min(from + limit, count) };
}

// The moment, in milliseconds, where a clip takes over from its song, the song
// from its clip, or a track is gone on with: from the beginning when it is
// over or as good as over.
[[nodiscard]] inline long long TakeOver(
		long long position,
		long long duration) {
	constexpr auto kEnd = 2000;
	return (duration > 0 && position >= duration - kEnd)
		? 0
		: std::max(position, 0LL);
}

} // namespace PlumaMusic
