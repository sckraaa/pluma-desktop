/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_types.h"

#include "data/data_session.h"
#include "lang/lang_keys.h"

namespace PlumaMusic {
namespace {

[[nodiscard]] PhotoData *ParsePhoto(
		not_null<Data::Session*> owner,
		const tl::conditional<MTPPhoto> &photo) {
	return (photo && photo->type() == mtpc_photo)
		? owner->processPhoto(*photo).get()
		: nullptr;
}

template <typename Result, typename List, typename Parse>
[[nodiscard]] std::vector<Result> ParseList(
		not_null<Data::Session*> owner,
		const List &list,
		Parse parse) {
	auto result = std::vector<Result>();
	result.reserve(list.v.size());
	for (const auto &entry : list.v) {
		result.push_back(parse(owner, entry));
	}
	return result;
}

} // namespace

Track ParseTrack(
		not_null<Data::Session*> owner,
		const MTPPlumaMusicTrack &data) {
	const auto &fields = data.data();
	return Track{
		.id = int64(fields.vid().v),
		.title = qs(fields.vtitle()),
		.performer = qs(fields.vperformer()),
		.album = qs(fields.valbum().value_or_empty()),
		.albumId = int64(fields.valbum_id().value_or_empty()),
		.artistId = int64(fields.vartist_id().value_or_empty()),
		.duration = fields.vduration().v,
		.cover = ParsePhoto(owner, fields.vcover()),
		.explicitContent = fields.is_explicit(),
		.unavailable = fields.is_unavailable(),
		.hasClip = fields.is_has_clip(),
		.hasLyrics = fields.is_has_lyrics(),
	};
}

Album ParseAlbum(
		not_null<Data::Session*> owner,
		const MTPPlumaMusicAlbum &data) {
	const auto &fields = data.data();
	return Album{
		.id = int64(fields.vid().v),
		.title = qs(fields.vtitle()),
		.performer = qs(fields.vperformer()),
		.artistId = int64(fields.vartist_id().value_or_empty()),
		.year = fields.vyear().value_or_empty(),
		.cover = ParsePhoto(owner, fields.vcover()),
	};
}

Artist ParseArtist(
		not_null<Data::Session*> owner,
		const MTPPlumaMusicArtist &data) {
	const auto &fields = data.data();
	return Artist{
		.id = int64(fields.vid().v),
		.name = qs(fields.vname()),
		.photo = ParsePhoto(owner, fields.vphoto()),
	};
}

Playlist ParsePlaylist(
		not_null<Data::Session*> owner,
		const MTPPlumaMusicPlaylist &data) {
	const auto &fields = data.data();
	return Playlist{
		.id = int64(fields.vid().v),
		.accessHash = uint64(fields.vaccess_hash().v),
		.title = qs(fields.vtitle()),
		.about = qs(fields.vabout().value_or_empty()),
		.cover = ParsePhoto(owner, fields.vcover()),
		.count = fields.vtracks_count().v,
		.mine = fields.is_creator(),
	};
}

std::vector<Track> ParseTracks(
		not_null<Data::Session*> owner,
		const MTPVector<MTPPlumaMusicTrack> &list) {
	return ParseList<Track>(owner, list, ParseTrack);
}

HomeSection ParseHomeSection(
		not_null<Data::Session*> owner,
		const MTPPlumaMusicSection &data) {
	const auto &fields = data.data();
	auto result = HomeSection{ .kind = qs(fields.vkind()) };
	if (const auto list = fields.vtracks()) {
		result.tracks = ParseTracks(owner, *list);
	}
	if (const auto list = fields.valbums()) {
		result.albums = ParseList<Album>(owner, *list, ParseAlbum);
	}
	if (const auto list = fields.vartists()) {
		result.artists = ParseList<Artist>(owner, *list, ParseArtist);
	}
	return result;
}

Items ParseItems(
		not_null<Data::Session*> owner,
		const MTPDplumaMusic_items &data) {
	return Items{
		.count = data.vcount().v,
		.tracks = ParseTracks(owner, data.vtracks()),
		.albums = ParseList<Album>(owner, data.valbums(), ParseAlbum),
		.artists = ParseList<Artist>(owner, data.vartists(), ParseArtist),
		.playlists = ParseList<Playlist>(
			owner,
			data.vplaylists(),
			ParsePlaylist),
		.nextOffset = qs(data.vnext_offset().value_or_empty()),
	};
}

Error ParseError(const QString &type) {
	if (type == u"MUSIC_TRACK_PREPARING"_q) {
		return Error::Preparing;
	} else if (type == u"MUSIC_TRACK_UNAVAILABLE"_q
		|| type == u"MUSIC_TRACK_INVALID"_q) {
		return Error::Gone;
	} else if (type == u"MUSIC_UNAVAILABLE"_q) {
		return Error::Unavailable;
	} else if (type == u"MUSIC_PLAYLIST_INVALID"_q) {
		return Error::NoPlaylist;
	}
	return Error::Failed;
}

QString PlayErrorText(Error error) {
	switch (error) {
	case Error::Preparing: return tr::lng_pluma_music_preparing_long(tr::now);
	case Error::Gone: return tr::lng_pluma_music_track_unavailable(tr::now);
	case Error::Unavailable: return tr::lng_pluma_music_unavailable(tr::now);
	case Error::NoPlaylist:
	case Error::Failed: return tr::lng_pluma_music_play_failed(tr::now);
	}
	Unexpected("Error value in PlayErrorText.");
}

QString LoadErrorText(Error error) {
	return (error == Error::Unavailable)
		? tr::lng_pluma_music_unavailable(tr::now)
		: tr::lng_pluma_music_load_failed(tr::now);
}

QString ActionErrorText(Error error) {
	return (error == Error::Unavailable)
		? tr::lng_pluma_music_unavailable(tr::now)
		: tr::lng_pluma_music_action_failed(tr::now);
}

QString MomentText(int seconds) {
	const auto now = std::max(seconds, 0);
	return u"%1:%2"_q.arg(now / 60).arg(now % 60, 2, 10, QChar('0'));
}

} // namespace PlumaMusic
