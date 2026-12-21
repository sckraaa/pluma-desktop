/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "ui/rp_widget.h"

namespace Ui {
class FlatLabel;
} // namespace Ui

namespace PlumaMusic {

// The screen of the Music section. Empty for now: the section's title
// over the window's background; its content comes with the section's
// later tasks.
class Widget final : public Ui::RpWidget {
public:
	explicit Widget(QWidget *parent);

private:
	const not_null<Ui::FlatLabel*> _title;

};

} // namespace PlumaMusic
