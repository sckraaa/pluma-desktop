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
  - `pluma_music_section.h`, `.cpp`: the entry of the section, what a window
    of an account opens to show it.
  - `pluma_music_widget.h`, `.cpp`, `pluma_music.style`: its screen, empty for
    now. Nothing opens it yet; task 145 puts the section where News stands,
    behind the server's `pluma_music`.
  - `pluma_music_capability.h`: the version of the schema this build declares
    in `initConnection` (`kCapability`, 0 until task 156).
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

What the patch checks (`ci/patch.py`, tests in `MusicTest` and
`UpstreamTest.test_music` of `ci/patch_test.py`):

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
