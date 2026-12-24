/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_types.h"

#include "data/data_session.h"
#include "lang/lang_keys.h"

#include <QtCore/QJsonObject>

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
		.ownCover = fields.is_own_cover(),
	};
}

Place ParsePlace(
		not_null<Data::Session*> owner,
		const MTPplumaMusic_Player &data) {
	const auto &fields = data.data();
	return Place{
		.queue = ParseTracks(owner, fields.vqueue()),
		.index = fields.vindex().v,
		.position = fields.vposition().v,
		.date = fields.vdate().v,
	};
}

std::vector<Transfer> ParseTransfers(
		not_null<Data::Session*> owner,
		const MTPVector<MTPPlumaMusicTransfer> &list) {
	return ParseList<Transfer>(owner, list, [](
			not_null<Data::Session*> owner,
			const MTPPlumaMusicTransfer &data) {
		const auto &fields = data.data();
		const auto playlist = fields.vplaylist();
		return Transfer{
			.id = int64(fields.vid().v),
			.title = qs(fields.vtitle()),
			.listed = fields.vlisted().v,
			.total = fields.vtotal().v,
			.moved = fields.vmoved().v,
			.missing = fields.vmissing().v,
			.done = fields.is_done(),
			.favorites = fields.is_favorites(),
			.playlist = (playlist
				? ParsePlaylist(owner, *playlist)
				: std::optional<Playlist>()),
		};
	});
}

SignIn ParseSignIn(const MTPPlumaMusicSignIn &data) {
	using Failure = SignIn::Failure;
	const auto &fields = data.data();
	const auto error = qs(fields.verror().value_or_empty());
	return SignIn{
		.id = qs(fields.vid()),
		.done = fields.is_done(),
		.failure = (error.isEmpty()
			? Failure::None
			: (error == u"EMPTY"_q)
			? Failure::Empty
			: (error == u"REFUSED"_q)
			? Failure::Refused
			: (error == u"LIMITED"_q)
			? Failure::Limited
			: (error == u"PARTIAL"_q)
			? Failure::Partial
			: (error == u"TOO_MUCH"_q)
			? Failure::TooMuch
			: Failure::Failed),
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
	} else if (type == u"MUSIC_SIGN_IN_INVALID"_q) {
		return Error::NoSignIn;
	} else if (type == u"MUSIC_LINK_INVALID"_q) {
		return Error::BadLink;
	} else if (type == u"MUSIC_FILE_INVALID"_q) {
		return Error::BadFile;
	} else if (type == u"MUSIC_TRANSFERS_TOO_MUCH"_q) {
		return Error::TooManyTransfers;
	}
	return Error::Failed;
}

QString PlayErrorText(Error error) {
	switch (error) {
	case Error::Preparing: return tr::lng_pluma_music_preparing_long(tr::now);
	case Error::Gone: return tr::lng_pluma_music_track_unavailable(tr::now);
	case Error::Unavailable: return tr::lng_pluma_music_unavailable(tr::now);
	case Error::NoPlaylist:
	case Error::NoSignIn:
	case Error::BadLink:
	case Error::BadFile:
	case Error::TooManyTransfers:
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

QString TransferErrorText(Error error) {
	switch (error) {
	case Error::BadLink:
		return tr::lng_pluma_music_transfer_link_invalid(tr::now);
	case Error::BadFile:
		return tr::lng_pluma_music_transfer_file_invalid(tr::now);
	case Error::TooManyTransfers:
		return tr::lng_pluma_music_transfer_too_many(tr::now);
	default: return ActionErrorText(error);
	}
}

QString SignInFailureText(SignIn::Failure failure) {
	using Failure = SignIn::Failure;
	switch (failure) {
	case Failure::None: return QString();
	case Failure::Empty:
		return tr::lng_pluma_music_transfer_sign_in_empty(tr::now);
	case Failure::Refused:
		return tr::lng_pluma_music_transfer_sign_in_refused(tr::now);
	case Failure::Limited:
		return tr::lng_pluma_music_transfer_sign_in_limited(tr::now);
	case Failure::Partial:
		return tr::lng_pluma_music_transfer_sign_in_partial(tr::now);
	case Failure::TooMuch:
		return tr::lng_pluma_music_transfer_too_many(tr::now);
	case Failure::Failed:
		return tr::lng_pluma_music_transfer_sign_in_failed(tr::now);
	}
	Unexpected("Failure value in SignInFailureText.");
}

QString IdToJson(int64 id) {
	return QString::number(id);
}

int64 IdFromJson(const QJsonValue &value) {
	return value.toString().toLongLong();
}

QJsonObject ToJson(const Track &track) {
	return QJsonObject{
		{ u"id"_q, IdToJson(track.id) },
		{ u"title"_q, track.title },
		{ u"performer"_q, track.performer },
		{ u"album"_q, track.album },
		{ u"album_id"_q, IdToJson(track.albumId) },
		{ u"artist_id"_q, IdToJson(track.artistId) },
		{ u"duration"_q, track.duration },
		{ u"explicit"_q, track.explicitContent },
		{ u"clip"_q, track.hasClip },
		{ u"lyrics"_q, track.hasLyrics },
	};
}

Track TrackFromJson(const QJsonObject &data) {
	return Track{
		.id = IdFromJson(data.value(u"id"_q)),
		.title = data.value(u"title"_q).toString(),
		.performer = data.value(u"performer"_q).toString(),
		.album = data.value(u"album"_q).toString(),
		.albumId = IdFromJson(data.value(u"album_id"_q)),
		.artistId = IdFromJson(data.value(u"artist_id"_q)),
		.duration = data.value(u"duration"_q).toInt(),
		.explicitContent = data.value(u"explicit"_q).toBool(),
		.hasClip = data.value(u"clip"_q).toBool(),
		.hasLyrics = data.value(u"lyrics"_q).toBool(),
	};
}

QString MomentText(int seconds) {
	const auto now = std::max(seconds, 0);
	return u"%1:%2"_q.arg(now / 60).arg(now % 60, 2, 10, QChar('0'));
}

} // namespace PlumaMusic
