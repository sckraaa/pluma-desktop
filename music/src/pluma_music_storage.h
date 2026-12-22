/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

namespace Ui {
class VerticalLayout;
} // namespace Ui

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

// The downloaded music in the settings of the local storage: how much of it
// is here, how much may be, and its deletion. The cleaning of the cache above
// it leaves it alone.
void FillStorage(
	not_null<Ui::VerticalLayout*> container,
	not_null<Window::SessionController*> controller);

} // namespace PlumaMusic
