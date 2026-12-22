/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_share.h"

#include "api/api_common.h"
#include "api/api_text_entities.h"
#include "api/api_sending.h"
#include "apiwrap.h"
#include "boxes/share_box.h"
#include "data/data_chat_participant_status.h"
#include "data/data_document.h"
#include "data/data_forum_topic.h"
#include "data/data_session.h"
#include "data/data_thread.h"
#include "data/data_user.h"
#include "history/history.h"
#include "history/history_item.h"
#include "history/history_item_helpers.h"
#include "history/view/history_view_context_menu.h"
#include "history/view/history_view_element.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "main/session/session_show.h"
#include "media/player/media_player_instance.h"
#include "pluma_music/pluma_music_line.h"
#include "pluma_music/pluma_music_media.h"
#include "pluma_music/pluma_music_player.h"
#include "ui/layers/generic_box.h"
#include "ui/widgets/checkbox.h"
#include "ui/widgets/labels.h"
#include "window/window_session_controller.h"
#include "styles/style_boxes.h"
#include "styles/style_layers.h"
#include "styles/style_pluma_music.h"

namespace PlumaMusic {
namespace {

constexpr auto kDisabledOpacity = 0.4;

[[nodiscard]] MTPInputMedia ToInputMedia(
		const ShareItem &item,
		TimeId startFrom) {
	return v::match(item, [&](const Track &track) {
		using Flag = MTPDinputMediaPlumaTrack::Flag;
		return MTP_inputMediaPlumaTrack(
			MTP_flags((startFrom > 0) ? Flag::f_start_ts : Flag(0)),
			MTP_long(track.id),
			MTP_int(startFrom));
	}, [](const Album &album) {
		return MTP_inputMediaPlumaAlbum(MTP_long(album.id));
	}, [](const Playlist &playlist) {
		return MTP_inputMediaPlumaPlaylist(MTP_inputPlumaMusicPlaylist(
			MTP_long(playlist.id),
			MTP_long(playlist.accessHash)));
	});
}

[[nodiscard]] bool CanSendTo(not_null<Data::Thread*> thread) {
	const auto user = thread->peer()->asUser();
	return (!user || !user->isBot())
		&& ((user && user->canSendIgnoreMoneyRestrictions())
			|| Data::CanSend(thread, ChatRestriction::SendMusic));
}

// The place the track is at now if it is the one that plays.
[[nodiscard]] TimeId SuggestedMoment(
		not_null<Music*> music,
		const Track &track) {
	const auto &player = music->player();
	const auto now = player.listened();
	return (now && now->id == track.id)
		? TimeId(player.listenedPosition() / 1000)
		: 0;
}

} // namespace

QString ShareItemTitle(const ShareItem &item) {
	return v::match(item, [](const Track &track) {
		return SongName(track.performer, track.title);
	}, [](const Album &album) {
		return SongName(album.performer, album.title);
	}, [](const Playlist &playlist) {
		return playlist.title;
	});
}

bool CanSendMusic(not_null<PeerData*> peer) {
	// The server has nothing a bot could do with it.
	const auto user = peer->asUser();
	return (!user || !user->isBot())
		&& Data::CanSend(peer, ChatRestriction::SendMusic, false);
}

void SendMusic(
		std::shared_ptr<Main::SessionShow> show,
		const Api::SendAction &action,
		std::vector<SendItem> items,
		TextWithTags text) {
	const auto session = &show->session();
	if (items.empty()) {
		if (!text.text.isEmpty()) {
			auto message = Api::MessageToSend(action);
			message.action.clearDraft = false;
			message.textWithTags = std::move(text);
			session->api().sendMessage(std::move(message));
		}
		return;
	}
	const auto now = items.front();
	items.erase(begin(items));
	auto next = [=, items = std::move(items), text = std::move(text)] {
		SendMusic(show, action, items, text);
	};
	Api::SendPlumaMusic(action, ToInputMedia(now.item, now.startFrom), crl::guard(
		session,
		next
	), crl::guard(session, [=](const QString &type) {
		const auto known = type.startsWith(u"MUSIC_"_q);
		if (known && show->valid()) {
			show->showToast((ParseError(type) == Error::Unavailable)
				? tr::lng_pluma_music_unavailable(tr::now)
				: tr::lng_pluma_music_send_failed(tr::now));
		}
		next();
		// The app has its own words for the rest.
		return known;
	}));
}

MomentPicker::MomentPicker(
	QWidget *parent,
	not_null<Music*> music,
	const Track &track,
	std::optional<TimeId> chosen,
	TimeId suggested)
: VerticalLayout(parent)
, _music(music)
, _track(track)
, _moment(chosen.value_or(suggested)) {
	_enabled = add(
		object_ptr<Ui::Checkbox>(
			this,
			tr::lng_pluma_music_start_at(tr::now),
			chosen.has_value(),
			st::defaultBoxCheckbox),
		st::plumaMusicMomentPadding);
	setupLine();
}

MomentPicker::~MomentPicker() {
	if (_tried) {
		_music->player().endTrial();
	}
}

void MomentPicker::setupLine() {
	const auto content = add(
		object_ptr<Ui::RpWidget>(this),
		st::plumaMusicMomentLinePadding);
	const auto line = Ui::CreateChild<Line>(content, [=] {
		// Always there to be moved, and pale while the whole track is sent.
		auto active = st::mediaPlayerActiveFg->c;
		active.setAlphaF(_enabled->checked() ? 1. : kDisabledOpacity);
		return Line::Colors{ active, st::mediaPlayerInactiveFg->c };
	});
	line->setAccessibleName(tr::lng_pluma_music_start_at(tr::now));
	line->setAccessibleValue([=] { return MomentText(_moment.current()); });
	const auto last = std::max(_track.duration - 1, 1);
	line->setStep(1. / last);
	const auto from = Ui::CreateChild<Ui::FlatLabel>(
		content,
		_moment.value() | rpl::map(MomentText),
		st::plumaMusicMomentFrom);
	const auto till = Ui::CreateChild<Ui::FlatLabel>(
		content,
		MomentText(_track.duration),
		st::plumaMusicMomentTill);
	_moment.value() | rpl::on_next([=](TimeId moment) {
		line->setValue(moment / float64(last));
	}, line->lifetime());
	line->changes() | rpl::on_next([=](float64 value) {
		_enabled->setChecked(true);
		moveTo(TimeId(base::SafeRound(value * last)));
	}, line->lifetime());
	content->widthValue() | rpl::on_next([=](int width) {
		line->resizeToWidth(width);
		line->moveToLeft(0, 0, width);
		from->moveToLeft(0, line->height(), width);
		till->moveToRight(0, line->height(), width);
		content->resize(width, line->height() + from->height());
	}, content->lifetime());
	line->show();
	from->show();
	till->show();
	rpl::single(_enabled->checked()) | rpl::then(
		_enabled->checkedChanges()
	) | rpl::on_next([=](bool checked) {
		from->setOpacity(checked ? 1. : kDisabledOpacity);
		line->update();
	}, line->lifetime());
}

void MomentPicker::moveTo(TimeId moment) {
	if (_moment.current() == moment) {
		return;
	}
	_moment = moment;
	_tried = true;
	_music->player().tryMoment(_track, moment * crl::time(1000));
}

std::optional<TimeId> MomentPicker::moment() const {
	return _enabled->checked()
		? std::make_optional(_moment.current())
		: std::nullopt;
}

void ShowMoment(
		std::shared_ptr<Main::SessionShow> show,
		const Track &track,
		std::optional<TimeId> chosen,
		rpl::producer<QString> button,
		Fn<void(TimeId)> done) {
	const auto music = &show->session().plumaMusic();
	const auto suggested = SuggestedMoment(music, track);
	auto submit = rpl::variable<QString>(std::move(button));
	show->show(Box([=, text = submit.current()](
			not_null<Ui::GenericBox*> box) {
		box->setTitle(rpl::single(SongName(track.performer, track.title)));
		box->setWidth(st::boxWideWidth);
		const auto picker = box->addRow(
			object_ptr<MomentPicker>(
				box,
				music,
				track,
				chosen.value_or(suggested),
				suggested),
			style::margins());
		box->addButton(rpl::single(text), [=] {
			const auto moment = picker->moment().value_or(0);
			box->closeBox();
			done(moment);
		});
		box->addButton(tr::lng_cancel(), [=] { box->closeBox(); });
	}));
}

void ShowShare(std::shared_ptr<Main::SessionShow> show, ShareItem item) {
	const auto session = &show->session();
	const auto music = &session->plumaMusic();
	const auto box = std::make_shared<base::weak_qptr<Ui::BoxContent>>();
	const auto sending = std::make_shared<bool>();
	const auto track = std::get_if<Track>(&item);
	auto picker = track
		? object_ptr<MomentPicker>(
			(QWidget*)nullptr,
			music,
			*track,
			std::nullopt,
			SuggestedMoment(music, *track))
		: object_ptr<MomentPicker>(nullptr);
	const auto raw = QPointer<MomentPicker>(picker.data());
	const auto count = [](const TextWithTags &comment) {
		return comment.empty() ? 1 : 2;
	};
	auto submit = [=](
			std::vector<not_null<Data::Thread*>> &&result,
			Fn<bool()> checkPaid,
			TextWithTags &&comment,
			Api::SendOptions options,
			Data::ForwardOptions) {
		if (*sending || result.empty()) {
			return;
		}
		const auto error = GetErrorForSending(
			result,
			{ .text = &comment, .messagesCount = count(comment) });
		if (error.error) {
			if (const auto strong = box->get()) {
				strong->getDelegate()->show(
					MakeSendErrorBox(error, result.size() > 1));
			}
			return;
		} else if (!checkPaid()) {
			return;
		}
		*sending = true;
		const auto moment = raw ? raw->moment().value_or(0) : 0;
		for (const auto &thread : result) {
			auto action = Api::SendAction(thread, options);
			action.clearDraft = false;
			if (!comment.empty()) {
				auto message = Api::MessageToSend(action);
				message.textWithTags = comment;
				session->api().sendMessage(std::move(message));
			}
			SendMusic(show, action, { { item, moment } });
		}
		if (const auto strong = box->get()) {
			strong->closeBox();
		}
		show->showToast(tr::lng_share_done(tr::now));
	};
	*box = show->show(
		Box<ShareBox>(ShareBox::Descriptor{
			.session = session,
			.countMessagesCallback = count,
			.submitCallback = std::move(submit),
			.filterCallback = CanSendTo,
			.bottomWidget = std::move(picker),
			.moneyRestrictionError = ShareMessageMoneyRestrictionError(),
		}),
		Ui::LayerOption::KeepOther,
		anim::type::normal);
}

bool CanShareCurrent(not_null<Window::SessionController*> controller) {
	// The bar is of the whole app: the track may be of another account.
	const auto now = Media::Player::instance()->current(
		AudioMsgId::Type::Song);
	return Player::Playing(now)
		&& (&now.audio()->session() == &controller->session());
}

void ShareCurrent(not_null<Window::SessionController*> controller) {
	if (!CanShareCurrent(controller)) {
		return;
	}
	const auto player = Player::Playing(
		Media::Player::instance()->current(AudioMsgId::Type::Song));
	if (const auto track = player->current()) {
		ShowShare(controller->uiShow(), *track);
	}
}

base::weak_qptr<Ui::BoxContent> ShowForward(
		std::shared_ptr<Main::SessionShow> show,
		const MessageIdsList &ids,
		Fn<void()> done) {
	const auto session = &show->session();
	const auto item = (ids.size() == 1)
		? session->data().message(ids.front())
		: nullptr;
	const auto media = item ? MessageMedia::Of(item) : nullptr;
	const auto track = media ? media->track() : nullptr;
	if (!track) {
		return nullptr;
	}
	const auto music = &session->plumaMusic();
	const auto history = item->history();
	const auto itemId = item->fullId();
	const auto had = media->startFrom();
	auto picker = object_ptr<MomentPicker>(
		(QWidget*)nullptr,
		music,
		*track,
		had ? std::make_optional(had) : std::nullopt,
		SuggestedMoment(music, *track));
	const auto raw = QPointer<MomentPicker>(picker.data());

	// The forwarding itself is the app's; it is made once for a moment, as
	// it remembers that it was asked already.
	struct State {
		std::optional<TimeId> moment;
		ShareBox::SubmitCallback forward;
	};
	const auto state = std::make_shared<State>();
	auto submit = [=](
			std::vector<not_null<Data::Thread*>> &&result,
			Fn<bool()> checkPaid,
			TextWithTags &&comment,
			Api::SendOptions options,
			Data::ForwardOptions forwardOptions) {
		// Without a word of it the server keeps the timecode the message
		// had, so taking it away is said as the beginning of the track.
		const auto chosen = raw ? raw->moment() : std::nullopt;
		const auto moment = chosen
			? chosen
			: had
			? std::make_optional(TimeId(0))
			: std::nullopt;
		if (!state->forward || state->moment != moment) {
			state->moment = moment;
			state->forward = ShareBox::DefaultForwardCallback(
				show,
				history,
				ids,
				moment);
		}
		state->forward(
			std::move(result),
			checkPaid,
			std::move(comment),
			options,
			forwardOptions);
		if (done) {
			done();
		}
	};
	const auto items = HistoryItemsList{ item };
	auto copy = item->hasDirectLink()
		? Fn<void()>([=] {
			HistoryView::CopyPostLink(
				show,
				itemId,
				HistoryView::Context::History);
		})
		: nullptr;
	return show->show(
		Box<ShareBox>(ShareBox::Descriptor{
			.session = session,
			.copyCallback = std::move(copy),
			.countMessagesCallback = ShareBox::DefaultForwardCountMessages(
				history,
				ids),
			.submitCallback = std::move(submit),
			.filterCallback = CanSendTo,
			.bottomWidget = std::move(picker),
			.forwardOptions = {
				.sendersCount = ItemsForwardSendersCount(items),
				.captionsCount = ItemsForwardCaptionsCount(items),
				.show = true,
			},
			.moneyRestrictionError = ShareMessageMoneyRestrictionError(),
		}),
		Ui::LayerOption::CloseOther,
		anim::type::normal);
}

} // namespace PlumaMusic
