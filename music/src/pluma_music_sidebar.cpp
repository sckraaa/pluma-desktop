/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once
#include "pluma_music/pluma_music_sidebar.h"

#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "pluma_music/pluma_music_actions.h"
#include "pluma_music/pluma_music_cover.h"
#include "pluma_music/pluma_music_glass.h"
#include "pluma_music/pluma_music_rows.h"
#include "ui/wrap/padding_wrap.h"
#include "ui/abstract_button.h"
#include "ui/painter.h"
#include "window/window_session_controller.h"
#include "styles/style_pluma_music.h"
#include "styles/style_widgets.h"

namespace PlumaMusic {
namespace {

// Of the list of the liked tracks: no playlist has these colours.
constexpr auto kFavoritesPalette = Palette{ 0x6FA4FF, 0x8B6BFF, 0xB9A8FF };
constexpr auto kChosenOpacity = 0.18;

void PaintRound(QPainter &p, QRect rect, int radius, const QColor &color) {
	auto hq = PainterHighQualityEnabler(p);
	p.setPen(Qt::NoPen);
	p.setBrush(color);
	p.drawRoundedRect(rect, radius, radius);
}

[[nodiscard]] QColor ChosenBg() {
	auto result = st::windowActiveTextFg->c;
	result.setAlphaF(kChosenOpacity);
	return result;
}

class RoundAdd final : public Ui::AbstractButton {
public:
	explicit RoundAdd(QWidget *parent) : AbstractButton(parent) {
		resize(st::plumaMusicNavAdd, st::plumaMusicNavAdd);
	}

protected:
	void onStateChanged(State was, StateChangeSource source) override {
		update();
	}
	void paintEvent(QPaintEvent *e) override {
		auto p = QPainter(this);
		PaintRound(p, rect(), height() / 2, (isOver() || isDown())
			? ChosenBg()
			: st::windowBgOver->c);
		st::plumaMusicNavAddIcon.paintInCenter(p, rect());
	}

};

class ChatsPill final : public Ui::AbstractButton {
public:
	ChatsPill(QWidget *parent, not_null<QWidget*> source)
	: AbstractButton(parent)
	, _source(source) {
		tr::lng_recent_chats(
		) | rpl::on_next([=](const QString &text) {
			_text = text;
			setAccessibleName(text);
			const auto &padding = st::plumaMusicChatsPillPadding;
			resize(
				(2 * padding
					+ st::plumaMusicChatsPillIcon.width()
					+ st::plumaMusicChatsPillSkip
					+ st::plumaMusicChatsPillFont->width(text)),
				st::plumaMusicChatsPill);
			update();
		}, lifetime());
	}

protected:
	void onStateChanged(State was, StateChangeSource source) override {
		update();
	}
	void paintEvent(QPaintEvent *e) override {
		auto p = QPainter(this);
		PaintGlass(p, this, _source, rect(), height() / 2);
		if (isOver() || isDown()) {
			PaintRound(p, rect(), height() / 2, ChosenBg());
		}
		const auto &icon = st::plumaMusicChatsPillIcon;
		const auto &font = st::plumaMusicChatsPillFont;
		auto left = st::plumaMusicChatsPillPadding;
		icon.paint(p, left, (height() - icon.height()) / 2, width());
		left += icon.width() + st::plumaMusicChatsPillSkip;
		p.setFont(font);
		p.setPen(st::windowFg);
		p.drawText(left, (height() - font->height) / 2 + font->ascent, _text);
	}

private:
	const not_null<QWidget*> _source;
	QString _text;

};

} // namespace

struct Sidebar::RowDescriptor {
	const style::icon *icon = nullptr;
	Cover cover; // Without an icon.
	QString title;
	QString about;
};

class Sidebar::Row final : public Ui::AbstractButton {
public:
	Row(
		QWidget *parent,
		not_null<Main::Session*> session,
		RowDescriptor descriptor)
	: AbstractButton(parent)
	, _descriptor(std::move(descriptor))
	, _covers(session, [=] { update(); }) {
		setAccessibleName(_descriptor.about.isEmpty()
			? _descriptor.title
			: (_descriptor.title + u", "_q + _descriptor.about));
	}

	void setChosen(bool chosen) {
		if (_chosen != chosen) {
			_chosen = chosen;
			update();
		}
	}

protected:
	int resizeGetHeight(int newWidth) override {
		return _descriptor.icon
			? st::plumaMusicNavRow
			: st::plumaMusicNavPlaylist;
	}
	void onStateChanged(State was, StateChangeSource source) override {
		update();
	}
	void paintEvent(QPaintEvent *e) override {
		auto p = QPainter(this);
		const auto margin = st::plumaMusicNavMargin;
		const auto row = rect().marginsRemoved({ margin, 0, margin, 0 });
		if (_chosen) {
			PaintRound(p, row, st::plumaMusicNavRadius, ChosenBg());
		} else if (isOver() || isDown()) {
			PaintRound(
				p,
				row,
				st::plumaMusicNavRadius,
				st::windowBgOver->c);
		}
		const auto &fg = _chosen ? st::windowActiveTextFg : st::windowFg;
		const auto inner = row.x() + st::plumaMusicNavIconLeft;
		const auto draw = [&](
				const QString &text,
				const style::font &font,
				int left,
				int top) {
			p.setFont(font);
			p.drawText(
				left,
				top + font->ascent,
				font->elided(text, row.x() + row.width() - margin - left));
		};
		p.setPen(fg);
		if (const auto icon = _descriptor.icon) {
			icon->paint(p, inner, (height() - icon->height()) / 2, width());
			const auto &font = st::plumaMusicNavFont;
			draw(
				_descriptor.title,
				font,
				row.x() + st::plumaMusicNavTextLeft,
				(height() - font->height) / 2);
			return;
		}
		const auto size = st::plumaMusicNavCover;
		_covers.paint(
			p,
			_descriptor.cover,
			QRect(
				row.x() + margin,
				(height() - size) / 2,
				size,
				size),
			st::plumaMusicNavCoverRadius);
		const auto left = row.x() + st::plumaMusicNavPlaylistTextLeft;
		p.setPen(fg);
		draw(
			_descriptor.title,
			st::plumaMusicNavPlaylistTitleFont,
			left,
			st::plumaMusicNavPlaylistTitleTop);
		p.setPen(st::windowSubTextFg);
		draw(
			_descriptor.about,
			st::plumaMusicNavPlaylistAboutFont,
			left,
			st::plumaMusicNavPlaylistAboutTop);
	}

private:
	const RowDescriptor _descriptor;
	Covers _covers;
	bool _chosen = false;

};

Sidebar::Sidebar(
	QWidget *parent,
	not_null<Window::SessionController*> controller,
	const std::vector<Playlist> &playlists,
	std::optional<Error> error)
: VerticalLayout(parent)
, _controller(controller) {
	add(object_ptr<Ui::FixedHeightWidget>(this, st::plumaMusicNavTop));
	addRow(HomePage(), {
		.icon = &st::plumaMusicNavHome,
		.title = tr::lng_pluma_music_main(tr::now),
	});
	addRow(LibraryPage(), {
		.icon = &st::plumaMusicNavLibrary,
		.title = tr::lng_pluma_music_library(tr::now),
	});
	addHeader();
	addRow(LibraryListPage{ Filter::Tracks }, {
		.cover = {
			.palette = kFavoritesPalette,
			.symbol = Cover::Symbol::Heart,
		},
		.title = tr::lng_pluma_music_favorite_tracks(tr::now),
		.about = tr::lng_pluma_music_favorite_tracks_about(tr::now),
	});
	for (const auto &playlist : playlists) {
		addRow(PlaylistPage{ playlist }, {
			.cover = MakeCover(playlist),
			.title = playlist.title,
			.about = !playlist.about.isEmpty()
				? playlist.about
				: playlist.mine
				? tr::lng_pluma_music_your_playlist(tr::now)
				: tr::lng_pluma_music_playlist(tr::now),
		});
	}
	if (error) {
		AddMessage(
			this,
			LoadErrorText(*error),
			QString(),
			tr::lng_pluma_music_retry(tr::now),
			[=] { _retries.fire({}); });
	}
	add(object_ptr<Ui::FixedHeightWidget>(this, st::plumaMusicNavBottom));
}

Sidebar::~Sidebar() = default;

void Sidebar::addRow(PageId id, RowDescriptor descriptor) {
	const auto row = add(object_ptr<Row>(
		this,
		&_controller->session(),
		std::move(descriptor)));
	row->setClickedCallback([=] {
		_choices.fire_copy(id);
	});
	_rows.emplace_back(std::move(id), row);
}

void Sidebar::addHeader() {
	const auto wrap = add(object_ptr<Ui::FixedHeightWidget>(
		this,
		st::plumaMusicNavHeader));
	const auto left = st::plumaMusicNavMargin + st::plumaMusicNavIconLeft;
	wrap->paintRequest() | rpl::on_next([=] {
		auto p = QPainter(wrap);
		const auto &font = st::plumaMusicNavHeaderFont;
		p.setFont(font);
		p.setPen(st::windowSubTextFg);
		p.drawText(
			left,
			(wrap->height() - font->height) / 2 + font->ascent,
			tr::lng_pluma_music_playlists(tr::now));
	}, wrap->lifetime());
	const auto plus = Ui::CreateChild<RoundAdd>(wrap);
	plus->setAccessibleName(tr::lng_pluma_music_new_playlist(tr::now));
	plus->setClickedCallback([controller = _controller] {
		ShowCreatePlaylist(controller, {}, true);
	});
	wrap->widthValue() | rpl::on_next([=](int width) {
		plus->moveToRight(
			left - st::plumaMusicNavMargin / 2,
			(wrap->height() - plus->height()) / 2,
			width);
	}, plus->lifetime());
	plus->show();
}

void Sidebar::setChosen(const PageId &page, const PageId &root) {
	const auto find = [&](const PageId &id) {
		return ranges::find_if(_rows, [&](const auto &row) {
			return SamePage(row.first, id);
		});
	};
	auto chosen = find(page);
	if (chosen == end(_rows)) {
		chosen = find(root);
	}
	for (auto i = begin(_rows); i != end(_rows); ++i) {
		i->second->setChosen(i == chosen);
	}
}

rpl::producer<PageId> Sidebar::choices() const {
	return _choices.events();
}

rpl::producer<> Sidebar::retries() const {
	return _retries.events();
}

object_ptr<Ui::AbstractButton> CreateChatsPill(
		QWidget *parent,
		not_null<QWidget*> source) {
	return object_ptr<ChatsPill>(parent, source);
}

} // namespace PlumaMusic
