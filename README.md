# Pluma for desktop

Builds of the official Telegram Desktop app ([telegramdesktop/tdesktop](https://github.com/telegramdesktop/tdesktop)) for Linux, Windows and macOS, for a [Pluma](https://github.com/sckraaa/pluma) server, a self-hosted Telegram-compatible server. This project is not affiliated with Telegram.

The repository holds no copy of the app's code. CI fetches the upstream release pinned in [`upstream.env`](upstream.env) (tag `v7.5.2`, of MTProto layer 237), patches it with [`ci/patch.py`](ci/patch.py) and builds it the way the upstream's own CI does. Every edit must match the upstream source exactly. If an update moves any of the edited places, the build fails; it never quietly produces a client that talks to Telegram.

## What the patch changes

- **Datacenter.** The client gets a single built-in datacenter, DC 1: the Pluma server (IPv4 address, optional IPv6 address, port). It is used for both the production and the test backend, and a fresh install starts on it.
- **Server key.** The server's RSA key replaces Telegram's production and test keys. Telegram's key for its "special config" (signed backup addresses) is replaced too, so no MTProto key of Telegram's is left in the client.
- **Fallbacks that reach Telegram, off.**
  - No backup addresses: no DNS-over-HTTPS queries at Google and Mozilla for Telegram's records, no Firebase Remote Config or Firestore.
  - No time from those servers' HTTP headers; the server's messages correct the clock as before.
  - Proxy host names resolve through the system resolver, not over DNS-over-HTTPS at Google and Mozilla.
  - No updater: it is compiled out (`TDESKTOP_DISABLE_AUTOUPDATE`), so the app never downloads Telegram's builds, which speak another layer and trust other keys.
  - No crash reports: compiled out (`TDESKTOP_DISABLE_CRASH_REPORTS`), so nothing is sent to `tdesktop.com`.

  The build passes the upstream's options `-D DESKTOP_APP_DISABLE_AUTOUPDATE=ON -D DESKTOP_APP_DISABLE_CRASH_REPORTS=ON`. The patch also makes CMake define both macros unconditionally and stop when either option is off.
- **App identity.** Pluma lives next to an installed Telegram Desktop without sharing anything with it ([`config/app.env`](config/app.env)):
  - the name "Pluma", and with it the data folder: `%APPDATA%\Pluma` or a portable folder next to `Pluma.exe` on Windows, `~/Library/Application Support/Pluma` on macOS, `~/.local/share/Pluma` on Linux;
  - Pluma's `api_id` (10003) and `api_hash`, passed to CMake (`-D TDESKTOP_API_ID/TDESKTOP_API_HASH`);
  - macOS: the bundle ID `chat.pluma.desktop`;
  - Linux: the application ID `chat.pluma.desktop` (Wayland `app_id`, D-Bus name, the `.desktop` file), and no look into `~/.TelegramDesktop`, where an old Telegram Desktop kept its data;
  - Windows: the AppUserModelID `Pluma.PlumaDesktop` (taskbar, notifications), Pluma's own GUIDs for the single-instance lock, the COM class that notifications activate and the application, shortcuts named `Pluma.lnk` (Start menu, autostart, Send To), and "Pluma" in the file's version information.
- **Links.** Pluma's links are `plm://`: the app registers the scheme at its first start (the Windows registry; its macOS bundle and Linux `.desktop` file declare it), opens it, recognises it in texts, and creates it wherever Telegram Desktop creates `tg://`, the QR code of a sign-in (`plm://login?token=…`) and copied links included. `tg://` and `tonsite://` stay with Telegram Desktop installed on the same computer: Pluma neither registers nor declares them, and a `tg://` link in a message opens Telegram Desktop, if there is one. `t.me` links in messages still open inside Pluma, as Telegram Desktop opens them. Typing `registertg` in Settings registers `plm://` again. The QR sign-in between clients works when all of them use `plm://`.
- **pluma.chat links** (`LINK_HOSTS`, `LINK_BUILDERS` in `ci/patch.py`). `pluma.chat` is the app's own link host, as `t.me` is Telegram's: a `pluma.chat` link clicked, pasted, dropped or started with opens inside the app (a username, an invite, a message, a sticker set, a proxy and the rest of `t.me`'s paths), a hidden link to it asks first, and it stays in a bio as `t.me` links do. The host is matched exactly: `web.pluma.chat` and other names under it are sites, not usernames as `user.t.me` is. The pages of the site `pluma.chat` itself (its root and the paths of `SITE_PATHS`: `iphone`, `android`, `windows`, `dl`, `assets`, `.well-known`, `favicon.svg` and the rest) are not usernames either: they open in the browser, as any site's link. `pluma.chat/name` without a scheme is a link too (the domain `.chat`, which lib_ui did not know). The links the app builds are `pluma.chat`'s: most come from the server's `me_url_prefix`, and the patch changes those that do not (the prefix until the config arrives, a language's share link, the links of forum topics, the HTML of a rich message, the username placeholder and a managed bot's link); the list of invite links shows their hash alone, as upstream does for `t.me`. `t.me`, `telegram.me` and `telegram.dog` stay internal, so links handed out before keep opening inside. What stays of `t.me` (`LINKS_KEPT`): those hosts, links that open inside and are never shown, and Telegram's own (the Premium invoice, @BotFather, @premiumbot, @stickers).
- **Birthdays of contacts.** Pluma has no Premium and no gifts (the server sets `premium_purchase_blocked`).
  - The banner at the top of the chat list that a contact has a birthday today (`BIRTHDAY_BANNER` in `ci/patch.py`) shows without Premium; upstream shows it only to those who can buy Premium and opens the gift box from it. A click opens the chat with the contact or, for several, a box "Birthdays" with them, where a click opens the chat; its search filters them by name and asks the server nothing. The banner says "Send message" in place of "Send them a Gift.", and closing it, which dismisses it as before, no longer says that a gift can be sent later.
  - The chat it opens and the contact's profile offer no gift either (`BIRTHDAY_GIFTS`): upstream shows the gift button at the message field on a contact's birthday whatever Premium, and the birthday row of a profile opens the gift box on any day while Premium cannot be bought. Both now offer a gift only while Premium can be bought, as the gift button of a profile's top bar does.
  - The server provides `contacts.getBirthdays`, whose users carry the `contact` flag: the box lists the contacts the app knows. `BIRTHDAY_CONTACTS_TODAY` need not be among the pending suggestions of `help.getPromoData`.
- **Tags of Saved Messages.** Telegram gives them to Premium alone; in Pluma every user tags messages of Saved Messages, searches by a tag and renames it, as upstream lets Premium do (`SAVED_TAGS`). `Main::Session::savedTagsAvailable()`, always true, stands for `premium()` where a tag is added or removed (`Window::ShowReactPremiumError`), where a click on a tag of a message searches by it, in the tags above a search of Saved Messages (a filter and the menu of a tag in place of the "Unlock" chip) and in the hint of the reactions selector. Nothing else of Premium opens: the tags take no custom emoji while Premium cannot be bought, and a message takes as many tags, and reactions, as the server's `reactions_user_max_default` (3 on Pluma), which upstream already reads for users without Premium.
- **Transcription of voice and round messages** (task 080 of the server repository; `TRANSCRIBE_TTL_CHECKS` in `ci/patch.py`). The Pluma server transcribes for every user, all of whom have Premium, so the button on a voice message and on a round video is upstream's, unedited. It never shows on a view-once or self-destructing message: upstream leaves out any media with a ttl (`Document::countOptimalSize`, `Gif::ensureTranscribeButton`), and the server refuses such a message. The check fails when upstream drops that condition, makes the button anywhere else, or the button is hidden again.
- **No AI message editor** (task 079 of the server repository). Pluma runs no language model, so nothing offers the AI editor (rewrite, proofread, style and translate a typed message: `messages.composeMessageWithAI`, `messages.composeRichMessageWithAI`, `aicompose.*`). The AI button of every compose field (the chat, the captions of files, GIFs and edits) never shows: `Ui::HasEnoughLinesForAi` is always false, as upstream makes it with its `hide-ai-button` option; the rich editor makes no AI pill; Settings → Shortcuts no longer lists the shortcut that applies a style chosen in the editor. A dictated text gets no AI styles, and the texts of a bot's profile no AI button. The check fails when upstream adds another way into the editor.
- **News and speech recognition** (`NEWS_AND_SPEECH_EDITS` in `ci/patch.py`). News, the posts of one's channels and recommended ones, stays in the app and shows only when the server's app config sets `news_feed` to `enabled` or `premium`; upstream shows it without the key. Voice messages become text on the device by default, with the models the server lists (`messages.getTranscriptionModels`); upstream's default with Premium, which every user has, is the cloud, which stays a choice in Settings and the fallback while the server lists no models.
- **The helper of bots' HTML widgets** (`TelegramWidgetHelper`), a sandboxed process, comes with the app: `ci/package.sh` and `ci/publish.sh` pack it unchanged, and `ci/sign-macos.sh` signs it with its own entitlements, because the app starts only the helper it was built with or signed with.
- **Call quality from the server** (task 077 of the server repository; `CALL_PARAMETERS_EDITS` in `ci/patch.py`). The app passes the call's `custom_parameters` to tgcalls, which upstream does not do, and the private call engine (`InstanceV2Impl`, library versions 7, 8, 9, 12 and 13) reads Pluma's keys where it sets the value today: the Opus packet time (`audio_ptime_ms`), the audio range (`audio_min_bitrate_kbps`, `audio_max_bitrate_kbps`), the receiver's jitter buffer floor (`audio_jitter_min_ms`), RNNoise on the captured voice as in group calls (`audio_rnnoise`), the camera and screen caps (`video_max_bitrate_kbps`, `screen_max_bitrate_kbps`), the start of the bandwidth estimate (`start_bitrate_kbps`), the rate the camera is adapted to (`video_fps`, which acts on macOS: on Windows and Linux the camera runs at the 30 frames a second it captures) and the long side and rate of a shared screen (`screen_max_size_px`, `screen_fps`; upstream halves a screen at least twice 1280x720 and sends 24 frames a second on Windows and Linux, twice 1920x1080 and 25 on macOS). The screen capture belongs to the process, not to the call, so the call sets the screen limits process-wide while it runs and clears them when it ends; only the screen capturers of calls read them, not the previews of the source chooser. A key that is absent, not a number or outside the server's range keeps Telegram's value, so a server that sends nothing gets Telegram's call. The check fails when upstream sets one of these values in another place.
- **Every group call end to end** (task 094 and ADR 0060 of the server repository; `GROUP_CALLS_E2E_EDITS` in `ci/patch.py`). Upstream encrypts conferences alone; in Pluma the call of a group or a channel keeps its own interface and rights and takes the encryption of a conference (tde2e): a fresh key and a block of the chain with every join (the last block is asked for first, a zero block starts an empty chain), the emoji of the key above the participants, and the members of the chain who left removed from it by those who stay. Whether a call is encrypted never depends on what the server says of it: an RTMP flag or a broadcast stream in the answer to a join cannot take a call out of its encryption, and the answer is never read as a stream, whose parts come from the server unencrypted. The call rejoins with a new key by the rules of ADR 0060 §5 (`E2E_REJOIN_RULES`): at once when tde2e fails, on `GROUPCALL_FORBIDDEN` of a write to the chain or of a poll, when the chain lags behind the server for more than 12 seconds, and when for 15 seconds no frame of anyone is decrypted while the chain is current; at most three times in five minutes, after 0, 2 and 5 seconds plus up to one at random, then the call ends with a message (`lng_pluma_group_call_e2e_failed`). A join `CONF_WRITE_CHAIN_INVALID` refuses (another join took the chain's height first) reads the last block again and goes again on it, by ADR 0060 §5 as refined on 2026-11-13: only refusals after which the last block is still the one the refused join was made on count toward the limit of 10 in a row (the chain stands, so it is no race); while the chain moves, as when every member joins again at once after a restart of the SFU, the join goes on, for at most 100 attempts per join (`kE2EChainRetries`, `kE2EChainAttempts`); past either it is the error of a join. Upstream retries without a limit. Every 5 seconds from a join the call sends the server's SFU, over tgcalls' data channel of the main connection while it is open, a `PlumaE2EStatus` v1 report: its number since the join, the height of the chain and the prefix of the hash of its last block, the offsets each sub-chain is polled from, the tde2e error the key failed with, the epochs it encrypts with, those it decrypted and those it could not, and per sender the frames decrypted and refused by reason since the last report; no key, nonce, emoji or frame (`E2E_STATUS_FIELDS`, limits `E2E_STATUS_LIMITS`). Only the user joins a group call, never as a channel. No RTMP: no "Stream with…" in the menu, no stream URL and key in a call's settings, `calls_group_rtmp.cpp` out of the build, and no live stories (a story that is a live stream is left out). No recording: the server does not record a call, so the menu never offers it. The check fails when upstream adds a check of `conference()` in the call, another way to join, create, stream or record a group call, or another place that makes a live story's call. Since 7.5 upstream runs group calls on tgcalls' engine over WebRTC's PeerConnection, which sends H264 by default; Pluma's SFU forwards VP8 alone and was checked with the custom engine, so that one is the default (`tdesktop_voip_legacy_calls` of the app config, "true" until it comes).
- **Colours of calls** (task 094 of the server repository; `CALL_COLORS` in `ci/patch.py`). The owner's sage gradients of calls, the same points as Telegram's iOS app draws (`CallBackgroundLayer.swift`): the one-to-one call fills its background, where upstream fills one colour, with the gradient of its state, connecting until it is established, connected, or a weak signal with no bar (`PanelBackground::setState`); the peer's own profile colours stay upstream's. The call palette (the backgrounds, lists and menus of the one-to-one and group calls, the muted, speaking, raised-hand and muted-by-admin colours, the bar of a scheduled call, the volume of a member) takes Pluma's colours by meaning in every theme the app carries; the answer, hang-up and leave buttons keep their green and red. The check fails when a colour of calls in any theme is not Pluma's or a grey, or a source of calls holds one of Telegram's.
- **Large files over HTTPS** (task 107 and ADR 0071 of the server repository; `CDN_HTTPS_EDITS` in `ci/patch.py`). The app tells the server with `pluma_cdn` in the params of `initConnection` that it takes large files from the server's HTTPS CDN. The server's `upload.fileCdnRedirect` then carries the address in its token (`PLH1`); the key, the IV and the hashes still come over MTProto from the server. The new `storage/download_cdn_https.cpp` fetches each block of 128 KB with a `Range` request in a thread of its own, with no cache, no redirects and no cookies, and takes only a 206 with exactly the block asked for. The download decrypts and checks it as upstream checks a block of Telegram's CDN, and no block reaches the file or the player without its hash. A 403 or 410 asks the server for a fresh address, at most three times a download. Anything else, a wrong hash among it, takes the rest of that download from the server. Three failures of the network in a row turn the CDN off in the whole app for ten minutes. It works with no proxy or through a SOCKS5 or HTTP proxy, and never with an MTProto or WEB proxy, around which it would go. The logs name the CDN's host alone, never the address or the token. A development build also takes plain `http://` to its development server (`--dev-cdn-http`, passed by `ci/configure.sh dev`). The check fails when a build for the real server has that, when another place asks for `cdn_supported` or cancels a request in MTProto alone, or when a log line of downloads writes the address, the token or the key.
- **Edges through a CDN** (task 109 and ADR 0072 of the server repository; `EDGE_EDITS` in `ci/patch.py`). Where the server's address is blocked or freezes, the app reaches the server through an edge: MTProto over WebSocket in TLS, `wss://<edge>/apiws` of a CDN or of a node of the server's, which to the network is an ordinary HTTPS site. The binary messages carry what a TCP connection to the server carries, the obfuscated header first; the server pings every 20 seconds, the app answers and drops a connection with nothing from the edge for 45 seconds. The edges of the build are `PLUMA_EDGE_WS_URLS`; the server's `pluma_edge` of `help.getAppConfig` replaces them and their order (the last one taken is kept in `tdata/pluma_edge`). Every edge is one more address of datacenter 1 after the direct ones: the app tries them all at once, as upstream tries the direct addresses, takes the direct path when it answers within two seconds of an edge, and an edge when the direct one does not connect. Freezes of two direct connections in a row (a request and no byte back for 15 seconds, or until the app drops the connection for that silence itself, whichever comes first; two freezes within 10 minutes are a row, whatever the connections between them answered) or a connection through an edge put the edges first for `sticky_s` (30 minutes by default), in memory alone. A proxy of the user's turns the edges off, as it takes the direct path's place. The new `mtproto/details/mtproto_edge_socket.cpp` is the socket over upstream's `Core::WebSocketClient`, which now sends `User-Agent: Pluma`; `mtproto/details/mtproto_edge_route.cpp` keeps the list and the order. Without `PLUMA_EDGE_WS_URLS` none of it is in the build. The check fails when the edges go above the direct path by default, another place makes a test connection or an edge's socket, or the build's list is not the variable's.
- **The path to the server by probes** (task 113 and ADR 0073 of the server repository; `PATH_EDITS` in `ci/patch.py`, [`path-selection/`](path-selection)). With edges in the build, the app no longer judges a path by the first answer to a request of a few hundred bytes, which a path that freezes after its first ~16 KB also gives. It probes the direct path and the edges on connections of their own: after `resPQ` it asks the gateway for 64 KiB (`pluma.probe`, the gate) or 192 KiB (the rank) and times the bytes as they come; a path that carried a byte and then nothing for 1.5 seconds froze. The score of a path is its round trip plus the time of 256 KiB at its speed. The sessions connect at once, in the order of the memory of this network (the country of the server's `pluma_probe` and a hash of the kinds and prefixes of the interfaces; no SSID, location or address is kept), and the main session of datacenter 1 probes beside them: at the first connection of a run and after a change of the network (a race of the best path of the memory, or of the first group of the server's order, the rest 0.8 seconds later), 5 seconds after that unless the network was ranked within 30 minutes, when a request waits 4 seconds for a byte, and every 6 hours for a user who did something meanwhile. A path that failed or froze moves the sessions at once; a better one when it scores 0.25 of the current one once, or 0.7 twice in a row a minute apart, 10 minutes after the last switch and after a transfer of files (two minutes at most). A frozen path stays out of the race in that network for a day, until a rank passes; a race all of whose paths drop out is the network and is not remembered. The edges are probed only where the server's order puts them first or the direct path is not good. The server's `pluma_probe` sets the sizes and times; a gateway that answers no probes leaves the order to the edges of task 109 until the next app config, and the guard of task 109 against freezes stays. The memory, the parameters and up to 16 networks are kept in `tdata/pluma_edge_paths`. A proxy of the user's turns it all off with the edges. The rules without Qt (`mtproto_path_rules.h`) have their test, `path-selection/rules_test.cpp`, which `ci/path_rules_test.py` builds and runs. The check fails when the new files are not `path-selection/`'s, the constants of the protocol differ from the server's contract, the bands of the priorities are narrower than upstream's, or another place probes a path or reads `pluma_probe`.
- **Location picker on MapLibre** (task 112 of the server repository; `LOCATION_PICKER_EDITS` in `ci/patch.py`, [`location-picker/`](location-picker)). Upstream's picker of a point on the map loads Mapbox GL JS from `api.mapbox.com` and shows "Location" only when the app config gives a Mapbox token in `tdesktop_config_map.maps`. The Pluma server gives there the address of its own maps, `https://<host>/<key>`, and the languages of their labels in `pluma_maps_styles`. The picker's page is MapLibre GL JS 5.24.0, built into the app with the rest of the page, and shows the server's style, dark in a dark theme, in the interface's language when the server has it (Russian for Belarusian, Kazakh, Kyrgyz, Tajik, Uzbek, Armenian and Azerbaijani, English otherwise). macOS and Linux fetch the server through the page's own address, as upstream fetched Mapbox; Windows fetches it directly. The page reaches that server and its own origin alone. A webview without WebGL 2 shows upstream's webview error in place of the map. The address under the point stays the system's: macOS names it, Windows and Linux show the coordinates; the server sends no geo token, so Mapbox's geocoder is never asked. The check fails when the page's files are not the pinned release, another place makes the picker's config, or another source names `api.mapbox.com`.
- **Music** (tasks 128 and 141 of the server repository, ADR 0077; [`music/`](music)). The section that takes the place of News is code of its own: the real sources of `music/src` are copied into `Telegram/SourceFiles/pluma_music`, listed for CMake from the folder and compiled with the app, and its texts from the table of the five clients, `music/strings.json` ([`ci/music.py`](ci/music.py), the same as the table in the other clients' repositories, checks it). The check fails on a host name, an IP address or a URL in a literal of the catalog or a text of the table (the section talks to Pluma only), on a text the user sees that is not a key of the table, on a key without every bundled language, on a listing that is not the folder's, and on the name of the engine behind the section anywhere in the repository ([`music/README.md`](music/README.md)).
- **Music in the app** (tasks 144–148). With `pluma_music` of the app config on, and in a build that declares the capability, the main menu has "Music" where News stands, and the folders strip a button over the folders; the section opens in place of the chats list, as News does upstream, and its albums, artists, playlists, charts and lists open where the chats do. It has the home screen, search with suggestions, the library, playlists (made, edited, reordered, deleted), the listening history and radio; the picture of the account in its corner opens My Profile. A track plays in the app's own player, as a local message around the document the server gives for it, so the bar over the chats, the media keys, MPRIS and the system's controls are upstream's; the queue is the section's, with shuffle, reverse order and repeat of the bar; that bar shows the track's cover and has no speed button, for the section's music always plays at 1x. The patch checks each of the few places of upstream that reach it (`MUSIC_SECTION_EDITS`).
- **Music, the schema** (task 143). The section's constructors and methods are the server's file `music/pluma_own.tl`, kept here as it is (a test counts each id as the CRC32 of its line); the patch adds its lines to `api.tl`, from which the build generates the types. `initConnection` says `pluma_music` with the version of `PlumaMusic::kCapability` (`music/src/pluma_music_capability.h`), for every session of every datacenter; 0 says nothing, and the server sends none of the constructors to a client that does not say it. Until their views come (task 150) such media would look like any unsupported message. The app keeps no messages between runs, so nothing is asked for again after an update.
- **Updates from the Pluma server** (tasks 054 and 074 of the server repository; [Releases](#releases)). tdesktop's own updater is on, with Pluma's packages, in the format of its update system v2: the app asks `https://pluma.chat/dl/desktop/current4` (the server gives the prefix in `help.getConfig`; the default is `PLUMA_UPDATE_PREFIX`), downloads the package of its system and accepts it only if it is signed under Pluma's root key: the patch replaces Telegram's root key, manifest and manifest signature in `Telegram/Resources/update` with [`config/update`](config/update), and `VerifyUpdate` of `core/update_verify.cpp` works as upstream's. Only the manifest's release key signs, Ed25519. Then the Updater replaces the files.
  - No check over MTProto: it reads Telegram's channel `tdhbcfeed`. An empty checker takes its place, so a failed or slow HTTP check is handled as upstream handles it.
  - The packages keep the names of the Pluma server's feed (`tx64upd<N>`, `tmacupd<N>`, `tlinuxupd<N>`); the app's search for a downloaded package accepts those beside upstream's `td-update-*`.
  - The macOS package is one universal app, for both processors (`TargetFromPlatformKey` answers `mac` for `armac`).
  - The Windows package is raw LZMA from Python's `lzma`, which ends with an end marker the SDK's `LzmaUncompress` leaves unread: the app no longer insists that every byte is read (`core/update_unpack.cpp`); the payload is authenticated before this.
  - The Updater looks for `Pluma.app` on macOS, and on Windows writes the uninstall entry under Pluma's GUID and name, not Telegram's (next to an installed Telegram Desktop it would have rewritten that one).
  - The updater compares Pluma's build number, `PlumaBuild` (the run number of CI), where upstream compares `AppVersion`: in `/current4`, in `RunningUpdateVersion` and in the downloaded update. `AppVersion` stays upstream's, which tdesktop keys its local data and settings migrations by. A release is `7.4.1.NNNNN`, its package `t*upd<N>`.
  - The updater asks the feed every hour or so, every 50 to 70 minutes: 50 minutes and a random part of up to 20 (`UpdateDelayConstPart` and `UpdateDelayRandPart` of `config.h`), where upstream waits 8 to 16 hours. A release on the site reaches running apps within about an hour; an app whose last check is older than that asks at its next start.
  - A development build asks `https://127.0.0.1/dl/desktop` and carries a root key whose private half nobody keeps ([`config/dev/update`](config/dev/update)): it never updates itself.
- **Brand:** the name, the icons and the colours of Pluma ([Branding](#branding)).

- **Backports to the build scripts** (`BACKPORTS` in `ci/patch.py`), byte for byte as upstream made them later: none at the pinned release.
- **Build script edits of Pluma's own** (`BUILD_EDITS`), each in the commands of one system, so the cached libraries of the other stay valid:
  - macOS: Qt and tg_owt (WebRTC) are built in their release variants alone, and Qt without `-force-debug-info`. The Release client links nothing else (cmake_helpers picks a library's variant by the configuration), and Qt's debug information serves symbol files for crash reports. These debug builds were the bulk of the 20 GB of macOS libraries (4.8 GB in the cache). Qt is installed into an emptied prefix, so a previous build leaves nothing behind there. The small debug builds of other stages stay as upstream has them.

After the edits, the result is checked again over all of `Telegram/SourceFiles`:
- no address in Telegram's published ranges and no MTProto key of Telegram's;
- the server key and nothing else (three copies);
- no code that constructs the classes asking Google, Mozilla or Firebase;
- the updater and the crash reports compiled out;
- the identity of every platform;
- the brand: no text that names Telegram but what `LANG_KEEP` and `CODE_TELEGRAM` keep, no `tg://` link, no `t.me` but what `LINKS_KEPT` keeps and `pluma.chat` wherever the edits put it, Pluma's icons, no Telegram blue in the default themes, Day, Night and the bases of chat themes but what `KEPT_BLUE` keeps, people's blue and cyan Pluma's in every theme and in the export;
- every key of Pluma's a source uses is in the built-in English and every one there is used, `Lang::Hard` is keys alone, and the texts and colours task 118 replaced are nowhere else;
- Day and Night with Pluma's palettes, backgrounds and tiles, no Telegram colour in the Premium palette of any theme, and no call of a toast or box in the sources that shows the code of an error unless through `Lang::ErrorText`.

The check also covers the layer (`api.tl` says `LAYER 236`), the version, and the toolchain of `upstream.env` against the upstream's own build files.

What the patch leaves, and why:
- **Links** to `t.me`, `telegram.org`, `fragment.com` and the like in the interface: the terms and the privacy policy, the Premium, Stars, ads and mini app pages, the source code and the changelog in the About box. Each opens only when clicked.
- **Requests the user starts:** translation through a web provider, the address of a location being sent (Mapbox), payment forms (Stripe, Smartglocal), bot web apps and Instant View pages, files linked from messages. They reach the services the content names, as in any client.
- **Telegram's former 1024-bit update keys** in `_other/packer.cpp`, which Pluma does not build.
- **The wallet** (Money, TON; tdesktop 7.3): off by default (`wallet_available` of `help.getAppConfig`): the Pluma server has no wallet service, and upstream turns it on when the server says nothing. The hosts of the wallet, its gifts and collectibles (`toncenter.com`, `fragment.com`, `tonviewer.com`) stay in the sources behind that switch; `HOSTS_KEPT` in `ci/patch.py` stops the patch at a new one.
- **Connections made through MTProto** (emoji sets, spellchecker dictionaries, the language pack, calls) go to the Pluma server, which answers for them.

## Branding

The brand of Pluma (task 017 of the server repository) comes from [`brand/`](brand), and the patch applies it as exact edits like the rest: a string, an icon or a colour of the upstream that differs from what the tables expect stops it.

- **Name.** What the user reads says Pluma, not Telegram:
  - the built-in English (`Telegram/Resources/langs/lang.strings`): the 321 strings that name Telegram, "Telegram Desktop", "Telegram Premium", "Telegram Stars" and the like included, pinned with their counts in [`brand/strings.txt`](brand/strings.txt);
  - the texts in the code (`CODE_NAMES` in `ci/patch.py`): the first screen, the window title, the About box, the main menu, notifications, the macOS app menu and title, the Linux menus, the Windows shortcuts, the ring around a round video being recorded, the title of a bot web app on Linux, the export's HTML, the shortcut files.

  What stays: the text of links (`telegram.org`, `t.me`: they open Telegram's pages), "Telegram API" credited in the About box, names in code, files and protocols nobody reads (`CODE_TELEGRAM`), the copyright notices. Other languages come from the server's language pack.
- **Icons**, rendered from the brand kit's SVG by [`brand/render.sh`](brand/render.sh) into `brand/tree`, at the paths of the upstream files they replace (`ASSETS`: each checked against the upstream's SHA-256):
  - Windows: the executable's icon (`icon256.ico`) and the window, taskbar and tray icon (`logo_256.png`, also Linux's);
  - macOS: the app icon (the Xcode asset catalog and the iconset), its round variant, the menu bar icon. macOS 26 draws an icon of that format on a grey plate, so `ci/package.sh` puts the Icon Composer icon [`brand/Icon.icon`](brand/Icon.icon) in its place (the mark on white, flat; actool also renders it for older systems);
  - Linux: the sizes `install()` puts in hicolor;
  - the monochrome tray icons, the mark in the centre of QR codes, and the mark on the intro screen in four layers (the ring and three feathers), which the palette colours.
- **Colours**, palette "graphite and sage": graphite for text and icons, sage as the one accent, no Telegram blue.
  - The default light theme, Classic: `colors.palette` of lib_ui, [`brand/palette-day.txt`](brand/palette-day.txt).
  - The default dark theme, which a fresh install opens on a dark system (Tinted): `night.tdesktop-theme`, [`brand/palette-night.txt`](brand/palette-night.txt). The patch writes the theme's zip again.
  - The theme tiles of Settings, the base colour of the accent picker, the circle in the centre of QR codes.
  - The bases of chat themes (a theme a chat takes from the server, the previews of wallpapers by day and by night) take the same tables (`BASE_TABLES`), so the accent of a chat theme recolours Pluma's sage, as it recolours Telegram's blue upstream.
  - Day and Night, the other built-in themes of Settings → Chat Settings, take the same tables too (`DAY_NIGHT_TABLES`): each key the theme sets has the table's colour, and what the tables leave of Telegram's accent takes Classic's or Tinted's. Their own greys and colours of file types stay. Day's background is one sage of the default wallpaper (#8fa992), Night's that of Tinted; their tiles and the accents their pickers start from are Pluma's. A built-in theme the user chose in an older build, saved with that build's colours, is read from the build's own file at the next start, the chosen accent kept.
  - The Premium palette (buttons, badges, stars, the Premium screens and their animated gradients, the icons of Premium's features, the icon of premium sticker sets): sage from soft to deep, in `brand/palette-day.txt`, which every theme takes it from. The accent picker leaves all of it, as upstream leaves most of it; the light shade of the 3D star is the light sage of outgoing bubbles.
  - The default wallpaper: the sage gradient of Pluma's web app, in the same four points; a default wallpaper saved with Telegram's colours takes it.
  - The rest that drew Telegram's colours: the pin of the location picker (the theme's accent), the volume of the video editor's audio (as of a call member), the HTML export (links and quotes in sage, its dark mode in the colours of calls), the page of a WEB proxy.
  - People's colours, the seven Telegram gives a user or a chat by its id for its letter avatar (a gradient), its name in groups and the bars of its replies and link previews, stay Telegram's, except blue and cyan (`IDENTITY_COLORS`): blue is the palette's sage (avatars #7fa082 to #5b7a5e, names #4f6e52, in the dark themes #9dbb9f), and cyan a teal without Telegram's blue (avatars #5bcbc4 to #2c9c98, names #1f8a80, in the dark themes #53ccc6, the teal of Telegram's Android app at night: Telegram's own here, #62d4e3 and #57c9e0, lean to blue). So in every theme of the app: Classic and Tinted, Day and Night, and the bases of chat themes (`TELEGRAM_THEMES`). The accent picker leaves them as it does upstream. The HTML export draws a letter avatar in one colour, there the middle of the gradient (#6d8d70, #44b4ae). The colours from 7 up come from the server (`help.getPeerColors`) for names and bars, and stay; upstream draws their letter avatars in the slot of their number modulo 7. What draws the blue or cyan slot as a plain colour follows, and so do folder tags, in the second colour of their slot:
    - blue, now sage: the session icons of Settings → Devices for Windows, macOS and the rest, the placeholder of a photo to choose, the picture of a shared folder link, the icons of Contacts and Not archived among the chats of a folder, the giveaway icon and badge in the list of boosts; in Day, Night and the bases of chat themes, whose Saved Messages gradient refers to the blue slot, the avatars of Saved Messages, Replies and My Notes, of the currency of a gift transfer and of a search of posts in the history of Stars;
    - cyan, now teal: the session icons of iPhone and iPad, the App Store in the history of Stars, the icons of Non-contacts and Read among the chats of a folder, and what upstream draws in `colorIndexBlue`, which is cyan's id 4 despite its name: the tag "+N" of more folders, the rows of the list of boosts, the giveaway to chosen users, the bar of a sponsored message without a colour.

  Outgoing bubbles are one colour: Desktop draws gradient bubbles for cloud chat themes only. Blue stays where it means something else (`KEPT_BLUE`): file type colours and the statistics palette; the colours of calls (`CALL_COLORS`) and of Premium are Pluma's. The accent presets of the picker after a theme's own accent are Telegram's, for the user to pick.
- **Texts are keys** (`UI_POLISH_STRINGS`): what upstream writes in English in reachable places has a key of the language pack, its English upstream's: every text of `Lang::Hard` (the server's errors in two-step verification and the recovery email, a call of an incompatible app, favourite stickers, autostart, the proxy settings, Passport), the errors of group calls and conferences and of a one-to-one call, which go to the log as codes and reach the user as a sentence, the name of a window to share, an unknown error of recording, a WebView that does not start, the box after a crash of OpenGL. The texts that read `t.me/` read `pluma.chat/` (a group's public link, the Premium limits, the links of a fact check). The menu of the translation bar no longer credits Cocoon, Telegram's network: the Pluma server translates.
- **Errors of the server are texts** (`ERROR_TEXTS`, `ERROR_TEXT_CALLS`, `ERROR_TEXT_EDITS`): about 130 places in 58 files of upstream showed the code of an error the server answered (`error.type()`, "Error: " and the code) in a toast or a box. Each takes `Lang::ErrorText` (`lang/lang_keys.cpp`), which writes the code to the log and gives the text of the language pack for it: Telegram's own text where upstream has one for the code (too many tries, the action is unavailable, an invalid invite link, the user's privacy and the like), else one of five keys of Pluma's (`lng_pluma_error_*`), "Something went wrong. Please try again later." for any other code. What the server does not serve (`ERR_ENTERPRISE_IS_BLOCKED`) reads as "Sorry, this action is unavailable." A text that is already the language pack's passes as it is.
- **The service notifications account** is drawn as any user: by the photo the server gives it (`pluma-admin service-photo`), by its letter until that loads. Upstream draws its logo meanwhile, and the list of chats kept the logo over the photo.
- **The service account** of the server (`user.support`) says "service account" where a last seen goes, in place of upstream's "support": the text of `lng_status_support`, in the built-in English and, for every language, in the language pack the Pluma server serves.
- **Ways into Telegram's services**, gone: the FAQ, Telegram Features and Ask a Question in Settings, and Contact Support among the alternatives to logging out (the server does not serve `help.getSupport`), the FAQ in the login screen's settings and in the About box, the link of the main menu's footer to desktop.telegram.org, the Help of a banned phone number (an e-mail to Telegram's support).

To change an icon, edit its SVG in `brand/svg` and run `brand/render.sh` (librsvg's `rsvg-convert` and ImageMagick 7); commit the SVG and the rendered files together. The palettes are tables of `key: upstream value -> Pluma value`; people's colours are one table for every theme, `IDENTITY_COLORS` in `ci/patch.py`, a line for each colour.

## Configuration

Set these in the repository's *Settings → Secrets and variables → Actions → Variables*:

| Variable | |
|---|---|
| `PLUMA_SERVER_IPV4` | The server's IPv4 address. The built-in datacenter takes an address, not a host name. |
| `PLUMA_SERVER_PORT` | The port of the server's MTProto gateway (gnetway). |
| `PLUMA_SERVER_IPV6` | Optional. The server's IPv6 address. |
| `PLUMA_RSA_PUBLIC_KEY` | The server key as a PKCS#1 PEM: `openssl rsa -in server_pkcs1.key -RSAPublicKey_out` |
| `PLUMA_EDGE_WS_URLS` | Optional. The edges of the server (task 109): from one to four `wss://<host>/apiws` by commas, in the order the app tries them, e.g. `wss://<prefix>.gcorecdn.com/apiws,wss://ru.pluma.chat/apiws`. A host name, not an address, and none of Telegram's. Empty: no edges in the build. |
| `PLUMA_AGE_RECIPIENT` | The owner's [age](https://age-encryption.org) public key (`age1...`); see [Builds for a server](#builds-for-a-server). |

None of these values is a secret: every build carries them. They have the same names as in `pluma-android` and `pluma-ios`.

- **No server variables set.** CI builds for the development server of [`config/dev`](config/dev).
- **All three set.** CI builds for that server. A manual run can still ask for a development build (*dev*).
- **Some but not all set.** The check job fails within seconds.

## Development build

Without the server variables, every run builds for the development server: `127.0.0.1:10443` with the development key of [`config/dev`](config/dev). The app reaches a server stack that runs on the same computer. Such a build carries no secret and stays plain in the artifacts of the run for seven days: `pluma-desktop-linux-dev`, `pluma-desktop-windows-dev`, `pluma-desktop-macos-dev`.

1. In the server repository, start the stack with the development key and the gateway on port 10443, and allow a phone number:
   ```sh
   E2E_SERVER_KEY=~/pluma-dev-secrets/server_pkcs1.key E2E_GATEWAY_PORT=10443 test/e2e/run.sh up
   test/e2e/run.sh admin allowlist add +79990000001
   ```
   On another computer than the one with the stack, forward the port first: `ssh -N -L 10443:127.0.0.1:10443 <the stack's computer>`.
2. Download the build of the run: `gh run download <run id> -R sckraaa/pluma-desktop -n pluma-desktop-macos-dev` (or `-linux-dev`, `-windows-dev`), and check it with `shasum -a 256 -c *.sha256`.
3. Start it:
   - **macOS** (Apple Silicon and Intel). The app is signed ad hoc, without a Developer ID, so Gatekeeper blocks it once:
     ```sh
     unzip pluma-desktop-*-macos-dev.zip
     xattr -dr com.apple.quarantine Pluma.app
     open Pluma.app
     ```
   - **Windows** (10 and 11, x64). Unzip to a folder of its own and run `Pluma\Pluma.exe`. SmartScreen warns about an unsigned app: *More info → Run anyway*. The data lives in that folder (`tdata`), or in `%APPDATA%\PlumaDev` if the folder is not writable.
   - **Linux** (x86-64, glibc 2.28 or newer):
     ```sh
     tar -xJf pluma-desktop-*-linux-dev.tar.xz
     ./Pluma/Pluma
     ```
     For a menu entry, put `Pluma` on the `PATH` (`~/.local/bin`) and `chat.pluma.desktop.desktop` into `~/.local/share/applications`.
4. Sign in with the number. Get the code with `test/e2e/run.sh admin login-code +79990000001`.
5. Take the stack down with `test/e2e/run.sh down`.

A development build keeps its data in a folder of its own, `PlumaDev` (`PLUMA_DATA_NAME` of [`config/dev/server.env`](config/dev/server.env): `~/Library/Application Support/PlumaDev`, `%APPDATA%\PlumaDev`, `~/.local/share/PlumaDev`), not in the `Pluma` of a build for the real server: each would otherwise read the other's data, the server's address among it, and a build for the real server would knock at the development server.

A second Pluma, say a second account, starts with its own data folder: `Pluma -workdir <folder>`.

## Builds for a server

A build for a real server is the same build as the development one, for another address and key. The macOS app of it is also signed with Pluma's Developer ID and notarized ([Signing](#signing-macos)); the Windows one is not code signed (there is no certificate), and the development builds stay signed ad hoc.

Anyone can read the workflow artifacts of a public repository. So a build for a real server leaves its job only encrypted with the owner's age key; the check job fails within seconds when `PLUMA_AGE_RECIPIENT` is not an age public key.

1. Create the age key once and back it up off-line. The key of `pluma-android` or `pluma-ios` works too.
   ```sh
   age-keygen -o pluma-desktop.agekey        # prints the public key, age1...
   gh variable set PLUMA_AGE_RECIPIENT -R sckraaa/pluma-desktop --body age1...
   ```
2. Set the server variables ([Configuration](#configuration)).

The builds are the artifacts `pluma-desktop-linux`, `pluma-desktop-windows` and `pluma-desktop-macos` of the run, kept for 30 days:

```sh
gh run download <run id> -R sckraaa/pluma-desktop -n pluma-desktop-macos
for f in pluma-desktop-*.age; do age -d -i pluma-desktop.agekey -o "${f%.age}" "$f"; done
shasum -a 256 -c pluma-desktop-*.sha256
```

Publishing to the server for download is a later step.

### Signing (macOS)

The job `release` takes the macOS app of a build for the server and signs it with the Developer ID Application certificate, with the hardened runtime, a secure timestamp and upstream's entitlements (`ci/macos.entitlements`, a copy of `Telegram.entitlements` that the patch checks). The signed app goes into Pluma's DMG (`ci/make-dmg.sh`): a window with the app, a link to *Applications* and the background of [`brand/dmg`](brand/dmg), an arrow and the hint to drag the app there, in Russian and in English (a DMG window cannot follow the system's language). dmgbuild writes the window's layout without Finder, pinned with its hashes in `ci/dmg-requirements.txt`; the background is rendered from `brand/dmg/background.html` by `brand/dmg/render.sh`. The DMG is signed with its own identifier (`chat.pluma.desktop.dmg`), Apple notarizes it with the app inside, and the ticket is stapled into the DMG, so Gatekeeper opens it without a warning, as upstream does (`Telegram/build/build.sh`). The job runs in the environment `release`, which holds the keys and waits for the owner's approval (*Review deployments* in the run). Its artifact is `pluma-desktop-macos-signed`, encrypted like the others:

```sh
gh run download <run id> -R sckraaa/pluma-desktop -n pluma-desktop-macos-signed
```

Apple answers most submissions within minutes but may take longer, and keeps checking after `notarytool` stops waiting ([Apple](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow)). The job waits half an hour. When Apple is not done by then, the job still succeeds: its artifact is `pluma-desktop-macos-notarizing`, the signed DMG without the ticket and the id of the submission (`<name>.notary-id`), and the run's summary says so. Later, the workflow `staple-macos` waits for Apple's answer, staples the ticket to the DMG and leaves `pluma-desktop-macos-signed` in its own run; while Apple is still checking, it fails with a message, and re-running its job later is enough. It runs in `release` as well.

```sh
gh workflow run staple-macos.yml -R sckraaa/pluma-desktop -f run=<run id of desktop>
gh run download <run id of staple-macos> -R sckraaa/pluma-desktop -n pluma-desktop-macos-signed
```

The secrets of the environment `release`:
- `PLUMA_DEVELOPER_ID_P12`, `PLUMA_DEVELOPER_ID_PASSWORD`: the certificate with its key, a PKCS#12 file in base64, and its password. The key and the certificate request are made on a Mac, the certificate in the Apple Developer account (*Certificates*, *Developer ID Application*, by the Account Holder); `security import` takes a PKCS#12 written with LibreSSL (`/usr/bin/openssl pkcs12 -export`), not with OpenSSL 3's defaults.
- `PLUMA_NOTARY_KEY`, `PLUMA_NOTARY_KEY_ID`, `PLUMA_NOTARY_ISSUER_ID`: an App Store Connect API team key with the access *Developer* (the `.p8` file in base64), its key id and the issuer id.
- `PLUMA_AGE_IDENTITY`: the age key that decrypts the build.

Without `PLUMA_DEVELOPER_ID_P12` the job signs nothing and says so. The step `sign` of `ci/sign-macos.sh` runs on a GitHub runner only: it puts a keychain of its own on the user's search list. The step `staple` needs only the API key, so it works on any Mac too. `ci/sign_test.py` runs both steps against fakes of the macOS tools, and `ci/publish_test.py` the publication of the DMG.

### Crash reports (macOS)

The released app is stripped, so a crash report of it names offsets only. `ci/package.sh` keeps the symbols first in a dSYM, and a build for the server leaves it as the artifact `pluma-desktop-macos-symbols` for 90 days, not encrypted (it holds no key). A report is read with it on a Mac: the report's image UUID is the dSYM's (`dwarfdump --uuid`), and `atos` names each frame of the report's `Telegram` image:

```sh
gh run download <run id> -R sckraaa/pluma-desktop -n pluma-desktop-macos-symbols
tar -xJf pluma-desktop-*-macos.dSYM.tar.xz
atos -o Telegram.dSYM/Contents/Resources/DWARF/Telegram -arch arm64 -l <load address of Telegram> <addresses>
```

The message of a failed assertion (`Assertion Failed! …` with the file and line) is in the log, `~/Library/Application Support/Pluma/log.txt`, until the app starts again.

## Releases

The job `release` of a build of `main` (one approval) hands the Linux and Windows builds that built to the releases service of the server (`ci/publish.sh`): the site offers the installers, and the updater of installed apps takes the update packages, which `ci/pack_update.py` packs and signs and reads each back as the app does before it goes out. The notes are [`release/notes.en.txt`](release/notes.en.txt) and [`release/notes.ru.txt`](release/notes.ru.txt).

**macOS is not published.** Pluma's native macOS app replaces this one on the Mac (task 122 of the server repository; ADR 0035, addendum of 2026-12-09): the site's macOS platform is that app's, and the releases service refuses this app's macOS form. The macOS build still runs on every push and pull request, and a build of `main` is still signed and notarized into the artifact `pluma-desktop-macos-signed` ([Signing](#signing-macos)); neither `release` nor `staple-macos` hands it to the server. The installed macOS apps of this project get no update from the server once the native app's first release is out. `ci/publish.sh` keeps its macOS branch, which its tests cover.

The format of the packages is in [`release/update-format`](release/update-format), `v1` or `v2`:
- `v2` is the format the updater of 7.4.1 and later reads: the "TDUP" envelope signed by the Ed25519 release key of `config/update` (the secret `PLUMA_UPDATE_KEY_V2`).
- `v1` is the RSA format of the apps up to 7.0.9, which still read it (the secret `PLUMA_UPDATE_KEY`). The new app refuses it, so `v1` is for one release only: the first build of 7.4.1 reaches the installed 7.0.9 apps in it, as their last update of that format. The file says `v2` since 7.5.0: a build in `v1` does not reach the apps that took 7.4.1. An app that did not update in between has to be installed once more from the site.

Once, before the first build with the updater of 7.4.1:

1. The update keys: `ci/update-key.sh` keeps the RSA key of format v1 in `~/pluma-secrets/desktop/update-key.pem`, makes the Ed25519 root and release keys there (`update-root.pem`, `update-release.pem`; back them up off-line; a new root key locks every installed app out of updates; the root key never goes to CI), sets the secrets `PLUMA_UPDATE_KEY` and `PLUMA_UPDATE_KEY_V2` of the `release` environment and writes the public root key, the manifest and its signature to [`config/update`](config/update), which the patch builds in. Commit that folder. Nothing secret is printed.
2. The upload token: `teamgramd/deploy/releases/put-token.sh` of the server repository sets the secret `RELEASES_UPLOAD_TOKEN`.

Not verified yet: the first update on Windows (raw LZMA of liblzma, read by the LZMA SDK).

## When it builds

| Trigger | Builds | Artifacts |
|---|---|---|
| Push to `main` | Linux, Windows, macOS | yes: plain for development, encrypted for a server |
| Manual run (*Actions → desktop → Run workflow*) | the systems chosen; *dev* for a development build | yes |
| Pull request | Linux, Windows, macOS | no |
| Weekly canary | the pinned upstream for the development server, on fresh runner images | no |

Changes of Markdown files and of the license build nothing.

The jobs, and what a build takes:

| Job | Runner | First build | Repeat build |
|---|---|---|---|
| `check` | `ubuntu-24.04` | under a minute | under a minute |
| `linux-env` | `ubuntu-24.04` | 2–4 h, once for each version of the upstream's `centos_env` | a minute: the image is in the registry |
| `linux` | `ubuntu-24.04`, in that image | about 1.5 h | 10–15 min (ccache) |
| `windows` | `windows-2025`, MSVC toolset 14.44, SDK 10.0.26100.0, Qt 6.12.1 | 4–6 h: the libraries, then the client (2 h) | about 15 min: the libraries and the client's compilations come from the caches |
| `macos` | `macos-26`, Xcode 26.6, Qt 6.12.1 | 4–6 h, possibly over two runs | about 10 min: the same; the app is universal (arm64, x86-64) |

Every build is in the Release configuration. The upstream's CI builds Debug, which is faster but not fit for users. The libraries are therefore built in their release variant too (`prepare.py` without `skip-release`); on macOS, Qt and tg_owt in that variant alone ([What the patch changes](#what-the-patch-changes)).

The Linux build runs in the upstream's own build environment, `Telegram/build/docker/centos_env`: Rocky Linux 8 and every library, Qt included, built from source. `linux-env` builds that image and pushes it to `ghcr.io/sckraaa/pluma-desktop-linux-env`, tagged with the Git tree hash of the directory. The layers of every stage go to the `buildcache` tag, so an image for a changed `centos_env` rebuilds only the changed stages.

A job runs for at most six hours. The libraries step stops earlier (Windows 250 min, macOS 210 min) so that what it built is saved; a first build that needs longer finishes in a second run. A failed job on `main` continues where it stopped after *Re-run failed jobs*:
- the image's stages come from `buildcache`;
- the libraries of Windows and macOS are saved even when a stage fails, and `prepare.py` skips the stages built already;
- the compiler caches are saved even when the compilation fails.

With the caches, a change of the upstream or of the patch compiles again only what it touches; a development and a server build differ in two source files.

Since the repository is public, set *Settings → Actions → General → Fork pull request workflows* to require approval for all outside collaborators.

## Caches

The GitHub Actions cache of this repository is limited to 40 GB (*Settings → Actions → General*; above 10 GB it is paid, ADR 0010 of the server repository), and an entry nobody reads for seven days is deleted. The weekly canary reads all of them. Above the limit GitHub evicts the entries read least recently, whichever system's they are, so the entries of `main` keep to a budget ([`ci/cache-budget.sh`](ci/cache-budget.sh)):
- each kind of entry has a cap, and the caps add up to 25 GB;
- before a job saves an entry, it measures it and deletes the entries of the kind that the new one supersedes, so a kind never has two entries on a branch, not even while one is saved. This takes `actions: write` in the build jobs; only that step gets the token;
- a ccache never grows past its cap (`CCACHE_MAXSIZE`). An entry over its cap is an error of the run, and is saved only where the cache cannot pass 40 GB by it: in place of entries that take as much or more, or when its overrun and those of the other entries fit in the 15 GB the caps leave free (entries of other branches count whole);
- a compiler cache is saved by every run but those of forks and Dependabot, so the next push of a pull request finds what the last one compiled; a pull request saves a finished build only. It reads its own entries and those of `main`, and `cache-cleanup` deletes its entries when it closes. Libraries are saved on `main` only.

| Entry | Cap | Size | |
|---|---|---|---|
| `linux-ccache-…` | 5000 MB | 0.9 GB | a full Release build |
| `windows-ccache-…` | 7000 MB | 1.6 GB; a cap of 1500 MB evicted during a full build | the same |
| `macos-ccache-…` | 7000 MB | 1.7 GB: two architectures | the same |
| `windows-libs-…` | 4000 MB | 2.3 GB | the libraries, Qt and the tools of `prepare.py`, release and debug variants, trimmed as upstream does |
| `macos-libs-…` | 2000 MB | 1.0 GB; 4.8 GB with the debug builds of Qt and tg_owt | the same, universal, with Qt and tg_owt in their release variants alone |

The `prune-caches` job deletes older entries of each kind on `main`, if any are left, and prints the usage, with a warning above 36 GB. The trim step of the libraries lists what each stage leaves. The image lives in the container registry, outside the cache.

The compiler caches are ccache of `upstream.env`, the version of the upstream's Linux CI, on every system. The log of a build shows their statistics (hits, misses, size), the sources that missed (`ci/ccache-stats.sh`, from ccache's stats log of the build) and how long the client took.
- Linux: the static build of that ccache, mounted in the image in place of the image's ccache 3.7.7 (EPEL 8). ccache 3 keeps each sixteenth of the cache within a sixteenth of the cap, so it evicted the precompiled headers as soon as it stored them, and 70% of the compilations of a rebuild missed; ccache 4.8 and newer clean by the size of the whole cache. Upstream's CI keeps the image's ccache, with the image's cap of 20 GB. The compiler is the image's, the same file in every run, so ccache's default check of it (its mtime and size) holds. About 70 compilations miss in every build: CMake's checks and the GObject introspection of the libraries compile in folders with random names. They take seconds, but every build saves the cache again (0.9 GB, under a minute).
- Windows: CMake's compiler launcher for the Ninja generator (`CMAKE_C_COMPILER_LAUNCHER`, `CMAKE_CXX_COMPILER_LAUNCHER`). ccache caches MSVC's compilations with precompiled headers too (sloppiness `pch_defines,time_macros`), which the client's own targets use: sccache gives up on those, and the client does not build without them. The client has no debug information (`CMAKE_MSVC_DEBUG_INFORMATION_FORMAT=`, as in the upstream CI; no build ships a PDB), and rcc writes the upstream commit's date for its resources (`QT_RCC_SOURCE_DATE_OVERRIDE`) in place of each file's mtime, which every checkout changes. ccache knows the compiler by the full version of the toolset and its target (`VCToolsVersion` and `VSCMD_ARG_TGT_ARCH` of `vcvarsall.bat`) and by the version line `cl.exe` prints, not by the mtime and size of `cl.exe` (its default check), which another image of the runner may change for the same compiler. The toolset alone is not enough: a Visual Studio update replaces `cl.exe` in the same toolset folder (14.44.35207 had cl 19.44.35229, then 19.44.35230), and a precompiled header from the cache made by the older build fails the newer one (`C1853`).
- macOS: Xcode's compiler launcher (`C_COMPILER_LAUNCHER`; CMake has none for the Xcode generator), for the compiles and the precompiled headers of both architectures. The precompiled headers leave out the mtimes of their headers (`-Xclang -fno-pch-timestamp`): Clang would refuse one from the cache after a fresh checkout. Xcode's stat cache of the SDK stays off (`SDK_STAT_CACHE_ENABLE=NO`): its path, in a folder of the runner's user, would be in every compile line (`-ivfsstatcache`) and in the names of the folders of the precompiled headers. ccache knows the compiler by the build of Xcode (`xcodebuild -version`): images of the runner install the same Xcode (26.6, build 17F113) with other mtimes, and by ccache's default check (the compiler's mtime and size) a build on an image other than the one that filled the cache missed every compile and rebuilt the client from scratch. Known by the build of Xcode, it finds every compile on either image.

The paths are the same in every run (`D:\TBuild`, `/Users/runner/TBuild`, the workspace on Linux), so ccache needs no base directory, and no compile line holds a date or the ID of a run.

To give a kind more room, raise its cap here and in `ci/cache-budget.sh` (a test compares the two), keeping the sum within 25 GB. A ccache too small for a full build evicts during the build, and the next one finds fewer hits; libraries over their cap that are not saved are built again in every run. An entry is gone if its save fails after the old one was deleted, and the next run builds it again. If the repository's limit goes back to 10 GB, the caps have to shrink with it.

## Local build

The checks need Python 3, Git and Bash, on any system:

```sh
ci/fetch-upstream.sh sparse          # ./upstream, only the files the patch reads
python3 -m unittest discover -s ci -p '*_test.py'
ci/configure.sh dev
ci/lint.sh                           # shellcheck and actionlint
brand/render.sh                      # the icons, after a change of brand/svg
```

A build follows the upstream's instructions (`docs/building-*.md` of the tag) with these scripts:

```sh
ci/fetch-upstream.sh full            # set UPSTREAM_DIR for Windows and macOS, e.g. ~/TBuild/tdesktop
ci/configure.sh dev                  # the development server; set SERVER_IPV4, SERVER_PORT, RSA_PUBLIC_KEY and use server for another
ci/build-linux.sh <image>            # Linux, in Docker: ghcr.io/sckraaa/pluma-desktop-linux-env:<tag of ci/linux-env.sh ref>
ci/windows.sh libraries && ci/windows.sh client      # Windows, Visual Studio 2022 or 2026 with the 14.44 toolset, from Git Bash
ci/macos.sh setup && ci/macos.sh libraries && ci/macos.sh client
                                     # with CCACHE_DIR set, the client compiles through the ccache on the PATH
ci/package.sh linux|windows|macos dev  # out/pluma-desktop-<version>-<system>-dev.*
```

## Updating the upstream

1. Change `upstream.env`: the tag and its commit, the version, the layer, and the toolchain of the tag (Qt in `Telegram/build/qt_version.py`, the SDK and toolset in `docs/building-win.md`, ccache in `.github/workflows/linux.yml`, the default Xcode of the macOS image). The layer must be one the server speaks. A new ccache also needs the SHA-256 of its archives in `ci/setup.sh`: the static Linux build, macOS and Windows.
2. Run `ci/fetch-upstream.sh sparse` and the tests.
3. Remove the backports the new release already has: their edits no longer match.
4. The brand: look at what the release changed in the strings, icons and default themes the patch names. `python3 ci/patch.py --strings upstream/Telegram/Resources/langs/lang.strings` prints the table of `brand/strings.txt`; `ASSETS` in `ci/patch.py` holds the SHA-256 of the icons it replaces; the palettes, the upstream value of each colour; `IDENTITY_THEMES`, Telegram's names of people's blue and cyan in each theme, and `TELEGRAM_THEMES`, the SHA-256 of the themes the patch changes for them alone.
5. Push. Where the upstream moved something, `ci/patch.py` names the file and the text it expected. A changed `centos_env` makes `linux-env` build a new image first.

## Setting up the repository

Once, by the owner:

1. After the first push, check that the first run of `desktop` passed its `check` job and started the builds. The first `linux-env` takes hours.
2. When `linux-env` has pushed the image, open the package `pluma-desktop-linux-env` (*Your profile → Packages*):
   - make it public (*Package settings → Change visibility*): public packages are free, and anyone can rebuild with it;
   - check that *Manage Actions access* lists `sckraaa/pluma-desktop`.
3. *Settings → Actions → General → Fork pull request workflows*: require approval for all outside collaborators.
4. For builds for a real server, once there is a server: [Builds for a server](#builds-for-a-server).

## Release notes

`release/notes.en.txt` and `release/notes.ru.txt` are what the update screen and the site say about the next release. Every pull request that changes the app writes them anew, in both languages and in the words of the people who use it; while the previous text is not released yet, it is extended instead. `ci/notes.sh` checks it on every pull request. A change nobody can notice ends its last commit with `Release-notes: none`.

## License

Telegram Desktop is under the GNU GPL v3 with an OpenSSL exception ([LICENSE](LICENSE)). The scripts of this repository are under the same license. A build is GPL software too: its source is the pinned upstream commit together with this repository's patch.
