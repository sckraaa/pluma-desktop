/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "pluma_music/pluma_music_types.h"

namespace PlumaMusic {

// What the sections of plumaMusic.getHome are on the screen. The kinds are the
// server's (app/service/music/internal/home/sections.go); one this build does
// not know is left out.
struct HomeMix {
	QString title;
	QString about;
	std::vector<Track> tracks;
};
struct HomePick {
	QString caption;
	std::variant<HomeMix, Album> what;
};
struct HomeChart {
	Chart chart = Chart::Cis;
	QString title;
	std::vector<Track> tracks;
};
struct HomeScreen {
	// The server gives none: they are made here of the mixes, the new albums
	// and what was listened to last, in turn.
	std::vector<HomePick> picks;
	std::vector<Album> recentAlbums;
	std::vector<Track> recentTracks;
	std::vector<HomeMix> genres;
	std::vector<Artist> stations;
	std::vector<Album> newAlbums;
	std::vector<Artist> artists;
	std::vector<HomeChart> charts;

	[[nodiscard]] bool empty() const;
};

[[nodiscard]] HomeScreen MakeHomeScreen(
	const std::vector<HomeSection> &sections);
[[nodiscard]] QString ChartTitle(Chart chart);

} // namespace PlumaMusic
