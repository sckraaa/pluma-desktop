/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "pluma_music/pluma_music_palette.h"

class PhotoData;

namespace Data {
class PhotoMedia;
} // namespace Data

namespace Main {
class Session;
} // namespace Main

namespace PlumaMusic {

struct Track;
struct Album;
struct Artist;
struct Playlist;

// What stands for a track, an album, an artist or a playlist: its picture,
// which the server gives as a photo, or generated colours where it has none.
struct Cover {
	enum class Symbol {
		Note,
		Artist,
		Heart,
		History,
		Download,
	};

	PhotoData *photo = nullptr;
	Palette palette;
	Symbol symbol = Symbol::Note;
	// Written over the colours in place of the symbol: the name of a mix.
	QString title;
};

// Of the parts of the library: no playlist has these colours.
[[nodiscard]] Cover LikedCover();
[[nodiscard]] Cover HistoryCover();
[[nodiscard]] Cover DownloadsCover();
[[nodiscard]] Cover MakeCover(const Track &track);
[[nodiscard]] Cover MakeCover(const Album &album);
[[nodiscard]] Cover MakeCover(const Artist &artist);
[[nodiscard]] Cover MakeCover(const Playlist &playlist);

// Paints the covers of a widget and loads the pictures they need; the widget
// is repainted when one came.
class Covers final {
public:
	Covers(not_null<Main::Session*> session, Fn<void()> repaint);
	~Covers();

	static constexpr auto kCircle = -1;

	void paint(
		QPainter &p,
		const Cover &cover,
		QRect rect,
		int radius);
	// The picture alone, for one that is turned; null while it is loaded.
	[[nodiscard]] const QImage &image(
		const Cover &cover,
		int size,
		int radius);

private:
	struct Key {
		PhotoData *photo = nullptr;
		uint32 color = 0;
		int size = 0;
		int radius = 0;

		friend inline auto operator<=>(const Key &, const Key &) = default;
	};
	struct Prepared {
		QImage image;
		bool full = false;
	};

	[[nodiscard]] QImage generate(const Palette &palette, int size) const;
	bool prepare(Prepared &to, not_null<PhotoData*> photo, int size);

	const not_null<Main::Session*> _session;
	const Fn<void()> _repaint;
	base::flat_map<
		not_null<PhotoData*>,
		std::shared_ptr<Data::PhotoMedia>> _views;
	base::flat_map<Key, Prepared> _prepared;
	int _ratio = 0;
	rpl::lifetime _loading;

};

} // namespace PlumaMusic
