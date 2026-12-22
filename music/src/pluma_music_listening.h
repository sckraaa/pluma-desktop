/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/timer.h"
#include "base/weak_ptr.h"
#include "mtproto/sender.h"
#include "pluma_music/pluma_music_types.h"

class UserData;

namespace Info::Profile {
class MusicButton;
} // namespace Info::Profile

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

class Music;

// What people listen to now, as far as they let the person see it. The server
// tells of a change (updatePlumaUserListening) and answers for those who are
// on the screen; a state is over at its time even if nothing more comes.
class Listening final : public base::has_weak_ptr {
public:
	explicit Listening(not_null<Music*> music);
	~Listening();

	void apply(const MTPPlumaUserListening &data);

	// Null when nothing is known. The user is on the screen: their state is
	// asked for if it was not lately.
	[[nodiscard]] const Track *track(not_null<UserData*> user);
	// "listening to Performer - Title" of the title of a chat, or empty.
	[[nodiscard]] QString status(not_null<UserData*> user);
	[[nodiscard]] rpl::producer<not_null<UserData*>> changes() const;
	[[nodiscard]] rpl::producer<std::optional<Track>> trackValue(
		not_null<UserData*> user);

private:
	struct State {
		Track track;
		TimeId expires = 0;
	};

	void changed(not_null<UserData*> user);
	void want(not_null<UserData*> user);
	void request();
	void checkExpired();
	void setupSelf();

	const not_null<Music*> _music;
	MTP::Sender _api;

	base::flat_map<UserId, State> _states;
	base::flat_map<UserId, crl::time> _asked;
	base::flat_set<not_null<UserData*>> _wanted;
	mtpRequestId _requestId = 0;
	base::Timer _requestTimer;
	base::Timer _expireTimer;

	// The person's own is known here, and shown as the others see it.
	std::optional<Track> _self;
	bool _selfSetUp = false;
	bool _selfHidden = false;

	rpl::event_stream<not_null<UserData*>> _changes;
	rpl::lifetime _lifetime;

};

// Three bars of a playing track; phase in milliseconds moves them.
void PaintBars(
	QPainter &p,
	QRect rect,
	const QColor &color,
	crl::time phase = 0);

// The title of a chat: the bars before the status move, a frame at a time;
// the width they take.
inline constexpr auto kBarsFrame = crl::time(80);
int PaintStatusBars(QPainter &p, int left, int top);

// The mark by the name in the list of chats; no width when there is none.
[[nodiscard]] int ListeningMarkWidth(not_null<UserData*> user);
void PaintListeningMark(QPainter &p, QPoint position, bool active);

// The strip in a profile: the track that plays now, a press plays it here.
void SetupListeningPill(
	not_null<Info::Profile::MusicButton*> pill,
	not_null<Window::SessionController*> controller,
	not_null<UserData*> user);

} // namespace PlumaMusic
