// Pluma's own constructors and methods (tools/tllayergen -own, ADR 0077 §6).
//
// Telegram's schema has none of them. A client learns them from its patch and
// says so in initConnection.params: the capability named by the header of a
// section ("// capability: <name> <version>", the param pluma_<name> with at
// least that version). A session that has not declared it never receives a
// constructor of the section (pkg/layercompat), whatever its layer.
//
// Rules the generator checks:
//   - every line is under a capability header and carries its id, the CRC32
//     of the line as TL defines it; the generator prints the id it expects;
//   - every name has "pluma" in it, and neither a name nor an id is one of a
//     layer's schema or of the codec;
//   - a constructor has no field that holds an address (url, link, host…): a
//     client talks only to Pluma, so covers are Photo and files are Document.
//
// The lines are added to every layer the generator is run for (232 and up).
// A "flags.N?true" field added later does not change the id of its line. Any
// other change does: clients that know the old id cannot read the new one, so
// it goes into a new section with the next version of the capability.

// capability: music 1

plumaMusicTrack#c19f9336 flags:# explicit:flags.0?true has_clip:flags.1?true has_lyrics:flags.2?true unavailable:flags.6?true id:long title:string performer:string duration:int album_id:flags.3?long album:flags.3?string artist_id:flags.4?long cover:flags.5?Photo = PlumaMusicTrack;
plumaMusicAlbum#6d885834 flags:# id:long title:string performer:string artist_id:flags.0?long year:flags.1?int cover:flags.2?Photo tracks_count:int duration:int = PlumaMusicAlbum;
plumaMusicArtist#d468d5e6 flags:# id:long name:string photo:flags.0?Photo = PlumaMusicArtist;
plumaMusicPlaylist#f1db9fcd flags:# creator:flags.0?true own_cover:flags.3?true id:long access_hash:long owner_id:long title:string about:flags.1?string cover:flags.2?Photo tracks_count:int duration:int date:int = PlumaMusicPlaylist;
inputPlumaMusicPlaylist#88b8c5df id:long access_hash:long = InputPlumaMusicPlaylist;

inputPlumaMusicTrack#7443deaa id:long = InputPlumaMusicItem;
inputPlumaMusicAlbum#54341448 id:long = InputPlumaMusicItem;
inputPlumaMusicArtist#045dcbe4 id:long = InputPlumaMusicItem;
inputPlumaMusicItemPlaylist#c4684725 playlist:InputPlumaMusicPlaylist = InputPlumaMusicItem;

plumaMusicFilterAll#a6e84136 = PlumaMusicFilter;
plumaMusicFilterTracks#b078fca5 = PlumaMusicFilter;
plumaMusicFilterAlbums#f0dc3cd7 = PlumaMusicFilter;
plumaMusicFilterArtists#e624f40b = PlumaMusicFilter;
plumaMusicFilterPlaylists#dfe4ed1d = PlumaMusicFilter;

plumaMusicChartCis#ff692cca = PlumaMusicChart;
plumaMusicChartWorld#e16a2743 = PlumaMusicChart;
plumaMusicChartPluma#9ca12209 = PlumaMusicChart;

plumaMusicQualityLow#1dc29f8f = PlumaMusicQuality;
plumaMusicQualityHigh#8b62abb9 = PlumaMusicQuality;
plumaMusicQualityLossless#0a3d40f3 = PlumaMusicQuality;

plumaMusicPlaybackPlaying#dc3fc2f7 = PlumaMusicPlaybackState;
plumaMusicPlaybackPaused#dc6436a0 = PlumaMusicPlaybackState;
plumaMusicPlaybackStopped#dbeab3b7 = PlumaMusicPlaybackState;

plumaMusicSection#bbb25b9d flags:# kind:string title:flags.0?string tracks:flags.1?Vector<PlumaMusicTrack> albums:flags.2?Vector<PlumaMusicAlbum> artists:flags.3?Vector<PlumaMusicArtist> playlists:flags.4?Vector<PlumaMusicPlaylist> = PlumaMusicSection;
plumaMusicLyricsLine#188e083f flags:# time_ms:flags.0?int text:string = PlumaMusicLyricsLine;
plumaUserListening#ec975ab8 flags:# user_id:long track:flags.0?PlumaMusicTrack expires:int = PlumaUserListening;

plumaMusic.home#e5ebf61f hash:long sections:Vector<PlumaMusicSection> = plumaMusic.Home;
plumaMusic.homeNotModified#75e14c8f = plumaMusic.Home;
plumaMusic.items#e6ca56d4 flags:# count:int tracks:Vector<PlumaMusicTrack> albums:Vector<PlumaMusicAlbum> artists:Vector<PlumaMusicArtist> playlists:Vector<PlumaMusicPlaylist> next_offset:flags.0?string hash:long = plumaMusic.Items;
plumaMusic.itemsNotModified#2bdb8307 = plumaMusic.Items;
plumaMusic.albumFull#79b370f4 album:PlumaMusicAlbum tracks:Vector<PlumaMusicTrack> = plumaMusic.AlbumFull;
plumaMusic.artistFull#7285b92f artist:PlumaMusicArtist top_tracks:Vector<PlumaMusicTrack> albums:Vector<PlumaMusicAlbum> = plumaMusic.ArtistFull;
plumaMusic.playlistFull#64b417f1 playlist:PlumaMusicPlaylist count:int tracks:Vector<PlumaMusicTrack> users:Vector<User> hash:long = plumaMusic.PlaylistFull;
plumaMusic.playlistFullNotModified#9c80d295 = plumaMusic.PlaylistFull;
plumaMusic.libraryIds#30667791 hash:long tracks:Vector<long> albums:Vector<long> artists:Vector<long> = plumaMusic.LibraryIds;
plumaMusic.libraryIdsNotModified#738c5767 = plumaMusic.LibraryIds;
plumaMusic.lyrics#dd881f75 flags:# synced:flags.0?true lines:Vector<PlumaMusicLyricsLine> = plumaMusic.Lyrics;
plumaMusic.trackFile#6d8470ca flags:# better_pending:flags.0?true track:PlumaMusicTrack document:Document quality:PlumaMusicQuality = plumaMusic.TrackFile;

inputMediaPlumaTrack#0da39538 flags:# id:long start_ts:flags.0?int = InputMedia;
inputMediaPlumaAlbum#5cddb8d5 id:long = InputMedia;
inputMediaPlumaPlaylist#91bcb4ab playlist:InputPlumaMusicPlaylist = InputMedia;

messageMediaPlumaTrack#4febfc20 flags:# track:PlumaMusicTrack start_ts:flags.0?int = MessageMedia;
messageMediaPlumaAlbum#91b95484 album:PlumaMusicAlbum = MessageMedia;
messageMediaPlumaPlaylist#c7ebede0 playlist:PlumaMusicPlaylist = MessageMedia;

inputPrivacyKeyPlumaListening#33822c54 = InputPrivacyKey;
privacyKeyPlumaListening#6d82e8ad = PrivacyKey;

updatePlumaMusicTrack#a053f40f track_id:long = Update;
updatePlumaMusicLibrary#b174693f = Update;
updatePlumaUserListening#61786add listening:PlumaUserListening = Update;

---functions---

plumaMusic.getHome#524ff1e7 hash:long = plumaMusic.Home;
plumaMusic.search#c19c361a q:string filter:PlumaMusicFilter offset:string limit:int = plumaMusic.Items;
plumaMusic.getSuggestions#b34672d8 q:string = Vector<string>;
plumaMusic.getTracks#c1d910cb id:Vector<long> = Vector<PlumaMusicTrack>;
plumaMusic.getAlbum#5efbd56a id:long = plumaMusic.AlbumFull;
plumaMusic.getArtist#d3ed2b2b id:long = plumaMusic.ArtistFull;
plumaMusic.getChart#582d0b0b chart:PlumaMusicChart offset:string limit:int hash:long = plumaMusic.Items;
plumaMusic.getRadio#f42dc919 track_id:long limit:int = plumaMusic.Items;
plumaMusic.getLyrics#e2a43401 track_id:long = plumaMusic.Lyrics;

plumaMusic.getLibrary#93cf294a filter:PlumaMusicFilter offset:string limit:int hash:long = plumaMusic.Items;
plumaMusic.getLibraryIds#5f763c68 hash:long = plumaMusic.LibraryIds;
plumaMusic.saveToLibrary#729afafa flags:# unsave:flags.0?true item:InputPlumaMusicItem = Bool;
plumaMusic.createPlaylist#340c72fc flags:# title:string about:flags.0?string tracks:Vector<long> = PlumaMusicPlaylist;
plumaMusic.editPlaylist#d7ff20bd flags:# playlist:InputPlumaMusicPlaylist title:flags.0?string about:flags.1?string add:flags.2?Vector<long> remove:flags.3?Vector<long> order:flags.4?Vector<long> = PlumaMusicPlaylist;
plumaMusic.deletePlaylist#6a4f965b playlist:InputPlumaMusicPlaylist = Bool;
plumaMusic.getPlaylist#97bb6bb7 playlist:InputPlumaMusicPlaylist offset:int limit:int hash:long = plumaMusic.PlaylistFull;
plumaMusic.getHistory#44ad18a9 offset:string limit:int = plumaMusic.Items;
plumaMusic.clearHistory#adabb5de = Bool;

plumaMusic.getTrackFile#031d388a id:long quality:PlumaMusicQuality = plumaMusic.TrackFile;
plumaMusic.getTrackClip#3410ede3 id:long = Document;
plumaMusic.reportPlayback#1a4a75fa id:long position:int state:PlumaMusicPlaybackState = Bool;
plumaMusic.getListening#4d99a125 id:Vector<InputUser> = Vector<PlumaUserListening>;

// capability: music 2

---types---

plumaMusic.player#6c209120 flags:# index:int position:int date:int queue:Vector<PlumaMusicTrack> = plumaMusic.Player;

---functions---

plumaMusic.getHints#c9bd6ff3 q:string = plumaMusic.Items;
plumaMusic.getPlayer#bef151a8 = plumaMusic.Player;
plumaMusic.savePlayer#9df3f002 queue:Vector<long> index:int position:int = Bool;
plumaMusic.setPlaylistCover#cb0ae2fc flags:# playlist:InputPlumaMusicPlaylist file:flags.0?InputFile = PlumaMusicPlaylist;

// capability: music 3

---types---

plumaMusicTransfer#01ca62e2 flags:# done:flags.0?true favorites:flags.1?true id:long title:string listed:int total:int moved:int missing:int playlist:flags.2?PlumaMusicPlaylist = PlumaMusicTransfer;

---functions---

plumaMusic.startTransfer#a4d125d9 flags:# link:flags.0?string file:flags.1?InputFile = Vector<PlumaMusicTransfer>;
plumaMusic.getTransfers#7f4a4f52 = Vector<PlumaMusicTransfer>;
plumaMusic.getTransferMissing#6a75482f id:long = Vector<string>;
plumaMusic.deleteTransfer#41b518bf id:long = Bool;

// capability: music 4

---types---

plumaMusicSignIn#d0e36a2c flags:# reading:flags.0?true done:flags.1?true error:flags.2?string id:string service:string = PlumaMusicSignIn;

---functions---

plumaMusic.getSignInServices#21ebe488 = Vector<string>;
plumaMusic.startSignIn#8ab540c5 service:string = PlumaMusicSignIn;
plumaMusic.finishSignIn#dfe0c178 id:string ticket:string = PlumaMusicSignIn;
plumaMusic.getSignIn#4b48c823 id:string = PlumaMusicSignIn;
