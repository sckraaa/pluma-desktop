/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/object_ptr.h"

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

class Widget;

// The entry of the Music section (ADR 0077 of the Pluma server): what a
// window of an account opens to show the section. Nothing opens it yet;
// the place of News is the section's later (task 145 of the server
// repository), behind the server's pluma_music.
class Section final {
public:
	explicit Section(not_null<Window::SessionController*> controller);

	[[nodiscard]] not_null<Window::SessionController*> controller() const;

	// The section's screen, a child of parent.
	[[nodiscard]] object_ptr<Widget> createWidget(
		not_null<QWidget*> parent) const;

private:
	const not_null<Window::SessionController*> _controller;

};

} // namespace PlumaMusic
