/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "ui/effects/animations.h"
#include "ui/rp_widget.h"

namespace PlumaMusic {

// The line of a message or of a window: how much of the track is played.
void PaintLine(
	QPainter &p,
	QRectF rect,
	float64 progress,
	const QColor &active,
	const QColor &inactive);

// The line of the player: how far the track is, dragged or pressed anywhere,
// thicker under the pointer. The window that sends a track has the same one
// for its timecode, and the volume is one too.
class Line final : public Ui::RpWidget {
public:
	struct Colors {
		QColor active;
		QColor inactive;
	};
	Line(QWidget *parent, Fn<Colors()> colors);

	void setValue(float64 value);
	[[nodiscard]] float64 value() const;
	[[nodiscard]] bool dragging() const;
	// Of an arrow key.
	void setStep(float64 step);
	void setAccessibleValue(Fn<QString()> value);

	// While it is dragged, and once it is let go; an arrow key gives both.
	[[nodiscard]] rpl::producer<float64> changes() const;
	[[nodiscard]] rpl::producer<float64> finishes() const;

	QAccessible::Role accessibilityRole() override;
	QString accessibilityName() override;

protected:
	int resizeGetHeight(int newWidth) override;
	void paintEvent(QPaintEvent *e) override;
	void mousePressEvent(QMouseEvent *e) override;
	void mouseMoveEvent(QMouseEvent *e) override;
	void mouseReleaseEvent(QMouseEvent *e) override;
	void enterEventHook(QEnterEvent *e) override;
	void leaveEventHook(QEvent *e) override;
	void keyPressEvent(QKeyEvent *e) override;
	void focusInEvent(QFocusEvent *e) override;
	void focusOutEvent(QFocusEvent *e) override;

private:
	void setOver(bool over);
	void updateThick();
	void dragTo(int x);
	void finishDrag();

	const Fn<Colors()> _colors;
	Fn<QString()> _accessibleValue;
	float64 _value = 0.;
	float64 _step = 0.01;
	bool _over = false;
	bool _dragging = false;
	bool _keyboard = false;
	bool _thick = false;
	Ui::Animations::Simple _thickAnimation;
	rpl::event_stream<float64> _changes;
	rpl::event_stream<float64> _finishes;

};

} // namespace PlumaMusic
