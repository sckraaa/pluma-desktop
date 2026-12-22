/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_shelf.h"

#include "main/main_session.h"
#include "pluma_music/pluma_music_layout.h"
#include "pluma_music/pluma_music_rows.h"
#include "ui/text/text.h"
#include "ui/painter.h"
#include "ui/ui_utility.h"
#include "styles/style_pluma_music.h"

#include <QtWidgets/QApplication>

namespace PlumaMusic {
namespace {

[[nodiscard]] const style::PlumaMusicCards &StyleOf(
		Shelf::Kind kind,
		bool wide) {
	switch (kind) {
	case Shelf::Kind::Mixed:
	case Shelf::Kind::Square: return wide
		? st::plumaMusicSquareCardsWide
		: st::plumaMusicSquareCards;
	case Shelf::Kind::Round: return wide
		? st::plumaMusicRoundCardsWide
		: st::plumaMusicRoundCards;
	case Shelf::Kind::Featured: return wide
		? st::plumaMusicFeaturedCardsWide
		: st::plumaMusicFeaturedCards;
	}
	Unexpected("Kind value in StyleOf.");
}

[[nodiscard]] QColor FromHex(uint32 rgb) {
	return QColor(QRgb(rgb) | 0xFF000000U);
}

// The text of a featured card is dark in both themes: its colours are light.
[[nodiscard]] QColor OnCard(float64 opacity) {
	auto result = QColor(0, 0, 0);
	result.setAlphaF(opacity);
	return result;
}

void PaintTurned(
		QPainter &p,
		const QImage &image,
		QRect rect,
		float64 degrees) {
	p.save();
	const auto center = QRectF(rect).center();
	p.translate(center);
	p.rotate(degrees);
	p.drawImage(
		QRectF(
			-rect.width() / 2.,
			-rect.height() / 2.,
			rect.width(),
			rect.height()),
		image);
	p.restore();
}

// Two pictures of generated colours side by side never have the same ones.
[[nodiscard]] std::vector<Shelf::Card> ApartColors(
		std::vector<Shelf::Card> cards) {
	auto before = std::optional<uint32>();
	for (auto &card : cards) {
		auto &palette = card.cover.palette;
		if (card.cover.photo || !card.fan.empty()) {
			before = std::nullopt;
			continue;
		}
		if (before && *before == palette.from) {
			palette = PaletteAfter(palette);
		}
		before = palette.from;
	}
	return cards;
}

} // namespace

Shelf::Shelf(
	QWidget *parent,
	not_null<Main::Session*> session,
	Kind kind,
	std::vector<Card> cards)
: RpWidget(parent)
, _kind(kind)
, _st(&StyleOf(kind, false))
, _size(_st->size)
, _padding(st::plumaMusicPadding.left())
, _cards(ApartColors(std::move(cards)))
, _covers(session, [=] { update(); }) {
	setMouseTracking(true);
	setFocusPolicy(Qt::StrongFocus);
}

int Shelf::resizeGetHeight(int newWidth) {
	const auto wide = WideContent(newWidth);
	_st = &StyleOf(_kind, wide);
	_size = _st->size;
	_padding = ContentPadding(newWidth);
	_columns = 0;
	if (wide) {
		const auto featured = (_kind == Kind::Featured);
		const auto fit = FitCards(
			newWidth - 2 * _padding,
			int(_cards.size()),
			_size.width(),
			_st->most,
			_st->skip,
			featured);
		_size = featured
			? QSize(fit.width, _size.height())
			: QSize(fit.width, fit.width);
		if (_kind == Kind::Mixed) {
			_columns = fit.columns;
		}
	}

	// The width is set already where this is asked for.
	const auto max = scrollMax();
	if (_scroll > max) {
		_scrollAnimation.stop();
		_scroll = max;
	}
	const auto row = _size.height() + _st->textHeight;
	if (!_columns) {
		return row;
	}
	const auto rows = (int(_cards.size()) + _columns - 1) / _columns;
	return rows * row + std::max(rows - 1, 0) * _st->skip;
}

int Shelf::scrollMax() const {
	if (_columns) {
		return 0;
	}
	const auto count = int(_cards.size());
	const auto full = _padding
		+ count * _size.width()
		+ std::max(count - 1, 0) * _st->skip
		+ _padding;
	return std::max(full - width(), 0);
}

int Shelf::scrollNow() const {
	return int(base::SafeRound(_scrollAnimation.value(_scroll)));
}

bool Shelf::isRound(int index) const {
	return (_kind == Kind::Round) || _cards[index].round;
}

QRect Shelf::cardRect(int index) const {
	if (_columns) {
		return QRect(
			QPoint(
				(_padding
					+ (index % _columns) * (_size.width() + _st->skip)),
				((index / _columns)
					* (_size.height() + _st->textHeight + _st->skip))),
			_size);
	}
	return QRect(
		QPoint(
			(_padding
				+ index * (_size.width() + _st->skip)
				- scrollNow()),
			0),
		_size);
}

QRect Shelf::playRect(int index) const {
	const auto rect = cardRect(index);
	if (_kind == Kind::Featured) {
		const auto size = st::plumaMusicFeaturedPlay;
		const auto &padding = st::plumaMusicFeaturedPadding;
		return QRect(
			rect.x() + padding.left(),
			rect.y() + rect.height() - padding.bottom() - size,
			size,
			size);
	}
	const auto size = st::plumaMusicCardPlay;
	const auto skip = st::plumaMusicCardPlaySkip;
	return QRect(
		rect.x() + rect.width() - skip - size,
		rect.y() + rect.height() - skip - size,
		size,
		size);
}

QRect Shelf::arrowRect(bool next) const {
	const auto size = st::plumaMusicShelfArrowSize;
	const auto skip = st::plumaMusicShelfArrowSkip;
	return QRect(
		next ? (width() - skip - size) : skip,
		(_size.height() - size) / 2,
		size,
		size);
}

auto Shelf::overAt(QPoint position) const -> Over {
	const auto scroll = scrollNow();
	if (scroll > 0 && arrowRect(false).contains(position)) {
		return { Part::Previous };
	} else if (scroll < scrollMax() && arrowRect(true).contains(position)) {
		return { Part::Next };
	}
	for (auto i = 0; i != int(_cards.size()); ++i) {
		auto rect = cardRect(i);
		rect.setHeight(rect.height() + _st->textHeight);
		if (rect.contains(position)) {
			return {
				((_cards[i].play && playRect(i).contains(position))
					? Part::Play
					: Part::Card),
				i,
			};
		}
	}
	return {};
}

void Shelf::setOver(Over over) {
	if (_over != over) {
		_over = over;
		setCursor((over.part == Part::None)
			? style::cur_default
			: style::cur_pointer);
		update();
	}
}

void Shelf::scrollTo(int value, anim::type animated) {
	const auto to = std::clamp(value, 0, scrollMax());
	const auto from = scrollNow();
	_scroll = to;
	if (animated == anim::type::instant || from == to) {
		_scrollAnimation.stop();
	} else {
		_scrollAnimation.start(
			[=] { update(); },
			from,
			to,
			st::slideDuration,
			anim::easeOutCirc);
	}
	update();
}

void Shelf::scrollToCard(int index) {
	if (_columns) {
		return;
	}
	const auto left = index * (_size.width() + _st->skip);
	const auto right = left
		+ _size.width()
		+ 2 * _padding;
	if (left < _scroll) {
		scrollTo(left, anim::type::normal);
	} else if (right > _scroll + width()) {
		scrollTo(right - width(), anim::type::normal);
	}
}

void Shelf::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	const auto clip = e->rect();
	for (auto i = 0; i != int(_cards.size()); ++i) {
		const auto rect = cardRect(i);
		if (rect.x() + rect.width() < clip.x()
			|| rect.x() >= clip.x() + clip.width()
			|| rect.y() + rect.height() + _st->textHeight < clip.y()
			|| rect.y() >= clip.y() + clip.height()) {
			continue;
		}
		const auto &card = _cards[i];
		const auto over = (_over.index == i)
			|| (hasFocus() && _focused == i);
		if (_kind == Kind::Featured) {
			paintFeatured(p, i, rect);
			continue;
		}
		_covers.paint(
			p,
			card.cover,
			rect,
			isRound(i) ? Covers::kCircle : _st->radius);
		if (over) {
			auto hq = PainterHighQualityEnabler(p);
			p.setPen(Qt::NoPen);
			p.setBrush(QColor(0, 0, 0, 40));
			if (isRound(i)) {
				p.drawEllipse(rect);
			} else {
				p.drawRoundedRect(rect, _st->radius, _st->radius);
			}
			if (card.play) {
				const auto button = playRect(i);
				p.setBrush(st::windowBgActive);
				p.drawEllipse(button);
				st::plumaMusicPlayIcon.paintInCenter(
					p,
					button,
					st::activeButtonFg->c);
			}
		}
		paintTexts(p, i, rect);
	}
	if (_entered && !_dragging) {
		paintArrow(p, false);
		paintArrow(p, true);
	}
}

void Shelf::paintTexts(QPainter &p, int index, QRect rect) {
	const auto &card = _cards[index];
	const auto line = [&](
			const QString &text,
			const style::font &font,
			const style::color &fg,
			int top) {
		if (text.isEmpty()) {
			return;
		}
		p.setFont(font);
		p.setPen(fg);
		p.drawText(
			QRect(rect.x(), top, rect.width(), font->height),
			(isRound(index)
				? Qt::AlignHCenter
				: Qt::AlignLeft) | Qt::AlignTop,
			font->elided(text, rect.width()));
	};
	const auto top = rect.y() + rect.height();
	line(card.title, _st->titleFont, st::windowFg, top + _st->titleTop);
	line(
		card.subtitle,
		_st->subtitleFont,
		st::windowSubTextFg,
		top + _st->subtitleTop);
}

void Shelf::paintFeatured(QPainter &p, int index, QRect rect) {
	const auto &card = _cards[index];
	auto hq = PainterHighQualityEnabler(p);

	auto path = QPainterPath();
	path.addRoundedRect(rect, _st->radius, _st->radius);
	p.save();
	p.setClipPath(path, Qt::IntersectClip);
	auto gradient = QLinearGradient(rect.topLeft(), rect.bottomRight());
	gradient.setColorAt(0., FromHex(card.palette.from));
	gradient.setColorAt(1., FromHex(card.palette.till));
	p.fillRect(rect, gradient);

	const auto size = rect.height();
	const auto glowCenter = rect.topRight() + QPointF(-size * 0.35, 0.);
	auto glow = QRadialGradient(glowCenter, size * 0.8);
	auto glowColor = FromHex(card.palette.glow);
	glowColor.setAlphaF(0.85);
	glow.setColorAt(0., glowColor);
	glowColor.setAlphaF(0.);
	glow.setColorAt(1., glowColor);
	p.fillRect(rect, glow);

	p.setBrush(Qt::NoBrush);
	const auto rings = QRectF(rect).topRight() + QPointF(
		-size * 0.3,
		size * 0.72);
	for (auto i = 0; i != 3; ++i) {
		p.setPen(QPen(QColor(255, 255, 255, 66 - i * 18), 2.));
		const auto radius = size * (0.36 + i * 0.18);
		p.drawEllipse(rings, radius, radius);
	}

	const auto wide = (_st == &st::plumaMusicFeaturedCardsWide);
	const auto coverSize = wide
		? st::plumaMusicFeaturedCoverWide
		: st::plumaMusicFeaturedCover;
	const auto coverRadius = st::plumaMusicFeaturedCoverRadius;
	const auto cover = QRect(
		(rect.x()
			+ rect.width()
			- st::plumaMusicFeaturedCoverRight
			- coverSize),
		(wide
			? (rect.y() + (rect.height() - coverSize) / 2)
			: (rect.y() + st::plumaMusicFeaturedCoverTop)),
		coverSize,
		coverSize);
	p.setRenderHint(QPainter::SmoothPixmapTransform);
	if (card.fan.empty()) {
		PaintTurned(
			p,
			_covers.image(card.cover, coverSize, coverRadius),
			cover,
			6.);
	} else {
		// A mix has no picture of its own: the covers of what is in it.
		const auto fan = wide
			? st::plumaMusicFeaturedFanWide
			: st::plumaMusicFeaturedFan;
		const auto skip = st::plumaMusicFeaturedFanSkip;
		const auto shift = wide ? st::plumaMusicFeaturedFanShiftWide : 0;
		const auto base = QRect(
			cover.x() + (coverSize - fan) / 2 - shift,
			cover.y() + (coverSize - fan) / 2,
			fan,
			fan);
		const auto count = int(card.fan.size());
		const auto paint = [&](int i) {
			const auto shift = i - (count - 1) / 2.;
			PaintTurned(
				p,
				_covers.image(card.fan[i], fan, coverRadius),
				base.translated(
					int(base::SafeRound(shift * skip)),
					int(base::SafeRound(std::abs(shift) * skip / 3.))),
				shift * 11. + 4.);
		};
		for (auto i = 0; i != count; ++i) {
			if (i != count / 2) {
				paint(i);
			}
		}
		paint(count / 2);
	}
	p.restore();

	const auto &padding = st::plumaMusicFeaturedPadding;
	// Never under the covers: those of a mix take more than one does.
	const auto textWidth = wide
		? (cover.x()
			- (card.fan.empty()
				? st::plumaMusicFeaturedTextSkipWide
				: (st::plumaMusicFeaturedTextSkipFanWide
					+ st::plumaMusicFeaturedFanShiftWide))
			- rect.x()
			- padding.left())
		: card.fan.empty()
		? st::plumaMusicFeaturedTextWidth
		: st::plumaMusicFeaturedTextWidthFan;
	const auto left = rect.x() + padding.left();
	auto top = rect.y() + padding.top();
	p.setFont(st::plumaMusicFeaturedCaptionFont);
	p.setPen(OnCard(0.55));
	p.drawText(
		left,
		top + st::plumaMusicFeaturedCaptionFont->ascent,
		st::plumaMusicFeaturedCaptionFont->elided(
			card.caption.toUpper(),
			textWidth));
	top += st::plumaMusicFeaturedCaptionFont->height
		+ st::plumaMusicFeaturedTitleTop;

	const auto &font = _st->titleFont;
	const auto lines = Ui::Text::String(
		(wide
			? st::plumaMusicFeaturedTitleStyleWide
			: st::plumaMusicFeaturedTitleStyle),
		card.title,
		kDefaultTextOptions,
		textWidth);
	p.setPen(OnCard(0.86));
	const auto titleHeight = std::min(
		lines.countHeight(textWidth),
		st::plumaMusicFeaturedTitleLines * font->height);
	lines.draw(p, {
		.position = QPoint(left, top),
		.outerWidth = width(),
		.availableWidth = textWidth,
		.elisionLines = st::plumaMusicFeaturedTitleLines,
	});
	top += titleHeight + st::plumaMusicFeaturedSubtitleTop;
	const auto button = playRect(index);
	const auto subtitleLines = std::min(
		((button.y() - top) / st::plumaMusicFeaturedSubtitleFont->height),
		st::plumaMusicFeaturedTitleLines);
	if (!card.subtitle.isEmpty() && subtitleLines > 0) {
		const auto subtitle = Ui::Text::String(
			st::plumaMusicFeaturedSubtitleStyle,
			card.subtitle,
			kDefaultTextOptions,
			textWidth);
		p.setPen(OnCard(0.62));
		subtitle.draw(p, {
			.position = QPoint(left, top),
			.outerWidth = width(),
			.availableWidth = textWidth,
			.elisionLines = subtitleLines,
		});
	}

	const auto over = (_over == Over{ Part::Play, index });
	p.setPen(Qt::NoPen);
	p.setBrush(OnCard(over ? 1. : 0.84));
	p.drawEllipse(button);
	st::plumaMusicPlayIcon.paintInCenter(p, button);
	if (hasFocus() && _focused == index) {
		p.setBrush(Qt::NoBrush);
		p.setPen(QPen(st::windowActiveTextFg, 2.));
		p.drawRoundedRect(
			QRectF(rect).marginsRemoved({ 1., 1., 1., 1. }),
			_st->radius,
			_st->radius);
	}
}

void Shelf::paintArrow(QPainter &p, bool next) {
	const auto scroll = scrollNow();
	if (next ? (scroll >= scrollMax()) : (scroll <= 0)) {
		return;
	}
	const auto rect = arrowRect(next);
	auto hq = PainterHighQualityEnabler(p);
	p.setPen(QPen(st::shadowFg, 1.));
	p.setBrush((_over.part == (next ? Part::Next : Part::Previous))
		? st::windowBgOver
		: st::windowBg);
	p.drawEllipse(rect);
	(next
		? st::plumaMusicShelfNext
		: st::plumaMusicShelfPrevious).paintInCenter(p, rect);
}

void Shelf::wheelEvent(QWheelEvent *e) {
	const auto delta = Ui::ScrollDeltaF(e);
	const auto sideways = std::abs(delta.x()) > std::abs(delta.y());
	const auto by = sideways
		? delta.x()
		: (e->modifiers() & Qt::ShiftModifier)
		? delta.y()
		: 0.;
	if (!by || !scrollMax()) {
		// Up and down is the page's.
		e->ignore();
		return;
	}
	e->accept();
	scrollTo(
		scrollNow() - int(base::SafeRound(by)),
		anim::type::instant);
	setOver(overAt(mapFromGlobal(QCursor::pos())));
}

void Shelf::mouseMoveEvent(QMouseEvent *e) {
	_entered = true;
	if (_pressed.part == Part::Card || _pressed.part == Part::Play) {
		const auto shift = e->pos().x() - _pressedAt.x();
		if (!_dragging
			&& std::abs(shift) >= QApplication::startDragDistance()
			&& scrollMax() > 0) {
			_dragging = true;
		}
		if (_dragging) {
			scrollTo(_pressedScroll - shift, anim::type::instant);
			return;
		}
	}
	setOver(overAt(e->pos()));
	update();
}

void Shelf::leaveEventHook(QEvent *e) {
	_entered = false;
	setOver({});
	update();
}

void Shelf::mousePressEvent(QMouseEvent *e) {
	if (e->button() != Qt::LeftButton) {
		return;
	}
	setOver(overAt(e->pos()));
	_pressed = _over;
	_pressedAt = e->pos();
	_pressedScroll = scrollNow();
	_dragging = false;
}

void Shelf::mouseReleaseEvent(QMouseEvent *e) {
	if (e->button() != Qt::LeftButton) {
		return;
	}
	const auto pressed = base::take(_pressed);
	if (base::take(_dragging)) {
		setOver(overAt(e->pos()));
		return;
	}
	setOver(overAt(e->pos()));
	if (pressed == _over) {
		activate(pressed);
	}
}

void Shelf::activate(Over over) {
	const auto page = std::max(
		width() - _size.width() / 2,
		_size.width());
	// A copy: opening a page may destroy the shelf.
	switch (over.part) {
	case Part::None: break;
	case Part::Previous: scrollTo(_scroll - page, anim::type::normal); break;
	case Part::Next: scrollTo(_scroll + page, anim::type::normal); break;
	case Part::Card:
		if (const auto open = _cards[over.index].open) {
			open();
		}
		break;
	case Part::Play:
		if (const auto play = _cards[over.index].play) {
			play();
		}
		break;
	}
}

void Shelf::setFocused(int index) {
	_focused = index;
	scrollToCard(index);
	accessibilityChildFocused(index);
	update();
}

void Shelf::keyPressEvent(QKeyEvent *e) {
	const auto count = int(_cards.size());
	const auto key = e->key();
	const auto by = (key == Qt::Key_Left)
		? -1
		: (key == Qt::Key_Right)
		? 1
		: (key == Qt::Key_Up)
		? -_columns
		: (key == Qt::Key_Down)
		? _columns
		: 0;
	const auto to = _focused + by;
	if (count && by && (std::abs(by) == 1 || (to >= 0 && to < count))) {
		setFocused(std::clamp(to, 0, count - 1));
	} else if (_focused >= 0
		&& (key == Qt::Key_Return
			|| key == Qt::Key_Enter
			|| key == Qt::Key_Space)) {
		activate({ Part::Card, _focused });
	} else {
		RpWidget::keyPressEvent(e);
	}
}

void Shelf::focusInEvent(QFocusEvent *e) {
	const auto keyboard = (e->reason() == Qt::TabFocusReason)
		|| (e->reason() == Qt::BacktabFocusReason);
	if (keyboard && _focused < 0 && !_cards.empty()) {
		setFocused(0);
	}
	update();
}

void Shelf::focusOutEvent(QFocusEvent *e) {
	update();
}

QAccessible::Role Shelf::accessibilityRole() {
	return QAccessible::List;
}

Qt::FocusPolicy Shelf::accessibilityFocusPolicy() {
	return Qt::StrongFocus;
}

std::optional<Qt::Orientation> Shelf::accessibilityOrientation() const {
	return Qt::Horizontal;
}

int Shelf::accessibilityChildCount() const {
	return int(_cards.size());
}

QString Shelf::accessibilityChildName(int index) const {
	if (index < 0 || index >= int(_cards.size())) {
		return QString();
	}
	const auto &card = _cards[index];
	// The name of a coloured card is on its picture.
	auto result = card.title.isEmpty() ? card.cover.title : card.title;
	for (const auto &part : { card.caption, card.subtitle }) {
		if (!part.isEmpty()) {
			result += u", "_q + part;
		}
	}
	return result;
}

QAccessible::Role Shelf::accessibilityChildRole() const {
	return QAccessible::ListItem;
}

QAccessible::State Shelf::accessibilityChildState(int index) const {
	auto result = QAccessible::State();
	result.focusable = true;
	result.focused = hasFocus() && (index == _focused);
	return result;
}

QRect Shelf::accessibilityChildRect(int index) const {
	return cardRect(index);
}

bool Shelf::accessibilityChildSupportsActions(int index) const {
	return (index >= 0) && (index < int(_cards.size()));
}

quintptr Shelf::accessibilityChildIdentity(int index) const {
	// The cards do not change while the shelf is there.
	return quintptr(index + 1);
}

int Shelf::accessibilityChildIndexByIdentity(quintptr identity) const {
	const auto index = int(identity) - 1;
	return (index < int(_cards.size())) ? index : -1;
}

void Shelf::accessibilityChildSetFocus(quintptr identity) {
	if (const auto i = accessibilityChildIndexByIdentity(identity); i >= 0) {
		setFocus();
		setFocused(i);
	}
}

void Shelf::accessibilityChildActivate(quintptr identity) {
	if (const auto i = accessibilityChildIndexByIdentity(identity); i >= 0) {
		activate({ Part::Card, i });
	}
}

} // namespace PlumaMusic
