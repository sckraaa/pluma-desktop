/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_rows.h"

#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "pluma_music/pluma_music_layout.h"
#include "settings/settings_common.h"
#include "ui/effects/radial_animation.h"
#include "ui/effects/ripple_animation.h"
#include "ui/widgets/buttons.h"
#include "ui/widgets/labels.h"
#include "ui/wrap/vertical_layout.h"
#include "ui/painter.h"
#include "styles/style_pluma_music.h"
#include "styles/style_settings.h"
#include "styles/style_widgets.h"

namespace PlumaMusic {
namespace {

class CoverRow final : public Ui::RippleButton {
public:
	CoverRow(
		QWidget *parent,
		not_null<Main::Session*> session,
		CoverRowDescriptor descriptor);

protected:
	int resizeGetHeight(int newWidth) override;
	void paintEvent(QPaintEvent *e) override;

private:
	const CoverRowDescriptor _descriptor;
	Covers _covers;

};

CoverRow::CoverRow(
	QWidget *parent,
	not_null<Main::Session*> session,
	CoverRowDescriptor descriptor)
: RippleButton(parent, st::defaultRippleAnimationBgOver)
, _descriptor(std::move(descriptor))
, _covers(session, [=] { update(); }) {
	setAccessibleName(_descriptor.subtitle.isEmpty()
		? _descriptor.title
		: (_descriptor.title + u", "_q + _descriptor.subtitle));
}

int CoverRow::resizeGetHeight(int newWidth) {
	return st::plumaMusicRowHeight;
}

void CoverRow::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	if (isOver() || isDown()) {
		p.fillRect(e->rect(), st::windowBgOver);
	}
	paintRipple(p, 0, 0);

	const auto size = st::plumaMusicRowCover;
	const auto padding = ContentPadding(width());
	_covers.paint(
		p,
		_descriptor.cover,
		QRect(
			padding,
			(height() - size) / 2,
			size,
			size),
		(_descriptor.round
			? Covers::kCircle
			: st::plumaMusicRowCoverRadius));

	const auto left = padding
		- st::plumaMusicPadding.left()
		+ st::plumaMusicRowTextLeft;
	const auto available = width() - left - padding;
	const auto &font = st::plumaMusicRowTitleFont;
	const auto single = _descriptor.subtitle.isEmpty();
	p.setFont(font);
	p.setPen(st::windowFg);
	p.drawText(
		left,
		(single
			? ((height() - font->height) / 2)
			: st::plumaMusicRowTitleTop) + font->ascent,
		font->elided(_descriptor.title, available));
	if (!single) {
		const auto &font = st::plumaMusicRowSubtitleFont;
		p.setFont(font);
		p.setPen(st::windowSubTextFg);
		p.drawText(
			left,
			st::plumaMusicRowSubtitleTop + font->ascent,
			font->elided(_descriptor.subtitle, available));
	}
}

class IconTileButton final : public Ui::RippleButton {
public:
	IconTileButton(QWidget *parent, IconTile descriptor);

	// It has the look of a tile, and is a row across the page otherwise.
	void setTile(bool tile);

protected:
	void paintEvent(QPaintEvent *e) override;

	QImage prepareRippleMask() const override;
	QPoint prepareRippleStartPosition() const override;

private:
	const style::icon &_icon;
	QString _text;
	bool _tile = false;

};

IconTileButton::IconTileButton(QWidget *parent, IconTile descriptor)
: RippleButton(parent, st::defaultRippleAnimationBgOver)
, _icon(*descriptor.icon) {
	std::move(descriptor.text) | rpl::on_next([=](const QString &text) {
		_text = text;
		setAccessibleName(text);
		update();
	}, lifetime());
	setClickedCallback(std::move(descriptor.open));
}

void IconTileButton::setTile(bool tile) {
	_tile = tile;
	update();
}

void IconTileButton::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	const auto over = isOver() || isDown();
	if (_tile) {
		auto hq = PainterHighQualityEnabler(p);
		p.setPen(Qt::NoPen);
		p.setBrush(over ? st::windowBgRipple : st::windowBgOver);
		p.drawRoundedRect(
			rect(),
			st::plumaMusicTileRadius,
			st::plumaMusicTileRadius);
	} else if (over) {
		p.fillRect(e->rect(), st::windowBgOver);
	}
	paintRipple(p, 0, 0);

	const auto left = _tile
		? st::plumaMusicTileIconLeft
		: st::plumaMusicTileRowIconLeft;
	_icon.paint(p, left, (height() - _icon.height()) / 2, width());
	const auto textLeft = left
		+ _icon.width()
		+ st::plumaMusicTileTextSkip;
	const auto &font = _tile
		? st::plumaMusicTileFont
		: st::plumaMusicTileRowFont;
	p.setFont(font);
	p.setPen(st::windowBoldFg);
	p.drawText(
		textLeft,
		(height() - font->height) / 2 + font->ascent,
		font->elided(_text, width() - textLeft - left));
}

QImage IconTileButton::prepareRippleMask() const {
	return _tile
		? Ui::RippleAnimation::RoundRectMask(size(), st::plumaMusicTileRadius)
		: Ui::RippleAnimation::RectMask(size());
}

QPoint IconTileButton::prepareRippleStartPosition() const {
	return mapFromGlobal(QCursor::pos());
}

class IconTiles final : public Ui::RpWidget {
public:
	IconTiles(QWidget *parent, std::vector<IconTile> tiles);

protected:
	int resizeGetHeight(int newWidth) override;

private:
	std::vector<not_null<IconTileButton*>> _buttons;

};

IconTiles::IconTiles(QWidget *parent, std::vector<IconTile> tiles)
: RpWidget(parent) {
	_buttons.reserve(tiles.size());
	for (auto &tile : tiles) {
		_buttons.push_back(
			Ui::CreateChild<IconTileButton>(this, std::move(tile)));
	}
}

int IconTiles::resizeGetHeight(int newWidth) {
	const auto wide = WideContent(newWidth);
	const auto padding = wide ? ContentPadding(newWidth) : 0;
	const auto skip = wide ? st::plumaMusicTileSkip : 0;
	const auto available = newWidth - 2 * padding;
	const auto columns = wide
		? std::min(
			FitCards(
				available,
				int(_buttons.size()),
				st::plumaMusicTileLeast,
				available,
				skip,
				false).columns,
			st::plumaMusicTileColumns)
		: 1;
	const auto width = (available - (columns - 1) * skip) / columns;
	const auto height = wide
		? st::plumaMusicTileHeight
		: st::plumaMusicTileRowHeight;
	auto index = 0;
	for (const auto &button : _buttons) {
		button->setTile(wide);
		button->resize(width, height);
		button->moveToLeft(
			padding + (index % columns) * (width + skip),
			(index / columns) * (height + skip),
			newWidth);
		++index;
	}
	const auto rows = (index + columns - 1) / columns;
	return rows * height + std::max(rows - 1, 0) * skip;
}

class ShelfTitle final : public Ui::AbstractButton {
public:
	ShelfTitle(
		QWidget *parent,
		rpl::producer<QString> text,
		bool opens,
		bool narrowOnly);

	QAccessible::Role accessibilityRole() override;

protected:
	int resizeGetHeight(int newWidth) override;
	void paintEvent(QPaintEvent *e) override;

private:
	const bool _opens = false;
	const bool _narrowOnly = false;
	QString _text;

};

ShelfTitle::ShelfTitle(
	QWidget *parent,
	rpl::producer<QString> text,
	bool opens,
	bool narrowOnly)
: AbstractButton(parent)
, _opens(opens)
, _narrowOnly(narrowOnly) {
	setPointerCursor(opens);
	if (!opens) {
		setAttribute(Qt::WA_TransparentForMouseEvents);
		setFocusPolicy(Qt::NoFocus);
	}
	std::move(text) | rpl::on_next([=](const QString &text) {
		_text = text;
		setAccessibleName(text);
		update();
	}, lifetime());
}

QAccessible::Role ShelfTitle::accessibilityRole() {
	return _opens ? QAccessible::Button : QAccessible::Heading;
}

int ShelfTitle::resizeGetHeight(int newWidth) {
	const auto wide = WideContent(newWidth);
	return (wide && _narrowOnly)
		? 0
		: wide
		? st::plumaMusicShelfTitleHeightWide
		: st::plumaMusicShelfTitleHeight;
}

void ShelfTitle::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	const auto wide = WideContent(width());
	const auto &font = wide
		? st::plumaMusicShelfTitleFontWide
		: st::plumaMusicShelfTitleFont;
	const auto &arrow = st::plumaMusicShelfTitleArrow;
	const auto padding = ContentPadding(width());
	const auto skip = _opens
		? (st::plumaMusicShelfTitleArrowSkip + arrow.width())
		: 0;
	const auto text = font->elided(
		_text,
		width() - 2 * padding - skip);
	const auto top = wide
		? st::plumaMusicShelfTitleTopWide
		: st::plumaMusicShelfTitleTop;
	p.setFont(font);
	p.setPen(st::windowBoldFg);
	p.drawText(padding, top + font->ascent, text);
	if (_opens) {
		arrow.paint(
			p,
			(padding
				+ font->width(text)
				+ st::plumaMusicShelfTitleArrowSkip),
			top + (font->height - arrow.height()) / 2,
			width());
	}
}

} // namespace

bool WideContent(int width) {
	return (width >= st::plumaMusicWideContent);
}

int ContentPadding(int width) {
	return WideContent(width)
		? st::plumaMusicWidePadding
		: st::plumaMusicPadding.left();
}

not_null<Ui::AbstractButton*> AddCoverRow(
		not_null<Ui::VerticalLayout*> container,
		not_null<Main::Session*> session,
		CoverRowDescriptor descriptor) {
	return container->add(object_ptr<CoverRow>(
		container,
		session,
		std::move(descriptor)));
}

not_null<Ui::AbstractButton*> AddIconRow(
		not_null<Ui::VerticalLayout*> container,
		rpl::producer<QString> text,
		const style::icon &icon) {
	return Settings::AddButtonWithIcon(
		container,
		std::move(text),
		st::plumaMusicLibraryButton,
		{ &icon });
}

void AddIconTiles(
		not_null<Ui::VerticalLayout*> container,
		std::vector<IconTile> tiles) {
	container->add(object_ptr<IconTiles>(container, std::move(tiles)));
}

void AddShelfTitle(
		not_null<Ui::VerticalLayout*> container,
		rpl::producer<QString> text,
		Fn<void()> open,
		bool narrowOnly) {
	const auto title = container->add(object_ptr<ShelfTitle>(
		container,
		std::move(text),
		open != nullptr,
		narrowOnly));
	if (open) {
		title->setClickedCallback(std::move(open));
	}
}

not_null<Ui::RpWidget*> AddLoading(
		not_null<Ui::VerticalLayout*> container) {
	const auto result = container->add(object_ptr<Ui::RpWidget>(container));
	result->resize(container->width(), st::plumaMusicLoadingHeight);
	const auto animation = result->lifetime().make_state<
		Ui::InfiniteRadialAnimation>(
			[=] { result->update(); },
			st::plumaMusicLoading);
	animation->start();
	result->paintRequest() | rpl::on_next([=] {
		auto p = QPainter(result);
		const auto size = st::plumaMusicLoading.size;
		animation->draw(
			p,
			QPoint(
				(result->width() - size.width()) / 2,
				(result->height() - size.height()) / 2),
			result->width());
	}, result->lifetime());
	return result;
}

void AddMessage(
		not_null<Ui::VerticalLayout*> container,
		const QString &title,
		const QString &about,
		const QString &button,
		Fn<void()> clicked) {
	container->add(
		object_ptr<Ui::FlatLabel>(
			container,
			title,
			st::plumaMusicMessageTitle),
		st::plumaMusicMessagePadding,
		style::al_justify);
	if (!about.isEmpty()) {
		container->add(
			object_ptr<Ui::FlatLabel>(
				container,
				about,
				st::plumaMusicMessageAbout),
			st::plumaMusicMessageAboutPadding,
			style::al_justify);
	}
	if (!button.isEmpty()) {
		container->add(
			object_ptr<Ui::RoundButton>(
				container,
				rpl::single(button),
				st::plumaMusicMessageButton),
			st::plumaMusicMessageAboutPadding,
			style::al_top
		)->setClickedCallback(std::move(clicked));
	}
}

} // namespace PlumaMusic
