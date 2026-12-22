/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

class HistoryItem;

namespace Overview::Layout {
class Delegate;
class ItemBase;
} // namespace Overview::Layout

namespace Ui {
class PopupMenu;
} // namespace Ui

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

// The places of a chat where a message with music is more than its bubble.

// A row of the shared music of a chat; null for a message without a track.
[[nodiscard]] std::unique_ptr<Overview::Layout::ItemBase> CreateSharedTrack(
	not_null<Overview::Layout::Delegate*> delegate,
	not_null<HistoryItem*> item);

[[nodiscard]] bool IsTrackMessage(const HistoryItem *item);
[[nodiscard]] bool IsMusicMessage(const HistoryItem *item);

// "Music" in the menu of such a message: what a row of the section offers.
void AddMessageActions(
	not_null<Ui::PopupMenu*> menu,
	not_null<Window::SessionController*> controller,
	HistoryItem *item);

} // namespace PlumaMusic
