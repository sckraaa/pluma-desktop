/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "ui/effects/animations.h"
#include "ui/abstract_button.h"

namespace PlumaMusic {

// The full player is drawn over the colours of the cover: its text and icons
// are white on them in a dark theme and black on their washed out version in
// a light one, not colours of the palette.
[[nodiscard]] QColor InkColor(float64 opacity = 1.);
[[nodiscard]] QColor InkInverse(float64 opacity = 1.);

class InkButton final : public Ui::AbstractButton {
public:
	enum class Kind {
		Plain, // An icon alone.
		Round, // On a circle.
		Toggle, // On a rounded square when it is on.
		Tile, // On a rounded square always.
	};
	InkButton(
		QWidget *parent,
		Kind kind,
		QSize size,
		const style::icon &icon);

	void setIcon(const style::icon &icon);
	void setOn(bool on);
	// From zero to one: an arc in place of the icon; none hides it. A
	// negative one turns, as nobody knows how much is left.
	void setProgress(std::optional<float64> progress);

protected:
	void paintEvent(QPaintEvent *e) override;
	void onStateChanged(State was, StateChangeSource source) override;

private:
	const Kind _kind;
	const style::icon *_icon = nullptr;
	bool _on = false;
	std::optional<float64> _progress;
	Ui::Animations::Basic _turning;

};

} // namespace PlumaMusic
