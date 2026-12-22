/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_chat.h"

#include "data/data_session.h"
#include "history/history.h"
#include "history/history_item.h"
#include "history/view/history_view_cursor_state.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "media/audio/media_audio.h"
#include "media/player/media_player_instance.h"
#include "overview/overview_layout.h"
#include "overview/overview_layout_delegate.h"
#include "pluma_music/pluma_music_actions.h"
#include "pluma_music/pluma_music_bubble.h"
#include "pluma_music/pluma_music_media.h"
#include "pluma_music/pluma_music_page.h"
#include "pluma_music/pluma_music_player.h"
#include "pluma_music/pluma_music_section.h"
#include "ui/effects/radial_animation.h"
#include "ui/text/format_values.h"
#include "ui/text/text_options.h"
#include "ui/widgets/menu/menu_add_action_callback.h"
#include "ui/widgets/menu/menu_add_action_callback_factory.h"
#include "ui/widgets/popup_menu.h"
#include "ui/painter.h"
#include "window/window_session_controller.h"
#include "styles/style_chat.h"
#include "styles/style_menu_icons.h"
#include "styles/style_overview.h"
#include "styles/style_pluma_music.h"

namespace PlumaMusic {
namespace {

constexpr auto kSong = AudioMsgId::Type::Song;

// As Overview::Layout::Document shows a song, of the same style.
class SharedTrack final : public Overview::Layout::ItemBase {
public:
	SharedTrack(
		not_null<Overview::Layout::Delegate*> delegate,
		not_null<HistoryItem*> parent,
		const Track &track);

	void initDimensions() override;
	void paint(
		QPainter &p,
		const QRect &clip,
		TextSelection selection,
		const Overview::Layout::PaintContext *context) override;
	TextState getState(QPoint point, StateRequest request) const override;
	bool selectionConsumesClick(QPoint point) const override;
	void clearHeavyPart() override;

protected:
	const style::RoundCheckbox &checkboxStyle() const override;

private:
	[[nodiscard]] QRect coverRect() const;
	void update();

	const style::OverviewFileLayout &_st;
	const Track _track;
	const FullMsgId _itemId;
	Ui::Text::String _title;
	ClickHandlerPtr _play;
	std::unique_ptr<Covers> _covers;
	std::unique_ptr<Ui::InfiniteRadialAnimation> _preparing;
	rpl::lifetime _lifetime;

};

SharedTrack::SharedTrack(
	not_null<Overview::Layout::Delegate*> delegate,
	not_null<HistoryItem*> parent,
	const Track &track)
: ItemBase(delegate, parent)
, _st(st::overviewFileLayout)
, _track(track)
, _itemId(parent->fullId()) {
	_title.setText(
		st::defaultTextStyle,
		SongName(_track.performer, _track.title),
		Ui::NameTextOptions());
	const auto session = &parent->history()->session();
	const auto itemId = _itemId;
	_play = std::make_shared<LambdaClickHandler>([=] {
		if (const auto item = session->data().message(itemId)) {
			session->plumaMusic().player().toggleMessage(item);
		}
	});
	session->plumaMusic().player().stateValue(
	) | rpl::skip(1) | rpl::on_next([=] {
		update();
	}, _lifetime);
	AddComponents(Overview::Layout::Info::Bit());
}

void SharedTrack::update() {
	parent()->history()->owner().requestItemRepaint(parent());
}

void SharedTrack::initDimensions() {
	_maxw = _st.maxWidth;
	_minh = _st.songPadding.top()
		+ _st.songThumbSize
		+ _st.songPadding.bottom();
}

QRect SharedTrack::coverRect() const {
	return style::rtlrect(
		_st.songPadding.left(),
		_st.songPadding.top(),
		_st.songThumbSize,
		_st.songThumbSize,
		_width);
}

void SharedTrack::paint(
		QPainter &p,
		const QRect &clip,
		TextSelection selection,
		const Overview::Layout::PaintContext *context) {
	using namespace Media::Player;
	const auto selected = (selection == FullSelection);
	const auto &player = parent()->history()->session().plumaMusic().player();
	const auto state = instance()->getState(kSong);
	const auto preparing = (player.awaitedMessage() == _itemId);
	const auto current = (state.id.contextId() == _itemId)
		&& Player::Playing(state.id)
		&& !IsStoppedOrStopping(state.state);

	const auto inner = coverRect();
	if (!_covers) {
		_covers = std::make_unique<Covers>(
			&parent()->history()->session(),
			[=] { update(); });
		delegate()->registerHeavyItem(this);
	}
	_covers->paint(p, MakeCover(_track), inner, Covers::kCircle);
	{
		auto hq = PainterHighQualityEnabler(p);
		p.setPen(Qt::NoPen);
		p.setBrush(st::songCoverOverlayFg);
		p.drawEllipse(inner);
		if (selected) {
			p.setBrush(st::defaultTextPalette.selectOverlay);
			p.drawEllipse(inner);
		}
	}
	if (preparing) {
		const auto &loading = st::plumaMusicRowLoading;
		if (!_preparing) {
			_preparing = std::make_unique<Ui::InfiniteRadialAnimation>(
				[=] { update(); },
				loading);
			_preparing->start();
		}
		_preparing->draw(
			p,
			inner.topLeft() + QPoint(
				(inner.width() - loading.size.width()) / 2,
				(inner.height() - loading.size.height()) / 2),
			_width);
	} else {
		_preparing = nullptr;
		const auto pause = current && ShowPauseIcon(state.state);
		(pause
			? (selected ? _st.songPauseSelected : _st.songPause)
			: (selected ? _st.songPlaySelected : _st.songPlay)).paintInCenter(
				p,
				inner);
	}

	const auto left = _st.songPadding.left()
		+ _st.songThumbSize
		+ _st.songPadding.right();
	const auto available = _width - left - _st.songPadding.left();
	p.setPen(st::historyFileNameInFg);
	_title.drawLeftElided(p, left, _st.songNameTop, available, _width);

	const auto played = (current && state.frequency > 0)
		? int(state.position / state.frequency)
		: 0;
	p.setFont(st::normalFont);
	p.setPen(selected ? st::mediaInFgSelected : st::mediaInFg);
	p.drawText(
		left,
		_st.songStatusTop + st::normalFont->ascent,
		(current
			? Ui::FormatPlayedText(played, _track.duration)
			: Ui::FormatDurationText(_track.duration)));

	const auto check = _st.songThumbSize
		+ st::overviewCheckSkip
		- st::overviewSmallCheck.size;
	paintCheckbox(
		p,
		{ _st.songPadding.left() + check, _st.songPadding.top() + check },
		selected,
		context);
}

auto SharedTrack::getState(QPoint point, StateRequest request) const
-> TextState {
	return hasPoint(point)
		? TextState{ parent(), _play }
		: TextState();
}

bool SharedTrack::selectionConsumesClick(QPoint point) const {
	return !coverRect().contains(point);
}

void SharedTrack::clearHeavyPart() {
	_covers = nullptr;
	_preparing = nullptr;
}

const style::RoundCheckbox &SharedTrack::checkboxStyle() const {
	return st::overviewSmallCheck;
}

} // namespace

std::unique_ptr<Overview::Layout::ItemBase> CreateSharedTrack(
		not_null<Overview::Layout::Delegate*> delegate,
		not_null<HistoryItem*> item) {
	const auto media = MessageMedia::Of(item);
	const auto track = media ? media->track() : nullptr;
	return track
		? std::make_unique<SharedTrack>(delegate, item, *track)
		: nullptr;
}

bool IsTrackMessage(const HistoryItem *item) {
	const auto media = item ? MessageMedia::Of(item) : nullptr;
	return media && media->track();
}

bool IsMusicMessage(const HistoryItem *item) {
	return item && MessageMedia::Of(item);
}

void AddMessageActions(
		not_null<Ui::PopupMenu*> menu,
		not_null<Window::SessionController*> controller,
		HistoryItem *item) {
	const auto media = item ? MessageMedia::Of(item) : nullptr;
	if (!media || !Available(&controller->session())) {
		return;
	}
	const auto add = Ui::Menu::CreateAddActionCallback(menu);
	v::match(media->content(), [&](const MessageMedia::TrackContent &data) {
		add({
			.text = tr::lng_pluma_music_title(tr::now),
			.icon = &st::plumaMusicMenuIcon,
			.fillSubmenu = [&](not_null<Ui::PopupMenu*> submenu) {
				AddTrackActions(
					controller,
					data.track,
					Ui::Menu::CreateAddActionCallback(submenu),
					TrackPlace::Message);
			},
			.submenuSt = &st::popupMenuWithIcons,
		});
	}, [&](const Album &album) {
		const auto saved = controller->session().plumaMusic().saved(
			Music::Kind::Album,
			album.id);
		add(saved
			? tr::lng_pluma_music_remove_from_library(tr::now)
			: tr::lng_pluma_music_add_to_library(tr::now), [=] {
			ToggleSaved(controller, album);
		}, saved ? &st::plumaMusicMenuHeartSaved : &st::plumaMusicMenuHeart);
	}, [](const Playlist &) {
		// Whether it is one's own or kept already is known on its page.
	});
}

} // namespace PlumaMusic
