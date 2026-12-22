/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include <cstdint>

namespace PlumaMusic {

// The colours of a generated cover: the start and the end of its gradient
// and the highlight, as 0xRRGGBB.
struct Palette {
	std::uint32_t from = 0;
	std::uint32_t till = 0;
	std::uint32_t glow = 0;
};

// Eight colour families in an order where neighbours are 135 degrees of hue
// apart: red, green, indigo, amber, teal, pink, lime, blue. The coloured cards
// of a row take them by their place, so two neighbours never look alike,
// whatever the row starts with and however long it is.
inline constexpr auto kOrderedPalettes = 8;
inline constexpr Palette kOrderedPalette[kOrderedPalettes] = {
	{ 0xFF453A, 0xFF7A59, 0xFFB199 },
	{ 0x1FB86A, 0x6BD66B, 0xC6F432 },
	{ 0x4B5BFF, 0x6E8BFF, 0xA7B8FF },
	{ 0xFF9F0A, 0xFFC53D, 0xFFE58A },
	{ 0x00B8B0, 0x2ED3C6, 0x9AF0E6 },
	{ 0xFF3D9A, 0xFF6FB5, 0xFFB3D9 },
	{ 0xA4D420, 0xC9F04D, 0xEAFB9A },
	{ 0x0A84FF, 0x46A6FF, 0x9DD0FF },
};

[[nodiscard]] constexpr const Palette &PaletteByPlace(int start, int place) {
	return kOrderedPalette[(start + place) % kOrderedPalettes];
}

// Something without a picture outside of a row: always the same colours.
// The one that follows it in the order, of other colours.
[[nodiscard]] constexpr const Palette &PaletteAfter(const Palette &palette) {
	for (auto i = 0; i != kOrderedPalettes; ++i) {
		if (kOrderedPalette[i].from == palette.from) {
			return kOrderedPalette[(i + 1) % kOrderedPalettes];
		}
	}
	return kOrderedPalette[0];
}

[[nodiscard]] constexpr const Palette &PaletteBySeed(std::int64_t seed) {
	return kOrderedPalette[std::uint64_t(seed) % kOrderedPalettes];
}

} // namespace PlumaMusic
