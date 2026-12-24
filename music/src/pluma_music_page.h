/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/timer.h"
#include "pluma_music/pluma_music_session.h"
#include "pluma_music/pluma_music_shelf.h"
#include "ui/widgets/scroll_area.h"
#include "ui/wrap/vertical_layout.h"

namespace Ui {
class IconButton;
class PopupMenu;
} // namespace Ui

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

class TrackList;
struct DownloadedList;

// The screens of the section.
struct HomePage {
};
struct LibraryPage {
};
struct SearchPage {
	QString text;
	Filter filter = Filter::All;
};
struct LibraryListPage {
	Filter filter = Filter::Tracks;
};
struct HistoryPage {
};
struct DownloadsPage {
};
// The lists that are moved from other services, and what of one of them was
// not found.
struct TransferPage {
};
struct TransferMissingPage {
	int64 id = 0;
};
struct ChartPage {
	Chart chart = Chart::Cis;
};
struct AlbumPage {
	AlbumId id = 0;
};
struct ArtistPage {
	ArtistId id = 0;
};
struct PlaylistPage {
	Playlist playlist;
};
// A mix of the home screen: the server gives its tracks there alone.
struct MixPage {
	QString title;
	std::vector<Track> tracks;
};
using PageId = std::variant<
	HomePage,
	LibraryPage,
	SearchPage,
	LibraryListPage,
	HistoryPage,
	DownloadsPage,
	TransferPage,
	TransferMissingPage,
	ChartPage,
	AlbumPage,
	ArtistPage,
	PlaylistPage,
	MixPage>;

// Where the section was left, to open there again.
struct SectionState {
	PageId root = HomePage(); // Of the tabs or of the column at the left.
	int rootScroll = 0;
	std::optional<PageId> page; // Opened from it, beside the column.
	int pageScroll = 0;
};

[[nodiscard]] QString PageTitle(const PageId &id);
// Its picture and its name are its first rows.
[[nodiscard]] bool PageHasHeader(const PageId &id);
// Two pages are of the same thing, whatever they hold.
[[nodiscard]] bool SamePage(const PageId &a, const PageId &b);

// The charts and the genres of the home screen, for a search not begun yet.
void AddCategories(
	not_null<Ui::VerticalLayout*> container,
	not_null<Window::SessionController*> controller);

// One screen: asks the server for what it shows and keeps it as it changes.
class Page final : public Ui::VerticalLayout {
public:
	Page(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		PageId id);
	~Page();

	[[nodiscard]] const PageId &id() const;
	// The page is of something that is no more.
	[[nodiscard]] rpl::producer<> closeRequests() const;
	// The part of a search the person wants the rest of.
	[[nodiscard]] rpl::producer<Filter> filterRequests() const;
	// Relative to the page.
	[[nodiscard]] rpl::producer<Ui::ScrollToRequest> scrollToRequests() const;

private:
	struct HeaderDescriptor;

	void load();
	void loadList();
	void loadMore();
	void reloadForLibrary();
	void startOver();
	void showLoading();
	void showError(Error error);
	void finish();

	void fillHome(const std::vector<HomeSection> &sections);
	void addLibraryRows();
	void fillLibrary(Items items);
	void fillDownloads();
	void fillSearch(Items items);
	void fillAlbum(AlbumFull full);
	void fillArtist(ArtistFull full);
	void fillPlaylist(PlaylistFull full);
	void fillMix(const MixPage &mix);
	void fillTransfers();
	void fillMissing(const std::vector<QString> &names);
	void addLibraryCards();
	void addDownloadRow();
	void updateLikedDownloads();
	// A list may be of thousands of tracks: its pages come one after another.
	void collect(
		Music::Query query,
		const QString &offset,
		std::vector<Track> known,
		Fn<void(std::vector<Track>)> done,
		Fn<void(Error)> fail);
	void toggleDownload(
		DownloadedList list,
		std::vector<Track> tracks,
		bool whole);
	[[nodiscard]] std::vector<TrackId> downloadIds(
		const DownloadedList &list,
		const std::vector<Track> &tracks) const;
	void fillList(Items items);
	void addListRows(const Items &items);

	void addHeader(HeaderDescriptor descriptor);
	void addDownloadButton(
		not_null<Ui::IconButton*> button,
		DownloadedList list,
		std::vector<Track> tracks,
		bool whole);
	bool showDownloaded();
	void addPlayButtons();
	void addShelf(
		const std::vector<Playlist> &playlists,
		const std::vector<Album> &albums,
		const std::vector<Artist> &artists = {},
		Shelf::Kind kind = Shelf::Kind::Square);
	void addArtistShelf(const std::vector<Artist> &artists, bool stations);
	TrackList *addTracks(
		std::vector<Track> tracks,
		const QString &nextOffset,
		bool numbered,
		bool covers,
		std::optional<Playlist> playlist,
		std::optional<Music::Query> query);
	void toggleReordering();

	void visibleTopBottomUpdated(
		int visibleTop,
		int visibleBottom) override;

	const not_null<Window::SessionController*> _controller;
	const not_null<Music*> _music;
	const PageId _id;

	Music::RequestId _requestId = 0;
	Music::RequestId _moreRequestId = 0;
	Music::RequestId _collectRequestId = 0;
	rpl::variable<bool> _collecting = false;
	int _visibleTop = 0;
	int _visibleBottom = 0;
	int _restoreTop = 0;
	std::optional<Music::Query> _query;
	QString _nextOffset; // Of a list that is not of tracks.
	bool _moreFailed = false;
	bool _filled = false;
	bool _fromDisk = false; // Being filled with what was downloaded.
	bool _onDisk = false; // It is what is shown, until the server answers.
	bool _paged = false; // More than the first page is shown.
	bool _reordering = false;
	bool _reloadAfterReordering = false;
	TrackList *_tracks = nullptr;
	Ui::IconButton *_menuButton = nullptr;
	base::unique_qptr<Ui::PopupMenu> _menu;
	base::Timer _reloadTimer;

	rpl::event_stream<> _closeRequests;
	rpl::event_stream<Filter> _filterRequests;
	rpl::event_stream<Ui::ScrollToRequest> _scrollToRequests;

};

} // namespace PlumaMusic
