/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "pluma_music/pluma_music_page.h"
#include "window/section_memento.h"
#include "window/section_widget.h"

namespace Info::Profile {
class TabsStrip;
} // namespace Info::Profile

namespace Main {
class Session;
} // namespace Main

namespace Ui {
class IconButton;
class RpWidget;
class ScrollArea;
} // namespace Ui

namespace PlumaMusic {

class Notice;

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

	void showRoot(PageId id);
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
	const object_ptr<Notice> _notice;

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
	explicit PageMemento(PageId id, int scrollTop = 0);

	object_ptr<Window::SectionWidget> createWidget(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		Window::Column column,
		const QRect &geometry) override;

	[[nodiscard]] const PageId &id() const;
	[[nodiscard]] int scrollTop() const;

private:
	const PageId _id;
	const int _scrollTop = 0;

};

class PageSection final : public Window::SectionWidget {
public:
	PageSection(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		PageId id,
		int scrollTop);
	~PageSection();

	bool showInternal(
		not_null<Window::SectionMemento*> memento,
		const Window::SectionShow &params) override;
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
	void restoreScroll();

	const PageId _id;
	const object_ptr<Ui::RpWidget> _topBar;
	const object_ptr<Ui::ScrollArea> _scroll;
	const object_ptr<Notice> _notice;
	const not_null<Page*> _page;
	int _restoreScrollTop = 0;

};

} // namespace PlumaMusic
