/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "pluma_music/pluma_music_cover.h"

namespace Ui {
class AbstractButton;
class RpWidget;
class VerticalLayout;
} // namespace Ui

namespace PlumaMusic {

// The rows the screens of the section are made of, besides the tracks and the
// shelves.

struct CoverRowDescriptor {
	Cover cover;
	bool round = false;
	QString title;
	QString subtitle;
};
// A picture, a name and what it is.
not_null<Ui::AbstractButton*> AddCoverRow(
	not_null<Ui::VerticalLayout*> container,
	not_null<Main::Session*> session,
	CoverRowDescriptor descriptor);
// An icon and a text.
not_null<Ui::AbstractButton*> AddIconRow(
	not_null<Ui::VerticalLayout*> container,
	rpl::producer<QString> text,
	const style::icon &icon);
// The title of a part of a screen; with open the whole of it opens the rest.
void AddShelfTitle(
	not_null<Ui::VerticalLayout*> container,
	rpl::producer<QString> text,
	Fn<void()> open = nullptr);
not_null<Ui::RpWidget*> AddLoading(
	not_null<Ui::VerticalLayout*> container);
// What a screen without content says.
void AddMessage(
	not_null<Ui::VerticalLayout*> container,
	const QString &title,
	const QString &about = QString(),
	const QString &button = QString(),
	Fn<void()> clicked = nullptr);

} // namespace PlumaMusic
