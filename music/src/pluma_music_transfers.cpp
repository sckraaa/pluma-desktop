/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_transfers.h"

#include "base/qthelp_url.h"
#include "core/application.h"
#include "core/file_utilities.h"
#include "main/main_account.h"
#include "main/main_domain.h"
#include "main/main_session.h"
#include "ui/layers/show.h"

#include <QtCore/QFile>
#include <QtCore/QFileInfo>
#include <QtCore/QUrl>

namespace PlumaMusic {
namespace {

// How often the lists on their way are asked for.
constexpr auto kInterval = crl::time(3000);
// The server draws the cover of a playlist a little after its last track came;
// it is asked for this many times.
constexpr auto kCoverTries = 5;
// The most the server reads of a file.
constexpr auto kMaxFile = 32 * 1024 * 1024;

} // namespace

Transfers::Transfers(not_null<Music*> music)
: _music(music)
, _timer([=] { load(); })
, _signInTimer([=] {
	_signInRequestId = _music->requestSignIn(_signInId, [=](
			SignIn signIn) {
		_signInRequestId = 0;
		follow(signIn);
	}, [=](Error error) {
		_signInRequestId = 0;
		if (error == Error::NoSignIn) {
			finishSignIn(SignIn::Failure::Failed);
		} else {
			followLater();
		}
	});
}) {
}

Transfers::~Transfers() = default;

const Transfers::State &Transfers::state() const {
	return _state;
}

rpl::producer<> Transfers::changes() const {
	return _changes.events();
}

void Transfers::changed() {
	_changes.fire({});
}

void Transfers::watch(rpl::lifetime &lifetime) {
	++_watchers;
	lifetime.add(crl::guard(this, [=] {
		if (!--_watchers) {
			_timer.cancel();
		}
	}));
	load();
	loadServices();
}

void Transfers::loadServices() {
	if (_servicesRequested) {
		return;
	}
	_servicesRequested = true;
	_music->requestSignInServices([=](std::vector<QString> services) {
		_servicesRequested = !services.empty();
		if (_state.services != services) {
			_state.services = std::move(services);
			changed();
		}
	});
}

void Transfers::load() {
	if (_requestId) {
		return;
	}
	_timer.cancel();
	_requestId = _music->requestTransfers([=](std::vector<Transfer> list) {
		_requestId = 0;
		arrived(std::move(list));
	}, [=](Error) {
		_requestId = 0;
		loadLater();
	});
}

void Transfers::loadLater() {
	if (_watchers > 0) {
		_timer.callOnce(kInterval);
	}
}

void Transfers::arrived(std::vector<Transfer> list) {
	auto moved = 0;
	auto going = false;
	auto bare = false;
	for (const auto &transfer : list) {
		moved += transfer.moved;
		going = going || !transfer.done;
		bare = bare || (transfer.moved > 0
			&& transfer.playlist
			&& !transfer.playlist->cover);
	}
	_state.list = std::move(list);
	_state.loaded = true;
	const auto before = std::exchange(_moved, moved);
	if (before >= 0 && moved > before) {
		_music->applyLibraryUpdate();
	}
	if (going) {
		_coverTry = 0;
		loadLater();
	} else if (bare && _coverTry < kCoverTries) {
		++_coverTry;
		loadLater();
	}
	changed();
}

auto Transfers::startDone(Fn<void()> done) {
	return [=](std::vector<Transfer> list) {
		_state.sending = false;
		_coverTry = 0;
		arrived(std::move(list));
		_music->applyLibraryUpdate();
		if (done) {
			done();
		}
	};
}

Fn<void(Error)> Transfers::startFail(std::shared_ptr<Ui::Show> show) {
	return [=](Error error) {
		_state.sending = false;
		changed();
		show->showToast(TransferErrorText(error));
	};
}

void Transfers::start(
		const QString &link,
		std::shared_ptr<Ui::Show> show,
		Fn<void()> done) {
	if (_state.sending) {
		return;
	}
	_state.sending = true;
	changed();
	_music->startTransfer(link, startDone(std::move(done)), startFail(show));
}

void Transfers::startFile(
		const QString &path,
		std::shared_ptr<Ui::Show> show) {
	if (_state.sending) {
		return;
	}
	auto file = QFile(path);
	const auto size = file.size();
	const auto bytes = (size > 0
		&& size <= kMaxFile
		&& file.open(QIODevice::ReadOnly))
		? file.readAll()
		: QByteArray();
	if (bytes.isEmpty()) {
		show->showToast(TransferErrorText(Error::BadFile));
		return;
	}
	_state.sending = true;
	changed();
	_music->startTransfer(
		QFileInfo(path).fileName(),
		bytes,
		startDone(nullptr),
		startFail(show));
}

void Transfers::remove(int64 id, std::shared_ptr<Ui::Show> show) {
	_music->deleteTransfer(id, [=] {
		load();
	}, [=](Error error) {
		show->showToast(ActionErrorText(error));
		load();
	});
}

void Transfers::signIn(
		const QString &service,
		std::shared_ptr<Ui::Show> show) {
	if (!_state.signingIn.isEmpty()) {
		return;
	}
	_state.signingIn = service;
	_signInShow = std::move(show);
	changed();
	_signInRequestId = _music->startSignIn(service, [=](SignIn signIn) {
		_signInRequestId = 0;
		_signInId = signIn.id;
		// The services do not let their sign-in into an app's own view, and
		// nobody but the browser sees the password.
		File::OpenUrl(u"https://oauth.sckra.dev/music/start/"_q
			+ QString::fromLatin1(QUrl::toPercentEncoding(signIn.id)));
	}, [=](Error error) {
		_signInRequestId = 0;
		const auto show = _signInShow;
		cancelSignIn();
		if (show) {
			show->showToast(TransferErrorText(error));
		}
	});
}

void Transfers::cancelSignIn() {
	_music->cancel(base::take(_signInRequestId));
	_signInTimer.cancel();
	_signInId = QString();
	_signInShow = nullptr;
	_state.signingIn = QString();
	_state.reading = false;
	changed();
}

bool Transfers::signedIn(const QString &id, const QString &ticket) {
	if (id.isEmpty() || id != _signInId || _state.reading) {
		return false;
	} else if (ticket.isEmpty()) {
		// They refused; the page has said so.
		cancelSignIn();
		return true;
	}
	_state.reading = true;
	changed();
	_signInRequestId = _music->finishSignIn(id, ticket, [=](SignIn signIn) {
		_signInRequestId = 0;
		follow(signIn);
	}, [=](Error) {
		_signInRequestId = 0;
		finishSignIn(SignIn::Failure::Failed);
	});
	return true;
}

void Transfers::follow(const SignIn &signIn) {
	if (signIn.done) {
		finishSignIn(signIn.failure);
		_music->applyLibraryUpdate();
		load();
	} else {
		followLater();
	}
}

void Transfers::followLater() {
	_signInTimer.callOnce(kInterval);
}

void Transfers::finishSignIn(SignIn::Failure failure) {
	const auto show = _signInShow;
	cancelSignIn();
	if (show && failure != SignIn::Failure::None) {
		show->showToast(SignInFailureText(failure));
	}
}

bool SignedInByLink(const QString &query) {
	const auto params = qthelp::url_parse_params(
		query,
		qthelp::UrlParamNameTransform::ToLower);
	const auto id = params.value(u"id"_q);
	const auto ticket = params.value(u"ticket"_q);
	for (const auto &[index, account] : Core::App().domain().accounts()) {
		// It is of the account that began it, whichever is shown now.
		if (account->sessionExists()
			&& account->session().plumaMusic().transfers().signedIn(
				id,
				ticket)) {
			break;
		}
	}
	return true;
}

} // namespace PlumaMusic
