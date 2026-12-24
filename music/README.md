# The Music section

Tasks 141-155 and ADR 0077 of the server repository. The section is code of its
own, too large to live as strings of `ci/patch.py`: these are real sources,
which the patch copies into the app and lists for CMake (`music()`), and the
build compiles them with the app in the build jobs (`ci/build-linux.sh`,
`ci/windows.sh`, `ci/macos.sh`). A file here that does not compile fails the
build like any file of the app.

- `src/` goes to `Telegram/SourceFiles/pluma_music`, a folder upstream does
  not have; the patch replaces no file of upstream. Its `.cpp` and `.h` files
  join the sources of the `Telegram` target in `Telegram/CMakeLists.txt`, its
  `.style` files the styles of `td_ui` in `Telegram/cmake/td_ui.cmake`
  (generated as `styles/style_<name>.h`). The listing is made from the folder:
  a new file needs no edit of the patch. The names start with `pluma_music`,
  which keeps the generated styles and the objects apart from upstream's.
  - `_types`, `_session` (`Music`): what the server's section is made of, its
    requests and the person's library; one of an account, `Session::plumaMusic`.
  - `_player` (`Player`): the queue. A track plays in the app's own player as a
    local message around the document of `plumaMusic.getTrackFile`; the player
    asks the queue for the next and the previous track. The next file is asked
    for ahead; `MUSIC_TRACK_PREPARING` is waited for, and the strip of `_notice`
    shows the track. A reference that expired is got anew, and when the server dropped
    the copy meanwhile the track goes on from its place with the new document.
    A track of a message plays as that message (`toggleMessage`): the bubble
    shows its progress and the app's own playlist of the chat goes on from it,
    asking for the file of the next track when it is its turn. `tryMoment` and
    `endTrial` are the timecode chosen by ear in the window that sends a track:
    what played before comes back at its place.
  - `_order.h`, `_report.h`, `_palette.h`, `_layout.h`: the order of the queue,
    when `plumaMusic.reportPlayback` is called, the colours of the cards and how
    they share the width, of the standard library alone.
  - `_section`: the section in place of the chats list (`Section`, as News
    does upstream) and its pages where the chats open (`PageSection`). In a wide
    window the section is the list of its parts and playlists (`_sidebar`) and
    every page is at the right, over a bar of the player of its own (`_bar`); in
    one column the section shows home and the library itself. What is open and
    how far it is scrolled is in `Music::sectionState()`, so a change of the
    width, or leaving for a chat, loses nothing. `MainWidget` tells the section
    what stands at the right (`MainSectionChanged`). `_glass` is the backdrop of
    the pages and the glass of the bar and the buttons; `_page`
    fills a page, `_home` reads the sections of the home screen, `_tracks`,
    `_shelf`, `_rows` and `_cover` are what the pages are made of, `_actions`
    the menus and the boxes.
  - `_media` (`MessageMedia`, the media of a message with a track, an album or a
    playlist), `_bubble` (how it looks: the line of a track only shows, nobody
    drags it), `_chat` (its row in the shared music of a chat and its menu).
  - `_share`: what is sent, the window "Share to" with the line of the timecode
    (`MomentPicker`), and the same for a message that is forwarded;
    `_attach`: the window under the paperclip; `_line`: the line itself.
  - `_full` (`PlayerLayer`): the full player over the whole window, with `_lyrics` and `_queue` beside
    the cover or in place of it; `_ink`: its colours, over those of the cover.
    The clip of a track plays in place of its cover, in the app's player as the
    track itself (`Instance::plumaPlayClip`), and opens in the app's viewer of
    videos from the menu.
  - `_place` (`PlaceStore`): where the account stopped listening, kept beside
    the downloaded music and by the server; the bars offer it while nothing plays.
  - `_transfers` (`Transfers`), `_transfer_view`: the lists moved from other
    services. The sign-in is in the browser; its page opens the app back with
    `plm://musicsignin` (`SignedInByLink`).
  - `_listening`: what people listen to: the title of a chat, the mark in the
    list of chats, the strip of a profile; `_privacy`: the setting of its key.
  - `_downloads`: the music kept on this computer, by the ids of the tracks, in
    `tdata/user_<account>/pluma_music`, beside the cache; it is not encrypted, as
    the files the person saves are not. `_storage`: its part of the settings of
    the local storage. A logout deletes the folder (`Storage::Account::reset`).
  - `_capability.h`: the version of the schema this build declares in
    `initConnection` (`kCapability`). At 0 nothing of the
    section is shown; at 1 it also needs `pluma_music` of the app config, true
    or "enabled".
- `icons/` goes to `Telegram/Resources/icons/pluma_music`.
- `tests/`: the test of the four headers above, which `ci/music_logic_test.py`
  compiles alone and runs.
- `pluma_own.tl`: the section's schema, a copy of the server's
  `tools/tllayergen/schema/pluma_own.tl`; its lines join `api.tl`. A change
  there is copied here; the ids of released constructors never change.
- `strings.json`: the section's texts, one table for the five clients: each
  string has the key of every client and its text in each language some client
  bundles. The file is the same in pluma-android, pluma-desktop, pluma-ios,
  pluma-macos and pluma-web, and so are `ci/music.py`, which checks it, and
  `ci/music_test.py`: a new string goes into all five, also when one client
  alone shows it (`PLUMA_CLIENT_REPOS=<checkouts> python3 ci/music_test.py`
  compares them). The app takes its keys (`lng_pluma_music_…`) in English, the
  one language it bundles, and the patch adds them to `lang.strings`; the other
  languages come from the server's `pkg/langpack/own.json`.

The app reaches the section in a few lines of its own files
(`MUSIC_SECTION_EDITS` of `ci/patch.py`): the session, the main widget, the player and its bar, the
refresh of a file reference, the updates, the main menu (where News stands), the
folders strip, the sending of a message and the windows that forward one, the
menu of the paperclip, the shared music and the menu of a message, the title of a
chat, the list of chats, the strips of a profile, the privacy settings and the
local storage.

What the patch checks (`ci/patch.py`, tests in `MusicTest`, `MusicIconsTest`,
`UpstreamTest.test_music` and `test_music_section` of `ci/patch_test.py`):

- **Only Pluma** (ADR 0077, section 12). No string literal of the sources (C++
  and styles; raw strings and escapes read) and no text of the table names a
  host, an IP address or a URL: a scheme (`https://`, `file://`, `https`
  alone), an IPv4 or IPv6 address, `localhost`, or a dotted name ending in a
  top-level domain the check knows (every country's and the common generic
  ones). `MUSIC_HOSTS_ALLOWED` lets hosts of Pluma through; it is empty: the
  addresses come from the server. Comments are not literals and may cite
  links.
- **Texts are keys.** A literal with a letter given to a widget or a call that
  shows text (`FlatLabel`, `setText`, `showToast`, `rpl::single` and the others
  of `MUSIC_TEXT_SINKS`) fails. So does `tr::lng_pluma_music_…` that the table
  lacks. A key the app does not use passes: the string may be another client's.
- **Every language.** Each string has a key of each of the five clients and an
  English text, on one line, without a parameter (the table has no form for them
  yet), written as `lang.strings` holds it, naming no address and not Telegram;
  upstream has none of the keys.
- **The listing.** Every file of the folder is listed once, in its place, and
  the folder holds the catalog's files alone, unchanged.
- **The schema** (`music_schema()`, `MusicSchemaTest` and
  `UpstreamTest.test_music_schema`). Every line of `pluma_own.tl` has the CRC32
  of its text as its id, as the generator counts it; the section's media have a
  handler where every media is matched; `initConnection` is sent from one place
  and says the version of `kCapability`.
- **No engine.** Neither the sources nor anything else in this repository
  names the engine behind the section (`ENGINE_NAME_SHA256`;
  `test_repository_never_names_the_engine`).
