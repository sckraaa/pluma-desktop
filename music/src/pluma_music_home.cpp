/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_home.h"

#include "lang/lang_keys.h"

namespace PlumaMusic {
namespace {

constexpr auto kPickedAlbums = 3;

struct MixTexts {
	QString title;
	QString about;
};
[[nodiscard]] MixTexts TextsOfMix(const QString &kind) {
	if (kind == u"mix_deeper"_q) {
		return {
			tr::lng_pluma_music_home_mix_deeper(tr::now),
			tr::lng_pluma_music_home_mix_deeper_text(tr::now),
		};
	} else if (kind == u"mix_recall"_q) {
		return {
			tr::lng_pluma_music_home_mix_recall(tr::now),
			tr::lng_pluma_music_home_mix_recall_text(tr::now),
		};
	} else if (kind == u"mix_new"_q) {
		return {
			tr::lng_pluma_music_home_mix_new(tr::now),
			tr::lng_pluma_music_home_mix_new_text(tr::now),
		};
	}
	return {};
}

[[nodiscard]] QString GenreTitle(const QString &kind) {
	const auto prefix = u"mix_genre_"_q;
	if (!kind.startsWith(prefix)) {
		return QString();
	}
	const auto genre = kind.mid(prefix.size());
	if (genre == u"alternative"_q) {
		return tr::lng_pluma_music_home_mix_genre_alternative(tr::now);
	} else if (genre == u"blues"_q) {
		return tr::lng_pluma_music_home_mix_genre_blues(tr::now);
	} else if (genre == u"classical"_q) {
		return tr::lng_pluma_music_home_mix_genre_classical(tr::now);
	} else if (genre == u"country"_q) {
		return tr::lng_pluma_music_home_mix_genre_country(tr::now);
	} else if (genre == u"electronic"_q) {
		return tr::lng_pluma_music_home_mix_genre_electronic(tr::now);
	} else if (genre == u"folk"_q) {
		return tr::lng_pluma_music_home_mix_genre_folk(tr::now);
	} else if (genre == u"hiphop"_q) {
		return tr::lng_pluma_music_home_mix_genre_hiphop(tr::now);
	} else if (genre == u"jazz"_q) {
		return tr::lng_pluma_music_home_mix_genre_jazz(tr::now);
	} else if (genre == u"latin"_q) {
		return tr::lng_pluma_music_home_mix_genre_latin(tr::now);
	} else if (genre == u"metal"_q) {
		return tr::lng_pluma_music_home_mix_genre_metal(tr::now);
	} else if (genre == u"pop"_q) {
		return tr::lng_pluma_music_home_mix_genre_pop(tr::now);
	} else if (genre == u"reggae"_q) {
		return tr::lng_pluma_music_home_mix_genre_reggae(tr::now);
	} else if (genre == u"rock"_q) {
		return tr::lng_pluma_music_home_mix_genre_rock(tr::now);
	} else if (genre == u"soul"_q) {
		return tr::lng_pluma_music_home_mix_genre_soul(tr::now);
	}
	return QString();
}

[[nodiscard]] std::optional<Chart> ChartOf(const QString &kind) {
	if (kind == u"chart_cis"_q) {
		return Chart::Cis;
	} else if (kind == u"chart_world"_q) {
		return Chart::World;
	} else if (kind == u"chart_pluma"_q) {
		return Chart::Pluma;
	}
	return std::nullopt;
}

} // namespace

bool HomeScreen::empty() const {
	return picks.empty()
		&& recentAlbums.empty()
		&& recentTracks.empty()
		&& genres.empty()
		&& stations.empty()
		&& newAlbums.empty()
		&& artists.empty()
		&& charts.empty();
}

QString ChartTitle(Chart chart) {
	switch (chart) {
	case Chart::Cis: return tr::lng_pluma_music_home_chart_cis(tr::now);
	case Chart::World: return tr::lng_pluma_music_home_chart_world(tr::now);
	case Chart::Pluma: return tr::lng_pluma_music_home_chart_pluma(tr::now);
	}
	Unexpected("Chart value in ChartTitle.");
}

HomeScreen MakeHomeScreen(const std::vector<HomeSection> &sections) {
	auto result = HomeScreen();
	auto mixes = std::vector<HomeMix>();
	for (const auto &section : sections) {
		if (const auto mix = TextsOfMix(section.kind)
			; !mix.title.isEmpty()) {
			if (!section.tracks.empty()) {
				mixes.push_back({ mix.title, mix.about, section.tracks });
			}
		} else if (const auto genre = GenreTitle(section.kind)
			; !genre.isEmpty()) {
			if (!section.tracks.empty()) {
				result.genres.push_back({ genre, QString(), section.tracks });
			}
		} else if (section.kind == u"recent"_q) {
			result.recentAlbums = section.albums;
			result.recentTracks = section.tracks;
		} else if (section.kind == u"stations"_q) {
			result.stations = section.artists;
		} else if (section.kind == u"new_albums"_q) {
			result.newAlbums = section.albums;
		} else if (section.kind == u"artists"_q) {
			result.artists = section.artists;
		} else if (const auto chart = ChartOf(section.kind)) {
			if (!section.tracks.empty()) {
				result.charts.push_back({
					*chart,
					ChartTitle(*chart),
					section.tracks,
				});
			}
		}
	}

	const auto releases = std::min(
		int(result.newAlbums.size()),
		kPickedAlbums);
	auto again = std::vector<Album>();
	for (const auto &album : result.recentAlbums) {
		const auto till = begin(result.newAlbums) + releases;
		if (int(again.size()) < kPickedAlbums
			&& ranges::find(
				begin(result.newAlbums),
				till,
				album.id,
				&Album::id) == till) {
			again.push_back(album);
		}
	}
	const auto count = std::max({
		int(mixes.size()),
		releases,
		int(again.size()),
	});
	for (auto i = 0; i != count; ++i) {
		if (i < int(mixes.size())) {
			result.picks.push_back({
				tr::lng_pluma_music_home_made_for_you(tr::now),
				std::move(mixes[i]),
			});
		}
		if (i < releases) {
			result.picks.push_back({
				tr::lng_pluma_music_new_release(tr::now),
				result.newAlbums[i],
			});
		}
		if (i < int(again.size())) {
			result.picks.push_back({
				tr::lng_pluma_music_listen_again(tr::now),
				again[i],
			});
		}
	}
	return result;
}

} // namespace PlumaMusic
