/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "data/data_msg_id.h"
#include "pluma_music/pluma_music_types.h"
#include "ui/wrap/vertical_layout.h"

class HistoryItem;

namespace Api {
struct SendAction;
} // namespace Api

namespace Main {
class SessionShow;
} // namespace Main

namespace Ui {
class BoxContent;
class Checkbox;
} // namespace Ui

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

class Line;
class Music;

using ShareItem = std::variant<Track, Album, Playlist>;

struct SendItem {
	ShareItem item;
	TimeId startFrom = 0; // Of a track, none if zero.
};

// Sends things of the section to a chat one after another, so that they stand
// there in this order, and the text after them.
void SendMusic(
	std::shared_ptr<Main::SessionShow> show,
	const Api::SendAction &action,
	std::vector<SendItem> items,
	TextWithTags text = {});
[[nodiscard]] bool CanSendMusic(not_null<PeerData*> peer);

[[nodiscard]] QString ShareItemTitle(const ShareItem &item);

// "Start at 1:12" of one track, before it is sent to a known chat; button is
// what the window does with the moment.
void ShowMoment(
	std::shared_ptr<Main::SessionShow> show,
	const Track &track,
	std::optional<TimeId> chosen,
	rpl::producer<QString> button,
	Fn<void(TimeId)> done);

// The app's window "Share to", for a track with the line of its timecode.
void ShowShare(
	std::shared_ptr<Main::SessionShow> show,
	ShareItem item);

// The track the bar over the chats shows.
[[nodiscard]] bool CanShareCurrent(
	not_null<Window::SessionController*> controller);
void ShareCurrent(not_null<Window::SessionController*> controller);

// The same window for a message with a track, which is forwarded as any
// message is: with the timecode it had, or another one. Null for others.
base::weak_qptr<Ui::BoxContent> ShowForward(
	std::shared_ptr<Main::SessionShow> show,
	const MessageIdsList &ids,
	Fn<void()> done = nullptr);

// "Start at" with the line of the player under it. Moving the line turns it
// on and is heard, and what played before comes back when the widget goes.
class MomentPicker final : public Ui::VerticalLayout {
public:
	MomentPicker(
		QWidget *parent,
		not_null<Music*> music,
		const Track &track,
		std::optional<TimeId> chosen,
		TimeId suggested);
	~MomentPicker();

	// None when the whole track is sent.
	[[nodiscard]] std::optional<TimeId> moment() const;

private:
	void setupLine();
	void moveTo(TimeId moment);

	const not_null<Music*> _music;
	const Track _track;
	Ui::Checkbox *_enabled = nullptr;
	rpl::variable<TimeId> _moment = 0;
	bool _tried = false;

};

} // namespace PlumaMusic
