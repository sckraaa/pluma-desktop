/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_attach.h"

#include "api/api_common.h"
#include "base/timer.h"
#include "data/data_session.h"
#include "history/history.h"
#include "history/history_item_helpers.h"
#include "info/profile/tabs/info_profile_tabs_strip.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "main/session/session_show.h"
#include "pluma_music/pluma_music_cover.h"
#include "pluma_music/pluma_music_player.h"
#include "pluma_music/pluma_music_rows.h"
#include "pluma_music/pluma_music_section.h"
#include "pluma_music/pluma_music_share.h"
#include "ui/layers/generic_box.h"
#include "ui/text/format_values.h"
#include "ui/widgets/fields/input_field.h"
#include "ui/widgets/menu/menu_add_action_callback.h"
#include "ui/widgets/menu/menu_add_action_callback_factory.h"
#include "ui/widgets/multi_select.h"
#include "ui/widgets/popup_menu.h"
#include "ui/wrap/slide_wrap.h"
#include "ui/wrap/vertical_layout.h"
#include "ui/painter.h"
#include "ui/vertical_list.h"
#include "window/window_session_controller.h"
#include "styles/style_boxes.h"
#include "styles/style_chat_helpers.h"
#include "styles/style_info.h"
#include "styles/style_layers.h"
#include "styles/style_menu_icons.h"
#include "styles/style_pluma_music.h"
#include "styles/style_share_box.h"
#include "styles/style_widgets.h"

namespace PlumaMusic {
namespace {

constexpr auto kLongPress = crl::time(500);
constexpr auto kSearchDelay = crl::time(400);
constexpr auto kRecent = 5;
constexpr auto kPage = 50;
constexpr auto kSearchLimit = 30;
constexpr auto kSearchHead = 3;
constexpr auto kPreloadScreens = 2;

struct ItemKey {
	int kind = 0;
	int64 id = 0;

	friend inline auto operator<=>(const ItemKey &, const ItemKey &) = default;
};

[[nodiscard]] ItemKey KeyOf(const ShareItem &item) {
	return {
		int(item.index()),
		v::match(item, [](const auto &data) { return int64(data.id); }),
	};
}

// What is chosen in the window and what its rows do.
class Choice final {
public:
	void choose(const ShareItem &item);
	void toggle(const ShareItem &item);
	void clear();
	void setMoment(TrackId id, TimeId moment);

	[[nodiscard]] bool selecting() const;
	// From one; zero for what is not chosen.
	[[nodiscard]] int number(const ShareItem &item) const;
	[[nodiscard]] TimeId moment(const ShareItem &item) const;
	[[nodiscard]] std::vector<SendItem> items() const;
	[[nodiscard]] rpl::producer<int> countValue() const;
	[[nodiscard]] rpl::producer<> changes() const;
	[[nodiscard]] rpl::producer<ShareItem> sends() const;

private:
	std::vector<ShareItem> _items;
	base::flat_map<TrackId, TimeId> _moments;
	rpl::variable<int> _count = 0;
	rpl::event_stream<> _changes;
	rpl::event_stream<ShareItem> _sends;

};

void Choice::choose(const ShareItem &item) {
	if (selecting()) {
		toggle(item);
	} else {
		_sends.fire_copy(item);
	}
}

void Choice::toggle(const ShareItem &item) {
	const auto i = ranges::find(_items, KeyOf(item), KeyOf);
	if (i != end(_items)) {
		_items.erase(i);
	} else {
		_items.push_back(item);
	}
	_count = int(_items.size());
	_changes.fire({});
}

void Choice::clear() {
	_items.clear();
	_count = 0;
	_changes.fire({});
}

void Choice::setMoment(TrackId id, TimeId moment) {
	if (moment > 0) {
		_moments[id] = moment;
	} else {
		_moments.remove(id);
	}
	_changes.fire({});
}

bool Choice::selecting() const {
	return !_items.empty();
}

int Choice::number(const ShareItem &item) const {
	const auto i = ranges::find(_items, KeyOf(item), KeyOf);
	return (i != end(_items)) ? (int(i - begin(_items)) + 1) : 0;
}

TimeId Choice::moment(const ShareItem &item) const {
	const auto track = std::get_if<Track>(&item);
	const auto i = track ? _moments.find(track->id) : end(_moments);
	return (i != end(_moments)) ? i->second : 0;
}

std::vector<SendItem> Choice::items() const {
	return _items | ranges::views::transform([&](const ShareItem &item) {
		return SendItem{ item, moment(item) };
	}) | ranges::to_vector;
}

rpl::producer<int> Choice::countValue() const {
	return _count.value();
}

rpl::producer<> Choice::changes() const {
	return _changes.events();
}

rpl::producer<ShareItem> Choice::sends() const {
	return _sends.events();
}

class PickList final : public Ui::RpWidget {
public:
	PickList(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		not_null<Choice*> choice);

	void add(std::vector<ShareItem> items);
	[[nodiscard]] rpl::producer<> preloadRequests() const;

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
	[[nodiscard]] QRect rowRect(int index) const;
	[[nodiscard]] int indexAt(QPoint position) const;
	// The duration at the right of a track, which opens its timecode.
	[[nodiscard]] QRect momentRect(int index) const;
	void setOver(int index);
	void setFocused(int index);
	void paintRow(QPainter &p, int index);
	void paintCheck(QPainter &p, QRect rect, int number);
	void showMenu(int index, QPoint position);
	void editMoment(int index);

	const not_null<Window::SessionController*> _controller;
	const not_null<Choice*> _choice;
	std::vector<ShareItem> _items;
	Covers _covers;
	int _over = -1;
	int _pressed = -1;
	int _focused = -1;
	bool _pressedMoment = false;
	base::Timer _longPress;
	base::unique_qptr<Ui::PopupMenu> _menu;
	rpl::event_stream<> _preloadRequests;

};

PickList::PickList(
	QWidget *parent,
	not_null<Window::SessionController*> controller,
	not_null<Choice*> choice)
: RpWidget(parent)
, _controller(controller)
, _choice(choice)
, _covers(&controller->session(), [=] { update(); })
, _longPress([=] {
	const auto index = std::exchange(_pressed, -1);
	if (index >= 0) {
		_choice->toggle(_items[index]);
	}
}) {
	setMouseTracking(true);
	setFocusPolicy(Qt::StrongFocus);
	_choice->changes() | rpl::on_next([=] {
		update();
	}, lifetime());
}

void PickList::add(std::vector<ShareItem> items) {
	_items.insert(
		end(_items),
		std::make_move_iterator(begin(items)),
		std::make_move_iterator(end(items)));
	resizeToWidth(width());
	update();
}

rpl::producer<> PickList::preloadRequests() const {
	return _preloadRequests.events();
}

int PickList::resizeGetHeight(int newWidth) {
	return int(_items.size()) * st::plumaMusicRowHeight;
}

void PickList::visibleTopBottomUpdated(int visibleTop, int visibleBottom) {
	const auto visible = visibleBottom - visibleTop;
	if (visible > 0
		&& visibleBottom + kPreloadScreens * visible >= height()) {
		_preloadRequests.fire({});
	}
}

QRect PickList::rowRect(int index) const {
	const auto height = st::plumaMusicRowHeight;
	return QRect(0, index * height, width(), height);
}

int PickList::indexAt(QPoint position) const {
	const auto index = position.y() / st::plumaMusicRowHeight;
	return (rect().contains(position) && index < int(_items.size()))
		? index
		: -1;
}

QRect PickList::momentRect(int index) const {
	if (index < 0 || !v::is<Track>(_items[index])) {
		return QRect();
	}
	const auto row = rowRect(index);
	const auto size = st::plumaMusicPickMomentWidth;
	return QRect(row.x() + row.width() - size, row.y(), size, row.height());
}

void PickList::setOver(int index) {
	if (_over != index) {
		_over = index;
		setCursor((index >= 0) ? style::cur_pointer : style::cur_default);
		update();
	}
}

void PickList::setFocused(int index) {
	_focused = index;
	if (index >= 0) {
		accessibilityChildFocused(index);
	}
	update();
}

void PickList::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	const auto height = st::plumaMusicRowHeight;
	const auto clip = e->rect();
	const auto from = std::max(clip.y() / height, 0);
	const auto till = std::min(
		(clip.y() + clip.height() + height - 1) / height,
		int(_items.size()));
	for (auto i = from; i < till; ++i) {
		paintRow(p, i);
	}
}

void PickList::paintCheck(QPainter &p, QRect rect, int number) {
	auto hq = PainterHighQualityEnabler(p);
	if (!number) {
		p.setPen(QPen(st::windowSubTextFg, st::lineWidth * 1.5));
		p.setBrush(Qt::NoBrush);
		p.drawEllipse(QRectF(rect).marginsRemoved({ 1., 1., 1., 1. }));
		return;
	}
	p.setPen(Qt::NoPen);
	p.setBrush(st::windowBgActive);
	p.drawEllipse(rect);
	p.setPen(st::windowFgActive);
	p.setFont(st::plumaMusicPickNumberFont);
	p.drawText(rect, QString::number(number), style::al_center);
}

void PickList::paintRow(QPainter &p, int index) {
	const auto &item = _items[index];
	const auto row = rowRect(index);
	if (_over == index || (hasFocus() && _focused == index)) {
		p.fillRect(row, st::windowBgOver);
	}
	auto left = st::plumaMusicPickPadding.left();
	if (_choice->selecting()) {
		const auto size = st::plumaMusicPickCheck;
		paintCheck(
			p,
			QRect(left, row.y() + (row.height() - size) / 2, size, size),
			_choice->number(item));
		left += size + st::plumaMusicPickCheckSkip;
	}
	const auto size = st::plumaMusicRowCover;
	const auto track = std::get_if<Track>(&item);
	_covers.paint(
		p,
		v::match(item, [](const auto &data) { return MakeCover(data); }),
		QRect(left, row.y() + (row.height() - size) / 2, size, size),
		track ? Covers::kCircle : st::plumaMusicRowCoverRadius);
	left += size + st::plumaMusicPickCoverSkip;

	auto right = row.x() + row.width() - st::plumaMusicPickPadding.right();
	if (track) {
		const auto moment = _choice->moment(item);
		const auto text = moment
			? MomentText(moment)
			: MomentText(track->duration);
		const auto &font = moment
			? st::semiboldFont
			: st::plumaMusicRowSubtitleFont;
		p.setFont(font);
		p.setPen(moment ? st::windowActiveTextFg : st::windowSubTextFg);
		const auto width = font->width(text);
		p.drawText(
			right - width,
			row.y() + (row.height() - font->height) / 2 + font->ascent,
			text);
		right -= width + st::plumaMusicRowDurationSkip;
	}

	const auto title = v::match(item, [](const auto &data) {
		return data.title;
	});
	const auto subtitle = v::match(item, [](const Track &data) {
		return data.album.isEmpty()
			? data.performer
			: (data.performer + u" \u00B7 "_q + data.album);
	}, [](const Album &data) {
		return data.year
			? (data.performer + u" \u00B7 "_q + QString::number(data.year))
			: data.performer;
	}, [](const Playlist &data) {
		return !data.about.isEmpty()
			? data.about
			: data.mine
			? tr::lng_pluma_music_your_playlist(tr::now)
			: tr::lng_pluma_music_playlist(tr::now);
	});
	const auto &titleFont = st::semiboldFont;
	p.setFont(titleFont);
	p.setPen(st::windowFg);
	p.drawText(
		left,
		row.y() + st::plumaMusicRowTitleTop + titleFont->ascent,
		titleFont->elided(title, right - left));
	const auto &font = st::plumaMusicRowSubtitleFont;
	p.setFont(font);
	p.setPen(st::windowSubTextFg);
	p.drawText(
		left,
		row.y() + st::plumaMusicRowSubtitleTop + font->ascent,
		font->elided(subtitle, right - left));
}

void PickList::mouseMoveEvent(QMouseEvent *e) {
	setOver(indexAt(e->pos()));
	if (_pressed >= 0 && _over != _pressed) {
		_longPress.cancel();
	}
}

void PickList::leaveEventHook(QEvent *e) {
	setOver(-1);
}

void PickList::mousePressEvent(QMouseEvent *e) {
	if (e->button() == Qt::LeftButton) {
		_pressed = indexAt(e->pos());
		_pressedMoment = momentRect(_pressed).contains(e->pos());
		if (_pressed >= 0 && !_pressedMoment) {
			_longPress.callOnce(kLongPress);
		}
	}
}

void PickList::mouseReleaseEvent(QMouseEvent *e) {
	if (e->button() != Qt::LeftButton) {
		return;
	}
	_longPress.cancel();
	const auto index = std::exchange(_pressed, -1);
	if (index < 0 || indexAt(e->pos()) != index) {
		return;
	} else if (_pressedMoment) {
		editMoment(index);
	} else if (e->modifiers() & (Qt::ControlModifier | Qt::MetaModifier)) {
		_choice->toggle(_items[index]);
	} else {
		_choice->choose(base::duplicate(_items[index]));
	}
}

void PickList::editMoment(int index) {
	const auto track = std::get<Track>(_items[index]);
	const auto chosen = _choice->moment(track);
	const auto choice = _choice;
	const auto selecting = choice->selecting();
	ShowMoment(
		_controller->uiShow(),
		track,
		chosen ? std::make_optional(chosen) : std::nullopt,
		selecting ? tr::lng_box_done() : tr::lng_send_button(),
		crl::guard(this, [=](TimeId moment) {
			choice->setMoment(track.id, moment);
			if (!selecting) {
				choice->choose(track);
			}
		}));
}

void PickList::contextMenuEvent(QContextMenuEvent *e) {
	const auto mouse = (e->reason() == QContextMenuEvent::Mouse);
	const auto index = mouse ? indexAt(e->pos()) : _focused;
	if (index >= 0) {
		showMenu(index, mouse
			? e->globalPos()
			: mapToGlobal(rowRect(index).center()));
	}
}

void PickList::showMenu(int index, QPoint position) {
	const auto item = _items[index];
	_menu = base::make_unique_q<Ui::PopupMenu>(
		this,
		st::popupMenuWithIcons);
	const auto add = Ui::Menu::CreateAddActionCallback(_menu.get());
	if (const auto track = std::get_if<Track>(&item)) {
		const auto player = &_controller->session().plumaMusic().player();
		add(tr::lng_pluma_music_listen(tr::now), crl::guard(player, [=] {
			player->play({ *std::get_if<Track>(&item) }, 0);
		}), &st::plumaMusicMenuPlay);
		add(tr::lng_pluma_music_start_at(tr::now) + u"..."_q, crl::guard(
			this,
			[=] { editMoment(index); }), &st::menuIconReschedule);
	}
	add(_choice->number(item)
		? tr::lng_context_clear_selection(tr::now)
		: tr::lng_context_select_msg(tr::now), crl::guard(this, [=] {
		_choice->toggle(item);
	}), &st::menuIconSelect);
	_menu->popup(position);
}

void PickList::keyPressEvent(QKeyEvent *e) {
	const auto count = int(_items.size());
	const auto key = e->key();
	if (count && (key == Qt::Key_Down || key == Qt::Key_Up)) {
		setFocused((_focused < 0)
			? 0
			: std::clamp(
				_focused + (key == Qt::Key_Down ? 1 : -1),
				0,
				count - 1));
	} else if (_focused >= 0
		&& (key == Qt::Key_Return || key == Qt::Key_Enter)) {
		_choice->choose(base::duplicate(_items[_focused]));
	} else if (_focused >= 0 && key == Qt::Key_Space) {
		_choice->toggle(_items[_focused]);
	} else {
		RpWidget::keyPressEvent(e);
	}
}

void PickList::focusInEvent(QFocusEvent *e) {
	const auto keyboard = (e->reason() == Qt::TabFocusReason)
		|| (e->reason() == Qt::BacktabFocusReason);
	if (keyboard && _focused < 0 && !_items.empty()) {
		setFocused(0);
	}
	update();
}

void PickList::focusOutEvent(QFocusEvent *e) {
	update();
}

QAccessible::Role PickList::accessibilityRole() {
	return QAccessible::List;
}

Qt::FocusPolicy PickList::accessibilityFocusPolicy() {
	return Qt::StrongFocus;
}

int PickList::accessibilityChildCount() const {
	return int(_items.size());
}

QString PickList::accessibilityChildName(int index) const {
	return (index >= 0 && index < int(_items.size()))
		? ShareItemTitle(_items[index])
		: QString();
}

QAccessible::Role PickList::accessibilityChildRole() const {
	return QAccessible::ListItem;
}

QAccessible::State PickList::accessibilityChildState(int index) const {
	auto result = QAccessible::State();
	result.focusable = true;
	result.focused = hasFocus() && (index == _focused);
	result.selected = (index >= 0)
		&& (index < int(_items.size()))
		&& (_choice->number(_items[index]) > 0);
	return result;
}

QRect PickList::accessibilityChildRect(int index) const {
	return rowRect(index);
}

bool PickList::accessibilityChildSupportsActions(int index) const {
	return (index >= 0) && (index < int(_items.size()));
}

quintptr PickList::accessibilityChildIdentity(int index) const {
	// From one: a thing may be there twice, a place may not.
	return quintptr(index + 1);
}

int PickList::accessibilityChildIndexByIdentity(quintptr identity) const {
	const auto index = int(identity) - 1;
	return (index < int(_items.size())) ? index : -1;
}

void PickList::accessibilityChildSetFocus(quintptr identity) {
	if (const auto i = accessibilityChildIndexByIdentity(identity); i >= 0) {
		setFocus();
		setFocused(i);
	}
}

void PickList::accessibilityChildActivate(quintptr identity) {
	if (const auto i = accessibilityChildIndexByIdentity(identity); i >= 0) {
		_choice->choose(base::duplicate(_items[i]));
	}
}

template <typename Item>
[[nodiscard]] std::vector<ShareItem> ToShareItems(
		const std::vector<Item> &list,
		int limit = 0) {
	auto result = std::vector<ShareItem>();
	for (const auto &item : list) {
		if (limit && int(result.size()) == limit) {
			break;
		}
		result.push_back(item);
	}
	return result;
}

// The content of the window: the browse screen or the found.
class PickContent final : public Ui::VerticalLayout {
public:
	PickContent(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		not_null<Choice*> choice,
		Fn<void()> chooseFiles);
	~PickContent();

	void setQuery(const QString &query);

private:
	void cancelRequests();
	void showBrowse();
	void showNow(not_null<Ui::VerticalLayout*> container);
	void showScope(Filter scope);
	void requestScope(
		not_null<Ui::VerticalLayout*> container,
		PickList *list,
		Filter scope,
		QString offset);
	void search();
	void showFound(const Items &items);
	PickList *addList(
		not_null<Ui::VerticalLayout*> container,
		std::vector<ShareItem> items);

	const not_null<Window::SessionController*> _controller;
	const not_null<Music*> _music;
	const not_null<Choice*> _choice;
	const Fn<void()> _chooseFiles;

	QString _query;
	Filter _scope = Filter::Tracks;
	Ui::VerticalLayout *_scoped = nullptr;
	QString _nextOffset;
	base::Timer _searchTimer;
	base::flat_set<Music::RequestId> _requests;
	int _generation = 0;

};

PickContent::PickContent(
	QWidget *parent,
	not_null<Window::SessionController*> controller,
	not_null<Choice*> choice,
	Fn<void()> chooseFiles)
: VerticalLayout(parent)
, _controller(controller)
, _music(&controller->session().plumaMusic())
, _choice(choice)
, _chooseFiles(std::move(chooseFiles))
, _searchTimer([=] { search(); }) {
	showBrowse();
}

PickContent::~PickContent() {
	cancelRequests();
}

void PickContent::cancelRequests() {
	++_generation;
	for (const auto id : base::take(_requests)) {
		_music->cancel(id);
	}
}

void PickContent::setQuery(const QString &query) {
	const auto now = query.trimmed();
	if (_query == now) {
		return;
	}
	_query = now;
	_searchTimer.cancel();
	if (_query.isEmpty()) {
		showBrowse();
	} else {
		_searchTimer.callOnce(kSearchDelay);
	}
}

PickList *PickContent::addList(
		not_null<Ui::VerticalLayout*> container,
		std::vector<ShareItem> items) {
	const auto result = container->add(object_ptr<PickList>(
		container,
		_controller,
		_choice));
	result->add(std::move(items));
	return result;
}

void PickContent::showBrowse() {
	cancelRequests();
	_scoped = nullptr;
	clear();

	Ui::AddSkip(this, st::plumaMusicPickTop);
	showNow(this);
	const auto strip = add(
		object_ptr<Info::Profile::TabsStrip>(this, st::infoProfileTabsStrip),
		st::plumaMusicPickTabsPadding);
	strip->setTabs({
		{ u"tracks"_q, { tr::lng_pluma_music_tracks(tr::now) } },
		{ u"playlists"_q, { tr::lng_pluma_music_playlists(tr::now) } },
		{ u"albums"_q, { tr::lng_pluma_music_albums(tr::now) } },
	});
	const auto idOf = [](Filter scope) {
		return (scope == Filter::Playlists)
			? u"playlists"_q
			: (scope == Filter::Albums)
			? u"albums"_q
			: u"tracks"_q;
	};
	strip->setActiveTab(idOf(_scope));
	strip->activated() | rpl::on_next([=](const QString &id) {
		strip->setActiveTab(id);
		showScope((id == u"playlists"_q)
			? Filter::Playlists
			: (id == u"albums"_q)
			? Filter::Albums
			: Filter::Tracks);
	}, strip->lifetime());

	_scoped = add(object_ptr<Ui::VerticalLayout>(this));
	AddIconRow(
		this,
		tr::lng_music_attach_choose_from_files(),
		st::plumaMusicPickFiles
	)->setClickedCallback(_chooseFiles);
	Ui::AddSkip(this);
	showScope(_scope);
	resizeToWidth(width());
}

void PickContent::showNow(not_null<Ui::VerticalLayout*> container) {
	if (const auto now = _music->player().listened()) {
		Ui::AddSubsectionTitle(container, tr::lng_pluma_music_now_playing());
		addList(container, { *now });
	}
}

void PickContent::showScope(Filter scope) {
	cancelRequests();
	_scope = scope;
	_scoped->clear();
	const auto container = _scoped;
	if (scope == Filter::Tracks) {
		const auto recent = container->add(
			object_ptr<Ui::VerticalLayout>(container));
		const auto generation = _generation;
		_requests.emplace(_music->requestItems(
			Music::HistoryQuery(),
			QString(),
			kRecent,
			crl::guard(recent, [=](Items items) {
				if (generation == _generation && !items.tracks.empty()) {
					Ui::AddSubsectionTitle(
						recent,
						tr::lng_pluma_music_home_recent());
					addList(recent, ToShareItems(items.tracks, kRecent));
					resizeToWidth(width());
				}
			}),
			[](Error) {
				// The list below says what is wrong.
			}));
	}
	requestScope(container, nullptr, scope, QString());
	resizeToWidth(width());
}

void PickContent::requestScope(
		not_null<Ui::VerticalLayout*> container,
		PickList *list,
		Filter scope,
		QString offset) { // A copy: it is _nextOffset, cleared below.
	const auto generation = _generation;
	const auto loading = list ? nullptr : AddLoading(container).get();
	_nextOffset = QString();
	_requests.emplace(_music->requestItems(
		Music::LibraryQuery{ scope },
		offset,
		kPage,
		crl::guard(this, [=](Items items) {
			if (generation != _generation) {
				return;
			}
			delete loading;
			auto rows = !items.tracks.empty()
				? ToShareItems(items.tracks)
				: !items.albums.empty()
				? ToShareItems(items.albums)
				: ToShareItems(items.playlists);
			if (rows.empty() && !list) {
				AddMessage(
					container,
					tr::lng_pluma_music_empty(tr::now),
					(scope == Filter::Playlists
						? QString()
						: tr::lng_pluma_music_empty_library_text(tr::now)));
				resizeToWidth(width());
				return;
			}
			_nextOffset = rows.empty() ? QString() : items.nextOffset;
			if (list) {
				list->add(std::move(rows));
			} else {
				Ui::AddSubsectionTitle(
					container,
					tr::lng_pluma_music_library());
				const auto added = addList(container, std::move(rows));
				added->preloadRequests() | rpl::on_next([=] {
					if (!_nextOffset.isEmpty()) {
						requestScope(container, added, scope, _nextOffset);
					}
				}, added->lifetime());
			}
			resizeToWidth(width());
		}),
		crl::guard(this, [=](Error error) {
			if (generation != _generation) {
				return;
			}
			delete loading;
			AddMessage(
				container,
				LoadErrorText(error),
				QString(),
				tr::lng_pluma_music_retry(tr::now),
				crl::guard(this, [=] {
					crl::on_main(this, [=] { showScope(scope); });
				}));
			resizeToWidth(width());
		})));
}

void PickContent::search() {
	cancelRequests();
	_scoped = nullptr;
	clear();
	AddLoading(this);
	resizeToWidth(width());
	const auto generation = _generation;
	_requests.emplace(_music->requestItems(
		Music::SearchQuery{ _query, Filter::All },
		QString(),
		kSearchLimit,
		crl::guard(this, [=](Items items) {
			if (generation == _generation) {
				showFound(items);
			}
		}),
		crl::guard(this, [=](Error error) {
			if (generation != _generation) {
				return;
			}
			clear();
			AddMessage(
				this,
				LoadErrorText(error),
				QString(),
				tr::lng_pluma_music_retry(tr::now),
				crl::guard(this, [=] {
					crl::on_main(this, [=] { search(); });
				}));
			resizeToWidth(width());
		})));
}

void PickContent::showFound(const Items &items) {
	clear();
	Ui::AddSkip(this, st::plumaMusicPickTop);
	const auto block = [&](
			rpl::producer<QString> title,
			std::vector<ShareItem> list) {
		if (!list.empty()) {
			Ui::AddSubsectionTitle(this, std::move(title));
			addList(this, std::move(list));
		}
	};
	if (items.tracks.empty()
		&& items.albums.empty()
		&& items.playlists.empty()) {
		AddMessage(
			this,
			tr::lng_pluma_music_nothing_found(tr::now),
			tr::lng_pluma_music_nothing_found_text(tr::now));
	}
	block(
		tr::lng_pluma_music_albums(),
		ToShareItems(items.albums, kSearchHead));
	block(
		tr::lng_pluma_music_playlists(),
		ToShareItems(items.playlists, kSearchHead));
	block(tr::lng_pluma_music_tracks(), ToShareItems(items.tracks));
	Ui::AddSkip(this);
	resizeToWidth(width());
}

} // namespace

bool CanAttach(
		not_null<Window::SessionController*> controller,
		not_null<PeerData*> peer) {
	return Available(&controller->session()) && CanSendMusic(peer);
}

void AttachBox(
		not_null<Ui::GenericBox*> box,
		not_null<Window::SessionController*> controller,
		not_null<PeerData*> peer,
		Fn<Api::SendAction()> actionFactory,
		Fn<void()> chooseFiles) {
	const auto choice = box->lifetime().make_state<Choice>();
	const auto show = controller->uiShow();
	box->setWidth(st::boxWideWidth);
	box->setMinHeight(st::boxMaxListHeight);
	box->setMaxHeight(st::boxMaxListHeight);
	box->setTitle(rpl::combine(
		choice->countValue(),
		tr::lng_pluma_music_title(),
		tr::lng_pluma_music_selected()
	) | rpl::map([](int count, const QString &title, const QString &many) {
		return count ? (many + u" "_q + QString::number(count)) : title;
	}));

	const auto top = box->setPinnedToTopContent(
		object_ptr<Ui::VerticalLayout>(box));
	const auto search = top->add(object_ptr<Ui::MultiSelect>(
		top,
		st::defaultMultiSelect,
		tr::lng_participant_filter()));
	box->setFocusCallback([=] { search->setInnerFocus(); });

	const auto bottom = box->setPinnedToBottomContent(
		object_ptr<Ui::SlideWrap<Ui::InputField>>(
			box,
			object_ptr<Ui::InputField>(
				box,
				st::shareComment,
				Ui::InputField::Mode::MultiLine,
				tr::lng_photos_comment()),
			st::shareCommentPadding));
	bottom->hide(anim::type::instant);

	const auto content = box->addRow(
		object_ptr<PickContent>(box, controller, choice, [=] {
			box->closeBox();
			chooseFiles();
		}),
		style::margins());
	search->setQueryChangedCallback([=](const QString &query) {
		content->setQuery(query);
		box->scrollToY(0);
	});

	const auto send = [=](std::vector<SendItem> items, TextWithTags text) {
		const auto action = actionFactory();
		const auto error = GetErrorForSending(action.history->peer, {
			.topicRootId = action.replyTo.topicRootId,
			.text = &text,
			.messagesCount = int(items.size()) + (text.empty() ? 0 : 1),
		});
		if (error) {
			Data::ShowSendErrorToast(controller, action.history->peer, error);
			return;
		}
		SendMusic(show, action, std::move(items), std::move(text));
		box->closeBox();
	};
	choice->sends() | rpl::on_next([=](const ShareItem &item) {
		send({ { item, choice->moment(item) } }, {});
	}, box->lifetime());

	const auto submit = [=] {
		send(choice->items(), bottom->entity()->getTextWithTags());
	};
	bottom->entity()->submits() | rpl::on_next(submit, bottom->lifetime());
	choice->countValue() | rpl::map([](int count) {
		return (count > 0);
	}) | rpl::distinct_until_changed() | rpl::on_next([=](bool selecting) {
		box->clearButtons();
		if (selecting) {
			box->addButton(tr::lng_send_button(), submit);
			box->addButton(tr::lng_cancel(), [=] { choice->clear(); });
		} else {
			box->addButton(tr::lng_cancel(), [=] { box->closeBox(); });
		}
		bottom->toggle(selecting, anim::type::normal);
	}, box->lifetime());
}

} // namespace PlumaMusic
