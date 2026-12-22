# The Music section

Task 141 and ADR 0077 of the server repository. The section is code of its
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
    says so. A reference that expired is got anew, and when the server dropped
    the copy meanwhile the track goes on from its place with the new document.
  - `_order.h`, `_report.h`, `_palette.h`: the order of the queue, when
    `plumaMusic.reportPlayback` is called and the colours of the cards, of the
    standard library alone.
  - `_section`: the section in place of the chats list (`Section`, as News
    does upstream) and its pages where the chats open (`PageSection`); `_page`
    fills a page, `_home` reads the sections of the home screen, `_tracks`,
    `_shelf`, `_rows` and `_cover` are what the pages are made of, `_actions`
    the menus and the boxes.
  - `_capability.h`: the version of the schema this build declares in
    `initConnection` (`kCapability`, 0 until task 156). At 0 nothing of the
    section is shown; at 1 it also needs `pluma_music` of the app config, true
    or "enabled".
- `icons/` goes to `Telegram/Resources/icons/pluma_music`.
- `tests/`: the test of the three headers above, which `ci/music_logic_test.py`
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
(`MUSIC_SECTION_EDITS` of `ci/patch.py`): the session, the player, the refresh
of a file reference, the updates, the main menu (where News stands) and the
folders strip.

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
