/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_ink.h"

#include "ui/effects/animations.h"
#include "ui/painter.h"
#include "window/themes/window_theme.h"
#include "styles/style_pluma_music.h"

namespace PlumaMusic {
namespace {

constexpr auto kTurn = crl::time(1200);

[[nodiscard]] QColor Ink(bool white, float64 opacity) {
	auto result = white ? QColor(255, 255, 255) : QColor(0, 0, 0);
	result.setAlphaF(opacity);
	return result;
}

} // namespace

QColor InkColor(float64 opacity) {
	return Ink(Window::Theme::IsNightMode(), opacity);
}

QColor InkInverse(float64 opacity) {
	return Ink(!Window::Theme::IsNightMode(), opacity);
}

InkButton::InkButton(
	QWidget *parent,
	Kind kind,
	QSize size,
	const style::icon &icon)
: AbstractButton(parent)
, _kind(kind)
, _icon(&icon)
, _turning([=] { update(); }) {
	resize(size);
}

void InkButton::setIcon(const style::icon &icon) {
	if (_icon != &icon) {
		_icon = &icon;
		update();
	}
}

void InkButton::setOn(bool on) {
	if (_on != on) {
		_on = on;
		update();
	}
}

void InkButton::setProgress(std::optional<float64> progress) {
	if (_progress == progress) {
		return;
	}
	_progress = progress;
	if (_progress && *_progress < 0.) {
		_turning.start();
	} else {
		_turning.stop();
	}
	update();
}

void InkButton::onStateChanged(State was, StateChangeSource source) {
	update();
}

void InkButton::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	auto hq = PainterHighQualityEnabler(p);
	const auto over = isOver() && !isDisabled();
	p.setPen(Qt::NoPen);
	const auto toggle = (_kind == Kind::Toggle) || (_kind == Kind::Tile);
	const auto filled = (toggle && _on)
		? InkColor(0.9)
		: (_kind == Kind::Round || _kind == Kind::Tile)
		? InkColor(isDown() ? 0.24 : over ? 0.18 : 0.12)
		: InkColor(isDown() ? 0.18 : over ? 0.1 : 0.);
	p.setBrush(filled);
	if (_kind == Kind::Round || _kind == Kind::Plain) {
		const auto side = std::min(width(), height());
		p.drawEllipse(QRect(
			(width() - side) / 2,
			(height() - side) / 2,
			side,
			side));
	} else {
		const auto radius = st::plumaMusicInkToggleRadius;
		p.drawRoundedRect(rect(), radius, radius);
	}
	const auto color = isDisabled()
		? InkColor(0.3)
		: toggle
		? (_on ? InkInverse(0.9) : InkColor(0.75))
		: InkColor();
	if (!_progress) {
		_icon->paintInCenter(p, rect(), color);
		return;
	}
	const auto line = st::plumaMusicInkProgressLine;
	const auto side = st::plumaMusicInkProgress;
	const auto arc = QRectF(
		(width() - side) / 2.,
		(height() - side) / 2.,
		side,
		side);
	auto pen = QPen(InkColor(0.25), line);
	p.setBrush(Qt::NoBrush);
	p.setPen(pen);
	p.drawEllipse(arc);
	pen.setColor(color);
	pen.setCapStyle(Qt::RoundCap);
	p.setPen(pen);
	constexpr auto kFull = 360 * 16;
	const auto turning = (*_progress < 0.);
	const auto from = turning
		? -int((crl::now() % kTurn) * kFull / kTurn)
		: (kFull / 4);
	const auto length = turning ? (kFull / 4) : int(*_progress * kFull);
	p.drawArc(arc, from, -length);
}

} // namespace PlumaMusic
