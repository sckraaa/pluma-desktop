/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_full.h"

#include "core/application.h"
#include "core/core_settings.h"
#include "data/data_document.h"
#include "data/data_session.h"
#include "history/history.h"
#include "history/history_item.h"
#include "history/history_item_helpers.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "main/session/session_show.h"
#include "media/audio/media_audio.h"
#include "media/player/media_player_instance.h"
#include "media/streaming/media_streaming_instance.h"
#include "media/streaming/media_streaming_player.h"
#include "pluma_music/pluma_music_actions.h"
#include "pluma_music/pluma_music_downloads.h"
#include "pluma_music/pluma_music_ink.h"
#include "pluma_music/pluma_music_line.h"
#include "pluma_music/pluma_music_lyrics.h"
#include "pluma_music/pluma_music_queue.h"
#include "pluma_music/pluma_music_section.h"
#include "pluma_music/pluma_music_share.h"
#include "ui/image/image_prepare.h"
#include "ui/widgets/menu/menu_add_action_callback.h"
#include "ui/widgets/menu/menu_add_action_callback_factory.h"
#include "ui/widgets/popup_menu.h"
#include "ui/painter.h"
#include "window/themes/window_theme.h"
#include "window/window_session_controller.h"
#include "styles/style_info.h"
#include "styles/style_menu_icons.h"
#include "styles/style_pluma_music.h"
#include "styles/style_widgets.h"
#include "styles/style_window.h"

namespace PlumaMusic {
namespace {

constexpr auto kSong = AudioMsgId::Type::Song;
constexpr auto kPreparingRetry = crl::time(1500);
constexpr auto kPreparingLimit = 3 * 60 * crl::time(1000);
constexpr auto kSeekStep = crl::time(5000);
constexpr auto kSeekMarkDuration = crl::time(600);
// Of a name that moves: how long it stands before each round, and pixels in a
// second.
constexpr auto kMovingPause = crl::time(2500);
constexpr auto kMovingSpeed = 30;
// The server looks for the clip of a track once it is played, in a while.
constexpr auto kAskDelay = crl::time(6000);
constexpr auto kBackdropSide = 40;
constexpr auto kBackdropBlur = 9;


// The decoder of the clip rounds the frames in its own thread by the masks it
// was last asked with, so they stay for as long as the app runs.
[[nodiscard]] const std::array<QImage, 4> &ClipCorners(bool small) {
	if (small) {
		static const auto Small = Images::CornersMask(
			st::plumaMusicRowCoverRadius);
		return Small;
	}
	static const auto Large = Images::CornersMask(
		st::plumaMusicFullCoverRadius);
	return Large;
}

} // namespace

void ShowPlayer(
		not_null<Window::SessionController*> controller,
		std::optional<PlayerPane> pane) {
	const auto player = &controller->session().plumaMusic().player();
	if (Available(&controller->session()) && player->current()) {
		controller->showSpecialLayer(object_ptr<PlayerLayer>(
			nullptr,
			controller,
			pane));
	}
}

PlayerLayer::PlayerLayer(
	QWidget *parent,
	not_null<Window::SessionController*> controller,
	std::optional<PlayerPane> pane)
: LayerWidget(parent)
, _controller(controller)
, _music(&controller->session().plumaMusic())
, _player(&_music->player())
, _covers(&controller->session(), [=] { update(); })
, _coverShadow(st::plumaMusicFullCoverShadow)
, _back(
	this,
	InkButton::Kind::Round,
	st::plumaMusicInkButton,
	st::plumaMusicInkChevronDown)
, _forward(
	this,
	InkButton::Kind::Round,
	st::plumaMusicInkButton,
	st::plumaMusicInkForward)
, _heart(
	this,
	InkButton::Kind::Round,
	st::plumaMusicInkSmall,
	st::plumaMusicInkHeart)
, _more(
	this,
	InkButton::Kind::Round,
	st::plumaMusicInkSmall,
	st::plumaMusicInkMore)
, _line(this, [] { return Line::Colors{ InkColor(0.9), InkColor(0.25) }; })
, _previous(
	this,
	InkButton::Kind::Plain,
	st::plumaMusicInkStep,
	st::plumaMusicInkPrevious)
, _play(
	this,
	InkButton::Kind::Plain,
	st::plumaMusicInkPlaySize,
	st::plumaMusicInkPlay)
, _next(
	this,
	InkButton::Kind::Plain,
	st::plumaMusicInkStep,
	st::plumaMusicInkNext)
, _volume(this, [] { return Line::Colors{ InkColor(0.6), InkColor(0.2) }; })
, _lyricsButton(
	this,
	InkButton::Kind::Toggle,
	st::plumaMusicInkToggle,
	st::plumaMusicInkLyrics)
, _clipButton(
	this,
	InkButton::Kind::Toggle,
	st::plumaMusicInkToggle,
	st::plumaMusicInkClip)
, _downloadButton(
	this,
	InkButton::Kind::Toggle,
	st::plumaMusicInkToggle,
	st::plumaMusicInkDownload)
, _queueButton(
	this,
	InkButton::Kind::Toggle,
	st::plumaMusicInkToggle,
	st::plumaMusicInkQueue)
, _wanted(pane)
, _clipRetry([=] { if (const auto again = _clipAgain) again(); })
, _askTimer([=] { askAbout(_askedAbout); })
, _moving([=](crl::time now) {
	if (now - _movingSince >= kMovingPause) {
		updateFor(_titleRect);
	}
	return !anim::Disabled();
}) {
	setAttribute(Qt::WA_OpaquePaintEvent);
	setupButtons();

	rpl::merge(
		_player->stateValue() | rpl::to_empty,
		Player::QueueChanges(),
		_music->savedChanges()
	) | rpl::on_next([=] {
		// Not from inside of the player.
		crl::on_main(this, [=] { refresh(); });
	}, lifetime());
	Media::Player::instance()->updatedNotifier(
	) | rpl::filter([](const Media::Player::TrackState &state) {
		return (state.id.type() == kSong);
	}) | rpl::on_next([=] {
		refreshPosition();
	}, lifetime());
	_player->clipFrames() | rpl::on_next([=] {
		updateFor(pictureRect());
	}, lifetime());
	_music->downloads().changes() | rpl::on_next([=] {
		refreshDownload();
	}, lifetime());
	style::PaletteChanged() | rpl::on_next([=] {
		update();
	}, lifetime());

	refresh();
}

PlayerLayer::~PlayerLayer() {
	cancelClip();
	_music->cancel(_askRequestId);
}

void PlayerLayer::setupButtons() {
	const auto controller = _controller;
	_back->setAccessibleName(tr::lng_close(tr::now));
	_back->setClickedCallback([=] {
		crl::on_main(this, [=] { closeLayer(); });
	});
	_forward->setAccessibleName(tr::lng_context_forward_msg(tr::now));
	_forward->setClickedCallback([=] {
		if (_track) {
			ShowShare(controller->uiShow(), *_track);
		}
	});
	_heart->setClickedCallback([=] {
		if (_track) {
			ToggleSaved(controller, *_track);
		}
	});
	_more->setAccessibleName(tr::lng_profile_action_short_more(tr::now));
	_more->setClickedCallback([=] { showMenu(); });

	_line->setAccessibleName(tr::lng_pluma_music_now_playing(tr::now));
	_line->setAccessibleValue([=] {
		return MomentText(_player->position() / 1000);
	});
	_line->changes() | rpl::on_next([=] {
		// The time beside it follows the hand; the music moves at the end.
		update();
	}, _line->lifetime());
	_line->finishes() | rpl::on_next([=](float64 value) {
		_player->seek(crl::time(value * _player->duration()));
	}, _line->lifetime());

	_previous->setAccessibleName(tr::lng_shortcuts_media_previous(tr::now));
	_previous->setClickedCallback([=] {
		Media::Player::instance()->previous(kSong);
	});
	_next->setAccessibleName(tr::lng_shortcuts_media_next(tr::now));
	_next->setClickedCallback([=] {
		Media::Player::instance()->next(kSong);
	});
	_play->setClickedCallback([=] { _player->playPause(); });

	_volume->setAccessibleName(tr::lng_ringtones_box_volume(tr::now));
	_volume->setStep(0.05);
	auto &settings = Core::App().settings();
	_volume->setValue(settings.songVolume());
	settings.songVolumeChanges() | rpl::on_next([=](float64 volume) {
		_volume->setValue(volume);
	}, _volume->lifetime());
	_volume->changes() | rpl::on_next([=](float64 volume) {
		auto &settings = Core::App().settings();
		if (volume > 0) {
			settings.setRememberedSongVolume(volume);
		}
		settings.setSongVolume(volume);
		Media::Player::mixer()->setSongVolume(volume);
		Core::App().saveSettingsDelayed();
	}, _volume->lifetime());

	_lyricsButton->setAccessibleName(tr::lng_pluma_music_lyrics(tr::now));
	_lyricsButton->setClickedCallback([=] {
		togglePane(PlayerPane::Lyrics);
	});
	_queueButton->setAccessibleName(tr::lng_pluma_music_up_next(tr::now));
	_queueButton->setClickedCallback([=] {
		togglePane(PlayerPane::Queue);
	});
	_clipButton->setAccessibleName(tr::lng_pluma_music_clip(tr::now));
	_clipButton->setClickedCallback([=] { openClip(); });
	_downloadButton->setClickedCallback([=] {
		if (_track) {
			ToggleDownloaded(controller, *_track);
		}
	});
}

void PlayerLayer::togglePane(PlayerPane pane) {
	_pane = (_pane == pane) ? PlayerPane::None : pane;
	applyPane();
	updateLayout();
	update();
}

void PlayerLayer::applyPane() {
	_lyricsButton->setOn(_pane == PlayerPane::Lyrics);
	_queueButton->setOn(_pane == PlayerPane::Queue);
	if (_pane == PlayerPane::Lyrics) {
		_queue.destroy();
		if (!_lyrics) {
			_lyrics.create(this, _music);
			_lyrics->seeks() | rpl::on_next([=](crl::time position) {
				_player->seek(position);
			}, _lyrics->lifetime());
			_lyrics->setTrack(_track ? _track->id : 0);
			_lyrics->show();
		}
	} else if (_pane == PlayerPane::Queue) {
		_lyrics.destroy();
		if (!_queue) {
			_queue.create(this, _controller);
			_queue->show();
		}
	} else {
		_lyrics.destroy();
		_queue.destroy();
	}
	refreshPosition();
}

void PlayerLayer::refresh() {
	const auto now = _player->current();
	if (!now) {
		// Its bar was closed: there is nothing to show.
		if (!_closing) {
			_closing = true;
			crl::on_main(this, [=] { closeLayer(); });
		}
		return;
	}
	const auto another = !_track || (_track->id != now->id);
	_track = *now;
	if (another) {
		_movingSince = crl::now();
		_moving.stop();
		if (_clipFor != now->id) {
			cancelClip();
		}
		if (_lyrics) {
			_lyrics->setTrack(now->id);
		}
		if (!now->hasClip) {
			_askedAbout = now->id;
			_askTimer.callOnce(kAskDelay);
		}
	}
	const auto status = _player->state().status;
	const auto playing = (status == Player::Status::Playing);
	_play->setIcon(playing
		? st::plumaMusicInkPause
		: st::plumaMusicInkPlay);
	_play->setAccessibleName(playing
		? tr::lng_shortcuts_media_pause(tr::now)
		: tr::lng_pluma_music_listen(tr::now));
	_play->setProgress((status == Player::Status::Preparing)
		? std::make_optional(-1.)
		: std::nullopt);
	const auto instance = Media::Player::instance();
	_previous->setDisabled(!instance->previousAvailable(kSong));
	_previous->update();
	_next->setDisabled(!instance->nextAvailable(kSong));
	_next->update();

	const auto saved = _music->saved(Music::Kind::Track, now->id);
	_heart->setIcon(saved
		? st::plumaMusicInkHeartSaved
		: st::plumaMusicInkHeart);
	_heart->setAccessibleName(saved
		? tr::lng_pluma_music_remove_from_library(tr::now)
		: tr::lng_pluma_music_add_to_library(tr::now));
	_clipButton->setOn(_player->watching());
	if (_clipButton->isHidden() == now->hasClip) {
		_clipButton->setVisible(now->hasClip);
		updateLayout();
	}
	refreshDownload();
	refreshPosition();
	update();
}

void PlayerLayer::refreshPosition() {
	const auto duration = _player->duration();
	const auto position = _player->position();
	_line->setValue(duration ? (position / float64(duration)) : 0.);
	_line->setStep(duration ? (kSeekStep / float64(duration)) : 0.);
	if (_lyrics) {
		_lyrics->setPosition(position);
	}
	update();
}

void PlayerLayer::refreshDownload() {
	using Status = DownloadState::Status;
	const auto state = _track
		? _music->downloads().state(_track->id)
		: DownloadState();
	const auto done = (state.status == Status::Done);
	_downloadButton->setIcon(done
		? st::plumaMusicInkDownloaded
		: st::plumaMusicInkDownload);
	_downloadButton->setProgress((state.status == Status::Loading)
		? std::make_optional(state.progress > 0. ? state.progress : -1.)
		: (state.status == Status::Queued)
		? std::make_optional(-1.)
		: std::nullopt);
	_downloadButton->setAccessibleName(done
		? tr::lng_pluma_music_remove_download(tr::now)
		: tr::lng_pluma_music_download(tr::now));
}

void PlayerLayer::askAbout(TrackId id) {
	_music->cancel(base::take(_askRequestId));
	_askRequestId = _music->requestTracks({ id }, [=](
			std::vector<Track> tracks) {
		_askRequestId = 0;
		for (const auto &track : tracks) {
			_player->applyKnown(track);
		}
	}, [=](Error) {
		// The track plays all the same, only without the button of the clip.
		_askRequestId = 0;
	});
}

void PlayerLayer::openClip() {
	if (!_track) {
		return;
	} else if (_player->watching()) {
		_player->stopWatching();
		return;
	} else if (_clipFor) {
		cancelClip();
		update();
		return;
	}
	_clipFor = _track->id;
	_clipButton->setProgress(-1.);
	update();
	requestClip(_clipFor, crl::now() + kPreparingLimit, false);
}

void PlayerLayer::openClipViewer() {
	if (_track && !_clipFor) {
		_clipFor = _track->id;
		_clipButton->setProgress(-1.);
		requestClip(_clipFor, crl::now() + kPreparingLimit, true);
	}
}

void PlayerLayer::requestClip(TrackId id, crl::time till, bool viewer) {
	_clipRequestId = _music->requestTrackClip(id, [=](
			not_null<DocumentData*> document) {
		_clipRequestId = 0;
		cancelClip();
		update();
		if (viewer) {
			// The app's viewer of videos; it stops the music itself.
			_controller->openDocument(document, true, {});
		} else {
			_player->watch(document);
		}
	}, [=](Error error) {
		_clipRequestId = 0;
		if (error == Error::Preparing && crl::now() < till) {
			_clipAgain = [=] { requestClip(id, till, viewer); };
			_clipRetry.callOnce(kPreparingRetry);
			return;
		}
		cancelClip();
		update();
		_controller->showToast((error == Error::Unavailable)
			? tr::lng_pluma_music_unavailable(tr::now)
			: (error == Error::Gone)
			? tr::lng_pluma_music_no_clip(tr::now)
			: tr::lng_pluma_music_clip_unavailable(tr::now));
	});
}

void PlayerLayer::cancelClip() {
	_clipFor = 0;
	_clipRetry.cancel();
	_music->cancel(base::take(_clipRequestId));
	_clipButton->setProgress(std::nullopt);
}

void PlayerLayer::showMenu() {
	if (!_track) {
		return;
	}
	_menu = base::make_unique_q<Ui::PopupMenu>(
		this,
		st::popupMenuWithIcons);
	const auto add = Ui::Menu::CreateAddActionCallback(_menu.get());
	const auto messageId = _player->currentMessage();
	if (messageId) {
		add(tr::lng_context_to_msg(tr::now), [=] {
			const auto session = &_controller->session();
			if (const auto item = session->data().message(messageId)) {
				_controller->showMessage(item);
			}
		}, &st::menuIconShowInChat);
	}
	if (_track->hasClip) {
		add(tr::lng_pluma_music_clip(tr::now), [=] {
			openClipViewer();
		}, &st::plumaMusicMenuClip);
	}
	AddTrackActions(_controller, *_track, add);
	_menu->popup(_more->mapToGlobal(QPoint(0, _more->height())));
}

QString PlayerLayer::statusText() const {
	const auto status = _player->state().status;
	return (status == Player::Status::Failed)
		? PlayErrorText(_player->state().error)
		: _clipFor
		? tr::lng_pluma_music_clip_preparing(tr::now)
		: QString();
}

bool PlayerLayer::wide() const {
	return (width() >= st::plumaMusicFullWide);
}

void PlayerLayer::updateLayout() {
	const auto top = st::topBarHeight;
	const auto edge = (top - _back->height()) / 2;
	_back->moveToLeft(edge, edge, width());
	_forward->moveToRight(edge, edge, width());

	const auto pane = (_pane != PlayerPane::None);
	const auto beside = pane && wide();
	const auto inside = pane && !beside;
	const auto side = st::plumaMusicFullSide;
	const auto area = beside ? (width() * 9 / 20) : width();
	// In a wide window the cover takes what the height leaves for it, and what
	// is under it stands a bit narrower.
	const auto large = wide();
	const auto inset = large ? side : 0;
	_pictureArea = QRect(side, top, area - 2 * side, height() - top);
	auto column = std::clamp(
		area - 2 * side,
		st::plumaMusicFullMin,
		large ? st::plumaMusicFullColumnWide : st::plumaMusicFullColumn);
	auto left = (area - column) / 2;

	const auto titleHeight = st::plumaMusicFullTitleHeight;
	const auto lineHeight = st::plumaMusicLineHeight
		+ st::plumaMusicFullTimeHeight;
	const auto skip = st::plumaMusicFullSkip;
	const auto rest = titleHeight
		+ skip
		+ lineHeight
		+ skip
		+ _play->height()
		+ skip
		+ _lyricsButton->height()
		+ st::plumaMusicFullBottom;
	const auto volumeHeight = st::plumaMusicLineHeight + skip;
	const auto available = height() - top;
	const auto withVolume = !inside
		&& (available - rest - volumeHeight >= st::plumaMusicFullCoverMin);

	auto bottom = height() - st::plumaMusicFullBottom;
	auto y = 0;
	if (inside) {
		y = top;
		const auto cover = st::plumaMusicFullSmallCover;
		_coverRect = QRect(
			left,
			y + (titleHeight - cover) / 2,
			cover,
			cover);
		_titleRect = QRect(
			left + cover + skip,
			y,
			column - cover - skip,
			titleHeight);
		y += titleHeight + skip;
		const auto till = height()
			- (rest - titleHeight - skip);
		const auto geometry = QRect(
			left - st::plumaMusicFullPaneExtend,
			y,
			column + 2 * st::plumaMusicFullPaneExtend,
			std::max(till - y - skip, 0));
		if (_lyrics) {
			_lyrics->setGeometry(geometry);
		} else if (_queue) {
			_queue->setGeometry(geometry);
		}
		y = till;
	} else {
		const auto controls = rest + (withVolume ? volumeHeight : 0);
		const auto size = std::clamp(
			std::min(column, available - controls - 2 * skip),
			st::plumaMusicFullSmallCover,
			column);
		// Everything together stands in the middle of the height.
		const auto full = size + skip + controls;
		y = top + std::max((available - full) / 2, 0);
		_coverRect = QRect(left + (column - size) / 2, y, size, size);
		y += size + skip;
		if (large) {
			column = std::max(size - 2 * inset, st::plumaMusicFullMin);
			left = (area - column) / 2;
		}
		_titleRect = QRect(left, y, column, titleHeight);
		y += titleHeight + skip;
		bottom = y
			+ lineHeight
			+ skip
			+ _play->height()
			+ skip
			+ (withVolume ? volumeHeight : 0)
			+ _lyricsButton->height();
		if (beside) {
			const auto geometry = QRect(
				area,
				top,
				width() - area - side / 2,
				available - st::plumaMusicFullBottom);
			if (_lyrics) {
				_lyrics->setGeometry(geometry);
			} else if (_queue) {
				_queue->setGeometry(geometry);
			}
		}
	}
	_more->moveToLeft(
		_titleRect.x() + _titleRect.width() - _more->width(),
		_titleRect.y() + (titleHeight - _more->height()) / 2,
		width());
	_heart->moveToLeft(
		_more->x() - st::plumaMusicInkSkip - _heart->width(),
		_more->y(),
		width());
	_titleRect.setWidth(_heart->x() - skip - _titleRect.x());

	_line->resizeToWidth(column);
	_line->moveToLeft(left, y, width());
	y += lineHeight + skip;

	const auto center = left + column / 2;
	const auto step = st::plumaMusicFullStepSkip;
	_play->moveToLeft(center - _play->width() / 2, y, width());
	const auto middle = y + _play->height() / 2;
	_previous->moveToLeft(
		_play->x() - step - _previous->width(),
		middle - _previous->height() / 2,
		width());
	_next->moveToLeft(
		_play->x() + _play->width() + step,
		middle - _next->height() / 2,
		width());
	y += _play->height() + skip;

	_volume->setVisible(withVolume);
	if (withVolume) {
		_volumeRow = QRect(left, y, column, st::plumaMusicLineHeight);
		const auto icon = st::plumaMusicInkVolumeLow.width()
			+ st::plumaMusicInkSkip;
		_volume->resizeToWidth(column - 2 * icon);
		_volume->moveToLeft(left + icon, y, width());
	} else {
		_volumeRow = QRect();
	}

	const auto row = bottom - _lyricsButton->height();
	auto buttons = std::vector<InkButton*>{ _lyricsButton.data() };
	if (_track && _track->hasClip) {
		buttons.push_back(_clipButton.data());
	}
	buttons.push_back(_downloadButton.data());
	buttons.push_back(_queueButton.data());
	const auto between = (column
		- int(buttons.size()) * _lyricsButton->width())
		/ (int(buttons.size()) - 1);
	auto x = left;
	for (const auto button : buttons) {
		button->moveToLeft(x, row, width());
		x += button->width() + between;
	}
}

void PlayerLayer::resizeEvent(QResizeEvent *e) {
	LayerWidget::resizeEvent(e);
	if (width() <= 0) {
		return;
	} else if (_track && !base::take(_unsized)) {
		updateLayout();
		return;
	}
	_pane = _wanted.value_or(wide() ? PlayerPane::Queue : PlayerPane::None);
	applyPane();
	updateLayout();
}

void PlayerLayer::parentResized() {
	setGeometry(parentWidget()->rect());
}

bool PlayerLayer::closeByOutsideClick() const {
	return false;
}

void PlayerLayer::validateBackdrop() {
	const auto &cover = _covers.image(
		_track ? MakeCover(*_track) : Cover(),
		kBackdropSide,
		0);
	const auto night = Window::Theme::IsNightMode();
	if (_backdropKey == cover.cacheKey()
		&& _backdropNight == night
		&& !_backdrop.isNull()) {
		return;
	}
	_backdropKey = cover.cacheKey();
	_backdropNight = night;
	auto image = cover.convertToFormat(QImage::Format_ARGB32_Premultiplied);
	image.setDevicePixelRatio(1.);
	// Blurred small and again when it grew: one step would show its pixels.
	for (const auto side : { kBackdropSide * 2, kBackdropSide * 8 }) {
		image = Images::BlurLargeImage(
			image.scaled(
				side,
				side,
				Qt::IgnoreAspectRatio,
				Qt::SmoothTransformation),
			kBackdropBlur * 2);
	}
	_backdrop = std::move(image);
	auto p = QPainter(&_backdrop);
	auto over = night ? QColor(0, 0, 0) : QColor(255, 255, 255);
	over.setAlphaF(night ? 0.55 : 0.66);
	p.fillRect(_backdrop.rect(), over);
}

void PlayerLayer::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	validateBackdrop();
	{
		auto hq = PainterHighQualityEnabler(p);
		p.drawImage(rect(), _backdrop);
	}
	if (!_track) {
		return;
	}
	const auto small = (_coverRect.width() <= st::plumaMusicFullSmallCover);
	if (!paintClip(p)) {
		if (!small) {
			_coverShadow.paint(
				p,
				_coverRect,
				st::plumaMusicFullCoverRadius);
		}
		_covers.paint(
			p,
			MakeCover(*_track),
			_coverRect,
			(small
				? st::plumaMusicRowCoverRadius
				: st::plumaMusicFullCoverRadius));
	}
	paintSeekMark(p);

	const auto &title = small
		? st::plumaMusicFullSmallTitleFont
		: st::plumaMusicFullTitleFont;
	const auto &performer = small
		? st::plumaMusicRowSubtitleFont
		: st::plumaMusicFullPerformerFont;
	const auto texts = title->height + performer->height;
	auto top = _titleRect.y() + (_titleRect.height() - texts) / 2;
	p.setFont(title);
	p.setPen(InkColor());
	paintMoving(p, _track->title, title, top);
	top += title->height;
	p.setFont(performer);
	p.setPen(InkColor(0.7));
	paintMoving(p, _track->performer, performer, top);

	const auto duration = _player->duration();
	const auto position = _line->dragging()
		? crl::time(_line->value() * duration)
		: _player->position();
	const auto &time = st::plumaMusicFullTimeFont;
	const auto times = QRect(
		_line->x(),
		_line->y() + _line->height(),
		_line->width(),
		st::plumaMusicFullTimeHeight);
	p.setFont(time);
	p.setPen(InkColor(_line->dragging() ? 0.95 : 0.55));
	p.drawText(times, Qt::AlignLeft | Qt::AlignTop, MomentText(position / 1000));
	p.drawText(
		times,
		Qt::AlignRight | Qt::AlignTop,
		u"-"_q + MomentText((duration / 1000) - (position / 1000)));
	const auto status = statusText();
	if (!status.isEmpty()) {
		const auto beside = 2 * time->width(u"-00:00:00"_q);
		p.setPen(InkColor(0.75));
		p.drawText(
			times,
			Qt::AlignHCenter | Qt::AlignTop,
			time->elided(status, times.width() - beside));
	}

	if (!_volumeRow.isEmpty()) {
		const auto &low = st::plumaMusicInkVolumeLow;
		const auto &high = st::plumaMusicInkVolumeHigh;
		low.paintInCenter(
			p,
			QRect(_volumeRow.topLeft(), QSize(low.width(), _volumeRow.height())),
			InkColor(0.55));
		high.paintInCenter(
			p,
			QRect(
				_volumeRow.x() + _volumeRow.width() - high.width(),
				_volumeRow.y(),
				high.width(),
				_volumeRow.height()),
			InkColor(0.55));
	}
}

void PlayerLayer::updateFor(QRect rect) {
	update(rect.marginsAdded({ 1, 1, 1, 1 }));
}

QRect PlayerLayer::pictureRect() const {
	const auto clip = _player->clip();
	const auto video = (clip && clip->player().ready())
		? clip->info().video.size
		: QSize();
	if (video.isEmpty()) {
		return _coverRect;
	}
	// A wide picture goes over the sides of the place of the cover.
	const auto small = (_coverRect.width() <= st::plumaMusicFullSmallCover);
	const auto left = small ? _coverRect.x() : _pictureArea.x();
	const auto width = small ? _coverRect.width() : _pictureArea.width();
	const auto size = video.scaled(
		width,
		_coverRect.height(),
		Qt::KeepAspectRatio);
	return QRect(
		left + (width - size.width()) / 2,
		_coverRect.y() + (_coverRect.height() - size.height()) / 2,
		size.width(),
		size.height());
}

bool PlayerLayer::paintClip(QPainter &p) {
	const auto clip = _player->clip();
	if (!clip
		|| !clip->player().ready()
		|| clip->info().video.size.isEmpty()) {
		return false;
	}
	const auto rect = pictureRect();
	const auto size = rect.size() * style::DevicePixelRatio();
	const auto small = (_coverRect.width() <= st::plumaMusicFullSmallCover);
	const auto frame = clip->frame({
		.resize = size,
		.outer = size,
		.rounding = Images::CornersMaskRef(ClipCorners(small)),
	});
	if (frame.isNull()) {
		return false;
	}
	p.drawImage(rect, frame);
	return true;
}

void PlayerLayer::paintSeekMark(QPainter &p) {
	const auto shown = _seekMark.value(0.);
	if (shown <= 0. || !_seekMark.animating()) {
		return;
	}
	const auto picture = pictureRect();
	const auto size = st::plumaMusicFullSeekMark;
	const auto half = picture.width() / 2;
	const auto rect = QRect(
		(picture.x()
			+ (_seekMarkForward ? half : 0)
			+ (half - size) / 2),
		picture.y() + (picture.height() - size) / 2,
		size,
		size);
	auto hq = PainterHighQualityEnabler(p);
	p.setPen(Qt::NoPen);
	p.setBrush(QColor(0, 0, 0, int(130 * shown)));
	p.drawEllipse(rect);
	p.setPen(QColor(255, 255, 255, int(255 * shown)));
	p.setFont(st::plumaMusicFullSeekMarkFont);
	const auto seconds = QString::number(kSeekStep / 1000);
	p.drawText(
		rect,
		Qt::AlignCenter,
		(_seekMarkForward ? u"+"_q : QString(QChar(0x2212))) + seconds);
}

void PlayerLayer::paintMoving(
		QPainter &p,
		const QString &text,
		const style::font &font,
		int top) {
	const auto available = _titleRect.width();
	const auto width = font->width(text);
	const auto left = _titleRect.x();
	if (width <= available || anim::Disabled()) {
		p.drawText(
			left,
			top + font->ascent,
			font->elided(text, available));
		return;
	}
	if (!_moving.animating()) {
		_moving.start();
	}
	// It stands, goes until its copy is where it was, and stands again.
	const auto round = width + st::plumaMusicFullMarqueeSkip;
	const auto duration = crl::time(round) * 1000
		/ style::ConvertScale(kMovingSpeed);
	const auto now = (crl::now() - _movingSince) % (kMovingPause + duration);
	const auto shift = (now <= kMovingPause)
		? 0.
		: ((now - kMovingPause) * round / float64(duration));
	p.save();
	p.setClipRect(
		QRect(left, top, available, font->height),
		Qt::IntersectClip);
	for (const auto x : { left - shift, left - shift + round }) {
		p.drawText(QPointF(x, top + font->ascent), text);
	}
	p.restore();
}

void PlayerLayer::seekBy(crl::time by) {
	_player->seek(std::clamp(
		_player->position() + by,
		crl::time(0),
		_player->duration()));
	_seekMarkForward = (by > 0);
	_seekMark.stop();
	_seekMark.start(
		[=] { updateFor(pictureRect()); },
		1.,
		0.,
		kSeekMarkDuration,
		anim::easeInCubic);
}

void PlayerLayer::mouseDoubleClickEvent(QMouseEvent *e) {
	const auto picture = pictureRect();
	if (e->button() == Qt::LeftButton && picture.contains(e->pos())) {
		seekBy((e->pos().x() < picture.center().x())
			? -kSeekStep
			: kSeekStep);
	} else {
		LayerWidget::mouseDoubleClickEvent(e);
	}
}

void PlayerLayer::keyPressEvent(QKeyEvent *e) {
	const auto key = e->key();
	if (key == Qt::Key_Escape) {
		closeLayer();
	} else if (key == Qt::Key_Space) {
		_player->playPause();
	} else if (key == Qt::Key_Left || key == Qt::Key_Right) {
		seekBy((key == Qt::Key_Left) ? -kSeekStep : kSeekStep);
	} else {
		e->ignore();
		return;
	}
	e->accept();
}

void PlayerLayer::doSetInnerFocus() {
	setFocus();
}

} // namespace PlumaMusic
