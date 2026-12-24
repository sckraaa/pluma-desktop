/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_section.h"

#include "base/unique_qptr.h"
#include "core/application.h"
#include "core/core_settings.h"
#include "data/data_thread.h"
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
#include "media/audio/media_audio.h"
#include "media/player/media_player_instance.h"
#include "pluma_music/pluma_music_bar.h"
#include "pluma_music/pluma_music_capability.h"
#include "pluma_music/pluma_music_full.h"
#include "pluma_music/pluma_music_glass.h"
#include "pluma_music/pluma_music_notice.h"
#include "pluma_music/pluma_music_rows.h"
#include "pluma_music/pluma_music_sidebar.h"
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
constexpr auto kPlaylistsPage = 100;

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

[[nodiscard]] rpl::event_stream<
		not_null<Window::SessionController*>> &MainSectionChanges() {
	static auto result = rpl::event_stream<
		not_null<Window::SessionController*>>();
	return result;
}

[[nodiscard]] Section *SectionOf(
		not_null<Window::SessionController*> controller) {
	const auto main = controller->widget()->sessionContent();
	return main ? dynamic_cast<Section*>(main->firstSection()) : nullptr;
}

// In a window of one column these are the tabs of the section.
[[nodiscard]] bool IsTab(const PageId &id) {
	return v::is<HomePage>(id)
		|| v::is<LibraryPage>(id)
		|| v::is<SearchPage>(id);
}

[[nodiscard]] std::vector<Info::Profile::StripTab> FilterTabs() {
	const auto tab = [](Filter filter, const QString &text) {
		return Info::Profile::StripTab{
			.id = QString::number(int(filter)),
			.text = { text },
		};
	};
	return {
		tab(Filter::All, tr::lng_pluma_music_all(tr::now)),
		tab(Filter::Tracks, tr::lng_pluma_music_tracks(tr::now)),
		tab(Filter::Albums, tr::lng_pluma_music_albums(tr::now)),
		tab(Filter::Artists, tr::lng_pluma_music_artists(tr::now)),
		tab(Filter::Playlists, tr::lng_pluma_music_playlists(tr::now)),
	};
}

// The section is closed: what was at the right before it comes back, unless
// something else was opened there meanwhile.
void LeaveMusic(
		not_null<Window::SessionController*> controller,
		base::weak_ptr<Data::Thread> returnTo) {
	const auto main = controller->widget()->sessionContent();
	if (!main
		|| SectionOf(controller)
		|| !dynamic_cast<PageSection*>(main->plumaMainSection())) {
		return;
	}
	const auto params = Window::SectionShow(
		Window::SectionShow::Way::ClearStack,
		anim::type::instant,
		anim::activation::background);
	if (const auto thread = returnTo.get()) {
		controller->showThread(thread, ShowAtUnreadMsgId, params);
	} else {
		controller->clearSectionStack(params);
	}
}

void SetupPageScroll(
		not_null<Ui::ScrollArea*> scroll,
		not_null<Page*> page) {
	page->scrollToRequests(
	) | rpl::on_next([=](Ui::ScrollToRequest request) {
		scroll->scrollTo({
			page->y() + request.ymin,
			page->y() + request.ymax,
		});
	}, page->lifetime());

	// What is seen: a list asks for its next page by that.
	rpl::combine(
		scroll->scrollTopValue(),
		scroll->heightValue(),
		page->geometryValue()
	) | rpl::on_next([=](int top, int height, QRect geometry) {
		page->setVisibleTopBottom(
			std::max(top - geometry.y(), 0),
			std::max(top - geometry.y() + height, 0));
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

void MainSectionChanged(not_null<Window::SessionController*> controller) {
	MainSectionChanges().fire_copy(controller);
}

bool ShowsPlayer(Window::SectionWidget *section) {
	const auto page = dynamic_cast<PageSection*>(section);
	return page && page->showsPlayer();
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

	[[nodiscard]] rpl::producer<> focuses() const;

	// In the column beside the pages it is what is over the chats list: the
	// menu of the app and the search, at the same places.
	void setSidebar(bool sidebar);
	void toggleSearch(bool shown);
	void setQuery(const QString &query);
	bool setSearchFocus();

protected:
	int resizeGetHeight(int newWidth) override;
	void resizeEvent(QResizeEvent *e) override;
	void paintEvent(QPaintEvent *e) override;

private:
	void updateControlsGeometry();

	const not_null<Window::SessionController*> _controller;
	const object_ptr<Ui::IconButton> _menu;
	const object_ptr<Ui::IconButton> _back;
	const object_ptr<Ui::IconButton> _search;
	const object_ptr<Ui::UserpicButton> _userpic;
	object_ptr<Ui::InputField> _field = { nullptr };
	object_ptr<Ui::CrossButton> _clear = { nullptr };
	QString _title;
	bool _sidebar = false;
	bool _searching = false;
	rpl::event_stream<> _searchRequests;
	rpl::event_stream<> _focuses;
	rpl::event_stream<QString> _queryChanges;
	rpl::event_stream<> _submits;
	rpl::event_stream<> _cancels;

};

Section::TopBar::TopBar(
	QWidget *parent,
	not_null<Window::SessionController*> controller)
: RpWidget(parent)
, _controller(controller)
, _menu(this, st::dialogsMenuToggle)
, _back(this, st::historyTopBarBack)
, _search(this, st::topBarSearch)
, _userpic(this, controller->session().user(), st::plumaMusicUserpic) {
	setAttribute(Qt::WA_OpaquePaintEvent);

	_menu->setAccessibleName(tr::lng_main_menu(tr::now));
	_menu->setClickedCallback([=] {
		controller->widget()->showMainMenu();
	});
	_menu->hide();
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

rpl::producer<> Section::TopBar::focuses() const {
	return _focuses.events();
}

void Section::TopBar::setSidebar(bool sidebar) {
	_sidebar = sidebar;
	toggleSearch(_searching);
}

void Section::TopBar::toggleSearch(bool searching) {
	_searching = searching;
	const auto shown = searching || _sidebar;
	_menu->setVisible(_sidebar && !_controller->filtersWidth());
	_back->setVisible(!_sidebar);
	if (_clear) {
		_clear->toggle(
			(_sidebar && searching) || !_field->getLastText().isEmpty(),
			anim::type::normal);
	}
	if (shown == (_field != nullptr)) {
		updateControlsGeometry();
		update();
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
			if (_sidebar) {
				_cancels.fire({});
				return;
			}
			setQuery(QString());
			_queryChanges.fire(QString());
			_field->setFocus();
		});
		_field->changes() | rpl::on_next([=] {
			const auto text = _field->getLastText();
			_clear->toggle(
				(_sidebar && _searching) || !text.isEmpty(),
				anim::type::normal);
			_queryChanges.fire_copy(text);
		}, _field->lifetime());
		_field->focusedChanges() | rpl::filter([](bool focused) {
			return focused;
		}) | rpl::on_next([=] {
			_focuses.fire({});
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
	if (searching) {
		_field->setFocusFast();
	}
}

void Section::TopBar::setQuery(const QString &query) {
	if (_field && _field->getLastText() != query) {
		_field->setText(query);
		_field->setCursorPosition(query.size());
		_clear->toggle(
			(_sidebar && _searching) || !query.isEmpty(),
			anim::type::normal);
	}
}

bool Section::TopBar::setSearchFocus() {
	if (!_field || !_searching) {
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
	// As the field over the chats list stands.
	const auto &padding = st::dialogsFilterPadding;
	_menu->moveToLeft(padding.x(), padding.y());
	const auto left = !_sidebar
		? _back->width()
		: ((_menu->isHidden()
			? st::dialogsFilterSkip
			: (padding.x() + _menu->width()))
			+ padding.x());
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
	p.fillRect(e->rect(), _sidebar ? st::dialogsBg : st::topBarBg);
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
, _chats(CreateChatsPill(this, _scroll.data()))
, _notice(this, _music, [=] { return _sidebar.value_or(false); })
, _returnTo([&]() -> base::weak_ptr<Data::Thread> {
	return controller->activeChatCurrent().thread();
}())
, _searchTimer([=] { searchNow(); })
, _suggestTimer([=] { requestHints(); }) {
	setAttribute(Qt::WA_OpaquePaintEvent);

	CreateGlassShadow(_chats.data(), _chats->height() / 2);
	_chats->setClickedCallback([=] {
		crl::on_main(this, [=] { controller->closeNews(); });
	});

	_topBar->backRequests() | rpl::on_next([=] {
		crl::on_main(this, [=] {
			if (!showBackInternal() && !_sidebar.value_or(false)) {
				controller->closeNews();
			}
		});
	}, lifetime());
	_topBar->focuses() | rpl::on_next([=] {
		// Not from inside of the field: the column is filled anew.
		crl::on_main(this, [=] {
			if (_sidebar.value_or(false)) {
				setTyping(true);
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
		if (!_sidebar.value_or(false)) {
			searchNow();
		} else if (!_query.isEmpty()) {
			crl::on_main(this, [=] {
				searchNow();
				setTyping(false);
				setFocus();
			});
		}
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
	_music->player().askPlace();

	rpl::merge(
		MainSectionChanges().events() | rpl::filter([=](
				not_null<Window::SessionController*> changed) {
			return (changed == controller);
		}) | rpl::to_empty,
		controller->adaptive().oneColumnValue() | rpl::to_empty,
		controller->activeChatChanges() | rpl::to_empty
	) | rpl::on_next([=] {
		scheduleSync();
	}, lifetime());
	_music->libraryChanges() | rpl::on_next([=] {
		if (_sidebar.value_or(false)) {
			requestPlaylists(QString());
		}
	}, lifetime());

	setSidebar(!controller->adaptive().isOneColumn());
	ShownChanges().fire({ controller, true });
}

Section::~Section() {
	const auto controller = this->controller();
	ShownChanges().fire({ controller, false });
	_music->cancel(_suggestRequestId);
	_music->cancel(_playlistsRequestId);
	if (_sidebar.value_or(false)) {
		if (const auto main = controller->widget()->sessionContent()) {
			crl::on_main(main, [=, returnTo = _returnTo] {
				LeaveMusic(controller, returnTo);
			});
		}
	}
}

void Section::scheduleSync() {
	if (!_syncScheduled) {
		_syncScheduled = true;
		crl::on_main(this, [=] {
			_syncScheduled = false;
			sync();
		});
	}
}

void Section::sync() {
	const auto content = controller()->widget()->sessionContent();
	if (!content || _closing) {
		return;
	}
	const auto main = content->plumaMainSection();
	const auto page = dynamic_cast<PageSection*>(main);
	const auto opened = !std::exchange(_synced, true);
	const auto beside = !controller()->adaptive().isOneColumn();
	auto &state = _music->sectionState();
	if (_sidebar != beside) {
		setSidebar(beside);
	}
	if (!beside) {
		// A page opened from the section stays over it; the section itself
		// goes back to its column.
		state.page = std::nullopt;
		if (page && page->root() && IsTab(page->id())) {
			controller()->clearSectionStack(Window::SectionShow(
				Window::SectionShow::Way::ClearStack,
				anim::type::instant,
				anim::activation::background));
		}
		return;
	} else if (page) {
		followPage(page);
		return;
	}
	const auto chat = main
		? bool(main->activeChat().key)
		: controller()->mainSectionShown();
	if (!opened && chat) {
		// A chat was opened, from a notification or a message: it comes with
		// the list of the chats.
		_closing = true;
		controller()->closeNews();
	} else if (opened || !main) {
		if (const auto page = state.page) {
			showBeside(*page, false, state.pageScroll);
		} else {
			showBeside(state.root, true, state.rootScroll);
		}
	}
}

void Section::setSidebar(bool sidebar) {
	_sidebar = sidebar;
	auto &state = _music->sectionState();
	if (!sidebar && !IsTab(state.root)) {
		state.root = LibraryPage();
		state.rootScroll = 0;
	}
	const auto search = std::get_if<SearchPage>(&state.root);
	const auto root = state.root;
	_typing = false;
	_library = !v::is<HomePage>(root);
	_searching = (search != nullptr);
	_query = _searched = search ? search->text : QString();
	_filter = search ? search->filter : Filter::All;
	_searchTimer.cancel();
	_suggestTimer.cancel();
	_topBar->setSidebar(sidebar);
	_topBar->toggleSearch(!sidebar && _searching);
	_topBar->setQuery(_query);
	if (sidebar) {
		// Those known stay until the answer: they may have changed while the
		// column was not there.
		requestPlaylists(QString());
		showSidebar();
	} else {
		showRoot(root, state.rootScroll);
	}
	updateStrips();
	_notice->refresh();
}

void Section::followPage(not_null<PageSection*> page) {
	const auto another = (_page != page.get());
	_page = page.get();
	page->remember();
	const auto &state = _music->sectionState();
	if (_nav) {
		_nav->setChosen(page->id(), state.root);
	}
	if (controller()->activeChatCurrent()) {
		// No chat is open: neither its row nor its profile at the side.
		controller()->setActiveChatEntry(Dialogs::Key());
	}
	const auto search = std::get_if<SearchPage>(&state.root);
	if (!another || (_typing && search && page->root())) {
		return;
	}
	if (!search && !_query.isEmpty()) {
		_query = _searched = QString();
		_topBar->setQuery(QString());
	}
	_searching = (search != nullptr);
	_searchTimer.cancel();
	setTyping(false);
	if (!controller()->isLayerShown()) {
		page->setInnerFocus();
	}
}

void Section::showBeside(PageId id, bool root, int scrollTop) {
	const auto typing = _typing;
	controller()->showSection(
		std::make_shared<PageMemento>(std::move(id), scrollTop, root),
		Window::SectionShow(
			Window::SectionShow::Way::ClearStack,
			anim::type::instant,
			anim::activation::background));
	if (typing) {
		// The person goes on typing while the results change.
		_topBar->setSearchFocus();
	}
}

void Section::showSidebar() {
	const auto scrollTop = _nav ? _scroll->scrollTop() : 0;
	const auto nav = _scroll->setOwnedWidget(object_ptr<Sidebar>(
		_scroll,
		controller(),
		_playlists,
		_playlistsError));
	_nav = nav.data();
	nav->choices() | rpl::on_next([=](const PageId &id) {
		crl::on_main(this, [=] {
			showBeside(id, true);
		});
	}, nav->lifetime());
	nav->retries() | rpl::on_next([=] {
		crl::on_main(this, [=] {
			requestPlaylists(QString());
		});
	}, nav->lifetime());
	const auto &state = _music->sectionState();
	nav->setChosen(state.page.value_or(state.root), state.root);
	nav->resizeToWidth(_scroll->width());
	nav->show();
	_scroll->scrollToY(scrollTop);
}

void Section::setTyping(bool typing) {
	if (!_sidebar.value_or(false) || _typing == typing) {
		return;
	}
	_typing = typing;
	_topBar->toggleSearch(typing);
	if (!typing) {
		_suggestTimer.cancel();
		_music->cancel(base::take(_suggestRequestId));
		showSidebar();
		return;
	}
	_searching = true;
	if (_query.isEmpty()) {
		showRecent();
	} else {
		requestHints();
	}
}

void Section::requestPlaylists(const QString &offset) {
	_music->cancel(base::take(_playlistsRequestId));
	if (offset.isEmpty()) {
		_playlistsLoading.clear();
	}
	const auto done = [=] {
		if (_sidebar.value_or(false) && !_typing) {
			showSidebar();
		}
	};
	_playlistsRequestId = _music->requestItems(
		Music::LibraryQuery{ Filter::Playlists },
		offset,
		kPlaylistsPage,
		[=](Items items) {
			_playlistsRequestId = 0;
			const auto next = items.playlists.empty()
				? QString()
				: items.nextOffset;
			for (auto &playlist : items.playlists) {
				_playlistsLoading.push_back(std::move(playlist));
			}
			if (!next.isEmpty()) {
				requestPlaylists(next);
				return;
			}
			_playlists = base::take(_playlistsLoading);
			_playlistsError = std::nullopt;
			done();
		},
		[=](Error error) {
			_playlistsRequestId = 0;
			// Those that are known stay.
			_playlistsError = _playlists.empty()
				? std::make_optional(error)
				: std::nullopt;
			done();
		});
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

	_filters->setTabs(FilterTabs());
	_filters->activated() | rpl::on_next([=](const QString &id) {
		_filter = Filter(id.toInt());
		updateStrips();
		searchNow();
	}, _filters->lifetime());
}

void Section::updateStrips() {
	_strip->setActiveTab(QString::number(_library ? 1 : 0));
	const auto sidebar = _sidebar.value_or(false);
	_strip->setVisible(!_searching && !sidebar);
	_filters->setActiveTab(QString::number(int(_filter)));
	_filters->setVisible(_searching && !_query.isEmpty() && !sidebar);
	_chats->setVisible(sidebar);
	updateControlsGeometry();
}

void Section::showRoot(PageId id, int scrollTop) {
	if (_sidebar.value_or(false)) {
		showBeside(std::move(id), true, scrollTop);
		return;
	}
	auto &state = _music->sectionState();
	state.root = id;
	state.rootScroll = scrollTop;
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

	const auto restore = page->lifetime().make_state<int>(scrollTop);
	page->heightValue() | rpl::filter([=](int height) {
		// The place is there once the list came.
		return (*restore > 0) && (height >= *restore + _scroll->height());
	}) | rpl::on_next([=] {
		const auto to = base::take(*restore);
		crl::on_main(page, [=] { _scroll->scrollToY(to); });
	}, page->lifetime());
	_scroll->scrollTopChanges() | rpl::filter([=] {
		return !*restore;
	}) | rpl::on_next([=](int top) {
		_music->sectionState().rootScroll = top;
	}, page->lifetime());
}

void Section::updateSearch(const QString &query) {
	if (!_searching) {
		return;
	}
	const auto was = std::exchange(_query, query);
	if (_sidebar.value_or(false) && !_typing) {
		// Set from here and not by the person.
		return;
	}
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

void Section::requestHints() {
	_music->cancel(base::take(_suggestRequestId));
	_suggestRequestId = _music->requestHints(_query, crl::guard(this, [=](
			Items items) {
		_suggestRequestId = 0;
		// Once the search itself began its answer is on the way.
		const auto wanted = _sidebar.value_or(false)
			? _typing
			: _searchTimer.isActive();
		if (wanted && !items.empty()) {
			showHints(items);
		}
	}));
}

void Section::searchNow() {
	_searchTimer.cancel();
	if (!_typing) {
		_suggestTimer.cancel();
		_music->cancel(base::take(_suggestRequestId));
	}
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

void Section::showHints(const Items &items) {
	const auto content = _scroll->setOwnedWidget(
		object_ptr<Ui::VerticalLayout>(_scroll));
	const auto query = _query;
	Settings::AddButtonWithIcon(
		content,
		rpl::single(query),
		st::plumaMusicSuggestion,
		{ &st::plumaMusicSuggestionIcon }
	)->setClickedCallback([=] {
		chooseSuggestion(query);
	});
	const auto add = [&](CoverRowDescriptor descriptor, Fn<void()> open) {
		AddCoverRow(
			content,
			&controller()->session(),
			std::move(descriptor)
		)->setClickedCallback([=] {
			// The row goes away with the list it is in.
			crl::on_main(this, [=] {
				SaveRecentSearch(
					&controller()->session(),
					query,
					_searched);
				open();
			});
		});
	};
	const auto about = [](const QString &what, const QString &whose) {
		return whose.isEmpty() ? what : (what + u" \u00B7 "_q + whose);
	};
	for (const auto &artist : items.artists) {
		add({
			.cover = MakeCover(artist),
			.round = true,
			.title = artist.name,
			.subtitle = tr::lng_pluma_music_artist(tr::now),
		}, [=] { Open(controller(), ArtistPage{ artist.id }); });
	}
	for (const auto &track : items.tracks) {
		add({
			.cover = MakeCover(track),
			.title = track.title,
			.subtitle = about(
				tr::lng_pluma_music_song(tr::now),
				track.performer),
		}, [=] { _music->player().playAll({ track }, false); });
	}
	for (const auto &album : items.albums) {
		add({
			.cover = MakeCover(album),
			.title = album.title,
			.subtitle = about(
				tr::lng_pluma_music_album(tr::now),
				album.performer),
		}, [=] { Open(controller(), AlbumPage{ album.id }); });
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
		if (_sidebar.value_or(false)) {
			setTyping(false);
			setFocus();
		}
	});
}

void Section::closeSearch() {
	if (_sidebar.value_or(false)) {
		_searching = false;
		_query = _searched = QString();
		_searchTimer.cancel();
		_topBar->setQuery(QString());
		setTyping(false);
		_topBar->toggleSearch(false);
		if (v::is<SearchPage>(_music->sectionState().root)) {
			showRoot(HomePage());
		}
		setFocus();
		return;
	}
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
	if (!_searching && !_typing) {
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
	_chats->moveToLeft(
		(width() - _chats->width()) / 2,
		height() - st::plumaMusicChatsPillBottom - _chats->height(),
		width());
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

PageMemento::PageMemento(PageId id, int scrollTop, bool root)
: _id(std::move(id))
, _scrollTop(scrollTop)
, _root(root) {
}

const PageId &PageMemento::id() const {
	return _id;
}

int PageMemento::scrollTop() const {
	return _scrollTop;
}

bool PageMemento::root() const {
	return _root;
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
		_scrollTop,
		_root);
	result->setGeometry(geometry);
	return result;
}

PageSection::PageSection(
	QWidget *parent,
	not_null<Window::SessionController*> controller,
	PageId id,
	int scrollTop,
	bool root)
: SectionWidget(parent, controller)
, _music(&controller->session().plumaMusic())
, _id(std::move(id))
, _root(root)
, _beside(!controller->adaptive().isOneColumn())
, _background(std::make_unique<PageBackground>())
, _topBar(this)
, _scroll(this)
, _notice(this, _music, [=] {
	// Beside the chats list the bar says the same.
	const auto section = SectionOf(controller);
	return _beside || (section && !section->isHidden());
})
, _back(this, _scroll.data(), st::plumaMusicGlassIcon)
, _bar(this, controller, _scroll.data())
, _content(_scroll->setOwnedWidget(
	object_ptr<Ui::VerticalLayout>(_scroll)).data())
, _title(_content->add(object_ptr<Ui::RpWidget>(_content)))
, _filters(v::is<SearchPage>(_id)
	? _content->add(object_ptr<Info::Profile::TabsStrip>(
		_content,
		st::infoProfileTabsStrip), st::plumaMusicPageFilters)
	: nullptr)
, _page(_content->add(object_ptr<Page>(_content, controller, _id)))
, _bottom(_content->add(object_ptr<Ui::RpWidget>(_content)))
, _restoreScrollTop(scrollTop) {
	setAttribute(Qt::WA_OpaquePaintEvent);

	setupTopBar();
	setupTitle();
	setupFilters();
	setupBar();

	SetupPageScroll(_scroll.data(), _page);
	_page->closeRequests() | rpl::on_next([=] {
		crl::on_main(this, [=] { goBack(); });
	}, lifetime());
	_page->filterRequests() | rpl::on_next([=](Filter filter) {
		crl::on_main(this, [=] { showFilter(filter); });
	}, lifetime());
	if (_restoreScrollTop > 0) {
		_content->heightValue() | rpl::on_next([=] {
			restoreScroll();
		}, lifetime());
	}
	_scroll->scrollTopChanges() | rpl::on_next([=] {
		if (const auto section = SectionOf(controller)
			; section && _beside && !_restoreScrollTop) {
			remember();
		}
	}, lifetime());
	_notice->shownValue() | rpl::on_next([=] {
		updateControlsGeometry();
	}, lifetime());
	controller->adaptive().oneColumnValue(
	) | rpl::on_next([=](bool one) {
		_beside = !one;
		refreshBeside();
	}, lifetime());
}

PageSection::~PageSection() = default;

void PageSection::setupTopBar() {
	const auto back = Ui::CreateChild<Ui::IconButton>(
		_topBar.data(),
		st::infoTopBarBack);
	back->setAccessibleName(tr::lng_go_back(tr::now));
	back->setClickedCallback([=] {
		crl::on_main(this, [=] { goBack(); });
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

	_back->setAccessibleName(tr::lng_go_back(tr::now));
	_back->setClickedCallback([=] {
		crl::on_main(this, [=] { goBack(); });
	});
	CreateGlassShadow(_back.data(), _back->height() / 2);
}

void PageSection::setupTitle() {
	const auto user = controller()->session().user();
	const auto userpic = Ui::CreateChild<Ui::UserpicButton>(
		_title.get(),
		user,
		st::plumaMusicPageUserpic);
	userpic->setAccessibleName(tr::lng_pluma_music_my_profile(tr::now));
	userpic->setClickedCallback([=] {
		controller()->showSection(Info::Stories::MakeMyProfile(user));
	});
	_title->widthValue() | rpl::on_next([=](int width) {
		userpic->moveToRight(
			ContentPadding(width),
			st::plumaMusicPageUserpicTop,
			width);
	}, userpic->lifetime());
	_title->paintRequest() | rpl::on_next([=] {
		if (PageHasHeader(_id)) {
			return;
		}
		auto p = QPainter(_title.get());
		const auto &font = st::plumaMusicPageTitleFont;
		const auto padding = ContentPadding(_title->width());
		const auto left = padding + (_back->isHidden()
			? 0
			: (_back->width() + st::plumaMusicPadding.left()));
		p.setFont(font);
		p.setPen(st::windowBoldFg);
		p.drawText(
			left,
			st::plumaMusicPageUserpicTop
				+ (userpic->height() - font->height) / 2
				+ font->ascent,
			font->elided(PageTitle(_id), userpic->x() - padding - left));
	}, _title->lifetime());
}

void PageSection::setupFilters() {
	if (!_filters) {
		return;
	}
	_filters->setTabs(FilterTabs());
	_filters->setActiveTab(
		QString::number(int(v::get<SearchPage>(_id).filter)));
	_filters->activated() | rpl::on_next([=](const QString &id) {
		crl::on_main(this, [=] { showFilter(Filter(id.toInt())); });
	}, _filters->lifetime());
}

void PageSection::setupBar() {
	CreateGlassShadow(_bar.data(), st::plumaMusicBarHeight / 2);
	_bar->neededValue(
	) | rpl::on_next([=] {
		refreshPlayer();
	}, lifetime());
	Media::Player::instance()->updatedNotifier(
	) | rpl::on_next([=] {
		// A voice message has the app's bar while it plays.
		refreshPlayer();
	}, lifetime());
	_bar->events() | rpl::filter([](not_null<QEvent*> e) {
		return (e->type() == QEvent::Wheel);
	}) | rpl::on_next([=](not_null<QEvent*> e) {
		_scroll->viewportEvent(e);
	}, _bar->lifetime());
}

const PageId &PageSection::id() const {
	return _id;
}

bool PageSection::root() const {
	return _root;
}

bool PageSection::showsPlayer() const {
	return _showsPlayer;
}

void PageSection::remember() {
	auto &state = _music->sectionState();
	const auto top = _restoreScrollTop
		? _restoreScrollTop
		: _scroll->scrollTop();
	if (_root) {
		state.root = _id;
		state.rootScroll = top;
		state.page = std::nullopt;
	} else {
		state.page = _id;
		state.pageScroll = top;
	}
}

void PageSection::showFilter(Filter filter) {
	const auto text = v::get<SearchPage>(_id).text;
	controller()->showSection(
		std::make_shared<PageMemento>(SearchPage{ text, filter }, 0, _root),
		Window::SectionShow(
			Window::SectionShow::Way::ClearStack,
			anim::type::instant));
}

void PageSection::refreshPlayer() {
	const auto shows = _beside
		&& _bar->needed()
		&& (!_music->player().current()
			|| (Media::Player::instance()->getActiveType()
				== AudioMsgId::Type::Song));
	if (_showsPlayer == shows && _bar->isHidden() != shows) {
		return;
	}
	_showsPlayer = shows;
	_bar->setVisible(shows);
	updateControlsGeometry();
	// The app's own bar gives its place or takes it back.
	crl::on_main(this, [=] {
		if (const auto main = controller()->widget()->sessionContent()) {
			main->plumaPlayerUpdated();
		}
	});
}

void PageSection::refreshBeside() {
	_topBar->setVisible(!_beside);
	_title->setVisible(_beside);
	if (_filters) {
		_filters->setVisible(_beside);
	}
	_back->setVisible(_beside && !_root);
	_notice->refresh();
	refreshPlayer();
	updateControlsGeometry();
	_title->update();
	update();
}

void PageSection::restoreScroll() {
	// The place is there once the list came.
	if (_restoreScrollTop > 0
		&& _content->height() >= _restoreScrollTop + _scroll->height()) {
		crl::on_main(this, [=] {
			_scroll->scrollToY(base::take(_restoreScrollTop));
		});
	}
}

void PageSection::goBack() {
	if (!showBackInternal()) {
		controller()->showBackFromStack();
	}
}

bool PageSection::showBackInternal() {
	const auto section = SectionOf(controller());
	const auto main = controller()->widget()->sessionContent();
	if (!section || !_beside || !main) {
		return false;
	} else if (_root) {
		// From the first page back is to the chats.
		controller()->closeNews();
		return true;
	} else if (main->stackIsEmpty()) {
		// Restored without what was under it.
		const auto &state = _music->sectionState();
		controller()->showSection(
			std::make_shared<PageMemento>(
				state.root,
				state.rootScroll,
				true),
			Window::SectionShow(
				Window::SectionShow::Way::ClearStack,
				anim::type::instant));
		return true;
	}
	return false;
}

bool PageSection::showInternal(
		not_null<Window::SectionMemento*> memento,
		const Window::SectionShow &params) {
	const auto page = dynamic_cast<PageMemento*>(memento.get());
	if (!page || !SamePage(page->id(), _id)) {
		return false;
	} else if (page->root()) {
		// Pressed again in the column: from the start.
		_restoreScrollTop = 0;
		if (!_root) {
			_root = true;
			refreshBeside();
		}
		_scroll->scrollToY(0);
		MainSectionChanged(controller());
	}
	return true;
}

bool PageSection::sameTypeAs(not_null<Window::SectionMemento*> memento) {
	return dynamic_cast<PageMemento*>(memento.get()) != nullptr;
}

std::shared_ptr<Window::SectionMemento> PageSection::createMemento() {
	return std::make_shared<PageMemento>(_id, _scroll->scrollTop(), _root);
}

bool PageSection::hasTopBarShadow() const {
	return !_beside;
}

bool PageSection::floatPlayerHandleWheelEvent(QEvent *e) {
	return _scroll->viewportEvent(e);
}

QRect PageSection::floatPlayerAvailableRect() {
	return mapToGlobal(_scroll->geometry());
}

void PageSection::resizeEvent(QResizeEvent *e) {
	updateControlsGeometry();
}

void PageSection::updateControlsGeometry() {
	if (width() <= 0) {
		return;
	}
	const auto top = _beside ? 0 : st::topBarHeight;
	_topBar->setGeometry(0, 0, width(), st::topBarHeight);
	_notice->resizeToWidth(width());
	const auto bottom = _notice->isHidden() ? 0 : _notice->height();
	_notice->moveToLeft(0, height() - _notice->height());

	const auto &margin = st::plumaMusicBarMargin;
	_bar->resizeToWidth(
		std::max(width() - margin.left() - margin.right(), 0));
	_bar->moveToLeft(
		margin.left(),
		height() - margin.bottom() - _bar->height(),
		width());
	_back->moveToLeft(
		ContentPadding(width()),
		(st::plumaMusicPageUserpicTop
			+ (st::plumaMusicPageUserpic.size.height() - _back->height()) / 2),
		width());

	_title->resize(width(), _beside ? st::plumaMusicPageTop : 0);
	// The last row is never under the bar.
	_bottom->resize(width(), _showsPlayer
		? (_bar->height() + margin.bottom() + st::plumaMusicBottomSkip)
		: 0);
	_scroll->setGeometry(0, top, width(), std::max(
		height() - top - bottom,
		0));
	_content->resizeToWidth(_scroll->width());
}

void PageSection::paintEvent(QPaintEvent *e) {
	if (animatingShow()) {
		SectionWidget::paintEvent(e);
		return;
	}
	auto p = QPainter(this);
	if (_beside) {
		_background->paint(p, size(), e->rect());
	} else {
		p.fillRect(e->rect(), st::windowBg);
	}
}

void PageSection::keyPressEvent(QKeyEvent *e) {
	if (e->key() == Qt::Key_Escape) {
		e->accept();
		crl::on_main(this, [=] { goBack(); });
	} else {
		e->ignore();
	}
}

void PageSection::showFinishedHook() {
	// showFinished() has just shown every child.
	refreshBeside();
}

void PageSection::doSetInnerFocus() {
	setFocus();
}

} // namespace PlumaMusic
