/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_rows.h"

#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "settings/settings_common.h"
#include "ui/effects/radial_animation.h"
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
	_covers.paint(
		p,
		_descriptor.cover,
		QRect(
			st::plumaMusicPadding.left(),
			(height() - size) / 2,
			size,
			size),
		(_descriptor.round
			? Covers::kCircle
			: st::plumaMusicRowCoverRadius));

	const auto left = st::plumaMusicRowTextLeft;
	const auto available = width() - left - st::plumaMusicPadding.right();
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

class ShelfTitle final : public Ui::AbstractButton {
public:
	ShelfTitle(QWidget *parent, rpl::producer<QString> text, bool opens);

	QAccessible::Role accessibilityRole() override;

protected:
	int resizeGetHeight(int newWidth) override;
	void paintEvent(QPaintEvent *e) override;

private:
	const bool _opens = false;
	QString _text;

};

ShelfTitle::ShelfTitle(
	QWidget *parent,
	rpl::producer<QString> text,
	bool opens)
: AbstractButton(parent)
, _opens(opens) {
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
	return st::plumaMusicShelfTitleHeight;
}

void ShelfTitle::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	const auto &font = st::plumaMusicShelfTitleFont;
	const auto &arrow = st::plumaMusicShelfTitleArrow;
	const auto &padding = st::plumaMusicPadding;
	const auto skip = _opens
		? (st::plumaMusicShelfTitleArrowSkip + arrow.width())
		: 0;
	const auto text = font->elided(
		_text,
		width() - padding.left() - padding.right() - skip);
	const auto top = st::plumaMusicShelfTitleTop;
	p.setFont(font);
	p.setPen(st::windowBoldFg);
	p.drawText(padding.left(), top + font->ascent, text);
	if (_opens) {
		arrow.paint(
			p,
			(padding.left()
				+ font->width(text)
				+ st::plumaMusicShelfTitleArrowSkip),
			top + (font->height - arrow.height()) / 2,
			width());
	}
}

} // namespace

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

void AddShelfTitle(
		not_null<Ui::VerticalLayout*> container,
		rpl::producer<QString> text,
		Fn<void()> open) {
	const auto title = container->add(object_ptr<ShelfTitle>(
		container,
		std::move(text),
		open != nullptr));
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
