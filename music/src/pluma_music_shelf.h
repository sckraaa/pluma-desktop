/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "pluma_music/pluma_music_cover.h"
#include "ui/effects/animations.h"
#include "ui/rp_widget.h"

namespace style {
struct PlumaMusicCards;
} // namespace style

namespace PlumaMusic {

// A row of cards that scrolls sideways: by the wheel, by a drag, by its arrows
// and by the keyboard. Cards of different kinds are rows one under another on a
// wide page, all of them seen.
class Shelf final : public Ui::RpWidget {
public:
	enum class Kind {
		Square, // An album, a playlist, a mix.
		Round, // An artist.
		Featured, // A wide coloured card with a caption and a play button.
		Mixed, // Albums, playlists and artists together.
	};
	struct Card {
		Cover cover;
		QString caption; // Of a featured one.
		QString title;
		QString subtitle;
		// The covers fanned out on a featured card, when it has no picture.
		std::vector<Cover> fan;
		Palette palette;
		bool round = false; // An artist among the mixed ones.
		Fn<void()> open;
		Fn<void()> play; // The button over the picture, if there is one.
	};

	Shelf(
		QWidget *parent,
		not_null<Main::Session*> session,
		Kind kind,
		std::vector<Card> cards);

	QAccessible::Role accessibilityRole() override;
	Qt::FocusPolicy accessibilityFocusPolicy() override;
	std::optional<Qt::Orientation> accessibilityOrientation() const override;
	int accessibilityChildCount() const override;
	QString accessibilityChildName(int index) const override;
	QAccessible::Role accessibilityChildRole() const override;
	QAccessible::State accessibilityChildState(int index) const override;
	QRect accessibilityChildRect(int index) const override;
	bool accessibilityChildSupportsActions(int index) const override;
	quintptr accessibilityChildIdentity(int index) const override;
	int accessibilityChildIndexByIdentity(quintptr identity) const override;
	void accessibilityChildSetFocus(quintptr identity) override;
	void accessibilityChildActivate(quintptr identity) override;

protected:
	int resizeGetHeight(int newWidth) override;
	void paintEvent(QPaintEvent *e) override;
	void wheelEvent(QWheelEvent *e) override;
	void mouseMoveEvent(QMouseEvent *e) override;
	void mousePressEvent(QMouseEvent *e) override;
	void mouseReleaseEvent(QMouseEvent *e) override;
	void leaveEventHook(QEvent *e) override;
	void keyPressEvent(QKeyEvent *e) override;
	void focusInEvent(QFocusEvent *e) override;
	void focusOutEvent(QFocusEvent *e) override;

private:
	enum class Part {
		None,
		Card,
		Play,
		Previous,
		Next,
	};
	struct Over {
		Part part = Part::None;
		int index = -1;

		friend inline bool operator==(const Over &, const Over &) = default;
	};

	[[nodiscard]] bool isRound(int index) const;
	[[nodiscard]] QRect cardRect(int index) const;
	[[nodiscard]] QRect playRect(int index) const;
	[[nodiscard]] QRect arrowRect(bool next) const;
	[[nodiscard]] Over overAt(QPoint position) const;
	[[nodiscard]] int scrollMax() const;
	[[nodiscard]] int scrollNow() const;
	void setOver(Over over);
	void scrollTo(int value, anim::type animated);
	void scrollToCard(int index);
	void activate(Over over);
	void setFocused(int index);
	void paintFeatured(QPainter &p, int index, QRect rect);
	void paintTexts(QPainter &p, int index, QRect rect);
	void paintArrow(QPainter &p, bool next);

	const Kind _kind;
	// By the width of the shelf: a wide one has other cards and fills itself
	// with them.
	const style::PlumaMusicCards *_st = nullptr;
	QSize _size;
	int _padding = 0;
	int _columns = 0; // When the cards are rows one under another.
	const std::vector<Card> _cards;
	Covers _covers;

	int _scroll = 0;
	Ui::Animations::Simple _scrollAnimation;
	Over _over;
	Over _pressed;
	QPoint _pressedAt;
	int _pressedScroll = 0;
	bool _dragging = false;
	bool _entered = false;
	int _focused = -1;

};

} // namespace PlumaMusic
