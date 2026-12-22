/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_tracks.h"

#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "pluma_music/pluma_music_actions.h"
#include "pluma_music/pluma_music_downloads.h"
#include "pluma_music/pluma_music_page.h"
#include "pluma_music/pluma_music_rows.h"
#include "pluma_music/pluma_music_section.h"
#include "ui/text/format_values.h"
#include "ui/widgets/menu/menu_add_action_callback.h"
#include "ui/widgets/menu/menu_add_action_callback_factory.h"
#include "ui/widgets/popup_menu.h"
#include "ui/widgets/scroll_area.h"
#include "ui/painter.h"
#include "ui/ui_utility.h"
#include "window/window_session_controller.h"
#include "styles/style_pluma_music.h"
#include "styles/style_menu_icons.h"
#include "styles/style_widgets.h"

#include <QtGui/QContextMenuEvent>

namespace PlumaMusic {
namespace {

constexpr auto kPreloadScreens = 2;

} // namespace

TrackList::TrackList(
	QWidget *parent,
	not_null<Window::SessionController*> controller,
	Descriptor descriptor)
: RpWidget(parent)
, _controller(controller)
, _music(&controller->session().plumaMusic())
, _descriptor(std::move(descriptor))
, _covers(&controller->session(), [=] { update(); })
, _preparing([=] { update(); }, st::plumaMusicRowLoading) {
	setMouseTracking(true);
	setFocusPolicy(Qt::StrongFocus);

	_music->player().stateValue(
	) | rpl::on_next([=](Player::State state) {
		_state = state;
		if (state.status == Player::Status::Preparing) {
			_preparing.start();
		} else {
			_preparing.stop(anim::type::instant);
		}
		update();
	}, lifetime());

	rpl::merge(
		_music->savedChanges(),
		_music->downloads().changes(),
		_music->player().goneChanges()
	) | rpl::on_next([=] {
		update();
	}, lifetime());
}

TrackList::~TrackList() = default;

void TrackList::setTracks(
		std::vector<Track> tracks,
		const QString &nextOffset) {
	_tracks = std::move(tracks);
	_nextOffset = nextOffset;
	refreshAlbums();
	_over = _pressed = Over();
	_dragging = _dragFrom = -1;
	if (_focused >= int(_tracks.size())) {
		_focused = -1;
	}
	resizeToWidth(width());
	update();
	checkPreload();
}

void TrackList::addTracks(
		std::vector<Track> tracks,
		const QString &nextOffset) {
	_tracks.insert(
		end(_tracks),
		std::make_move_iterator(begin(tracks)),
		std::make_move_iterator(end(tracks)));
	_nextOffset = nextOffset;
	refreshAlbums();
	resizeToWidth(width());
	update();
	checkPreload();
}

const std::vector<Track> &TrackList::tracks() const {
	return _tracks;
}

const QString &TrackList::nextOffset() const {
	return _nextOffset;
}

void TrackList::setReordering(bool reordering) {
	if (_reordering != reordering) {
		_reordering = reordering;
		_dragging = _dragFrom = -1;
		update();
	}
}

void TrackList::playAll(bool shuffled) {
	_music->player().playAll(_tracks, shuffled, {
		.query = _descriptor.query,
		.nextOffset = _nextOffset,
	});
}

rpl::producer<> TrackList::preloadRequests() const {
	return _preloadRequests.events();
}

rpl::producer<Ui::ScrollToRequest> TrackList::scrollToRequests() const {
	return _scrollToRequests.events();
}

int TrackList::resizeGetHeight(int newWidth) {
	return (WideContent(newWidth) ? st::plumaMusicTableHeader : 0)
		+ int(_tracks.size()) * st::plumaMusicRowHeight;
}

bool TrackList::table() const {
	return WideContent(width());
}

int TrackList::rowsTop() const {
	return table() ? st::plumaMusicTableHeader : 0;
}

int TrackList::numberLeft() const {
	return ContentPadding(width());
}

int TrackList::coverLeft() const {
	return ContentPadding(width())
		+ (table() ? st::plumaMusicTableNumber : 0);
}

int TrackList::textLeft() const {
	return coverLeft() + (_descriptor.covers
		? (st::plumaMusicRowTextLeft - st::plumaMusicPadding.left())
		: 0);
}

void TrackList::refreshAlbums() {
	// On the page of an album it would be the same one in every row.
	_albums = _descriptor.covers
		&& ranges::any_of(_tracks, [](const Track &track) {
			return !track.album.isEmpty();
		});
}

QRect TrackList::albumRect(int index) const {
	if (!table() || !_albums || _reordering) {
		return QRect();
	}
	const auto row = rowRect(index);
	const auto from = textLeft();
	const auto till = partRect(index, Part::Heart).x()
		- st::plumaMusicTableSkip;
	const auto left = from + (till - from) * 11 / 20;
	return QRect(left, row.y(), std::max(till - left, 0), row.height());
}

void TrackList::visibleTopBottomUpdated(int visibleTop, int visibleBottom) {
	_visibleTop = visibleTop;
	_visibleBottom = visibleBottom;
	checkPreload();
}

void TrackList::checkPreload() {
	const auto visible = _visibleBottom - _visibleTop;
	if (!_nextOffset.isEmpty()
		&& visible > 0
		&& _visibleBottom + kPreloadScreens * visible >= height()) {
		_preloadRequests.fire({});
	}
}

QRect TrackList::rowRect(int index) const {
	const auto margin = st::plumaMusicRowMargin;
	const auto height = st::plumaMusicRowHeight;
	return table()
		? QRect(
			ContentPadding(width()) - margin,
			rowsTop() + index * height,
			width() - 2 * (ContentPadding(width()) - margin),
			height)
		: QRect(margin, index * height, width() - 2 * margin, height);
}

QRect TrackList::partRect(int index, Part part) const {
	const auto row = rowRect(index);
	if (part == Part::Row) {
		return row;
	} else if (part == Part::Album) {
		const auto &track = _tracks[index];
		const auto column = albumRect(index);
		if (column.isEmpty() || !track.albumId || track.album.isEmpty()) {
			return QRect();
		}
		const auto &font = st::plumaMusicRowSubtitleFont;
		return QRect(
			column.x(),
			row.y() + (row.height() - font->height) / 2,
			std::min(font->width(track.album), column.width()),
			font->height);
	}
	const auto size = st::plumaMusicRowButton;
	const auto top = row.y() + (row.height() - size) / 2;
	const auto right = table()
		? (width() - ContentPadding(width()))
		: (row.x() + row.width() - st::plumaMusicRowMargin / 2);
	return (part == Part::Menu)
		? QRect(right - size, top, size, size)
		: QRect(
			right - 2 * size - st::plumaMusicRowHeartSkip,
			top,
			size,
			size);
}

auto TrackList::overAt(QPoint position) const -> Over {
	const auto top = position.y() - rowsTop();
	const auto index = top / st::plumaMusicRowHeight;
	if (top < 0
		|| index >= int(_tracks.size())
		|| !rowRect(index).contains(position)) {
		return {};
	}
	for (const auto part : { Part::Heart, Part::Menu, Part::Album }) {
		if (partRect(index, part).contains(position)) {
			return { index, part };
		}
	}
	return { index, Part::Row };
}

void TrackList::setOver(Over over) {
	if (_over != over) {
		_over = over;
		setCursor((over.index < 0)
			? style::cur_default
			: _reordering
			? style::cur_sizeall
			: style::cur_pointer);
		update();
	}
}

void TrackList::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	const auto clip = e->rect();
	const auto height = st::plumaMusicRowHeight;
	const auto top = rowsTop();
	if (top > 0 && clip.y() < top) {
		paintTableHeader(p);
	}
	const auto from = std::max((clip.y() - top) / height, 0);
	const auto till = std::min(
		(clip.y() - top + clip.height() + height - 1) / height,
		int(_tracks.size()));
	for (auto i = from; i < till; ++i) {
		paintRow(p, i);
	}
}

void TrackList::paintTableHeader(QPainter &p) {
	const auto height = st::plumaMusicTableHeader;
	const auto &font = st::plumaMusicTableFont;
	const auto baseline = (height - font->height) / 2 + font->ascent;
	p.setFont(font);
	p.setPen(st::windowSubTextFg);
	p.drawText(
		QRect(
			numberLeft(),
			0,
			st::plumaMusicTableNumberText,
			height),
		Qt::AlignCenter,
		u"#"_q);
	p.drawText(
		coverLeft(),
		baseline,
		tr::lng_pluma_music_column_title(tr::now));
	if (!_tracks.empty()) {
		if (const auto album = albumRect(0); !album.isEmpty()) {
			p.drawText(
				album.x(),
				baseline,
				tr::lng_pluma_music_album(tr::now));
		}
		const auto &icon = st::plumaMusicTableClock;
		const auto menu = partRect(0, Part::Menu);
		icon.paint(
			p,
			menu.x() + menu.width() - icon.width(),
			(height - icon.height()) / 2,
			width());
	}
	const auto left = ContentPadding(width());
	p.fillRect(
		left,
		height - st::lineWidth,
		width() - 2 * left,
		st::lineWidth,
		st::shadowFg);
}

void TrackList::paintStatus(
		QPainter &p,
		QRect rect,
		Player::Status status) {
	const auto preparing = (status == Player::Status::Preparing);
	if (preparing) {
		const auto &loading = st::plumaMusicRowLoading;
		_preparing.draw(
			p,
			QPoint(
				rect.x() + (rect.width() - loading.size.width()) / 2,
				rect.y() + (rect.height() - loading.size.height()) / 2),
			width());
	} else {
		const auto &icon = (status == Player::Status::Playing)
			? st::plumaMusicPauseIcon
			: st::plumaMusicPlayIcon;
		if (_descriptor.covers) {
			icon.paintInCenter(p, rect);
		} else {
			icon.paintInCenter(p, rect, st::activeButtonFg->c);
		}
	}
}

void TrackList::paintRow(QPainter &p, int index) {
	const auto &track = _tracks[index];
	const auto row = rowRect(index);
	const auto over = (_over.index == index)
		|| (_menuIndex == index)
		|| (_dragging == index);
	const auto focused = hasFocus() && (_focused == index);
	const auto current = (_state.id == track.id);
	const auto status = current ? _state.status : Player::Status::Idle;
	const auto gone = _music->player().gone(track);

	if (over || focused) {
		auto hq = PainterHighQualityEnabler(p);
		p.setPen(Qt::NoPen);
		p.setBrush(st::windowBgOver);
		const auto radius = st::plumaMusicRowRadius;
		p.drawRoundedRect(row, radius, radius);
	}
	if (gone) {
		p.setOpacity(st::plumaMusicRowGoneOpacity);
	}

	const auto wide = table();
	auto left = coverLeft();
	const auto number = QString::number(index + 1);
	const auto paintNumber = [&](int width) {
		p.setFont(st::plumaMusicRowNumberFont);
		p.setPen(st::windowSubTextFg);
		p.drawText(
			QRect(left, row.y(), width, row.height()),
			Qt::AlignCenter,
			number);
	};
	const auto showStatus = !gone && (current || _over.index == index);
	const auto coverSize = st::plumaMusicRowCover;
	const auto cover = QRect(
		left,
		row.y() + (row.height() - coverSize) / 2,
		coverSize,
		coverSize);
	const auto radius = st::plumaMusicRowCoverRadius;
	// A table has the numbers in a column of their own.
	const auto column = QRect(
		numberLeft(),
		row.y() + (row.height() - st::plumaMusicTableNumberText) / 2,
		st::plumaMusicTableNumberText,
		st::plumaMusicTableNumberText);
	if (wide) {
		if (_descriptor.covers) {
			_covers.paint(p, MakeCover(track), cover, radius);
		}
		if (_descriptor.covers || !showStatus) {
			left = column.x();
			paintNumber(column.width());
		}
		left = textLeft();
	} else if (_descriptor.covers) {
		_covers.paint(p, MakeCover(track), cover, radius);
		left += coverSize;
		if (_descriptor.numbered) {
			paintNumber(st::plumaMusicRowNumberWidth);
			left += st::plumaMusicRowNumberWidth;
		} else {
			left = st::plumaMusicRowTextLeft;
		}
	} else {
		if (!showStatus) {
			left = cover.x();
			paintNumber(coverSize);
		}
		left = st::plumaMusicRowTextLeft;
	}
	const auto button = (wide && !_descriptor.covers)
		? column
		: _descriptor.covers
		? cover
		: cover.marginsRemoved({ 4, 4, 4, 4 });
	if (showStatus) {
		auto hq = PainterHighQualityEnabler(p);
		p.setPen(Qt::NoPen);
		if (_descriptor.covers) {
			p.setBrush(st::radialBg);
			p.drawRoundedRect(cover, radius, radius);
		} else {
			p.setBrush(st::windowBgActive);
			p.drawEllipse(button);
		}
		paintStatus(p, button, status);
	}

	const auto buttons = !_reordering && (over || focused);
	const auto saved = _music->saved(Music::Kind::Track, track.id);
	auto right = row.x() + row.width() - st::plumaMusicRowMargin / 2;
	if (_reordering) {
		st::plumaMusicRowReorder.paintInCenter(
			p,
			partRect(index, Part::Menu));
		right = partRect(index, Part::Menu).x();
	} else if (buttons) {
		const auto onMenu = (_over == Over{ index, Part::Menu });
		(onMenu
			? st::plumaMusicRowMenuOver
			: st::plumaMusicRowMenu).paintInCenter(
				p,
				partRect(index, Part::Menu));
	} else if (track.duration > 0) {
		const auto text = Ui::FormatDurationText(track.duration);
		const auto &font = st::plumaMusicRowSubtitleFont;
		const auto rect = partRect(index, Part::Menu);
		const auto textWidth = font->width(text);
		p.setFont(font);
		p.setPen(st::windowSubTextFg);
		p.drawText(
			QRect(
				rect.x() + rect.width() - textWidth,
				row.y(),
				textWidth,
				row.height()),
			Qt::AlignCenter,
			text);
		right = std::min(rect.x(), rect.x() + rect.width() - textWidth);
	}
	if (!_reordering && (buttons || saved)) {
		const auto onHeart = (_over == Over{ index, Part::Heart });
		const auto rect = partRect(index, Part::Heart);
		(saved
			? st::plumaMusicHeartSaved
			: onHeart
			? st::plumaMusicHeartOver
			: st::plumaMusicHeart).paintInCenter(p, rect);
		right = std::min(right, rect.x());
	}
	right -= st::plumaMusicRowDurationSkip;
	if (const auto album = albumRect(index); !album.isEmpty()) {
		const auto &font = st::plumaMusicRowSubtitleFont;
		const auto onAlbum = (_over == Over{ index, Part::Album });
		p.setFont(onAlbum ? font->underline() : font);
		p.setPen(onAlbum ? st::windowSubTextFgOver : st::windowSubTextFg);
		p.drawText(
			album.x(),
			album.y() + (album.height() - font->height) / 2 + font->ascent,
			font->elided(track.album, album.width()));
		right = album.x() - st::plumaMusicTableSkip;
	}

	const auto &titleFont = current
		? st::plumaMusicRowTitleFontActive
		: st::plumaMusicRowTitleFont;
	const auto explicitSkip = track.explicitContent
		? (st::plumaMusicRowExplicitSkip + st::plumaMusicRowExplicitSize)
		: 0;
	const auto available = right - left - explicitSkip;
	const auto &fg = (current ? st::windowActiveTextFg : st::windowFg);
	if (available > 0) {
		const auto title = titleFont->elided(track.title, available);
		p.setFont(titleFont);
		p.setPen(fg);
		const auto top = row.y() + st::plumaMusicRowTitleTop;
		p.drawText(left, top + titleFont->ascent, title);
		if (track.explicitContent) {
			const auto size = st::plumaMusicRowExplicitSize;
			const auto badge = QRect(
				(left
					+ titleFont->width(title)
					+ st::plumaMusicRowExplicitSkip),
				top + (titleFont->height - size) / 2,
				size,
				size);
			auto hq = PainterHighQualityEnabler(p);
			p.setPen(Qt::NoPen);
			p.setBrush(st::windowSubTextFg);
			p.drawRoundedRect(badge, 3, 3);
			p.setFont(st::plumaMusicRowExplicitFont);
			p.setPen(st::windowBg);
			p.drawText(badge, Qt::AlignCenter, u"E"_q);
		}
		const auto &font = st::plumaMusicRowSubtitleFont;
		const auto second = row.y() + st::plumaMusicRowSubtitleTop;
		left += paintDownload(p, track.id, left, second + font->height / 2);
		p.setFont(font);
		p.setPen(st::windowSubTextFg);
		p.drawText(
			left,
			second + font->ascent,
			font->elided(track.performer, right - left));
	}
	p.setOpacity(1.);
}

int TrackList::paintDownload(QPainter &p, TrackId id, int left, int middle) {
	using Status = DownloadState::Status;
	const auto state = _music->downloads().state(id);
	if (state.status == Status::None) {
		return 0;
	}
	const auto &icon = st::plumaMusicRowDownloaded;
	const auto skip = icon.width() + st::plumaMusicRowDownloadedSkip;
	const auto rect = QRect(
		left,
		middle - icon.height() / 2,
		icon.width(),
		icon.height());
	if (state.status == Status::Done) {
		icon.paint(p, rect.topLeft(), width());
		return skip;
	}
	auto hq = PainterHighQualityEnabler(p);
	const auto side = st::plumaMusicRowDownloading;
	const auto arc = QRectF(
		rect.x() + (rect.width() - side) / 2.,
		rect.y() + (rect.height() - side) / 2.,
		side,
		side);
	const auto line = st::lineWidth * 1.5;
	const auto failed = (state.status == Status::Failed);
	p.setBrush(Qt::NoBrush);
	p.setPen(QPen(failed ? st::attentionButtonFg : st::windowSubTextFg, line));
	p.setOpacity(p.opacity() * (failed ? 1. : 0.4));
	p.drawEllipse(arc);
	p.setOpacity(1.);
	if (state.status == Status::Loading) {
		constexpr auto kFull = 360 * 16;
		p.setPen(QPen(st::windowActiveTextFg, line));
		p.drawArc(arc, kFull / 4, -int(state.progress * kFull));
	}
	return skip;
}

void TrackList::mouseMoveEvent(QMouseEvent *e) {
	if (_dragging >= 0) {
		dragTo(e->pos().y());
		return;
	}
	setOver(overAt(e->pos()));
}

void TrackList::leaveEventHook(QEvent *e) {
	if (_dragging < 0) {
		setOver({});
	}
}

void TrackList::mousePressEvent(QMouseEvent *e) {
	if (e->button() != Qt::LeftButton) {
		return;
	}
	setOver(overAt(e->pos()));
	if (_reordering && _over.index >= 0) {
		_dragging = _dragFrom = _over.index;
		update();
	} else {
		_pressed = _over;
	}
}

void TrackList::mouseReleaseEvent(QMouseEvent *e) {
	if (e->button() != Qt::LeftButton) {
		return;
	} else if (_dragging >= 0) {
		finishDrag();
		return;
	}
	const auto pressed = base::take(_pressed);
	setOver(overAt(e->pos()));
	if (pressed.index >= 0 && pressed == _over) {
		activate(pressed);
	}
}

void TrackList::dragTo(int y) {
	const auto to = std::clamp(
		(y - rowsTop()) / st::plumaMusicRowHeight,
		0,
		int(_tracks.size()) - 1);
	if (to == _dragging) {
		return;
	}
	const auto from = begin(_tracks) + _dragging;
	if (to > _dragging) {
		std::rotate(from, from + 1, begin(_tracks) + to + 1);
	} else {
		std::rotate(begin(_tracks) + to, from, from + 1);
	}
	_dragging = to;
	_over = Over{ to, Part::Row };
	const auto row = rowRect(to);
	_scrollToRequests.fire({ row.y(), row.y() + row.height() });
	update();
}

void TrackList::finishDrag() {
	const auto from = base::take(_dragFrom);
	const auto to = base::take(_dragging);
	_dragFrom = _dragging = -1;
	update();
	if (from == to || !_descriptor.playlist) {
		return;
	}
	// The server puts what is named first and leaves the rest behind it, so
	// only the part up to the last changed place is sent.
	auto edit = Music::PlaylistEdit();
	const auto till = std::max(from, to) + 1;
	for (auto i = 0; i != till; ++i) {
		edit.order.push_back(_tracks[i].id);
	}
	const auto moved = _tracks[to].id;
	_music->editPlaylist(*_descriptor.playlist, edit, [](Playlist) {
	}, crl::guard(this, [=](Error error) {
		_controller->showToast(ActionErrorText(error));
		// Back to its place, unless the list is another one already.
		if (to < int(_tracks.size()) && _tracks[to].id == moved) {
			_dragging = to;
			dragTo(rowRect(from).y());
			_dragging = -1;
			setOver({});
		}
	}));
}

void TrackList::activate(Over over) {
	switch (over.part) {
	case Part::Row: playFrom(over.index); break;
	case Part::Heart: toggleSaved(over.index); break;
	case Part::Menu: showMenu(over.index, QCursor::pos()); break;
	case Part::Album:
		Open(_controller, AlbumPage{ _tracks[over.index].albumId });
		break;
	}
}

void TrackList::playFrom(int index) {
	_music->player().toggle(_tracks, index, {
		.query = _descriptor.query,
		.nextOffset = _nextOffset,
	});
}

void TrackList::toggleSaved(int index) {
	ToggleSaved(_controller, _tracks[index]);
}

void TrackList::contextMenuEvent(QContextMenuEvent *e) {
	const auto index = (e->reason() == QContextMenuEvent::Mouse)
		? overAt(e->pos()).index
		: _focused;
	if (index >= 0 && !_reordering) {
		showMenu(index, (e->reason() == QContextMenuEvent::Mouse)
			? e->globalPos()
			: mapToGlobal(rowRect(index).center()));
	}
}

void TrackList::showMenu(int index, QPoint globalPosition) {
	const auto track = _tracks[index];
	_menu = base::make_unique_q<Ui::PopupMenu>(
		this,
		st::popupMenuWithIcons);
	const auto add = Ui::Menu::CreateAddActionCallback(_menu.get());
	AddTrackActions(_controller, track, add);
	if (_descriptor.playlist) {
		add({
			.text = tr::lng_pluma_music_remove_from_playlist(tr::now),
			.handler = crl::guard(this, [=] {
				const auto i = ranges::find(_tracks, track.id, &Track::id);
				if (i != end(_tracks)) {
					removeFromPlaylist(int(i - begin(_tracks)));
				}
			}),
			.icon = &st::menuIconDeleteAttention,
			.isAttention = true,
		});
	}
	_menuIndex = index;
	_menu->setDestroyedCallback(crl::guard(this, [=] {
		_menuIndex = -1;
		setOver(overAt(mapFromGlobal(QCursor::pos())));
		update();
	}));
	_menu->popup(globalPosition);
	update();
}

void TrackList::removeFromPlaylist(int index) {
	auto edit = Music::PlaylistEdit();
	edit.remove.push_back(_tracks[index].id);
	const auto before = _tracks;
	auto left = _tracks;
	left.erase(begin(left) + index);
	setTracks(std::move(left), _nextOffset);
	_music->editPlaylist(*_descriptor.playlist, edit, [](Playlist) {
	}, crl::guard(this, [=](Error error) {
		_controller->showToast(ActionErrorText(error));
		setTracks(before, _nextOffset);
	}));
}

void TrackList::setFocused(int index) {
	_focused = index;
	if (index >= 0) {
		const auto row = rowRect(index);
		_scrollToRequests.fire({ row.y(), row.y() + row.height() });
		accessibilityChildFocused(index);
	}
	update();
}

void TrackList::keyPressEvent(QKeyEvent *e) {
	const auto count = int(_tracks.size());
	const auto key = e->key();
	if (count && (key == Qt::Key_Down || key == Qt::Key_Up)) {
		setFocused((_focused < 0)
			? 0
			: std::clamp(
				_focused + (key == Qt::Key_Down ? 1 : -1),
				0,
				count - 1));
	} else if (_focused >= 0
		&& (key == Qt::Key_Return
			|| key == Qt::Key_Enter
			|| key == Qt::Key_Space)) {
		playFrom(_focused);
	} else {
		RpWidget::keyPressEvent(e);
	}
}

void TrackList::focusInEvent(QFocusEvent *e) {
	const auto keyboard = (e->reason() == Qt::TabFocusReason)
		|| (e->reason() == Qt::BacktabFocusReason);
	if (keyboard && _focused < 0 && !_tracks.empty()) {
		setFocused(0);
	}
	update();
}

void TrackList::focusOutEvent(QFocusEvent *e) {
	update();
}

QAccessible::Role TrackList::accessibilityRole() {
	return QAccessible::List;
}

Qt::FocusPolicy TrackList::accessibilityFocusPolicy() {
	return Qt::StrongFocus;
}

int TrackList::accessibilityChildCount() const {
	return int(_tracks.size());
}

QString TrackList::accessibilityChildName(int index) const {
	if (index < 0 || index >= int(_tracks.size())) {
		return QString();
	}
	const auto &track = _tracks[index];
	auto result = track.title + u", "_q + track.performer;
	if (track.explicitContent) {
		result += u", "_q + tr::lng_pluma_music_explicit(tr::now);
	}
	if (_music->player().gone(track)) {
		result += u", "_q + tr::lng_pluma_music_track_unavailable(tr::now);
	} else if (track.duration > 0) {
		result += u", "_q + Ui::FormatDurationText(track.duration);
	}
	return result;
}

QAccessible::Role TrackList::accessibilityChildRole() const {
	return QAccessible::ListItem;
}

QAccessible::State TrackList::accessibilityChildState(int index) const {
	auto result = QAccessible::State();
	result.focusable = true;
	result.focused = hasFocus() && (index == _focused);
	result.selected = (index >= 0)
		&& (index < int(_tracks.size()))
		&& (_tracks[index].id == _state.id);
	return result;
}

QRect TrackList::accessibilityChildRect(int index) const {
	return rowRect(index);
}

bool TrackList::accessibilityChildSupportsActions(int index) const {
	return (index >= 0) && (index < int(_tracks.size()));
}

quintptr TrackList::accessibilityChildIdentity(int index) const {
	// Never zero: a track may be there once, and its id is its identity.
	return (index >= 0 && index < int(_tracks.size()))
		? quintptr(_tracks[index].id)
		: 0;
}

int TrackList::accessibilityChildIndexByIdentity(quintptr identity) const {
	const auto i = ranges::find(_tracks, TrackId(identity), &Track::id);
	return (i != end(_tracks)) ? int(i - begin(_tracks)) : -1;
}

void TrackList::accessibilityChildSetFocus(quintptr identity) {
	if (const auto i = accessibilityChildIndexByIdentity(identity); i >= 0) {
		setFocus();
		setFocused(i);
	}
}

void TrackList::accessibilityChildActivate(quintptr identity) {
	if (const auto i = accessibilityChildIndexByIdentity(identity); i >= 0) {
		playFrom(i);
	}
}

void TrackList::accessibilityChildShowMenu(quintptr identity) {
	if (const auto i = accessibilityChildIndexByIdentity(identity); i >= 0) {
		showMenu(i, mapToGlobal(rowRect(i).center()));
	}
}

} // namespace PlumaMusic
