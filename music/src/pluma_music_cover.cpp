/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_cover.h"

#include "data/data_file_origin.h"
#include "data/data_photo.h"
#include "data/data_photo_media.h"
#include "data/data_session.h"
#include "main/main_session.h"
#include "pluma_music/pluma_music_types.h"
#include "ui/image/image.h"
#include "ui/image/image_prepare.h"
#include "ui/painter.h"
#include "styles/style_pluma_music.h"

namespace PlumaMusic {
namespace {

constexpr auto kLikedPalette = Palette{ 0x6FA4FF, 0x8B6BFF, 0xB9A8FF };
constexpr auto kHistoryPalette = Palette{ 0xFF9A62, 0xF0567A, 0xFFC7A0 };
constexpr auto kDownloadsPalette = Palette{ 0x4CC9A0, 0x2A8FBD, 0xA5F0D2 };

[[nodiscard]] QColor FromHex(uint32 rgb) {
	return QColor(QRgb(rgb) | 0xFF000000U);
}

[[nodiscard]] const style::icon &SymbolIcon(Cover::Symbol symbol, int size) {
	switch (symbol) {
	case Cover::Symbol::Heart:
		return (size >= 2 * st::plumaMusicCoverHeartMedium.width())
			? st::plumaMusicCoverHeartMedium
			: st::plumaMusicCoverHeart;
	case Cover::Symbol::History: return st::plumaMusicCoverHistory;
	case Cover::Symbol::Download: return st::plumaMusicCoverDownload;
	case Cover::Symbol::Artist:
		return (size >= 2 * st::plumaMusicCoverArtistMedium.width())
			? st::plumaMusicCoverArtistMedium
			: st::plumaMusicCoverArtist;
	case Cover::Symbol::Note:
		return (size >= 2 * st::plumaMusicCoverIconLarge.width())
			? st::plumaMusicCoverIconLarge
			: (size >= 2 * st::plumaMusicCoverIconMedium.width())
			? st::plumaMusicCoverIconMedium
			: st::plumaMusicCoverIcon;
	}
	Unexpected("Symbol value in SymbolIcon.");
}

[[nodiscard]] QImage Rounded(QImage &&image, int radius) {
	return (radius == Covers::kCircle)
		? Images::Circle(std::move(image))
		: radius
		? Images::Round(std::move(image), Images::CornersMask(radius))
		: std::move(image);
}

} // namespace

Cover LikedCover() {
	return { .palette = kLikedPalette, .symbol = Cover::Symbol::Heart };
}

Cover HistoryCover() {
	return { .palette = kHistoryPalette, .symbol = Cover::Symbol::History };
}

Cover DownloadsCover() {
	return { .palette = kDownloadsPalette, .symbol = Cover::Symbol::Download };
}

Cover MakeCover(const Track &track) {
	return {
		.photo = track.cover,
		.palette = PaletteBySeed(track.albumId ? track.albumId : track.id),
	};
}

Cover MakeCover(const Album &album) {
	return { .photo = album.cover, .palette = PaletteBySeed(album.id) };
}

Cover MakeCover(const Artist &artist) {
	return {
		.photo = artist.photo,
		.palette = PaletteBySeed(artist.id),
		.symbol = Cover::Symbol::Artist,
	};
}

Cover MakeCover(const Playlist &playlist) {
	return {
		.photo = playlist.cover,
		.palette = PaletteBySeed(playlist.id),
	};
}

Covers::Covers(not_null<Main::Session*> session, Fn<void()> repaint)
: _session(session)
, _repaint(std::move(repaint)) {
}

Covers::~Covers() = default;

QImage Covers::generate(const Palette &palette, int size) const {
	auto result = QImage(
		QSize(size, size) * _ratio,
		QImage::Format_ARGB32_Premultiplied);
	result.setDevicePixelRatio(_ratio);
	auto p = QPainter(&result);
	auto hq = PainterHighQualityEnabler(p);
	auto gradient = QLinearGradient(QPointF(0, 0), QPointF(size, size));
	gradient.setColorAt(0., FromHex(palette.from));
	gradient.setColorAt(1., FromHex(palette.till));
	p.fillRect(QRect(0, 0, size, size), gradient);

	const auto glowCenter = QPointF(size * 0.8, size * 0.22);
	auto glow = QRadialGradient(glowCenter, size * 0.55);
	auto color = FromHex(palette.glow);
	color.setAlphaF(0.75);
	glow.setColorAt(0., color);
	color.setAlphaF(0.);
	glow.setColorAt(1., color);
	p.fillRect(QRect(0, 0, size, size), glow);

	const auto rings = QPointF(size * 0.12, size * 0.92);
	p.setBrush(Qt::NoBrush);
	const auto line = std::max(size * 0.012, 1.);
	p.setPen(QPen(QColor(255, 255, 255, 56), line));
	p.drawEllipse(rings, size * 0.475, size * 0.475);
	p.setPen(QPen(QColor(255, 255, 255, 36), line));
	p.drawEllipse(rings, size * 0.31, size * 0.31);
	return result;
}

bool Covers::prepare(Prepared &to, not_null<PhotoData*> photo, int size) {
	auto &view = _views[photo];
	if (!view) {
		view = photo->createMediaView();
	}
	const auto wanted = (size * _ratio > 160)
		? Data::PhotoSize::Large
		: Data::PhotoSize::Thumbnail;
	view->wanted(wanted, Data::FileOrigin());

	auto full = view->image(wanted);
	auto best = full;
	for (const auto other : {
		Data::PhotoSize::Large,
		Data::PhotoSize::Thumbnail,
		Data::PhotoSize::Small,
	}) {
		if (!best) {
			best = view->image(other);
		}
	}
	const auto blurred = best ? nullptr : view->thumbnailInline();
	if (full) {
		to.full = true;
	} else if (!_loading) {
		_session->downloaderTaskFinished(
		) | rpl::on_next([=] {
			// Painting asks again for what is still missing.
			const auto finished = base::take(_loading);
			_repaint();
		}, _loading);
	}
	const auto source = best ? best : blurred;
	if (!source) {
		return false;
	}
	auto image = source->original();
	if (blurred) {
		image = Images::Blur(std::move(image));
	}
	const auto side = std::min(image.width(), image.height());
	to.image = image.copy(
		(image.width() - side) / 2,
		(image.height() - side) / 2,
		side,
		side
	).scaled(
		QSize(size, size) * _ratio,
		Qt::IgnoreAspectRatio,
		Qt::SmoothTransformation
	).convertToFormat(QImage::Format_ARGB32_Premultiplied);
	to.image.setDevicePixelRatio(_ratio);
	return true;
}

const QImage &Covers::image(const Cover &cover, int size, int radius) {
	if (const auto ratio = style::DevicePixelRatio(); _ratio != ratio) {
		_ratio = ratio;
		_prepared.clear();
	}
	if (const auto photo = cover.photo) {
		auto &entry = _prepared[Key{ photo, 0, size, radius }];
		if (entry.full) {
			return entry.image;
		} else if (prepare(entry, photo, size)) {
			entry.image = Rounded(std::move(entry.image), radius);
			return entry.image;
		}
	}
	auto &entry = _prepared[Key{ nullptr, cover.palette.from, size, radius }];
	if (!entry.full) {
		entry.image = Rounded(generate(cover.palette, size), radius);
		entry.full = true;
	}
	return entry.image;
}

void Covers::paint(
		QPainter &p,
		const Cover &cover,
		QRect rect,
		int radius) {
	const auto size = rect.width();
	p.drawImage(rect, image(cover, size, radius));
	if (!cover.photo) {
		if (cover.title.isEmpty()) {
			SymbolIcon(cover.symbol, size).paintInCenter(p, rect);
		} else {
			const auto padding = st::plumaMusicMixTitlePadding;
			p.setFont(st::plumaMusicMixTitleFont);
			p.setPen(st::videoPlayIconFg);
			p.drawText(
				rect.marginsRemoved({ padding, padding, padding, padding }),
				Qt::AlignLeft | Qt::AlignBottom | Qt::TextWordWrap,
				cover.title);
		}
	}
	// So that a light cover does not melt into a light background.
	auto hq = PainterHighQualityEnabler(p);
	auto line = st::windowFg->c;
	line.setAlphaF(0.1);
	p.setPen(QPen(line, 1.));
	p.setBrush(Qt::NoBrush);
	const auto inner = QRectF(rect).marginsRemoved({ .5, .5, .5, .5 });
	if (radius == kCircle) {
		p.drawEllipse(inner);
	} else {
		p.drawRoundedRect(inner, radius, radius);
	}
}

} // namespace PlumaMusic
