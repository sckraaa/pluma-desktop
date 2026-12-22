/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/weak_ptr.h"
#include "pluma_music/pluma_music_page.h"
#include "window/section_memento.h"
#include "window/section_widget.h"

namespace Data {
class Thread;
} // namespace Data

namespace Info::Profile {
class TabsStrip;
} // namespace Info::Profile

namespace Main {
class Session;
} // namespace Main

namespace Ui {
class AbstractButton;
class IconButton;
class RpWidget;
class ScrollArea;
} // namespace Ui

namespace PlumaMusic {

class Bar;
class GlassButton;
class Notice;
class PageBackground;
class PageSection;
class Sidebar;

// Whether the app shows the section (ADR 0077 of the Pluma server): the
// build knows its constructors (kCapability) and the server turned it on with
// the key pluma_music of the app config.
[[nodiscard]] bool Available(not_null<Main::Session*> session);
[[nodiscard]] rpl::producer<bool> AvailableValue(
	not_null<Main::Session*> session);

// Whether this window shows the section now.
[[nodiscard]] rpl::producer<bool> ShownValue(
	not_null<Window::SessionController*> controller);

// The section takes the place of the chats list, as News does upstream; its
// albums, artists, playlists and lists open where the chats do.
void Show(not_null<Window::SessionController*> controller);
void Open(not_null<Window::SessionController*> controller, PageId id);
// The section for the track the bar over the chats was pressed for.
bool ShowForTrack(
	not_null<Window::SessionController*> controller,
	not_null<const HistoryItem*> item);

// What the window shows in the place of a chat became another thing; from
// inside of MainWidget.
void MainSectionChanged(not_null<Window::SessionController*> controller);
// Whether this section has a player of its own at its bottom, so that the
// app's bar over the chats would say the same twice.
[[nodiscard]] bool ShowsPlayer(Window::SectionWidget *section);

// In a window of one column the section takes the place of the chats list and
// has its tabs over the page, and a page opened from it covers it. Beside the
// chats it is the column of its parts and playlists, and every page is at the
// right, where the chats open.
class SectionMemento final : public Window::SectionMemento {
public:
	object_ptr<Window::SectionWidget> createWidget(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		Window::Column column,
		const QRect &geometry) override;

};

class Section final : public Window::SectionWidget {
public:
	Section(
		QWidget *parent,
		not_null<Window::SessionController*> controller);
	~Section();

	bool showInternal(
		not_null<Window::SectionMemento*> memento,
		const Window::SectionShow &params) override;
	bool showBackInternal() override;

	bool floatPlayerHandleWheelEvent(QEvent *e) override;
	QRect floatPlayerAvailableRect() override;

protected:
	void resizeEvent(QResizeEvent *e) override;
	void paintEvent(QPaintEvent *e) override;
	void keyPressEvent(QKeyEvent *e) override;

	void showFinishedHook() override;
	void doSetInnerFocus() override;

private:
	class TopBar;

	// Follows the window: one column or two, a page or a chat at the right.
	void scheduleSync();
	void sync();
	void setSidebar(bool sidebar);
	void followPage(not_null<PageSection*> page);
	void showBeside(PageId id, bool root, int scrollTop = 0);
	void showSidebar();
	void setTyping(bool typing);
	void requestPlaylists(const QString &offset);

	void showRoot(PageId id, int scrollTop = 0);
	void setupStrips();
	void updateStrips();
	void updateSearch(const QString &query);
	void searchNow();
	void requestSuggestions();
	void showSuggestions(const std::vector<QString> &list);
	void showRecent();
	void chooseSuggestion(const QString &text);
	void closeSearch();
	void updateControlsGeometry();

	const not_null<Music*> _music;
	const object_ptr<TopBar> _topBar;
	const object_ptr<Info::Profile::TabsStrip> _strip;
	const object_ptr<Info::Profile::TabsStrip> _filters; // Of a search.
	const object_ptr<Ui::ScrollArea> _scroll;
	const object_ptr<Ui::AbstractButton> _chats;
	const object_ptr<Notice> _notice;

	// The chat the section was opened over.
	const base::weak_ptr<Data::Thread> _returnTo;
	std::optional<bool> _sidebar;
	bool _syncScheduled = false;
	bool _synced = false;
	bool _closing = false;
	QPointer<QWidget> _page; // The last one at the right.
	QPointer<Sidebar> _nav;
	std::vector<Playlist> _playlists;
	std::vector<Playlist> _playlistsLoading;
	std::optional<Error> _playlistsError;
	Music::RequestId _playlistsRequestId = 0;
	bool _typing = false; // In the column: the list of it is of the search.

	bool _library = false;
	bool _searching = false;
	QString _query;
	QString _searched; // The last one asked for of this text.
	Filter _filter = Filter::All;
	base::Timer _searchTimer;
	base::Timer _suggestTimer;
	Music::RequestId _suggestRequestId = 0;

};

class PageMemento final : public Window::SectionMemento {
public:
	explicit PageMemento(
		PageId id,
		int scrollTop = 0,
		bool root = false);

	object_ptr<Window::SectionWidget> createWidget(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		Window::Column column,
		const QRect &geometry) override;

	[[nodiscard]] const PageId &id() const;
	[[nodiscard]] int scrollTop() const;
	[[nodiscard]] bool root() const;

private:
	const PageId _id;
	const int _scrollTop = 0;
	const bool _root = false;

};

class PageSection final : public Window::SectionWidget {
public:
	PageSection(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		PageId id,
		int scrollTop,
		bool root);
	~PageSection();

	[[nodiscard]] const PageId &id() const;
	// Chosen in the column of the section and not opened from a page.
	[[nodiscard]] bool root() const;
	[[nodiscard]] bool showsPlayer() const;
	// Remembers it as the page the section is left on.
	void remember();

	bool showInternal(
		not_null<Window::SectionMemento*> memento,
		const Window::SectionShow &params) override;
	bool showBackInternal() override;
	bool sameTypeAs(not_null<Window::SectionMemento*> memento) override;
	std::shared_ptr<Window::SectionMemento> createMemento() override;
	bool hasTopBarShadow() const override;

	bool floatPlayerHandleWheelEvent(QEvent *e) override;
	QRect floatPlayerAvailableRect() override;

protected:
	void resizeEvent(QResizeEvent *e) override;
	void paintEvent(QPaintEvent *e) override;
	void keyPressEvent(QKeyEvent *e) override;

	void showFinishedHook() override;
	void doSetInnerFocus() override;

private:
	void setupTopBar();
	void setupTitle();
	void setupFilters();
	void setupBar();
	void restoreScroll();
	void goBack();
	void refreshBeside();
	void refreshPlayer();
	void updateControlsGeometry();
	void showFilter(Filter filter);

	const not_null<Music*> _music;
	const PageId _id;
	bool _root = false;
	bool _beside = false; // The chats list or the section is at its left.
	bool _showsPlayer = false;
	const std::unique_ptr<PageBackground> _background;
	const object_ptr<Ui::RpWidget> _topBar;
	const object_ptr<Ui::ScrollArea> _scroll;
	const object_ptr<Notice> _notice;
	const object_ptr<GlassButton> _back;
	const object_ptr<Bar> _bar;
	const not_null<Ui::VerticalLayout*> _content;
	const not_null<Ui::RpWidget*> _title;
	Info::Profile::TabsStrip *_filters = nullptr; // Of a search.
	const not_null<Page*> _page;
	const not_null<Ui::RpWidget*> _bottom;
	int _restoreScrollTop = 0;

};

} // namespace PlumaMusic
