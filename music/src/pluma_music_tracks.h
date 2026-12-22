/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "pluma_music/pluma_music_cover.h"
#include "pluma_music/pluma_music_player.h"
#include "ui/effects/radial_animation.h"
#include "ui/widgets/scroll_area.h"
#include "ui/rp_widget.h"

namespace Ui {
class PopupMenu;
} // namespace Ui

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

// A list of tracks. A press plays the list from that track, or pauses it;
// the heart keeps a track in the library; the menu has the rest.
class TrackList final : public Ui::RpWidget {
public:
	struct Descriptor {
		// The places of a chart; an album has them in place of the covers.
		bool numbered = false;
		bool covers = true;
		// The own playlist it is: its tracks are removed and moved.
		std::optional<Playlist> playlist;
		// Where the rest of the list comes from.
		std::optional<Music::Query> query;
	};

	TrackList(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		Descriptor descriptor);
	~TrackList();

	void setTracks(std::vector<Track> tracks, const QString &nextOffset);
	void addTracks(std::vector<Track> tracks, const QString &nextOffset);
	[[nodiscard]] const std::vector<Track> &tracks() const;
	[[nodiscard]] const QString &nextOffset() const;
	void setReordering(bool reordering);
	void playAll(bool shuffled);

	// The end of what is loaded is near.
	[[nodiscard]] rpl::producer<> preloadRequests() const;
	[[nodiscard]] rpl::producer<Ui::ScrollToRequest> scrollToRequests() const;

	QAccessible::Role accessibilityRole() override;
	Qt::FocusPolicy accessibilityFocusPolicy() override;
	int accessibilityChildCount() const override;
	QString accessibilityChildName(int index) const override;
	QAccessible::Role accessibilityChildRole() const override;
	QAccessible::State accessibilityChildState(int index) const override;
	QRect accessibilityChildRect(int index) const override;
	bool accessibilityChildSupportsActions(int index) const override;
	quintptr accessibilityChildIdentity(int index) const override;
	int accessibilityChildIndexByIdentity(quintptr identity) const override;
	void accessibilityChildSetFocus(quintptr identity) override;
	void accessibilityChildActivate(quintptr identity) override;
	void accessibilityChildShowMenu(quintptr identity) override;

protected:
	int resizeGetHeight(int newWidth) override;
	void visibleTopBottomUpdated(int visibleTop, int visibleBottom) override;
	void paintEvent(QPaintEvent *e) override;
	void mouseMoveEvent(QMouseEvent *e) override;
	void mousePressEvent(QMouseEvent *e) override;
	void mouseReleaseEvent(QMouseEvent *e) override;
	void leaveEventHook(QEvent *e) override;
	void contextMenuEvent(QContextMenuEvent *e) override;
	void keyPressEvent(QKeyEvent *e) override;
	void focusInEvent(QFocusEvent *e) override;
	void focusOutEvent(QFocusEvent *e) override;

private:
	enum class Part {
		Row,
		Heart,
		Menu,
		Album,
	};
	struct Over {
		int index = -1;
		Part part = Part::Row;

		friend inline bool operator==(const Over &, const Over &) = default;
	};

	// A wide list is a table: its columns are named over it, with the numbers
	// before the names and the album after them.
	[[nodiscard]] bool table() const;
	[[nodiscard]] int rowsTop() const;
	[[nodiscard]] int numberLeft() const;
	[[nodiscard]] int coverLeft() const;
	[[nodiscard]] int textLeft() const;
	// Of the column of the albums; empty without it.
	[[nodiscard]] QRect albumRect(int index) const;
	void refreshAlbums();
	void paintTableHeader(QPainter &p);
	[[nodiscard]] QRect rowRect(int index) const;
	[[nodiscard]] QRect partRect(int index, Part part) const;
	[[nodiscard]] Over overAt(QPoint position) const;
	void setOver(Over over);
	void setFocused(int index);
	void paintRow(QPainter &p, int index);
	void paintStatus(QPainter &p, QRect rect, Player::Status status);
	// What of it is on this computer; the width it took.
	int paintDownload(QPainter &p, TrackId id, int left, int middle);
	void activate(Over over);
	void playFrom(int index);
	void toggleSaved(int index);
	void showMenu(int index, QPoint globalPosition);
	void removeFromPlaylist(int index);
	void checkPreload();
	void dragTo(int y);
	void finishDrag();

	const not_null<Window::SessionController*> _controller;
	const not_null<Music*> _music;
	const Descriptor _descriptor;

	std::vector<Track> _tracks;
	QString _nextOffset;
	Covers _covers;
	Player::State _state;
	Ui::InfiniteRadialAnimation _preparing;

	Over _over;
	Over _pressed;
	int _focused = -1;
	int _menuIndex = -1;
	bool _reordering = false;
	int _dragging = -1;
	int _dragFrom = -1;
	bool _albums = false;
	int _visibleTop = 0;
	int _visibleBottom = 0;
	base::unique_qptr<Ui::PopupMenu> _menu;
	rpl::event_stream<> _preloadRequests;
	rpl::event_stream<Ui::ScrollToRequest> _scrollToRequests;

};

} // namespace PlumaMusic
