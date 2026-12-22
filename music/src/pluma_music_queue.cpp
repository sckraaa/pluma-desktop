/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_queue.h"

#include "core/application.h"
#include "core/core_settings.h"
#include "data/data_document.h"
#include "data/data_session.h"
#include "data/data_media_types.h"
#include "history/history.h"
#include "history/history_item.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "media/player/media_player_instance.h"
#include "media/media_common.h"
#include "pluma_music/pluma_music_actions.h"
#include "pluma_music/pluma_music_ink.h"
#include "pluma_music/pluma_music_media.h"
#include "ui/widgets/menu/menu_add_action_callback.h"
#include "ui/widgets/menu/menu_add_action_callback_factory.h"
#include "ui/widgets/popup_menu.h"
#include "ui/painter.h"
#include "window/window_session_controller.h"
#include "styles/style_menu_icons.h"
#include "styles/style_pluma_music.h"
#include "styles/style_widgets.h"

namespace PlumaMusic {
namespace {

constexpr auto kSong = AudioMsgId::Type::Song;
constexpr auto kChatLimit = 50;

} // namespace

class QueuePane::Inner final : public Ui::RpWidget {
public:
	struct Row {
		int key = 0; // Of the queue; of a chat zero.
		FullMsgId message;
		std::optional<Track> track;
		QString title;
		QString subtitle;
		Cover cover;
	};
	Inner(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		not_null<Player*> player);

	void setRows(std::vector<Row> rows);
	[[nodiscard]] bool dragging() const;
	[[nodiscard]] rpl::producer<Ui::ScrollToRequest> scrollToRequests() const;

	QAccessible::Role accessibilityRole() override;
	int accessibilityChildCount() const override;
	QString accessibilityChildName(int index) const override;
	QAccessible::Role accessibilityChildRole() const override;
	QRect accessibilityChildRect(int index) const override;

protected:
	int resizeGetHeight(int newWidth) override;
	void paintEvent(QPaintEvent *e) override;
	void mouseMoveEvent(QMouseEvent *e) override;
	void mousePressEvent(QMouseEvent *e) override;
	void mouseReleaseEvent(QMouseEvent *e) override;
	void leaveEventHook(QEvent *e) override;
	void contextMenuEvent(QContextMenuEvent *e) override;

private:
	enum class Part {
		Row,
		Remove,
		Grip,
	};
	struct Over {
		int index = -1;
		Part part = Part::Row;

		friend inline bool operator==(const Over &, const Over &) = default;
	};

	[[nodiscard]] QRect rowRect(int index) const;
	[[nodiscard]] QRect partRect(int index, Part part) const;
	[[nodiscard]] Over overAt(QPoint position) const;
	void setOver(Over over);
	void paintRow(QPainter &p, int index);
	void activate(int index);
	void dragTo(int y);
	void finishDrag();

	const not_null<Window::SessionController*> _controller;
	const not_null<Player*> _player;
	std::vector<Row> _rows;
	Covers _covers;
	Over _over;
	Over _pressed;
	int _dragging = -1;
	int _dragFrom = -1;
	base::unique_qptr<Ui::PopupMenu> _menu;
	rpl::event_stream<Ui::ScrollToRequest> _scrollToRequests;

};

QueuePane::Inner::Inner(
	QWidget *parent,
	not_null<Window::SessionController*> controller,
	not_null<Player*> player)
: RpWidget(parent)
, _controller(controller)
, _player(player)
, _covers(&controller->session(), [=] { update(); }) {
	setMouseTracking(true);
}

void QueuePane::Inner::setRows(std::vector<Row> rows) {
	_rows = std::move(rows);
	_over = _pressed = Over();
	resizeToWidth(width());
	setOver(overAt(mapFromGlobal(QCursor::pos())));
	update();
}

bool QueuePane::Inner::dragging() const {
	return (_dragging >= 0);
}

auto QueuePane::Inner::scrollToRequests() const
-> rpl::producer<Ui::ScrollToRequest> {
	return _scrollToRequests.events();
}

int QueuePane::Inner::resizeGetHeight(int newWidth) {
	return int(_rows.size()) * st::plumaMusicRowHeight;
}

QRect QueuePane::Inner::rowRect(int index) const {
	const auto height = st::plumaMusicRowHeight;
	return QRect(0, index * height, width(), height);
}

QRect QueuePane::Inner::partRect(int index, Part part) const {
	const auto row = rowRect(index);
	if (part == Part::Row || !_rows[index].key) {
		return (part == Part::Row) ? row : QRect();
	}
	const auto size = st::plumaMusicRowButton;
	const auto right = width() - st::plumaMusicQueuePadding.right();
	const auto top = row.y() + (row.height() - size) / 2;
	return (part == Part::Grip)
		? QRect(right - size, top, size, size)
		: QRect(right - 2 * size, top, size, size);
}

auto QueuePane::Inner::overAt(QPoint position) const -> Over {
	const auto index = position.y() / st::plumaMusicRowHeight;
	if (!rect().contains(position) || index >= int(_rows.size())) {
		return {};
	}
	for (const auto part : { Part::Remove, Part::Grip }) {
		if (partRect(index, part).contains(position)) {
			return { index, part };
		}
	}
	return { index, Part::Row };
}

void QueuePane::Inner::setOver(Over over) {
	if (_over != over) {
		_over = over;
		setCursor((over.index < 0)
			? style::cur_default
			: (over.part == Part::Grip)
			? style::cur_sizeall
			: style::cur_pointer);
		update();
	}
}

void QueuePane::Inner::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	const auto height = st::plumaMusicRowHeight;
	const auto clip = e->rect();
	const auto from = std::max(clip.y() / height, 0);
	const auto till = std::min(
		(clip.y() + clip.height() + height - 1) / height,
		int(_rows.size()));
	for (auto i = from; i < till; ++i) {
		paintRow(p, i);
	}
}

void QueuePane::Inner::paintRow(QPainter &p, int index) {
	const auto &data = _rows[index];
	const auto row = rowRect(index);
	const auto over = (_over.index == index) || (_dragging == index);
	if (over) {
		auto hq = PainterHighQualityEnabler(p);
		p.setPen(Qt::NoPen);
		p.setBrush(InkColor(0.1));
		const auto radius = st::plumaMusicRowRadius;
		p.drawRoundedRect(row, radius, radius);
	}
	const auto &padding = st::plumaMusicQueuePadding;
	const auto size = st::plumaMusicRowCover;
	auto left = padding.left();
	_covers.paint(
		p,
		data.cover,
		QRect(left, row.y() + (row.height() - size) / 2, size, size),
		st::plumaMusicRowCoverRadius);
	left += size + st::plumaMusicPickCoverSkip;
	auto right = width() - padding.right();
	if (data.key) {
		st::plumaMusicInkGrip.paintInCenter(
			p,
			partRect(index, Part::Grip),
			InkColor(over ? 0.7 : 0.4));
		right = partRect(index, Part::Grip).x();
		if (over) {
			const auto on = (_over == Over{ index, Part::Remove });
			st::plumaMusicInkRemove.paintInCenter(
				p,
				partRect(index, Part::Remove),
				InkColor(on ? 1. : 0.6));
			right = partRect(index, Part::Remove).x();
		}
	}
	const auto available = right - left - st::plumaMusicRowDurationSkip;
	const auto &title = st::plumaMusicRowTitleFont;
	p.setFont(title);
	p.setPen(InkColor());
	p.drawText(
		left,
		row.y() + st::plumaMusicRowTitleTop + title->ascent,
		title->elided(data.title, available));
	const auto &subtitle = st::plumaMusicRowSubtitleFont;
	p.setFont(subtitle);
	p.setPen(InkColor(0.6));
	p.drawText(
		left,
		row.y() + st::plumaMusicRowSubtitleTop + subtitle->ascent,
		subtitle->elided(data.subtitle, available));
}

void QueuePane::Inner::mouseMoveEvent(QMouseEvent *e) {
	if (_dragging >= 0) {
		dragTo(e->pos().y());
	} else {
		setOver(overAt(e->pos()));
	}
}

void QueuePane::Inner::leaveEventHook(QEvent *e) {
	if (_dragging < 0) {
		setOver({});
	}
}

void QueuePane::Inner::mousePressEvent(QMouseEvent *e) {
	if (e->button() != Qt::LeftButton) {
		return;
	}
	setOver(overAt(e->pos()));
	if (_over.index >= 0 && _over.part == Part::Grip) {
		_dragging = _dragFrom = _over.index;
	} else {
		_pressed = _over;
	}
}

void QueuePane::Inner::mouseReleaseEvent(QMouseEvent *e) {
	if (e->button() != Qt::LeftButton) {
		return;
	} else if (_dragging >= 0) {
		finishDrag();
		return;
	}
	const auto pressed = base::take(_pressed);
	setOver(overAt(e->pos()));
	if (pressed.index < 0 || pressed != _over) {
		return;
	} else if (pressed.part == Part::Remove) {
		_player->removeUpcoming(_rows[pressed.index].key);
	} else {
		activate(pressed.index);
	}
}

void QueuePane::Inner::activate(int index) {
	const auto &row = _rows[index];
	if (row.key) {
		_player->jumpTo(row.key);
		return;
	}
	const auto item = _controller->session().data().message(row.message);
	if (!item) {
		return;
	} else if (row.track) {
		_player->toggleMessage(item);
	} else if (const auto document = item->media()
		? item->media()->document()
		: nullptr) {
		Media::Player::instance()->play(
			AudioMsgId(document, item->fullId()),
			Media::Player::instance()->playlistContext(kSong));
	}
}

void QueuePane::Inner::dragTo(int y) {
	const auto to = std::clamp(
		y / st::plumaMusicRowHeight,
		0,
		int(_rows.size()) - 1);
	if (to == _dragging) {
		return;
	}
	const auto from = begin(_rows) + _dragging;
	if (to > _dragging) {
		std::rotate(from, from + 1, begin(_rows) + to + 1);
	} else {
		std::rotate(begin(_rows) + to, from, from + 1);
	}
	_dragging = to;
	_over = Over{ to, Part::Grip };
	const auto row = rowRect(to);
	_scrollToRequests.fire({ row.y(), row.y() + row.height() });
	update();
}

void QueuePane::Inner::finishDrag() {
	const auto from = base::take(_dragFrom);
	const auto to = base::take(_dragging);
	_dragFrom = _dragging = -1;
	update();
	if (from != to) {
		const auto next = to + 1;
		_player->moveUpcoming(
			_rows[to].key,
			(next < int(_rows.size())) ? _rows[next].key : 0);
	}
}

void QueuePane::Inner::contextMenuEvent(QContextMenuEvent *e) {
	const auto index = overAt(e->pos()).index;
	if (index < 0 || !_rows[index].track) {
		return;
	}
	_menu = base::make_unique_q<Ui::PopupMenu>(
		this,
		st::popupMenuWithIcons);
	AddTrackActions(
		_controller,
		*_rows[index].track,
		Ui::Menu::CreateAddActionCallback(_menu.get()));
	_menu->popup(e->globalPos());
}

QAccessible::Role QueuePane::Inner::accessibilityRole() {
	return QAccessible::List;
}

int QueuePane::Inner::accessibilityChildCount() const {
	return int(_rows.size());
}

QString QueuePane::Inner::accessibilityChildName(int index) const {
	return (index >= 0 && index < int(_rows.size()))
		? (_rows[index].title + u", "_q + _rows[index].subtitle)
		: QString();
}

QAccessible::Role QueuePane::Inner::accessibilityChildRole() const {
	return QAccessible::ListItem;
}

QRect QueuePane::Inner::accessibilityChildRect(int index) const {
	return rowRect(index);
}

QueuePane::QueuePane(
	QWidget *parent,
	not_null<Window::SessionController*> controller)
: RpWidget(parent)
, _controller(controller)
, _player(&controller->session().plumaMusic().player())
, _shuffle(
	this,
	InkButton::Kind::Tile,
	st::plumaMusicInkToggle,
	st::plumaMusicInkShuffle)
, _repeat(
	this,
	InkButton::Kind::Tile,
	st::plumaMusicInkToggle,
	st::plumaMusicInkRepeat)
, _autoplay(
	this,
	InkButton::Kind::Tile,
	st::plumaMusicInkToggle,
	st::plumaMusicInkAutoplay)
, _scroll(this, st::plumaMusicInkScroll) {
	_inner = _scroll->setOwnedWidget(object_ptr<Inner>(
		_scroll,
		controller,
		_player)).data();
	_inner->scrollToRequests() | rpl::on_next([=](
			Ui::ScrollToRequest request) {
		_scroll->scrollTo(request);
	}, _inner->lifetime());

	auto &settings = Core::App().settings();
	_shuffle->setAccessibleName(tr::lng_pluma_music_shuffle(tr::now));
	settings.playerOrderModeValue() | rpl::on_next([=](
			Media::OrderMode mode) {
		_shuffle->setOn(mode == Media::OrderMode::Shuffle);
	}, _shuffle->lifetime());
	_shuffle->setClickedCallback([=] {
		auto &settings = Core::App().settings();
		settings.setPlayerOrderMode(
			(settings.playerOrderMode() == Media::OrderMode::Shuffle)
				? Media::OrderMode::Default
				: Media::OrderMode::Shuffle);
		Core::App().saveSettingsDelayed();
	});
	_repeat->setAccessibleName(tr::lng_pluma_music_repeat(tr::now));
	settings.playerRepeatModeValue() | rpl::on_next([=](
			Media::RepeatMode mode) {
		_repeat->setOn(mode != Media::RepeatMode::None);
		_repeat->setIcon((mode == Media::RepeatMode::One)
			? st::plumaMusicInkRepeatOne
			: st::plumaMusicInkRepeat);
	}, _repeat->lifetime());
	_repeat->setClickedCallback([=] {
		using Mode = Media::RepeatMode;
		auto &settings = Core::App().settings();
		const auto now = settings.playerRepeatMode();
		settings.setPlayerRepeatMode((now == Mode::None)
			? Mode::All
			: (now == Mode::All)
			? Mode::One
			: Mode::None);
		Core::App().saveSettingsDelayed();
	});

	_autoplay->setAccessibleName(tr::lng_pluma_music_autoplay(tr::now));
	_autoplay->setClickedCallback([=] {
		_player->setAutoplay(!Player::Autoplay());
	});

	rpl::merge(
		_player->stateValue() | rpl::to_empty,
		Media::Player::instance()->playlistChanges(kSong),
		settings.playerRepeatModeValue() | rpl::to_empty
	) | rpl::on_next([=] {
		// The queue may be changed from inside of the player.
		crl::on_main(this, [=] { refresh(); });
	}, lifetime());
	refresh();
}

QueuePane::~QueuePane() = default;

void QueuePane::refresh() {
	if (_inner->dragging()) {
		return;
	}
	auto rows = std::vector<Inner::Row>();
	if (_player->currentMessage()) {
		_about = tr::lng_pluma_music_from_chat(tr::now);
		const auto ids = Media::Player::instance()->plumaUpcoming(kChatLimit);
		for (const auto &id : ids) {
			const auto item = _controller->session().data().message(id);
			const auto media = item ? item->media() : nullptr;
			const auto section = item ? MessageMedia::Of(item) : nullptr;
			if (const auto track = section ? section->track() : nullptr) {
				rows.push_back({
					.message = id,
					.track = *track,
					.title = track->title,
					.subtitle = track->performer,
					.cover = MakeCover(*track),
				});
			} else if (const auto file = media ? media->document() : nullptr) {
				const auto song = file->song();
				const auto named = song && !song->title.isEmpty();
				rows.push_back({
					.message = id,
					.title = named ? song->title : file->filename(),
					.subtitle = named ? song->performer : QString(),
					.cover = { .palette = PaletteBySeed(int64(file->id)) },
				});
			}
		}
	} else {
		const auto repeated = Core::App().settings().playerRepeatMode()
			!= Media::RepeatMode::None;
		_about = _player->isRadio()
			? tr::lng_pluma_music_station(tr::now)
			: repeated
			? QString()
			: Player::Autoplay()
			? tr::lng_pluma_music_autoplay_text(tr::now)
			: tr::lng_pluma_music_queue_stops(tr::now);
		for (auto &next : _player->upcoming()) {
			rows.push_back({
				.key = next.key,
				.track = next.track,
				.title = next.track.title,
				.subtitle = next.track.performer,
				.cover = MakeCover(next.track),
			});
		}
	}
	// A chat and a station have an order of their own.
	_autoplay->setVisible(!_player->currentMessage() && !_player->isRadio());
	_autoplay->setOn(Player::Autoplay());
	updateButtons();

	// The app picks the next song of a chat when its turn comes.
	const auto random = _player->currentMessage()
		&& (Core::App().settings().playerOrderMode()
			== Media::OrderMode::Shuffle)
		&& Media::Player::instance()->nextAvailable(kSong);
	_empty = !rows.empty()
		? QString()
		: random
		? tr::lng_pluma_music_queue_random(tr::now)
		: tr::lng_pluma_music_queue_empty(tr::now);
	_inner->setRows(std::move(rows));
	update();
}

void QueuePane::updateButtons() {
	auto right = st::plumaMusicQueuePadding.right();
	for (const auto button : {
		_autoplay.data(),
		_repeat.data(),
		_shuffle.data(),
	}) {
		if (!button->isHidden()) {
			button->moveToRight(right, st::plumaMusicQueueButtonsTop, width());
			right += button->width() + st::plumaMusicInkSkip;
		}
	}
}

void QueuePane::resizeEvent(QResizeEvent *e) {
	updateButtons();
	_scroll->setGeometry(
		0,
		st::plumaMusicQueueHeader,
		width(),
		std::max(height() - st::plumaMusicQueueHeader, 0));
	_inner->resizeToWidth(_scroll->width());
}

void QueuePane::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	const auto left = st::plumaMusicQueuePadding.left();
	const auto &title = st::plumaMusicQueueTitleFont;
	const auto &about = st::plumaMusicRowSubtitleFont;
	const auto top = st::plumaMusicQueueButtonsTop
		+ (_repeat->height() - title->height) / 2;
	p.setFont(title);
	p.setPen(InkColor());
	p.drawText(left, top + title->ascent, tr::lng_pluma_music_up_next(tr::now));
	p.setPen(InkColor(0.6));
	if (!_about.isEmpty()) {
		p.setFont(about);
		p.drawText(
			left,
			st::plumaMusicQueueAboutTop + about->ascent,
			about->elided(_about, width() - 2 * left));
	}
	if (!_empty.isEmpty()) {
		p.setFont(st::plumaMusicInkMessageFont);
		p.drawText(
			_scroll->geometry().marginsRemoved(st::plumaMusicLyricsPadding),
			Qt::AlignHCenter | Qt::AlignTop | Qt::TextWordWrap,
			_empty);
	}
}

} // namespace PlumaMusic
