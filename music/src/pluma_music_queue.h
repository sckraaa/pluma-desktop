/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "pluma_music/pluma_music_cover.h"
#include "pluma_music/pluma_music_player.h"
#include "ui/widgets/scroll_area.h"
#include "ui/rp_widget.h"

namespace Ui {
class PopupMenu;
} // namespace Ui

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

class InkButton;

// What plays next: a press jumps there, a row is dragged to another place or
// taken away. The music of a chat is shown as it goes there and is not
// changed from here.
class QueuePane final : public Ui::RpWidget {
public:
	QueuePane(
		QWidget *parent,
		not_null<Window::SessionController*> controller);
	~QueuePane();

protected:
	void resizeEvent(QResizeEvent *e) override;
	void paintEvent(QPaintEvent *e) override;

private:
	class Inner;

	void refresh();
	void updateButtons();

	const not_null<Window::SessionController*> _controller;
	const not_null<Player*> _player;
	const object_ptr<InkButton> _shuffle;
	const object_ptr<InkButton> _repeat;
	const object_ptr<InkButton> _autoplay;
	const object_ptr<Ui::ScrollArea> _scroll;
	Inner *_inner = nullptr;
	QString _about;
	QString _empty;

};

} // namespace PlumaMusic
