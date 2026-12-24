/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/weak_ptr.h"
#include "mtproto/sender.h"
#include "pluma_music/pluma_music_report.h"
#include "pluma_music/pluma_music_types.h"

namespace Main {
class Session;
} // namespace Main

namespace PlumaMusic {

class Downloads;
class Listening;
class PlaceStore;
class Player;
class Transfers;
struct SectionState;

struct LyricsLine {
	crl::time time = -1; // None if the text is not timed.
	QString text;

	friend inline bool operator==(
		const LyricsLine &,
		const LyricsLine &) = default;
};
struct Lyrics {
	bool synced = false;
	std::vector<LyricsLine> lines;

	friend inline bool operator==(const Lyrics &, const Lyrics &) = default;
};

// The Music section of an account: its requests, what is in the person's
// library, and the player of its tracks. A client of the section talks only to
// Pluma, so there is nothing here but methods of MTProto.
class Music final : public base::has_weak_ptr {
public:
	using RequestId = mtpRequestId;
	template <typename ...Args>
	using Done = Fn<void(Args...)>;
	using Fail = Fn<void(Error)>;

	// Lists that come by pages.
	struct SearchQuery {
		QString text;
		Filter filter = Filter::All;
	};
	struct ChartQuery {
		Chart chart = Chart::Cis;
	};
	struct LibraryQuery {
		Filter filter = Filter::Tracks;
	};
	struct HistoryQuery {
	};
	struct PlaylistQuery {
		Playlist playlist;
	};
	using Query = std::variant<
		SearchQuery,
		ChartQuery,
		LibraryQuery,
		HistoryQuery,
		PlaylistQuery>;

	enum class Kind {
		Track,
		Album,
		Artist,
		Playlist,
	};
	struct PlaylistEdit {
		std::optional<QString> title;
		std::optional<QString> about;
		std::vector<TrackId> add;
		std::vector<TrackId> remove;
		std::vector<TrackId> order;
	};

	explicit Music(not_null<Main::Session*> session);
	~Music();

	[[nodiscard]] Main::Session &session() const;
	[[nodiscard]] Player &player() const;
	[[nodiscard]] Downloads &downloads() const;
	[[nodiscard]] Listening &listening() const;
	[[nodiscard]] PlaceStore &place() const;
	[[nodiscard]] Transfers &transfers() const;

	// Whether the server has the section. The app keeps no config between its
	// starts, so without the network it is what the last start knew: the
	// downloaded music is there then.
	[[nodiscard]] bool available() const;

	// Where the section of a window was left.
	[[nodiscard]] SectionState &sectionState() const;

	// Before the data of the session goes: the player's messages live there.
	void clear();

	// The home screen: what is known at once, and again when it changed.
	[[nodiscard]] const std::optional<std::vector<HomeSection>> &home() const;
	RequestId requestHome(Done<bool> done, Fail fail);

	RequestId requestItems(
		const Query &query,
		const QString &offset,
		int limit,
		Done<Items> done,
		Fail fail);
	// What a word being typed may be of: tracks, artists and albums.
	RequestId requestHints(const QString &text, Done<Items> done);
	RequestId requestAlbum(AlbumId id, Done<AlbumFull> done, Fail fail);
	RequestId requestArtist(ArtistId id, Done<ArtistFull> done, Fail fail);
	RequestId requestPlaylist(
		const Playlist &playlist,
		Done<PlaylistFull> done,
		Fail fail);
	// The radio of a track or of ArtistRadio(artist id).
	RequestId requestRadio(
		TrackId seed,
		Done<std::vector<Track>> done,
		Fail fail);
	[[nodiscard]] static TrackId ArtistRadio(ArtistId id);
	RequestId requestTrackFile(
		TrackId id,
		Done<Track, not_null<DocumentData*>> done,
		Fail fail);
	RequestId requestTrackClip(
		TrackId id,
		Done<not_null<DocumentData*>> done,
		Fail fail);
	RequestId requestTracks(
		const std::vector<TrackId> &ids,
		Done<std::vector<Track>> done,
		Fail fail);
	RequestId requestLyrics(TrackId id, Done<Lyrics> done, Fail fail);
	// limited gets the time to wait when the server refused to count it now.
	void reportPlayback(
		PlaybackReport::Said said,
		int position,
		Fn<void(crl::time wait)> limited);
	void cancel(RequestId id);

	// Where the account stopped listening.
	RequestId requestPlace(Done<Place> done, Fail fail);
	void savePlace(
		const std::vector<TrackId> &queue,
		int index,
		int position);

	// The lists that are moved from other services.
	RequestId requestTransfers(Done<std::vector<Transfer>> done, Fail fail);
	void startTransfer(
		const QString &link,
		Done<std::vector<Transfer>> done,
		Fail fail);
	void startTransfer(
		const QString &name,
		const QByteArray &file,
		Done<std::vector<Transfer>> done,
		Fail fail);
	RequestId requestTransferMissing(
		int64 id,
		Done<std::vector<QString>> done,
		Fail fail);
	void deleteTransfer(int64 id, Done<> done, Fail fail);
	RequestId requestSignInServices(Done<std::vector<QString>> done);
	RequestId startSignIn(
		const QString &service,
		Done<SignIn> done,
		Fail fail);
	RequestId finishSignIn(
		const QString &id,
		const QString &ticket,
		Done<SignIn> done,
		Fail fail);
	RequestId requestSignIn(const QString &id, Done<SignIn> done, Fail fail);

	// The library.
	[[nodiscard]] bool saved(Kind kind, int64 id) const;
	void setSaved(Kind kind, int64 id, bool saved, Fail fail);
	void setSaved(const Playlist &playlist, bool saved, Fail fail);
	[[nodiscard]] rpl::producer<> savedChanges() const;
	// Its lists are not what they were: here or on another device.
	[[nodiscard]] rpl::producer<> libraryChanges() const;
	void applyLibraryUpdate();

	void createPlaylist(
		const QString &title,
		const QString &about,
		const std::vector<TrackId> &tracks,
		Done<Playlist> done,
		Fail fail);
	void editPlaylist(
		const Playlist &playlist,
		const PlaylistEdit &edit,
		Done<Playlist> done,
		Fail fail);
	// The bytes of a JPEG; empty: the server draws the cover again.
	void setPlaylistCover(
		const Playlist &playlist,
		const QByteArray &picture,
		Done<Playlist> done,
		Fail fail);
	void deletePlaylist(const Playlist &playlist, Done<> done, Fail fail);
	void clearHistory(Done<> done, Fail fail);

private:
	void trackAvailable();
	void upload(
		const QString &name,
		const QString &mime,
		const QByteArray &bytes,
		Fn<void(const MTPInputFile &)> done,
		Fail fail);
	void requestLibraryIds();
	void applySaved(Kind kind, int64 id, bool saved);
	void sendSaved(
		Kind kind,
		int64 id,
		const MTPInputPlumaMusicItem &item,
		bool saved,
		Fail fail);

	const not_null<Main::Session*> _session;
	MTP::Sender _api;

	bool _available = false;

	struct Upload {
		Fn<void(const MTPInputFile &)> done;
		Fail fail;
	};
	base::flat_map<FullMsgId, Upload> _uploads;
	bool _uploadsWatched = false;

	std::optional<std::vector<HomeSection>> _home;
	uint64 _homeHash = 0;

	base::flat_set<TrackId> _savedTracks;
	base::flat_set<AlbumId> _savedAlbums;
	base::flat_set<ArtistId> _savedArtists;
	// Playlists are not in getLibraryIds: known from the lists that came.
	base::flat_map<PlaylistId, bool> _savedPlaylists;
	uint64 _savedHash = 0;
	RequestId _savedRequestId = 0;
	int _savedEdits = 0;
	bool _savedRequested = false;
	bool _savedRequestAgain = false;
	rpl::event_stream<> _savedChanges;
	rpl::event_stream<> _libraryChanges;

	const std::unique_ptr<SectionState> _sectionState;
	std::unique_ptr<Downloads> _downloads;
	std::unique_ptr<Listening> _listening;
	std::unique_ptr<PlaceStore> _place;
	std::unique_ptr<Transfers> _transfers;
	std::unique_ptr<Player> _player;
	rpl::lifetime _lifetime;

};

} // namespace PlumaMusic
