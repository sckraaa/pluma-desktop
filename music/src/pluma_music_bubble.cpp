/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_bubble.h"

#include "core/click_handler_types.h"
#include "data/data_session.h"
#include "history/history.h"
#include "history/history_item.h"
#include "history/view/history_view_cursor_state.h"
#include "history/view/history_view_element.h"
#include "history/view/media/history_view_media_common.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "media/audio/media_audio.h"
#include "media/player/media_player_instance.h"
#include "pluma_music/pluma_music_line.h"
#include "pluma_music/pluma_music_page.h"
#include "pluma_music/pluma_music_player.h"
#include "pluma_music/pluma_music_section.h"
#include "ui/chat/chat_style.h"
#include "ui/effects/radial_animation.h"
#include "ui/effects/ripple_animation.h"
#include "ui/text/format_values.h"
#include "ui/text/text_options.h"
#include "ui/painter.h"
#include "ui/rect.h"
#include "window/window_session_controller.h"
#include "styles/style_chat.h"
#include "styles/style_pluma_music.h"

namespace PlumaMusic {
namespace {

using namespace HistoryView;

constexpr auto kSong = AudioMsgId::Type::Song;

[[nodiscard]] ClickHandlerPtr OpenPage(
		not_null<Main::Session*> session,
		PageId id) {
	const auto weak = base::make_weak(session);
	return std::make_shared<LambdaClickHandler>([=](ClickContext context) {
		const auto my = context.other.value<ClickHandlerContext>();
		const auto controller = my.sessionWindow.get();
		if (controller && &controller->session() == weak.get()) {
			Open(controller, id);
		}
	});
}

[[nodiscard]] QString AlbumAbout(const Album &album) {
	return album.year
		? (album.performer + u" \u00B7 "_q + QString::number(album.year))
		: album.performer;
}

} // namespace

TrackBubble::TrackBubble(
	not_null<Element*> parent,
	not_null<HistoryItem*> realParent,
	const Track &track,
	TimeId startFrom)
: Media(parent)
, _track(track)
, _startFrom(startFrom)
, _realId(realParent->fullId()) {
	_title.setText(
		st::semiboldTextStyle,
		_track.title,
		Ui::NameTextOptions());
	_performer.setText(
		st::defaultTextStyle,
		_track.performer,
		Ui::NameTextOptions());
	createLink();
	_lineShown = showsLine(now());

	history()->session().plumaMusic().player().stateValue(
	) | rpl::skip(1) | rpl::on_next([=] {
		refresh();
	}, _lifetime);
	const auto instance = ::Media::Player::instance();
	rpl::merge(
		instance->trackChanged(),
		instance->stops(kSong) | rpl::map([] { return kSong; })
	) | rpl::filter([](AudioMsgId::Type type) {
		return (type == kSong);
	}) | rpl::on_next([=] {
		refresh();
	}, _lifetime);
	instance->updatedNotifier(
	) | rpl::filter([=](const ::Media::Player::TrackState &state) {
		return (state.id.contextId() == _realId);
	}) | rpl::on_next([=] {
		refresh();
	}, _lifetime);
}

TrackBubble::~TrackBubble() {
	if (base::take(_covers)) {
		_parent->checkHeavyPart();
	}
}

void TrackBubble::createLink() {
	const auto session = &history()->session();
	const auto itemId = _realId;
	_play = std::make_shared<LambdaClickHandler>([=] {
		if (const auto item = session->data().message(itemId)) {
			session->plumaMusic().player().toggleMessage(item);
		}
	});
}

void TrackBubble::refreshParentId(not_null<HistoryItem*> realParent) {
	if (_realId != realParent->fullId()) {
		_realId = realParent->fullId();
		createLink();
	}
}

auto TrackBubble::now() const -> Now {
	auto result = Now();
	const auto &player = history()->session().plumaMusic().player();
	if (player.awaitedMessage() == _realId) {
		result.current = result.preparing = true;
		result.position = player.position();
		result.duration = _track.duration * crl::time(1000);
		return result;
	}
	using namespace ::Media::Player;
	const auto state = instance()->getState(kSong);
	if (state.id.contextId() != _realId
		|| !Player::Playing(state.id)
		|| IsStoppedOrStopping(state.state)) {
		return result;
	}
	result.current = true;
	result.playing = ShowPauseIcon(state.state);
	result.duration = player.duration();
	result.position = (state.frequency > 0)
		? ((state.position * crl::time(1000)) / state.frequency)
		: player.position();
	return result;
}

bool TrackBubble::showsLine(const Now &now) const {
	return now.current || (_startFrom > 0);
}

void TrackBubble::refresh() {
	const auto shown = showsLine(now());
	if (_lineShown != shown) {
		_lineShown = shown;
		history()->owner().requestViewResize(_parent);
	} else {
		repaint();
	}
}

int TrackBubble::topMinus() const {
	return isBubbleTop() ? 0 : st::msgFileTopMinus;
}

int TrackBubble::lineTop() const {
	const auto &st = st::msgFileLayout;
	return st.padding.top()
		+ st.thumbSize
		+ st::plumaMusicBubbleLineSkip
		- topMinus();
}

QSize TrackBubble::countOptimalSize() {
	const auto &st = st::msgFileLayout;
	const auto left = st.padding.left() + st.thumbSize + st.thumbSkip;
	const auto right = st.padding.right();
	auto width = st::msgFileMinWidth;
	accumulate_max(width, left + _title.maxWidth() + right);
	accumulate_max(width, left
		+ _performer.maxWidth()
		+ (isBubbleBottom() && !_lineShown
			? (st.thumbSkip + _parent->bottomInfoFirstLineWidth())
			: 0)
		+ right);
	accumulate_min(width, st::msgMaxWidth);
	return countCurrentSize(width);
}

QSize TrackBubble::countCurrentSize(int newWidth) {
	const auto &st = st::msgFileLayout;
	auto height = st.padding.top()
		+ st.thumbSize
		+ st.padding.bottom()
		- topMinus();
	if (_lineShown) {
		height = lineTop()
			+ st::plumaMusicBubbleLine
			+ st::plumaMusicBubbleTimeSkip
			+ st::plumaMusicBubbleTimeFont->height
			+ st::msgPadding.bottom();
	} else if (isBubbleBottom()) {
		const auto needed = st.padding.left()
			+ st.thumbSize
			+ st.thumbSkip
			+ _performer.maxWidth()
			+ st.thumbSkip
			+ _parent->bottomInfoFirstLineWidth()
			+ st.padding.right();
		if (newWidth < needed) {
			height += st::msgDateFont->height - st::msgDateDelta.y();
		}
	}
	return { newWidth, height };
}

void TrackBubble::draw(QPainter &p, const PaintContext &context) const {
	const auto &st = st::msgFileLayout;
	const auto left = st.padding.left() + st.thumbSize + st.thumbSkip;
	const auto available = width() - left - st.padding.right();
	if (available <= 0) {
		return;
	}
	const auto stm = context.messageStyle();
	const auto sti = context.imageStyle();
	const auto top = topMinus();
	const auto now = this->now();
	const auto inner = style::rtlrect(
		st.padding.left(),
		st.padding.top() - top,
		st.thumbSize,
		st.thumbSize,
		width());

	if (!_covers) {
		_covers = std::make_unique<Covers>(&history()->session(), [=] {
			repaint();
		});
		history()->owner().registerHeavyViewPart(_parent);
	}
	_covers->paint(p, MakeCover(_track), inner, Covers::kCircle);
	{
		auto hq = PainterHighQualityEnabler(p);
		p.setPen(Qt::NoPen);
		p.setBrush(context.st->songCoverOverlayFg());
		p.drawEllipse(inner);
		if (context.selected()) {
			p.setBrush(context.textPalette->selectOverlay);
			p.drawEllipse(inner);
		}
	}
	if (now.preparing) {
		const auto &loading = st::plumaMusicRowLoading;
		if (!_preparing) {
			_preparing = std::make_unique<Ui::InfiniteRadialAnimation>(
				[=] { repaint(); },
				loading);
			_preparing->start();
		}
		_preparing->draw(
			p,
			inner.topLeft() + QPoint(
				(inner.width() - loading.size.width()) / 2,
				(inner.height() - loading.size.height()) / 2),
			width());
	} else {
		_preparing = nullptr;
		(now.playing
			? sti->historyFileThumbPause
			: sti->historyFileThumbPlay).paintInCenter(p, inner);
	}

	p.setPen(stm->historyFileNameFg);
	_title.draw(p, {
		.position = { left, st.nameTop - top },
		.outerWidth = width(),
		.availableWidth = available,
		.elisionLines = 1,
	});
	const auto withDate = isBubbleBottom()
		&& !_lineShown
		&& (height() <= st.padding.top()
			+ st.thumbSize
			+ st.padding.bottom()
			- top);
	p.setPen(stm->mediaFg);
	_performer.draw(p, {
		.position = { left, st.statusTop - top },
		.outerWidth = width(),
		.availableWidth = available - (withDate
			? _parent->bottomInfoFirstLineWidth()
			: 0),
		.elisionLines = 1,
	});

	if (_lineShown) {
		const auto position = now.current
			? now.position
			: (_startFrom * crl::time(1000));
		const auto duration = std::max(
			now.duration ? now.duration : (_track.duration * crl::time(1000)),
			crl::time(1));
		PaintLine(
			p,
			style::rtlrect(
				left,
				lineTop(),
				available,
				st::plumaMusicBubbleLine,
				width()),
			position / float64(duration),
			stm->msgWaveformActive->c,
			stm->msgWaveformInactive->c);
		p.setFont(st::plumaMusicBubbleTimeFont);
		p.setPen(stm->msgDateFg);
		p.drawText(
			left,
			(lineTop()
				+ st::plumaMusicBubbleLine
				+ st::plumaMusicBubbleTimeSkip
				+ st::plumaMusicBubbleTimeFont->ascent),
			MomentText(position / 1000));
	}
}

TextState TrackBubble::textState(QPoint point, StateRequest request) const {
	auto result = TextState(_parent);
	// The line and the time under it are not buttons.
	const auto till = _lineShown
		? (lineTop() - st::plumaMusicBubbleLineSkip / 2)
		: height();
	if (QRect(0, 0, width(), till).contains(point)) {
		result.link = _play;
	}
	return result;
}

bool TrackBubble::toggleSelectionByHandlerClick(
		const ClickHandlerPtr &p) const {
	return p == _play;
}

bool TrackBubble::dragItemByHandler(const ClickHandlerPtr &p) const {
	return p == _play;
}

bool TrackBubble::hideMessageText() const {
	return false;
}

bool TrackBubble::needsBubble() const {
	return true;
}

bool TrackBubble::customInfoLayout() const {
	return false;
}

bool TrackBubble::allowsFastShare() const {
	return true;
}

bool TrackBubble::hasHeavyPart() const {
	return (_covers != nullptr);
}

void TrackBubble::unloadHeavyPart() {
	_covers = nullptr;
	_preparing = nullptr;
}

CardBubble::CardBubble(not_null<Element*> parent, const Album &album)
: CardBubble(
	parent,
	MakeCover(album),
	tr::lng_pluma_music_album(tr::now),
	album.title,
	AlbumAbout(album),
	OpenPage(&parent->history()->session(), AlbumPage{ album.id })) {
}

CardBubble::CardBubble(not_null<Element*> parent, const Playlist &playlist)
: CardBubble(
	parent,
	MakeCover(playlist),
	tr::lng_pluma_music_playlist(tr::now),
	playlist.title,
	playlist.about,
	OpenPage(&parent->history()->session(), PlaylistPage{ playlist })) {
}

CardBubble::CardBubble(
	not_null<Element*> parent,
	Cover cover,
	const QString &kind,
	const QString &title,
	const QString &about,
	ClickHandlerPtr open)
: Media(parent)
, _st(st::historyPagePreview)
, _cover(std::move(cover))
, _title(st::plumaMusicCardTextMin)
, _about(st::plumaMusicCardTextMin)
, _button(tr::lng_pluma_music_open(tr::now).toUpper())
, _open(std::move(open)) {
	_kind.setText(st::webPageTitleStyle, kind, Ui::NameTextOptions());
	_title.setText(
		st::webPageTitleStyle,
		title,
		Ui::WebpageTextTitleOptions());
	_about.setText(
		st::webPageDescriptionStyle,
		about,
		Ui::WebpageTextTitleOptions());
}

CardBubble::~CardBubble() {
	if (base::take(_covers)) {
		_parent->checkHeavyPart();
	}
}

int CardBubble::bottomInfoPadding() const {
	return isBubbleBottom()
		? (st::msgDateFont->height
			+ st::msgPadding.bottom()
			- st::msgPadding.left())
		: 0;
}

QRect CardBubble::outerRect(QSize size) const {
	return QRect(QPoint(), size) - QMargins(
		st::msgPadding.left(),
		isBubbleTop() ? st::msgPadding.left() : 0,
		st::msgPadding.right(),
		isBubbleBottom()
			? (st::msgPadding.left() + bottomInfoPadding())
			: 0);
}

int CardBubble::textWidth(int width) const {
	return outerRect({ width, 0 }).width()
		- _st.padding.left()
		- _st.padding.right()
		- st::plumaMusicCardCover
		- st::plumaMusicCardCoverSkip;
}

QSize CardBubble::countOptimalSize() {
	const auto text = std::max({
		_kind.maxWidth(),
		_title.maxWidth(),
		_about.maxWidth(),
	});
	const auto width = std::clamp(
		text + (st::plumaMusicCardWidth - textWidth(st::plumaMusicCardWidth)),
		st::plumaMusicCardWidth,
		st::msgMaxWidth);
	return countCurrentSize(width);
}

QSize CardBubble::countCurrentSize(int newWidth) {
	const auto line = UnitedLineHeight();
	const auto width = std::max(textWidth(newWidth), 1);
	const auto lines = [&](const Ui::Text::String &text) {
		return text.isEmpty()
			? 0
			: std::min(
				(text.countHeight(width) + line - 1) / line,
				st::plumaMusicCardLines);
	};
	const auto texts = (1 + lines(_title) + lines(_about)) * line;
	const auto height = _st.padding.top()
		+ std::max(texts, st::plumaMusicCardCover)
		+ _st.padding.bottom()
		+ st::historyPageButtonHeight;
	const auto margins = 1000 - outerRect({ newWidth, 1000 }).height();
	return { newWidth, height + margins };
}

void CardBubble::draw(QPainter &p, const PaintContext &context) const {
	const auto outer = outerRect(currentSize());
	const auto available = textWidth(width());
	if (available <= 0) {
		return;
	}
	const auto st = context.st;
	const auto stm = context.messageStyle();
	const auto selected = context.selected();
	const auto colorIndex = parent()->contentColorIndex();
	const auto cache = context.outbg
		? stm->replyCache[st->colorPatternIndex(colorIndex)].get()
		: st->coloredReplyCache(selected, colorIndex).get();
	Ui::Text::ValidateQuotePaintCache(*cache, _st);
	Ui::Text::FillQuotePaint(p, outer, *cache, _st);
	if (_ripple) {
		_ripple->paint(p, outer.x(), outer.y(), width(), &cache->bg);
		if (_ripple->empty()) {
			_ripple = nullptr;
		}
	}

	const auto left = outer.x() + _st.padding.left();
	auto top = outer.y() + _st.padding.top();
	const auto size = st::plumaMusicCardCover;
	if (!_covers) {
		_covers = std::make_unique<Covers>(&history()->session(), [=] {
			repaint();
		});
		history()->owner().registerHeavyViewPart(_parent);
	}
	const auto cover = QRect(
		outer.x() + outer.width() - _st.padding.right() - size,
		top + st::plumaMusicCardCoverTop,
		size,
		size);
	const auto radius = st::plumaMusicCardCoverRadius;
	_covers->paint(p, _cover, cover, radius);
	if (selected) {
		auto hq = PainterHighQualityEnabler(p);
		p.setPen(Qt::NoPen);
		p.setBrush(context.textPalette->selectOverlay);
		p.drawRoundedRect(cover, radius, radius);
	}

	const auto line = UnitedLineHeight();
	const auto paint = [&](const Ui::Text::String &text, int lines) {
		if (text.isEmpty()) {
			return;
		}
		text.draw(p, {
			.position = { left, top },
			.outerWidth = width(),
			.availableWidth = available,
			.palette = &stm->textPalette,
			.elisionLines = lines,
		});
		top += std::min(
			(text.countHeight(available) + line - 1) / line,
			lines) * line;
	};
	p.setPen(cache->icon);
	paint(_kind, 1);
	p.setPen(stm->historyTextFg);
	paint(_title, st::plumaMusicCardLines);
	paint(_about, st::plumaMusicCardLines);

	const auto buttonTop = outer.y()
		+ outer.height()
		- st::historyPageButtonHeight;
	auto color = cache->icon;
	color.setAlphaF(color.alphaF() * 0.3);
	p.fillRect(
		left,
		buttonTop,
		outer.width() - _st.padding.left() - _st.padding.right(),
		st::historyPageButtonLine,
		color);
	p.setFont(st::semiboldFont);
	p.setPen(cache->icon);
	p.drawText(
		QRect(
			outer.x(),
			buttonTop,
			outer.width(),
			st::historyPageButtonHeight),
		_button,
		style::al_center);
}

TextState CardBubble::textState(QPoint point, StateRequest request) const {
	auto result = TextState(_parent);
	_lastPoint = point;
	if (outerRect(currentSize()).contains(point)) {
		result.link = _open;
	}
	return result;
}

void CardBubble::clickHandlerPressedChanged(
		const ClickHandlerPtr &p,
		bool pressed) {
	if (p != _open) {
		return;
	} else if (pressed) {
		const auto outer = outerRect(currentSize());
		if (!_ripple) {
			_ripple = std::make_unique<Ui::RippleAnimation>(
				st::defaultRippleAnimation,
				Ui::RippleAnimation::RoundRectMask(
					outer.size(),
					_st.radius),
				[=] { repaint(); });
		}
		_ripple->add(_lastPoint - outer.topLeft());
	} else if (_ripple) {
		_ripple->lastStop();
	}
}

bool CardBubble::toggleSelectionByHandlerClick(
		const ClickHandlerPtr &p) const {
	return p == _open;
}

bool CardBubble::dragItemByHandler(const ClickHandlerPtr &p) const {
	return p == _open;
}

bool CardBubble::hideMessageText() const {
	return false;
}

bool CardBubble::needsBubble() const {
	return true;
}

bool CardBubble::customInfoLayout() const {
	return false;
}

bool CardBubble::allowsFastShare() const {
	return true;
}

bool CardBubble::hasHeavyPart() const {
	return (_covers != nullptr);
}

void CardBubble::unloadHeavyPart() {
	_covers = nullptr;
}

} // namespace PlumaMusic
