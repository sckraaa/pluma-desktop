/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_widget.h"

#include "lang/lang_keys.h"
#include "ui/widgets/labels.h"
#include "ui/ui_utility.h"
#include "styles/style_pluma_music.h"

namespace PlumaMusic {

Widget::Widget(QWidget *parent)
: RpWidget(parent)
, _title(Ui::CreateChild<Ui::FlatLabel>(
	this,
	tr::lng_pluma_music_title(),
	st::plumaMusicTitle)) {
	widthValue() | rpl::on_next([=](int width) {
		const auto &padding = st::plumaMusicTitlePadding;
		_title->resizeToWidth(
			std::max(width - padding.left() - padding.right(), 0));
		_title->moveToLeft(padding.left(), padding.top(), width);
	}, lifetime());

	paintRequest() | rpl::on_next([=](QRect clip) {
		auto p = QPainter(this);
		p.fillRect(clip, st::windowBg);
	}, lifetime());
}

} // namespace PlumaMusic
