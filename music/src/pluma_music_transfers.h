/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/timer.h"
#include "base/weak_ptr.h"
#include "pluma_music/pluma_music_session.h"

namespace Ui {
class Show;
} // namespace Ui

namespace PlumaMusic {

// The lists the person moves from other services: by a link, by a file, or the
// whole library after a sign-in on the service's own page in the browser. The
// server moves them; they are asked for again while one of them is on its way
// and its page is there.
class Transfers final : public base::has_weak_ptr {
public:
	struct State {
		std::vector<Transfer> list;
		bool loaded = false;
		bool sending = false;
		// The services the server has a sign-in to, and the one the person
		// signs in to or whose library is being read.
		std::vector<QString> services;
		QString signingIn;
		bool reading = false;
	};

	explicit Transfers(not_null<Music*> music);
	~Transfers();

	[[nodiscard]] const State &state() const;
	[[nodiscard]] rpl::producer<> changes() const;
	// While somebody watches the lists are kept fresh.
	void watch(rpl::lifetime &lifetime);

	void start(
		const QString &link,
		std::shared_ptr<Ui::Show> show,
		Fn<void()> done);
	void startFile(const QString &path, std::shared_ptr<Ui::Show> show);
	void remove(int64 id, std::shared_ptr<Ui::Show> show);

	void signIn(const QString &service, std::shared_ptr<Ui::Show> show);
	void cancelSignIn();
	// The page of the sign-in gave the way back to the app. False when it is
	// not the sign-in this account waits for.
	bool signedIn(const QString &id, const QString &ticket);

private:
	void load();
	void loadLater();
	void loadServices();
	void arrived(std::vector<Transfer> list);
	void changed();
	[[nodiscard]] auto startDone(Fn<void()> done);
	[[nodiscard]] Fn<void(Error)> startFail(std::shared_ptr<Ui::Show> show);
	void follow(const SignIn &signIn);
	void followLater();
	void finishSignIn(SignIn::Failure failure);

	const not_null<Music*> _music;
	State _state;
	int _watchers = 0;
	int _moved = -1;
	int _coverTry = 0;
	base::Timer _timer;
	Music::RequestId _requestId = 0;
	bool _servicesRequested = false;

	QString _signInId;
	std::shared_ptr<Ui::Show> _signInShow;
	Music::RequestId _signInRequestId = 0;
	base::Timer _signInTimer;

	rpl::event_stream<> _changes;

};

// The page of a sign-in opened the app back: plm://musicsignin?id=...&ticket=...
bool SignedInByLink(const QString &query);

} // namespace PlumaMusic
