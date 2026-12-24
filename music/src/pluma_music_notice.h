/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/object_ptr.h"
#include "base/timer.h"
#include "pluma_music/pluma_music_cover.h"
#include "pluma_music/pluma_music_player.h"
#include "ui/effects/radial_animation.h"
#include "ui/widgets/buttons.h"
#include "ui/rp_widget.h"

namespace PlumaMusic {

// The strip at the bottom of the section while the chosen track is not
// playing yet or did not start, and where the account stopped listening while
// nothing plays. A track that plays has the app's own bar over the chats.
class Notice final : public Ui::RpWidget {
public:
	// elsewhere says that another strip of the window shows the same.
	Notice(
		QWidget *parent,
		not_null<Music*> music,
		Fn<bool()> elsewhere = nullptr);
	~Notice();

	// After the section showed all of its children.
	void refresh();

	QString accessibilityName() override;
	QAccessible::Role accessibilityRole() override;

protected:
	int resizeGetHeight(int newWidth) override;
	void paintEvent(QPaintEvent *e) override;

private:
	void apply(Player::State state);
	void showNow();
	[[nodiscard]] QString statusText() const;

	const not_null<Music*> _music;
	const Fn<bool()> _elsewhere;
	Player::State _state;
	std::optional<Track> _track;
	bool _resting = false;
	Covers _covers;
	Ui::InfiniteRadialAnimation _loading;
	const object_ptr<Ui::IconButton> _cancel;
	const object_ptr<Ui::LinkButton> _retry;
	base::Timer _showTimer;

};

} // namespace PlumaMusic
