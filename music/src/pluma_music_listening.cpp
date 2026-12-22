/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_listening.h"

#include "api/api_user_privacy.h"
#include "apiwrap.h"
#include "base/unixtime.h"
#include "data/data_session.h"
#include "data/data_user.h"
#include "history/history.h"
#include "info/profile/info_profile_music_button.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "pluma_music/pluma_music_full.h"
#include "pluma_music/pluma_music_media.h"
#include "pluma_music/pluma_music_player.h"
#include "pluma_music/pluma_music_section.h"
#include "ui/text/format_song_name.h"
#include "ui/painter.h"
#include "window/window_session_controller.h"
#include "styles/style_chat.h"
#include "styles/style_dialogs.h"
#include "styles/style_pluma_music.h"

namespace PlumaMusic {
namespace {

// The server takes a hundred people once in two seconds.
constexpr auto kRequestDelay = crl::time(400);
constexpr auto kRequestEvery = crl::time(2500);
constexpr auto kRequestLimit = 100;
// Between, the changes come by themselves.
constexpr auto kAskAgain = 5 * 60 * crl::time(1000);

} // namespace

Listening::Listening(not_null<Music*> music)
: _music(music)
, _api(&music->session().mtp())
, _requestTimer([=] { request(); })
, _expireTimer([=] { checkExpired(); }) {
}

Listening::~Listening() = default;

void Listening::apply(const MTPPlumaUserListening &data) {
	const auto &fields = data.data();
	const auto userId = UserId(fields.vuser_id());
	const auto user = _music->session().data().userLoaded(userId);
	if (!user) {
		return;
	}
	_asked[userId] = crl::now();
	const auto track = fields.vtrack();
	const auto expires = TimeId(fields.vexpires().v);
	const auto i = _states.find(userId);
	if (track && expires > base::unixtime::now()) {
		auto parsed = ParseTrack(&_music->session().data(), *track);
		const auto same = (i != end(_states))
			&& (i->second.track.id == parsed.id);
		_states[userId] = State{ std::move(parsed), expires };
		checkExpired();
		if (same) {
			return;
		}
	} else if (i != end(_states)) {
		_states.erase(i);
	} else {
		return;
	}
	changed(user);
}

void Listening::changed(not_null<UserData*> user) {
	_changes.fire_copy(user);
	// The mark in the list of chats.
	if (const auto history = user->owner().historyLoaded(user)) {
		history->updateChatListEntry();
	}
}

const Track *Listening::track(not_null<UserData*> user) {
	if (user->isSelf()) {
		setupSelf();
		return (_self && !_selfHidden) ? &*_self : nullptr;
	}
	want(user);
	const auto i = _states.find(peerToUser(user->id));
	return (i != end(_states) && i->second.expires > base::unixtime::now())
		? &i->second.track
		: nullptr;
}

QString Listening::status(not_null<UserData*> user) {
	const auto now = user->isSelf() ? nullptr : track(user);
	return now
		? (tr::lng_pluma_music_listening_to(tr::now)
			+ ' '
			+ SongName(now->performer, now->title))
		: QString();
}

rpl::producer<not_null<UserData*>> Listening::changes() const {
	return _changes.events();
}

rpl::producer<std::optional<Track>> Listening::trackValue(
		not_null<UserData*> user) {
	const auto now = [=] {
		const auto now = track(user);
		return now ? std::make_optional(*now) : std::nullopt;
	};
	return rpl::single(now()) | rpl::then(changes(
	) | rpl::filter([=](not_null<UserData*> changed) {
		return (changed == user);
	}) | rpl::map(now));
}

void Listening::want(not_null<UserData*> user) {
	if (user->isBot()
		|| user->isServiceUser()
		|| !Available(&_music->session())) {
		return;
	}
	const auto id = peerToUser(user->id);
	const auto i = _asked.find(id);
	if (i != end(_asked) && crl::now() - i->second < kAskAgain) {
		return;
	}
	_asked[id] = crl::now();
	_wanted.emplace(user);
	if (!_requestId && !_requestTimer.isActive()) {
		_requestTimer.callOnce(kRequestDelay);
	}
}

void Listening::request() {
	if (_requestId || _wanted.empty()) {
		return;
	}
	auto users = QVector<MTPInputUser>();
	auto ids = std::vector<UserId>();
	while (!_wanted.empty() && int(users.size()) < kRequestLimit) {
		const auto user = *_wanted.begin();
		_wanted.erase(_wanted.begin());
		users.push_back(user->inputUser());
		ids.push_back(peerToUser(user->id));
	}
	const auto finish = [=] {
		_requestId = 0;
		if (!_wanted.empty()) {
			_requestTimer.callOnce(kRequestEvery);
		}
	};
	_requestId = _api.request(MTPplumaMusic_GetListening(
		MTP_vector<MTPInputUser>(users)
	)).done([=](const MTPVector<MTPPlumaUserListening> &result) {
		for (const auto &entry : result.v) {
			apply(entry);
		}
		finish();
	}).fail([=](const MTP::Error &error) {
		LOG(("Music Error: getListening failed: %1").arg(error.type()));
		// Asked again when they are painted next.
		for (const auto id : ids) {
			_asked.remove(id);
		}
		finish();
	}).send();
}

void Listening::checkExpired() {
	const auto now = base::unixtime::now();
	auto nearest = TimeId();
	auto over = std::vector<UserId>();
	for (const auto &[id, state] : _states) {
		if (state.expires <= now) {
			over.push_back(id);
		} else if (!nearest || state.expires < nearest) {
			nearest = state.expires;
		}
	}
	for (const auto id : over) {
		_states.remove(id);
		if (const auto user = _music->session().data().userLoaded(id)) {
			changed(user);
		}
	}
	if (nearest) {
		_expireTimer.callOnce((nearest - now) * crl::time(1000) + 1);
	} else {
		_expireTimer.cancel();
	}
}

void Listening::setupSelf() {
	if (_selfSetUp || !Available(&_music->session())) {
		return;
	}
	_selfSetUp = true;
	const auto fire = [=] {
		_changes.fire(_music->session().user());
	};
	const auto player = &_music->player();
	player->stateValue() | rpl::map([=](Player::State state) {
		return (state.status == Player::Status::Playing && !player->trying())
			? player->listened()
			: std::nullopt;
	}) | rpl::on_next([=](std::optional<Track> track) {
		const auto was = _self ? _self->id : TrackId();
		const auto now = track ? track->id : TrackId();
		_self = std::move(track);
		if (was != now) {
			crl::on_main(this, fire);
		}
	}, _lifetime);

	using Key = Api::UserPrivacy::Key;
	using Option = Api::UserPrivacy::Option;
	auto &privacy = _music->session().api().userPrivacy();
	privacy.reload(Key::PlumaListening);
	privacy.value(Key::PlumaListening) | rpl::on_next([=](
			const Api::UserPrivacy::Rule &rule) {
		const auto hidden = (rule.option == Option::Nobody)
			&& rule.always.peers.empty();
		if (_selfHidden != hidden) {
			_selfHidden = hidden;
			crl::on_main(this, fire);
		}
	}, _lifetime);
}

void PaintBars(
		QPainter &p,
		QRect rect,
		const QColor &color,
		crl::time phase) {
	constexpr auto kBars = 3;
	p.save();
	p.setRenderHint(QPainter::Antialiasing);
	p.setPen(Qt::NoPen);
	p.setBrush(color);
	const auto step = rect.width() / (kBars * 2. - 1.);
	const auto time = phase / 1000.;
	for (auto i = 0; i != kBars; ++i) {
		const auto wave = std::abs(std::sin(time * (2.2 + i * 0.7) + i));
		const auto height = rect.height() * (0.35 + 0.65 * wave);
		p.drawRoundedRect(
			QRectF(
				rect.x() + 2. * i * step,
				rect.y() + rect.height() - height,
				step,
				height),
			step / 2.,
			step / 2.);
	}
	p.restore();
}

int PaintStatusBars(QPainter &p, int left, int top) {
	const auto size = st::plumaMusicListeningBars;
	const auto &font = st::dialogsTextFont;
	PaintBars(
		p,
		QRect(
			QPoint(left, top + (font->height - size.height()) / 2),
			size),
		st::historyStatusFgActive->c,
		anim::Disabled() ? crl::time(0) : crl::now());
	return size.width() + st::plumaMusicListeningBarsSkip;
}

int ListeningMarkWidth(not_null<UserData*> user) {
	return (!user->isSelf()
		&& user->session().plumaMusic().listening().track(user))
		? (st::plumaMusicListeningBarsSkip
			+ st::plumaMusicListeningBars.width())
		: 0;
}

void PaintListeningMark(QPainter &p, QPoint position, bool active) {
	const auto size = st::plumaMusicListeningBars;
	PaintBars(
		p,
		QRect(
			position + QPoint(
				st::plumaMusicListeningBarsSkip,
				(st::semiboldFont->height - size.height()) / 2),
			size),
		(active ? st::dialogsNameFgActive : st::windowActiveTextFg)->c);
}

void SetupListeningPill(
		not_null<Info::Profile::MusicButton*> pill,
		not_null<Window::SessionController*> controller,
		not_null<UserData*> user) {
	const auto music = &user->session().plumaMusic();
	const auto now = pill->lifetime().make_state<std::optional<Track>>();
	pill->hide();
	music->listening().trackValue(user) | rpl::on_next([=](
			std::optional<Track> track) {
		*now = std::move(track);
		if (*now) {
			pill->updateData({ Ui::Text::FormatSongName(
				QString(),
				(*now)->title,
				(*now)->performer) });
			pill->setAccessibleName(
				tr::lng_pluma_music_listening_to(tr::now)
					+ ' '
					+ SongName((*now)->performer, (*now)->title));
			pill->show();
		} else {
			pill->hide();
		}
	}, pill->lifetime());
	pill->setClickedCallback([=] {
		if (!pill->actionable() || !*now) {
			return;
		} else if (user->isSelf()) {
			ShowPlayer(controller);
		} else {
			music->player().play({ **now }, 0);
		}
	});
}

} // namespace PlumaMusic
