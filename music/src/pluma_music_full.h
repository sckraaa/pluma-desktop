/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/timer.h"
#include "pluma_music/pluma_music_cover.h"
#include "pluma_music/pluma_music_player.h"
#include "window/section_memento.h"
#include "window/section_widget.h"

namespace Ui {
class PopupMenu;
} // namespace Ui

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

void ShowPlayer(not_null<Window::SessionController*> controller);

class PlayerMemento final : public Window::SectionMemento {
public:
	explicit PlayerMemento(PlayerPane pane = PlayerPane::None);

	object_ptr<Window::SectionWidget> createWidget(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		Window::Column column,
		const QRect &geometry) override;

private:
	const PlayerPane _pane = PlayerPane::None;

};

// The player of the section in the place of a chat: the cover, the line, the
// buttons, and beside them the text of the song or what plays next. The bar
// over the chats is the same player in one line.
class PlayerSection final : public Window::SectionWidget {
public:
	PlayerSection(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		PlayerPane pane);
	~PlayerSection();

	bool showInternal(
		not_null<Window::SectionMemento*> memento,
		const Window::SectionShow &params) override;
	bool sameTypeAs(not_null<Window::SectionMemento*> memento) override;
	std::shared_ptr<Window::SectionMemento> createMemento() override;

	bool floatPlayerHandleWheelEvent(QEvent *e) override;
	QRect floatPlayerAvailableRect() override;

protected:
	void resizeEvent(QResizeEvent *e) override;
	void paintEvent(QPaintEvent *e) override;
	void keyPressEvent(QKeyEvent *e) override;
	void doSetInnerFocus() override;
	void showFinishedHook() override;

private:
	void setupButtons();
	void refresh();
	void refreshPosition();
	void refreshDownload();
	void togglePane(PlayerPane pane);
	void applyPane();
	void openClip();
	void requestClip(TrackId id, crl::time till);
	void cancelClip();
	void askAbout(TrackId id);
	void showMenu();
	void updateLayout();
	void validateBackdrop();
	[[nodiscard]] bool wide() const;
	[[nodiscard]] QString statusText() const;

	const not_null<Music*> _music;
	const not_null<Player*> _player;
	Covers _covers;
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

	PlayerPane _pane = PlayerPane::None;
	QRect _coverRect;
	QRect _titleRect;
	QRect _volumeRow;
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
