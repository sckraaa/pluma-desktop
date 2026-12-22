/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include <cstdint>
#include <optional>

namespace PlumaMusic {

// When plumaMusic.reportPlayback is called: a track began or went on, was
// paused, was stopped, and every minute while it plays. Standard library
// only, as pluma_music_order.h.
//
// The server lets a user say "playing" once in five seconds with a burst of
// five, so a state is told once it held for a second: a row of skipped tracks
// is one report. A pause and a stop are always taken.
class PlaybackReport final {
public:
	using TrackId = std::int64_t;
	using Time = std::int64_t; // Milliseconds.
	enum class State {
		Stopped,
		Paused,
		Playing,
	};
	struct Said {
		TrackId id = 0;
		State state = State::Stopped;

		friend bool operator==(const Said &a, const Said &b) {
			return (a.id == b.id) && (a.state == b.state);
		}
	};
	static constexpr auto kSettle = Time(1000);
	static constexpr auto kEvery = Time(60'000);

	void update(Said now, Time time) {
		if (!(now == _now)) {
			_now = now;
			_since = time;
		}
	}

	// What to say at the moment, once: it counts as said.
	[[nodiscard]] std::optional<Said> take(Time time) {
		const auto due = dueAt();
		if (!due || time < *due) {
			return std::nullopt;
		}
		// The server knows a stopped track by the one it was told of.
		const auto result = (_now.state == State::Stopped)
			? Said{ _said.id, State::Stopped }
			: _now;
		_said = _now;
		_saidAt = time;
		_refusedTill = 0;
		return result;
	}

	// The time take() has something to say; none when there is nothing.
	[[nodiscard]] std::optional<Time> dueAt() const {
		if (_now == _said
			|| (_now.state == State::Stopped
				&& _said.state == State::Stopped)) {
			if (_now.state != State::Playing) {
				return std::nullopt;
			}
			return later(_saidAt + kEvery);
		} else if (_now.state == State::Paused
			&& _said.state == State::Stopped) {
			// Paused before it was ever told of.
			return std::nullopt;
		}
		return later(_since + kSettle);
	}

	// The server refused what take() gave, for the time it named.
	void refused(Said what, Time till) {
		if (_said == what) {
			_said = Said{ 0, State::Stopped };
			_refusedTill = till;
		}
	}

private:
	[[nodiscard]] Time later(Time time) const {
		return (time > _refusedTill) ? time : _refusedTill;
	}

	Said _now;
	Said _said;
	Time _since = 0;
	Time _saidAt = 0;
	Time _refusedTill = 0;

};

} // namespace PlumaMusic
