/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "pluma_music/pluma_music_session.h"
#include "ui/effects/animations.h"
#include "ui/text/text.h"
#include "ui/widgets/scroll_area.h"
#include "ui/rp_widget.h"

namespace PlumaMusic {

// The text of a track, which goes with the music: the line that sounds is
// bright and near the top, a press on a line goes to it.
class LyricsPane final : public Ui::RpWidget {
public:
	LyricsPane(QWidget *parent, not_null<Music*> music);
	~LyricsPane();

	void setTrack(TrackId id);
	void setPosition(crl::time position);
	[[nodiscard]] rpl::producer<crl::time> seeks() const;

protected:
	void resizeEvent(QResizeEvent *e) override;
	void paintEvent(QPaintEvent *e) override;

private:
	class Inner;

	void load();
	void showLines(const Lyrics &lyrics);
	void follow(anim::type animated);

	const not_null<Music*> _music;
	const object_ptr<Ui::ScrollArea> _scroll;
	Inner *_inner = nullptr;
	TrackId _id = 0;
	Music::RequestId _requestId = 0;
	bool _loading = false;
	QString _message;
	bool _failed = false;
	// The person scrolls the text themselves: it does not run away.
	crl::time _touchedAt = 0;
	Ui::Animations::Simple _scrollAnimation;
	rpl::event_stream<crl::time> _seeks;

};

} // namespace PlumaMusic
