/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "history/view/media/history_view_media.h"
#include "pluma_music/pluma_music_cover.h"
#include "pluma_music/pluma_music_types.h"
#include "ui/text/text.h"
#include "ui/text/text.h"

namespace Ui {
class InfiniteRadialAnimation;
class RippleAnimation;
} // namespace Ui

namespace PlumaMusic {

// A track in a message. Its round cover is the play button. The line under
// the names only shows, nobody drags it: it is there while this message
// plays, and from the start if the message has a timecode, where it stands.
class TrackBubble final : public HistoryView::Media {
public:
	TrackBubble(
		not_null<HistoryView::Element*> parent,
		not_null<HistoryItem*> realParent,
		const Track &track,
		TimeId startFrom);
	~TrackBubble();

	void draw(
		QPainter &p,
		const HistoryView::PaintContext &context) const override;
	HistoryView::TextState textState(
		QPoint point,
		HistoryView::StateRequest request) const override;

	bool toggleSelectionByHandlerClick(
		const ClickHandlerPtr &p) const override;
	bool dragItemByHandler(const ClickHandlerPtr &p) const override;
	bool hideMessageText() const override;
	bool needsBubble() const override;
	bool customInfoLayout() const override;
	bool allowsFastShare() const override;
	void refreshParentId(not_null<HistoryItem*> realParent) override;

	bool hasHeavyPart() const override;
	void unloadHeavyPart() override;

private:
	// What of the player is about this message.
	struct Now {
		bool current = false;
		bool preparing = false;
		bool playing = false;
		crl::time position = 0;
		crl::time duration = 0;
	};

	QSize countOptimalSize() override;
	QSize countCurrentSize(int newWidth) override;

	[[nodiscard]] Now now() const;
	[[nodiscard]] bool showsLine(const Now &now) const;
	[[nodiscard]] int lineTop() const;
	[[nodiscard]] int topMinus() const;
	void refresh();
	void createLink();

	const Track _track;
	const TimeId _startFrom = 0;
	FullMsgId _realId;
	Ui::Text::String _title;
	Ui::Text::String _performer;
	ClickHandlerPtr _play;
	mutable std::unique_ptr<Covers> _covers;
	mutable std::unique_ptr<Ui::InfiniteRadialAnimation> _preparing;
	bool _lineShown = false;
	rpl::lifetime _lifetime;

};

// An album or a playlist in a message: a card as of a link, with one button.
class CardBubble final : public HistoryView::Media {
public:
	CardBubble(not_null<HistoryView::Element*> parent, const Album &album);
	CardBubble(
		not_null<HistoryView::Element*> parent,
		const Playlist &playlist);
	~CardBubble();

	void draw(
		QPainter &p,
		const HistoryView::PaintContext &context) const override;
	HistoryView::TextState textState(
		QPoint point,
		HistoryView::StateRequest request) const override;

	bool toggleSelectionByHandlerClick(
		const ClickHandlerPtr &p) const override;
	bool dragItemByHandler(const ClickHandlerPtr &p) const override;
	bool hideMessageText() const override;
	bool needsBubble() const override;
	bool customInfoLayout() const override;
	bool allowsFastShare() const override;
	void clickHandlerPressedChanged(
		const ClickHandlerPtr &p,
		bool pressed) override;

	bool hasHeavyPart() const override;
	void unloadHeavyPart() override;

private:
	CardBubble(
		not_null<HistoryView::Element*> parent,
		Cover cover,
		const QString &kind,
		const QString &title,
		const QString &about,
		ClickHandlerPtr open);

	QSize countOptimalSize() override;
	QSize countCurrentSize(int newWidth) override;

	[[nodiscard]] QRect outerRect(QSize size) const;
	[[nodiscard]] int bottomInfoPadding() const;
	[[nodiscard]] int textWidth(int width) const;

	const style::QuoteStyle &_st;
	const Cover _cover;
	Ui::Text::String _kind;
	Ui::Text::String _title;
	Ui::Text::String _about;
	const QString _button;
	const ClickHandlerPtr _open;
	mutable std::unique_ptr<Covers> _covers;
	mutable std::unique_ptr<Ui::RippleAnimation> _ripple;
	mutable QPoint _lastPoint;

};

} // namespace PlumaMusic
