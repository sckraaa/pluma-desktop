/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_bar.h"

#include "data/data_document.h"
#include "history/history.h"
#include "history/history_item.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "media/audio/media_audio.h"
#include "media/player/media_player_instance.h"
#include "pluma_music/pluma_music_actions.h"
#include "pluma_music/pluma_music_full.h"
#include "pluma_music/pluma_music_glass.h"
#include "pluma_music/pluma_music_session.h"
#include "pluma_music/pluma_music_share.h"
#include "ui/painter.h"
#include "window/window_session_controller.h"
#include "styles/style_pluma_music.h"
#include "styles/style_widgets.h"

namespace PlumaMusic {
namespace {

constexpr auto kSong = AudioMsgId::Type::Song;
constexpr auto kSeekStep = crl::time(5000);

} // namespace

Bar::Bar(
	QWidget *parent,
	not_null<Window::SessionController*> controller,
	not_null<QWidget*> source)
: RpWidget(parent)
, _controller(controller)
, _music(&controller->session().plumaMusic())
, _player(&_music->player())
, _source(source)
, _covers(&controller->session(), [=] { update(); })
, _previous(
	this,
	InkButton::Kind::Plain,
	st::plumaMusicInkButton,
	st::plumaMusicBarPrevious)
, _play(
	this,
	InkButton::Kind::Plain,
	st::plumaMusicBarPlaySize,
	st::plumaMusicBarPlay)
, _next(
	this,
	InkButton::Kind::Plain,
	st::plumaMusicInkButton,
	st::plumaMusicBarNext)
, _line(this, [] {
	return Line::Colors{ st::windowActiveTextFg->c, InkColor(0.18) };
})
, _heart(
	this,
	InkButton::Kind::Plain,
	st::plumaMusicInkButton,
	st::plumaMusicInkHeart)
, _lyrics(
	this,
	InkButton::Kind::Plain,
	st::plumaMusicInkButton,
	st::plumaMusicInkLyrics)
, _queue(
	this,
	InkButton::Kind::Plain,
	st::plumaMusicInkButton,
	st::plumaMusicInkQueue)
, _share(
	this,
	InkButton::Kind::Plain,
	st::plumaMusicInkButton,
	st::plumaMusicInkForward) {
	setCursor(style::cur_pointer);
	setupButtons();

	rpl::merge(
		_player->stateValue() | rpl::to_empty,
		Player::QueueChanges(),
		_player->restingChanges(),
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
	refresh();
}

Bar::~Bar() = default;

bool Bar::needed() const {
	return _needed.current();
}

rpl::producer<bool> Bar::neededValue() const {
	return _needed.value();
}

void Bar::setupButtons() {
	_previous->setAccessibleName(tr::lng_shortcuts_media_previous(tr::now));
	_previous->setClickedCallback([=] { step(-1); });
	_next->setAccessibleName(tr::lng_shortcuts_media_next(tr::now));
	_next->setClickedCallback([=] { step(1); });
	_play->setClickedCallback([=] { _player->playPause(); });
	_heart->setClickedCallback([=] {
		if (_track) {
			ToggleSaved(_controller, *_track);
		}
	});
	_lyrics->setAccessibleName(tr::lng_pluma_music_lyrics(tr::now));
	_lyrics->setClickedCallback([=] {
		ShowPlayer(_controller, PlayerPane::Lyrics);
	});
	_queue->setAccessibleName(tr::lng_pluma_music_up_next(tr::now));
	_queue->setClickedCallback([=] {
		ShowPlayer(_controller, PlayerPane::Queue);
	});
	_share->setAccessibleName(tr::lng_context_forward_msg(tr::now));
	_share->setClickedCallback([=] {
		if (_track) {
			ShowShare(_controller->uiShow(), *_track);
		}
	});
	_line->setAccessibleName(tr::lng_pluma_music_now_playing(tr::now));
	_line->setAccessibleValue([=] {
		return MomentText(_player->position() / 1000);
	});
	_line->finishes() | rpl::on_next([=](float64 value) {
		_player->seek(crl::time(value * _player->duration()));
	}, _line->lifetime());
}

void Bar::step(int by) {
	if (_resting) {
		_player->resume(by);
	} else if (by < 0) {
		Media::Player::instance()->previous(kSong);
	} else {
		Media::Player::instance()->next(kSong);
	}
}

void Bar::refresh() {
	const auto now = _player->current();
	const auto resting = _player->resting();
	_resting = (resting != nullptr);
	_track = now
		? *now
		: resting
		? *resting->track()
		: std::optional<Track>();
	_state = _player->state();
	_needed = _track.has_value();
	if (!_track) {
		return;
	}
	const auto status = _state.status;
	const auto playing = (status == Player::Status::Playing);
	_play->setIcon(playing ? st::plumaMusicBarPause : st::plumaMusicBarPlay);
	_play->setAccessibleName((status == Player::Status::Failed)
		? tr::lng_pluma_music_retry(tr::now)
		: playing
		? tr::lng_shortcuts_media_pause(tr::now)
		: tr::lng_pluma_music_listen(tr::now));
	_play->setProgress((status == Player::Status::Preparing)
		? std::make_optional(-1.)
		: std::nullopt);
	const auto instance = Media::Player::instance();
	const auto count = resting ? int(resting->queue.size()) : 0;
	_previous->setDisabled(resting
		? (resting->index <= 0)
		: !instance->previousAvailable(kSong));
	_previous->update();
	_next->setDisabled(resting
		? (resting->index + 1 >= count)
		: !instance->nextAvailable(kSong));
	_next->update();
	const auto saved = _music->saved(Music::Kind::Track, _track->id);
	_heart->setIcon(saved
		? st::plumaMusicInkHeartSaved
		: st::plumaMusicInkHeart);
	_heart->setAccessibleName(saved
		? tr::lng_pluma_music_remove_from_library(tr::now)
		: tr::lng_pluma_music_add_to_library(tr::now));
	refreshPosition();
	accessibilityNameChanged();
	update();
}

void Bar::refreshPosition() {
	const auto resting = _resting ? _player->resting() : nullptr;
	const auto duration = (resting && resting->track())
		? (resting->track()->duration * crl::time(1000))
		: _player->duration();
	const auto position = resting
		? (resting->position * crl::time(1000))
		: _player->position();
	_line->setAttribute(Qt::WA_TransparentForMouseEvents, _resting);
	_line->setValue(duration ? (position / float64(duration)) : 0.);
	_line->setStep(duration ? (kSeekStep / float64(duration)) : 0.);
}

QString Bar::secondText() const {
	return !_track
		? QString()
		: (_state.status == Player::Status::Failed)
		? PlayErrorText(_state.error)
		: _track->performer;
}

QAccessible::Role Bar::accessibilityRole() {
	return QAccessible::ToolBar;
}

QString Bar::accessibilityName() {
	return _track
		? (_track->title + u", "_q + secondText())
		: QString();
}

int Bar::resizeGetHeight(int newWidth) {
	updateLayout(newWidth);
	return st::plumaMusicBarHeight;
}

void Bar::updateLayout(int width) {
	const auto height = st::plumaMusicBarHeight;
	const auto middle = [&](int size) {
		return (height - size) / 2;
	};
	const auto &padding = st::plumaMusicBarPadding;
	auto left = padding.left();
	for (const auto button : {
		_previous.data(),
		_play.data(),
		_next.data(),
	}) {
		button->moveToLeft(left, middle(button->height()), width);
		left += button->width();
	}
	left += st::plumaMusicBarSkip;
	const auto cover = st::plumaMusicBarCover;
	_coverRect = QRect(left, middle(cover), cover, cover);
	left += cover + st::plumaMusicBarTextSkip;

	// In a narrow column the name of the track stays and buttons go.
	const auto button = _heart->width();
	auto right = width - padding.right();
	const auto fit = std::max(
		(right - left - st::plumaMusicBarTextMin) / button,
		0);
	auto shown = 0;
	for (const auto button : {
		_queue.data(),
		_heart.data(),
		_lyrics.data(),
		_share.data(),
	}) {
		button->setVisible(shown < fit);
		++shown;
	}
	for (const auto button : {
		_share.data(),
		_queue.data(),
		_lyrics.data(),
		_heart.data(),
	}) {
		if (!button->isHidden()) {
			right -= button->width();
			button->moveToLeft(right, middle(button->height()), width);
		}
	}
	right -= st::plumaMusicBarSkip;
	_textRect = QRect(
		left,
		st::plumaMusicBarTextTop,
		std::max(right - left, 0),
		st::plumaMusicBarTitleFont->height);
	_line->resizeToWidth(_textRect.width());
	_line->moveToLeft(left, st::plumaMusicBarLineTop, width);
}

void Bar::mousePressEvent(QMouseEvent *e) {
	_pressed = (e->button() == Qt::LeftButton);
}

void Bar::mouseReleaseEvent(QMouseEvent *e) {
	if (e->button() == Qt::LeftButton
		&& base::take(_pressed)
		&& rect().contains(e->pos())) {
		if (_resting) {
			// Opened as it was left; the person starts it.
			_player->resume(0, true);
		}
		ShowPlayer(_controller);
	}
}

void Bar::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	PaintGlass(p, this, _source, rect(), height() / 2);
	if (!_track) {
		return;
	}
	_covers.paint(
		p,
		MakeCover(*_track),
		_coverRect,
		st::plumaMusicBarCoverRadius);

	const auto &title = st::plumaMusicBarTitleFont;
	const auto &font = st::plumaMusicBarTextFont;
	const auto second = secondText();
	const auto dot = second.isEmpty() ? QString() : u" \u00B7 "_q;
	const auto available = _textRect.width();
	const auto secondWidth = font->width(dot + second);
	// The name gives up its end only when both cannot be shown at half.
	const auto name = title->elided(
		_track->title,
		std::max(available - secondWidth, available * 3 / 5));
	const auto nameWidth = title->width(name);
	const auto baseline = _textRect.y() + title->ascent;
	p.setFont(title);
	p.setPen(InkColor());
	p.drawText(_textRect.x(), baseline, name);
	if (available > nameWidth) {
		p.setFont(font);
		p.setPen((_state.status == Player::Status::Failed)
			? st::attentionButtonFg->c
			: InkColor(0.6));
		p.drawText(
			_textRect.x() + nameWidth,
			baseline,
			font->elided(dot + second, available - nameWidth));
	}
}

ChatsBarCover::ChatsBarCover(QWidget *parent) : RpWidget(parent) {
	setAttribute(Qt::WA_TransparentForMouseEvents);
	resize(st::plumaMusicChatsBarCover, st::plumaMusicChatsBarCover);
	hide();
}

ChatsBarCover::~ChatsBarCover() = default;

void ChatsBarCover::showFor(const AudioMsgId &id) {
	const auto track = Player::PlayingTrack(id);
	if (!track) {
		hide();
		return;
	}
	// Music of another account goes on playing in this one's window.
	const auto session = &id.audio()->session();
	if (_session != session) {
		_session = session;
		_covers = std::make_unique<Covers>(session, [=] { update(); });
		session->lifetime().add(crl::guard(this, [=] {
			if (_session == session) {
				_session = nullptr;
				_covers = nullptr;
				hide();
			}
		}));
	}
	_cover = MakeCover(*track);
	show();
	update();
}

void ChatsBarCover::paintEvent(QPaintEvent *e) {
	if (_covers) {
		auto p = QPainter(this);
		_covers->paint(p, _cover, rect(), st::plumaMusicChatsBarCoverRadius);
	}
}

} // namespace PlumaMusic
