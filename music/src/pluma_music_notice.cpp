/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_notice.h"

#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "ui/painter.h"
#include "styles/style_pluma_music.h"

namespace PlumaMusic {
namespace {

// A track that is at hand starts sooner than the strip would be read.
constexpr auto kShowDelay = crl::time(400);

} // namespace

Notice::Notice(
	QWidget *parent,
	not_null<Music*> music,
	Fn<bool()> elsewhere)
: RpWidget(parent)
, _music(music)
, _elsewhere(std::move(elsewhere))
, _covers(&music->session(), [=] { update(); })
, _loading([=] { update(); }, st::plumaMusicLoading)
, _cancel(this, st::plumaMusicNoticeCancel)
, _retry(
	this,
	tr::lng_pluma_music_retry(tr::now),
	st::plumaMusicNoticeRetry)
, _showTimer([=] { showNow(); }) {
	hide();

	_cancel->setAccessibleName(tr::lng_cancel(tr::now));
	_cancel->setClickedCallback([=] {
		if (_state.status == Player::Status::Preparing) {
			_music->player().cancelPreparing();
		} else if (_resting) {
			_music->player().hideResting();
		} else {
			hide();
		}
	});
	_retry->setClickedCallback([=] {
		if (_resting) {
			_music->player().resume();
		} else {
			_music->player().retry();
		}
	});

	_music->player().stateValue(
	) | rpl::on_next([=](Player::State state) {
		apply(state);
	}, lifetime());

	_music->player().restingChanges() | rpl::on_next([=] {
		apply(_music->player().state());
	}, lifetime());

	rpl::combine(
		widthValue(),
		_retry->widthValue()
	) | rpl::on_next([=](int width, int) {
		const auto right = st::plumaMusicNoticePadding.right();
		_cancel->moveToRight(right, 0, width);
		_retry->moveToRight(
			right + _cancel->width() + right,
			(st::plumaMusicNoticeHeight - _retry->height()) / 2,
			width);
	}, lifetime());
}

Notice::~Notice() = default;

void Notice::apply(Player::State state) {
	using Status = Player::Status;
	_state = state;
	const auto preparing = (state.status == Status::Preparing);
	const auto failed = (state.status == Status::Failed);
	const auto resting = (preparing || failed)
		? nullptr
		: _music->player().resting();
	_resting = (resting != nullptr);
	if (!preparing && !failed && !_resting) {
		_showTimer.cancel();
		_loading.stop(anim::type::instant);
		hide();
		return;
	}
	const auto track = resting
		? resting->track()
		: _music->player().current();
	_track = track ? *track : std::optional<Track>();
	_retry->setText(_resting
		? tr::lng_pluma_music_listen(tr::now)
		: tr::lng_pluma_music_retry(tr::now));
	_retry->setVisible(_resting || (failed && state.error != Error::Gone));
	if (preparing) {
		_loading.start();
	} else {
		_loading.stop(anim::type::instant);
	}
	if (!isHidden()) {
		accessibilityNameChanged();
		update();
	} else if (failed || _resting) {
		showNow();
	} else {
		_showTimer.callOnce(kShowDelay);
	}
}

void Notice::refresh() {
	hide();
	apply(_music->player().state());
}

void Notice::showNow() {
	if (_track && (!_elsewhere || !_elsewhere())) {
		show();
		raise();
		accessibilityNameChanged();
		update();
	}
}

QString Notice::statusText() const {
	return (_state.status == Player::Status::Failed)
		? PlayErrorText(_state.error)
		: _track
		? _track->performer
		: QString();
}

QString Notice::accessibilityName() {
	return _track
		? (_track->title + u", "_q + statusText())
		: statusText();
}

QAccessible::Role Notice::accessibilityRole() {
	return QAccessible::StatusBar;
}

int Notice::resizeGetHeight(int newWidth) {
	return st::plumaMusicNoticeHeight;
}

void Notice::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	p.fillRect(e->rect(), st::windowBg);
	p.fillRect(0, 0, width(), st::lineWidth, st::shadowFg);
	if (!_track) {
		return;
	}
	const auto &padding = st::plumaMusicNoticePadding;
	const auto size = st::plumaMusicNoticeCover;
	const auto cover = QRect(
		padding.left(),
		(height() - size) / 2,
		size,
		size);
	if (_loading.animating()) {
		const auto loading = st::plumaMusicLoading.size;
		_loading.draw(
			p,
			QPoint(
				cover.x() + (size - loading.width()) / 2,
				cover.y() + (size - loading.height()) / 2),
			width());
	} else {
		_covers.paint(
			p,
			MakeCover(*_track),
			cover,
			st::plumaMusicRowCoverRadius);
	}
	const auto left = cover.x() + size + st::plumaMusicNoticeSkip;
	const auto till = _retry->isHidden() ? _cancel->x() : _retry->x();
	const auto available = till - left - st::plumaMusicNoticeSkip;
	if (available <= 0) {
		return;
	}
	const auto &font = st::plumaMusicNoticeTitleFont;
	p.setFont(font);
	p.setPen(st::windowFg);
	p.drawText(
		left,
		st::plumaMusicNoticeTitleTop + font->ascent,
		font->elided(_track->title, available));
	p.setFont(st::normalFont);
	p.setPen(st::windowSubTextFg);
	p.drawText(
		left,
		st::plumaMusicNoticeTextTop + st::normalFont->ascent,
		st::normalFont->elided(statusText(), available));
}

} // namespace PlumaMusic
