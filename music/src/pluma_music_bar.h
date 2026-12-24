/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/object_ptr.h"
#include "pluma_music/pluma_music_cover.h"
#include "pluma_music/pluma_music_ink.h"
#include "pluma_music/pluma_music_line.h"
#include "pluma_music/pluma_music_player.h"
#include "ui/rp_widget.h"

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

// The player in one line at the bottom of a page beside the chats list, on
// glass over it. A press opens the full player. It says too that a track is
// still prepared or did not start.
class Bar final : public Ui::RpWidget {
public:
	Bar(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		not_null<QWidget*> source);
	~Bar();

	// Whether there is a track to show.
	[[nodiscard]] bool needed() const;
	[[nodiscard]] rpl::producer<bool> neededValue() const;

	QAccessible::Role accessibilityRole() override;
	QString accessibilityName() override;

protected:
	int resizeGetHeight(int newWidth) override;
	void paintEvent(QPaintEvent *e) override;
	void mousePressEvent(QMouseEvent *e) override;
	void mouseReleaseEvent(QMouseEvent *e) override;

private:
	void setupButtons();
	void refresh();
	void refreshPosition();
	void updateLayout(int width);
	[[nodiscard]] QString secondText() const;
	void step(int by);

	const not_null<Window::SessionController*> _controller;
	const not_null<Music*> _music;
	const not_null<Player*> _player;
	const not_null<QWidget*> _source;
	Covers _covers;
	std::optional<Track> _track;
	Player::State _state;
	rpl::variable<bool> _needed = false;

	const object_ptr<InkButton> _previous;
	const object_ptr<InkButton> _play;
	const object_ptr<InkButton> _next;
	const object_ptr<Line> _line;
	const object_ptr<InkButton> _heart;
	const object_ptr<InkButton> _lyrics;
	const object_ptr<InkButton> _queue;
	const object_ptr<InkButton> _share;
	QRect _coverRect;
	QRect _textRect;
	bool _pressed = false;
	bool _resting = false; // Nothing plays: where the account stopped.

};

// The cover of a track of the section in the app's own bar over the chats.
class ChatsBarCover final : public Ui::RpWidget {
public:
	explicit ChatsBarCover(QWidget *parent);
	~ChatsBarCover();

	// Hides itself when it is not a track of the section.
	void showFor(const AudioMsgId &id);

protected:
	void paintEvent(QPaintEvent *e) override;

private:
	Main::Session *_session = nullptr;
	std::unique_ptr<Covers> _covers;
	Cover _cover;

};

} // namespace PlumaMusic
