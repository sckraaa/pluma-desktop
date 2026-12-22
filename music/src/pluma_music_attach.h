/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

namespace Api {
struct SendAction;
} // namespace Api

namespace Ui {
class GenericBox;
} // namespace Ui

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

// Music under the paperclip: what plays now, what was heard, the library and
// the search, in one small window. A press sends at once; a long press, a
// press with Ctrl or the menu chooses several, which are sent in their order
// with a text. The files of the computer have the app's own window for music,
// opened from here.
void AttachBox(
	not_null<Ui::GenericBox*> box,
	not_null<Window::SessionController*> controller,
	not_null<PeerData*> peer,
	Fn<Api::SendAction()> actionFactory,
	Fn<void()> chooseFiles);

// It stands second there, after the photos.
[[nodiscard]] bool CanAttach(
	not_null<Window::SessionController*> controller,
	not_null<PeerData*> peer);

} // namespace PlumaMusic
