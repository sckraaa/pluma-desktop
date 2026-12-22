/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include <algorithm>

namespace PlumaMusic {

// How the cards of a shelf share its width.
struct CardsFit {
	int columns = 1; // That are seen at once.
	int width = 0; // Of a card.
};

// As many cards as fit at their least width, and all of them wider, so that
// the last one ends where the shelf does. A row of fewer cards than that is
// stretched up to the most a card may take.
[[nodiscard]] inline CardsFit FitCards(
		int available,
		int count,
		int least,
		int most,
		int skip,
		bool stretch) {
	const auto columns = std::max((available + skip) / (least + skip), 1);
	const auto shared = (stretch && count > 0)
		? std::min(columns, count)
		: columns;
	const auto width = (available - (shared - 1) * skip) / shared;
	return { columns, std::clamp(width, std::min(least, most), most) };
}

} // namespace PlumaMusic
