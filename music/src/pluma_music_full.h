/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/timer.h"
#include "pluma_music/pluma_music_cover.h"
#include "pluma_music/pluma_music_player.h"
#include "ui/layers/layer_widget.h"
#include "ui/widgets/shadow.h"

namespace Ui {
class PopupMenu;
} // namespace Ui

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

class InkButton;
class Line;
class LyricsPane;
class QueuePane;

// What is open beside the cover, or in place of it in a narrow window.
enum class PlayerPane {
	None,
	Lyrics,
	Queue,
};

// Without a pane a wide window opens with what plays next beside the cover
// and a narrow one with the cover alone.
void ShowPlayer(
	not_null<Window::SessionController*> controller,
	std::optional<PlayerPane> pane = std::nullopt);

// The player of the section over the whole window: the cover, the line, the
// buttons, and beside them the text of the song or what plays next. The bars
// of the pages and of the chats are the same player in one line.
class PlayerLayer final : public Ui::LayerWidget {
public:
	PlayerLayer(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		std::optional<PlayerPane> pane);
	~PlayerLayer();

	void parentResized() override;
	bool closeByOutsideClick() const override;

protected:
	void resizeEvent(QResizeEvent *e) override;
	void paintEvent(QPaintEvent *e) override;
	void keyPressEvent(QKeyEvent *e) override;
	void mouseDoubleClickEvent(QMouseEvent *e) override;
	void doSetInnerFocus() override;

private:
	void setupButtons();
	void refresh();
	void refreshPosition();
	void refreshDownload();
	void togglePane(PlayerPane pane);
	void applyPane();
	void openClip();
	void watchClip(not_null<DocumentData*> document);
	void openClipViewer();
	void updateFor(QRect rect);
	[[nodiscard]] QRect pictureRect() const;
	bool paintClip(QPainter &p);
	void paintSeekMark(QPainter &p);
	void paintMoving(
		QPainter &p,
		const QString &text,
		const style::font &font,
		int top);
	void requestClip(TrackId id, crl::time till, bool viewer);
	void cancelClip();
	void seekBy(crl::time by);
	void askAbout(TrackId id);
	void showMenu();
	void updateLayout();
	void validateBackdrop();
	[[nodiscard]] bool wide() const;
	[[nodiscard]] QString statusText() const;

	const not_null<Window::SessionController*> _controller;
	const not_null<Music*> _music;
	const not_null<Player*> _player;
	Covers _covers;
	const Ui::BoxShadow _coverShadow;
	std::optional<Track> _track;

	const object_ptr<InkButton> _back;
	const object_ptr<InkButton> _forward;
	const object_ptr<InkButton> _heart;
	const object_ptr<InkButton> _more;
	const object_ptr<Line> _line;
	const object_ptr<InkButton> _previous;
	const object_ptr<InkButton> _play;
	const object_ptr<InkButton> _next;
	const object_ptr<Line> _volume;
	const object_ptr<InkButton> _lyricsButton;
	const object_ptr<InkButton> _clipButton;
	const object_ptr<InkButton> _downloadButton;
	const object_ptr<InkButton> _queueButton;
	object_ptr<LyricsPane> _lyrics = { nullptr };
	object_ptr<QueuePane> _queue = { nullptr };

	const std::optional<PlayerPane> _wanted;
	bool _unsized = true; // The pane is chosen by the first width.
	PlayerPane _pane = PlayerPane::None;
	QRect _coverRect;
	QRect _pictureArea; // What a wide picture may take around the cover.
	QRect _titleRect;
	QRect _volumeRow;
	// A name longer than its place moves through it.
	Ui::Animations::Basic _moving;
	crl::time _movingSince = 0;
	Ui::Animations::Simple _seekMark;
	bool _seekMarkForward = false;
	QImage _backdrop;
	qint64 _backdropKey = 0;
	bool _backdropNight = false;
	bool _closing = false;

	Music::RequestId _clipRequestId = 0;
	TrackId _clipFor = 0;
	base::Timer _clipRetry;
	Fn<void()> _clipAgain;
	Music::RequestId _askRequestId = 0;
	TrackId _askedAbout = 0;
	base::Timer _askTimer;
	base::unique_qptr<Ui::PopupMenu> _menu;

};

} // namespace PlumaMusic
