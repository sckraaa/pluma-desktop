/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_section.h"

#include "base/unique_qptr.h"
#include "core/application.h"
#include "core/core_settings.h"
#include "data/data_user.h"
#include "history/history.h"
#include "history/history_item.h"
#include "info/profile/tabs/info_profile_tabs_strip.h"
#include "info/stories/info_stories_widget.h"
#include "info/info_memento.h"
#include "lang/lang_keys.h"
#include "main/main_app_config.h"
#include "main/main_session.h"
#include "mainwidget.h"
#include "mainwindow.h"
#include "pluma_music/pluma_music_capability.h"
#include "pluma_music/pluma_music_full.h"
#include "pluma_music/pluma_music_notice.h"
#include "pluma_music/pluma_music_rows.h"
#include "settings/settings_common.h"
#include "ui/controls/userpic_button.h"
#include "ui/effects/animations.h"
#include "ui/widgets/fields/input_field.h"
#include "ui/widgets/buttons.h"
#include "ui/widgets/scroll_area.h"
#include "ui/wrap/vertical_layout.h"
#include "ui/painter.h"
#include "ui/ui_utility.h"
#include "window/window_controller.h"
#include "window/window_separate_id.h"
#include "window/window_session_controller.h"
#include "styles/style_chat.h"
#include "styles/style_dialogs.h"
#include "styles/style_info.h"
#include "styles/style_pluma_music.h"
#include "styles/style_widgets.h"

namespace PlumaMusic {
namespace {

constexpr auto kSuggestDelay = crl::time(250);
constexpr auto kSearchDelay = crl::time(800);
constexpr auto kRecentLimit = 10;
constexpr auto kQueryLimit = 200;

[[nodiscard]] std::string RecentKey(not_null<Main::Session*> session) {
	// Of the account: another one on this computer has its own.
	return "pluma-music-searches-" + std::to_string(session->uniqueId());
}

[[nodiscard]] QStringList RecentSearches(not_null<Main::Session*> session) {
	return QString::fromUtf8(
		Core::App().settings().readPref<QByteArray>(RecentKey(session))
	).split(QChar('\n'), Qt::SkipEmptyParts);
}

void SaveRecentSearch(
		not_null<Main::Session*> session,
		const QString &text,
		const QString &replaced) {
	auto list = RecentSearches(session);
	list.removeAll(text);
	if (!replaced.isEmpty()) {
		list.removeAll(replaced);
	}
	list.push_front(text);
	while (list.size() > kRecentLimit) {
		list.pop_back();
	}
	Core::App().settings().writePref<QByteArray>(
		RecentKey(session),
		list.join(QChar('\n')).toUtf8());
	Core::App().saveSettingsDelayed();
}

struct ShownChange {
	not_null<Window::SessionController*> controller;
	bool shown = false;
};

[[nodiscard]] rpl::event_stream<ShownChange> &ShownChanges() {
	static auto result = rpl::event_stream<ShownChange>();
	return result;
}

void SetupPageScroll(
		not_null<Ui::ScrollArea*> scroll,
		not_null<Page*> page) {
	page->scrollToRequests(
	) | rpl::on_next([=](Ui::ScrollToRequest request) {
		scroll->scrollTo(request);
	}, page->lifetime());

	// What is seen: a list asks for its next page by that.
	rpl::combine(
		scroll->scrollTopValue(),
		scroll->heightValue(),
		page->heightValue()
	) | rpl::on_next([=](int top, int height, int) {
		page->setVisibleTopBottom(top, top + height);
	}, page->lifetime());
}

} // namespace

bool Available(not_null<Main::Session*> session) {
	if constexpr (kCapability > 0) {
		return session->plumaMusic().available();
	} else {
		return false;
	}
}

rpl::producer<bool> AvailableValue(not_null<Main::Session*> session) {
	return session->appConfig().value(
	) | rpl::map([=] {
		return Available(session);
	}) | rpl::distinct_until_changed();
}

rpl::producer<bool> ShownValue(
		not_null<Window::SessionController*> controller) {
	const auto main = controller->widget()->sessionContent();
	const auto shown = main
		&& (dynamic_cast<Section*>(main->firstSection()) != nullptr);
	return rpl::single(shown) | rpl::then(ShownChanges().events(
	) | rpl::filter([=](const ShownChange &change) {
		return (change.controller == controller);
	}) | rpl::map([](const ShownChange &change) {
		return change.shown;
	}));
}

void Show(not_null<Window::SessionController*> controller) {
	if (!Available(&controller->session())) {
		return;
	}
	controller->content()->showFirstSection(
		std::make_shared<SectionMemento>(),
		anim::type::normal);
}

void Open(not_null<Window::SessionController*> controller, PageId id) {
	if (!Available(&controller->session())) {
		return;
	}
	controller->showSection(std::make_shared<PageMemento>(std::move(id)));
}

bool ShowForTrack(
		not_null<Window::SessionController*> controller,
		not_null<const HistoryItem*> item) {
	const auto player = Player::Playing(item);
	if (!player) {
		return false;
	}
	const auto session = &item->history()->session();
	if (session == &controller->session()) {
		ShowPlayer(controller);
	} else if (const auto window = Core::App().windowFor(
			not_null(&session->account()))) {
		if (const auto other = window->sessionController()) {
			window->activate();
			ShowPlayer(other);
		}
	}
	return true;
}

object_ptr<Window::SectionWidget> SectionMemento::createWidget(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		Window::Column column,
		const QRect &geometry) {
	auto result = object_ptr<Section>(parent, controller);
	result->setGeometry(geometry);
	return result;
}

class Section::TopBar final : public Ui::RpWidget {
public:
	TopBar(
		QWidget *parent,
		not_null<Window::SessionController*> controller);

	[[nodiscard]] rpl::producer<> backRequests() const;
	[[nodiscard]] rpl::producer<> searchRequests() const;
	[[nodiscard]] rpl::producer<QString> queryChanges() const;
	[[nodiscard]] rpl::producer<> submits() const;

	void toggleSearch(bool shown);
	void setQuery(const QString &query);
	bool setSearchFocus();

protected:
	int resizeGetHeight(int newWidth) override;
	void resizeEvent(QResizeEvent *e) override;
	void paintEvent(QPaintEvent *e) override;

private:
	void updateControlsGeometry();

	const object_ptr<Ui::IconButton> _back;
	const object_ptr<Ui::IconButton> _search;
	const object_ptr<Ui::UserpicButton> _userpic;
	object_ptr<Ui::InputField> _field = { nullptr };
	object_ptr<Ui::CrossButton> _clear = { nullptr };
	QString _title;
	rpl::event_stream<> _searchRequests;
	rpl::event_stream<QString> _queryChanges;
	rpl::event_stream<> _submits;
	rpl::event_stream<> _cancels;

};

Section::TopBar::TopBar(
	QWidget *parent,
	not_null<Window::SessionController*> controller)
: RpWidget(parent)
, _back(this, st::historyTopBarBack)
, _search(this, st::topBarSearch)
, _userpic(this, controller->session().user(), st::plumaMusicUserpic) {
	setAttribute(Qt::WA_OpaquePaintEvent);

	_back->setAccessibleName(tr::lng_go_back(tr::now));
	_search->setAccessibleName(tr::lng_dlg_filter(tr::now));
	_search->setClickedCallback([=] { _searchRequests.fire({}); });
	_userpic->setAccessibleName(tr::lng_pluma_music_my_profile(tr::now));
	_userpic->setClickedCallback([=] {
		controller->showSection(
			Info::Stories::MakeMyProfile(controller->session().user()));
	});

	tr::lng_pluma_music_title(
	) | rpl::on_next([=](const QString &title) {
		_title = title;
		update();
	}, lifetime());
}

rpl::producer<> Section::TopBar::backRequests() const {
	return rpl::merge(
		_back->clicks() | rpl::to_empty,
		_cancels.events());
}

rpl::producer<> Section::TopBar::searchRequests() const {
	return _searchRequests.events();
}

rpl::producer<QString> Section::TopBar::queryChanges() const {
	return _queryChanges.events();
}

rpl::producer<> Section::TopBar::submits() const {
	return _submits.events();
}

void Section::TopBar::toggleSearch(bool shown) {
	if (shown == (_field != nullptr)) {
		return;
	} else if (!shown) {
		_field.destroy();
		_clear.destroy();
	} else {
		_field.create(
			this,
			st::dialogsFilter,
			tr::lng_pluma_music_search_hint());
		_field->setMaxLength(kQueryLimit);
		_field->setFocusPolicy(Qt::StrongFocus);
		_field->show();
		_clear.create(this, st::dialogsCancelSearch);
		_clear->setAccessibleName(tr::lng_sr_cancel_search(tr::now));
		_clear->setClickedCallback([=] {
			setQuery(QString());
			_queryChanges.fire(QString());
			_field->setFocus();
		});
		_field->changes() | rpl::on_next([=] {
			const auto text = _field->getLastText();
			_clear->toggle(!text.isEmpty(), anim::type::normal);
			_queryChanges.fire_copy(text);
		}, _field->lifetime());
		_field->submits() | rpl::on_next([=] {
			_submits.fire({});
		}, _field->lifetime());
		_field->cancelled() | rpl::on_next([=] {
			_cancels.fire({});
		}, _field->lifetime());
	}
	_search->setVisible(!shown);
	_userpic->setVisible(!shown);
	updateControlsGeometry();
	update();
	if (shown) {
		_field->setFocusFast();
	}
}

void Section::TopBar::setQuery(const QString &query) {
	if (_field && _field->getLastText() != query) {
		_field->setText(query);
		_field->setCursorPosition(query.size());
		_clear->toggle(!query.isEmpty(), anim::type::normal);
	}
}

bool Section::TopBar::setSearchFocus() {
	if (!_field) {
		return false;
	}
	_field->setFocus();
	return true;
}

int Section::TopBar::resizeGetHeight(int newWidth) {
	return st::topBarHeight;
}

void Section::TopBar::resizeEvent(QResizeEvent *e) {
	updateControlsGeometry();
}

void Section::TopBar::updateControlsGeometry() {
	_back->moveToLeft(0, 0);
	const auto right = st::plumaMusicTopRight;
	_userpic->moveToRight(right, 0);
	_search->moveToRight(right + _userpic->width(), 0);
	if (!_field) {
		return;
	}
	const auto left = _back->width();
	const auto skip = st::dialogsFilterSkip + st::dialogsFilterPadding.x();
	const auto fieldWidth = std::max(width() - left - skip, 0);
	_field->setGeometryToLeft(
		left,
		(height() - _field->height()) / 2,
		fieldWidth,
		_field->height());
	_clear->moveToLeft(
		left + fieldWidth - _clear->width(),
		_field->y());
	_clear->raise();
}

void Section::TopBar::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	p.fillRect(e->rect(), st::topBarBg);
	if (_field) {
		return;
	}
	const auto &font = st::historySavedFont;
	const auto left = _back->width() + st::normalFont->spacew;
	const auto available = _search->x() - left;
	if (available > 0) {
		p.setPen(st::dialogsNameFg);
		p.setFont(font);
		p.drawText(
			left,
			(height() - font->height) / 2 + font->ascent,
			font->elided(_title, available));
	}
}

Section::Section(
	QWidget *parent,
	not_null<Window::SessionController*> controller)
: SectionWidget(parent, controller)
, _music(&controller->session().plumaMusic())
, _topBar(this, controller)
, _strip(
	this,
	st::infoProfileTabsStrip,
	Info::Profile::TabsStrip::WidthMode::Equal)
, _filters(this, st::infoProfileTabsStrip)
, _scroll(this)
, _notice(this, _music)
, _searchTimer([=] { searchNow(); })
, _suggestTimer([=] { requestSuggestions(); }) {
	setAttribute(Qt::WA_OpaquePaintEvent);

	_topBar->backRequests() | rpl::on_next([=] {
		crl::on_main(this, [=] {
			if (!showBackInternal()) {
				controller->closeNews();
			}
		});
	}, lifetime());
	_topBar->searchRequests() | rpl::on_next([=] {
		_searching = true;
		_filter = Filter::All;
		_topBar->toggleSearch(true);
		updateSearch(QString());
	}, lifetime());
	_topBar->queryChanges() | rpl::on_next([=](const QString &query) {
		updateSearch(query.trimmed());
	}, lifetime());
	_topBar->submits() | rpl::on_next([=] {
		searchNow();
	}, lifetime());

	_notice->shownValue() | rpl::on_next([=] {
		updateControlsGeometry();
	}, lifetime());

	AvailableValue(
		&controller->session()
	) | rpl::filter([](bool available) {
		return !available;
	}) | rpl::on_next([=] {
		// The server turned the section off.
		crl::on_main(this, [=] {
			controller->closeNews();
		});
	}, lifetime());

	setupStrips();
	updateStrips();
	showRoot(HomePage());
	ShownChanges().fire({ controller, true });
}

Section::~Section() {
	ShownChanges().fire({ controller(), false });
	_music->cancel(_suggestRequestId);
}

void Section::setupStrips() {
	const auto tab = [](int id, const QString &text) {
		return Info::Profile::StripTab{
			.id = QString::number(id),
			.text = { text },
		};
	};
	_strip->setTabs({
		tab(0, tr::lng_pluma_music_main(tr::now)),
		tab(1, tr::lng_pluma_music_library(tr::now)),
	});
	_strip->activated() | rpl::on_next([=](const QString &id) {
		_library = (id.toInt() == 1);
		updateStrips();
		showRoot(_library ? PageId(LibraryPage()) : PageId(HomePage()));
	}, _strip->lifetime());

	const auto filter = [&](Filter value, const QString &text) {
		return tab(int(value), text);
	};
	_filters->setTabs({
		filter(Filter::All, tr::lng_pluma_music_all(tr::now)),
		filter(Filter::Tracks, tr::lng_pluma_music_tracks(tr::now)),
		filter(Filter::Albums, tr::lng_pluma_music_albums(tr::now)),
		filter(Filter::Artists, tr::lng_pluma_music_artists(tr::now)),
		filter(Filter::Playlists, tr::lng_pluma_music_playlists(tr::now)),
	});
	_filters->activated() | rpl::on_next([=](const QString &id) {
		_filter = Filter(id.toInt());
		updateStrips();
		searchNow();
	}, _filters->lifetime());
}

void Section::updateStrips() {
	_strip->setActiveTab(QString::number(_library ? 1 : 0));
	_strip->setVisible(!_searching);
	_filters->setActiveTab(QString::number(int(_filter)));
	_filters->setVisible(_searching && !_query.isEmpty());
	updateControlsGeometry();
}

void Section::showRoot(PageId id) {
	const auto page = _scroll->setOwnedWidget(
		object_ptr<Page>(_scroll, controller(), std::move(id)));
	SetupPageScroll(_scroll.data(), page.data());
	page->filterRequests() | rpl::on_next([=](Filter filter) {
		// The page the request came from goes away with it.
		crl::on_main(this, [=] {
			_filter = filter;
			updateStrips();
			searchNow();
		});
	}, page->lifetime());
	_scroll->scrollToY(0);
	page->resizeToWidth(_scroll->width());
	page->show();
}

void Section::updateSearch(const QString &query) {
	if (!_searching) {
		return;
	}
	const auto was = std::exchange(_query, query);
	updateStrips();
	if (query.isEmpty()) {
		_searched = QString();
		_searchTimer.cancel();
		_suggestTimer.cancel();
		_music->cancel(base::take(_suggestRequestId));
		showRecent();
	} else if (was != query) {
		_suggestTimer.callOnce(kSuggestDelay);
		_searchTimer.callOnce(kSearchDelay);
	}
}

void Section::requestSuggestions() {
	_music->cancel(base::take(_suggestRequestId));
	_suggestRequestId = _music->requestSuggestions(_query, crl::guard(this, [=](
			std::vector<QString> list) {
		_suggestRequestId = 0;
		// Once the search itself began its answer is on the way.
		if (_searchTimer.isActive() && !list.empty()) {
			showSuggestions(list);
		}
	}));
}

void Section::searchNow() {
	_searchTimer.cancel();
	_suggestTimer.cancel();
	_music->cancel(base::take(_suggestRequestId));
	if (!_searching || _query.isEmpty()) {
		return;
	}
	// A search that began while its text was still typed is no search of its
	// own.
	SaveRecentSearch(
		&controller()->session(),
		_query,
		_query.startsWith(_searched) ? _searched : QString());
	_searched = _query;
	showRoot(SearchPage{ _query, _filter });
}

void Section::showSuggestions(const std::vector<QString> &list) {
	const auto content = _scroll->setOwnedWidget(
		object_ptr<Ui::VerticalLayout>(_scroll));
	for (const auto &text : list) {
		Settings::AddButtonWithIcon(
			content,
			rpl::single(text),
			st::plumaMusicSuggestion,
			{ &st::plumaMusicSuggestionIcon }
		)->setClickedCallback([=] {
			chooseSuggestion(text);
		});
	}
	content->resizeToWidth(_scroll->width());
	content->show();
	_scroll->scrollToY(0);
}

void Section::showRecent() {
	const auto content = _scroll->setOwnedWidget(
		object_ptr<Ui::VerticalLayout>(_scroll));
	const auto list = RecentSearches(&controller()->session());
	if (!list.empty()) {
		AddShelfTitle(content, tr::lng_pluma_music_recent_searches());
		for (const auto &text : list) {
			Settings::AddButtonWithIcon(
				content,
				rpl::single(text),
				st::plumaMusicSuggestion,
				{ &st::plumaMusicSuggestionIcon }
			)->setClickedCallback([=] {
				chooseSuggestion(text);
			});
		}
	}
	AddCategories(content, controller());
	content->resizeToWidth(_scroll->width());
	content->show();
	_scroll->scrollToY(0);
}

void Section::chooseSuggestion(const QString &text) {
	// The list the button is in goes away with it.
	crl::on_main(this, [=] {
		_topBar->setQuery(text);
		updateSearch(text);
		searchNow();
	});
}

void Section::closeSearch() {
	_searching = false;
	_query = _searched = QString();
	_searchTimer.cancel();
	_suggestTimer.cancel();
	_music->cancel(base::take(_suggestRequestId));
	_topBar->toggleSearch(false);
	updateStrips();
	showRoot(_library ? PageId(LibraryPage()) : PageId(HomePage()));
	setFocus();
}

bool Section::showInternal(
		not_null<Window::SectionMemento*> memento,
		const Window::SectionShow &params) {
	return dynamic_cast<SectionMemento*>(memento.get()) != nullptr;
}

bool Section::showBackInternal() {
	if (!_searching) {
		return false;
	}
	closeSearch();
	return true;
}

bool Section::floatPlayerHandleWheelEvent(QEvent *e) {
	return _scroll->viewportEvent(e);
}

QRect Section::floatPlayerAvailableRect() {
	return mapToGlobal(_scroll->geometry());
}

void Section::resizeEvent(QResizeEvent *e) {
	updateControlsGeometry();
}

void Section::updateControlsGeometry() {
	if (width() <= 0) {
		return;
	}
	_topBar->resizeToWidth(width());
	_topBar->moveToLeft(0, 0);
	auto top = _topBar->height();
	for (const auto &strip : { _strip.data(), _filters.data() }) {
		if (!strip->isHidden()) {
			strip->resizeToWidth(width());
			strip->moveToLeft(0, top);
			top += strip->height();
		}
	}
	_notice->resizeToWidth(width());
	const auto bottom = _notice->isHidden() ? 0 : _notice->height();
	_notice->moveToLeft(0, height() - _notice->height());
	_scroll->setGeometry(0, top, width(), std::max(
		height() - top - bottom,
		0));
	if (const auto content = static_cast<Ui::RpWidget*>(
			_scroll->widget())) {
		content->resizeToWidth(_scroll->width());
	}
}

void Section::paintEvent(QPaintEvent *e) {
	if (animatingShow()) {
		SectionWidget::paintEvent(e);
		return;
	}
	QPainter(this).fillRect(e->rect(), st::dialogsBg);
}

void Section::keyPressEvent(QKeyEvent *e) {
	if (e->key() != Qt::Key_Escape) {
		e->ignore();
		return;
	}
	e->accept();
	if (!showBackInternal()) {
		controller()->closeNews();
	}
}

void Section::showFinishedHook() {
	// showFinished() has just shown every child.
	_notice->refresh();
	updateStrips();
}

void Section::doSetInnerFocus() {
	if (!_topBar->setSearchFocus()) {
		setFocus();
	}
}

PageMemento::PageMemento(PageId id, int scrollTop)
: _id(std::move(id))
, _scrollTop(scrollTop) {
}

const PageId &PageMemento::id() const {
	return _id;
}

int PageMemento::scrollTop() const {
	return _scrollTop;
}

object_ptr<Window::SectionWidget> PageMemento::createWidget(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		Window::Column column,
		const QRect &geometry) {
	auto result = object_ptr<PageSection>(
		parent,
		controller,
		_id,
		_scrollTop);
	result->setGeometry(geometry);
	return result;
}

PageSection::PageSection(
	QWidget *parent,
	not_null<Window::SessionController*> controller,
	PageId id,
	int scrollTop)
: SectionWidget(parent, controller)
, _id(std::move(id))
, _topBar(this)
, _scroll(this)
, _notice(this, &controller->session().plumaMusic(), [=] {
	const auto first = controller->content()->firstSection();
	return first && !first->isHidden() && dynamic_cast<Section*>(first);
})
, _page(_scroll->setOwnedWidget(
	object_ptr<Page>(_scroll, controller, _id)).data())
, _restoreScrollTop(scrollTop) {
	setAttribute(Qt::WA_OpaquePaintEvent);

	const auto back = Ui::CreateChild<Ui::IconButton>(
		_topBar.data(),
		st::infoTopBarBack);
	back->setAccessibleName(tr::lng_go_back(tr::now));
	back->setClickedCallback([=] {
		crl::on_main(this, [=] {
			controller->showBackFromStack();
		});
	});
	back->moveToLeft(0, 0);
	_topBar->paintRequest() | rpl::on_next([=](QRect clip) {
		auto p = QPainter(_topBar.data());
		p.fillRect(clip, st::topBarBg);
		const auto &font = st::plumaMusicTopTitleFont;
		const auto left = back->width();
		const auto available = _topBar->width()
			- left
			- st::plumaMusicPadding.right();
		p.setFont(font);
		p.setPen(st::windowBoldFg);
		p.drawText(
			left,
			(st::topBarHeight - font->height) / 2 + font->ascent,
			font->elided(PageTitle(_id), available));
		p.fillRect(
			0,
			_topBar->height() - st::lineWidth,
			_topBar->width(),
			st::lineWidth,
			st::shadowFg);
	}, _topBar->lifetime());

	SetupPageScroll(_scroll.data(), _page);
	_page->closeRequests() | rpl::on_next([=] {
		crl::on_main(this, [=] {
			controller->showBackFromStack();
		});
	}, lifetime());
	if (_restoreScrollTop > 0) {
		_page->heightValue() | rpl::on_next([=] {
			restoreScroll();
		}, lifetime());
	}
	_notice->shownValue() | rpl::on_next([=] {
		resizeEvent(nullptr);
	}, lifetime());
}

PageSection::~PageSection() = default;

void PageSection::restoreScroll() {
	// The place is there once the list came.
	if (_restoreScrollTop > 0
		&& _page->height() >= _restoreScrollTop + _scroll->height()) {
		const auto to = base::take(_restoreScrollTop);
		crl::on_main(this, [=] {
			_scroll->scrollToY(to);
		});
	}
}

bool PageSection::showInternal(
		not_null<Window::SectionMemento*> memento,
		const Window::SectionShow &params) {
	const auto page = dynamic_cast<PageMemento*>(memento.get());
	return page && SamePage(page->id(), _id);
}

bool PageSection::sameTypeAs(not_null<Window::SectionMemento*> memento) {
	return dynamic_cast<PageMemento*>(memento.get()) != nullptr;
}

std::shared_ptr<Window::SectionMemento> PageSection::createMemento() {
	return std::make_shared<PageMemento>(_id, _scroll->scrollTop());
}

bool PageSection::hasTopBarShadow() const {
	return true;
}

bool PageSection::floatPlayerHandleWheelEvent(QEvent *e) {
	return _scroll->viewportEvent(e);
}

QRect PageSection::floatPlayerAvailableRect() {
	return mapToGlobal(_scroll->geometry());
}

void PageSection::resizeEvent(QResizeEvent *e) {
	if (width() <= 0) {
		return;
	}
	const auto top = st::topBarHeight;
	_topBar->setGeometry(0, 0, width(), top);
	_notice->resizeToWidth(width());
	const auto bottom = _notice->isHidden() ? 0 : _notice->height();
	_notice->moveToLeft(0, height() - _notice->height());
	_scroll->setGeometry(0, top, width(), std::max(
		height() - top - bottom,
		0));
	_page->resizeToWidth(_scroll->width());
}

void PageSection::paintEvent(QPaintEvent *e) {
	if (animatingShow()) {
		SectionWidget::paintEvent(e);
		return;
	}
	QPainter(this).fillRect(e->rect(), st::windowBg);
}

void PageSection::keyPressEvent(QKeyEvent *e) {
	if (e->key() == Qt::Key_Escape) {
		e->accept();
		controller()->showBackFromStack();
	} else {
		e->ignore();
	}
}

void PageSection::showFinishedHook() {
	// showFinished() has just shown every child.
	_notice->refresh();
}

void PageSection::doSetInnerFocus() {
	setFocus();
}

} // namespace PlumaMusic
