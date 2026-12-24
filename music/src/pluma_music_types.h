/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

class PhotoData;
class QJsonObject;
class QJsonValue;

namespace Data {
class Session;
} // namespace Data

namespace PlumaMusic {

// What the server's section is made of, out of the constructors of
// music/pluma_own.tl. Ids are the server's; those of a track, an album and an
// artist are signed as TL has them, a negative one is the seed of an artist's
// radio (Music::ArtistRadio).
using TrackId = int64;
using AlbumId = int64;
using ArtistId = int64;
using PlaylistId = int64;

struct Track {
	TrackId id = 0;
	QString title;
	QString performer;
	QString album;
	AlbumId albumId = 0;
	ArtistId artistId = 0;
	int duration = 0;
	PhotoData *cover = nullptr;
	bool explicitContent = false;
	bool unavailable = false;
	bool hasClip = false;
	bool hasLyrics = false;
};

struct Album {
	AlbumId id = 0;
	QString title;
	QString performer;
	ArtistId artistId = 0;
	int year = 0;
	PhotoData *cover = nullptr;
};

struct Artist {
	ArtistId id = 0;
	QString name;
	PhotoData *photo = nullptr;
};

struct Playlist {
	PlaylistId id = 0;
	uint64 accessHash = 0;
	QString title;
	QString about;
	PhotoData *cover = nullptr;
	int count = 0;
	bool mine = false;
	bool ownCover = false; // Chosen by the person, not drawn by the server.
};

struct HomeSection {
	QString kind;
	std::vector<Track> tracks;
	std::vector<Album> albums;
	std::vector<Artist> artists;
};

struct Items {
	int count = 0;
	std::vector<Track> tracks;
	std::vector<Album> albums;
	std::vector<Artist> artists;
	std::vector<Playlist> playlists;
	QString nextOffset;

	[[nodiscard]] bool empty() const {
		return tracks.empty()
			&& albums.empty()
			&& artists.empty()
			&& playlists.empty();
	}
};

struct AlbumFull {
	Album album;
	std::vector<Track> tracks;
};

struct ArtistFull {
	Artist artist;
	std::vector<Track> topTracks;
	std::vector<Album> albums;
};

struct PlaylistFull {
	Playlist playlist;
	int count = 0;
	std::vector<Track> tracks;
};

// Where the account stopped listening, on any of its devices.
struct Place {
	std::vector<Track> queue;
	int index = 0;
	int position = 0; // In seconds.
	TimeId date = 0;

	[[nodiscard]] const Track *track() const {
		return (index >= 0 && index < int(queue.size()))
			? &queue[index]
			: nullptr;
	}
};

// A list on its way from another service. The server moves it, so it goes on
// without the app.
struct Transfer {
	int64 id = 0;
	QString title;
	int listed = 0; // What the service says the list has.
	int total = 0; // What it gave.
	int moved = 0;
	int missing = 0;
	bool done = false;
	bool favorites = false;
	std::optional<Playlist> playlist;
};

// A sign-in to another service: begun, then the server reads the library,
// then its lists are transfers.
struct SignIn {
	enum class Failure {
		None,
		Empty,
		Refused,
		Limited,
		Partial,
		TooMuch,
		Failed,
	};
	QString id;
	bool done = false;
	Failure failure = Failure::None;
};

enum class Filter {
	All,
	Tracks,
	Albums,
	Artists,
	Playlists,
};

enum class Chart {
	Cis,
	World,
	Pluma,
};

// What a failed request of the section means to the person.
enum class Error {
	Preparing, // The server is still getting the track.
	Gone, // The source has lost it.
	Unavailable, // The section does not work right now.
	NoPlaylist, // Deleted, or not the person's to change.
	NoSignIn, // It is over, or was never begun.
	BadLink, // It opens no list.
	BadFile, // It has no list.
	TooManyTransfers,
	Failed,
};

[[nodiscard]] Track ParseTrack(
	not_null<Data::Session*> owner,
	const MTPPlumaMusicTrack &data);
[[nodiscard]] Album ParseAlbum(
	not_null<Data::Session*> owner,
	const MTPPlumaMusicAlbum &data);
[[nodiscard]] Artist ParseArtist(
	not_null<Data::Session*> owner,
	const MTPPlumaMusicArtist &data);
[[nodiscard]] Playlist ParsePlaylist(
	not_null<Data::Session*> owner,
	const MTPPlumaMusicPlaylist &data);
[[nodiscard]] Place ParsePlace(
	not_null<Data::Session*> owner,
	const MTPplumaMusic_Player &data);
[[nodiscard]] std::vector<Transfer> ParseTransfers(
	not_null<Data::Session*> owner,
	const MTPVector<MTPPlumaMusicTransfer> &list);
[[nodiscard]] SignIn ParseSignIn(const MTPPlumaMusicSignIn &data);
[[nodiscard]] HomeSection ParseHomeSection(
	not_null<Data::Session*> owner,
	const MTPPlumaMusicSection &data);
[[nodiscard]] Items ParseItems(
	not_null<Data::Session*> owner,
	const MTPDplumaMusic_items &data);
[[nodiscard]] std::vector<Track> ParseTracks(
	not_null<Data::Session*> owner,
	const MTPVector<MTPPlumaMusicTrack> &list);
[[nodiscard]] Error ParseError(const QString &type);

// The texts of a track that did not start, of a screen that did not load and
// of a change that was not saved.
[[nodiscard]] QString PlayErrorText(Error error);
[[nodiscard]] QString LoadErrorText(Error error);
[[nodiscard]] QString ActionErrorText(Error error);
[[nodiscard]] QString TransferErrorText(Error error);
[[nodiscard]] QString SignInFailureText(SignIn::Failure failure);

// A track without its picture, as the files of the section have it.
[[nodiscard]] QJsonObject ToJson(const Track &track);
[[nodiscard]] Track TrackFromJson(const QJsonObject &data);
// Numbers of JSON do not hold all of an id.
[[nodiscard]] QString IdToJson(int64 id);
[[nodiscard]] int64 IdFromJson(const QJsonValue &value);

// "1:12", a moment of a track.
[[nodiscard]] QString MomentText(int seconds);

} // namespace PlumaMusic
