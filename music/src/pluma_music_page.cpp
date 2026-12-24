/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_page.h"

#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "pluma_music/pluma_music_actions.h"
#include "pluma_music/pluma_music_downloads.h"
#include "pluma_music/pluma_music_home.h"
#include "pluma_music/pluma_music_player.h"
#include "pluma_music/pluma_music_rows.h"
#include "pluma_music/pluma_music_section.h"
#include "pluma_music/pluma_music_share.h"
#include "pluma_music/pluma_music_shelf.h"
#include "pluma_music/pluma_music_tracks.h"
#include "pluma_music/pluma_music_transfer_view.h"
#include "ui/widgets/menu/menu_add_action_callback.h"
#include "ui/widgets/menu/menu_add_action_callback_factory.h"
#include "ui/effects/radial_animation.h"
#include "ui/widgets/buttons.h"
#include "ui/widgets/labels.h"
#include "ui/widgets/popup_menu.h"
#include "ui/boxes/confirm_box.h"
#include "ui/text/format_values.h"
#include "ui/painter.h"
#include "window/window_session_controller.h"
#include "styles/style_layers.h"
#include "styles/style_menu_icons.h"
#include "styles/style_pluma_music.h"
#include "styles/style_widgets.h"

namespace PlumaMusic {
namespace {

constexpr auto kListPage = 50;
constexpr auto kSearchAllLimit = 20;
constexpr auto kRecentlyAdded = 20;
constexpr auto kChartHead = 5;
constexpr auto kArtistHead = 10;
constexpr auto kHistoryDelay = crl::time(3000);
constexpr auto kLongReload = crl::time(5000);
constexpr auto kSearchHead = 6;
constexpr auto kFanCovers = 3;
// The person is asked before more tracks than that are downloaded or deleted.
constexpr auto kLongList = 50;
// Of a track, to say how much room a list takes before it is downloaded.
constexpr auto kBitrate = 219'000;
// Those that wait are shown as many: the rest of a long list says nothing new.
constexpr auto kUnfinishedShown = 20;

// Where the rows of coloured cards start in the palettes, so that two rows
// one under another differ too.
constexpr auto kPicksPalette = 1;
constexpr auto kGenresPalette = 0;

[[nodiscard]] QString JoinFacts(std::initializer_list<QString> facts) {
	auto result = QStringList();
	for (const auto &fact : facts) {
		if (!fact.isEmpty()) {
			result.push_back(fact);
		}
	}
	return result.join(u" \u00B7 "_q);
}

[[nodiscard]] QString YearText(int year) {
	return (year > 0) ? QString::number(year) : QString();
}

// The pictures of the first tracks, each one once.
[[nodiscard]] std::vector<Cover> FanCovers(const std::vector<Track> &tracks) {
	auto result = std::vector<Cover>();
	auto seen = base::flat_set<PhotoData*>();
	for (const auto &track : tracks) {
		if (track.cover && seen.emplace(track.cover).second) {
			result.push_back(MakeCover(track));
			if (int(result.size()) == kFanCovers) {
				break;
			}
		}
	}
	return result;
}

[[nodiscard]] rpl::producer<QString> FilterTitle(Filter filter) {
	switch (filter) {
	case Filter::All: return tr::lng_pluma_music_all();
	case Filter::Tracks: return tr::lng_pluma_music_tracks();
	case Filter::Albums: return tr::lng_pluma_music_albums();
	case Filter::Artists: return tr::lng_pluma_music_artists();
	case Filter::Playlists: return tr::lng_pluma_music_playlists();
	}
	Unexpected("Filter value in FilterTitle.");
}

[[nodiscard]] QString FilterTitleNow(Filter filter) {
	switch (filter) {
	case Filter::All: return tr::lng_pluma_music_all(tr::now);
	case Filter::Tracks: return tr::lng_pluma_music_tracks(tr::now);
	case Filter::Albums: return tr::lng_pluma_music_albums(tr::now);
	case Filter::Artists: return tr::lng_pluma_music_artists(tr::now);
	case Filter::Playlists: return tr::lng_pluma_music_playlists(tr::now);
	}
	Unexpected("Filter value in FilterTitleNow.");
}

} // namespace

struct Page::HeaderDescriptor {
	Cover cover;
	bool round = false;
	QString caption;
	QString title;
	QString subtitle;
	Fn<void()> subtitleClicked;
	QString about;
	bool playable = true;
	Fn<bool()> saved; // No heart without it.
	Fn<void()> toggleSaved;
	Fn<void(const Ui::Menu::MenuCallback &)> fillMenu;
	// What the button of the downloads keeps on this computer.
	std::optional<DownloadedList> download;
	std::vector<Track> downloadTracks;
	bool downloadWhole = true; // All of the tracks are here.
};

QString PageTitle(const PageId &id) {
	return v::match(id, [](const HomePage &) {
		return tr::lng_pluma_music_main(tr::now);
	}, [](const TransferPage &) {
		return tr::lng_pluma_music_transfer_from(tr::now);
	}, [](const TransferMissingPage &) {
		return tr::lng_pluma_music_transfer_missing(tr::now);
	}, [](const LibraryPage &) {
		return tr::lng_pluma_music_library(tr::now);
	}, [](const SearchPage &data) {
		return data.text;
	}, [](const LibraryListPage &data) {
		return (data.filter == Filter::Tracks)
			? tr::lng_pluma_music_liked(tr::now)
			: FilterTitleNow(data.filter);
	}, [](const HistoryPage &) {
		return tr::lng_pluma_music_history(tr::now);
	}, [](const DownloadsPage &) {
		return tr::lng_pluma_music_downloaded(tr::now);
	}, [](const ChartPage &data) {
		return ChartTitle(data.chart);
	}, [](const AlbumPage &) {
		return tr::lng_pluma_music_album(tr::now);
	}, [](const ArtistPage &) {
		return tr::lng_pluma_music_artist(tr::now);
	}, [](const PlaylistPage &) {
		return tr::lng_pluma_music_playlist(tr::now);
	}, [](const MixPage &data) {
		return data.title;
	});
}

bool PageHasHeader(const PageId &id) {
	return v::is<AlbumPage>(id)
		|| v::is<ArtistPage>(id)
		|| v::is<PlaylistPage>(id);
}

bool SamePage(const PageId &a, const PageId &b) {
	if (a.index() != b.index()) {
		return false;
	}
	return v::match(a, [](const HomePage &) {
		return true;
	}, [](const LibraryPage &) {
		return true;
	}, [&](const SearchPage &data) {
		const auto &other = v::get<SearchPage>(b);
		return (data.text == other.text) && (data.filter == other.filter);
	}, [&](const LibraryListPage &data) {
		return (data.filter == v::get<LibraryListPage>(b).filter);
	}, [](const HistoryPage &) {
		return true;
	}, [](const DownloadsPage &) {
		return true;
	}, [](const TransferPage &) {
		return true;
	}, [&](const TransferMissingPage &data) {
		return (data.id == v::get<TransferMissingPage>(b).id);
	}, [&](const ChartPage &data) {
		return (data.chart == v::get<ChartPage>(b).chart);
	}, [&](const AlbumPage &data) {
		return (data.id == v::get<AlbumPage>(b).id);
	}, [&](const ArtistPage &data) {
		return (data.id == v::get<ArtistPage>(b).id);
	}, [&](const PlaylistPage &data) {
		return (data.playlist.id == v::get<PlaylistPage>(b).playlist.id);
	}, [&](const MixPage &data) {
		return (data.title == v::get<MixPage>(b).title);
	});
}

void AddCategories(
		not_null<Ui::VerticalLayout*> container,
		not_null<Window::SessionController*> controller) {
	const auto &known = controller->session().plumaMusic().home();
	if (!known) {
		return;
	}
	const auto screen = MakeHomeScreen(*known);
	auto cards = std::vector<Shelf::Card>();
	const auto push = [&](const QString &title, PageId id) {
		cards.push_back({
			.cover = {
				.palette = PaletteByPlace(kGenresPalette, int(cards.size())),
				.title = title,
			},
			.open = [=] { Open(controller, id); },
		});
	};
	for (const auto &chart : screen.charts) {
		push(chart.title, ChartPage{ chart.chart });
	}
	for (const auto &mix : screen.genres) {
		push(mix.title, MixPage{ mix.title, mix.tracks });
	}
	if (!cards.empty()) {
		AddShelfTitle(container, tr::lng_pluma_music_categories());
		container->add(object_ptr<Shelf>(
			container,
			&controller->session(),
			Shelf::Kind::Square,
			std::move(cards)));
	}
}

Page::Page(
	QWidget *parent,
	not_null<Window::SessionController*> controller,
	PageId id)
: VerticalLayout(parent)
, _controller(controller)
, _music(&controller->session().plumaMusic())
, _id(std::move(id)) {
	_music->libraryChanges(
	) | rpl::on_next([=] {
		reloadForLibrary();
	}, lifetime());
	if (v::is<DownloadsPage>(_id)) {
		_reloadTimer.setCallback([=] { load(); });
		_music->downloads().changes(
		) | rpl::map([=] {
			auto &downloads = _music->downloads();
			return std::pair(downloads.count(), downloads.pending());
		}) | rpl::distinct_until_changed() | rpl::on_next([=] {
			// Of a long list one comes after another.
			_reloadTimer.callOnce(
				(_music->downloads().pending() > kLongList)
					? kLongReload
					: 0);
		}, lifetime());
	}
	if (v::is<HistoryPage>(_id)) {
		// Nothing tells of a new listen: a track is there once it was heard,
		// which the server learns when it is over.
		_reloadTimer.setCallback([=] { reloadForLibrary(); });
		_music->player().stateValue(
		) | rpl::map([](Player::State state) {
			return state.id;
		}) | rpl::distinct_until_changed(
		) | rpl::skip(1) | rpl::on_next([=] {
			_reloadTimer.callOnce(kHistoryDelay);
		}, lifetime());
	}
	load();
}

Page::~Page() {
	_music->cancel(_requestId);
	_music->cancel(_moreRequestId);
	_music->cancel(_collectRequestId);
}

const PageId &Page::id() const {
	return _id;
}

rpl::producer<> Page::closeRequests() const {
	return _closeRequests.events();
}

rpl::producer<Filter> Page::filterRequests() const {
	return _filterRequests.events();
}

rpl::producer<Ui::ScrollToRequest> Page::scrollToRequests() const {
	return _scrollToRequests.events();
}

void Page::reloadForLibrary() {
	const auto depends = v::is<LibraryPage>(_id)
		|| v::is<LibraryListPage>(_id)
		|| v::is<HistoryPage>(_id)
		|| v::is<PlaylistPage>(_id);
	if (!depends) {
		return;
	} else if (_reordering) {
		// The rows are in the person's hands.
		_reloadAfterReordering = true;
	} else if (!_paged) {
		// A list scrolled past its first page would lose the place; it is
		// got anew when it is opened again.
		load();
	}
}

void Page::load() {
	_music->cancel(base::take(_requestId));
	if (!_filled) {
		startOver();
		if (v::is<LibraryPage>(_id)) {
			// The ways to the lists do not wait for the server: what was
			// downloaded is there without it.
			addLibraryRows();
		}
		if (!showDownloaded()) {
			showLoading();
		}
	}
	const auto fail = [=](Error error) {
		_requestId = 0;
		if (!_filled) {
			// What was downloaded stays on the screen.
			if (!_onDisk) {
				showError(error);
			}
		} else if (error == Error::NoPlaylist) {
			// It was there and is not: deleted, here or by its owner.
			_closeRequests.fire({});
		}
	};
	v::match(_id, [&](const HomePage &) {
		if (const auto &known = _music->home()) {
			fillHome(*known);
		}
		_requestId = _music->requestHome([=](bool changed) {
			_requestId = 0;
			if (changed || !_filled) {
				fillHome(*_music->home());
			}
		}, fail);
	}, [&](const LibraryPage &) {
		_requestId = _music->requestItems(
			Music::LibraryQuery{ Filter::All },
			QString(),
			kRecentlyAdded,
			[=](Items items) { _requestId = 0; fillLibrary(std::move(items)); },
			fail);
	}, [&](const SearchPage &data) {
		if (data.filter == Filter::All) {
			_requestId = _music->requestItems(
				Music::SearchQuery{ data.text, data.filter },
				QString(),
				kSearchAllLimit,
				[=](Items items) {
					_requestId = 0;
					fillSearch(std::move(items));
				},
				fail);
		} else {
			_query = Music::SearchQuery{ data.text, data.filter };
			loadList();
		}
	}, [&](const LibraryListPage &data) {
		_query = Music::LibraryQuery{ data.filter };
		loadList();
	}, [&](const HistoryPage &) {
		_query = Music::HistoryQuery();
		loadList();
	}, [&](const DownloadsPage &) {
		fillDownloads();
	}, [&](const TransferPage &) {
		fillTransfers();
	}, [&](const TransferMissingPage &data) {
		_requestId = _music->requestTransferMissing(data.id, [=](
				std::vector<QString> names) {
			_requestId = 0;
			fillMissing(names);
		}, fail);
	}, [&](const ChartPage &data) {
		_query = Music::ChartQuery{ data.chart };
		loadList();
	}, [&](const AlbumPage &data) {
		_requestId = _music->requestAlbum(data.id, [=](AlbumFull full) {
			_requestId = 0;
			fillAlbum(std::move(full));
		}, fail);
	}, [&](const ArtistPage &data) {
		_requestId = _music->requestArtist(data.id, [=](ArtistFull full) {
			_requestId = 0;
			fillArtist(std::move(full));
		}, fail);
	}, [&](const PlaylistPage &data) {
		_requestId = _music->requestPlaylist(data.playlist, [=](
				PlaylistFull full) {
			_requestId = 0;
			fillPlaylist(std::move(full));
		}, fail);
	}, [&](const MixPage &data) {
		fillMix(data);
	});
}

void Page::loadList() {
	_requestId = _music->requestItems(*_query, QString(), kListPage, [=](
			Items items) {
		_requestId = 0;
		fillList(std::move(items));
	}, [=](Error error) {
		_requestId = 0;
		if (!_filled && !_onDisk) {
			showError(error);
		}
	});
}

void Page::loadMore() {
	const auto offset = _tracks ? _tracks->nextOffset() : _nextOffset;
	if (_moreRequestId || _moreFailed || offset.isEmpty() || !_query) {
		return;
	}
	_moreRequestId = _music->requestItems(*_query, offset, kListPage, [=](
			Items items) {
		_moreRequestId = 0;
		_paged = true;
		// A page without rows would be asked for again and again.
		const auto next = items.empty() ? QString() : items.nextOffset;
		if (_tracks) {
			_tracks->addTracks(std::move(items.tracks), next);
		} else {
			_nextOffset = next;
			addListRows(items);
			resizeToWidth(width());
		}
	}, [=](Error error) {
		_moreRequestId = 0;
		_moreFailed = true;
		AddMessage(
			this,
			LoadErrorText(error),
			QString(),
			tr::lng_pluma_music_retry(tr::now),
			crl::guard(this, [=] {
				// The message goes with its button, not from inside of it.
				crl::on_main(this, [=] {
					_moreFailed = false;
					_filled = false;
					_paged = false;
					load();
				});
			}));
		resizeToWidth(width());
	});
}

void Page::startOver() {
	_music->cancel(base::take(_moreRequestId));
	_restoreTop = _filled ? _visibleTop : 0;
	_moreFailed = false;
	_paged = false;
	_onDisk = false;
	_nextOffset = QString();
	_tracks = nullptr;
	_menu = nullptr;
	_menuButton = nullptr;
	clear();
}

void Page::showLoading() {
	AddLoading(this);
	resizeToWidth(width());
}

bool Page::showDownloaded() {
	auto &downloads = _music->downloads();
	const auto album = std::get_if<AlbumPage>(&_id);
	const auto playlist = std::get_if<PlaylistPage>(&_id);
	const auto library = std::get_if<LibraryListPage>(&_id);
	const auto list = album
		? downloads.list(Music::Kind::Album, album->id)
		: playlist
		? downloads.list(Music::Kind::Playlist, playlist->playlist.id)
		: (library && library->filter == Filter::Tracks)
		? downloads.liked()
		: nullptr;
	auto tracks = list ? downloads.tracks(*list) : std::vector<Track>();
	if (tracks.empty()) {
		return false;
	}
	_fromDisk = true;
	v::match(list->what, [&](const Album &album) {
		fillAlbum({ album, std::move(tracks) });
	}, [&](const Playlist &playlist) {
		const auto count = int(tracks.size());
		fillPlaylist({ playlist, count, std::move(tracks) });
	}, [&](const Liked &) {
		fillList({ .tracks = std::move(tracks) });
	});
	_fromDisk = false;
	_onDisk = true;
	return true;
}

void Page::showError(Error error) {
	startOver();
	if (v::is<LibraryPage>(_id)) {
		addLibraryRows();
	}
	AddMessage(
		this,
		LoadErrorText(error),
		QString(),
		tr::lng_pluma_music_retry(tr::now),
		crl::guard(this, [=] {
			crl::on_main(this, [=] { load(); });
		}));
	resizeToWidth(width());
}

void Page::finish() {
	_filled = !_fromDisk;
	add(object_ptr<Ui::FixedHeightWidget>(
		this,
		st::plumaMusicBottomSkip));
	resizeToWidth(width());
	if (const auto top = base::take(_restoreTop)) {
		// Filled anew, it stays where the person was.
		_scrollToRequests.fire({
			top,
			top + std::max(_visibleBottom - _visibleTop, 1),
		});
	}
}

void Page::visibleTopBottomUpdated(int visibleTop, int visibleBottom) {
	VerticalLayout::visibleTopBottomUpdated(visibleTop, visibleBottom);
	_visibleTop = visibleTop;
	_visibleBottom = visibleBottom;
	const auto visible = visibleBottom - visibleTop;
	if (!_nextOffset.isEmpty()
		&& visible > 0
		&& visibleBottom + 2 * visible >= height()) {
		loadMore();
	}
}

void Page::fillHome(const std::vector<HomeSection> &sections) {
	startOver();
	auto screen = MakeHomeScreen(sections);
	if (screen.empty()) {
		AddMessage(this, tr::lng_pluma_music_empty(tr::now));
		finish();
		return;
	}
	const auto controller = _controller;
	const auto player = &_music->player();
	const auto openMix = [=](const HomeMix &mix) {
		return [=] { Open(controller, MixPage{ mix.title, mix.tracks }); };
	};
	const auto playMix = [=](const HomeMix &mix) {
		return crl::guard(player, [=] { player->playAll(mix.tracks, false); });
	};
	if (!screen.picks.empty()) {
		AddShelfTitle(
			this,
			tr::lng_pluma_music_home_top_picks(),
			nullptr,
			true);
		auto cards = std::vector<Shelf::Card>();
		for (auto &pick : screen.picks) {
			auto card = Shelf::Card{ .caption = pick.caption };
			card.palette = PaletteByPlace(kPicksPalette, int(cards.size()));
			v::match(pick.what, [&](const HomeMix &mix) {
				card.title = mix.title;
				card.subtitle = mix.about;
				card.fan = FanCovers(mix.tracks);
				card.cover = { .palette = card.palette };
				card.open = openMix(mix);
				card.play = playMix(mix);
			}, [&](const Album &album) {
				card.title = album.title;
				card.subtitle = album.performer;
				card.cover = MakeCover(album);
				card.open = [=] { Open(controller, AlbumPage{ album.id }); };
				card.play = [=] { PlayAlbum(controller, album.id); };
			});
			cards.push_back(std::move(card));
		}
		add(object_ptr<Shelf>(
			this,
			&_controller->session(),
			Shelf::Kind::Featured,
			std::move(cards)));
	}
	if (!screen.recentAlbums.empty() || !screen.recentTracks.empty()) {
		AddShelfTitle(this, tr::lng_pluma_music_home_recent(), [=] {
			Open(controller, HistoryPage());
		});
		if (!screen.recentAlbums.empty()) {
			addShelf({}, screen.recentAlbums);
		} else {
			auto cards = std::vector<Shelf::Card>();
			const auto &tracks = screen.recentTracks;
			for (auto i = 0; i != int(tracks.size()); ++i) {
				const auto play = crl::guard(player, [=] {
					player->toggle(tracks, i);
				});
				cards.push_back({
					.cover = MakeCover(tracks[i]),
					.title = tracks[i].title,
					.subtitle = tracks[i].performer,
					.open = play,
					.play = play,
				});
			}
			add(object_ptr<Shelf>(
				this,
				&_controller->session(),
				Shelf::Kind::Square,
				std::move(cards)));
		}
	}
	if (!screen.genres.empty()) {
		AddShelfTitle(this, tr::lng_pluma_music_home_made_for_you());
		auto cards = std::vector<Shelf::Card>();
		for (const auto &mix : screen.genres) {
			const auto &palette = PaletteByPlace(
				kGenresPalette,
				int(cards.size()));
			cards.push_back({
				.cover = { .palette = palette, .title = mix.title },
				.title = mix.title,
				.subtitle = JoinFacts({
					mix.tracks.front().performer,
					(mix.tracks.size() > 1
						? mix.tracks[1].performer
						: QString()),
				}),
				.open = openMix(mix),
				.play = playMix(mix),
			});
		}
		add(object_ptr<Shelf>(
			this,
			&_controller->session(),
			Shelf::Kind::Square,
			std::move(cards)));
	}
	if (!screen.stations.empty()) {
		AddShelfTitle(this, tr::lng_pluma_music_home_stations());
		addArtistShelf(screen.stations, true);
	}
	if (!screen.newAlbums.empty()) {
		AddShelfTitle(this, tr::lng_pluma_music_home_new_albums());
		addShelf({}, screen.newAlbums);
	}
	if (!screen.artists.empty()) {
		AddShelfTitle(this, tr::lng_pluma_music_home_artists());
		addArtistShelf(screen.artists, false);
	}
	for (auto &chart : screen.charts) {
		const auto which = chart.chart;
		AddShelfTitle(this, rpl::single(chart.title), [=] {
			Open(controller, ChartPage{ which });
		});
		if (int(chart.tracks.size()) > kChartHead) {
			chart.tracks.resize(kChartHead);
		}
		addTracks(
			std::move(chart.tracks),
			QString(),
			true,
			true,
			std::nullopt,
			std::nullopt);
	}
	// The heads of the charts are not lists that go on.
	_tracks = nullptr;
	finish();
}

void Page::addLibraryCards() {
	const auto controller = _controller;
	const auto card = [&](Cover cover, const QString &title, PageId page) {
		return Shelf::Card{
			.cover = std::move(cover),
			.title = title,
			.open = [=] { Open(controller, page); },
		};
	};
	add(object_ptr<Shelf>(
		this,
		&_controller->session(),
		Shelf::Kind::Square,
		std::vector<Shelf::Card>{
			card(
				LikedCover(),
				tr::lng_pluma_music_liked(tr::now),
				LibraryListPage{ Filter::Tracks }),
			card(
				HistoryCover(),
				tr::lng_pluma_music_home_recent(tr::now),
				HistoryPage()),
			card(
				DownloadsCover(),
				tr::lng_pluma_music_downloaded(tr::now),
				DownloadsPage()),
		}));
}

void Page::addLibraryRows() {
	const auto controller = _controller;
	add(object_ptr<Ui::FixedHeightWidget>(this, st::plumaMusicLibraryTop));
	addLibraryCards();
	add(object_ptr<Ui::FixedHeightWidget>(this, st::plumaMusicLibraryTop));
	auto tiles = std::vector<IconTile>();
	const auto add = [&](
			rpl::producer<QString> text,
			const style::icon &icon,
			PageId page) {
		tiles.push_back({
			.text = std::move(text),
			.icon = &icon,
			.open = [=] { Open(controller, page); },
		});
	};
	const auto list = [&](Filter filter, const style::icon &icon) {
		add(FilterTitle(filter), icon, LibraryListPage{ filter });
	};
	list(Filter::Playlists, st::plumaMusicLibraryPlaylists);
	list(Filter::Artists, st::plumaMusicLibraryArtists);
	list(Filter::Albums, st::plumaMusicLibraryAlbums);
	add(
		tr::lng_pluma_music_transfer(),
		st::plumaMusicLibraryTransfer,
		TransferPage());
	AddIconTiles(this, std::move(tiles));
}

void Page::fillDownloads() {
	startOver();
	auto &downloads = _music->downloads();
	const auto controller = _controller;
	auto tracks = downloads.tracks();
	auto unfinished = downloads.unfinished();
	const auto waiting = int(unfinished.size());
	if (waiting > kUnfinishedShown) {
		unfinished.resize(kUnfinishedShown);
	}
	if (tracks.empty() && unfinished.empty()) {
		AddMessage(
			this,
			tr::lng_pluma_music_empty(tr::now),
			tr::lng_pluma_music_downloads_empty_text(tr::now));
		finish();
		return;
	}
	add(
		object_ptr<Ui::FlatLabel>(
			this,
			(tr::lng_pluma_music_downloaded(tr::now)
				+ u" \u00B7 "_q
				+ Ui::FormatSizeText(downloads.size())),
			st::plumaMusicDownloadsSize),
		st::plumaMusicHeaderPadding);
	if (!tracks.empty()) {
		addPlayButtons();
	}
	if (!unfinished.empty()) {
		AddShelfTitle(this, tr::lng_pluma_music_downloading(
		) | rpl::map([=](const QString &text) {
			return text + u" \u00B7 "_q + QString::number(waiting);
		}));
		addTracks(
			std::move(unfinished),
			QString(),
			false,
			true,
			std::nullopt,
			std::nullopt);
	}
	auto albums = std::vector<Album>();
	auto playlists = std::vector<Playlist>();
	auto liked = false;
	for (const auto &list : downloads.lists()) {
		v::match(list.what, [&](const Album &album) {
			albums.push_back(album);
		}, [&](const Playlist &playlist) {
			playlists.push_back(playlist);
		}, [&](const Liked &) {
			liked = true;
		});
	}
	if (liked) {
		AddCoverRow(this, &_controller->session(), {
			.cover = LikedCover(),
			.title = tr::lng_pluma_music_liked(tr::now),
		})->setClickedCallback([=] {
			Open(controller, LibraryListPage{ Filter::Tracks });
		});
	}
	if (!playlists.empty()) {
		AddShelfTitle(this, tr::lng_pluma_music_playlists());
		addShelf(playlists, {});
	}
	if (!albums.empty()) {
		AddShelfTitle(this, tr::lng_pluma_music_albums());
		addShelf({}, albums);
	}
	if (!tracks.empty()) {
		AddShelfTitle(this, tr::lng_pluma_music_tracks());
		addTracks(
			std::move(tracks),
			QString(),
			false,
			true,
			std::nullopt,
			std::nullopt);
	}
	const auto remove = AddIconRow(
		this,
		tr::lng_pluma_music_remove_all_downloads(),
		st::menuIconDeleteAttention);
	remove->setClickedCallback([=] {
		ShowRemoveDownloads(controller);
	});
	finish();
}

void Page::fillLibrary(Items items) {
	startOver();
	addLibraryRows();
	if (items.empty()) {
		AddMessage(
			this,
			tr::lng_pluma_music_empty(tr::now),
			tr::lng_pluma_music_empty_library_text(tr::now));
		finish();
		return;
	}
	AddShelfTitle(this, tr::lng_pluma_music_recently_added());
	addShelf(
		items.playlists,
		items.albums,
		items.artists,
		Shelf::Kind::Mixed);
	if (!items.tracks.empty()) {
		add(object_ptr<Ui::FixedHeightWidget>(
			this,
			st::plumaMusicShelfTracksSkip));
		addTracks(
			std::move(items.tracks),
			QString(),
			false,
			true,
			std::nullopt,
			std::nullopt);
	}
	finish();
}

void Page::fillSearch(Items items) {
	startOver();
	if (items.empty()) {
		AddMessage(
			this,
			tr::lng_pluma_music_nothing_found(tr::now),
			tr::lng_pluma_music_nothing_found_text(tr::now));
		finish();
		return;
	}
	const auto title = [&](rpl::producer<QString> text, Filter filter) {
		AddShelfTitle(this, std::move(text), [=] {
			_filterRequests.fire_copy(filter);
		});
	};
	if (!items.tracks.empty()) {
		title(tr::lng_pluma_music_tracks(), Filter::Tracks);
		if (int(items.tracks.size()) > kSearchHead) {
			items.tracks.resize(kSearchHead);
		}
		addTracks(
			std::move(items.tracks),
			QString(),
			false,
			true,
			std::nullopt,
			std::nullopt);
	}
	if (!items.artists.empty()) {
		title(tr::lng_pluma_music_artists(), Filter::Artists);
		addArtistShelf(items.artists, false);
	}
	if (!items.albums.empty()) {
		title(tr::lng_pluma_music_albums(), Filter::Albums);
		addShelf({}, items.albums);
	}
	if (!items.playlists.empty()) {
		title(tr::lng_pluma_music_playlists(), Filter::Playlists);
		addShelf(items.playlists, {});
	}
	finish();
}

void Page::fillAlbum(AlbumFull full) {
	startOver();
	const auto album = full.album;
	const auto controller = _controller;
	const auto music = _music;
	const auto download = full.tracks;
	addHeader({
		.cover = MakeCover(album),
		.caption = JoinFacts({
			tr::lng_pluma_music_album(tr::now),
			YearText(album.year),
		}),
		.title = album.title,
		.subtitle = album.performer,
		.subtitleClicked = (album.artistId
			? Fn<void()>([=] {
				Open(controller, ArtistPage{ album.artistId });
			})
			: nullptr),
		.saved = [=] { return music->saved(Music::Kind::Album, album.id); },
		.toggleSaved = [=] { ToggleSaved(controller, album); },
		.fillMenu = [=, tracks = full.tracks](
				const Ui::Menu::MenuCallback &add) {
			add(tr::lng_context_forward_msg(tr::now), [=] {
				ShowShare(controller->uiShow(), album);
			}, &st::plumaMusicMenuForward);
			auto ids = tracks
				| ranges::views::transform(&Track::id)
				| ranges::to_vector;
			if (!ids.empty()) {
				add(tr::lng_pluma_music_add_to_playlist(tr::now), [=] {
					ShowAddToPlaylist(controller, ids);
				}, &st::plumaMusicMenuPlaylist);
			}
		},
		.download = DownloadedList{ album },
		.downloadTracks = download,
	});
	addTracks(
		std::move(full.tracks),
		QString(),
		true,
		false,
		std::nullopt,
		std::nullopt);
	finish();
}

void Page::fillArtist(ArtistFull full) {
	startOver();
	const auto artist = full.artist;
	const auto controller = _controller;
	const auto music = _music;
	addHeader({
		.cover = MakeCover(artist),
		.round = true,
		.caption = tr::lng_pluma_music_artist(tr::now),
		.title = artist.name,
		.saved = [=] { return music->saved(Music::Kind::Artist, artist.id); },
		.toggleSaved = [=] { ToggleSaved(controller, artist); },
		.fillMenu = [=](const Ui::Menu::MenuCallback &add) {
			const auto player = &music->player();
			add(tr::lng_pluma_music_start_radio(tr::now), crl::guard(
				player,
				[=] {
					player->startRadio(
						Music::ArtistRadio(artist.id),
						std::nullopt);
				}), &st::menuIconStartStream);
		},
	});
	if (!full.topTracks.empty()) {
		AddShelfTitle(this, tr::lng_pluma_music_popular());
		if (int(full.topTracks.size()) > kArtistHead) {
			full.topTracks.resize(kArtistHead);
		}
		addTracks(
			std::move(full.topTracks),
			QString(),
			true,
			true,
			std::nullopt,
			std::nullopt);
	}
	if (!full.albums.empty()) {
		AddShelfTitle(this, tr::lng_pluma_music_albums());
		addShelf({}, full.albums);
	}
	finish();
}

void Page::fillPlaylist(PlaylistFull full) {
	startOver();
	const auto playlist = full.playlist;
	const auto controller = _controller;
	const auto music = _music;
	auto header = HeaderDescriptor{
		.cover = MakeCover(playlist),
		.caption = playlist.mine
			? tr::lng_pluma_music_your_playlist(tr::now)
			: tr::lng_pluma_music_playlist(tr::now),
		.title = playlist.title,
		.about = playlist.about,
		.playable = !full.tracks.empty(),
	};
	header.download = DownloadedList{ playlist };
	header.downloadTracks = full.tracks;
	header.downloadWhole = (int(full.tracks.size()) >= full.count);
	const auto forward = [=](const Ui::Menu::MenuCallback &add) {
		add(tr::lng_context_forward_msg(tr::now), [=] {
			ShowShare(controller->uiShow(), playlist);
		}, &st::plumaMusicMenuForward);
	};
	if (playlist.mine) {
		// The own one is always in the library: only deleting takes it out.
		header.fillMenu = [=](const Ui::Menu::MenuCallback &add) {
			forward(add);
			add(tr::lng_pluma_music_edit_playlist(tr::now), [=] {
				ShowEditPlaylist(controller, playlist);
			}, &st::menuIconEdit);
			add(tr::lng_pluma_music_choose_cover(tr::now), [=] {
				ChoosePlaylistCover(controller, playlist);
			}, &st::menuIconPhoto);
			if (playlist.ownCover) {
				add(tr::lng_pluma_music_automatic_cover(tr::now), [=] {
					DropPlaylistCover(controller, playlist);
				}, &st::menuIconPalette);
			}
			if (_tracks && _tracks->tracks().size() > 1) {
				add(tr::lng_pluma_music_change_order(tr::now), [=] {
					toggleReordering();
				}, &st::menuIconReorder);
			}
			add({
				.text = tr::lng_pluma_music_delete_playlist(tr::now),
				.handler = [=] {
					ShowDeletePlaylist(controller, playlist, crl::guard(this, [=] {
						_closeRequests.fire({});
					}));
				},
				.icon = &st::menuIconDeleteAttention,
				.isAttention = true,
			});
		};
	} else {
		header.saved = [=] {
			return music->saved(Music::Kind::Playlist, playlist.id);
		};
		header.toggleSaved = [=] { ToggleSaved(controller, playlist); };
		header.fillMenu = forward;
	}
	addHeader(std::move(header));
	if (full.tracks.empty()) {
		AddMessage(
			this,
			tr::lng_pluma_music_empty(tr::now),
			(playlist.mine
				? tr::lng_pluma_music_empty_playlist_text(tr::now)
				: QString()));
		finish();
		return;
	}
	_query = Music::PlaylistQuery{ playlist };
	const auto loaded = int(full.tracks.size());
	addTracks(
		std::move(full.tracks),
		(loaded < full.count) ? QString::number(loaded) : QString(),
		false,
		true,
		playlist.mine ? playlist : std::optional<Playlist>(),
		_query);
	finish();
}

void Page::toggleReordering() {
	_reordering = !_reordering;
	if (_tracks) {
		_tracks->setReordering(_reordering);
	}
	if (_menuButton) {
		// The same button ends what its menu started.
		_menuButton->setIconOverride(
			&(_reordering
				? st::plumaMusicHeaderDone
				: st::plumaMusicHeaderMenu),
			&(_reordering
				? st::plumaMusicHeaderDone
				: st::plumaMusicHeaderMenuOver));
		_menuButton->setAccessibleName(_reordering
			? tr::lng_box_done(tr::now)
			: PageTitle(_id));
	}
	if (!_reordering && base::take(_reloadAfterReordering)) {
		load();
	}
}

void Page::fillMix(const MixPage &mix) {
	startOver();
	addPlayButtons();
	addTracks(
		mix.tracks,
		QString(),
		false,
		true,
		std::nullopt,
		std::nullopt);
	finish();
}

void Page::fillList(Items items) {
	startOver();
	const auto controller = _controller;
	const auto library = std::get_if<LibraryListPage>(&_id);
	if (library && library->filter == Filter::Playlists) {
		AddIconRow(
			this,
			tr::lng_pluma_music_new_playlist(),
			st::plumaMusicLibraryAdd
		)->setClickedCallback([=] {
			ShowCreatePlaylist(controller, {}, true);
		});
	}
	if (items.empty()) {
		const auto search = v::is<SearchPage>(_id);
		AddMessage(
			this,
			(search
				? tr::lng_pluma_music_nothing_found(tr::now)
				: tr::lng_pluma_music_empty(tr::now)),
			(search
				? tr::lng_pluma_music_nothing_found_text(tr::now)
				: v::is<HistoryPage>(_id)
				? tr::lng_pluma_music_empty_history_text(tr::now)
				: (library && library->filter == Filter::Tracks)
				? tr::lng_pluma_music_liked_text(tr::now)
				: (library && library->filter != Filter::Playlists)
				? tr::lng_pluma_music_empty_library_text(tr::now)
				: QString()));
		finish();
		return;
	}
	if (!items.tracks.empty()) {
		const auto chart = v::is<ChartPage>(_id);
		if (!v::is<SearchPage>(_id)) {
			addPlayButtons();
		}
		if (library) {
			addDownloadRow();
		}
		addTracks(
			std::move(items.tracks),
			items.nextOffset,
			chart,
			true,
			std::nullopt,
			_query);
		finish();
		if (library && !_fromDisk) {
			updateLikedDownloads();
		}
	} else {
		_nextOffset = items.nextOffset;
		addListRows(items);
		_filled = true;
		resizeToWidth(width());
	}
}

void Page::addListRows(const Items &items) {
	const auto controller = _controller;
	const auto session = &_controller->session();
	for (const auto &album : items.albums) {
		AddCoverRow(this, session, {
			.cover = MakeCover(album),
			.title = album.title,
			.subtitle = JoinFacts({ album.performer, YearText(album.year) }),
		})->setClickedCallback([=] {
			Open(controller, AlbumPage{ album.id });
		});
	}
	for (const auto &artist : items.artists) {
		AddCoverRow(this, session, {
			.cover = MakeCover(artist),
			.round = true,
			.title = artist.name,
		})->setClickedCallback([=] {
			Open(controller, ArtistPage{ artist.id });
		});
	}
	for (const auto &playlist : items.playlists) {
		AddCoverRow(this, session, {
			.cover = MakeCover(playlist),
			.title = playlist.title,
			.subtitle = (!playlist.about.isEmpty()
				? playlist.about
				: playlist.mine
				? tr::lng_pluma_music_your_playlist(tr::now)
				: tr::lng_pluma_music_playlist(tr::now)),
		})->setClickedCallback([=] {
			Open(controller, PlaylistPage{ playlist });
		});
	}
}

void Page::addShelf(
		const std::vector<Playlist> &playlists,
		const std::vector<Album> &albums,
		const std::vector<Artist> &artists,
		Shelf::Kind kind) {
	if (playlists.empty() && albums.empty() && artists.empty()) {
		return;
	}
	const auto controller = _controller;
	auto cards = std::vector<Shelf::Card>();
	for (const auto &playlist : playlists) {
		cards.push_back({
			.cover = MakeCover(playlist),
			.title = playlist.title,
			.subtitle = playlist.mine
				? tr::lng_pluma_music_your_playlist(tr::now)
				: tr::lng_pluma_music_playlist(tr::now),
			.open = [=] { Open(controller, PlaylistPage{ playlist }); },
		});
	}
	for (const auto &album : albums) {
		cards.push_back({
			.cover = MakeCover(album),
			.title = album.title,
			.subtitle = album.performer,
			.open = [=] { Open(controller, AlbumPage{ album.id }); },
			.play = [=] { PlayAlbum(controller, album.id); },
		});
	}
	for (const auto &artist : artists) {
		cards.push_back({
			.cover = MakeCover(artist),
			.title = artist.name,
			.subtitle = tr::lng_pluma_music_artist(tr::now),
			.round = true,
			.open = [=] { Open(controller, ArtistPage{ artist.id }); },
		});
	}
	add(object_ptr<Shelf>(
		this,
		&_controller->session(),
		kind,
		std::move(cards)));
}

void Page::addArtistShelf(
		const std::vector<Artist> &artists,
		bool stations) {
	if (artists.empty()) {
		return;
	}
	const auto controller = _controller;
	const auto player = &_music->player();
	auto cards = std::vector<Shelf::Card>();
	for (const auto &artist : artists) {
		// A station plays at once instead of opening a page.
		cards.push_back({
			.cover = MakeCover(artist),
			.title = artist.name,
			.subtitle = (stations
				? tr::lng_pluma_music_station(tr::now)
				: tr::lng_pluma_music_artist(tr::now)),
			.open = (stations
				? Fn<void()>(crl::guard(player, [=] {
					player->startRadio(
						Music::ArtistRadio(artist.id),
						std::nullopt);
				}))
				: Fn<void()>([=] {
					Open(controller, ArtistPage{ artist.id });
				})),
		});
		if (stations) {
			cards.back().play = cards.back().open;
		}
	}
	add(object_ptr<Shelf>(
		this,
		&_controller->session(),
		stations ? Shelf::Kind::Square : Shelf::Kind::Round,
		std::move(cards)));
}

TrackList *Page::addTracks(
		std::vector<Track> tracks,
		const QString &nextOffset,
		bool numbered,
		bool covers,
		std::optional<Playlist> playlist,
		std::optional<Music::Query> query) {
	_tracks = add(object_ptr<TrackList>(
		this,
		_controller,
		TrackList::Descriptor{
			.numbered = numbered,
			.covers = covers,
			.playlist = std::move(playlist),
			.query = std::move(query),
		}));
	const auto raw = _tracks;
	raw->scrollToRequests(
	) | rpl::on_next([=](Ui::ScrollToRequest request) {
		_scrollToRequests.fire({
			raw->y() + request.ymin,
			raw->y() + request.ymax,
		});
	}, raw->lifetime());
	raw->preloadRequests(
	) | rpl::on_next([=] {
		if (_tracks == raw) {
			loadMore();
		}
	}, raw->lifetime());
	raw->setTracks(std::move(tracks), nextOffset);
	return raw;
}

void Page::addPlayButtons() {
	const auto wrap = add(
		object_ptr<Ui::RpWidget>(this),
		st::plumaMusicHeaderPadding);
	const auto play = Ui::CreateChild<Ui::RoundButton>(
		wrap,
		tr::lng_pluma_music_listen(),
		st::plumaMusicPlayButton);
	const auto shuffle = Ui::CreateChild<Ui::RoundButton>(
		wrap,
		tr::lng_pluma_music_shuffle(),
		st::plumaMusicShuffleButton);
	play->setClickedCallback([=] {
		if (_tracks) {
			_tracks->playAll(false);
		}
	});
	shuffle->setClickedCallback([=] {
		if (_tracks) {
			_tracks->playAll(true);
		}
	});
	rpl::combine(
		wrap->widthValue(),
		play->sizeValue(),
		shuffle->sizeValue()
	) | rpl::on_next([=](int width, QSize first, QSize second) {
		play->moveToLeft(0, 0, width);
		shuffle->moveToLeft(
			first.width() + st::plumaMusicHeaderButtonSkip,
			0,
			width);
		wrap->resize(width, std::max(first.height(), second.height()));
	}, wrap->lifetime());
	play->show();
	shuffle->show();

	if (v::is<HistoryPage>(_id)) {
		const auto menu = Ui::CreateChild<Ui::IconButton>(
			wrap,
			st::plumaMusicHeaderIcon);
		menu->setIconOverride(
			&st::menuIconClear,
			&st::menuIconClear);
		menu->setAccessibleName(tr::lng_pluma_music_clear_history(tr::now));
		menu->setClickedCallback([=] {
			ShowClearHistory(_controller);
		});
		menu->show();
		wrap->widthValue() | rpl::on_next([=](int width) {
			menu->moveToRight(0, 0, width);
		}, menu->lifetime());
	}
}

void Page::addHeader(HeaderDescriptor descriptor) {
	const auto wrap = add(
		object_ptr<Ui::RpWidget>(this),
		st::plumaMusicHeaderPadding);
	// The picture grows where there is room for it.
	const auto coverSize = wrap->lifetime().make_state<int>(
		st::plumaMusicHeaderCover);
	const auto covers = wrap->lifetime().make_state<Covers>(
		&_controller->session(),
		[=] { wrap->update(); });
	wrap->paintRequest() | rpl::on_next([=, cover = descriptor.cover] {
		auto p = QPainter(wrap);
		covers->paint(
			p,
			cover,
			QRect(0, 0, *coverSize, *coverSize),
			(descriptor.round
				? Covers::kCircle
				: st::plumaMusicHeaderCoverRadius));
	}, wrap->lifetime());

	const auto side = Ui::CreateChild<Ui::VerticalLayout>(wrap);
	const auto skip = style::margins(0, 0, 0, st::plumaMusicHeaderTextSkip);
	const auto label = [&](const QString &text, const style::FlatLabel &st) {
		return text.isEmpty()
			? nullptr
			: side->add(object_ptr<Ui::FlatLabel>(side, text, st), skip);
	};
	label(descriptor.caption, st::plumaMusicHeaderCaption);
	if (const auto title = label(
			descriptor.title,
			st::plumaMusicHeaderTitle)) {
		title->setSelectable(true);
	}
	const auto subtitle = label(
		descriptor.subtitle,
		st::plumaMusicHeaderSubtitle);
	if (subtitle && descriptor.subtitleClicked) {
		const auto button = Ui::CreateChild<Ui::AbstractButton>(side);
		button->setAccessibleName(descriptor.subtitle);
		button->setClickedCallback(descriptor.subtitleClicked);
		subtitle->geometryValue() | rpl::on_next([=](QRect geometry) {
			button->setGeometry(geometry);
			button->raise();
		}, button->lifetime());
		button->show();
	}
	label(descriptor.about, st::plumaMusicHeaderAbout);

	const auto buttons = side->add(
		object_ptr<Ui::RpWidget>(side),
		{ 0, st::plumaMusicHeaderButtonsSkip, 0, 0 });
	const auto play = Ui::CreateChild<Ui::RoundButton>(
		buttons,
		tr::lng_pluma_music_listen(),
		st::plumaMusicPlayButton);
	const auto shuffle = Ui::CreateChild<Ui::RoundButton>(
		buttons,
		tr::lng_pluma_music_shuffle(),
		st::plumaMusicShuffleButton);
	play->setClickedCallback([=] {
		if (_tracks) {
			_tracks->playAll(false);
		}
	});
	shuffle->setClickedCallback([=] {
		if (_tracks) {
			_tracks->playAll(true);
		}
	});
	const auto playable = descriptor.playable;
	play->setVisible(playable);
	shuffle->setVisible(playable);
	auto icons = std::vector<not_null<Ui::IconButton*>>();
	if (const auto saved = descriptor.saved) {
		const auto heart = Ui::CreateChild<Ui::IconButton>(
			buttons,
			st::plumaMusicHeaderIcon);
		heart->setClickedCallback(descriptor.toggleSaved);
		rpl::single(rpl::empty) | rpl::then(
			_music->savedChanges()
		) | rpl::on_next([=] {
			const auto now = saved();
			heart->setIconOverride(
				now ? &st::plumaMusicHeartSaved : nullptr,
				now ? &st::plumaMusicHeartSaved : nullptr);
			heart->setAccessibleName(now
				? tr::lng_pluma_music_remove_from_library(tr::now)
				: tr::lng_pluma_music_add_to_library(tr::now));
		}, heart->lifetime());
		icons.push_back(heart);
	}
	if (descriptor.download && !descriptor.downloadTracks.empty()) {
		const auto button = Ui::CreateChild<Ui::IconButton>(
			buttons,
			st::plumaMusicHeaderIcon);
		addDownloadButton(
			button,
			*descriptor.download,
			descriptor.downloadTracks,
			descriptor.downloadWhole);
		icons.push_back(button);
	}
	if (const auto fill = descriptor.fillMenu) {
		const auto menu = Ui::CreateChild<Ui::IconButton>(
			buttons,
			st::plumaMusicHeaderIcon);
		menu->setIconOverride(
			&st::plumaMusicHeaderMenu,
			&st::plumaMusicHeaderMenuOver);
		menu->setIsMenuButton(true);
		menu->setAccessibleName(PageTitle(_id));
		_menuButton = menu;
		menu->setClickedCallback([=] {
			if (_reordering) {
				toggleReordering();
				return;
			}
			_menu = base::make_unique_q<Ui::PopupMenu>(
				menu,
				st::popupMenuWithIcons);
			fill(Ui::Menu::CreateAddActionCallback(_menu.get()));
			if (_menu->empty()) {
				_menu = nullptr;
				return;
			}
			_menu->popup(QCursor::pos());
		});
		icons.push_back(menu);
	}

	rpl::combine(
		buttons->widthValue(),
		play->sizeValue(),
		shuffle->sizeValue()
	) | rpl::on_next([=](int width, QSize first, QSize second) {
		// In a narrow column the second one goes under the first.
		const auto skip = st::plumaMusicHeaderButtonSkip;
		auto left = 0;
		auto top = 0;
		auto bottom = 0;
		const auto place = [&](not_null<Ui::RpWidget*> widget) {
			if (left > 0 && left + widget->width() > width) {
				left = 0;
				top = bottom + skip;
			}
			widget->moveToLeft(left, top, width);
			left += widget->width() + skip;
			bottom = std::max(bottom, top + widget->height());
		};
		if (playable) {
			place(play);
			place(shuffle);
		}
		for (const auto &icon : icons) {
			place(icon);
		}
		buttons->resize(width, bottom);
	}, buttons->lifetime());

	rpl::combine(
		wrap->widthValue(),
		side->heightValue()
	) | rpl::on_next([=](int width, int height) {
		const auto wide = WideContent(width
			+ st::plumaMusicHeaderPadding.left()
			+ st::plumaMusicHeaderPadding.right());
		const auto size = wide
			? st::plumaMusicHeaderCoverWide
			: st::plumaMusicHeaderCover;
		*coverSize = size;
		const auto left = size + (wide
			? st::plumaMusicHeaderSkipWide
			: st::plumaMusicHeaderSkip);
		side->resizeToWidth(std::max(width - left, size / 2));
		side->moveToLeft(
			left,
			std::max((size - side->height()) / 2, 0),
			width);
		wrap->resize(width, std::max(size, side->height()));
	}, wrap->lifetime());

	for (const auto &icon : icons) {
		icon->show();
	}
	side->show();
}

std::vector<TrackId> Page::downloadIds(
		const DownloadedList &list,
		const std::vector<Track> &tracks) const {
	const auto &downloads = _music->downloads();
	const auto kept = v::match(list.what, [&](const Album &album) {
		return downloads.list(Music::Kind::Album, album.id);
	}, [&](const Playlist &playlist) {
		return downloads.list(Music::Kind::Playlist, playlist.id);
	}, [&](const Liked &) {
		return downloads.liked();
	});
	auto result = std::vector<TrackId>();
	for (const auto &track : tracks) {
		if (!_music->player().gone(track)) {
			result.push_back(track.id);
		}
	}
	// The rest of a long list is known once it was asked for.
	return (kept && kept->tracks.size() > result.size())
		? kept->tracks
		: result;
}

void Page::collect(
		Music::Query query,
		const QString &offset,
		std::vector<Track> known,
		Fn<void(std::vector<Track>)> done,
		Fn<void(Error)> fail) {
	_collectRequestId = _music->requestItems(query, offset, kListPage, [=](
			Items items) {
		_collectRequestId = 0;
		auto all = known;
		all.insert(
			end(all),
			std::make_move_iterator(begin(items.tracks)),
			std::make_move_iterator(end(items.tracks)));
		if (items.tracks.empty() || items.nextOffset.isEmpty()) {
			done(std::move(all));
		} else {
			collect(query, items.nextOffset, std::move(all), done, fail);
		}
	}, [=](Error error) {
		_collectRequestId = 0;
		fail(error);
	});
}

void Page::updateLikedDownloads() {
	if (!_music->downloads().liked() || _collectRequestId) {
		return;
	}
	collect(Music::LibraryQuery{ Filter::Tracks }, QString(), {}, [=](
			std::vector<Track> tracks) {
		_music->downloads().updateLiked(std::move(tracks));
	}, [](Error) {
		// They come when the page is opened the next time.
	});
}

void Page::toggleDownload(
		DownloadedList list,
		std::vector<Track> tracks,
		bool whole) {
	const auto downloads = &_music->downloads();
	const auto controller = _controller;
	const auto ids = downloadIds(list, tracks);
	const auto state = downloads->state(ids);
	if (_collecting.current()) {
		_music->cancel(base::take(_collectRequestId));
		_collecting = false;
		return;
	} else if (state.waiting > 0) {
		// What has come stays, and goes on from there when asked again.
		downloads->stop(ids);
		return;
	} else if (state.finished()) {
		auto known = list;
		known.tracks = ids;
		const auto remove = crl::guard(downloads, [=] {
			downloads->remove(known);
			controller->showToast(
				tr::lng_pluma_music_download_removed(tr::now));
		});
		if (int(ids.size()) <= kLongList) {
			remove();
			return;
		}
		controller->show(Ui::MakeConfirmBox({
			.text = tr::lng_pluma_music_remove_all_downloads_text(),
			.confirmed = [=](Fn<void()> close) {
				remove();
				close();
			},
			.confirmText = tr::lng_box_delete(),
			.confirmStyle = &st::attentionBoxButton,
			.title = tr::lng_pluma_music_remove_download(),
		}));
		return;
	}
	const auto start = [=](std::vector<Track> all) {
		const auto add = crl::guard(downloads, [=] {
			downloads->add(list, all);
			controller->showToast(tr::lng_pluma_music_downloading(tr::now));
		});
		auto count = 0;
		auto seconds = int64(0);
		for (const auto &track : all) {
			if (!downloads->has(track.id) && !_music->player().gone(track)) {
				++count;
				seconds += track.duration;
			}
		}
		if (count <= kLongList) {
			add();
			return;
		}
		const auto text = tr::lng_pluma_music_tracks(tr::now)
			+ u": "_q
			+ QString::number(count)
			+ u" \u00B7 "_q
			+ Ui::FormatSizeText(seconds * kBitrate / 8)
			+ QString(2, QChar('\n'))
			+ tr::lng_pluma_music_download_all_text(tr::now);
		controller->show(Ui::MakeConfirmBox({
			.text = text,
			.confirmed = [=](Fn<void()> close) {
				add();
				close();
			},
			.confirmText = tr::lng_pluma_music_download(),
			.title = tr::lng_pluma_music_download_all(),
		}));
	};
	if (whole) {
		start(std::move(tracks));
		return;
	}
	const auto query = v::match(list.what, [](const Playlist &playlist) {
		return Music::Query(Music::PlaylistQuery{ playlist });
	}, [](const auto &) {
		return Music::Query(Music::LibraryQuery{ Filter::Tracks });
	});
	_music->cancel(base::take(_collectRequestId));
	_collecting = true;
	collect(query, QString(), {}, [=](std::vector<Track> all) {
		_collecting = false;
		start(std::move(all));
	}, [=](Error error) {
		_collecting = false;
		controller->showToast(LoadErrorText(error));
	});
}

void Page::addDownloadRow() {
	const auto downloads = &_music->downloads();
	const auto list = DownloadedList{ Liked() };
	// Counted by the tracks of the list itself, as its pages come.
	const auto text = [=] {
		const auto state = downloads->state(downloadIds(
			list,
			_tracks ? _tracks->tracks() : std::vector<Track>()));
		const auto whole = downloads->liked()
			|| (_tracks && _tracks->nextOffset().isEmpty());
		return _collecting.current()
			? tr::lng_pluma_music_download_waiting(tr::now)
			: (state.waiting > 0 && downloads->liked())
			? (tr::lng_pluma_music_downloading(tr::now)
				+ u" \u00B7 %1 / %2"_q.arg(state.done).arg(state.total))
			: (whole && state.finished())
			? tr::lng_pluma_music_downloaded(tr::now)
			: tr::lng_pluma_music_download_all(tr::now);
	};
	AddIconRow(
		this,
		rpl::single(rpl::empty) | rpl::then(rpl::merge(
			downloads->changes(),
			_collecting.changes() | rpl::to_empty
		)) | rpl::map(text) | rpl::distinct_until_changed(),
		st::plumaMusicLibraryDownloads
	)->setClickedCallback([=] {
		if (_tracks) {
			const auto whole = _tracks->nextOffset().isEmpty();
			if (downloads->liked() || whole) {
				toggleDownload(list, _tracks->tracks(), whole);
			} else {
				// Those of the first page may be here one by one.
				toggleDownload(list, {}, false);
			}
		}
	});
}

void Page::fillTransfers() {
	startOver();
	add(object_ptr<TransfersView>(this, _controller));
	finish();
}

void Page::fillMissing(const std::vector<QString> &names) {
	startOver();
	if (names.empty()) {
		AddMessage(this, tr::lng_pluma_music_empty(tr::now));
	} else {
		auto text = QStringList();
		for (const auto &name : names) {
			text.push_back(name);
		}
		add(
			object_ptr<Ui::FlatLabel>(
				this,
				text.join(QChar('\n')),
				st::plumaMusicMissing),
			st::plumaMusicHeaderPadding)->setSelectable(true);
	}
	finish();
}

void Page::addDownloadButton(
		not_null<Ui::IconButton*> button,
		DownloadedList list,
		std::vector<Track> tracks,
		bool whole) {
	const auto downloads = &_music->downloads();
	const auto loading = button->lifetime().make_state<
		Ui::InfiniteRadialAnimation>(
			[=] { button->update(); },
			st::plumaMusicHeaderLoading);
	button->paintRequest() | rpl::on_next([=] {
		if (loading->animating()) {
			auto p = QPainter(button);
			const auto size = st::plumaMusicHeaderLoading.size;
			loading->draw(
				p,
				QPoint(
					(button->width() - size.width()) / 2,
					(button->height() - size.height()) / 2),
				button->width());
		}
	}, button->lifetime());
	rpl::single(rpl::empty) | rpl::then(
		rpl::merge(
			downloads->changes(),
			_collecting.changes() | rpl::to_empty)
	) | rpl::on_next([=] {
		const auto ids = downloadIds(list, tracks);
		const auto state = downloads->state(ids);
		const auto now = state.finished()
			&& (whole || ids.size() > tracks.size());
		const auto working = !now
			&& (state.waiting > 0 || _collecting.current());
		if (working && !loading->animating()) {
			loading->start();
		} else if (!working && loading->animating()) {
			loading->stop(anim::type::instant);
		}
		button->setIconOverride(
			(working
				? &st::plumaMusicNoIcon
				: now
				? &st::plumaMusicHeaderDownloaded
				: &st::plumaMusicHeaderDownload),
			(working
				? &st::plumaMusicNoIcon
				: now
				? &st::plumaMusicHeaderDownloaded
				: &st::plumaMusicHeaderDownloadOver));
		button->setAccessibleName(now
			? tr::lng_pluma_music_remove_download(tr::now)
			: working
			? tr::lng_context_cancel_download(tr::now)
			: tr::lng_pluma_music_download(tr::now));
	}, button->lifetime());
	button->setClickedCallback([=] {
		toggleDownload(list, tracks, whole);
	});
}

} // namespace PlumaMusic
