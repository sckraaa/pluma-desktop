/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_section.h"

#include "pluma_music/pluma_music_widget.h"

namespace PlumaMusic {

Section::Section(not_null<Window::SessionController*> controller)
: _controller(controller) {
}

not_null<Window::SessionController*> Section::controller() const {
	return _controller;
}

object_ptr<Widget> Section::createWidget(not_null<QWidget*> parent) const {
	return object_ptr<Widget>(parent.get());
}

} // namespace PlumaMusic
