/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "ui/abstract_button.h"

namespace PlumaMusic {

// The colours behind a page beside the chats list: the background of the app
// with a soft light of Pluma at two of its corners.
class PageBackground final {
public:
	void paint(QPainter &p, QSize size, QRect clip);

private:
	QImage _cache;
	QSize _size;
	QColor _color;

};

// Glass over what is below it: the pixels of source, blurred and tinted, in a
// rounded rectangle of widget. A widget with glass is not opaque, so it is
// repainted whenever what is under it is.
void PaintGlass(
	QPainter &p,
	not_null<QWidget*> widget,
	not_null<QWidget*> source,
	QRect rect,
	int radius);

// Its shadow, a widget of its own: it does not take the mouse.
[[nodiscard]] not_null<Ui::RpWidget*> CreateGlassShadow(
	not_null<Ui::RpWidget*> glass,
	int radius);

// A round button of glass with an icon.
class GlassButton final : public Ui::AbstractButton {
public:
	GlassButton(
		QWidget *parent,
		not_null<QWidget*> source,
		const style::icon &icon);

protected:
	void paintEvent(QPaintEvent *e) override;
	void onStateChanged(State was, StateChangeSource source) override;

private:
	const not_null<QWidget*> _source;
	const style::icon &_icon;

};

} // namespace PlumaMusic
