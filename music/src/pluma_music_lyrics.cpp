/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_lyrics.h"

#include "lang/lang_keys.h"
#include "pluma_music/pluma_music_downloads.h"
#include "pluma_music/pluma_music_ink.h"
#include "ui/painter.h"
#include "styles/style_pluma_music.h"

namespace PlumaMusic {
namespace {

constexpr auto kScrollDuration = crl::time(400);
constexpr auto kLightDuration = crl::time(250);
constexpr auto kLeftAlone = crl::time(4000);
constexpr auto kDimmed = 0.35;

} // namespace

class LyricsPane::Inner final : public Ui::RpWidget {
public:
	Inner(QWidget *parent, const Lyrics &lyrics);

	// True if another line sounds now.
	bool setPosition(crl::time position);
	[[nodiscard]] bool synced() const;
	[[nodiscard]] QRect currentRect() const;
	[[nodiscard]] rpl::producer<crl::time> seeks() const;

protected:
	int resizeGetHeight(int newWidth) override;
	void visibleTopBottomUpdated(int visibleTop, int visibleBottom) override;
	void paintEvent(QPaintEvent *e) override;
	void mouseMoveEvent(QMouseEvent *e) override;
	void mousePressEvent(QMouseEvent *e) override;
	void mouseReleaseEvent(QMouseEvent *e) override;
	void leaveEventHook(QEvent *e) override;

private:
	struct Line {
		crl::time time = 0;
		Ui::Text::String text = { st::plumaMusicLyricsMinWidth };
		int top = 0;
		int height = 0;
	};
	[[nodiscard]] int lineAt(QPoint position) const;
	void setOver(int index);

	const bool _synced = false;
	std::vector<Line> _lines;
	int _current = -1;
	int _previous = -1;
	int _over = -1;
	int _pressed = -1;
	int _visibleTop = 0;
	int _visibleBottom = 0;
	Ui::Animations::Simple _light;
	rpl::event_stream<crl::time> _seeks;

};

LyricsPane::Inner::Inner(QWidget *parent, const Lyrics &lyrics)
: RpWidget(parent)
, _synced(lyrics.synced) {
	setMouseTracking(_synced);
	for (const auto &line : lyrics.lines) {
		auto &added = _lines.emplace_back();
		added.time = std::max(line.time, crl::time(0));
		added.text.setText(
			(_synced
				? st::plumaMusicLyricsStyle
				: st::plumaMusicLyricsPlainStyle),
			// A line without words is a pause of the voice.
			(line.text.isEmpty() && _synced) ? u"\u266A"_q : line.text,
			kPlainTextOptions);
	}
}

bool LyricsPane::Inner::synced() const {
	return _synced;
}

rpl::producer<crl::time> LyricsPane::Inner::seeks() const {
	return _seeks.events();
}

bool LyricsPane::Inner::setPosition(crl::time position) {
	if (!_synced) {
		return false;
	}
	const auto after = ranges::upper_bound(
		_lines,
		position,
		ranges::less(),
		&Line::time);
	const auto now = int(after - begin(_lines)) - 1;
	if (_current == now) {
		return false;
	}
	_previous = std::exchange(_current, now);
	_light.start([=] { update(); }, 0., 1., kLightDuration);
	update();
	return true;
}

QRect LyricsPane::Inner::currentRect() const {
	return (_current >= 0)
		? QRect(0, _lines[_current].top, width(), _lines[_current].height)
		: QRect(0, 0, width(), 0);
}

int LyricsPane::Inner::resizeGetHeight(int newWidth) {
	const auto skip = _synced
		? st::plumaMusicLyricsSkip
		: st::plumaMusicLyricsPlainSkip;
	const auto &padding = st::plumaMusicLyricsPadding;
	const auto width = std::max(
		newWidth - padding.left() - padding.right(),
		1);
	auto top = padding.top();
	for (auto &line : _lines) {
		line.top = top;
		line.height = std::max(
			line.text.countHeight(width),
			line.text.style()->font->height);
		top += line.height + skip;
	}
	return top + padding.bottom();
}

void LyricsPane::Inner::visibleTopBottomUpdated(
		int visibleTop,
		int visibleBottom) {
	_visibleTop = visibleTop;
	_visibleBottom = visibleBottom;
	update();
}

void LyricsPane::Inner::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	const auto clip = e->rect();
	const auto &padding = st::plumaMusicLyricsPadding;
	const auto available = width() - padding.left() - padding.right();
	const auto light = _light.value(1.);
	// The lines go out at the edges of what is seen.
	const auto fade = float64(st::plumaMusicLyricsFade);
	const auto visible = [&](const Line &line) {
		const auto middle = line.top + line.height / 2.;
		const auto edge = std::min(
			middle - _visibleTop,
			_visibleBottom - middle);
		return std::clamp(edge / fade, 0., 1.);
	};
	for (auto i = 0; i != int(_lines.size()); ++i) {
		const auto &line = _lines[i];
		if (line.top + line.height < clip.y()
			|| line.top > clip.y() + clip.height()) {
			continue;
		}
		const auto bright = !_synced
			? 0.9
			: (i == _current)
			? (kDimmed + (1. - kDimmed) * light)
			: (i == _previous)
			? (1. - (1. - kDimmed) * light)
			: (i == _over)
			? 0.6
			: kDimmed;
		p.setPen(InkColor(bright * visible(line)));
		line.text.draw(p, {
			.position = { padding.left(), line.top },
			.availableWidth = available,
		});
	}
}

int LyricsPane::Inner::lineAt(QPoint position) const {
	if (!_synced) {
		return -1;
	}
	for (auto i = 0; i != int(_lines.size()); ++i) {
		const auto &line = _lines[i];
		if (position.y() >= line.top
			&& position.y() < line.top + line.height) {
			return i;
		}
	}
	return -1;
}

void LyricsPane::Inner::setOver(int index) {
	if (_over != index) {
		_over = index;
		setCursor((_over >= 0) ? style::cur_pointer : style::cur_default);
		update();
	}
}

void LyricsPane::Inner::mouseMoveEvent(QMouseEvent *e) {
	setOver(lineAt(e->pos()));
}

void LyricsPane::Inner::leaveEventHook(QEvent *e) {
	setOver(-1);
}

void LyricsPane::Inner::mousePressEvent(QMouseEvent *e) {
	if (e->button() == Qt::LeftButton) {
		_pressed = lineAt(e->pos());
	}
}

void LyricsPane::Inner::mouseReleaseEvent(QMouseEvent *e) {
	const auto pressed = std::exchange(_pressed, -1);
	if (e->button() == Qt::LeftButton
		&& pressed >= 0
		&& pressed == lineAt(e->pos())) {
		_seeks.fire_copy(_lines[pressed].time);
	}
}

LyricsPane::LyricsPane(QWidget *parent, not_null<Music*> music)
: RpWidget(parent)
, _music(music)
, _scroll(this, st::plumaMusicInkScroll) {
	_scroll->events() | rpl::filter([](not_null<QEvent*> e) {
		return (e->type() == QEvent::Wheel);
	}) | rpl::on_next([=] {
		_touchedAt = crl::now();
		_scrollAnimation.stop();
	}, lifetime());
	events() | rpl::filter([=](not_null<QEvent*> e) {
		return _failed && (e->type() == QEvent::MouseButtonRelease);
	}) | rpl::on_next([=] {
		load();
	}, lifetime());
}

LyricsPane::~LyricsPane() {
	_music->cancel(_requestId);
}

rpl::producer<crl::time> LyricsPane::seeks() const {
	return _seeks.events();
}

void LyricsPane::setTrack(TrackId id) {
	if (_id != id) {
		_id = id;
		load();
	}
}

void LyricsPane::load() {
	_music->cancel(base::take(_requestId));
	_scrollAnimation.stop();
	_touchedAt = 0;
	_failed = false;
	_inner = nullptr;
	_scroll->takeWidget<QWidget>().destroy();
	_scroll->hide();
	setCursor(style::cur_default);
	_message = _id ? tr::lng_contacts_loading(tr::now) : QString();
	update();
	if (!_id) {
		return;
	}
	const auto id = _id;
	const auto kept = _music->downloads().lyrics(id);
	if (kept) {
		showLines(*kept);
	}
	_requestId = _music->requestLyrics(id, [=](Lyrics lyrics) {
		_requestId = 0;
		// The words may have been mended since they were kept.
		if (!kept || !(*kept == lyrics)) {
			_music->downloads().keepLyrics(id, lyrics);
			showLines(lyrics);
		}
	}, [=](Error error) {
		_requestId = 0;
		if (kept) {
			return;
		}
		_failed = (error != Error::Gone);
		_message = _failed
			? (LoadErrorText(error)
				+ '\n'
				+ tr::lng_pluma_music_retry(tr::now))
			: tr::lng_pluma_music_no_lyrics(tr::now);
		setCursor(_failed ? style::cur_pointer : style::cur_default);
		update();
	});
}

void LyricsPane::showLines(const Lyrics &lyrics) {
	const auto words = ranges::any_of(lyrics.lines, [](
			const LyricsLine &line) {
		return !line.text.trimmed().isEmpty();
	});
	if (!words) {
		_message = tr::lng_pluma_music_no_lyrics(tr::now);
		update();
		return;
	}
	_message = QString();
	_inner = _scroll->setOwnedWidget(
		object_ptr<Inner>(_scroll, lyrics)).data();
	rpl::combine(
		_scroll->scrollTopValue(),
		_scroll->heightValue(),
		_inner->heightValue()
	) | rpl::on_next([=](int top, int height, int) {
		_inner->setVisibleTopBottom(top, top + height);
	}, _inner->lifetime());
	_inner->seeks() | rpl::on_next([=](crl::time time) {
		_touchedAt = 0;
		_seeks.fire_copy(time);
	}, _inner->lifetime());
	_scroll->show();
	resizeEvent(nullptr);
	_scroll->scrollToY(0);
	update();
}

void LyricsPane::setPosition(crl::time position) {
	if (_inner && _inner->setPosition(position)) {
		follow(anim::type::normal);
	}
}

void LyricsPane::follow(anim::type animated) {
	if (!_inner
		|| !_inner->synced()
		|| (_touchedAt && crl::now() - _touchedAt < kLeftAlone)) {
		return;
	}
	const auto rect = _inner->currentRect();
	const auto to = std::clamp(
		rect.y() - _scroll->height() * 3 / 10,
		0,
		_scroll->scrollTopMax());
	const auto from = _scroll->scrollTop();
	_scrollAnimation.stop();
	if (animated == anim::type::instant || from == to) {
		_scroll->scrollToY(to);
		return;
	}
	_scrollAnimation.start([=] {
		_scroll->scrollToY(int(base::SafeRound(_scrollAnimation.value(to))));
	}, from, to, kScrollDuration, anim::sineInOut);
}

void LyricsPane::resizeEvent(QResizeEvent *e) {
	_scroll->setGeometry(rect());
	if (_inner) {
		_inner->resizeToWidth(_scroll->width());
		follow(anim::type::instant);
	}
}

void LyricsPane::paintEvent(QPaintEvent *e) {
	if (_message.isEmpty()) {
		return;
	}
	auto p = QPainter(this);
	p.setFont(st::plumaMusicInkMessageFont);
	p.setPen(InkColor(0.6));
	p.drawText(
		rect().marginsRemoved(st::plumaMusicLyricsPadding),
		Qt::AlignCenter | Qt::TextWordWrap,
		_message);
}

} // namespace PlumaMusic
