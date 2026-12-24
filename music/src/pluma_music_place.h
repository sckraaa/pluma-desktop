/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/weak_ptr.h"
#include "pluma_music/pluma_music_session.h"

namespace PlumaMusic {

// Where the account stopped listening: the queue, the track and the second.
// The computer keeps it as the music plays, for the next start of the app, and
// the server for the account's other devices; the later of the two is offered
// when nothing plays.
class PlaceStore final : public base::has_weak_ptr {
public:
	// Its files in the folder of the downloaded music, which goes with the
	// account when it logs out.
	static constexpr auto kFile = "place.json"_cs;
	static constexpr auto kSecondFile = "place-second"_cs;

	explicit PlaceStore(not_null<Music*> music);

	[[nodiscard]] const std::optional<Place> &current() const;
	// Of its track, not of the second, which goes on as the music plays.
	[[nodiscard]] rpl::producer<> changes() const;

	// Asks the server once: another device may have been the last. Its answer
	// is taken while nothing plays here.
	void ask(Fn<bool()> free);

	// The track at index of what plays is at this second. The queue is kept
	// and the server told with every other track and at a stop (now), the
	// second alone every few of them.
	void keep(
		const std::vector<Track> &tracks,
		int index,
		int position,
		bool now);

private:
	void read();
	void write(bool whole);
	void requestCovers();

	const not_null<Music*> _music;
	const QString _folder;
	std::optional<Place> _current;
	bool _asked = false;
	crl::time _written = 0;
	rpl::event_stream<> _changes;

};

} // namespace PlumaMusic
