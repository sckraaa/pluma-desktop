/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_line.h"

#include "ui/painter.h"
#include "styles/style_pluma_music.h"

namespace PlumaMusic {
namespace {

constexpr auto kThickDuration = crl::time(120);

} // namespace

void PaintLine(
		QPainter &p,
		QRectF rect,
		float64 progress,
		const QColor &active,
		const QColor &inactive) {
	auto hq = PainterHighQualityEnabler(p);
	const auto radius = rect.height() / 2.;
	p.setPen(Qt::NoPen);
	p.setBrush(inactive);
	p.drawRoundedRect(rect, radius, radius);
	const auto till = rect.width() * std::clamp(progress, 0., 1.);
	if (till > 0.) {
		p.setBrush(active);
		p.drawRoundedRect(
			QRectF(
				rect.topLeft(),
				QSizeF(std::max(till, rect.height()), rect.height())),
			radius,
			radius);
	}
}

Line::Line(QWidget *parent, Fn<Colors()> colors)
: RpWidget(parent)
, _colors(std::move(colors)) {
	setCursor(style::cur_pointer);
	setFocusPolicy(Qt::TabFocus);
	setAttribute(Qt::WA_AcceptTouchEvents, false);
}

void Line::setValue(float64 value) {
	value = std::clamp(value, 0., 1.);
	if (!_dragging && _value != value) {
		_value = value;
		update();
	}
}

float64 Line::value() const {
	return _value;
}

bool Line::dragging() const {
	return _dragging;
}

void Line::setStep(float64 step) {
	_step = step;
}

void Line::setAccessibleValue(Fn<QString()> value) {
	_accessibleValue = std::move(value);
}

rpl::producer<float64> Line::changes() const {
	return _changes.events();
}

rpl::producer<float64> Line::finishes() const {
	return _finishes.events();
}

QAccessible::Role Line::accessibilityRole() {
	return QAccessible::Slider;
}

QString Line::accessibilityName() {
	const auto name = RpWidget::accessibilityName();
	return _accessibleValue ? (name + u", "_q + _accessibleValue()) : name;
}

int Line::resizeGetHeight(int newWidth) {
	return st::plumaMusicLineHeight;
}

void Line::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	const auto colors = _colors();
	const auto thick = _thickAnimation.value(_thick ? 1. : 0.);
	const auto size = st::plumaMusicLine
		+ (st::plumaMusicLineOver - st::plumaMusicLine) * thick;
	const auto rect = QRectF(0., (height() - size) / 2., width(), size);
	PaintLine(p, rect, _value, colors.active, colors.inactive);
	if (_keyboard && hasFocus()) {
		auto hq = PainterHighQualityEnabler(p);
		const auto knob = st::plumaMusicLineKnob;
		p.setPen(Qt::NoPen);
		p.setBrush(colors.active);
		p.drawEllipse(QRectF(
			std::clamp(
				_value * width() - knob / 2.,
				0.,
				float64(width() - knob)),
			(height() - knob) / 2.,
			knob,
			knob));
	}
}

void Line::setOver(bool over) {
	_over = over;
	updateThick();
}

void Line::updateThick() {
	const auto thick = _over || _dragging;
	if (_thick != thick) {
		_thick = thick;
		_thickAnimation.start(
			[=] { update(); },
			_thick ? 0. : 1.,
			_thick ? 1. : 0.,
			kThickDuration);
	}
}

void Line::enterEventHook(QEnterEvent *e) {
	setOver(true);
}

void Line::leaveEventHook(QEvent *e) {
	setOver(false);
}

void Line::dragTo(int x) {
	const auto value = std::clamp(x / float64(std::max(width(), 1)), 0., 1.);
	if (_value != value) {
		_value = value;
		update();
		_changes.fire_copy(_value);
	}
}

void Line::mousePressEvent(QMouseEvent *e) {
	if (e->button() == Qt::LeftButton) {
		_keyboard = false;
		_dragging = true;
		updateThick();
		dragTo(e->pos().x());
	}
}

void Line::mouseMoveEvent(QMouseEvent *e) {
	if (_dragging) {
		dragTo(e->pos().x());
	}
}

void Line::mouseReleaseEvent(QMouseEvent *e) {
	if (e->button() == Qt::LeftButton && _dragging) {
		dragTo(e->pos().x());
		finishDrag();
	}
}

void Line::finishDrag() {
	_dragging = false;
	updateThick();
	_finishes.fire_copy(_value);
}

void Line::keyPressEvent(QKeyEvent *e) {
	const auto key = e->key();
	const auto by = (key == Qt::Key_Left || key == Qt::Key_Down)
		? -_step
		: (key == Qt::Key_Right || key == Qt::Key_Up)
		? _step
		: 0.;
	if (!by) {
		RpWidget::keyPressEvent(e);
		return;
	}
	_value = std::clamp(_value + by, 0., 1.);
	update();
	_changes.fire_copy(_value);
	_finishes.fire_copy(_value);
}

void Line::focusInEvent(QFocusEvent *e) {
	_keyboard = (e->reason() == Qt::TabFocusReason)
		|| (e->reason() == Qt::BacktabFocusReason);
	update();
}

void Line::focusOutEvent(QFocusEvent *e) {
	_keyboard = false;
	update();
}

} // namespace PlumaMusic
