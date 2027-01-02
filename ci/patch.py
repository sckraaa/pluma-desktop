#!/usr/bin/env python3
"""Turns a checkout of telegramdesktop/tdesktop into the Pluma desktop client.

Every change is an exact edit: the text it replaces must occur the expected
number of times, or the whole run fails. An upstream update that moves any
of these places stops the build here instead of producing a client that
talks to Telegram or does not sign in. After the edits the result is checked
again: no Telegram datacenter address or server key is left in the client's
sources, the fallbacks that reach Telegram are never started, and the
identity is Pluma's.

The brand is Pluma's too: the name in the interface, plm:// links in place
of tg:// and pluma.chat links beside t.me's, the icons rendered in brand/,
the palette "graphite and sage" of the default light and dark themes
(brand/palette-*.txt), and people's blue and cyan identity colours in every
theme (IDENTITY_COLORS).

The Music section is real sources: music/src is copied into the tree and
listed for CMake, its texts come from music/strings.json, and the check
fails on an address other than Pluma's in them (ADR 0077 of the server
repository). Its schema, music/pluma_own.tl, joins api.tl, and only a build
that shows it says so in initConnection.

The api_id and api_hash are not edits: the build passes them to CMake
(-D TDESKTOP_API_ID / TDESKTOP_API_HASH), together with the options that
compile out the updater and the crash reports (the patch makes CMake refuse
a configuration without them).

Standard library only, so the CI and a developer machine run it as is.
"""

import argparse
import base64
import hashlib
import io
import ipaddress
import json
import pathlib
import re
import struct
import sys
import uuid
import zipfile
import zlib

# ed25519.py lies next to this script; the build scripts run it with -I,
# which leaves the script's folder out of the path.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ed25519  # noqa: E402
import music as music_catalog  # noqa: E402

# Telegram's own server keys (production, test) with the fingerprints the
# server announces for them, and the key Telegram signs its "special config"
# (backup addresses) with. None of them may survive the patch.
TELEGRAM_FINGERPRINTS = (0xD09D1D85DE64FD85, 0xB25898DF208D2603)
TELEGRAM_KEY_LINES = (
    "MIIBCgKCAQEA6LszBcC1LGzyr992NzE0ieY+BSaOW622Aa9Bd4ZHLl+TuFQ4lo4g",
    "MIIBCgKCAQEAyMEdY1aR+sCR3ZSJrtztKTKqigvO/vBfqACJLZtS7QMgCGXJ6XIR",
    "MIIBCgKCAQEAyr+18Rex2ohtVy8sroGPBwXD3DOoKCSpjDqYoXgCqB7ioln4eDCF",
)

# Telegram's former 1024-bit update keys, which may stay only in Packer, which
# Pluma does not build.
UPDATE_KEY_LINES = (
    "MIGJAoGBAMA4ViQrjkPZ9xj0lrer3r23JvxOnrtE8nI69XLGSr+sRERz9YnUptnU",
    "MIGJAoGBALWu9GGs0HED7KG7BM73CFZ6o0xufKBRQsdnq3lwA8nFQEvmdu+g/I1j",
)

# Telegram's address ranges (core.telegram.org/resources/cidr.txt) and the
# one built-in address outside them.
TELEGRAM_NETWORKS = tuple(ipaddress.ip_network(n) for n in (
    "91.108.56.0/22", "91.108.4.0/22", "91.108.8.0/22", "91.108.16.0/22", "91.108.12.0/22",
    "149.154.160.0/20", "91.105.192.0/23", "91.108.20.0/22", "185.76.151.0/24",
    "2001:b28:f23d::/48", "2001:b28:f23f::/48", "2001:67c:4e8::/48", "2001:b28:f23c::/48", "2a0a:f280::/32",
    "95.161.76.100/32",
))
# Every address of those ranges, written out, starts with one of these.
TELEGRAM_PREFIXES = ("149.154.", "91.108.", "91.105.", "185.76.151.", "95.161.76.100", "2001:", "2a0a:", "2A0A:")

# Telegram Desktop's GUIDs, which Pluma's identity must not reuse.
TELEGRAM_GUIDS = ("53F49750-6209-4FBF-9CA8-7A333C87D1ED", "87A94AB0-E370-4CDE-98D3-ACC110C5967D",
                  "F11932D3-6110-4BBC-9B02-B2EC07A1BD19")

SOURCES = "Telegram/SourceFiles"
API_TL = SOURCES + "/mtproto/scheme/api.tl"
VERSION_H = SOURCES + "/core/version.h"
CONFIG_H = SOURCES + "/config.h"
DC_OPTIONS = SOURCES + "/mtproto/mtproto_dc_options.cpp"
INSTANCE_H = SOURCES + "/mtproto/mtp_instance.h"
INSTANCE = SOURCES + "/mtproto/mtp_instance.cpp"
CONFIG_LOADER = SOURCES + "/mtproto/config_loader.cpp"
SPECIAL_CONFIG = SOURCES + "/mtproto/special_config_request.cpp"
PROXY_DATA = SOURCES + "/mtproto/mtproto_proxy_data.cpp"
APPLICATION = SOURCES + "/core/application.cpp"
LAUNCHER = SOURCES + "/core/launcher.cpp"
LINUX = SOURCES + "/platform/linux/specific_linux.cpp"
WIN_APP_ID = SOURCES + "/platform/win/windows_app_user_model_id.cpp"
WIN_TOAST = SOURCES + "/platform/win/windows_toast_activator.h"
WIN_SPECIFIC = SOURCES + "/platform/win/specific_win.cpp"
MAC_SPECIFIC_P = SOURCES + "/platform/mac/specific_mac_p.mm"
WIN_RC = "Telegram/Resources/winrc/Telegram.rc"
CMAKE_APP = "Telegram/CMakeLists.txt"
CMAKE_OPTIONS = "Telegram/cmake/telegram_options.cmake"
PLIST = "Telegram/Telegram.plist"
ENTITLEMENTS = "Telegram/Telegram/Telegram.entitlements"
HELPER_ENTITLEMENTS = "Telegram/Telegram/TelegramWidgetHelperDirect.entitlements"
HELPER_CMAKE = "Telegram/cmake/telegram_widget_helper.cmake"
HELPER_BESIDE = ("        if (NOT DESKTOP_APP_SPECIAL_TARGET)\n            file(RELATIVE_PATH widget_helper_folder\n",
                 "        if (FALSE) # pluma: beside the app\n            file(RELATIVE_PATH widget_helper_folder\n")
DESKTOP_FILE = "lib/xdg/org.telegram.desktop.desktop"
# Telegram's root key and manifest of its update packages (update system v2),
# which Pluma's take the place of.
UPDATE_RESOURCES = "Telegram/Resources/update"
UPDATE_ROOT = UPDATE_RESOURCES + "/root-public.pem"
UPDATE_MANIFEST = UPDATE_RESOURCES + "/manifest.min.json"
UPDATE_MANIFEST_SIG = UPDATE_RESOURCES + "/manifest.sig"
QT_VERSION_PY = "Telegram/build/qt_version.py"
PREPARE = "Telegram/build/prepare/prepare.py"
DOCKER_ENV = "Telegram/build/docker/centos_env"
BUILDING_WIN = "docs/building-win.md"
LINUX_WORKFLOW = ".github/workflows/linux.yml"
# The banner of contacts' birthdays at the top of the chat list.
BIRTHDAY_CONTACTS = SOURCES + "/dialogs/suggestions/suggestion_birthday_contacts.cpp"
# The gift button of a chat and the birthday row of a profile.
HISTORY_WIDGET = SOURCES + "/history/history_widget.cpp"
PROFILE_ACTIONS = SOURCES + "/info/profile/info_profile_actions.cpp"
# The tags of Saved Messages: the session, and where they check Premium.
MAIN_SESSION_H = SOURCES + "/main/main_session.h"
MAIN_SESSION = SOURCES + "/main/main_session.cpp"
SECTION_WIDGET = SOURCES + "/window/section_widget.cpp"
STICKERS_LIST_WIDGET = SOURCES + "/chat_helpers/stickers_list_widget.cpp"
FIELD_AUTOCOMPLETE = SOURCES + "/chat_helpers/field_autocomplete.cpp"
STICKER_SET_BOX = SOURCES + "/boxes/sticker_set_box.cpp"
STICKER_SET_BOX_H = SOURCES + "/boxes/sticker_set_box.h"
STICKERS_BOX = SOURCES + "/boxes/stickers_box.cpp"
DATA_STICKERS = SOURCES + "/data/stickers/data_stickers.cpp"
HISTORY_ITEM = SOURCES + "/history/history_item.cpp"
DATA_MEDIA_TYPES = SOURCES + "/data/data_media_types.cpp"
VIEW_ELEMENT = SOURCES + "/history/view/history_view_element.cpp"
REACTIONS_SELECTOR = SOURCES + "/history/view/reactions/history_view_reactions_selector.cpp"
SEARCH_TAGS = SOURCES + "/dialogs/dialogs_search_tags.cpp"
DATA_REACTIONS = SOURCES + "/data/data_message_reactions.cpp"
# In the cmake_helpers submodule at cmake/.
CMAKE_VARIABLES = "cmake/variables.cmake"

# The brand (task 017 of the server repository): the files of brand/, the
# texts, the link scheme and the default themes.
BRAND = pathlib.Path(__file__).resolve().parent.parent / "brand"
LANG = "Telegram/Resources/langs/lang.strings"
NIGHT_THEME = "Telegram/Resources/night.tdesktop-theme"
SHELL_PAGE = "Telegram/Resources/bot_webview_shell_html/page.js"
CUSTOM_SHORTCUTS = "Telegram/Resources/default_shortcuts-custom.json"
EMBEDDED_THEMES = SOURCES + "/window/themes/window_themes_embedded.cpp"
EXPORT_HTML = SOURCES + "/export/output/export_output_html.cpp"
INTRO_QR = SOURCES + "/intro/intro_qr.cpp"
CONNECTION_BOX = SOURCES + "/boxes/connection_box.cpp"
ABOUT_BOX = SOURCES + "/boxes/about_box.cpp"
BANNED_BOX = SOURCES + "/boxes/phone_banned_box.cpp"
MAIN_MENU = SOURCES + "/window/window_main_menu.cpp"
SETTINGS_MAIN = SOURCES + "/settings/sections/settings_main.cpp"
DEEP_LINKS_SETTINGS = SOURCES + "/core/deep_links/deep_links_settings.cpp"
LOCAL_URL_HANDLERS = SOURCES + "/core/local_url_handlers.cpp"
DATA_PEER = SOURCES + "/data/data_peer.cpp"
SETTINGS_INTRO = SOURCES + "/settings/settings_intro.cpp"
# The other themes of Settings > Chat Settings (Day, Night) and the bases of
# chat themes: Pluma's palettes and people's colours; the stylesheet of the
# HTML export: people's colours.
DAY_BLUE_THEME = "Telegram/Resources/day-blue.tdesktop-theme"
NIGHT_GREEN_THEME = "Telegram/Resources/night-green.tdesktop-theme"
DAY_BASE_THEME = "Telegram/Resources/day-custom-base.tdesktop-theme"
NIGHT_BASE_THEME = "Telegram/Resources/night-custom-base.tdesktop-theme"
EXPORT_CSS = "Telegram/Resources/export_html/css/style.css"
EXPORT_RICH_CSS = "Telegram/Resources/export_rich/css/rich_message.css"
# In the lib_ui and lib_base submodules.
PALETTE = "Telegram/lib_ui/ui/colors.palette"
TEXT_ENTITY = "Telegram/lib_ui/ui/text/text_entity.cpp"
QTHELP_URL = "Telegram/lib_base/base/qthelp_url.cpp"

# Upstream files that brand/tree replaces, rendered from brand/svg by
# brand/render.sh, with the SHA-256 of the pinned upstream's file: the patch
# replaces a file only when it is still upstream's (icons of a release that
# changes them are looked at again).
ASSETS = (
    ("Telegram/Resources/art/icon128.png", "731431e47a5bc91c697d25c3a54fe7ba004752f5b66e0f282c47588ff7a314e6"),
    ("Telegram/Resources/art/icon128@2x.png", "a6e26ac151cea4bf7642ce5ffcfed1dfec938a0c2db2ce26626adb4b14880b9c"),
    ("Telegram/Resources/art/icon16.png", "ea1f36152b143cc2664daef5026656d55be2230ed42d43628e17ef7d2fff718c"),
    ("Telegram/Resources/art/icon16@2x.png", "beecd061f6df3a63a8165bcac0b4acc322f5d096f1439c06e812225cfa3e23ae"),
    ("Telegram/Resources/art/icon256.ico", "6d27da5cf7669e32dc2cf09e331befe8e39045f75f95e0cbfe02c16e675d81bb"),
    ("Telegram/Resources/art/icon256.png", "3fb1400c7dc9bbc3b5cb3ffedcbf4a9b09c53e28b57a7ff33a8a6b9048864090"),
    ("Telegram/Resources/art/icon256@2x.png", "c395c36446e752513c3bba8a31da3a0bfd130440be2b71e6c3fa5ea05ffbd7ce"),
    ("Telegram/Resources/art/icon32.png", "9e4180c78c895783b4559c5e1a7868a2c9aa30a29969fe5dbe9a4ce4cf5cde6c"),
    ("Telegram/Resources/art/icon32@2x.png", "a67e2b8375e8ef28655f8772a85013ce637124971c0307d9d04497233cac400a"),
    ("Telegram/Resources/art/icon48.png", "041b78681a35f07c3c929662fc66b6592c88588dc7297a5394ef7f923f2118e2"),
    ("Telegram/Resources/art/icon48@2x.png", "2f7c026037ddfe12ecd3567f296aa6cbfb98a3c7f278798a9eca5f434f2893f7"),
    ("Telegram/Resources/art/icon512.png", "e297771c75bd2f81d637a3234f83568be62092f67d16946be23895fa92fa7119"),
    ("Telegram/Resources/art/icon512@2x.png", "286fbd6f210511daf5e7d26b62784d5d6abe575d72863b45c409f4e57b93db5d"),
    ("Telegram/Resources/art/icon64.png", "554dff9f55697d4e8ec69e9aa53678aa5dae3e91aa13adc3b115526d8d51dfc9"),
    ("Telegram/Resources/art/icon64@2x.png", "3072dec3872444fc3c1b8d7900205d3867e2fa312bb7084ac4f820a1ca518b78"),
    ("Telegram/Resources/art/icon_round512@2x.png", "fe5ef7cc2d6de70c63db265c849af6f912b1c0792eae9e12bec627b4f8366234"),
    ("Telegram/Resources/art/logo_256.png", "3fb1400c7dc9bbc3b5cb3ffedcbf4a9b09c53e28b57a7ff33a8a6b9048864090"),
    ("Telegram/Resources/art/logo_256_no_margin.png", "44af9a76a532559ef8cb450b48096713be819103ab79a19d7e4abb9b32ff4cb7"),
    ("Telegram/Resources/icons/chat/unsupported_plane.svg", "5042921c0547a54ba11f3d6c9fd46a55938f548982afab9920d9746cc5babcbc"),
    ("Telegram/Resources/icons/intro_plane_inner.png", "4a7592dd9a7436cc0f5cb9f1f5676e69d3d1f97831f521204ba2f1675b7c33ea"),
    ("Telegram/Resources/icons/intro_plane_inner@2x.png", "25b9ad6b0176fbb787aa63947229e4d7bfb2b3de54be402cc50936a8a953da3f"),
    ("Telegram/Resources/icons/intro_plane_inner@3x.png", "6b4af679260bdf4585b825342f7cbc62ea61794c21ee5caa3b55cf59283ba5e4"),
    ("Telegram/Resources/icons/intro_plane_outer.png", "0119d5f36727e4634126dd15548398d37dbc11a03c12abb2798d8796fc5f49bd"),
    ("Telegram/Resources/icons/intro_plane_outer@2x.png", "9fd5188991564ae806b3ff4daa1412e0dab1e538c1d4b6127a9b88dfac0b5cc7"),
    ("Telegram/Resources/icons/intro_plane_outer@3x.png", "c596bbdda0e38786863d13579f3e995d2b541ddebb8c732caeeb4997616ac3e7"),
    ("Telegram/Resources/icons/intro_plane_top.png", "b2debf476ba94567633411b3786c30e3e4a2ea234f913756bd2ea04537fe2ab7"),
    ("Telegram/Resources/icons/intro_plane_top@2x.png", "ffe198e9f246c686782e4edfa242c0c7522f6b451ccddd76752bd3f5bce4e4f3"),
    ("Telegram/Resources/icons/intro_plane_top@3x.png", "a51803e3a345802577e0ad9e1d50560abfe347fcadc798415c109298151d2285"),
    ("Telegram/Resources/icons/intro_plane_trace.png", "e27a03292893b813ba89175f4667020280dc9bf980007a8a3216b071b23318f3"),
    ("Telegram/Resources/icons/intro_plane_trace@2x.png", "bfd4f363c9142f91b9bcc2186420a5d539581ab8557c88dc6adca4b52da9c15c"),
    ("Telegram/Resources/icons/intro_plane_trace@3x.png", "dcb075d5ac7a8b84113307cca7351b3aa21f517ea32b70db67dea73ee3bcdfb8"),
    ("Telegram/Resources/icons/intro_qr_plane.png", "7a3f2aadcb125f33757729cf707afc987a4ca1b8f288b2b49dec86a34402238d"),
    ("Telegram/Resources/icons/intro_qr_plane@2x.png", "482b4caa7daa25fa31bd3dd56b853df4506e4cfd241cb24a518344c7a5474ab5"),
    ("Telegram/Resources/icons/intro_qr_plane@3x.png", "1f4a91ceda3f74a9b544c810c54383c7d2ee7fc6056b04f19a71e5f24c21b267"),
    ("Telegram/Resources/icons/mac_tray_icon.png", "fdd45401382301b3495398a7e40919e5717c2b7239240a843d01ef15ebc54a1c"),
    ("Telegram/Resources/icons/mac_tray_icon@2x.png", "ccadde7f1b72e1aec15dc1054be5f36191357df847f883bc0f7d54b439f3b369"),
    ("Telegram/Resources/icons/mac_tray_icon@3x.png", "334731eed269374c2c3cb5836aa70a932fbf2697715bd2574ba4b2c5b4291eb5"),
    ("Telegram/Resources/icons/plane_white.svg", "03c4d53763861ff93e08314a3f5bf710059cb89aadfffc44c6be24dba29e57cb"),
    ("Telegram/Resources/icons/tray_monochrome.svg", "a93380f2c7e6aae4d5fde8940020bd966e97ad8c4880f45c016edfef3f5193e1"),
    ("Telegram/Resources/icons/tray_monochrome_attention.svg", "2b67ee19839dbbb9f57f2d7433fd6dc1059634d6d081c5e4c422c14f53fcfcc7"),
    ("Telegram/Resources/icons/tray_monochrome_mute.svg", "efa1439bd60b58db7b755f5d21be854ea686a0e1e2f1aa6e43bf35c083ee72fc"),
    ("Telegram/Telegram/Images.xcassets/Icon.appiconset/icon128.png", "440c9bda08c610968689793f91e8c9ddb6f68cbe036ec1c565652e4a490c31ee"),
    ("Telegram/Telegram/Images.xcassets/Icon.appiconset/icon128@2x.png", "2224aff4b266bbe8537a3665976755532fbed0f0a1b9c3c5b69ce685a14d81e9"),
    ("Telegram/Telegram/Images.xcassets/Icon.appiconset/icon16.png", "0c0865970588581338734e89ae3a34a93926f4f75117d72e903748528e3dc0cc"),
    ("Telegram/Telegram/Images.xcassets/Icon.appiconset/icon16@2x.png", "507d7c6066057ffce3539d6cf36eef4ec187187b4306d66586b4451e144ab6a4"),
    ("Telegram/Telegram/Images.xcassets/Icon.appiconset/icon256.png", "b82ae7291bd5fe75257ba7b10f04eb720aa1bd07a233a3e9f4998db6e4b2d3b0"),
    ("Telegram/Telegram/Images.xcassets/Icon.appiconset/icon256@2x.png", "560712f2fd027401853644906d4bd403ff702446a77c48650cca47cbd22fb1e4"),
    ("Telegram/Telegram/Images.xcassets/Icon.appiconset/icon32.png", "2f09885d2a44487631b73aad913060aa9c19da2f2cce289060f9c2b0fea01ca5"),
    ("Telegram/Telegram/Images.xcassets/Icon.appiconset/icon32@2x.png", "b66147a5f0b64ce49df92b26f7e833bd732f6cb42f2d65259ed55e18b6b37327"),
    ("Telegram/Telegram/Images.xcassets/Icon.appiconset/icon512.png", "d5f261f0e500cb9c553e515a59e7c802c6ad1c13d8a29dd306f65cbd7892a546"),
    ("Telegram/Telegram/Images.xcassets/Icon.appiconset/icon512@2x.png", "23cd0fb47b2a26eef1abf69e760dfb5deb02b1a60ce60f05c5f9d8c65f2f7b36"),
    ("Telegram/Telegram/Images.xcassets/Icon.iconset/icon_128x128.png", "440c9bda08c610968689793f91e8c9ddb6f68cbe036ec1c565652e4a490c31ee"),
    ("Telegram/Telegram/Images.xcassets/Icon.iconset/icon_128x128@2x.png", "2224aff4b266bbe8537a3665976755532fbed0f0a1b9c3c5b69ce685a14d81e9"),
    ("Telegram/Telegram/Images.xcassets/Icon.iconset/icon_16x16.png", "0c0865970588581338734e89ae3a34a93926f4f75117d72e903748528e3dc0cc"),
    ("Telegram/Telegram/Images.xcassets/Icon.iconset/icon_16x16@2x.png", "507d7c6066057ffce3539d6cf36eef4ec187187b4306d66586b4451e144ab6a4"),
    ("Telegram/Telegram/Images.xcassets/Icon.iconset/icon_256x256.png", "b82ae7291bd5fe75257ba7b10f04eb720aa1bd07a233a3e9f4998db6e4b2d3b0"),
    ("Telegram/Telegram/Images.xcassets/Icon.iconset/icon_256x256@2x.png", "560712f2fd027401853644906d4bd403ff702446a77c48650cca47cbd22fb1e4"),
    ("Telegram/Telegram/Images.xcassets/Icon.iconset/icon_32x32.png", "2f09885d2a44487631b73aad913060aa9c19da2f2cce289060f9c2b0fea01ca5"),
    ("Telegram/Telegram/Images.xcassets/Icon.iconset/icon_32x32@2x.png", "b66147a5f0b64ce49df92b26f7e833bd732f6cb42f2d65259ed55e18b6b37327"),
    ("Telegram/Telegram/Images.xcassets/Icon.iconset/icon_512x512.png", "d5f261f0e500cb9c553e515a59e7c802c6ad1c13d8a29dd306f65cbd7892a546"),
    ("Telegram/Telegram/Images.xcassets/Icon.iconset/icon_512x512@2x.png", "23cd0fb47b2a26eef1abf69e760dfb5deb02b1a60ce60f05c5f9d8c65f2f7b36"),
)

# The start of the outline of Telegram's paper plane, in any icon of the
# release: a new file that draws it stops the patch, and goes to ASSETS.
ICONS = "Telegram/Resources/icons"
TELEGRAM_PLANE = "M226.328419,494.722069"

# The classes whose network requests go to Google, Mozilla and Firebase for
# Telegram's backup addresses and time: they may be constructed nowhere.
FALLBACK_CLASSES = {
    "SpecialConfigRequest": SOURCES + "/mtproto/special_config_request.",
    "DomainResolver": SOURCES + "/mtproto/details/mtproto_domain_resolver.",
}

# Written by the patch: what it did, for the build scripts and a reader.
MARKER = "pluma-patch.txt"

# Everything the patch reads, edits or checks: the check job fetches only
# these (ci/fetch-upstream.sh sparse). verify() scans all the sources.
UPSTREAM_PATHS = (".gitmodules", SOURCES, CMAKE_APP, CMAKE_OPTIONS, PLIST, ENTITLEMENTS, HELPER_ENTITLEMENTS,
                  HELPER_CMAKE, WIN_RC, DESKTOP_FILE, UPDATE_RESOURCES, QT_VERSION_PY, PREPARE, DOCKER_ENV, BUILDING_WIN, LINUX_WORKFLOW,
                  LANG, NIGHT_THEME, DAY_BLUE_THEME, NIGHT_GREEN_THEME, DAY_BASE_THEME, NIGHT_BASE_THEME, EXPORT_CSS,
                  EXPORT_RICH_CSS, SHELL_PAGE, CUSTOM_SHORTCUTS, "Telegram/Resources/picker_html",
                  "Telegram/Resources/qrc/telegram/picker.qrc", "Telegram/cmake/td_ui.cmake") + tuple(path for path, _ in ASSETS)
# The same for files of submodules: (submodule, path inside it).
SUBMODULE_PATHS = (("cmake", "variables.cmake"), ("Telegram/lib_ui", "ui/colors.palette"),
                   ("Telegram/lib_ui", "ui/text/text_entity.cpp"), ("Telegram/lib_base", "base/qthelp_url.cpp"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/v2/InstanceV2Impl.cpp"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/v2/CustomParameters.h"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/VideoCaptureInterfaceImpl.cpp"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/VideoCaptureInterfaceImpl.h"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/desktop_capturer/DesktopCaptureSource.h"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/desktop_capturer/DesktopCaptureSourceHelper.cpp"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/desktop_capturer/DesktopCaptureSourceHelper.h"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/platform/tdesktop/VideoCapturerInterfaceImpl.cpp"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/platform/darwin/DesktopSharingCapturer.mm"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/group/GroupInstanceCustomImpl.cpp"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/group/GroupInstanceCustomImpl.h"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/group/GroupInstanceImpl.h"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/group/GroupInstanceReferenceImpl.cpp"),
                   ("Telegram/ThirdParty/tgcalls", "tgcalls/group/GroupInstanceReferenceImpl.h"))

SOURCE_SUFFIXES = (".cpp", ".h", ".mm", ".m", ".c", ".cc", ".hpp")
# What the scans of verify() leave out: upstream's own test harness and unit
# tests, compiled out of a Release build (TDESKTOP_RELEASE_TEST_HARNESS is
# off, test/test_agent.cpp), with sample links and names of their own.
TEST_SOURCES = (SOURCES + "/test/", SOURCES + "/gram/tests/", SOURCES + "/tests/")


class PatchError(Exception):
    pass


# --- RSA key -----------------------------------------------------------------


def _der_read(data, pos, tag):
    if pos >= len(data) or data[pos] != tag:
        raise PatchError(f"RSA key: unexpected DER at {pos}, expected tag {tag:#x}")
    pos += 1
    length = data[pos]
    pos += 1
    if length & 0x80:
        n = length & 0x7F
        length = int.from_bytes(data[pos:pos + n], "big")
        pos += n
    return data[pos:pos + length], pos + length


def parse_pkcs1_der(der):
    """Returns (n, e) as big-endian bytes without leading zeros."""
    seq, end = _der_read(der, 0, 0x30)
    if end != len(der):
        raise PatchError("RSA key: trailing data after the key")
    n, pos = _der_read(seq, 0, 0x02)
    e, pos = _der_read(seq, pos, 0x02)
    if pos != len(seq):
        raise PatchError("RSA key: unexpected fields in the key")
    return n.lstrip(b"\0"), e.lstrip(b"\0")


def parse_pkcs1_public_key(pem):
    lines = [l.strip() for l in pem.strip().splitlines()]
    if not lines or lines[0] != "-----BEGIN RSA PUBLIC KEY-----" or lines[-1] != "-----END RSA PUBLIC KEY-----":
        raise PatchError("RSA key: expected a PKCS#1 PEM (BEGIN RSA PUBLIC KEY)")
    try:
        der = base64.b64decode("".join(lines[1:-1]), validate=True)
    except ValueError:
        raise PatchError("RSA key: the PEM body is not base64")
    return parse_pkcs1_der(der)


def _tl_bytes(b):
    if len(b) < 254:
        out = bytes([len(b)]) + b
    else:
        out = b"\xfe" + len(b).to_bytes(3, "little") + b
    return out + b"\0" * (-len(out) % 4)


def key_fingerprint(n, e):
    """MTProto fingerprint, as MTP::details::RSAPublicKey computes it: the
    low 64 bits of SHA1 over the TL-serialized modulus and exponent."""
    digest = hashlib.sha1(_tl_bytes(n) + _tl_bytes(e)).digest()
    return int.from_bytes(digest[-8:], "little")


def _der_len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def canonical_pem(n, e):
    def der_int(b):
        if b[0] & 0x80:
            b = b"\0" + b
        return b"\x02" + _der_len(len(b)) + b

    body = der_int(n) + der_int(e)
    der = b"\x30" + _der_len(len(body)) + body
    b64 = base64.b64encode(der).decode()
    lines = [b64[i:i + 64] for i in range(0, len(b64), 64)]
    return ["-----BEGIN RSA PUBLIC KEY-----", *lines, "-----END RSA PUBLIC KEY-----"]


def cpp_key(pem):
    """The PEM lines in tdesktop's layout of a key in a string literal: every
    line but the last ends with \\n and a line continuation."""
    return "".join(f"{l}\\n\\\n" for l in pem[:-1]) + pem[-1]


# --- edits -------------------------------------------------------------------


class Tree:
    """Files of the checkout, read and written as bytes: an edit must match
    the upstream exactly, line endings included."""

    def __init__(self, root):
        self.root = pathlib.Path(root)
        if not (self.root / VERSION_H).is_file() or not (self.root / CMAKE_APP).is_file():
            raise PatchError(f"{root}: not a telegramdesktop/tdesktop checkout")

    def read(self, rel):
        return self.read_bytes(rel).decode("utf-8")

    def read_bytes(self, rel):
        try:
            return (self.root / rel).read_bytes()
        except FileNotFoundError:
            raise PatchError(f"{rel}: missing; upstream moved it, or the checkout lacks it")

    def scan(self, rel):
        """A file to search, whatever its encoding."""
        return (self.root / rel).read_bytes().decode("utf-8", errors="replace")

    def write(self, rel, text):
        self.write_bytes(rel, text.encode("utf-8"))

    def write_bytes(self, rel, data):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def lf_only(self, rel):
        if "\r\n" in self.read(rel):
            raise PatchError(f"{rel}: CRLF line endings; check out with core.autocrlf=false, core.eol=lf "
                             "(ci/fetch-upstream.sh)")

    def expect(self, rel, s, count=1):
        found = self.read(rel).count(s)
        if found != count:
            raise PatchError(f"{rel}: {found} occurrences of {s!r}, expected {count}; upstream changed it")

    def expect_some(self, rel, s):
        if s not in self.read(rel):
            raise PatchError(f"{rel}: no {s!r}; upstream changed it")

    def replace(self, rel, old, new, count=1):
        text = self.read(rel)
        found = text.count(old)
        if found != count:
            raise PatchError(f"{rel}: {found} occurrences of {old!r}, expected {count}")
        self.write(rel, text.replace(old, new))

    def sub(self, rel, pattern, repl, count=1):
        text = self.read(rel)
        out, found = re.subn(pattern, lambda _: repl, text)
        if found != count:
            raise PatchError(f"{rel}: {found} matches of /{pattern}/, expected {count}")
        self.write(rel, out)

    def _span(self, rel, head, tail, must_contain):
        text = self.read(rel)
        if text.count(head) != 1:
            raise PatchError(f"{rel}: {text.count(head)} occurrences of {head!r}, expected 1")
        start = text.index(head)
        end = text.find(tail, start + len(head))
        if end < 0:
            raise PatchError(f"{rel}: no {tail!r} after {head!r}")
        for s in must_contain:
            if s not in text[start:end + len(tail)]:
                raise PatchError(f"{rel}: the replaced block has no {s!r}; upstream changed it")
        return text, start, end

    def replace_body(self, rel, head, tail, body, must_contain=()):
        """Replaces what lies between head and the first tail after it."""
        text, start, end = self._span(rel, head, tail, must_contain)
        self.write(rel, text[:start + len(head)] + body + text[end:])

    def replace_block(self, rel, head, tail, block, must_contain=()):
        """Replaces head, the first tail after it and what lies between."""
        text, start, end = self._span(rel, head, tail, must_contain)
        self.write(rel, text[:start] + block + text[end + len(tail):])

    def sources(self):
        base = self.root / SOURCES
        if not base.is_dir():
            raise PatchError(f"{SOURCES}: missing; not a full checkout of the sources")
        for p in sorted(base.rglob("*")):
            if p.suffix in SOURCE_SUFFIXES and p.is_file():
                rel = p.relative_to(self.root).as_posix()
                if not rel.startswith(TEST_SOURCES):
                    yield rel


# --- configuration -----------------------------------------------------------


def load_env(path):
    out = {}
    for n, line in enumerate(pathlib.Path(path).read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep:
            raise PatchError(f"{path}:{n}: expected KEY=VALUE")
        out[key.strip()] = value.strip()
    return out


class Config:
    def __init__(self, upstream, app, server_ipv4, server_port, server_ipv6, rsa_pem, update_keys, build=0,
                 dev_cdn_http="", edge_ws_urls=""):
        def need(env, key):
            if not env.get(key):
                raise PatchError(f"{key} is not set")
            return env[key]

        def guid(key):
            try:
                value = str(uuid.UUID(need(app, key))).upper()
            except ValueError:
                raise PatchError(f"{key} is not a GUID")
            if value in TELEGRAM_GUIDS:
                raise PatchError(f"{key} is Telegram Desktop's GUID")
            return value

        self.layer = int(need(upstream, "UPSTREAM_LAYER"))
        self.version = need(upstream, "UPSTREAM_VERSION")
        self.qt = need(upstream, "QT_VERSION")
        self.windows_sdk = need(upstream, "WINDOWS_SDK")
        self.msvc_toolset = need(upstream, "MSVC_TOOLSET")
        self.ccache = need(upstream, "CCACHE_VERSION")

        self.app_name = need(app, "PLUMA_APP_NAME")
        if not re.fullmatch(r"[A-Z][A-Za-z0-9]{1,31}", self.app_name) or "telegram" in self.app_name.lower():
            raise PatchError(f"PLUMA_APP_NAME {self.app_name!r}: a name of Pluma's own, a capital letter "
                             "first, then letters and digits (it names the data folder and the shortcuts)")
        # The data folder: the app's name, or a name of its own for a
        # development build (config/dev/server.env), so that a build for the
        # development server never reads the data, the server's address
        # among them, of a build for the real one, or the other way round.
        self.data_name = app.get("PLUMA_DATA_NAME") or self.app_name
        if not re.fullmatch(r"[A-Z][A-Za-z0-9]{1,31}", self.data_name) or "telegram" in self.data_name.lower():
            raise PatchError(f"PLUMA_DATA_NAME {self.data_name!r}: a capital letter first, then letters and digits")
        self.app_id = need(app, "PLUMA_APP_ID")
        if (not re.fullmatch(r"[a-z][a-z0-9-]*(\.[a-z][a-z0-9-]*)+", self.app_id)
                or self.app_id.startswith(("org.telegram.", "com.tdesktop."))):
            raise PatchError(f"PLUMA_APP_ID {self.app_id!r} is not a reverse-DNS ID of Pluma's own")
        self.aumid = need(app, "PLUMA_WINDOWS_APP_USER_MODEL_ID")
        if (not re.fullmatch(r"[A-Za-z0-9]+(\.[A-Za-z0-9]+){1,3}", self.aumid) or len(self.aumid) > 128
                or self.aumid.lower().startswith("telegram.")):
            raise PatchError(f"PLUMA_WINDOWS_APP_USER_MODEL_ID {self.aumid!r}: Company.Product of Pluma's own")
        self.app_guid = guid("PLUMA_WINDOWS_APP_GUID")
        self.instance_guid = guid("PLUMA_INSTANCE_GUID")
        self.toast_clsid = guid("PLUMA_TOAST_ACTIVATOR_CLSID")
        if len({self.app_guid, self.instance_guid, self.toast_clsid}) != 3:
            raise PatchError("the Windows GUIDs of config/app.env must differ from each other")
        self.api_id = int(need(app, "PLUMA_API_ID"))
        if self.api_id <= 0:
            raise PatchError("PLUMA_API_ID must be positive")
        self.api_hash = need(app, "PLUMA_API_HASH")
        if not re.fullmatch(r"[0-9a-f]{32}", self.api_hash):
            raise PatchError("PLUMA_API_HASH must be 32 lowercase hex digits")

        # Updates (task 054): the prefix the updater asks before the first
        # config, the site behind it, Pluma's root key and manifest, the
        # build number.
        self.update_prefix = need(app, "PLUMA_UPDATE_PREFIX")
        m = re.fullmatch(r"(https://[a-z0-9.-]+)(/[A-Za-z0-9/_-]*[A-Za-z0-9_-])", self.update_prefix)
        if not m or "telegram" in self.update_prefix:
            raise PatchError(f"PLUMA_UPDATE_PREFIX {self.update_prefix!r}: an https:// address of Pluma's, without / at the end")
        self.site = m.group(1)
        self.update_root, self.update_manifest, self.update_manifest_sig = update_keys
        check_update_keys(self.update_root, self.update_manifest, self.update_manifest_sig)
        if not isinstance(build, int) or not 0 <= build < 100000:
            raise PatchError(f"build number {build!r}: 0 to 99999")
        self.build = build
        major, minor, patch_ = (int(x) for x in self.version.split("."))
        self.upstream_app_version = major * 1000000 + minor * 1000 + patch_
        # The release as Pluma shows it (ci/publish.sh).
        self.release_version = f"{self.version}.{build:05d}"

        try:
            self.ipv4 = str(ipaddress.IPv4Address(server_ipv4))
        except ValueError:
            raise PatchError(f"server IPv4 {server_ipv4!r} is not an IPv4 address (the built-in "
                             "datacenter takes an address, not a name)")
        self.ipv6 = None
        if server_ipv6:
            try:
                # tdesktop writes its built-in IPv6 addresses out in full.
                self.ipv6 = ipaddress.IPv6Address(server_ipv6).exploded
            except ValueError:
                raise PatchError(f"server IPv6 {server_ipv6!r} is not an IPv6 address")
        for a in filter(None, (self.ipv4, self.ipv6)):
            if any(ipaddress.ip_address(a) in net for net in TELEGRAM_NETWORKS):
                raise PatchError(f"server address {a} is Telegram's")
        try:
            self.port = int(server_port)
        except ValueError:
            self.port = 0
        if not 0 < self.port < 65536:
            raise PatchError(f"server port {server_port!r} is not a port")

        self.n, self.e = parse_pkcs1_public_key(rsa_pem)
        if len(self.n) * 8 != 2048 or int.from_bytes(self.e, "big") != 65537:
            raise PatchError(f"RSA key: {len(self.n) * 8} bits, exponent {int.from_bytes(self.e, 'big')}; "
                             "the clients expect 2048 bits and 65537")
        self.rsa_pem = canonical_pem(self.n, self.e)
        self.fingerprint = key_fingerprint(self.n, self.e)
        if self.fingerprint in TELEGRAM_FINGERPRINTS:
            raise PatchError("RSA key: this is Telegram's key")

        # A development build (ci/configure.sh dev) also takes the HTTPS CDN
        # in plain HTTP from its server (task 107); a build for the real
        # server never does.
        self.dev_cdn_http = None
        if dev_cdn_http:
            try:
                self.dev_cdn_http = str(ipaddress.ip_address(dev_cdn_http))
            except ValueError:
                raise PatchError(f"development HTTP host {dev_cdn_http!r} is not an IP address")

        # The edges through a CDN (task 109), in the order the app tries
        # them; none without PLUMA_EDGE_WS_URLS.
        self.edge_urls = parse_edge_urls(edge_ws_urls)


# --- updates -----------------------------------------------------------------
# Task 054, ADR 0035 of the server repository and task 074 (the update system
# v2 of tdesktop 7.2 and later). The updater of tdesktop is on, with Pluma's own
# packages: the app asks <prefix>/current4 of the Pluma server (the prefix comes
# from help.getConfig, and before the first config from the default here),
# downloads the package of its system and checks it as upstream does:
# VerifyUpdate of core/update_verify.cpp reads the "TDUP" envelope and accepts
# it only under Pluma's root key and the manifest that key signed (Ed25519).
# - Pluma's root public key, manifest and its signature (config/update,
#   ci/update-key.sh) take the place of Telegram's in Telegram/Resources/update:
#   Telegram's keys verify nothing any more.
# - The default prefix (localstorage.cpp 558) is the Pluma server's, not
#   td.telegram.org.
# - No check over MTProto (update_checker.cpp 1768-1772): it reads Telegram's
#   channel tdhbcfeed, which the Pluma server does not have. The empty checker
#   fails at once; LookupCanaryPrivateSession, used only there, stays for it.
# - The packages keep the names of the Pluma server's feed (tx64upd<N>,
#   tmacupd<N>, tlinuxupd<N>): the releases service and every installed app know
#   them, and only FindUpdateFile (update_checker.cpp 351-357) knows upstream's
#   td-update-<os>-<arch>-<N>.
# - The macOS package is one universal app, as before: it is built for mac, and
#   armac takes it too (update_verify.cpp, TargetFromPlatformKey).
# - The Windows package is raw LZMA from liblzma (ci/pack_update.py), which ends
#   with an end marker the SDK's LzmaUncompress leaves unread: the payload is
#   authenticated before this, and the check of the bytes read goes
#   (update_unpack.cpp 155-163).
# - The macOS package and the Updater name the bundle Pluma.app
#   (update_checker.cpp 2129, updater_osx.m 11), the name ci/package.sh
#   gives it; the binary inside keeps upstream's name.
# - The Windows Updater writes the uninstall entry of an installed app under
#   Telegram's GUID with Telegram's names (updater_win.cpp 431-440): next to
#   an installed Telegram Desktop it would rewrite that entry. It gets
#   Pluma's GUID, name and site; Pluma has no installer, so the entry is not
#   there. Its fallback folder (646) is Pluma's data folder.
# - The updater compares Pluma's build number, PlumaBuild of version.h (the
#   run number of CI), where upstream compares AppVersion: the version of a
#   package in /current4 (update_checker.cpp 883), the running version of
#   VerifyUpdate (RunningUpdateVersion, update_channel.h) and the downloaded
#   update (update_checker.cpp 2116). AppVersion stays upstream's: tdesktop
#   keys its local data (streamAppVersion gates of the serializers) and its
#   settings migrations by it, and a Pluma version above a later upstream's
#   would make the next upstream misread them. The release is 7.5.0.NNNNN, the
#   package's version is <N> << 32, its inner version <N>.
# - The updater asks the feed every hour or so, where upstream waits 8 to 16
#   hours (config.h 27-28, read by Updater::start, update_checker.cpp
#   1726-1739): a release on the site reaches the apps within about an hour
#   (the owner's decision of 2026-11-13). The wait is 50 minutes and a
#   random part of up to 20, so that the apps do not ask all at once; an app
#   whose last check is older than that asks at its next start.
UPDATE_CHECKER = SOURCES + "/core/update_checker.cpp"
UPDATE_CHANNEL = SOURCES + "/core/update_channel.h"
UPDATE_VERIFY = SOURCES + "/core/update_verify.cpp"
UPDATE_UNPACK = SOURCES + "/core/update_unpack.cpp"
LOCAL_STORAGE = SOURCES + "/storage/localstorage.cpp"
UPDATER_OSX = SOURCES + "/_other/updater_osx.m"
UPDATER_WIN = SOURCES + "/_other/updater_win.cpp"
TELEGRAM_APP_GUID = "53F49750-6209-4FBF-9CA8-7A333C87D1ED"
# Telegram's files of Telegram/Resources/update, with the SHA-256 of the
# pinned upstream's: the patch replaces them only while they are upstream's.
UPDATE_RESOURCE_FILES = (
    (UPDATE_ROOT, "root-public.pem", "fc60e0100b44343a13220467544abfff3659b93176fd65d9b9c26557898fe600"),
    (UPDATE_MANIFEST, "manifest.min.json", "5153035ed1e4f9a5cb288c241cd52a1c700510a41e39ade614cf815bbf784cf2"),
    (UPDATE_MANIFEST_SIG, "manifest.sig", "e158bf81e5cadd52e098753a41274ede5d661378a4b2519b8d39b0dfcd82bb0f"),
)
# Telegram's root and manifest keys of the pinned upstream, as the manifest
# writes them (base64url): none may sign for Pluma.
TELEGRAM_UPDATE_KEYS = (
    "RgB8IFZWA08OzifsbPQ3SRdGbON2ecPVsMm1Qo7QNR0",
    "C8sDZ7G_3-v5DPKBjqcU6hCNFJjC1z8ggFcCyoVLtC0",
    "STnSOvgTXqkfM-TelsKMG6UVPHIuoB23vf5ckVKu-JU",
    "Nn5D71VdtoaXuCAdLBixdeMbLpy8ApzZMfp8iMtqE9Q",
    "gsX8hFpkokAvvHqFhZ65D2cv0zLfDVpS60961hho6PM",
)
UPDATES_MTP_OLD = """\
		startImplementation(
			&_mtpImplementation,
			std::make_unique<MtpChecker>(
				LookupCanaryPrivateSession(_session),
				_testing));
"""
UPDATES_MTP_NEW = """\
		// pluma: no check over MTProto, which reads Telegram's channel
		// tdhbcfeed: an empty checker fails at once, and the HTTP check's
		// failure and timeout handling stays upstream's.
		startImplementation(&_mtpImplementation, nullptr);
"""
UPDATES_LOOKUP_OLD = "[[nodiscard]] base::weak_ptr<Main::Session> LookupCanaryPrivateSession(\n"
UPDATES_LOOKUP_NEW = "[[maybe_unused]] [[nodiscard]] base::weak_ptr<Main::Session> LookupCanaryPrivateSession(\n"
UPDATE_FILE_OLD = '\t\t\t"^td-update-(win|mac|linux)-(x86|x64|arm)-\\\\d+"\n'
UPDATE_FILE_NEW = ('\t\t\t// pluma: the packages keep the names of the Pluma server\'s feed.\n'
                   '\t\t\t"^(tx64upd|tmacupd|tlinuxupd)\\\\d+$|"\n'
                   '\t\t\t"^td-update-(win|mac|linux)-(x86|x64|arm)-\\\\d+"\n')
UPDATE_TARGET_OLD = '\t} else if (key == "armac") {\n\t\treturn Target{ Os::Mac, Arch::Arm };\n'
UPDATE_TARGET_NEW = ('\t} else if (key == "armac") {\n'
                     '\t\t// pluma: one universal package serves Intel and Apple processors.\n'
                     '\t\treturn Target{ Os::Mac, Arch::X64 };\n')
UPDATE_LZMA_OLD = ("\tif (status != SZ_OK\n"
                   "\t\t|| sourceSize != compressedSize\n"
                   "\t\t|| resultSize != size_t(originalSize)) {\n")
UPDATE_LZMA_NEW = ("\t// pluma: the package was verified before this; the end marker of\n"
                   "\t// ci/pack_update.py's LZMA stays unread.\n"
                   "\tif (status != SZ_OK || resultSize != size_t(originalSize)) {\n")
UPDATE_DELAY_OLD = ("\tUpdateDelayConstPart = 8 * 3600, // 8 hour min time between update check requests\n"
                    "\tUpdateDelayRandPart = 8 * 3600, // 8 hour max - min time between update check requests\n")
UPDATE_DELAY_NEW = ("\tUpdateDelayConstPart = 50 * 60, // pluma: 50 minutes min time between update check requests\n"
                    "\tUpdateDelayRandPart = 20 * 60, // pluma: 20 minutes max - min time between update check requests\n")
UPDATE_RUNNING_OLD = "\t\tquint32(AppVersion),\n\t\tCanaryBuildCounter);\n"
UPDATE_RUNNING_NEW = "\t\tquint32(PlumaBuild), // pluma: Pluma's build number\n\t\tCanaryBuildCounter);\n"
# Where the updater compares versions: upstream's text, Pluma's.
UPDATE_VERSION_EDITS = (
    ("\t\t: uint64(AppVersion);\n",
     "\t\t: uint64(PlumaBuild); // pluma: Pluma's build number\n"),
    ("\t\t} else if (versionNum <= AppVersion) {\n",
     "\t\t} else if (versionNum <= PlumaBuild) { // pluma: Pluma's build number\n"),
)


def read_update_keys(folder):
    """The root public key, the manifest and its signature of a folder
    (config/update, config/dev/update), as bytes."""
    keys = []
    for _, name, _ in UPDATE_RESOURCE_FILES:
        try:
            keys.append((pathlib.Path(folder) / name).read_bytes())
        except OSError as e:
            raise PatchError(f"{folder}/{name}: {e.strerror}; ci/update-key.sh makes it")
    return tuple(keys)


def check_update_keys(root, manifest, signature):
    """The key material is Pluma's and of the form the updater takes
    (ParseVerifiedManifest): the root key signs the manifest, the manifest
    is valid and authorizes the stable channel, the only one Pluma has."""
    try:
        root_key = ed25519.parse_public_pem(root.decode("ascii"))
    except (ValueError, UnicodeDecodeError) as e:
        raise PatchError(f"update root key: {e}")
    if base64.urlsafe_b64encode(root_key).rstrip(b"=").decode() in TELEGRAM_UPDATE_KEYS:
        raise PatchError("update root key: this is Telegram's key")
    if not ed25519.verify(root_key, manifest, signature):
        raise PatchError("update manifest: the root signature does not verify")
    try:
        data = json.loads(manifest)
    except ValueError:
        raise PatchError("update manifest: not JSON")
    if (not isinstance(data, dict) or data.get("format") != 1
            or not isinstance(data.get("manifest_version"), int) or data["manifest_version"] < 1
            or not isinstance(data.get("keys"), list) or not isinstance(data.get("channels"), dict)
            or not isinstance(data.get("revoked"), list)):
        raise PatchError("update manifest: not of the format the updater reads")
    keys = {}
    for key in data["keys"]:
        if not isinstance(key, dict) or key.get("alg") != "Ed25519" or not isinstance(key.get("id"), str) or not key["id"]:
            raise PatchError("update manifest: a key that is not Ed25519, or without an id")
        if key.get("x") in TELEGRAM_UPDATE_KEYS:
            raise PatchError("update manifest: Telegram's key is in it")
        keys[key["id"]] = key
    stable = data["channels"].get("stable")
    if (not isinstance(stable, list) or not stable
            or any(not isinstance(g, list) or not g or any(i not in keys or i in data["revoked"] for i in g) for g in stable)
            or set(data["channels"]) != {"stable"}):
        raise PatchError("update manifest: the channel stable, alone, must name keys of the manifest")


def patch_updates(tree, c):
    tree.replace(LOCAL_STORAGE, '\treturn AutoupdatePrefix("https://td.telegram.org");\n',
                 f'\treturn AutoupdatePrefix("{c.update_prefix}"); // pluma: the Pluma server\n')
    # Pluma's root key and manifest in place of Telegram's.
    for (rel, _, sha256), data in zip(UPDATE_RESOURCE_FILES, (c.update_root, c.update_manifest, c.update_manifest_sig)):
        if hashlib.sha256(tree.read_bytes(rel)).hexdigest() != sha256:
            raise PatchError(f"{rel}: not the pinned upstream's file; upstream changed it")
        tree.write_bytes(rel, data)
    tree.replace(UPDATE_CHECKER, UPDATES_MTP_OLD, UPDATES_MTP_NEW)
    tree.replace(UPDATE_CHECKER, UPDATES_LOOKUP_OLD, UPDATES_LOOKUP_NEW)
    tree.replace(UPDATE_CHECKER, UPDATE_FILE_OLD, UPDATE_FILE_NEW)
    tree.replace(UPDATE_VERIFY, UPDATE_TARGET_OLD, UPDATE_TARGET_NEW)
    tree.replace(UPDATE_UNPACK, UPDATE_LZMA_OLD, UPDATE_LZMA_NEW)
    tree.replace(UPDATE_CHECKER, 'u"tupdates/temp/Telegram.app/Contents/Frameworks/Updater"_q',
                 f'u"tupdates/temp/{c.app_name}.app/Contents/Frameworks/Updater"_q')
    tree.replace(UPDATER_OSX, 'NSString *appName = @"Telegram.app";\n',
                 f'NSString *appName = @"{c.app_name}.app"; // pluma: the bundle of ci/package.sh\n')
    tree.replace(UPDATER_WIN, f"Uninstall\\\\{{{TELEGRAM_APP_GUID}}}_is1",
                 f"Uninstall\\\\{{{c.app_guid}}}_is1")
    tree.replace(UPDATER_WIN, 'wsprintf(nameStr, L"Telegram Desktop");', f'wsprintf(nameStr, L"{c.app_name}");')
    tree.replace(UPDATER_WIN, 'wsprintf(publisherStr, L"Telegram FZ-LLC");', f'wsprintf(publisherStr, L"{c.app_name}");')
    tree.replace(UPDATER_WIN, 'wsprintf(icongroupStr, L"Telegram Desktop");', f'wsprintf(icongroupStr, L"{c.app_name}");')
    tree.replace(UPDATER_WIN, 'const WCHAR *appURL = L"https://desktop.telegram.org";',
                 f'const WCHAR *appURL = L"{c.site}";')
    tree.replace(UPDATER_WIN, 'static const WCHAR *_programName = L"Telegram Desktop"; // folder in APPDATA, if current path is unavailable for writing\n',
                 f'static const WCHAR *_programName = L"{c.data_name}"; // pluma: the data folder in APPDATA, if current path is unavailable for writing\n')
    tree.replace(VERSION_H, f"constexpr auto AppVersion = {c.upstream_app_version};\n",
                 f"constexpr auto AppVersion = {c.upstream_app_version};\n"
                 f"constexpr auto PlumaBuild = {c.build}; // pluma: the build number, which the updater compares\n")
    tree.replace(UPDATE_CHANNEL, UPDATE_RUNNING_OLD, UPDATE_RUNNING_NEW)
    for old, new in UPDATE_VERSION_EDITS:
        tree.replace(UPDATE_CHECKER, old, new)
    tree.replace(CONFIG_H, UPDATE_DELAY_OLD, UPDATE_DELAY_NEW)


def verify_updates(tree, c):
    if f'AutoupdatePrefix("{c.update_prefix}")' not in tree.read(LOCAL_STORAGE) or "td.telegram.org" in tree.read(LOCAL_STORAGE):
        raise PatchError(f"{LOCAL_STORAGE}: the default update prefix is not the Pluma server")
    files = [tree.read_bytes(rel) for rel, _, _ in UPDATE_RESOURCE_FILES]
    if files != [c.update_root, c.update_manifest, c.update_manifest_sig]:
        raise PatchError(f"{UPDATE_RESOURCES}: the update keys are not Pluma's")
    check_update_keys(*files)
    checker = tree.read(UPDATE_CHECKER)
    if "std::make_unique<MtpChecker>" in checker or "Telegram.app" in checker:
        raise PatchError(f"{UPDATE_CHECKER}: the check over MTProto or the name Telegram.app is still there")
    if UPDATE_FILE_NEW not in checker:
        raise PatchError(f"{UPDATE_CHECKER}: the names of the Pluma server's packages are not taken")
    if UPDATE_TARGET_NEW not in tree.read(UPDATE_VERIFY):
        raise PatchError(f"{UPDATE_VERIFY}: armac does not take the universal package")
    if UPDATE_LZMA_NEW not in tree.read(UPDATE_UNPACK):
        raise PatchError(f"{UPDATE_UNPACK}: the LZMA of ci/pack_update.py is not taken")
    if '@"Telegram.app"' in tree.read(UPDATER_OSX):
        raise PatchError(f"{UPDATER_OSX}: the Updater still looks for Telegram.app")
    win = tree.read(UPDATER_WIN)
    for trace in (TELEGRAM_APP_GUID, '"Telegram Desktop"', "Telegram FZ-LLC", "desktop.telegram.org"):
        if trace in win:
            raise PatchError(f"{UPDATER_WIN}: Telegram's {trace} is still there")
    version = tree.read(VERSION_H)
    if (f"constexpr auto AppVersion = {c.upstream_app_version};\n" not in version
            or f"constexpr auto PlumaBuild = {c.build};" not in version):
        raise PatchError(f"{VERSION_H}: AppVersion is not upstream's or PlumaBuild is not {c.build}")
    channel = tree.read(UPDATE_CHANNEL)
    if channel.count(UPDATE_RUNNING_NEW) != 1 or "quint32(AppVersion)" in channel:
        raise PatchError(f"{UPDATE_CHANNEL}: the running version is not PlumaBuild")
    for _, new in UPDATE_VERSION_EDITS:
        if checker.count(new) != 1:
            raise PatchError(f"{UPDATE_CHECKER}: the updater does not compare PlumaBuild ({new.strip()})")
    if "startImplementation(&_mtpImplementation, nullptr);" not in checker:
        raise PatchError(f"{UPDATE_CHECKER}: the empty MTProto checker is not there")
    config_h = tree.read(CONFIG_H)
    if config_h.count(UPDATE_DELAY_NEW) != 1 or "8 * 3600" in config_h:
        raise PatchError(f"{CONFIG_H}: the updater does not ask the feed every hour")


# --- the patch ---------------------------------------------------------------

DC_ADDRESSES = ("149.154.175.50", "149.154.167.51", "95.161.76.100", "149.154.175.100", "149.154.167.91",
                "149.154.171.5", "2001:0b28:f23d:f001:0000:0000:0000:000a", "149.154.175.10", "149.154.167.40",
                "149.154.175.117", "2001:0b28:f23d:f003:0000:0000:0000:000e")

CMAKE_OPTIONS_OLD = """\
if (DESKTOP_APP_DISABLE_AUTOUPDATE)
    target_compile_definitions(Telegram PRIVATE TDESKTOP_DISABLE_AUTOUPDATE)
endif()

if (DESKTOP_APP_DISABLE_CRASH_REPORTS)
    target_compile_definitions(Telegram PRIVATE TDESKTOP_DISABLE_CRASH_REPORTS)
endif()
"""

CMAKE_OPTIONS_NEW = """\
# pluma: no crash reports to Telegram, whatever the options say. The updater
# is on: it takes Pluma's own packages from the Pluma server, signed with
# Pluma's key (task 054). The build passes the crash reports option (ci/);
# without it, or with the updater turned off, it stops here.
if (NOT DESKTOP_APP_DISABLE_CRASH_REPORTS OR DESKTOP_APP_DISABLE_AUTOUPDATE)
    message(FATAL_ERROR "Pluma: configure with -D DESKTOP_APP_DISABLE_CRASH_REPORTS=ON and without DESKTOP_APP_DISABLE_AUTOUPDATE")
endif()
target_compile_definitions(Telegram PRIVATE TDESKTOP_DISABLE_CRASH_REPORTS)
"""
CMAKE_DEFINITIONS = "target_compile_definitions(Telegram PRIVATE TDESKTOP_DISABLE_CRASH_REPORTS)\n"

# The files the patch edits; it refuses CRLF in any of them.
EDITED = (DC_OPTIONS, INSTANCE_H, INSTANCE, CONFIG_LOADER, SPECIAL_CONFIG, PROXY_DATA, APPLICATION, LAUNCHER,
          LINUX, WIN_APP_ID, WIN_TOAST, WIN_SPECIFIC, WIN_RC, VERSION_H, CONFIG_H, CMAKE_APP, CMAKE_OPTIONS, HELPER_CMAKE,
          PLIST, DESKTOP_FILE, PREPARE, BIRTHDAY_CONTACTS, HISTORY_WIDGET, PROFILE_ACTIONS,
          MAIN_SESSION_H, MAIN_SESSION, SECTION_WIDGET, VIEW_ELEMENT, REACTIONS_SELECTOR,
          SEARCH_TAGS, UPDATE_CHECKER, UPDATE_CHANNEL, UPDATE_VERIFY, UPDATE_UNPACK, LOCAL_STORAGE, UPDATER_OSX, UPDATER_WIN,
          MAC_SPECIFIC_P)


# Backports of upstream fixes to the build scripts, each as (file, the
# pinned upstream's text, the fixed text), byte for byte as upstream wrote
# them. Once upstream.env pins a release that has a fix, its edit no longer
# matches and the patch stops: the backport goes then. None at the pinned
# release.
BACKPORTS = ()


# Pluma's own edits of the build scripts, as (file, the pinned upstream's
# text, the edited text).
BUILD_EDITS = (
    # macOS: the Release client links the release variants of the libraries
    # alone (cmake_helpers picks them by $<CONFIG>). The libraries took 20 GB
    # after trimming, 4.8 GB in the cache, above all the debug builds of Qt
    # and tg_owt and Qt's debug information, which serves symbol files of
    # crash reports that Pluma compiles out. So Qt is built in its release
    # variant alone, without -force-debug-info, into an emptied prefix (the
    # files of a previous build would stay), and tg_owt without its Debug
    # builds. The Windows libraries stay as they are.
    (PREPARE, "    CONFIGURATIONS=-debug\n"
              "    ASSERTS=\n"
              "release:\n"
              "    CONFIGURATIONS=-debug-and-release\n"
              "mac_asserts:\n"
              "    ASSERTS=-force-asserts\n"
              "mac:\n"
              "    ./configure -prefix \"$USED_PREFIX/Qt-$QT\" \\\n"
              "        $CONFIGURATIONS \\\n"
              "        $ASSERTS \\\n"
              "        -force-debug-info \\\n",
     "    CONFIGURATIONS=-debug\n"
     "    ASSERTS=\n"
     "release:\n"
     "    CONFIGURATIONS=-release\n"
     "mac_asserts:\n"
     "    ASSERTS=-force-asserts\n"
     "mac:\n"
     "    rm -rf \"$USED_PREFIX/Qt-$QT\"\n"
     "    ./configure -prefix \"$USED_PREFIX/Qt-$QT\" \\\n"
     "        $CONFIGURATIONS \\\n"
     "        $ASSERTS \\\n"),
    (PREPARE, "".join(f"    mkdir Debug.{arch}\n"
                      f"    cd Debug.{arch}\n"
                      "    cmake \\\n"
                      "        -DCMAKE_BUILD_TYPE=Debug \\\n"
                      f"        -DCMAKE_OSX_ARCHITECTURES={arch} \\\n"
                      "        -DTG_OWT_BUILD_AUDIO_BACKENDS=OFF \\\n"
                      "        -DTG_OWT_SPECIAL_TARGET=$SPECIAL_TARGET \\\n"
                      "        -DTG_OWT_LIBJPEG_INCLUDE_PATH=$MOZJPEG_PATH \\\n"
                      "        -DTG_OWT_OPENSSL_INCLUDE_PATH=$LIBS_DIR/openssl3/include \\\n"
                      "        -DTG_OWT_OPUS_INCLUDE_PATH=$OPUS_PATH \\\n"
                      "        -DTG_OWT_LIBVPX_INCLUDE_PATH=$LIBVPX_PATH \\\n"
                      "        -DTG_OWT_OPENH264_INCLUDE_PATH=$OPENH264_PATH \\\n"
                      "        -DTG_OWT_FFMPEG_INCLUDE_PATH=$FFMPEG_PATH ../..\n"
                      "    cmake --build .\n"
                      "    cd ..\n" for arch in ("x86_64", "arm64"))
              + "    mkdir Debug\n"
                "    lipo -create Debug.arm64/libtg_owt.a Debug.x86_64/libtg_owt.a -output Debug/libtg_owt.a\n",
     ""),
)

# The banner "It's ...'s birthday today!" at the top of the chat list, as
# (the pinned upstream's text, Pluma's) of BIRTHDAY_CONTACTS. Upstream shows
# it only to those who can buy Premium (Session::premiumCanBuy(), false when
# help.getAppConfig sets premium_purchase_blocked, as the Pluma server does),
# and a click opens the gift box. Pluma has no Premium and no gifts: the
# banner shows to everyone, and a click opens the chat with the contact or,
# for several, a box "Birthdays" with them, where a click opens the chat
# (ContactsBoxController::rowClicked). It says "Send message" in place of
# "Send them a Gift.", and closing it, which still dismisses it as upstream
# does, shows no toast that a gift can be sent later. When it shows and how
# it looks stay upstream's. The chat it opens and the contact's profile offer
# no gift either (BIRTHDAY_GIFTS).
BIRTHDAY_BANNER = (
    ('#include "boxes/star_gift_box.h"\n', '#include "boxes/peer_list_controllers.h"\n'),
    ("bool Available(const Context &context) {\n"
     "\tconst auto session = context.session.get();\n"
     "\treturn session->premiumCanBuy()\n"
     "\t\t&& session->promoSuggestions().current(kSugBirthdayContacts.utf8());\n"
     "}\n",
     "// pluma: the contacts with a birthday today in a box of the contacts,\n"
     "// where a click opens the chat (ContactsBoxController::rowClicked).\n"
     "// Without a search controller its search filters them by name and sends\n"
     "// no contacts.search.\n"
     "class BirthdayContactsController final : public ContactsBoxController {\n"
     "public:\n"
     "\tBirthdayContactsController(\n"
     "\t\tnot_null<Main::Session*> session,\n"
     "\t\tstd::vector<UserId> users)\n"
     "\t: ContactsBoxController(session, nullptr)\n"
     "\t, _users(std::move(users)) {\n"
     "\t}\n"
     "\n"
     "protected:\n"
     "\tstd::unique_ptr<PeerListRow> createRow(\n"
     "\t\t\tnot_null<UserData*> user) override {\n"
     "\t\treturn ranges::contains(_users, peerToUser(user->id))\n"
     "\t\t\t? ContactsBoxController::createRow(user)\n"
     "\t\t\t: nullptr;\n"
     "\t}\n"
     "\n"
     "private:\n"
     "\tconst std::vector<UserId> _users;\n"
     "\n"
     "};\n"
     "\n"
     "bool Available(const Context &context) {\n"
     "\t// pluma: not only for those who can buy Premium: the banner opens a\n"
     "\t// chat, not the gift box.\n"
     "\tconst auto session = context.session.get();\n"
     "\treturn session->promoSuggestions().current(kSugBirthdayContacts.utf8());\n"
     "}\n"),
    ("\t\tcontent->setClickedCallback([=] {\n"
     "\t\t\tif (isSingle) {\n"
     "\t\t\t\tUi::ShowStarGiftBox(controller, first);\n"
     "\t\t\t} else {\n"
     "\t\t\t\tUi::ChooseStarGiftRecipient(controller);\n"
     "\t\t\t}\n"
     "\t\t});\n"
     "\t\tcontent->setHideCallback([=] {\n"
     "\t\t\tpromo->dismiss(kSugBirthdayContacts.utf8());\n"
     "\t\t\tcontroller->showToast(\n"
     "\t\t\t\ttr::lng_dialogs_suggestions_birthday_contact_dismiss(\n"
     "\t\t\t\t\ttr::now));\n"
     "\t\t\trecompute();\n"
     "\t\t});\n",
     "\t\t// pluma: no gift box. The chat with the contact, or a box with those\n"
     "\t\t// whose birthday is today, to open the chat with one.\n"
     "\t\tcontent->setClickedCallback([=] {\n"
     "\t\t\tif (isSingle) {\n"
     "\t\t\t\tcontroller->showPeerHistory(first);\n"
     "\t\t\t} else {\n"
     "\t\t\t\tcontroller->show(Box<PeerListBox>(\n"
     "\t\t\t\t\tstd::make_unique<BirthdayContactsController>(\n"
     "\t\t\t\t\t\tsession,\n"
     "\t\t\t\t\t\tusers),\n"
     "\t\t\t\t\t[](not_null<PeerListBox*> box) {\n"
     "\t\t\t\t\t\tbox->setTitle(tr::lng_gift_subtitle_birthdays());\n"
     "\t\t\t\t\t\tbox->addButton(tr::lng_close(), [=] {\n"
     "\t\t\t\t\t\t\tbox->closeBox();\n"
     "\t\t\t\t\t\t});\n"
     "\t\t\t\t\t}));\n"
     "\t\t\t}\n"
     "\t\t});\n"
     "\t\t// pluma: no toast that a gift can be sent later in Settings.\n"
     "\t\tcontent->setHideCallback([=] {\n"
     "\t\t\tpromo->dismiss(kSugBirthdayContacts.utf8());\n"
     "\t\t\trecompute();\n"
     "\t\t});\n"),
    ("\t\tauto text = isSingle\n"
     "\t\t\t? tr::lng_dialogs_suggestions_birthday_contact_about(\n"
     "\t\t\t\ttr::now,\n"
     "\t\t\t\tTextWithEntities::Simple)\n"
     "\t\t\t: tr::lng_dialogs_suggestions_birthday_contacts_about(\n"
     "\t\t\t\ttr::now,\n"
     "\t\t\t\tTextWithEntities::Simple);\n",
     "\t\t// pluma: what a click does, in place of the offer of a gift.\n"
     "\t\tauto text = tr::lng_context_send_message(\n"
     "\t\t\ttr::now,\n"
     "\t\t\tTextWithEntities::Simple);\n"),
)

# Where upstream offers a gift on a contact's birthday although Premium cannot
# be bought, as (file, the pinned upstream's text, Pluma's). Upstream shows
# the gift button of a chat (HistoryWidget::refreshSendGiftToggle) on the
# contact's birthday whatever Premium, and the birthday row of a profile opens
# the gift box on any day while Premium cannot be bought, for gifts paid in
# Stars. Pluma has no Premium, no Stars and no gifts: both offer a gift only
# while Premium can be bought, as the gift button of a profile's top bar
# (info_profile_top_bar.cpp) and the Android and web apps do.
BIRTHDAY_GIFTS = (
    (HISTORY_WIDGET,
     "\t\t&& !user->isBot()\n"
     "\t\t&& ((disallowed & Type::SendHide)\n",
     "\t\t&& !user->isBot()\n"
     "\t\t// pluma: no gift while Premium cannot be bought.\n"
     "\t\t&& session().premiumCanBuy()\n"
     "\t\t&& ((disallowed & Type::SendHide)\n"),
    (PROFILE_ACTIONS,
     "\t\tconst auto disable = !today && user->session().premiumCanBuy();\n",
     "\t\t// pluma: the gift on the birthday only, and only while Premium can be\n"
     "\t\t// bought.\n"
     "\t\tconst auto disable = !today || !user->session().premiumCanBuy();\n"),
    # The links into the gift box and its recipient chooser.
    (DEEP_LINKS_SETTINGS,
     "\t\t\tUi::ChooseStarGiftRecipient(ctx.controller);\n",
     "\t\t\t// pluma: no gift while Premium cannot be bought.\n"
     "\t\t\tif (!ctx.controller->session().premiumCanBuy()) {\n"
     "\t\t\t\treturn Result::Unsupported;\n"
     "\t\t\t}\n"
     "\t\t\tUi::ChooseStarGiftRecipient(ctx.controller);\n"),
    (DEEP_LINKS_SETTINGS,
     "\t\t\tUi::ShowStarGiftBox(ctx.controller, ctx.controller->session().user());\n",
     "\t\t\t// pluma: no gift while Premium cannot be bought.\n"
     "\t\t\tif (!ctx.controller->session().premiumCanBuy()) {\n"
     "\t\t\t\treturn Result::Unsupported;\n"
     "\t\t\t}\n"
     "\t\t\tUi::ShowStarGiftBox(ctx.controller, ctx.controller->session().user());\n"),
    (LOCAL_URL_HANDLERS,
     "\tif (!controller) {\n\t\treturn false;\n\t}\n\tUi::ChooseStarGiftRecipient(controller);\n",
     "\t// pluma: no gift while Premium cannot be bought.\n"
     "\tif (!controller || !controller->session().premiumCanBuy()) {\n\t\treturn false;\n\t}\n"
     "\tUi::ChooseStarGiftRecipient(controller);\n"),
)

# The links to what BuildHelpSection no longer shows (plm://settings/faq,
# /ask-question, /features): without a route they get upstream's answer to
# a link it does not know.
HELP_ROUTES = (
    ("Result ShowFaq(const Context &ctx) {\n"
     "\t::Settings::OpenFaq(\n"
     "\t\tctx.controller ? base::make_weak(ctx.controller) : nullptr);\n"
     "\treturn Result::Handled;\n"
     "}\n\n",
     ""),
    ('\trouter.add(u"settings"_q, {\n'
     '\t\t.path = u"faq"_q,\n'
     '\t\t.action = CodeBlock{ ShowFaq },\n'
     '\t\t.requiresAuth = false,\n'
     '\t});\n'
     '\n'
     '\trouter.add(u"settings"_q, {\n'
     '\t\t.path = u"ask-question"_q,\n'
     '\t\t.action = CodeBlock{ [](const Context &ctx) {\n'
     '\t\t\tif (!ctx.controller) {\n'
     '\t\t\t\treturn Result::NeedsAuth;\n'
     '\t\t\t}\n'
     '\t\t\t::Settings::OpenAskQuestionConfirm(ctx.controller);\n'
     '\t\t\treturn Result::Handled;\n'
     '\t\t}},\n'
     '\t});\n'
     '\n'
     '\trouter.add(u"settings"_q, {\n'
     '\t\t.path = u"features"_q,\n'
     '\t\t.action = CodeBlock{ [](const Context &ctx) {\n'
     '\t\t\t::Settings::OpenFeatures(\n'
     '\t\t\t\tctx.controller ? base::make_weak(ctx.controller) : nullptr);\n'
     '\t\t\treturn Result::Handled;\n'
     '\t\t}},\n'
     '\t\t.requiresAuth = false,\n'
     '\t});\n'
     '\n',
     "\t// pluma: no FAQ, Ask a Question or Features: they lead to Telegram's\n"
     "\t// pages and support.\n\n"),
)

# "Contact Support" among the alternatives to logging out.
HELP_LOGOUT = (SOURCES + "/window/window_logout_box.cpp",
               '\t\taddRow(\n'
               '\t\t\ttr::lng_logout_contact_support(),\n'
               '\t\t\ttr::lng_logout_contact_support_about(),\n'
               '\t\t\tst::logoutIconContactSupport,\n'
               '\t\t\t[=] {\n'
               '\t\t\t\twindow->invokeForSessionController(\n'
               '\t\t\t\t\t&session->account(),\n'
               '\t\t\t\t\tnullptr,\n'
               '\t\t\t\t\tSettings::OpenAskQuestionConfirm);\n'
               '\t\t\t});\n',
               "\t\t// pluma: no \"Contact Support\": it leads to Telegram's support.\n")

# Who may open Telegram's help (its definitions and the declarations, and
# OpenFaq inside OpenAskQuestionConfirm, which nothing calls), and the links
# into the gift box.
HELP_OPENERS = re.compile(r"\b(?:OpenFaq|OpenFeatures|OpenAskQuestionConfirm)\b")
HELP_OPENERS_KEPT = {"settings/sections/settings_main.cpp": 4, "settings/sections/settings_main.h": 3}
GIFT_OPENERS = re.compile(r"\bUi::(?:ChooseStarGiftRecipient|ShowStarGiftBox)\(")

# The tags of Saved Messages, which Telegram gives to Premium alone, for
# every user: Pluma has no Premium (the server sets premium_purchase_blocked).
# Main::Session::savedTagsAvailable() stands for premium() at the places that
# let a user tag a message, search by a tag, rename it, and at the hint of
# the reactions selector, so they behave as upstream does for Premium; the
# Premium promos there are no longer reached. The rest of Premium stays shut:
# the selector of tags offers no custom emoji (LookupPossibleReactions keeps
# premiumPossible()), and how many tags a message takes is the server's
# reactions_user_max_default (SentReactionsLimit), as for reactions. As (file,
# the pinned upstream's text, Pluma's).
SAVED_TAGS = (
    (MAIN_SESSION_H,
     "\t[[nodiscard]] bool premiumCanBuy() const;\n",
     "\t[[nodiscard]] bool premiumCanBuy() const;\n"
     "\t// pluma: the tags of Saved Messages, which need Premium upstream.\n"
     "\t[[nodiscard]] bool savedTagsAvailable() const;\n"),
    (MAIN_SESSION,
     "bool Session::premiumCanBuy() const {\n"
     "\treturn _premiumPossible.current();\n"
     "}\n",
     "bool Session::premiumCanBuy() const {\n"
     "\treturn _premiumPossible.current();\n"
     "}\n"
     "\n"
     "bool Session::savedTagsAvailable() const {\n"
     "\t// pluma: for every user, Premium or not; the server has no Premium.\n"
     "\treturn true;\n"
     "}\n"),
    # Adding and removing a tag: the selector, the quick reaction, a click.
    (SECTION_WIDGET,
     "\tif (item->reactionsAreTags()) {\n"
     "\t\tif (controller->session().premium()) {\n",
     "\tif (item->reactionsAreTags()) {\n"
     "\t\t// pluma: the tags without Premium.\n"
     "\t\tif (controller->session().savedTagsAvailable()) {\n"),
    # A click on a tag of a message searches by it.
    (VIEW_ELEMENT,
     "\t\t\t\tif (item->reactionsAreTags()) {\n"
     "\t\t\t\t\tif (item->history()->session().premium()) {\n",
     "\t\t\t\tif (item->reactionsAreTags()) {\n"
     "\t\t\t\t\t// pluma: the search by a tag without Premium.\n"
     "\t\t\t\t\tif (item->history()->session().savedTagsAvailable()) {\n"),
    # The hint above the tags of the selector, in place of the offer of
    # Premium.
    (REACTIONS_SELECTOR,
     "\t\t: item->history()->session().premium()\n"
     "\t\t? TextWithEntities{ tr::lng_add_tag_about(tr::now) }\n",
     "\t\t// pluma: the hint of a user who can tag, without Premium.\n"
     "\t\t: item->history()->session().savedTagsAvailable()\n"
     "\t\t? TextWithEntities{ tr::lng_add_tag_about(tr::now) }\n"),
    # The tags above a search of Saved Messages, in the chat list and in the
    # chat: a filter and the menu of a tag (rename), not the promo chip.
    (SEARCH_TAGS,
     "\trpl::combine(\n"
     "\t\tstd::move(tags),\n"
     "\t\tData::AmPremiumValue(&owner->session())\n"
     "\t) | rpl::on_next([=](\n",
     "\trpl::combine(\n"
     "\t\tstd::move(tags),\n"
     "\t\t// pluma: not Data::AmPremiumValue.\n"
     "\t\trpl::single(owner->session().savedTagsAvailable())\n"
     "\t) | rpl::on_next([=](\n"),
)
# Premium stickers (a document whose video thumbnail has type "f",
# data_session.cpp 4003), which Telegram gives to Premium alone, for every
# user (task 058): Pluma has no Premium to sell, and the owner reported the
# gate as a defect. Main::Session::premiumStickersAvailable() stands in at the
# places that keep them from a user: sending (ShowSendPremiumError,
# section_widget.cpp 597, the one gate every send goes through: history,
# scheduled, chat section, polls, stories), the lists that leave them out
# while Premium cannot be bought (skipPremium, stickers_list_widget.cpp; the
# count of a set in the sets box, stickers_box.cpp 2455; the set's window,
# sticker_set_box.cpp 1112), how search mixes them in
# (data_stickers.cpp 1503) and the lock on them (StickerPremiumMark, which
# draws Premium's star instead; only the sticker uses of it, emoji keep the
# lock). The own copy of a sent or forwarded premium sticker plays its effect
# (history_item.cpp 788, data_media_types.cpp 1092), as for Premium. Custom
# emoji stay behind Premium. As (file, the pinned upstream's text, Pluma's,
# how many times upstream has it).
PREMIUM_STICKERS = (
    (MAIN_SESSION_H,
     "\t[[nodiscard]] bool premiumPossible() const;\n",
     "\t[[nodiscard]] bool premiumPossible() const;\n"
     "\t// pluma: premium stickers, which need Premium upstream.\n"
     "\t[[nodiscard]] bool premiumStickersAvailable() const;\n", 1),
    (MAIN_SESSION,
     "bool Session::premiumPossible() const {\n",
     "bool Session::premiumStickersAvailable() const {\n"
     "\t// pluma: for every user, Premium or not; the server has no Premium.\n"
     "\treturn true;\n"
     "}\n"
     "\n"
     "bool Session::premiumPossible() const {\n", 1),
    (SECTION_WIDGET,
     "\tif (!document->isPremiumSticker()\n"
     "\t\t|| document->session().premium()) {\n",
     "\t// pluma: premium stickers without Premium.\n"
     "\tif (!document->isPremiumSticker()\n"
     "\t\t|| document->session().premium()\n"
     "\t\t|| document->session().premiumStickersAvailable()) {\n", 1),
    (STICKERS_LIST_WIDGET,
     "const auto skipPremium = !session().premiumPossible();\n",
     "const auto skipPremium = !session().premiumPossible()\n"
     "\t\t&& !session().premiumStickersAvailable();\n", 6),
    (STICKERS_LIST_WIDGET,
     "\t&session(),\n"
     "\tst::stickersPremiumLock))\n",
     "\t&session(),\n"
     "\tst::stickersPremiumLock,\n"
     "\tRectPart::Bottom,\n"
     "\tsession().premiumStickersAvailable()))\n", 1),
    (FIELD_AUTOCOMPLETE,
     ", _premiumMark(_session, st::stickersPremiumLock)\n",
     ", _premiumMark(\n"
     "\t_session,\n"
     "\tst::stickersPremiumLock,\n"
     "\tRectPart::Bottom,\n"
     "\t_session->premiumStickersAvailable())\n", 1),
    (STICKER_SET_BOX_H,
     "\t\tRectPart part = RectPart::Bottom);\n",
     "\t\tRectPart part = RectPart::Bottom,\n"
     "\t\tbool unlocked = false);\n", 1),
    (STICKER_SET_BOX,
     "\tRectPart part)\n"
     ": _lockIcon(lockIcon)\n",
     "\tRectPart part,\n"
     "\tbool unlocked)\n"
     ": _lockIcon(lockIcon)\n", 1),
    (STICKER_SET_BOX,
     "\t\t_premium = premium;\n",
     "\t\t_premium = premium || unlocked;\n", 1),
    (STICKER_SET_BOX,
     ", _premiumMark(_session, st::stickersPremiumLock)\n",
     ", _premiumMark(\n"
     "\t_session,\n"
     "\tst::stickersPremiumLock,\n"
     "\tRectPart::Bottom,\n"
     "\t_session->premiumStickersAvailable())\n", 1),
    (STICKER_SET_BOX,
     "\tconst auto premiumPossible = _session->premiumPossible();\n",
     "\tconst auto premiumPossible = _session->premiumPossible()\n"
     "\t\t|| _session->premiumStickersAvailable();\n", 1),
    (STICKERS_BOX,
     "bool StickersBox::Inner::skipPremium() const {\n"
     "\treturn !_session->premiumPossible();\n",
     "bool StickersBox::Inner::skipPremium() const {\n"
     "\treturn !_session->premiumPossible()\n"
     "\t\t&& !_session->premiumStickersAvailable();\n", 1),
    (DATA_STICKERS,
     "\tif (session().premium()) {\n"
     "\t\tconst auto normalsPerPremium = appConfig->get<int>(\n",
     "\tif (session().premium() || session().premiumStickersAvailable()) {\n"
     "\t\tconst auto normalsPerPremium = appConfig->get<int>(\n", 1),
    (HISTORY_ITEM,
     "\t\t.skipPremiumEffect = !history->session().premium(),\n",
     "\t\t.skipPremiumEffect = !history->session().premium()\n"
     "\t\t\t&& !history->session().premiumStickersAvailable(),\n", 1),
    (DATA_MEDIA_TYPES,
     "\t\t.skipPremiumEffect = !_document->session().premium(),\n",
     "\t\t.skipPremiumEffect = !_document->session().premium()\n"
     "\t\t\t&& !_document->session().premiumStickersAvailable(),\n", 1),
)

# What SAVED_TAGS leaves to upstream, in DATA_REACTIONS: a user without
# Premium puts as many reactions, and tags, on a message as the server's
# reactions_user_max_default says, and the tags of the selector take no
# custom emoji while Premium cannot be bought.
SAVED_TAGS_KEPT = (
    "\treturn session->premium()\n"
    "\t\t? config->get<int>(\"reactions_user_max_premium\", 3)\n"
    "\t\t: config->get<int>(\"reactions_user_max_default\", 1);\n",
    "\t\tresult.customAllowed = premiumPossible;\n\t\tresult.tags = true;\n",
)

# --- the brand ---------------------------------------------------------------

# The name in the code: (file, upstream text, Pluma's with {name}, how many).
# Log lines, identifiers, file formats nobody sees, the alpha-only and
# crash-report-only texts (both compiled out) stay; verify() counts what is
# left (CODE_TELEGRAM).
CODE_NAMES = (
    (SOURCES + "/intro/intro_start.cpp", 'setTitleText(rpl::single(u"Telegram Desktop"_q));',
     'setTitleText(rpl::single(u"{name}"_q));', 1),
    (ABOUT_BOX, 'box->setTitle(u"Telegram Desktop"_q);', 'box->setTitle(u"{name}"_q);', 1),
    # The app and its version, shown by tg://version and sent to a chat from there.
    (SOURCES + "/history/view/history_view_version_preview.cpp", 'const auto name = u"Telegram Desktop"_q;',
     'const auto name = u"{name}"_q;', 1),
    (SOURCES + "/window/main_window.cpp", 'user.isEmpty() ? u"Telegram"_q : user;',
     'user.isEmpty() ? u"{name}"_q : user;', 1),
    # The title of a window restored without a name, and of a saved window.
    (SOURCES + "/window/window_restore_shell.cpp", 'title.isEmpty() ? u"Telegram"_q : title',
     'title.isEmpty() ? u"{name}"_q : title', 1),
    (SOURCES + "/window/window_saved_windows.cpp", '(user.isEmpty() ? u"Telegram"_q : user)',
     '(user.isEmpty() ? u"{name}"_q : user)', 1),
    (SOURCES + "/window/notifications_manager_default.cpp", 'TextWithEntities{ u"Telegram Desktop"_q }',
     'TextWithEntities{ u"{name}"_q }', 1),
    (SOURCES + "/settings/sections/settings_notifications.cpp", 'elided(u"Telegram Desktop"_q, rectForName.width())',
     'elided(u"{name}"_q, rectForName.width())', 1),
    (SOURCES + "/platform/mac/window_title_mac.mm", 'p.drawText(titleRect, u"Telegram"_q, style::al_center);',
     'p.drawText(titleRect, u"{name}"_q, style::al_center);', 1),
    (SOURCES + "/platform/mac/window_title_mac.mm", 'u"Telegram"_q,\n\t\t\tstyle::al_left);',
     'u"{name}"_q,\n\t\t\tstyle::al_left);', 1),
    # The bundle's name if Info.plist lost it, and the alert of a copy of the
    # app that macOS moved to a read-only place.
    (SOURCES + "/platform/mac/global_menu_mac.mm", '\t\t: u"Telegram"_q;\n', '\t\t: u"{name}"_q;\n', 1),
    (SOURCES + "/platform/mac/specific_mac.mm", '@"Telegram Desktop can\'t start from here"', '@"{name} can\'t start from here"', 1),
    (SOURCES + "/platform/mac/specific_mac.mm", '@"macOS started this copy of Telegram Desktop "', '@"macOS started this copy of {name} "', 1),
    # What the updater and the relaunch show when they fail.
    (UPDATER_WIN, 'L"Failed to update Telegram :(', 'L"Failed to update {name} :(', 1),
    (SOURCES + "/platform/linux/launcher_linux.cpp", 'u"Could not relaunch Telegram: %1"_q', 'u"Could not relaunch {name}: %1"_q', 1),
    # The page of a WEB proxy, which opens in the browser.
    (SOURCES + "/mtproto/web_proxy/web_proxy_transport.cpp", "Telegram Web Proxy", "{name} Web Proxy", 2),
    (SOURCES + "/mtproto/web_proxy/web_proxy_transport.cpp", "Connecting to Telegram Desktop", "Connecting to {name}", 1),
    (SOURCES + "/mtproto/web_proxy/web_proxy_transport.cpp", "'Telegram Desktop disconnected.", "'{name} disconnected.", 1),
    (SOURCES + "/mtproto/web_proxy/web_proxy_transport.cpp", "'Could not connect to Telegram Desktop.'", "'Could not connect to {name}.'", 1),
    (SOURCES + "/mtproto/web_proxy/web_proxy_transport.cpp", "'Telegram Desktop is not consuming", "'{name} is not consuming", 1),
    (SOURCES + "/mtproto/web_proxy/web_proxy_transport.cpp", "while using Telegram.", "while using {name}.", 1),
    (SOURCES + "/platform/mac/global_menu_mac.mm", '\t\t\tu"About Telegram"_q,\n', '\t\t\tu"About {name}"_q,\n', 1),
    (SOURCES + "/platform/mac/global_menu_mac.mm", '\t\tu"Show Telegram"_q,\n', '\t\tu"Show {name}"_q,\n', 1),
    (SOURCES + "/platform/mac/global_menu_mac.mm", '_menuBar->addMenu(u"Telegram"_q)', '_menuBar->addMenu(u"{name}"_q)', 1),
    # The {telegram} of "Quit {telegram}" and "About {telegram}".
    (SOURCES + "/platform/linux/main_window_linux.cpp", 'u"Telegram"_q)', 'u"{name}"_q)', 2),
    (WIN_SPECIFIC, 'L"Telegram autorun link.\\n"\n\t\t"You can disable autorun in Telegram settings.");',
     'L"{name} autorun link.\\n"\n\t\t"You can disable autorun in {name} settings.");', 1),
    (WIN_SPECIFIC, 'L"Telegram send to link.\\n"\n\t\t"You can disable send to menu item in Telegram settings.");',
     'L"{name} send to link.\\n"\n\t\t"You can disable send to menu item in {name} settings.");', 1),
    # The ring of text around a round video being recorded.
    (SOURCES + "/ui/controls/round_video_recorder.cpp", 'u"Telegram"_q.toUpper(),', 'u"{name}"_q.toUpper(),', 1),
    # The title of a bot web app's window on Linux, until the app sets one.
    (SOURCES + "/ui/chat/attach/attach_bot_webview_linux_shell.cpp", '"document.title = \'Telegram\';"',
     '"document.title = \'{name}\';"', 1),
    (SHELL_PAGE, "document.title = (data && data.windowTitle) || 'Telegram';",
     "document.title = (data && data.windowTitle) || '{name}';", 2),
    # The name of the service notifications account (777000) until the
    # server's arrives.
    (SOURCES + "/data/data_session.cpp", 'MTP_string("Telegram"),', 'MTP_string("{name}"),', 1),
    (SOURCES + "/data/data_message_reactions.cpp", '.title = u"Telegram Star"_q,', '.title = u"{name} Star"_q,', 1),
    (SOURCES + "/lang/lang_hardcoded.h", "Telegram Passport", "{name} Passport", 5),
    # The HTML of an export.
    (EXPORT_HTML, '"of Telegram Desktop. Please update the application."',
     '"of {name}. Please update the application."', 1),
    (EXPORT_HTML, '" joined Telegram";', '" joined {name}";', 1),
    (EXPORT_HTML, "Telegram Premium", "{name} Premium", 7),
    (EXPORT_HTML, '" Telegram Stars."', '" {name} Stars."', 5),
    (EXPORT_HTML, '"Telegram and received', '"{name} and received', 2),
    (EXPORT_HTML, '"selected by Telegram and received', '"selected by {name} and received', 2),
    (EXPORT_HTML, '" was randomly selected by Telegram."', '" was randomly selected by {name}."', 1),
    # The window shown when the app cannot start (no writable data folder).
    (SOURCES + "/core/crash_report_window.cpp", 'setWindowTitle(title.isEmpty() ? u"Telegram"_q : title);',
     'setWindowTitle(title.isEmpty() ? u"{name}"_q : title);', 1),
    (SOURCES + "/core/crash_report_window.cpp", 'u"Could not start Telegram Desktop!\\nYou can see complete log below:"_q',
     'u"Could not start {name}!\\nYou can see complete log below:"_q', 1),
    # Local automation: the question, and the error the other program gets.
    (SOURCES + "/core/external_control.cpp", 'u"Telegram Desktop over the local socket', 'u"{name} over the local socket', 1),
    (SOURCES + "/core/external_control.cpp", 'u"Telegram window to enable"_q', 'u"{name} window to enable"_q', 1),
    (SOURCES + "/core/mime_type.cpp", 'u"Telegram sticker (*.tgs)"_q', 'u"{name} sticker (*.tgs)"_q', 1),
    # The headers of the shortcut files in the data folder.
    (SOURCES + "/core/shortcuts.cpp", "// This is a list of default shortcuts for Telegram Desktop\n",
     "// This is a list of default shortcuts for {name}\n", 1),
    (SOURCES + "/core/shortcuts.cpp", "// This is a list of changed shortcuts for Telegram Desktop\n",
     "// This is a list of changed shortcuts for {name}\n", 1),
    (CUSTOM_SHORTCUTS, "// This is a list of your own shortcuts for Telegram Desktop\n",
     "// This is a list of your own shortcuts for {name}\n", 1),
)

# What stays of "Telegram" as a word in the string literals of the sources
# (links and copyright headers aside), per file: the edits above leave these
# on purpose, and a new one in an upstream update stops the patch here.
CODE_TELEGRAM = {
    # The startup task of the Windows Store build, which Pluma does not build.
    "_other/startup_task_win.cpp": 1,
    # The Updater: upstream's names of the binary in a package (Telegram.exe,
    # Telegram, Contents/MacOS/Telegram), which it renames to the installed
    # one, and log lines; the names of Pluma's own are patched (updates).
    "_other/updater_linux.cpp": 4,
    "_other/updater_osx.m": 1,
    "_other/updater_win.cpp": 5,
    # The protected update of an installation in a root-owned folder: the
    # binary's name in the package and an error for the log.
    "platform/linux/update_install_linux.cpp": 6,
    # Log lines.
    "api/api_updates.cpp": 1,
    "core/crash_reports.cpp": 1,
    "core/launcher.cpp": 2,
    "core/sandbox.cpp": 1,
    # The windows of a crash report, compiled out (TDESKTOP_DISABLE_CRASH_REPORTS).
    "core/crash_report_window.cpp": 7,
    # Builds Pluma does not make: alpha versions, the Mac App Store, Windows Store.
    "boxes/about_box.cpp": 1,
    "core/file_utilities.cpp": 1,
    "platform/win/specific_win.cpp": 1,
    "platform/win/windows_app_user_model_id.cpp": 1,
    # Telegram Desktop's own api_id in the list of sessions.
    "api/api_authorizations.cpp": 1,
    # Names in files and protocols nobody reads: the calendar file's PRODID,
    # the generator of a rich message export, the company name sent to Stripe,
    # the resource file of the macOS bundle.
    "core/click_handler_types.cpp": 1,
    "iv/iv_rich_page.h": 1,
    "payments/payments_form.cpp": 1,
    "platform/mac/launcher_mac.mm": 1,
}

# The built-in English (lang.strings): every "Telegram" outside a link names
# Pluma, "Telegram Desktop" included; the keys and their counts are pinned in
# brand/strings.txt (patch.py --strings prints them for a lang.strings). The
# links keep opening Telegram's pages. Kept: the credit of the protocol in
# the about box.
LANG_ENTRY = re.compile(r'^"(?P<key>[A-Za-z0-9_#]+)" = +"(?P<value>(?:[^"\\\n]|\\.)*)";$', re.M)
LANG_LINK = re.compile(r"(?:https?://)?(?:[\w-]+\.)*(?:telegram\.org|telegram\.me|t\.me|fragment\.com)"
                       r"(?:/[^\s\"<>)\]]*)?", re.I)
# The models of speech recognition are Telegram's (tinyasr).
LANG_KEEP = {
    "lng_about_text1_api": "Telegram API",
    "lng_dictation_info_models_title": "Models by Telegram",
    "lng_dictation_info_models_text": "Custom speech-to-text AI models trained in-house by Telegram.",
}

# plm:// links in place of tg://, with how many "tg://" each file of the
# sources holds: the app opens, recognises in texts and creates plm:// links
# (the QR code of a sign-in among them), and registers plm:// with the
# system. tg://, tonsite:// and ton:// stay with Telegram Desktop on the same
# computer.
SCHEME_FILES = {
    "api/api_single_message_search.cpp": 3,
    "boxes/connection_box.cpp": 3,
    "core/application.cpp": 3,
    "core/click_handler_types.cpp": 2,
    "core/deep_links/deep_links_settings.cpp": 2,
    "core/local_url_handlers.cpp": 36,
    "core/ui_integration.cpp": 1,
    "data/data_cloud_themes.cpp": 1,
    "data/data_story.cpp": 1,
    "dialogs/dialogs_widget.cpp": 1,
    "history/history_drag_area.cpp": 3,
    "history/view/media/history_view_theme_document.cpp": 1,
    "history/view/media/history_view_userpic_suggestion.cpp": 1,
    "inline_bots/bot_attach_web_view.cpp": 3,
    "intro/intro_qr.cpp": 1,
    "iv/editor/iv_editor_clipboard_import.cpp": 1,
    "iv/iv_rich_message_html_export.cpp": 4,
    "media/stories/media_stories_controller.cpp": 1,
    "menu/menu_ttl_validator.cpp": 1,
    "settings/sections/settings_main.cpp": 1,
    "settings/sections/settings_privacy_security.cpp": 1,
    "settings/settings_experimental.cpp": 1,
    "ui/boxes/about_cocoon_box.cpp": 1,
    "wallet/wallet_content.cpp": 1,
    "window/window_filters_favorite.cpp": 3,
}

# The lists of URL schemes a link may have (tdesktop 7.x), which name tg and so
# would refuse plm:// in a Markdown article and in the HTML export, and take a
# plm:// link in a text for one that needs a confirmation
# (SchemeRequiresConfirmation, core/ui_integration.cpp).
SCHEME_LISTS = (
    (SOURCES + "/core/file_utilities.cpp", '\t\tu"tel"_q,\n\t\tu"tg"_q,\n\t\tu"ton"_q,\n\t\tu"tonsite"_q,\n\t};\n',
     '\t\tu"tel"_q,\n\t\tu"plm"_q, // pluma\n\t\tu"tg"_q,\n\t\tu"ton"_q,\n\t\tu"tonsite"_q,\n\t};\n'),
    (SOURCES + "/iv/markdown/iv_markdown_prepare_links.cpp", '\t\tu"tg"_q,\n\t\tu"ton"_q,\n\t\tu"tel"_q,\n\t};\n',
     '\t\tu"plm"_q, // pluma\n\t\tu"tg"_q,\n\t\tu"ton"_q,\n\t\tu"tel"_q,\n\t};\n'),
    (SOURCES + "/export/output/export_output_html.cpp", '\t\tu"tel"_q,\n\t\tu"tg"_q,\n\t};\n',
     '\t\tu"tel"_q,\n\t\tu"plm"_q, // pluma\n\t\tu"tg"_q,\n\t};\n'),
)

REGISTER_URL_SCHEME = """\
	const auto arguments = Launcher::Instance().customWorkingDir()
		? u"-workdir \\"%1\\""_q.arg(cWorkingDir())
		: QString();

	// pluma: plm:// links. The tg, tonsite and ton schemes stay with Telegram
	// Desktop on the same computer.
	base::Platform::RegisterUrlScheme(base::Platform::UrlSchemeDescriptor{
		.executable = Platform::ExecutablePathForShortcuts(),
		.arguments = arguments,
		.protocol = u"plm"_q,
		.protocolName = u"{name} Link"_q,
		.shortAppName = u"pluma"_q,
		.longAppName = QCoreApplication::applicationName(),
		.displayAppName = AppName.utf16(),
		.displayAppDescription = AppName.utf16(),
	});"""

# pluma.chat links (task 026 of the server repository). pluma.chat is an
# internal link host as t.me is: the app opens its links inside, as it opens
# t.me's, and the links it builds for the user to copy, share or read are
# pluma.chat's. Most of them come from the server's me_url_prefix already
# (Main::Session::createInternalLink). The host is matched exactly: the names
# under it (web.pluma.chat) are sites, not usernames as x.t.me are. t.me,
# telegram.me and telegram.dog stay internal, as upstream has them, so the
# links handed out before keep opening inside.
LINK_HOST = "pluma.chat"
# The paths of the site pluma.chat itself: the first segments of its pages
# and its files. A pluma.chat link to one of them, or to the root, is the
# site's page, not a username, and opens in the browser as any site's link
# (no username is one of them: the server refuses them, ReservedUsername of
# its user service, or they are too short). The same list in every client.
SITE_PATHS = ("iphone", "ipad", "android", "mac", "windows", "linux", "web", "pero", "app", "en", "dl", "ios",
              "collect", "assets", "_l", ".well-known",
              "favicon.svg", "og.png", "apple-touch-icon.png", "404.html", "progress.json")
# TryConvertUrlToLocal leaves those links as they are (the converter's
# answer for any site link): the root with or without "/" and a query or a
# fragment, and a site path followed by nothing, "/", a query or a fragment.
SITE_LINK = (r"^(https?://)?pluma\.chat(/(" + "|".join(s.replace(".", r"\.") for s in SITE_PATHS)
             + r")([/?#].*)?|/?([?#].*)?)$")
CLICK_HANDLER_TYPES = SOURCES + "/core/click_handler_types.cpp"
# Where the app recognises t.me as its own: (file, the pinned upstream's
# text, Pluma's).
LINK_HOSTS = (
    # The one converter of https links into plm:// ones (TryConvertUrlToLocal):
    # every link clicked, pasted, dropped or started with goes through it. The
    # capture of the path stays the fifth. Before it, the site's own pages
    # (SITE_LINK) are left as they are: the callers open a link that is not
    # plm://, tonsite:// or internal: in the browser (UiIntegration::
    # handleUrlClick, File::OpenUrl), as they do t.me/iv?url=.
    (LOCAL_URL_HANDLERS,
     "\tauto telegramMeMatch = regex_match("
     r'u"^(https?://)?(www\\.)?(telegram\\.(me|dog)|t\\.me)/(.+)$"_q, url, matchOptions);' "\n",
     "\t// pluma: the pages of the site pluma.chat open in the browser, as any\n"
     "\t// site's: its root and its paths (SITE_PATHS of ci/patch.py).\n"
     "\tif (regex_match(u\"" + SITE_LINK.replace("\\", "\\\\") + "\"_q, url, matchOptions)) {\n"
     "\t\treturn url;\n"
     "\t}\n"
     "\t// pluma: pluma.chat links are internal, as t.me's; its exact host only.\n"
     "\tauto telegramMeMatch = regex_match("
     r'u"^(https?://)?(?:(www\\.)?(telegram\\.(me|dog)|t\\.me)|pluma\\.chat)/(.+)$"_q, url, matchOptions);' "\n"),
    # A hidden link (a text with a link under it) to the app's own host asks
    # before it opens.
    (CLICK_HANDLER_TYPES,
     "\t\t" r'"(^|\\.)(telegram\\.(me|dog)|t\\.me)$",' "\n",
     "\t\t" r'"(^|\\.)(telegram\\.(me|dog)|t\\.me)$|^pluma\\.chat$", // pluma' "\n"),
    # The hosts whose links open without asking: the client's list
    # (DefaultWhitelistedDomains) with pluma.chat in it, and the server's on
    # top of it, not instead of it: the Pluma server names pluma.chat alone,
    # and Telegram's hosts would start to ask and to be cut from bios.
    (CLICK_HANDLER_TYPES,
     '\t\tu"fragment.com"_q,\n\t};\n',
     '\t\tu"fragment.com"_q,\n\t\tu"pluma.chat"_q, // pluma\n\t};\n'),
    (CLICK_HANDLER_TYPES,
     '\treturn config.get<std::vector<QString>>(\n'
     '\t\tu"whitelisted_domains"_q,\n'
     '\t\tDefaultWhitelistedDomains());\n',
     '\t// pluma: the server\'s list adds to the client\'s and does not replace it.\n'
     '\tauto result = DefaultWhitelistedDomains();\n'
     '\tconst auto server = config.get<std::vector<QString>>(\n'
     '\t\tu"whitelisted_domains"_q,\n'
     '\t\tstd::vector<QString>());\n'
     '\tresult.insert(result.end(), server.begin(), server.end());\n'
     '\treturn result;\n'),
    # Of pluma.chat, the exact host opens without asking: the names under it
    # are the site's. HostInAnyWhitelist stays wide: it strips the tokens of
    # a foreign login, which web.pluma.chat would take.
    (CLICK_HANDLER_TYPES,
     '[[nodiscard]] bool HostInAnyWhitelist(const QString &host) {\n',
     '// pluma: the names under pluma.chat are the site\'s and ask before opening.\n'
     '[[nodiscard]] bool HostOpensWithoutAsking(\n'
     '\t\tconst QString &host,\n'
     '\t\tconst std::vector<QString> &domains) {\n'
     '\treturn !host.endsWith(u".pluma.chat"_q, Qt::CaseInsensitive)\n'
     '\t\t&& HostInDomains(host, domains);\n'
     '}\n'
     '\n'
     '[[nodiscard]] bool HostInAnyWhitelist(const QString &host) {\n'),
    (CLICK_HANDLER_TYPES,
     '\t\t|| !HostInDomains(url.host(), WhitelistedDomains(my))\n',
     '\t\t|| !HostOpensWithoutAsking(url.host(), WhitelistedDomains(my)) // pluma\n'),
    (CLICK_HANDLER_TYPES,
     '\treturn !HostInDomains(\n\t\turl.host(),\n\t\tWhitelistedDomains(session->appConfig()));\n',
     '\treturn !HostOpensWithoutAsking( // pluma\n\t\turl.host(),\n\t\tWhitelistedDomains(session->appConfig()));\n'),
    # Proxy links pasted into the proxy settings.
    (SOURCES + "/boxes/connection_box.cpp",
     "\t\t" r'R"((?:https?:\/\/[^\s]+|tg:\/\/[^\s]+|(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)\/[^\s]+))",' "\n",
     "\t\t" r'R"((?:https?:\/\/[^\s]+|tg:\/\/[^\s]+|(?:(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)|pluma\.chat)\/[^\s]+))", // pluma' "\n"),
    # The link of a sticker set pasted as the set of a group.
    (SOURCES + "/boxes/stickers_box.cpp",
     '\t\tu"telegram.dog/"_q,\n\t\tu"addstickers/"_q,\n',
     '\t\tu"telegram.dog/"_q,\n\t\tu"pluma.chat/"_q, // pluma\n\t\tu"addstickers/"_q,\n'),
    # A link to a chat dropped on a folder (a username of a profile dragged).
    (SOURCES + "/boxes/choose_filter_box.cpp",
     '\t\t} else if (text.startsWith(u"https://t.me/"_q)) {\n\t\t\ttext = text.mid(13);\n',
     '\t\t} else if (text.startsWith(u"https://t.me/"_q)) {\n\t\t\ttext = text.mid(13);\n'
     '\t\t} else if (text.startsWith(u"https://pluma.chat/"_q)) { // pluma\n\t\t\ttext = text.mid(19);\n'),
    # The links a fact check may hold.
    (SOURCES + "/chat_helpers/message_field.cpp",
     '\treturn url.startsWith(u"t.me/"_q) || url.startsWith(u"https://t.me/"_q);\n',
     '\treturn url.startsWith(u"t.me/"_q) || url.startsWith(u"https://t.me/"_q)\n'
     '\t\t|| url.startsWith(u"pluma.chat/"_q) // pluma\n'
     '\t\t|| url.startsWith(u"https://pluma.chat/"_q);\n'),
    # The search of Settings finds the username by "pluma.chat" too.
    (SOURCES + "/settings/sections/settings_information.cpp",
     '\t\t\t.keywords = { u"username"_q, u"link"_q, u"t.me"_q },\n',
     '\t\t\t.keywords = { u"username"_q, u"link"_q, u"t.me"_q, u"pluma.chat"_q }, // pluma\n'),
    # Links without a scheme ("pluma.chat/name", as the app shows a username)
    # are links in the texts the app parses itself, as "t.me/name" are.
    (TEXT_ENTITY,
     '\taddOne(QString::fromLatin1("cat"));\n',
     '\taddOne(QString::fromLatin1("cat"));\n\taddOne(QString::fromLatin1("chat")); // pluma: pluma.chat\n'),
    # The name of an invite link in its list, where upstream shows the hash
    # alone for t.me's (the server gives https://pluma.chat/+hash).
    (SOURCES + "/boxes/peers/edit_peer_invite_links.cpp",
     '\t).replace(\n\t\tu"t.me/joinchat/"_q,\n\t\tQString()\n\t);\n',
     '\t).replace(\n\t\tu"t.me/joinchat/"_q,\n\t\tQString()\n\t).replace(\n\t\tu"pluma.chat/+"_q, // pluma\n\t\tQString()\n\t);\n'),
    # The same for the invite links of a shared folder.
    (SOURCES + "/boxes/filters/edit_filter_links.cpp",
     '\t).replace(\n\t\tu"t.me/joinchat/"_q,\n\t\tQString()\n\t);\n',
     '\t).replace(\n\t\tu"t.me/joinchat/"_q,\n\t\tQString()\n\t).replace(\n\t\tu"pluma.chat/+"_q, // pluma\n\t\tQString()\n\t);\n'),
)
# The links the app builds with t.me where the server's me_url_prefix does
# not reach: (file, the text, how many). "t.me" becomes "pluma.chat" in each.
LINK_BUILDERS = (
    # The prefix of links until the server's config arrives, and when the
    # server's is not a link (ValidatedInternalLinksDomain).
    (SOURCES + "/mtproto/mtproto_config.h", 'u"https://t.me/"_q', 1),
    # The link of a language that "Share" copies.
    (SOURCES + "/boxes/language_box.cpp", 'u"https://t.me/setlanguage/"_q', 1),
    # The links of mentions and channels in the HTML of a rich message.
    (SOURCES + "/iv/iv_rich_message_html_export.cpp", 'u"https://t.me/"_q', 2),
    # The links of forum topics in service messages and the admin log: they
    # open inside, and "Copy link" copies them.
    (SOURCES + "/history/history_item.cpp", 'u"https://t.me/c/%1/%2"_q', 1),
    (VIEW_ELEMENT, 'u"https://t.me/c/%1/%2"_q', 1),
    (SOURCES + "/history/admin_log/history_admin_log_item.cpp", 'u"https://t.me/c/%1/%2"_q', 1),
    # The placeholder of the username in Settings, and the link of a new
    # managed bot's username.
    (SOURCES + "/settings/sections/settings_information.cpp", '"t.me/username"', 1),
    (SOURCES + "/boxes/peers/create_managed_bot_box.cpp", 'u"t.me/"_q + full', 1),
)
# What stays of t.me in the string literals of the sources after the edits,
# per file; a new one in an upstream update stops the patch here (look at it:
# a link the app builds, a host it recognises, or Telegram's own).
LINKS_KEPT = {
    # The hosts recognised as the app's own, beside pluma.chat (LINK_HOSTS),
    # and the user.t.me links, which become t.me/user ones inside.
    "core/local_url_handlers.cpp": 4,
    "core/click_handler_types.cpp": 2,
    "boxes/connection_box.cpp": 1,
    "boxes/stickers_box.cpp": 2,
    "boxes/choose_filter_box.cpp": 1,
    "chat_helpers/message_field.cpp": 2,
    "settings/sections/settings_information.cpp": 1,
    # The names of invite links that upstream strips: links handed out
    # before still show their hash. The admin log shows "t.me/+hash" for
    # those as it shows "pluma.chat/+hash" for Pluma's.
    "boxes/peers/edit_peer_invite_links.cpp": 2,
    "boxes/filters/edit_filter_links.cpp": 2,
    "history/admin_log/history_admin_log_item.cpp": 1,
    # A mini app's web_app_open_tg_link: its path made a t.me link that opens
    # inside and is never shown.
    "ui/chat/attach/attach_bot_webview.cpp": 1,
    # The experimental option of a favorite folder button: the links it takes.
    "window/window_filters_favorite.cpp": 1,
    # The result a bot's HTML widget gets: a word, not a link.
    "tgw/tgw_bridge.cpp": 1,
    # Telegram's own: the invoice of Premium, @premiumbot, @BotFather,
    # @stickers, none of which Pluma has.
    "settings/sections/settings_premium.cpp": 1,
    "dialogs/suggestions/suggestion_premium_grace.cpp": 1,
    "dialogs/ui/dialogs_suggestions.cpp": 1,
    "boxes/peers/create_managed_bot_box.cpp": 1,
    "boxes/sticker_set_box.cpp": 1,
}
# The hosts of Telegram and of the TON services in the string literals of the
# sources, per file, t.me aside (LINKS_KEPT): a new one in an upstream update
# stops the patch here. Reached through what the server does not serve (the
# wallet, its gifts and collectibles, ads and bot widgets), or only texts that
# never make a connection (the origin of the bot web view's shell, loaded
# locally).
EXTERNAL_HOSTS = re.compile(r"(?<![\w-])(?:[\w-]+\.)*(?:telegram\.org|telegram\.me|telegram\.dog|telegra\.ph"
                            r"|fragment\.com|toncenter\.com|tonviewer\.com)(?![\w-])")
HOSTS_KEPT = {
    # The credit of the protocol; the FAQ link is gone (rebrand()).
    "boxes/about_box.cpp": 2,
    "boxes/about_sponsored_box.cpp": 1,
    "boxes/peers/edit_peer_reactions.cpp": 1,
    # The links a user can paste as a sticker set's, recognised as t.me's are.
    "boxes/stickers_box.cpp": 4,
    # The wallet (AppConfig::walletAvailable, off) and the gifts behind it.
    "boxes/transfer_gift_box.cpp": 1,
    "core/ton_explorer_url.cpp": 1,
    "gram/api/gram_api_nft.cpp": 2,
    "wallet/wallet_collectibles.cpp": 3,
    "wallet/wallet_session.cpp": 2,
    "wallet/wallet_ton_connect.cpp": 1,
    # The domains the app treats as Telegram's own.
    "core/click_handler_types.cpp": 7,
    "core/crash_report_window.cpp": 1,
    # The fallback link of UpdateApplication, for a build without the updater.
    "core/update_checker.cpp": 1,
    "data/data_passkey_deserialize.cpp": 1,
    "export/output/export_output_html.cpp": 1,
    "history/history_item_helpers.cpp": 1,
    "iv/iv_instance.cpp": 2,
    "menu/menu_sponsored.cpp": 2,
    "ui/chat/attach/attach_bot_webview.cpp": 2,
    "ui/chat/attach/attach_bot_webview_linux_shell.cpp": 1,
}
LINK_TME = re.compile(r"(?<![\w-])t(?:\\*\.)me(?![\w-])")
LINK_PLUMA = re.compile(r"(?<![\w-])pluma(?:\\*\.)chat(?![\w-])")

# The default themes, palette "graphite and sage" (brand/palette-*.txt): the
# night theme is a zip of its colours and a 1x1 background, which the patch
# writes again; the background is the chat's, a shade below the window's.
NIGHT_THEME_SHA256 = "364fcd7288453377e16db9c733fd98699b161248bc62cc62f78d58d909951d3a"
# The file of a zipped theme that holds its colours.
THEME_COLORS = "colors.tdesktop-theme"
NIGHT_COLORS, NIGHT_BACKGROUND = THEME_COLORS, "background.png"
NIGHT_WALLPAPER = (0x0F, 0x11, 0x0F)

# The theme tiles of Settings > Chat Settings and the base colour of the
# accent picker, which recolours what is near it: the Pluma accent; the tile
# of Classic shows the default wallpaper (task 118).
EMBEDDED_CLASSIC = ("""\
			EmbeddedType::Default,
			qColor("9bd494"),
			qColor("eaffdc"),
			qColor("ffffff"),
			qColor("eaffdc"),
			qColor("ffffff"),
			name(tr::lng_settings_theme_classic),
			QString(),
			qColor("40a7e3")
""", """\
			EmbeddedType::Default,
			qColor("a3b8a4"), // pluma: the default wallpaper's (task 118)
			qColor("e3eae2"),
			qColor("ffffff"),
			qColor("e3eae2"),
			qColor("ffffff"),
			name(tr::lng_settings_theme_classic),
			QString(),
			qColor("5b7a5e") // pluma: the accent of brand/palette-day.txt
""")
EMBEDDED_NIGHT = ("""\
			EmbeddedType::Night,
			qColor("485761"),
			qColor("5ca7d4"),
			qColor("6b808d"),
			qColor("6b808d"),
			qColor("5ca7d4"),
			name(tr::lng_settings_theme_tinted),
			":/gui/night.tdesktop-theme",
			qColor("5288c1")
""", """\
			EmbeddedType::Night,
			qColor("3a423a"),
			qColor("7fa082"),
			qColor("5f685f"),
			qColor("5f685f"),
			qColor("7fa082"),
			name(tr::lng_settings_theme_tinted),
			":/gui/night.tdesktop-theme",
			qColor("9dbb9f") // pluma: the accent of brand/palette-night.txt
""")
# When the user picks an accent for the night theme, the text on what the
# accent fills keeps its contrast: Pluma's text there is dark, so a dark
# accent turns it white.
NIGHT_CONTRAST = ("""\
		result.keepContrast = base::flat_map<QLatin1String, Pair>{ {
			//{ qstr("windowFgActive"), Pair{ cColor("5288c1"), cColor("17212b") } }, // windowBgActive
			{ qstr("activeButtonFg"), Pair{ cColor("2f6ea5"), cColor("17212b") } }, // activeButtonBg
			{ qstr("profileVerifiedCheckFg"), Pair{ cColor("5288c1"), cColor("17212b") } }, // profileVerifiedCheckBg
			{ qstr("overviewCheckFgActive"), Pair{ cColor("5288c1"), cColor("17212b") } }, // overviewCheckBgActive
			{ qstr("historyFileInIconFg"), Pair{ cColor("3f96d0"), cColor("182533") } }, // msgFileInBg, msgInBg
			{ qstr("historyFileInIconFgSelected"), Pair{ cColor("6ab4f4"), cColor("2e70a5") } }, // msgFileInBgSelected, msgInBgSelected
			{ qstr("historyFileInRadialFg"), Pair{ cColor("3f96d0"), cColor("182533") } }, // msgFileInBg, msgInBg
			{ qstr("historyFileInRadialFgSelected"), Pair{ cColor("6ab4f4"), cColor("2e70a5") } }, // msgFileInBgSelected, msgInBgSelected
			{ qstr("historyFileOutIconFg"), Pair{ cColor("4c9ce2"), cColor("2b5278") } }, // msgFileOutBg, msgOutBg
			{ qstr("historyFileOutIconFgSelected"), Pair{ cColor("58abf3"), cColor("2e70a5") } }, // msgFileOutBgSelected, msgOutBgSelected
			{ qstr("historyFileOutRadialFg"), Pair{ cColor("4c9ce2"), cColor("2b5278") } }, // msgFileOutBg, msgOutBg
			{ qstr("historyFileOutRadialFgSelected"), Pair{ cColor("58abf3"), cColor("2e70a5") } }, // msgFileOutBgSelected, msgOutBgSelected
		} };
""", """\
		// pluma: the night colours of brand/palette-night.txt.
		result.keepContrast = base::flat_map<QLatin1String, Pair>{ {
			{ qstr("activeButtonFg"), Pair{ cColor("9dbb9f"), cColor("ffffff") } }, // activeButtonBg
			{ qstr("profileVerifiedCheckFg"), Pair{ cColor("9dbb9f"), cColor("ffffff") } }, // profileVerifiedCheckBg
			{ qstr("overviewCheckFgActive"), Pair{ cColor("9dbb9f"), cColor("ffffff") } }, // overviewCheckBgActive
			{ qstr("historyFileInIconFg"), Pair{ cColor("9dbb9f"), cColor("ffffff") } }, // msgFileInBg
			{ qstr("historyFileInIconFgSelected"), Pair{ cColor("b2ceb4"), cColor("ffffff") } }, // msgFileInBgSelected
			{ qstr("historyFileInRadialFg"), Pair{ cColor("9dbb9f"), cColor("ffffff") } }, // msgFileInBg
			{ qstr("historyFileInRadialFgSelected"), Pair{ cColor("b2ceb4"), cColor("ffffff") } }, // msgFileInBgSelected
			{ qstr("historyFileOutIconFg"), Pair{ cColor("9dbb9f"), cColor("ffffff") } }, // msgFileOutBg
			{ qstr("historyFileOutIconFgSelected"), Pair{ cColor("b2ceb4"), cColor("ffffff") } }, // msgFileOutBgSelected
			{ qstr("historyFileOutRadialFg"), Pair{ cColor("9dbb9f"), cColor("ffffff") } }, // msgFileOutBg
			{ qstr("historyFileOutRadialFgSelected"), Pair{ cColor("b2ceb4"), cColor("ffffff") } }, // msgFileOutBgSelected
		} };
""")
# The tiles of Day and Night (task 118, the owner's decision of 2026-11-21),
# as those of Classic and Tinted: Day's background is the one-colour
# background of its theme (DAY_NIGHT_BACKGROUNDS), its bubbles Classic's;
# Night's greys and its accent take what Tinted's took. The accent the
# picker of each starts from is its palette's.
EMBEDDED_DAY = ("""\
			EmbeddedType::DayBlue,
			qColor("7ec4ea"),
			qColor("d7f0ff"),
			qColor("ffffff"),
			qColor("d7f0ff"),
			qColor("ffffff"),
			name(tr::lng_settings_theme_day),
			":/gui/day-blue.tdesktop-theme",
			qColor("40a7e3")
""", """\
			EmbeddedType::DayBlue,
			qColor("8fa992"), // pluma: the theme's background (task 118)
			qColor("e3eae2"),
			qColor("ffffff"),
			qColor("e3eae2"),
			qColor("ffffff"),
			name(tr::lng_settings_theme_day),
			":/gui/day-blue.tdesktop-theme",
			qColor("5b7a5e") // pluma: the accent of brand/palette-day.txt
""")
EMBEDDED_NIGHT_GREEN = ("""\
			EmbeddedType::NightGreen,
			qColor("485761"),
			qColor("6b808d"),
			qColor("6b808d"),
			qColor("6b808d"),
			qColor("75bfb5"),
			name(tr::lng_settings_theme_night),
			":/gui/night-green.tdesktop-theme",
			qColor("3fc1b0")
""", """\
			EmbeddedType::NightGreen,
			qColor("3a423a"), // pluma: Tinted's greys and accent (task 118)
			qColor("5f685f"),
			qColor("5f685f"),
			qColor("5f685f"),
			qColor("7fa082"),
			name(tr::lng_settings_theme_night),
			":/gui/night-green.tdesktop-theme",
			qColor("9dbb9f") // pluma: the accent of brand/palette-night.txt
""")
# Night takes Tinted's colours where the accent picker keeps the text on the
# accent readable, so it keeps it as Tinted does (NIGHT_CONTRAST).
NIGHT_GREEN_CONTRAST = ("""\
	case EmbeddedType::NightGreen:
		result.keepContrast = base::flat_map<QLatin1String, Pair>{ {
			//{ qstr("windowFgActive"), Pair{ cColor("3fc1b0"), cColor("282e33") } }, // windowBgActive, windowBg
			{ qstr("activeButtonFg"), Pair{ cColor("2da192"), cColor("282e33") } }, // activeButtonBg, windowBg
			{ qstr("profileVerifiedCheckFg"), Pair{ cColor("3fc1b0"), cColor("282e33") } }, // profileVerifiedCheckBg, windowBg
			{ qstr("overviewCheckFgActive"), Pair{ cColor("3fc1b0"), cColor("282e33") } }, // overviewCheckBgActive
""", """\
	case EmbeddedType::NightGreen:
		// pluma: the night colours of brand/palette-night.txt (task 118).
		result.keepContrast = base::flat_map<QLatin1String, Pair>{ {
			{ qstr("activeButtonFg"), Pair{ cColor("9dbb9f"), cColor("ffffff") } }, // activeButtonBg
			{ qstr("profileVerifiedCheckFg"), Pair{ cColor("9dbb9f"), cColor("ffffff") } }, // profileVerifiedCheckBg
			{ qstr("overviewCheckFgActive"), Pair{ cColor("9dbb9f"), cColor("ffffff") } }, // overviewCheckBgActive
""")
# The accent picker moves the colours within 15 degrees of hue of a theme's
# accent (FollowsAccent) but the keys it ignores, among them most of the
# Premium palette. Pluma's Premium palette is sage, as the accents are, so
# the rest of it is ignored too and stays as brand/palette-day.txt has it.
PREMIUM_IGNORED = ("""\
	qstr("premiumIconBg1"),
	qstr("premiumIconBg2"),
} };
""", """\
	qstr("premiumIconBg1"),
	qstr("premiumIconBg2"),
	// pluma: the rest of the Premium palette, sage as the accents (task 118).
	qstr("premiumIconBg3"),
	qstr("stickerPanPremium1"),
	qstr("stickerPanPremium2"),
} };
""")
# The 3D star of the Premium screens on their gradient: white with a light
# shade of Telegram's blue, Pluma's light sage (msgOutBg of
# brand/palette-day.txt); its other colours follow the Premium palette.
PREMIUM_STAR = (SOURCES + "/ui/effects/premium_top_bar.cpp",
                "\t\t\t\t\tQColor(255, 255, 255),\n\t\t\t\t\tQColor(0xE3, 0xEC, 0xFA));\n",
                "\t\t\t\t\tQColor(255, 255, 255),\n"
                "\t\t\t\t\tQColor(0xE3, 0xEA, 0xE2)); // pluma: palette-day's msgOutBg (task 118)\n")
# Telegram's Premium palette (colors.palette), in no theme of Pluma's.
TELEGRAM_PREMIUM = ("55a5ff", "a767ff", "db5c9d", "f38926", "e44456", "4acd43", "5a99ff", "45b9f3")
PREMIUM_KEYS = re.compile(r"premium(?:ButtonBg|IconBg)\d|stickerPanPremium\d")
# A built-in theme the user chose is saved with its colours and read back
# from the saved copy (InitializeFromSaved, window_theme.cpp): Day and Night
# chosen in a build with Telegram's colours would keep them. A saved built-in
# theme whose file the build carries differently is read from the build's
# file again; the colorizer of the accent chosen for it applies as before.
SAVED_BUILT_IN_THEME = (SOURCES + "/window/themes/window_theme.cpp",
                        "bool InitializeFromSaved(Saved &&saved) {\n"
                        "\tif (saved.object.content.size() < 4) {\n",
                        "bool InitializeFromSaved(Saved &&saved) {\n"
                        "\t// pluma: a built-in theme saved by an older build takes the\n"
                        "\t// colours of this one; Day and Night were Telegram's (task 118).\n"
                        "\tif (saved.object.pathAbsolute.startsWith(u\":/gui/\"_q)) {\n"
                        "\t\tauto file = QFile(saved.object.pathAbsolute);\n"
                        "\t\tif (file.open(QIODevice::ReadOnly)) {\n"
                        "\t\t\tauto content = file.readAll();\n"
                        "\t\t\tif (!content.isEmpty() && content != saved.object.content) {\n"
                        "\t\t\t\tsaved.object.content = std::move(content);\n"
                        "\t\t\t\tsaved.cache = Cached();\n"
                        "\t\t\t}\n"
                        "\t\t}\n"
                        "\t}\n"
                        "\tif (saved.object.content.size() < 4) {\n")
# The circle under the mark in the centre of QR codes (sign-in, proxy).
QR_COLORS = ((INTRO_QR, "\treturn QColor(0x40, 0xA7, 0xE3); // Default windowBgActive.\n",
              "\treturn QColor(0x5B, 0x7A, 0x5E); // pluma: the default windowBgActive.\n"),
             (CONNECTION_BOX, "\treturn QColor(0x40, 0xA7, 0xE3);\n",
              "\treturn QColor(0x5B, 0x7A, 0x5E); // pluma: the default windowBgActive.\n"))

# People's identity colours. Telegram gives every user and chat one of seven
# colours by its id (Ui::DecideColorIndex, id % 7: 0 red, 1 orange, 2 violet,
# 3 green, 4 cyan, 5 blue, 6 pink) for its letter avatar, a gradient from the
# first colour at the top to the second (Ui::EmptyUserpic), its name in groups
# and the bars of its replies and link previews
# (Ui::ChatStyle::computeColorIndexValues). Each colour has the palette keys
# of a slot N, historyPeerN* (Ui::ColorIndexToPaletteIndex: blue is slot 4,
# cyan slot 7), which every theme defines and the accent picker leaves as they
# are (kColorizeIgnoredKeys in window_themes_embedded.cpp). Blue becomes the
# palette's sage and cyan a teal without Telegram's blue, in every theme of
# the app; cyan names in the dark themes take the teal Telegram's Android app
# shows at night (Telegram's own here, #62d4e3 and #57c9e0, lean to blue).
# The other five stay
# Telegram's, and so do the colours from 7 up, whose names and bars the server
# colours (help.getPeerColors). What draws the blue or cyan slot as a plain
# colour takes these keys and follows them; so do folder tags, in the second
# colour of their slot (dialogs_inner_widget.cpp, edit_filter_box.cpp). Blue:
# the session icons of Settings > Devices for Windows, macOS and the rest
# (settings_active_sessions.cpp), the placeholder of a photo to choose
# (userpic_button.cpp), the picture of a shared folder link
# (filter_link_header.cpp), the icons of Contacts and Not archived among the
# chats of a folder (edit_filter_chats_list.cpp), the giveaway icon and badge
# in the list of boosts (statistics.style,
# info_statistics_list_controllers.cpp), and, in Day, Night and the bases,
# whose historyPeerSavedMessagesBg2 (and the day base's
# historyPeerSavedMessagesBg) refer to the blue slot, the avatars of Saved
# Messages, Replies, My Notes and the currency of a gift transfer
# (empty_userpic.cpp) and of a search of posts in the history of Stars
# (credits_graphics.cpp). Cyan: the session icons of iPhone and iPad, the App
# Store in the history of Stars (credits_graphics.cpp), the icons of
# Non-contacts and Read among the chats of a folder, and what
# st::colorIndexBlue draws, which is 4, Telegram's cyan, despite its name
# (color_indices.style): the tag "+N" of more folders
# (dialogs_inner_widget.cpp), the rows of the list of boosts
# (info_statistics_list_controllers.cpp), the giveaway to chosen users
# (giveaway_type_row.cpp), the bar of a sponsored message without a colour
# (sponsored_message_bar.cpp).
# As (key, Telegram's value in every theme or None for each theme's own
# (IDENTITY_THEMES), Pluma's in the light themes, in the dark themes or None
# to keep Telegram's).
IDENTITY_COLORS = (
    ("historyPeer4NameFg", None, "#4f6e52", "#9dbb9f"),
    ("historyPeer4UserpicBg", "#5caffa", "#7fa082", "#7fa082"),
    ("historyPeer4UserpicBg2", "#408acf", "#5b7a5e", "#5b7a5e"),
    ("historyPeer7NameFg", None, "#1f8a80", "#53ccc6"),
    ("historyPeer7UserpicBg", "#5bcbe3", "#5bcbc4", "#5bcbc4"),
    ("historyPeer7UserpicBg2", "#359ad4", "#2c9c98", "#2c9c98"),
)
# The themes that define them, as {theme: (dark, Telegram's names of blue and
# cyan there)}: the palette compiled in (Classic, and the colours a theme
# leaves out), the default dark theme (Tinted), Day and Night, and the bases
# of chat themes (Window::Theme::PreparePaletteCallback).
IDENTITY_THEMES = {
    PALETTE: (False, {"historyPeer4NameFg": "windowActiveTextFg", "historyPeer7NameFg": "#2996ad"}),
    NIGHT_THEME: (True, {"historyPeer4NameFg": "#65bdf3", "historyPeer7NameFg": "#62d4e3"}),
    DAY_BLUE_THEME: (False, {"historyPeer4NameFg": "windowActiveTextFg", "historyPeer7NameFg": "#2996ad"}),
    NIGHT_GREEN_THEME: (True, {"historyPeer4NameFg": "#68c7f3", "historyPeer7NameFg": "#57c9e0"}),
    DAY_BASE_THEME: (False, {"historyPeer4NameFg": "windowActiveTextFg", "historyPeer7NameFg": "#2996ad"}),
    NIGHT_BASE_THEME: (True, {"historyPeer4NameFg": "#65bdf3", "historyPeer7NameFg": "#62d4e3"}),
}
# The zipped themes of Telegram's, with the SHA-256 of the pinned upstream's
# file: the patch writes their colours again (people's, BASE_TABLES,
# DAY_NIGHT_TABLES) and keeps the rest of the zip as it is, but the
# backgrounds of DAY_NIGHT_BACKGROUNDS.
TELEGRAM_THEMES = {
    DAY_BLUE_THEME: "4ae75620a0aac54b79604e17ed4406556f90b4f15143bf1a099b74fac12e3bb3",
    NIGHT_GREEN_THEME: "059752f44c98a2be714799a7d3aa89b17dc3a7587f5619ed502a73b988641d0d",
    DAY_BASE_THEME: "3e32484edd81fbebfa1725847737709d7b4b288561aa466566d8069bc288829b",
    NIGHT_BASE_THEME: "ca675f580b40f8ecfb1d581f29ebd777c03eab4c27821251a369ed16f6f5cb5d",
}
# The bases of chat themes (themes a chat takes from the server, and the
# previews of wallpapers by day and by night): PreparePaletteCallback
# (window_themes_embedded.cpp 453-479) loads them with a colorizer from the
# accent of Classic or Tinted, which moves only the colours within 15 degrees
# of hue of that accent (ColorizerFrom 220-231, FollowsAccent 202-215). Pluma's
# accents are sage, so the bases take Pluma's palette too: every key of
# brand/palette-day.txt (the day base) and brand/palette-night.txt (the night
# base) the base sets takes the table's Pluma value, the base's own value
# pinned by the SHA-256 of TELEGRAM_THEMES, and the night base's own blues
# that the tables leave out take what Tinted has there (task 118). As {base:
# (table, (key, the base's value, Pluma's))}.
BASE_TABLES = {
    DAY_BASE_THEME: ("palette-day.txt", ()),
    NIGHT_BASE_THEME: ("palette-night.txt", (("msgOutDateFgSelected", "#c2e4ffad", "#ffffff"),
                                             ("msgFileThumbLinkInFg", "#4aabf5", "lightButtonFg"))),
}
# The built-in themes Day and Night of Settings > Chat Settings take Pluma's
# palettes as the bases do (task 118, the owner's decision of 2026-11-21):
# Day the day table, Night the night table, each key the theme sets. What
# the tables leave of Telegram's accent takes what Classic or Tinted has
# there: in Day the service bubbles over its background (Classic's), the
# colours of links and outgoing media (the palette's references), two keys
# upstream no longer reads (historySystemBg, msgFileOutBgOver); in Night the
# text of the unread bar in its teal (the accent text). The rest of each
# theme, its greys and its colours of file types, stays its own. As
# BASE_TABLES.
DAY_NIGHT_TABLES = {
    DAY_BLUE_THEME: ("palette-day.txt", (("msgServiceBg", "#00518059", "#517c417f"),
                                         ("msgServiceBgSelected", "#62afdda2", "#96b38ba2"),
                                         ("msgFileThumbLinkInFg", "#168acd", "lightButtonFg"),
                                         ("mediaOutFg", "#80a3bd", "msgOutDateFg"),
                                         ("mediaOutFgSelected", "#5f8fb3", "msgOutDateFgSelected"),
                                         ("historySystemBg", "#89a0b47f", "msgServiceBg"),
                                         ("msgFileOutBgOver", "#4eade3", "msgFileOutBg"))),
    NIGHT_GREEN_THEME: ("palette-night.txt", (("historyUnreadBarFg", "#3cd3bf", "windowActiveTextFg"),)),
}
# Day and Night carry a background of one colour (background.png, 1x1):
# Telegram's blue #74b4e0 in Day takes a sage of Classic's default wallpaper
# (UI_POLISH_EDITS), Night's #18191d the background of Tinted.
DAY_NIGHT_BACKGROUNDS = {DAY_BLUE_THEME: (0x8F, 0xA9, 0x92), NIGHT_GREEN_THEME: NIGHT_WALLPAPER}
# The HTML export draws a letter avatar in one colour, the class userpic1 to
# userpic8 by slot (export_output_html.cpp), from the export's style.css:
# Telegram's colours there lie near the middle of the app's gradient
# (#4f9cd9 for #5caffa to #408acf). Blue and cyan take the middle of Pluma's
# gradients (#6d8d70, #44b4ae); the media icons that shared their rules keep
# Telegram's colours. As (the pinned upstream's rule, the slot).
EXPORT_USERPICS = (
    (".color_blue,\n.userpic4,\n.media_audio_file .fill,\n.media_voice_message .fill {\n"
     "    background-color: #4f9cd9;\n}\n", 4),
    (".color_sea,\n.userpic7,\n.media_location .fill,\n.media_video .fill {\n"
     "    background-color: #47bcd1;\n}\n", 7),
)

# Telegram's accent blues, in no default colour of Pluma's (verify()).
TELEGRAM_BLUES = ("40a7e3", "419fd9", "39a5db", "2095d0", "37a1de", "54c3f3", "5288c1", "6ab3f3", "2f6ea5",
                  "4082bc", "2b5278", "6ab2f2", "72bcfd", "64b9fa", "5eb5f7")
# Keys of the default themes that may stay blue (verify()): file type
# colours and the statistics palette; calls (CALL_COLORS) and Premium
# (brand/palette-day.txt, task 118) are Pluma's.
KEPT_BLUE = re.compile(r"msgFile1\w*|mediaviewFileBlueCornerFg|settingsIconBg[45]|statisticsChart\w+")
# The verified badge, Telegram's rosette with a check, in the default themes
# (verify()): the rosette in the accent and the check in the colour of text on
# it, as Telegram draws it in the accent of its theme (colors.palette refers
# the keys to windowBgActive and windowFgActive); in the chosen row of the
# chat list the rosette is white with the check in the row's colour. Every
# place that draws it takes these keys: the chat list, the chat's top bar,
# lists of people and search (dialogs.style, peer_list_box.cpp), the profile
# and Settings (info.style, settings.style), the box of a bot's web app
# (attach_bot_webview.cpp). Day, Night and the bases take Pluma's palettes
# (task 118), and the badge follows their accent. As {key: (Classic,
# Tinted)}.
VERIFIED_BADGE = {
    "dialogsVerifiedIconBg": ("#5b7a5e", "#9dbb9f"),
    "dialogsVerifiedIconFg": ("#ffffff", "#131513"),
    "dialogsVerifiedIconBgOver": ("#5b7a5e", "#9dbb9f"),
    "dialogsVerifiedIconFgOver": ("#ffffff", "#131513"),
    "dialogsVerifiedIconBgActive": ("#ffffff", "#ffffff"),
    "dialogsVerifiedIconFgActive": ("#5b7a5e", "#2c3a2d"),
    "profileVerifiedCheckBg": ("#5b7a5e", "#9dbb9f"),
    "profileVerifiedCheckFg": ("#ffffff", "#131513"),
}
# The icons of the badge in the styles of the sources, with their colour. A
# profile with a colour of its own (a collectible, a profile colour) draws it
# on that colour, white with the check in the profile's colour
# (infoColoredPeerBadge, info_profile_top_bar.cpp), as Telegram does.
VERIFIED_ICON = re.compile(r'"[\w/]*_verified_(?:star|check)"\s*,\s*([^\s,}]+)')
VERIFIED_ON_COVER = ("groupCallMembersFg", SOURCES + "/info/profile/info_profile_top_bar.style")


def load_table(path):
    """The lines "key: upstream value -> Pluma value" of a brand table."""
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, rest = line.partition(": ")
        old, arrow, new = rest.partition(" -> ")
        if not sep or not arrow or not re.fullmatch(r"[A-Za-z0-9_]+", key) or not old or not new:
            raise PatchError(f"{path.name}:{n}: expected 'key: upstream value -> Pluma value'")
        rows.append((key, old, new))
    if len({key for key, _, _ in rows}) != len(rows):
        raise PatchError(f"{path.name}: a key is there twice")
    return rows


def recolor(text, rows, where):
    """The colours of a palette or theme with every "key: old;" of rows made
    "key: new;", and the keys with old "-" added."""
    text = "\n" + text
    for key, old, new in rows:
        if old == "-":
            if re.search(rf"^{key}:", text, re.M):
                raise PatchError(f"{where}: {key} is there already; upstream added it")
            text += f"{key}: {new}; // pluma\n"
            continue
        line = f"\n{key}: {old};"
        if text.count(line) != 1:
            raise PatchError(f"{where}: {text.count(line)} occurrences of {line.strip()!r}, expected 1; "
                             "upstream changed the colour")
        text = text.replace(line, f"\n{key}: {new};")
    return text[1:]


def palette_values(text):
    """{key: value} of a palette or theme, the value as written."""
    return dict(re.findall(r"^([A-Za-z0-9_]+):\s*([^;]*?)\s*;", text, re.M))


def night_colors(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.namelist() != [NIGHT_COLORS, NIGHT_BACKGROUND]:
                raise PatchError(f"{NIGHT_THEME}: holds {z.namelist()}")
            return z.read(NIGHT_COLORS).decode("utf-8")
    except zipfile.BadZipFile:
        raise PatchError(f"{NIGHT_THEME}: not a zip")


def png_1x1(rgb):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0" + bytes(rgb), 9)) + chunk(b"IEND", b""))


def theme_zip(files):
    """A zipped theme of (name, data), the same for the same files."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, data)
    return out.getvalue()


def night_theme(colors):
    """The night theme's zip, the same for the same colours."""
    return theme_zip(((NIGHT_COLORS, colors.encode("utf-8")), (NIGHT_BACKGROUND, png_1x1(NIGHT_WALLPAPER))))


def zipped_colors(data, where):
    """The colours of a zipped theme."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.namelist().count(THEME_COLORS) != 1:
                raise PatchError(f"{where}: holds {z.namelist()}")
            return z.read(THEME_COLORS).decode("utf-8")
    except zipfile.BadZipFile:
        raise PatchError(f"{where}: not a zip")


def with_colors(data, colors, background=None):
    """A zipped theme with other colours, and another background.png if
    given, its other files as they were."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if background is not None and NIGHT_BACKGROUND not in z.namelist():
            raise PatchError(f"{THEME_COLORS}: the theme holds {z.namelist()}, no {NIGHT_BACKGROUND}")
        return theme_zip([(name, colors.encode("utf-8") if name == THEME_COLORS
                           else background if name == NIGHT_BACKGROUND and background is not None
                           else z.read(name))
                          for name in z.namelist()])


def identity(text, theme):
    """The colours of a theme of IDENTITY_THEMES with people's blue and cyan
    of IDENTITY_COLORS. Each key must hold Telegram's value; a fallback after
    "|" stays."""
    dark, names = IDENTITY_THEMES[theme]
    for key, telegram, on_light, on_dark in IDENTITY_COLORS:
        old, new = telegram or names[key], on_dark if dark else on_light
        line = re.compile(rf"^{key}: {re.escape(old)}((?: \| [A-Za-z0-9_]+)?;)", re.M)
        found = len(line.findall(text))
        if found != 1:
            raise PatchError(f"{theme}: {found} occurrences of '{key}: {old};', expected 1; "
                             "upstream changed the colour")
        if new:
            text = line.sub(lambda m: f"{key}: {new}{m.group(1)}", text)
    return text


def theme_tables():
    """The zipped themes that take Pluma's palettes: the bases of chat themes
    and Day and Night."""
    return {**BASE_TABLES, **DAY_NIGHT_TABLES}


def base_rows(colors, theme):
    """The rows of a theme of theme_tables() as recolor() takes them: each
    row of its table whose key the theme sets, from the theme's own value, a
    new key added where the theme has none, and the theme's own rows."""
    table, own = theme_tables()[theme]
    values = palette_values(colors)
    rows = []
    for key, old, new in load_table(BRAND / table):
        if key in values:
            rows.append((key, values[key], new))
        elif old == "-":
            rows.append((key, old, new))
    for key, old, new in own:
        if values.get(key) != old:
            raise PatchError(f"{theme}: {key} is {values.get(key)}, not {old}; upstream changed the colour")
        rows.append((key, old, new))
    return rows


def middle(a, b):
    """The colour halfway between two #rrggbb."""
    return "#" + "".join(f"{(int(a[i:i + 2], 16) + int(b[i:i + 2], 16) + 1) // 2:02x}" for i in (1, 3, 5))


def export_userpic(slot):
    """The colour of the export's letter avatars of a slot: the middle of
    Pluma's gradient."""
    light = {key: value for key, _, value, _ in IDENTITY_COLORS}
    return middle(light[f"historyPeer{slot}UserpicBg"], light[f"historyPeer{slot}UserpicBg2"])


def lang_entries(text):
    entries = list(LANG_ENTRY.finditer(text))
    lines = sum(1 for line in text.split("\n") if line.startswith('"'))
    if len(entries) != lines:
        raise PatchError(f"{LANG}: {lines - len(entries)} entries in a form the patch does not read")
    return entries


def name_telegram(value, name):
    """value with every "Telegram" outside its links naming name, and how
    many there were."""
    out, count, pos = [], 0, 0
    for m in [*LANG_LINK.finditer(value), None]:
        plain = value[pos:m.start() if m else len(value)]
        count += plain.count("Telegram")
        out.append(plain.replace("Telegram Desktop", name).replace("Telegram", name))
        if m:
            out.append(m.group(0))
            pos = m.end()
    return "".join(out), count


def lang_counts(text):
    """{key: how many "Telegram" outside links} of a lang.strings, in its
    order, LANG_KEEP aside."""
    result = {}
    for m in lang_entries(text):
        if m["key"] not in LANG_KEEP:
            count = name_telegram(m["value"], "")[1]
            if count:
                result[m["key"]] = count
    return result


def load_strings():
    result = {}
    path = BRAND / "strings.txt"
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.fullmatch(r"([A-Za-z0-9_#]+) ([1-9][0-9]*)", line)
        if not m or m.group(1) in result:
            raise PatchError(f"{path.name}:{n}: expected 'key count', each key once")
        result[m.group(1)] = int(m.group(2))
    return result


def rebrand(tree, c):
    """The brand of Pluma (task 017 of the server repository)."""
    name = c.app_name

    # The texts: the built-in English and the places in the code.
    text = tree.read(LANG)
    found, expected = lang_counts(text), load_strings()
    if found != expected:
        def keys(ks):
            return ", ".join(sorted(ks)[:5]) or "none"
        changed = {k for k in set(found) & set(expected) if found[k] != expected[k]}
        raise PatchError(f"{LANG}: the strings that name Telegram are not those of brand/strings.txt "
                         f"(new: {keys(set(found) - set(expected))}; gone: {keys(set(expected) - set(found))}; "
                         f"changed: {keys(changed)}); look at them and write the table again "
                         "(patch.py --strings)")
    for key, value in LANG_KEEP.items():
        tree.expect(LANG, f'"{key}" = "{value}";\n')

    def entry(m):
        if m["key"] in LANG_KEEP:
            return m.group(0)
        head = m.group(0)[:m.start("value") - m.start()]
        return head + name_telegram(m["value"], name)[0] + '";'
    tree.write(LANG, LANG_ENTRY.sub(entry, text))
    for rel, old, new, count in CODE_NAMES:
        tree.replace(rel, old, new.replace("{name}", name), count=count)

    # plm:// in place of tg://.
    for rel, count in SCHEME_FILES.items():
        tree.replace(f"{SOURCES}/{rel}", "tg://", "plm://", count=count)
    tree.replace_body(APPLICATION, "void Application::RegisterUrlScheme() {\n", "\n}\n",
                      REGISTER_URL_SCHEME.replace("{name}", name),
                      must_contain=('.protocol = u"tg"_q', '.protocol = u"tonsite"_q', '.protocol = u"ton"_q',
                                    'u"Telegram Link"_q'))
    tree.replace(TEXT_ENTITY, '\taddOne(QString::fromLatin1("tg")); // local urls\n',
                 '\taddOne(QString::fromLatin1("plm")); // local urls (pluma)\n')
    tree.replace(QTHELP_URL, '\t\t|| equals(qstr("tg"))\n', '\t\t|| equals(qstr("plm")) // pluma\n')
    for rel, old, new in SCHEME_LISTS:
        tree.replace(rel, old, new)

    # The icons.
    for rel, sha256 in ASSETS:
        if hashlib.sha256(tree.read_bytes(rel)).hexdigest() != sha256:
            raise PatchError(f"{rel}: not the pinned upstream's file; upstream changed it (brand/render.sh)")
        tree.write_bytes(rel, (BRAND / "tree" / rel).read_bytes())

    # The colours: the light palette compiled in with the Premium palette,
    # the night theme, Day and Night and the bases of chat themes, the theme
    # tiles and the accent picker, the QR codes, the Premium star; people's
    # blue and cyan in every theme and in the export.
    palette = recolor(tree.read(PALETTE), load_table(BRAND / "palette-day.txt"), PALETTE)
    tree.write(PALETTE, identity(palette, PALETTE))
    data = tree.read_bytes(NIGHT_THEME)
    if hashlib.sha256(data).hexdigest() != NIGHT_THEME_SHA256:
        raise PatchError(f"{NIGHT_THEME}: not the pinned upstream's theme; upstream changed it")
    colors = recolor(night_colors(data), load_table(BRAND / "palette-night.txt"), f"{NIGHT_THEME}: {NIGHT_COLORS}")
    tree.write_bytes(NIGHT_THEME, night_theme(identity(colors, NIGHT_THEME)))
    for rel, sha256 in TELEGRAM_THEMES.items():
        data = tree.read_bytes(rel)
        if hashlib.sha256(data).hexdigest() != sha256:
            raise PatchError(f"{rel}: not the pinned upstream's theme; upstream changed it")
        colors = zipped_colors(data, rel)
        if rel in theme_tables():
            colors = recolor(colors, base_rows(colors, rel), f"{rel}: {THEME_COLORS}")
        background = DAY_NIGHT_BACKGROUNDS.get(rel)
        tree.write_bytes(rel, with_colors(data, identity(colors, rel),
                                          png_1x1(background) if background else None))
    for old, slot in EXPORT_USERPICS:
        tree.replace(EXPORT_CSS, old, old.replace(f"\n.userpic{slot},", "")
                     + f".userpic{slot} {{\n    background-color: {export_userpic(slot)}; /* pluma */\n}}\n")
    for old, new in (EMBEDDED_CLASSIC, EMBEDDED_DAY, EMBEDDED_NIGHT, EMBEDDED_NIGHT_GREEN, NIGHT_CONTRAST,
                     NIGHT_GREEN_CONTRAST, PREMIUM_IGNORED):
        tree.replace(EMBEDDED_THEMES, old, new)
    for rel, old, new in (PREMIUM_STAR, SAVED_BUILT_IN_THEME):
        tree.replace(rel, old, new)
    for rel, old, new in QR_COLORS:
        tree.replace(rel, old, new)

    # The service notifications account is drawn as any other: by its photo,
    # which the server gives it (pluma-admin service-photo), and by its
    # letter until the photo loads. Upstream draws the app logo meanwhile,
    # and the list of chats keeps that logo cached over the photo once it
    # loads (its cache is redrawn only after a letter).
    tree.replace(DATA_PEER, "\t} else if (isNotificationsUser()) {\n"
                            "\t\tstatic auto result = Window::LogoNoMargin().scaledToWidth(\n"
                            "\t\t\tkUserpicSize,\n\t\t\tQt::SmoothTransformation);\n\t\treturn &result;\n\t}\n",
                 "\t}\n\t// pluma: no logo in place of the service account's photo, which\n"
                 "\t// the server gives it; the list kept the logo over the photo.\n")

    # Ways into Telegram's own services, which Pluma users do not have: the
    # FAQ, Telegram Features and Ask a Question in Settings (the support
    # account is Telegram's: help.getSupport), the FAQ in the login screen's
    # settings and in the about box, the link of the main menu's footer to
    # desktop.telegram.org, and the "Help" of a banned phone number, which
    # wrote to Telegram's login@stel.com.
    tree.replace_body(SETTINGS_MAIN, "void BuildHelpSection(SectionBuilder &builder) {\n", "\n}\n",
                      "\t// pluma: no FAQ, Telegram Features or Ask a Question: they lead to\n"
                      "\t// Telegram's pages and support.\n"
                      "\tQ_UNUSED(builder);",
                      must_contain=("OpenFaq(controller);", "OpenFeatures(controller);",
                                    "OpenAskQuestionConfirm(controller);"))
    for old, new in HELP_ROUTES:
        tree.replace(DEEP_LINKS_SETTINGS, old, new)
    tree.replace(*HELP_LOGOUT)
    tree.replace(SETTINGS_INTRO, "\tUi::AddDivider(result);\n\tUi::AddSkip(result);\n\n"
                                 "\tAddButtonWithIcon(\n\t\tresult,\n\t\ttr::lng_settings_faq(),\n"
                                 "\t\tst::settingsButtonNoIcon\n\t)->addClickHandler([] {\n"
                                 "\t\tOpenFaq(nullptr);\n\t});\n",
                 "\t// pluma: no FAQ, which is Telegram's.\n")
    tree.replace_block(ABOUT_BOX, "rpl::producer<TextWithEntities> Text3() {\n", "}\n\n", "",
                       must_contain=("telegramFaqLink()",))
    tree.replace(ABOUT_BOX, "\taddText(Text2());\n\taddText(Text3());\n",
                 "\taddText(Text2());\n\t// pluma: no FAQ, which is Telegram's.\n")
    tree.replace(MAIN_MENU, '\t_telegram->setMarkedText(tr::link(\n\t\tu"Telegram Desktop"_q,\n'
                            '\t\tu"https://desktop.telegram.org"_q));\n',
                 f'\t_telegram->setMarkedText(TextWithEntities{{ u"{name}"_q }}); // pluma: no link to Telegram\'s site\n')
    tree.replace_block(BANNED_BOX, "namespace {\n\nvoid SendToBannedHelp(", "} // namespace\n\n", "",
                       must_contain=('"login@stel.com"',))
    tree.replace_body(BANNED_BOX, "\t\tconst QString &phone) {\n", "\n}\n",
                      "\t// pluma: no \"Help\", which wrote to Telegram's support.\n"
                      "\tQ_UNUSED(phone);\n"
                      "\tcontroller->show(\n"
                      "\t\tUi::MakeInformBox(tr::lng_signin_banned_text()),\n"
                      "\t\tUi::LayerOption::CloseOther);",
                      must_contain=("SendToBannedHelp(phone);",))


def is_blue(value):
    """A colour of Telegram's blues: hue 185-240, not grey."""
    m = re.fullmatch(r"#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?", value)
    if not m:
        return False
    r, g, b = (int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
    high, low = max(r, g, b), min(r, g, b)
    if high - low < 0.12 * 255 or b != high:
        return False
    hue = 60 * (4 + (r - g) / (high - low)) % 360
    return 185 <= hue <= 240


def resolve(values, key, seen=()):
    """The colour a palette key has: its literal, or its reference's."""
    value = values[key].split("|")[0].strip()
    if value.startswith("#") or value in seen or value not in values:
        return value
    return resolve(values, value, seen + (key,))


def verify_help_and_gifts(tree):
    """Telegram's FAQ, Features and support are reached by nothing but the
    code of Settings that nothing opens, and the gift box by no link while
    Premium cannot be bought: each caller in the sources is one of these."""
    found = {}
    for rel in tree.sources():
        count = len(HELP_OPENERS.findall(tree.scan(rel)))
        if count:
            found[rel[len(SOURCES) + 1:]] = count
    if found != HELP_OPENERS_KEPT:
        diff = sorted(k for k in set(found) | set(HELP_OPENERS_KEPT) if found.get(k) != HELP_OPENERS_KEPT.get(k))
        raise PatchError(f"{SOURCES}: Telegram's FAQ or support is opened from {', '.join(diff[:5])}")
    for rel, gifts, guards in ((DEEP_LINKS_SETTINGS, 2, 2), (LOCAL_URL_HANDLERS, 1, 1)):
        text = tree.read(rel)
        if len(GIFT_OPENERS.findall(text)) != gifts or text.count("session().premiumCanBuy()) {\n") != guards:
            raise PatchError(f"{rel}: a link opens the gift box without asking whether Premium can be bought")


def verify_verified_badge(tree, day, night, others=()):
    """The verified badge in Pluma's accent in Classic and Tinted
    (VERIFIED_BADGE), and in the others given as (theme, colours, dark),
    and every icon of it in the styles drawn in those keys but on a
    profile's own colour (VERIFIED_ON_COVER)."""
    for where, values, i in ((PALETTE, day, 0), (NIGHT_THEME, night, 1), *others):
        for key, colors in VERIFIED_BADGE.items():
            color = resolve(values, key) if key in values else "missing"
            if color.lower() != colors[i]:
                raise PatchError(f"{where}: the verified badge's {key} is {color}, not {colors[i]}")
    found = 0
    for p in sorted((tree.root / SOURCES).rglob("*.style")):
        rel = p.relative_to(tree.root).as_posix()
        for color in VERIFIED_ICON.findall(tree.scan(rel)):
            found += 1
            if color not in VERIFIED_BADGE and (color, rel) != VERIFIED_ON_COVER:
                raise PatchError(f"{rel}: the verified badge is drawn in {color}, not in a key of VERIFIED_BADGE")
    if not found:
        raise PatchError(f"{SOURCES}: no icon of the verified badge in the styles; upstream renamed them")


def verify_day_night(tree):
    """Day and Night with Pluma's backgrounds and tiles, the Premium palette
    out of the accent picker, the Premium star, a saved built-in theme read
    from the build (task 118)."""
    for rel, rgb in DAY_NIGHT_BACKGROUNDS.items():
        with zipfile.ZipFile(io.BytesIO(tree.read_bytes(rel))) as z:
            if NIGHT_BACKGROUND not in z.namelist() or z.read(NIGHT_BACKGROUND) != png_1x1(rgb):
                raise PatchError(f"{rel}: the background is not Pluma's #{bytes(rgb).hex()}")
    embedded = tree.read(EMBEDDED_THEMES)
    for old, new in (EMBEDDED_DAY, EMBEDDED_NIGHT_GREEN, NIGHT_GREEN_CONTRAST, PREMIUM_IGNORED):
        if embedded.count(new) != 1 or old in embedded.replace(new, ""):
            raise PatchError(f"{EMBEDDED_THEMES}: the tiles of Day and Night or the Premium palette are not "
                             "Pluma's (task 118)")
    for rel, old, new in (PREMIUM_STAR, SAVED_BUILT_IN_THEME):
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the edit of task 118 is not there")
    for rel in tree.sources():
        if rel.startswith(SOURCES + "/ui/effects/premium") and "0xE3, 0xEC, 0xFA" in tree.scan(rel):
            raise PatchError(f"{rel}: Telegram's light blue of the Premium star (task 118)")


def verify_brand(tree):
    """Checks the brand independently of how the edits were made."""
    # No Telegram in the built-in English but links, LANG_KEEP and the texts
    # of the login code screens, which name the real one (LOGIN_CODE_STRINGS),
    # nor in the string literals of the code but what CODE_TELEGRAM keeps.
    for m in lang_entries(tree.read(LANG)):
        kept = m["key"] in LANG_KEEP or LOGIN_CODE_STRINGS.get(m["key"]) == m["value"]
        if "Teamgram" in m["value"] or (not kept and name_telegram(m["value"], "")[1]):
            raise PatchError(f"{LANG}: {m['key']} still names Telegram")
    left = {}
    for rel in tree.sources():
        count = code_telegram(tree.scan(rel))
        if count:
            left[rel[len(SOURCES) + 1:]] = count
    if left != CODE_TELEGRAM:
        diff = sorted(k for k in set(left) | set(CODE_TELEGRAM) if left.get(k) != CODE_TELEGRAM.get(k))
        raise PatchError(f"{SOURCES}: Telegram in the texts of {', '.join(diff[:5])} "
                         "is not what CODE_TELEGRAM keeps")

    # plm:// alone, but the link of the login code screens to Telegram's own
    # settings (TELEGRAM_SETTINGS_LINK).
    for rel in tree.sources():
        text = tree.scan(rel)
        if rel == INTRO_CODE:
            if text.count(TELEGRAM_SETTINGS_LINK) != 1:
                raise PatchError(f"{rel}: no link to Telegram's settings of the phone number")
            text = text.replace(TELEGRAM_SETTINGS_LINK, "")
        if "tg://" in text:
            raise PatchError(f"{rel}: still has tg:// links")
    application = tree.read(APPLICATION)
    if (application.count("base::Platform::RegisterUrlScheme(") != 1 or '.protocol = u"plm"_q' not in application
            or "if (!OptionSkipUrlSchemeRegister.value()\n\t\t&& Test::AllowAutomaticUrlRegistration()) {\n"
            "\t\tInvokeQueued(this, [] { RegisterUrlScheme(); });" not in application):
        raise PatchError(f"{APPLICATION}: does not register plm:// alone at the first start")
    if ("\t\t\t\t<string>plm</string>\n\t\t\t</array>" not in tree.read(PLIST)
            or "MimeType=x-scheme-handler/plm;\n" not in tree.read(DESKTOP_FILE)):
        raise PatchError(f"{PLIST}, {DESKTOP_FILE}: the app does not declare plm:// alone")
    if ('fromLatin1("plm")); // local urls' not in tree.read(TEXT_ENTITY)
            or 'fromLatin1("tg")); // local urls' in tree.read(TEXT_ENTITY)
            or 'qstr("tg")' in tree.read(QTHELP_URL)):
        raise PatchError(f"{TEXT_ENTITY}, {QTHELP_URL}: texts still link tg:// and not plm://")
    for rel, _, new in SCHEME_LISTS:
        if tree.read(rel).count(new) != 1:
            raise PatchError(f"{rel}: the list of URL schemes does not take plm://")

    # Pluma's icons, and no Telegram blue in the default themes and the bases
    # of chat themes but what KEPT_BLUE keeps.
    for rel, _ in ASSETS:
        if tree.read_bytes(rel) != (BRAND / "tree" / rel).read_bytes():
            raise PatchError(f"{rel}: not Pluma's (brand/tree)")
    for p in sorted((tree.root / ICONS).rglob("*.svg")):
        if TELEGRAM_PLANE in p.read_text(encoding="utf-8", errors="replace"):
            raise PatchError(f"{p.relative_to(tree.root).as_posix()}: Telegram's paper plane; add the icon to ASSETS")
    day = palette_values(tree.read(PALETTE))
    night = {**day, **palette_values(night_colors(tree.read_bytes(NIGHT_THEME)))}
    bases = [(rel, {**day, **palette_values(zipped_colors(tree.read_bytes(rel), rel))}) for rel in theme_tables()]
    for where, values in ((PALETTE, day), (NIGHT_THEME, night), *bases):
        for key in values:
            color = resolve(values, key)
            if (is_blue(color) or color[1:7].lower() in TELEGRAM_BLUES) and not KEPT_BLUE.fullmatch(key):
                raise PatchError(f"{where}: {key} is Telegram's blue {color}")
            if PREMIUM_KEYS.fullmatch(key) and color[1:7].lower() in TELEGRAM_PREMIUM:
                raise PatchError(f"{where}: {key} is Telegram's Premium colour {color} (task 118)")
    # Day, Night and the bases take Pluma's palettes, and their badge too.
    verify_verified_badge(tree, day, night, [(rel, values, int(IDENTITY_THEMES[rel][0])) for rel, values in bases])
    verify_day_night(tree)

    # People's blue and cyan in every theme, the colours a theme leaves out
    # taken from the palette, and in the export: Pluma's colour as drawn, or
    # Telegram's value as written where it stays (a reference among them).
    for theme, (dark, names) in IDENTITY_THEMES.items():
        values = {**day, **palette_values(tree.read(theme) if theme == PALETTE
                                          else zipped_colors(tree.read_bytes(theme), theme))}
        for key, telegram, on_light, on_dark in IDENTITY_COLORS:
            pluma = on_dark if dark else on_light
            color = resolve(values, key) if pluma else values[key].split("|")[0].strip()
            expected = pluma or telegram or names[key]
            if color.lower() != expected.lower():
                raise PatchError(f"{theme}: people's {key} is {color}, not {expected}")
    css = re.sub(r"/\*.*?\*/", "", tree.read(EXPORT_CSS), flags=re.S)
    rules = [([s.strip() for s in m.group(1).split(",")], m.group(2))
             for m in re.finditer(r"([^{}]*)\{([^{}]*)\}", css)]
    for _, slot in EXPORT_USERPICS:
        found = [body for selectors, body in rules if f".userpic{slot}" in selectors]
        if [re.findall(r"background-color:\s*([^;\s]+)", body) for body in found] != [[export_userpic(slot)]]:
            raise PatchError(f"{EXPORT_CSS}: the letter avatars .userpic{slot} are not {export_userpic(slot)} alone")


CODE_STRING = re.compile(r'//[^\n]*|/\*.*?\*/|R"([^(\s]*)\((.*?)\)\1"|"(?:[^"\\\n]|\\.)*"'
                         r"|'(?:[^'\\\n]|\\.)*'", re.S)
CODE_LINK = re.compile(r"(?:https?://)?(?:[\w-]+\.)*(?:telegram\.org|telegram\.me|t\.me|telegram\.dog)\S*", re.I)


def code_telegram(text):
    """How many times the string literals of a source name Telegram as a
    word (links aside)."""
    count = 0
    for m in CODE_STRING.finditer(text):
        s = m.group(0)
        if not s.startswith("/"):
            count += len(re.findall(r"\bTelegram\b", CODE_LINK.sub("", s)))
    return count


def link_literals(text, host):
    """How many times the string literals of a source name a host (comments
    aside)."""
    count = 0
    for m in CODE_STRING.finditer(text):
        s = m.group(0)
        if not s.startswith("/"):
            count += len(host.findall(s))
    return count


def links(tree):
    """pluma.chat links (task 026 of the server repository)."""
    for rel, old, new in LINK_HOSTS:
        tree.replace(rel, old, new)
    for rel, old, count in LINK_BUILDERS:
        tree.replace(rel, old, old.replace("t.me", LINK_HOST), count=count)


def links_edited():
    """The files links() edits."""
    return tuple(dict.fromkeys(rel for rel, _, _ in LINK_HOSTS + LINK_BUILDERS))


def verify_hosts(tree):
    """Checks that no new literal names Telegram's or TON's hosts: what is
    there is what HOSTS_KEPT keeps."""
    found = {}
    for rel in tree.sources():
        text = tree.scan(rel)
        if EXTERNAL_HOSTS.search(text):
            count = link_literals(text, EXTERNAL_HOSTS)
            if count:
                found[rel[len(SOURCES) + 1:]] = count
    if found != HOSTS_KEPT:
        diff = sorted(k for k in set(found) | set(HOSTS_KEPT) if found.get(k) != HOSTS_KEPT.get(k))
        raise PatchError(f"{SOURCES}: the hosts in {', '.join(diff[:5])} are not what HOSTS_KEPT keeps")


def verify_links(tree):
    """Checks the links independently of how the edits were made: the t.me
    left in the string literals of the sources is what LINKS_KEPT keeps, and
    pluma.chat is in each file the edits name, as often as they put it."""
    expected = {}
    for rel, _, new in LINK_HOSTS:
        if rel.startswith(SOURCES + "/"):
            key = rel[len(SOURCES) + 1:]
            expected[key] = expected.get(key, 0) + link_literals(new, LINK_PLUMA)
    for rel, _, count in LINK_BUILDERS:
        key = rel[len(SOURCES) + 1:]
        expected[key] = expected.get(key, 0) + count
    kept, pluma = {}, {}
    for rel in tree.sources():
        text = tree.scan(rel)
        key = rel[len(SOURCES) + 1:]
        if LINK_TME.search(text):
            count = link_literals(text, LINK_TME)
            if count:
                kept[key] = count
        # The update prefix names pluma.chat too (patch_updates).
        if key in expected:
            pluma[key] = link_literals(text, LINK_PLUMA)
    for found, table, what in ((kept, LINKS_KEPT, "t.me links that LINKS_KEPT keeps"),
                               (pluma, expected, f"{LINK_HOST} links of LINK_HOSTS and LINK_BUILDERS")):
        if found != table:
            diff = sorted(k for k in set(found) | set(table) if found.get(k) != table.get(k))
            raise PatchError(f"{SOURCES}: the links of {', '.join(diff[:5])} are not the {what}")
    if tree.read(TEXT_ENTITY).count('addOne(QString::fromLatin1("chat"));') != 1:
        raise PatchError(f"{TEXT_ENTITY}: the domain .chat is not there once; {LINK_HOST} without a scheme "
                         "is not a link, or upstream takes it already (drop the edit)")
    # Every check of a whitelist is known: a new one decides about the names
    # under pluma.chat and the server's list.
    types = tree.read(CLICK_HANDLER_TYPES)
    if (types.count("HostOpensWithoutAsking(") != 3 or types.count("HostInDomains(") != 4
            or types.count("WhitelistedDomains(") != 10 or "return config.get<std::vector<QString>>(" in types
            or "result.insert(result.end(), server.begin(), server.end());" not in types):
        raise PatchError(f"{CLICK_HANDLER_TYPES}: the hosts that open without asking are not the client's "
                         f"list with the server's on top and {LINK_HOST} exact")
    verify_site_links(tree)


def verify_site_links(tree):
    """The site's own pages stay out of the app: TryConvertUrlToLocal leaves
    the root and SITE_PATHS of pluma.chat as they are before anything matches
    pluma.chat as a username. The expression is read back from the patched
    source and tried on links of each path."""
    text = tree.read(LOCAL_URL_HANDLERS)
    start = text.find("QString TryConvertUrlToLocal(QString url) {\n")
    site = text.find("\tif (regex_match(u\"^(https?://)?pluma", start)
    me = text.find("\tauto telegramMeMatch = regex_match(", start)
    if (text.count("pluma\\\\.chat(/(") != 1 or not 0 <= start < site < me
            or not text.startswith("\"_q, url, matchOptions)) {\n\t\treturn url;\n\t}\n", text.index('"_q', site))):
        raise PatchError(f"{LOCAL_URL_HANDLERS}: the pages of {LINK_HOST} are not left to the browser "
                         "once, before its links are taken as the app's")
    literal = text[site:text.index('"_q', site)].split('u"', 1)[1]
    site_link = re.compile(literal.replace("\\\\", "\\"), re.I)
    pages = ["pluma.chat", "https://pluma.chat/", "http://PLUMA.CHAT/?a=1", "https://pluma.chat#x"]
    for path in SITE_PATHS:
        pages += [f"https://pluma.chat/{path}", f"pluma.chat/{path.upper()}/x?y=1", f"https://pluma.chat/{path}#z"]
    links = ["https://pluma.chat/durov", "https://pluma.chat/+AbC", "https://pluma.chat/c/1/2",
             "https://pluma.chat/iphones", "https://pluma.chat/xapp", "https://pluma.chat/en_us",
             "https://pluma.chat/favicon.svgx", "https://pluma.chat/faviconxsvg", "https://web.pluma.chat/",
             "https://www.pluma.chat/iphone", "https://t.me/iphone", "https://pluma.chat.example.com/"]
    wrong = [u for u in pages if not site_link.match(u)] + [u for u in links if site_link.match(u)]
    if wrong:
        raise PatchError(f"{LOCAL_URL_HANDLERS}: the expression of the pages of {LINK_HOST} takes these "
                         f"wrongly: {', '.join(wrong[:5])}")


def brand_edited():
    """The text files rebrand() edits."""
    return tuple(dict.fromkeys((LANG, PALETTE, TEXT_ENTITY, QTHELP_URL, EMBEDDED_THEMES, SETTINGS_MAIN, DEEP_LINKS_SETTINGS,
                                SETTINGS_INTRO, ABOUT_BOX, MAIN_MENU, BANNED_BOX, DATA_PEER, EXPORT_CSS)
                               + tuple(rel for rel, _, _, _ in CODE_NAMES)
                               + tuple(f"{SOURCES}/{rel}" for rel in SCHEME_FILES)
                               + tuple(rel for rel, _, _ in SCHEME_LISTS)
                               + tuple(rel for rel, _, _ in QR_COLORS)))


def check_upstream(tree, c):
    """The checkout is the one upstream.env describes: the schema layer the
    server speaks (ADR 0008 of the server repository), the version, the
    toolchain the CI installs, and what the build scripts rely on."""
    layers = re.findall(r"^// LAYER (\d+)$", tree.read(API_TL), re.M)
    if layers != [str(c.layer)]:
        raise PatchError(f"{API_TL}: layer {', '.join(layers) or 'none'}, upstream.env says {c.layer}")
    # Upstream leaves out a patch version of 0 (Telegram/build/set_version.py).
    tree.expect(VERSION_H, f'constexpr auto AppVersionStr = "{re.sub(r"[.]0$", "", c.version)}";\n')
    tree.expect(QT_VERSION_PY, f"os.environ['QT'] = '{c.qt}'\n")
    tree.expect(BUILDING_WIN, f"**{c.windows_sdk}** SDK version")
    tree.expect_some(BUILDING_WIN, f"-vcvars_ver={c.msvc_toolset}")
    tree.expect_some(LINUX_WORKFLOW, f"/ccache/releases/download/v{c.ccache}/ccache-{c.ccache}-linux-x86_64-glibc.tar.xz")
    # ci/build-linux.sh: the image's build script and how its Dockerfile is made.
    tree.expect(DOCKER_ENV + "/build.sh", 'cd Telegram\n./configure.sh "$@"\n')
    tree.expect(DOCKER_ENV + "/build.sh", 'cmake --build ../out --config "${CONFIG:-Release}" ${KEEP_GOING:+-- -k 0}\n')
    tree.expect(DOCKER_ENV + "/gen_dockerfile.py", 'DEBUG=checkEnv("DEBUG", True),\n')
    tree.expect(DOCKER_ENV + "/gen_dockerfile.py", 'LTO=checkEnv("LTO", True),\n')
    # ci/windows.sh and ci/macos.sh: prepare.py builds the release libraries
    # without questions with "silent", and no dump_syms on Windows with
    # SKIP_DUMPSYMS.
    tree.expect(PREPARE, '    if not "%SKIP_DUMPSYMS%"=="1" msbuild -m dump_syms.vcxproj ')
    tree.expect(PREPARE, "        elif arg == 'silent':\n            rebuildStale = True\n")
    # The options the build passes are still the upstream's.
    tree.expect(CMAKE_VARIABLES, 'option(DESKTOP_APP_DISABLE_AUTOUPDATE "Disable autoupdate."')
    tree.expect(CMAKE_VARIABLES, 'option(DESKTOP_APP_DISABLE_CRASH_REPORTS "Disable crash report generation."')
    # ci/sign-macos.sh signs with upstream's entitlements, which it copies.
    for rel, copy in ((ENTITLEMENTS, "macos.entitlements"), (HELPER_ENTITLEMENTS, "macos-widget-helper.entitlements")):
        if tree.read(rel) != (BRAND.parent / "ci" / copy).read_text():
            raise PatchError(f"{rel}: not ci/{copy}; upstream changed what the app may use")
    for rel in (EDITED + brand_edited() + links_edited() + login_code_edited() + no_ai_editor_edited()
                + news_and_speech_edited()
                + speech_language_edited()
                + call_parameters_edited() + service_account_edited() + group_calls_e2e_edited()
                + call_colors_edited() + cdn_https_edited() + edges_edited() + paths_edited()
                + maplibre_picker_edited() + ui_polish_edited() + mention_all_edited() + (ROUND_VIDEO_RECORDER, ROUND_VIDEO_RECORDER_H) + music_edited()
                + music_schema_edited() + music_section_edited()):
        tree.lf_only(rel)


def patch(tree, c):
    check_upstream(tree, c)

    for rel, old, new in BACKPORTS + BUILD_EDITS:
        tree.replace(rel, old, new)

    # Datacenters: the Pluma server is the only built-in one, datacenter 1,
    # for the production and the test backend alike; a fresh install starts
    # on it. Its key replaces Telegram's production and test keys.
    key = cpp_key(c.rsa_pem)
    tree.expect(DC_OPTIONS, "\t\t? gsl::make_span(kTestPublicRSAKeys)\n\t\t: gsl::make_span(kPublicRSAKeys);\n")
    tree.replace_block(DC_OPTIONS, "struct BuiltInDc {\n", '-----END RSA PUBLIC KEY-----" };\n\n} // namespace\n',
                       "// pluma: no built-in datacenter of Telegram's. The Pluma server is the only\n"
                       "// one, on the production and the test backend alike (constructFromBuiltIn).\n"
                       "\n"
                       "// pluma: the key of the Pluma server, for both backends.\n"
                       f'const char *kTestPublicRSAKeys[] = {{ "\\\n{key}" }};\n'
                       "\n"
                       f'const char *kPublicRSAKeys[] = {{ "\\\n{key}" }};\n'
                       "\n"
                       "} // namespace\n",
                       must_contain=DC_ADDRESSES + TELEGRAM_KEY_LINES[:2])
    builtin = ["\tWriteLocker lock(this);",
               "\t_data.clear();",
               "",
               "\treadBuiltInPublicKeys();",
               "",
               "\t// pluma: the Pluma server, datacenter 1, on both backends.",
               f'\tapplyOneGuarded(1, Flag::f_static | 0, "{c.ipv4}", {c.port}, {{}});']
    if c.ipv6:
        builtin.append(f'\tapplyOneGuarded(1, Flag::f_static | Flag::f_ipv6, "{c.ipv6}", {c.port}, {{}});')
    tree.replace_body(DC_OPTIONS, "void DcOptions::constructFromBuiltIn() {\n", "\n}\n", "\n".join(builtin),
                      must_contain=("readBuiltInPublicKeys();", "kBuiltInDcsTest", "kBuiltInDcsIPv6Test"))
    tree.replace(INSTANCE_H, "\t\tstatic constexpr auto kDefaultMainDc = 2;\n",
                 "\t\tstatic constexpr auto kDefaultMainDc = 1; // pluma: the server is datacenter 1.\n")

    # No backup addresses: Telegram publishes them in DNS records, fetched
    # over DNS-over-HTTPS at Google and Mozilla, and in Firebase, and they
    # point at Telegram. Nor the time from those servers' HTTP headers.
    tree.replace_body(CONFIG_LOADER, "void ConfigLoader::createSpecialLoader() {\n", "\n}\n",
                      "\t// pluma: no backup addresses. Telegram publishes them in DNS records,\n"
                      "\t// read over DNS-over-HTTPS at Google and Mozilla, and in Firebase,\n"
                      "\t// and they point at Telegram.\n"
                      "\t_triedSpecialEndpoints.clear();\n"
                      "\t_specialLoader = nullptr;",
                      must_contain=("std::make_unique<SpecialConfigRequest>(",))
    tree.replace_body(INSTANCE, "void Instance::Private::syncHttpUnixtime() {\n", "\n}\n",
                      "\t// pluma: no time from the HTTP headers of Google, Mozilla and Firebase;\n"
                      "\t// the server's messages correct the clock as before.",
                      must_contain=("std::make_unique<SpecialConfigRequest>(",))
    # The special config's key: the requests are off, and none of Telegram's
    # keys stays in the client.
    tree.replace_block(SPECIAL_CONFIG, 'constexpr auto kPublicKey = "\\\n', '-----END RSA PUBLIC KEY-----\\\n"_cs;\n',
                       "// pluma: the key of the Pluma server; no special config is requested.\n"
                       f'constexpr auto kPublicKey = "\\\n{key}\\\n"_cs;\n',
                       must_contain=(TELEGRAM_KEY_LINES[2],))

    # Proxy host names resolve through the system resolver, not over
    # DNS-over-HTTPS at Google and Mozilla.
    tree.replace_body(PROXY_DATA, "bool ProxyData::tryCustomResolve() const {\n", "\n}\n",
                      "\t// pluma: proxy host names resolve through the system resolver, not over\n"
                      "\t// DNS-over-HTTPS at Google and Mozilla (MTP::details::DomainResolver).\n"
                      "\treturn false;",
                      must_contain=("Type::Socks5", "is_ipv6(host)"))
    tree.replace_body(INSTANCE, "void Instance::Private::resolveProxyDomain(const QString &host) {\n", "\n}\n",
                      "\t// pluma: never called; proxy host names resolve through the system\n"
                      "\t// resolver (ProxyData::tryCustomResolve).\n"
                      "\tQ_UNUSED(host);",
                      must_contain=("std::make_unique<DomainResolver>(",))

    # No crash reports to Telegram: compiled out. Updates from the Pluma server.
    tree.replace(CMAKE_OPTIONS, CMAKE_OPTIONS_OLD, CMAKE_OPTIONS_NEW)
    patch_updates(tree, c)

    # plm:// links in place of tg://, tonsite:// and ton://, which stay with Telegram
    # Desktop on the same computer: the app registers plm:// at its first
    # start (rebrand(), RegisterUrlScheme), and its macOS bundle and Linux
    # .desktop file declare plm:// alone.
    tree.replace(PLIST, "\t\t\t\t<string>tg</string>\n\t\t\t\t<string>tonsite</string>\n\t\t\t\t<string>ton</string>\n",
                 "\t\t\t\t<string>plm</string>\n")

    # Identity: the name, and with it the data folder (%APPDATA%\Pluma, a
    # portable folder next to Pluma.exe, ~/Library/Application Support/Pluma,
    # ~/.local/share/Pluma), and Pluma's own GUIDs.
    name = c.app_name
    tree.sub(VERSION_H, r'constexpr auto AppId = "\{[0-9A-F-]{36}\}"_cs;',
             f'constexpr auto AppId = "{{{c.app_guid}}}"_cs; // pluma: Pluma\'s own')
    tree.replace(VERSION_H, 'constexpr auto AppNameOld = "Telegram Win (Unofficial)"_cs;\n',
                 f'constexpr auto AppNameOld = "{c.data_name}"_cs; // pluma: no older folder to move data from\n')
    tree.replace(VERSION_H, 'constexpr auto AppName = "Telegram Desktop"_cs;\n', f'constexpr auto AppName = "{name}"_cs;\n')
    tree.replace(VERSION_H, 'constexpr auto AppFile = "Telegram"_cs;\n', f'constexpr auto AppFile = "{name}"_cs;\n')
    tree.replace(CONFIG_H, '\tstatic const char *gGuidStr = "{87A94AB0-E370-4cde-98D3-ACC110C5967D}";\n',
                 f'\tstatic const char *gGuidStr = "{{{c.instance_guid}}}"; // pluma: Pluma\'s own\n')
    tree.replace(LAUNCHER, '\tQApplication::setApplicationName(u"TelegramDesktop"_q);\n',
                 f'\tQApplication::setApplicationName(u"{c.data_name}"_q); // pluma: the Linux data folder\n')
    # The data folder of Windows and macOS, by the same name.
    tree.replace(WIN_SPECIFIC, "\t\treturn appData.absolutePath() + '/' + AppName.utf16() + '/';\n",
                 f"\t\treturn appData.absolutePath() + u\"/{c.data_name}/\"_q; // pluma: the data folder\n")
    tree.replace(MAC_SPECIFIC_P, "\t\treturn QString::fromUtf8([[url path] fileSystemRepresentation]) + '/' + AppName.utf16() + '/';\n",
                 f"\t\treturn QString::fromUtf8([[url path] fileSystemRepresentation]) + u\"/{c.data_name}/\"_q; // pluma: the data folder\n")

    # Linux: the application ID (Wayland app_id, the D-Bus name, the
    # .desktop file), and no look into ~/.TelegramDesktop for old data.
    tree.replace(LINUX, '\t\treturn u"org.telegram.desktop"_q;\n', f'\t\treturn u"{c.app_id}"_q;\n')
    tree.replace(LINUX, '\t\t\treturn u"org.telegram.desktop._%1"_q.arg(\n', f'\t\t\treturn u"{c.app_id}._%1"_q.arg(\n')
    tree.replace_body(LINUX, "QString psAppDataPath() {\n", "\n}\n",
                      "\t// pluma: no look into ~/.TelegramDesktop, where an old Telegram Desktop\n"
                      "\t// kept its data.\n"
                      "\treturn QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation) + '/';",
                      must_contain=('u"/.TelegramDesktop/"_q', "AppLocalDataLocation"))
    desktop = (("Name=Telegram\n", f"Name={name}\n"),
               ("TryExec=Telegram\n", f"TryExec={name}\n"),
               ("Exec=Telegram -- %U\n", f"Exec={name} -- %U\n"),
               ("Icon=org.telegram.desktop\n", f"Icon={c.app_id}\n"),
               ("StartupWMClass=TelegramDesktop\n", f"StartupWMClass={name}\n"),
               # plm:// links; tg://, tonsite:// and ton:// stay with Telegram Desktop.
               ("MimeType=x-scheme-handler/tg;x-scheme-handler/tonsite;x-scheme-handler/ton;\n", "MimeType=x-scheme-handler/plm;\n"),
               ("Keywords=tg;chat;im;messaging;messenger;sms;tdesktop;\n", "Keywords=chat;im;messaging;messenger;\n"),
               # No D-Bus service file comes with the app.
               ("DBusActivatable=true\n", ""),
               ("Exec=Telegram -quit\n", f"Exec={name} -quit\n"),
               ("Name=Quit Telegram\n", f"Name=Quit {name}\n"))
    for old, new in desktop:
        tree.replace(DESKTOP_FILE, old, new)

    # Windows: the AppUserModelID, the class notifications activate, the
    # shortcuts (Start menu, autostart, Send To, desktop), the file version.
    tree.replace(WIN_APP_ID, 'const WCHAR AppUserModelIdBase[] = L"Telegram.TelegramDesktop";\n',
                 f'const WCHAR AppUserModelIdBase[] = L"{c.aumid}"; // pluma\n')
    tree.replace(WIN_APP_ID, 'u"Telegram.lnk"_q', f'u"{name}.lnk"_q', count=2)
    tree.replace(WIN_APP_ID, '\tconst auto installed = u"Telegram Desktop/Telegram.lnk"_q;\n',
                 f'\tconst auto installed = u"{name}/{name}.lnk"_q;\n')
    tree.replace(WIN_APP_ID, '\tconst auto old = u"Telegram Win (Unofficial)/Telegram.lnk"_q;\n',
                 f'\tconst auto old = u"{name}/{name}.lnk"_q;\n')
    tree.replace(WIN_TOAST, '// {F11932D3-6110-4BBC-9B02-B2EC07A1BD19}\nclass DECLSPEC_UUID("F11932D3-6110-4BBC-9B02-B2EC07A1BD19")',
                 f'// {{{c.toast_clsid}}} (pluma: Pluma\'s own)\nclass DECLSPEC_UUID("{c.toast_clsid}")')
    tree.replace(WIN_SPECIFIC, '"\\\\Telegram.lnk";\n', f'"\\\\{name}.lnk";\n', count=2)
    for field in ("FileDescription", "ProductName"):
        tree.replace(WIN_RC, f'VALUE "{field}", "Telegram Desktop"\n', f'VALUE "{field}", "{name}"\n')
    tree.replace(WIN_RC, 'VALUE "CompanyName", "Telegram FZ-LLC"\n', f'VALUE "CompanyName", "{name}"\n')

    # macOS: the bundle ID and the name.
    tree.replace(CMAKE_APP, '        set(bundle_identifier "com.tdesktop.Telegram$<$<CONFIG:Debug>:Debug>")\n',
                 f'        set(bundle_identifier "{c.app_id}$<$<CONFIG:Debug>:.debug>")\n')
    tree.replace(CMAKE_APP, '        set(bundle_identifier "com.tdesktop.Telegram")\n', f'        set(bundle_identifier "{c.app_id}")\n')
    # The helper of bots' HTML widgets, which ci/sign-macos.sh signs by this
    # identifier; the app starts no other.
    tree.replace(HELPER_CMAKE, "    set(widget_helper_identifier com.tdesktop.Telegram.WidgetHelper)\n",
                 f"    set(widget_helper_identifier {c.app_id}.WidgetHelper)\n")
    # On Linux the helper stands beside the app, which holds its digest, as in
    # Telegram's own builds (DESKTOP_APP_SPECIAL_TARGET); the others look for
    # it in a distribution's libexec, by its path alone.
    tree.replace(HELPER_CMAKE, *HELPER_BESIDE)
    tree.replace(PLIST, "\t<key>CFBundleName</key>\n\t<string>@output_name@</string>\n",
                 f"\t<key>CFBundleName</key>\n\t<string>{name}</string>\n")
    tree.replace(PLIST, "\t<key>CFBundleGetInfoString</key>\n\t<string>Telegram Desktop messaging app</string>\n",
                 f"\t<key>CFBundleGetInfoString</key>\n\t<string>{name}</string>\n")

    # The banner of contacts' birthdays: without Premium, a click opens the
    # chat, no gift is offered (BIRTHDAY_BANNER).
    for old, new in BIRTHDAY_BANNER:
        tree.replace(BIRTHDAY_CONTACTS, old, new)
    for rel, old, new in BIRTHDAY_GIFTS:
        tree.replace(rel, old, new)
    # The tags of Saved Messages without Premium (SAVED_TAGS).
    for s in SAVED_TAGS_KEPT:
        tree.expect(DATA_REACTIONS, s)
    for rel, old, new in SAVED_TAGS:
        tree.replace(rel, old, new)
    # Premium stickers without Premium (PREMIUM_STICKERS).
    for rel, old, new, count in PREMIUM_STICKERS:
        tree.replace(rel, old, new, count)

    # pluma.chat links beside t.me's (LINK_HOSTS, LINK_BUILDERS).
    links(tree)

    rebrand(tree, c)
    premium_for_everyone(tree)
    business(tree)
    transcription(tree)
    no_ai_editor(tree)
    news_and_speech(tree)
    speech_language(tree)
    # After rebrand(): the texts name the real Telegram.
    login_code_screens(tree)
    call_parameters(tree)
    service_account(tree)
    group_calls_e2e(tree)
    # After rebrand(): it writes the themes first.
    call_colors(tree)
    cdn_https(tree, c)
    edges(tree, c)
    paths(tree, c)
    maplibre_picker(tree)
    ui_polish(tree)
    mention_all(tree)
    error_texts(tree)
    round_video_length(tree)
    music(tree)
    music_schema(tree)
    music_section(tree)

    address = c.ipv4 + (f", {c.ipv6}" if c.ipv6 else "")
    tree.write(MARKER, f"Patched by pluma-desktop ci/patch.py: {c.app_id} \"{name}\", layer {c.layer}, "
                       f"server {address} port {c.port}, server key {c.fingerprint:#018x}.\n")


IPV4 = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])")
IPV6 = re.compile(r"(?<![0-9A-Za-z:])[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![0-9A-Za-z:])")
PEM_BLOCK = re.compile(r"-----BEGIN RSA PUBLIC KEY-----(.*?)-----END RSA PUBLIC KEY-----", re.S)


def telegram_addresses(text):
    if not any(p in text for p in TELEGRAM_PREFIXES):
        return []
    found = []
    for pattern, kind in ((IPV4, ipaddress.IPv4Address), (IPV6, ipaddress.IPv6Address)):
        for m in pattern.finditer(text):
            try:
                a = kind(m.group(0))
            except ValueError:
                continue
            if any(a in net for net in TELEGRAM_NETWORKS):
                found.append(str(a))
    return found


def embedded_keys(text):
    """The RSA keys in a source file, as (n, e, first line): every PEM block
    whose body is base64 once the string literal syntax (quotes, \\n, line
    continuations, line breaks) is gone."""
    keys = []
    for m in PEM_BLOCK.finditer(text):
        body = re.sub(r'\\n|\\|["\s]', "", m.group(1))
        if len(body) < 100 or not re.fullmatch(r"[A-Za-z0-9+/]+=*", body):
            continue  # code around the markers, not a key (mtproto_rsa_public_key.cpp)
        try:
            n, e = parse_pkcs1_der(base64.b64decode(body, validate=True))
        except (ValueError, IndexError, PatchError):
            raise PatchError(f"an RSA key that does not parse: {body[:40]}...")
        keys.append((n, e, body[:64]))
    return keys


CONSTRUCTION = re.compile(r"\b(?:make_unique|make_shared)\s*<\s*(?:[\w:]+::)?(SpecialConfigRequest|DomainResolver)\s*>"
                          r"|\bnew\s+(?:[\w:]+::)?(SpecialConfigRequest|DomainResolver)\b"
                          r"|\b(SpecialConfigRequest|DomainResolver)\s*[({]"
                          r"|\b(SpecialConfigRequest|DomainResolver)\s+\w+\s*[({]")


def verify(tree, c):
    """Checks the result independently of how the edits were made."""
    server_keys = 0
    for rel in tree.sources():
        text = tree.scan(rel)
        addresses = telegram_addresses(text)
        if addresses:
            raise PatchError(f"{rel}: Telegram's address {addresses[0]} is still there")
        for line in TELEGRAM_KEY_LINES:
            if line in text:
                raise PatchError(f"{rel}: Telegram's key {line[:24]}... is still there")
        if "RSA PUBLIC KEY" in text:
            try:
                found = embedded_keys(text)
            except PatchError as e:
                raise PatchError(f"{rel}: {e}")
            for n, e, first in found:
                if (n, e) == (c.n, c.e):
                    server_keys += 1
                elif first not in UPDATE_KEY_LINES or rel != SOURCES + "/_other/packer.cpp":
                    raise PatchError(f"{rel}: an RSA key other than the server's ({key_fingerprint(n, e):#018x})")
        if "SpecialConfigRequest" in text or "DomainResolver" in text:
            if not any(rel.startswith(own) for own in FALLBACK_CLASSES.values()):
                m = CONSTRUCTION.search(text)
                if m:
                    raise PatchError(f"{rel}: constructs {next(filter(None, m.groups()))}, "
                                     "which asks Google, Mozilla or Firebase for Telegram's addresses")
    if server_keys != 3:
        raise PatchError(f"the sources hold {server_keys} copies of the server key, expected 3 "
                         "(production, test, special config)")

    dc = tree.read(DC_OPTIONS)
    if ("kBuiltInDcs" in dc or dc.count("applyOneGuarded(1, Flag::f_static") != 1 + (1 if c.ipv6 else 0)
            or f'"{c.ipv4}", {c.port}, {{}});' not in dc
            or (c.ipv6 and f'"{c.ipv6}", {c.port}, {{}});' not in dc)):
        raise PatchError(f"{DC_OPTIONS}: the built-in datacenters are not the server alone")
    if "static constexpr auto kDefaultMainDc = 1;" not in tree.read(INSTANCE_H):
        raise PatchError(f"{INSTANCE_H}: a fresh install does not start on datacenter 1")
    if not re.search(r"bool ProxyData::tryCustomResolve\(\) const \{\n(?:\t//[^\n]*\n)*\treturn false;\n\}\n",
                     tree.read(PROXY_DATA)):
        raise PatchError(f"{PROXY_DATA}: proxy host names still resolve over DNS-over-HTTPS")
    options = tree.read(CMAKE_OPTIONS)
    if (CMAKE_DEFINITIONS not in options or "if (DESKTOP_APP_DISABLE_AUTOUPDATE)" in options
            or "TDESKTOP_DISABLE_AUTOUPDATE" in options):
        raise PatchError(f"{CMAKE_OPTIONS}: the crash reports are not compiled out, or the updater is")
    verify_updates(tree, c)

    for rel, traces in ((VERSION_H, ('"Telegram Desktop"', '"Telegram"_cs', "Unofficial")),
                        (CONFIG_H, ("87A94AB0-E370-4cde-98D3-ACC110C5967D",)),
                        (LAUNCHER, ('u"TelegramDesktop"_q',)),
                        (LINUX, ('return u"org.telegram.desktop', "/.TelegramDesktop/")),
                        (DESKTOP_FILE, ("Telegram", "x-scheme-handler/tg", "tonsite", "x-scheme-handler/ton")),
                        (WIN_APP_ID, ('L"Telegram.TelegramDesktop";', "Telegram.lnk")),
                        (WIN_TOAST, ("F11932D3-6110-4BBC-9B02-B2EC07A1BD19",)),
                        (WIN_SPECIFIC, ("Telegram.lnk",)),
                        (WIN_RC, ("Telegram FZ-LLC", "Telegram Desktop")),
                        (CMAKE_APP, ("com.tdesktop.Telegram",)),
                        (HELPER_CMAKE, ("com.tdesktop", "NOT DESKTOP_APP_SPECIAL_TARGET")),
                        (PLIST, ("<string>tg</string>", "<string>tonsite</string>", "<string>ton</string>", "Telegram Desktop"))):
        text = tree.read(rel)
        for s in traces:
            if s in text:
                raise PatchError(f"{rel}: Telegram Desktop's {s!r} is still there")
    prepare = tree.read(PREPARE)
    if "mingw-w64-x86_64-" in prepare or "msys64\\\\mingw64" in prepare:
        raise PatchError(f"{PREPARE}: still asks MSYS2 for the msvcrt-based packages it removed")
    # The macOS configure of Qt, up to the blank line after it.
    start = prepare.find('    rm -rf "$USED_PREFIX/Qt-$QT"\n    ./configure -prefix "$USED_PREFIX/Qt-$QT"')
    mac_qt = prepare[start:prepare.find("\n\n", start)] if start >= 0 else ""
    if (not mac_qt or "-force-debug-info" in mac_qt
            or "    CONFIGURATIONS=-debug-and-release\n" in prepare
            or "Debug.arm64/libtg_owt.a" in prepare):
        raise PatchError(f"{PREPARE}: still builds the debug variants of Qt or tg_owt on macOS")
    if f'constexpr auto AppName = "{c.app_name}"_cs;' not in tree.read(VERSION_H):
        raise PatchError(f"{VERSION_H}: the app is not {c.app_name}")
    # Every system keeps its data in the folder of data_name, and Windows
    # moves no files from another one (logs.cpp MoveOldDataFiles).
    for rel, text in ((WIN_SPECIFIC, f'u"/{c.data_name}/"_q; // pluma: the data folder'),
                      (MAC_SPECIFIC_P, f'u"/{c.data_name}/"_q; // pluma: the data folder'),
                      (LAUNCHER, f'setApplicationName(u"{c.data_name}"_q);'),
                      (VERSION_H, f'constexpr auto AppNameOld = "{c.data_name}"_cs;'),
                      (UPDATER_WIN, f'_programName = L"{c.data_name}";')):
        if tree.read(rel).count(text) != 1:
            raise PatchError(f"{rel}: the data folder is not {c.data_name}")
    if f'return u"{c.app_id}"_q;' not in tree.read(LINUX):
        raise PatchError(f"{LINUX}: the application ID is not {c.app_id}")
    verify_links(tree)
    verify_hosts(tree)
    verify_brand(tree)
    verify_help_and_gifts(tree)
    verify_premium_for_everyone(tree)
    verify_business(tree)
    verify_transcription(tree)
    verify_no_ai_editor(tree)
    verify_news_and_speech(tree)
    verify_speech_language(tree)
    verify_login_code_screens(tree)
    verify_call_parameters(tree)
    verify_service_account(tree)
    verify_group_calls_e2e(tree)
    verify_call_colors(tree)
    verify_cdn_https(tree, c)
    verify_edges(tree, c)
    verify_paths(tree, c)
    verify_maplibre_picker(tree)
    verify_ui_polish(tree)
    verify_mention_all(tree)
    verify_error_texts(tree)
    verify_round_video_length(tree)
    verify_music(tree)
    verify_music_schema(tree)
    verify_music_section(tree)



# --- Premium for everyone -----------------------------------------------------
# Task 071 (ADR 0041): every user has Premium and every boost-gated feature is
# open, so the server sends the Premium flag for everybody. Only what the flag
# would make wrong is edited: the star by every name, the purchase rows that
# show for anyone with Premium, and what the server does not serve.
PREMIUM_FOR_EVERYONE_EDITS = (
    # The wallet (Money, tdesktop 7.3) talks to toncenter.com and fragment.com
    # and to the server's wallet service, which does not exist. Upstream's
    # default is on; only a server that says wallet_available would turn it on.
    ("Telegram/SourceFiles/main/main_app_config.cpp",
     "\treturn get<bool>(u\"wallet_available\"_q, true);\n",
     "\t// pluma: the server has no wallet service (TON, Money).\n\treturn get<bool>(u\"wallet_available\"_q, false);\n"),
    ("Telegram/SourceFiles/main/main_session.cpp",
     "bool Session::premiumBadgesShown() const {\n\treturn supportMode() || premiumPossible();\n}\n",
     "bool Session::premiumBadgesShown() const {\n\t// pluma: no star by a name: everybody has Premium (ADR 0041).\n\treturn supportMode();\n}\n"),
    ("Telegram/SourceFiles/window/window_main_menu.cpp",
     "void MainMenu::setupSetEmojiStatus() {\n\t_setEmojiStatus->overrideLinkClickHandler([=] {\n\t\tchooseEmojiStatus();\n\t});\n}\n",
     "void MainMenu::setupSetEmojiStatus() {\n\t// pluma: the server does not serve account.updateEmojiStatus.\n\t_setEmojiStatus->hide();\n\t_setEmojiStatus->overrideLinkClickHandler([=] {\n\t\tchooseEmojiStatus();\n\t});\n}\n"),
    # The star after a sender's name in a group: the slot for it stays only
    # for an emoji status.
    ("Telegram/SourceFiles/history/view/history_view_message.cpp",
     "\tif (from->isPremium()\n\t\t|| (from->isChannel()\n\t\t\t&& from->emojiStatusId()\n\t\t\t&& from != history()->peer)) {\n",
     "\tif ((from->isPremium() // pluma: no star by a name (ADR 0041)\n\t\t\t&& (from->session().premiumBadgesShown()\n\t\t\t\t|| fromNameStatusId(from)))\n\t\t|| (from->isChannel()\n\t\t\t&& from->emojiStatusId()\n\t\t\t&& from != history()->peer)) {\n"),
    # The star on a privacy row of Premium users.
    ("Telegram/SourceFiles/settings/sections/settings_privacy_security.cpp",
     "\tbadge->showOn(Data::AmPremiumValue(session));\n",
     "\t// pluma: no star: everybody has Premium (ADR 0041).\n\tbadge->showOn(rpl::single(session->premiumBadgesShown()));\n"),
    # "Set as status" in the menu of a custom emoji (tdesktop 7.x).
    ("Telegram/SourceFiles/menu/menu_emoji_status.cpp",
     "\tif (!session->premium()\n\t\t|| !sticker\n\t\t|| sticker->setType != Data::StickersType::Emoji) {\n",
     "\tif (true // pluma: the server does not serve account.updateEmojiStatus\n\t\t|| !session->premium()\n\t\t|| !sticker\n\t\t|| sticker->setType != Data::StickersType::Emoji) {\n"),
    # What leads to the gift store, as D-049 and D-050 close the older ones:
    # the button at the message field of a chat section, and the tile of the
    # QR code's gifts on one's own profile (tdesktop 7.3).
    ("Telegram/SourceFiles/history/view/controls/history_view_compose_controls.cpp",
     "\t\t&& !user->isBot()\n\t\t&& ((disallowed & Type::SendHide)\n",
     "\t\t&& !user->isBot()\n\t\t// pluma: no gift while Premium cannot be bought.\n\t\t&& session().premiumCanBuy()\n\t\t&& ((disallowed & Type::SendHide)\n"),
    ("Telegram/SourceFiles/info/profile/info_profile_qr_gifts.cpp",
     "\t} else if (peer->isSelf()) {\n\t\treturn rpl::single(true);\n\t} else if (const auto channel = peer->asBroadcast()) {\n",
     "\t} else if (peer->isSelf()) {\n\t\t// pluma: no gift store while Premium cannot be bought.\n\t\treturn rpl::single(controller->session().premiumCanBuy());\n\t} else if (const auto channel = peer->asBroadcast()) {\n"),
    # Boosts do not exist here: nothing waits for a level of a channel, no
    # screen, prompt or link offers one.
    ("Telegram/SourceFiles/boxes/peers/edit_peer_info_box.cpp",
     "\t\t\t\t.allowedCustomReactions = counters.level,\n",
     "\t\t\t\t// pluma: custom reactions need no boost level, only the limit.\n\t\t\t\t.allowedCustomReactions = Data::PremiumLimits(\n\t\t\t\t\t&_peer->session()).maxBoostLevel(),\n"),
    ("Telegram/SourceFiles/window/window_peer_menu.cpp",
     "void Filler::addBoostChat() {\n\tif (const auto channel = _peer->asChannel()) {\n\t\tif (channel->isMonoforum()) {\n",
     "void Filler::addBoostChat() {\n\tif (const auto channel = _peer->asChannel()) {\n\t\tif (true || channel->isMonoforum()) { // pluma: boosts do not exist here (ADR 0041)\n"),
    ("Telegram/SourceFiles/window/window_peer_menu.cpp",
     "\t\tif (canGetStats\n\t\t\t|| channel->amCreator()\n\t\t\t|| channel->canPostStories()) {\n\t\t\t_addAction(tr::lng_boosts_title(tr::now), [=] {\n",
     "\t\tif (false // pluma: boosts do not exist here (ADR 0041)\n\t\t\t&& (canGetStats\n\t\t\t|| channel->amCreator()\n\t\t\t|| channel->canPostStories())) {\n\t\t\t_addAction(tr::lng_boosts_title(tr::now), [=] {\n"),
    ("Telegram/SourceFiles/window/window_session_controller.cpp",
     "\t} else if (resolveType == ResolveType::Boost && peer->isChannel()) {\n\t\tresolveBoostState(peer->asChannel());\n",
     "\t} else if (false // pluma: a boost link opens the channel\n\t\t&& resolveType == ResolveType::Boost && peer->isChannel()) {\n\t\tresolveBoostState(peer->asChannel());\n"),
    ("Telegram/SourceFiles/api/api_peer_colors.cpp",
     "\tif (Data::DecideColorIndex(channel) == index) {\n\t\treturn 0;\n\t}\n\tif (profile) {\n",
     "\tif (true || Data::DecideColorIndex(channel) == index) { // pluma: no colour needs a boost level\n\t\treturn 0;\n\t}\n\tif (profile) {\n"),
    ("Telegram/SourceFiles/boxes/peers/edit_peer_permissions_box.cpp",
     "\tstate->boostsUnrestrict = AddBoostsUnrestrictWrapped(\n\t\tinner,\n\t\tpeer,\n\t\tstate->hasSendRestrictions.value());\n",
     "\tstate->boostsUnrestrict = AddBoostsUnrestrictWrapped(\n\t\tinner,\n\t\tpeer,\n\t\trpl::single(false)); // pluma: boosts do not exist here (ADR 0041)\n"),
    ("Telegram/SourceFiles/boxes/peers/edit_peer_color_box.cpp",
     "\t\tif (group) {\n\t\t\tauto colorProducer = state->profileIndex.value(\n",
     "\t\tif (false && group) { // pluma: boosts do not exist here (ADR 0041)\n\t\t\tauto colorProducer = state->profileIndex.value(\n"),
)


def premium_for_everyone(tree):
    for rel, old, new in PREMIUM_FOR_EVERYONE_EDITS:
        tree.replace(rel, old, new)


def verify_premium_for_everyone(tree):
    for rel, old, new in PREMIUM_FOR_EVERYONE_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the edit of task 071 is not there")


# --- Telegram Business --------------------------------------------------------
# Task 105 (ADR 0067): the server serves Telegram Business to everybody with
# Premium (everybody, ADR 0041). The Business button of the settings sits in
# BuildPremiumSection, which task 071 hid whole while Premium cannot be bought;
# now only the purchase buttons (Premium, Stars, TON) are hidden and Business
# shows, with the section's divider. The gift button keeps upstream's own
# premiumCanBuy check. The Business section, for a Premium user, opens the
# editors; its "Do not hide ads" switch (BuildSponsoredSection, with its
# search entry) is not added: Pluma has no ads and does not serve
# account.toggleSponsoredMessages. The settings/business/do-not-hide-ads link
# then only opens the section (checkHighlightControl skips a null button).
SETTINGS_BUSINESS = f"{SOURCES}/settings/sections/settings_business.cpp"
BUSINESS_EDITS = (
    (SETTINGS_MAIN,
     "\tbuilder.addDivider();\n\tbuilder.addSkip();\n\n\tbuilder.addPremiumButton({\n\t\t.id = u\"main/premium\"_q,\n",
     "\tbuilder.addDivider();\n\tbuilder.addSkip();\n\n"
     "\t// pluma: Premium, Stars and TON are the purchase; everybody has Premium\n"
     "\t// (ADR 0041). Business stays (ADR 0067).\n"
     "\tif (session->premiumCanBuy()) {\n"
     "\tbuilder.addPremiumButton({\n\t\t.id = u\"main/premium\"_q,\n"),
    (SETTINGS_MAIN,
     "\t});\n\n\tbuilder.addButton({\n\t\t.id = u\"main/business\"_q,\n",
     "\t});\n\t} // pluma: the purchase buttons end here\n\n\tbuilder.addButton({\n\t\t.id = u\"main/business\"_q,\n"),
    (SETTINGS_BUSINESS,
     "void BuildSponsoredSection(\n\t\tSectionBuilder &builder,\n",
     "// pluma: no ads to hide (ADR 0067), the section is not added.\n"
     "[[maybe_unused]] void BuildSponsoredSection(\n\t\tSectionBuilder &builder,\n"),
    (SETTINGS_BUSINESS,
     "\t}\n\n\tBuildSponsoredSection(builder, state);\n}\n",
     "\t}\n\t// pluma: no ads to hide (ADR 0067), no sponsored section.\n}\n"),
)
# Upstream's text the edits rely on: the section shows for a Premium user, and
# the business button is the one after the purchase buttons.
BUSINESS_KEPT = (
    (SETTINGS_MAIN, "\tif (!session->premiumPossible()) {\n\t\treturn;\n\t}\n"),
    (SETTINGS_MAIN, "\t\t.title = tr::lng_business_title(),\n\t\t.icon = { .icon = &st::menuIconShop },\n"
                    "\t\t.onClick = [=] { showOther(BusinessId()); },\n"),
)


def business(tree):
    for rel, old, new in BUSINESS_EDITS:
        tree.replace(rel, old, new)


def verify_business(tree):
    for rel, old, new in BUSINESS_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the Business edit of task 105 is not there")
    for rel, kept in BUSINESS_KEPT:
        if tree.read(rel).count(kept) != 1:
            raise PatchError(f"{rel}: the Business button is not upstream's; read it")
    if "BuildSponsoredSection(builder" in tree.read(SETTINGS_BUSINESS):
        raise PatchError(f"{SETTINGS_BUSINESS}: the ads switch is still added")


# --- Transcription of voice and round messages ---------------------------------
# The server transcribes for everybody with Premium (task 080, ADR 0041), so
# the button on a voice message and on a round video is upstream's again.
# It never shows on a message that plays once or self-destructs: upstream
# hides it for any media with a ttl (Data::Media::ttlSeconds(), which a
# view-once message has as kTimeToLiveSingleView, data_media_types.h:211),
# in Document::countOptimalSize and Gif::ensureTranscribeButton, the only
# two places that make the button of a voice or round message; the server
# refuses such a message too. No source is edited: upstream changing either
# condition, or making the button anywhere else, stops the patch until that
# place is read.
TRANSCRIBE_TTL_CHECKS = (
    (SOURCES + "/history/view/media/history_view_document.cpp",
     "\t\tconst auto media = _parent->data()->media();\n"
     "\t\tconst auto restricted = !session->premium()\n\t\t\t&& !transcribes->onDevice(_realParent);\n"
     "\t\tif ((media && media->ttlSeconds())\n\t\t\t|| IsHostedInstantViewMedia(_parent)\n"
     "\t\t\t|| _realParent->isScheduled()\n\t\t\t|| _realParent->isAdminLogEntry()\n"
     "\t\t\t|| (restricted\n\t\t\t\t&& !transcribes->freeFor(_realParent)\n"
     "\t\t\t\t&& !transcribes->trialsSupport())\n\t\t\t|| (restricted\n"
     "\t\t\t\t&& _data->duration() > transcribes->trialsMaxLengthMs())) {\n"
     "\t\t\tvoice->transcribe = nullptr;\n\t\t\tvoice->transcribeText = {};\n\t\t} else {\n"),
    (SOURCES + "/history/view/media/history_view_gif.cpp",
     "void Gif::ensureTranscribeButton() const {\n\tconst auto media = _parent->data()->media();\n"
     "\tif (_data->isVideoMessage()\n\t\t&& (!media || !media->ttlSeconds())\n\t\t&& !_parent->data()->isScheduled()\n"),
)
# Every place upstream makes a transcribe button: the two above, and the
# summary of a long text (Message::ensureSummarizeButton), which is not
# audio. Another one is a surface the ttl conditions above do not cover.
TRANSCRIBE_BUTTON = "std::make_unique<TranscribeButton>("
TRANSCRIBE_BUTTONS = {
    SOURCES + "/history/view/media/history_view_document.cpp":
        "\t\t\t\tvoice->transcribe = std::make_unique<TranscribeButton>(\n\t\t\t\t\t_realParent,\n\t\t\t\t\tfalse);\n",
    SOURCES + "/history/view/media/history_view_gif.cpp":
        "\t\t\t_transcribe = std::make_unique<TranscribeButton>(\n\t\t\t\t_realParent,\n\t\t\t\ttrue);\n",
    SOURCES + "/history/view/history_view_message.cpp":
        "\t\t\t\t= std::make_unique<TranscribeButton>(data(), false, true);\n",
}


def transcription(tree):
    for rel, s in TRANSCRIBE_TTL_CHECKS:
        tree.expect(rel, s)
    for rel, s in TRANSCRIBE_BUTTONS.items():
        tree.expect(rel, s)


def verify_transcription(tree):
    for rel, s in TRANSCRIBE_TTL_CHECKS:
        if tree.read(rel).count(s) != 1:
            raise PatchError(f"{rel}: not upstream's transcribe button, which a view-once message "
                             "does not show (task 080)")
    for rel in tree.sources():
        text = tree.scan(rel)
        if TRANSCRIBE_BUTTON not in text:
            continue
        known = TRANSCRIBE_BUTTONS.get(rel)
        if known is None or text.count(known) != 1 or TRANSCRIBE_BUTTON in text.replace(known, ""):
            raise PatchError(f"{rel}: another transcribe button, which the conditions on a view-once "
                             "message (task 080) do not cover")


# --- No AI message editor (task 079) ------------------------------------------
# The AI editor rewrites, proofreads, restyles and translates a typed message
# (ComposeAiBox, CreateAiBox: messages.composeMessageWithAI,
# messages.composeRichMessageWithAI and the aicompose.* tones); Pluma runs no
# language model to answer them (the owner's decision, 2026-11-11). Every AI
# button of a compose field (the chat, the compose controls of other
# sections, the captions of files, GIFs and edits) shows only while
# Ui::HasEnoughLinesForAi says so, which upstream already makes false with
# its "hide-ai-button" option or an empty tone list; it is false always now.
# The rich editor's AI pill, upstream gated only by that option, is never
# made, as with the option on. The Shortcuts settings no longer list the
# shortcut that applies a tone bound in the editor.
AI_BUTTON_FACTORY = SOURCES + "/ui/controls/compose_ai_button_factory.cpp"
AI_IV_EDITOR = SOURCES + "/iv/editor/iv_editor_box.cpp"
AI_SHORTCUTS = SOURCES + "/settings/sections/settings_shortcuts.cpp"
AI_DICTATION = SOURCES + "/history/view/controls/history_view_voice_live_text.cpp"
AI_BOT_INFO = SOURCES + "/boxes/peers/edit_bot_info_box.cpp"
NO_AI_EDITOR_EDITS = (
    (AI_BUTTON_FACTORY,
     "\tif (HideAiButtonOption.value()\n\t\t|| session->data().aiComposeTones().list().empty()) {\n\t\treturn false;\n\t}\n",
     "\tif (true // pluma: no AI editor, Pluma runs no language model (task 079)\n"
     "\t\t|| HideAiButtonOption.value()\n\t\t|| session->data().aiComposeTones().list().empty()) {\n\t\treturn false;\n\t}\n"),
    (AI_IV_EDITOR,
     "\tif (!base::options::value<bool>(Ui::kOptionHideAiButton)) {\n\t\tconst auto session = descriptor.session;\n\t\t_aiPill = ",
     "\tif (false // pluma: no AI editor, Pluma runs no language model (task 079)\n"
     "\t\t&& !base::options::value<bool>(Ui::kOptionHideAiButton)) {\n\t\tconst auto session = descriptor.session;\n\t\t_aiPill = "),
    (AI_SHORTCUTS,
     "\t\t{ C::ComposeAiApplyInPlace, tr::lng_shortcuts_ai_compose_apply() },\n",
     "\t\t// pluma: no AI editor to bind a tone in (task 079).\n"),
    # The styles of a dictated text, and the button by the texts of a bot's
    # profile.
    (AI_DICTATION,
     "\tconst auto enhance = _paused && (has || _original || _styling);\n",
     "\tconst auto enhance = false // pluma: no AI editor (task 079)\n"
     "\t\t&& _paused && (has || _original || _styling);\n"),
    (AI_BOT_INFO,
     "\t\t.addAiButton = hideAi ? AddAi() : addAiButton,\n",
     "\t\t.addAiButton = (true || hideAi) ? AddAi() : addAiButton, // pluma: no AI editor (task 079)\n"),
)
# The other ways to the editor, each of which the edits above close: the
# buttons that ask HasEnoughLinesForAi and the pill. Upstream adding one stops
# the patch until it is read.
NO_AI_EDITOR_GUARDS = (
    (SOURCES + "/history/history_widget.cpp", "Ui::HasEnoughLinesForAi(", 1),
    (SOURCES + "/history/view/controls/history_view_compose_controls.cpp", "Ui::HasEnoughLinesForAi(", 1),
    (SOURCES + "/boxes/send_files_box.cpp", "Ui::HasEnoughLinesForAi(", 1),
    (AI_BUTTON_FACTORY, "HasEnoughLinesForAi(session, field)", 1),
    (AI_IV_EDITOR, "_aiPill = object_ptr<ToolbarPill>(", 1),
    (AI_IV_EDITOR, "ShowComposeAiBox(", 2),
    (AI_IV_EDITOR, "ShowCreateAiBox(", 1),
)


# Every place that opens the editor, {file: how many}: one in another file is
# a new way into it.
AI_OPENERS = re.compile(r"\b(?:ShowComposeAiBox|ShowCreateAiBox)\(|\bBox\(ComposeAiBox\b")
AI_OPENERS_KEPT = {
    "boxes/compose_ai_box.cpp": 2,
    "boxes/compose_ai_box.h": 1,
    "boxes/create_ai_box.cpp": 1,
    "boxes/create_ai_box.h": 1,
    "boxes/peers/edit_bot_info_box.cpp": 1,
    "history/history_widget.cpp": 1,
    "history/view/controls/history_view_compose_controls.cpp": 1,
    "history/view/controls/history_view_voice_live_text.cpp": 1,
    "iv/editor/iv_editor_box.cpp": 3,
    "ui/controls/compose_ai_button_factory.cpp": 1,
}


def no_ai_editor(tree):
    for rel, old, new in NO_AI_EDITOR_EDITS:
        tree.replace(rel, old, new)


def verify_no_ai_editor(tree):
    for rel, old, new in NO_AI_EDITOR_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the AI editor is offered again")
    for rel, s, count in NO_AI_EDITOR_GUARDS:
        found = tree.read(rel).count(s)
        if found != count:
            raise PatchError(f"{rel}: {found} occurrences of {s!r}, expected {count}; another way into the AI editor")
    for rel in tree.sources():
        found = len(AI_OPENERS.findall(tree.scan(rel)))
        if found > AI_OPENERS_KEPT.get(rel[len(SOURCES) + 1:], 0):
            raise PatchError(f"{rel}: {found} places open the AI editor; another way into the AI editor")


def no_ai_editor_edited():
    """The files no_ai_editor() edits."""
    return tuple(sorted({rel for rel, _, _ in NO_AI_EDITOR_EDITS}))


# --- News and speech recognition -----------------------------------------------
# The owner's decisions on tdesktop 7.5. News (the posts of one's channels and
# recommended ones, dialogs/dialogs_news_*) stays in the app and shows only when
# news_feed of the app config says "enabled" or "premium"; upstream shows it
# without the key, so also before the first app config. NewsAvailable is the one
# reader of the key, and every entry asks it: the main menu, "Add to News" of a
# channel and of an article, and a channel's membership (UsesNewsSubscription).
# Voice messages are recognised on the device by default for everybody, as they
# are upstream without Premium, which every user has; the cloud is the choice of
# the settings (speech_settings.cpp, VoiceCloudInEffect), and the server's while
# it lists no models or speech_to_text of the app config turns them off.
NEWS_FEED = SOURCES + "/api/api_news_feed.cpp"
SPEECH_SETTINGS = SOURCES + "/speech/speech_settings.cpp"
NEWS_AND_SPEECH_EDITS = (
    # No AI editor, no "AI rewrite" of a dictated text (task 079).
    (LANG, "Transcription is done on your device. Only an AI rewrite you choose, like Enhance, sends the text to Pluma.",
     "Transcription is done on your device."),
    (NEWS_FEED,
     "\t\tu\"news_feed\"_q,\n\t\tu\"enabled\"_q);\n",
     "\t\tu\"news_feed\"_q,\n\t\tu\"disabled\"_q); // pluma: only when the server says so\n"),
    (SPEECH_SETTINGS,
     "\t\t&& Core::App().settings().readPref<bool>(kVoiceCloudKey, true);\n",
     "\t\t// pluma: on the device unless the user chose the cloud.\n"
     "\t\t&& Core::App().settings().readPref<bool>(kVoiceCloudKey, false);\n"),
)


def news_and_speech(tree):
    for rel, old, new in NEWS_AND_SPEECH_EDITS:
        tree.replace(rel, old, new)


def verify_news_and_speech(tree):
    for rel, old, new in NEWS_AND_SPEECH_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text:
            raise PatchError(f"{rel}: not Pluma's default ({new.splitlines()[-1].strip()})")
    for rel in tree.sources():
        text = tree.scan(rel)
        if text.count('u"news_feed"_q') != (rel == NEWS_FEED):
            raise PatchError(f"{rel}: another reader of news_feed; News shows only when the server says so")
        if "kVoiceCloudKey" in text and (rel != SPEECH_SETTINGS or text.count("readPref<bool>(kVoiceCloudKey") != 1):
            raise PatchError(f"{rel}: another reader of the choice between the device and the cloud")


def news_and_speech_edited():
    """The files news_and_speech() edits."""
    return tuple(rel for rel, _, _ in NEWS_AND_SPEECH_EDITS)



# --- The language of a recorded message ---------------------------------------
# Task 127 of the server repository (ADR 0077). Upstream chooses the language of
# a voice message by tinylid alone: 60 % after half a second of speech downloads
# any language's model, and without a verdict the first model on the device is
# used; one mistake and Russian messages are written in Arabic. Here the app
# knows the person's languages, Russian first: without a verdict the message is
# read in Russian; another language needs a verdict as sure as a live text's for
# the speech heard (SureAt), never under 60 %; else the person's languages are
# compared. Without candidates RecordedRoute is upstream's (its tests). The
# Russian model, tinylid and the VAD are downloaded ahead, with the automatic
# download of voice messages on.
SPEECH_ROUTING = SOURCES + "/speech/speech_routing.cpp"
SPEECH_ROUTING_H = SOURCES + "/speech/speech_routing.h"
SPEECH_TRANSCRIBER = SOURCES + "/speech/speech_transcriber.cpp"
SPEECH_STORE = SOURCES + "/speech/speech_store.cpp"
SPEECH_STORE_H = SOURCES + "/speech/speech_store.h"
SPEECH_LANGUAGE_EDITS = (
    (SPEECH_ROUTING_H,
     "\tbool autoDownload = false;\n};\n",
     "\tbool autoDownload = false;\n"
     "\tbool recorded = false; // pluma: someone's message, any language in it\n};\n"),
    (SPEECH_ROUTING_H,
     "\tFn<bool(const QString &key)> downloaded,\n"
     "\tconst std::vector<QString> &labels,\n"
     "\tconst std::vector<float> &probabilities);\n",
     "\tFn<bool(const QString &key)> downloaded,\n"
     "\tconst std::vector<QString> &labels,\n"
     "\tconst std::vector<float> &probabilities,\n"
     "\tconst std::vector<QString> &candidates = {}, // pluma: the person's\n"
     "\tint speechMs = 0);\n"),
    (SPEECH_ROUTING,
     "\tif (base == u\"en\"_q\n\t\t|| ranges::contains(context.candidates, base)\n",
     "\tif (context.recorded // pluma\n\t\t|| base == u\"en\"_q\n\t\t|| ranges::contains(context.candidates, base)\n"),
    (SPEECH_ROUTING,
     "\t\tconst std::vector<QString> &labels,\n"
     "\t\tconst std::vector<float> &probabilities) {\n"
     "\tconst auto context = RouteContext{\n"
     "\t\t.downloaded = std::move(downloaded),\n"
     "\t\t.autoDownload = true, // the caller decides if a model may download\n"
     "\t};\n",
     "\t\tconst std::vector<QString> &labels,\n"
     "\t\tconst std::vector<float> &probabilities,\n"
     "\t\tconst std::vector<QString> &candidates,\n"
     "\t\tint speechMs) {\n"
     "\tconst auto context = RouteContext{\n"
     "\t\t.candidates = candidates,\n"
     "\t\t.downloaded = std::move(downloaded),\n"
     "\t\t.autoDownload = true, // the caller decides if a model may download\n"
     "\t\t.recorded = !candidates.empty(),\n"
     "\t};\n"),
    (SPEECH_ROUTING,
     "\tconst auto start = StartingRoute(list, context);\n"
     "\tconst auto verdict = TakeVerdict(labels, probabilities, kFinalSureAt);\n",
     "\tauto start = StartingRoute(list, context);\n"
     "\tif (start && context.recorded && start->bases.size() > 1) {\n"
     "\t\tstart->bases.resize(1); // pluma: without a verdict, the first alone\n"
     "\t}\n"
     "\tconst auto verdict = TakeVerdict(labels, probabilities, kFinalSureAt);\n"),
    (SPEECH_ROUTING,
     "\t\treturn start;\n"
     "\t} else if (verdict.sure) {\n"
     "\t\treturn RouteFor(list, context, *start, verdict.language);\n"
     "\t} else if (verdict.probability >= kFinalSureAt) {\n"
     "\t\treturn std::nullopt;\n"
     "\t}\n",
     "\t\treturn start;\n"
     "\t}\n"
     "\t// pluma: a language that isn't the person's needs a surer verdict.\n"
     "\tconst auto foreign = context.recorded\n"
     "\t\t&& !ranges::contains(candidates, verdict.language);\n"
     "\tconst auto sureAt = foreign\n"
     "\t\t? std::max(kFinalSureAt, SureAt(speechMs))\n"
     "\t\t: kFinalSureAt;\n"
     "\tif (verdict.sure && verdict.probability >= sureAt) {\n"
     "\t\treturn RouteFor(list, context, *start, verdict.language);\n"
     "\t} else if (!verdict.sure && verdict.probability >= kFinalSureAt) {\n"
     "\t\treturn std::nullopt;\n"
     "\t} else if (context.recorded) {\n"
     "\t\t// pluma: else theirs are compared.\n"
     "\t\tauto own = probabilities;\n"
     "\t\tfor (auto i = 0; i != int(labels.size()); ++i) {\n"
     "\t\t\tif (!ranges::contains(candidates, labels[i])) {\n"
     "\t\t\t\town[i] = 0.f;\n"
     "\t\t\t}\n"
     "\t\t}\n"
     "\t\tconst auto among = RouteAmong(list, context, *start, labels, own);\n"
     "\t\treturn among ? among : start;\n"
     "\t}\n"),
    (SPEECH_TRANSCRIBER,
     "\t\tconst std::vector<int16> &samples,\n"
     "\t\tconst std::atomic<bool> &stopped) {\n"
     "\tconst auto count = std::min(int(samples.size()), kIdentifierSamples);\n"
     "\tconst auto speech = SpeechOnly(gsl::make_span(samples.data(), count));\n",
     "\t\tconst std::vector<int16> &samples,\n"
     "\t\tconst std::atomic<bool> &stopped,\n"
     "\t\tint &speechMs) {\n"
     "\tconst auto count = std::min(int(samples.size()), kIdentifierSamples);\n"
     "\tconst auto speech = SpeechOnly(gsl::make_span(samples.data(), count));\n"
     "\tspeechMs = int(speech.size()) / kSamplesPerMs;\n"),
    (SPEECH_TRANSCRIBER,
     "} // namespace\n\nstruct Transcriber::Heard {\n",
     "// pluma: the languages a message is likely in: Russian, the app's, the\n"
     "// keyboard's and the ones chosen in the settings.\n"
     "[[nodiscard]] std::vector<QString> PersonLanguages() {\n"
     "\tauto tags = std::vector<QString>{\n"
     "\t\tHomeLanguage(),\n"
     "\t\tLang::GetInstance().id(),\n"
     "\t};\n"
     "\tfor (const auto &tag : Platform::KeyboardLanguages()) {\n"
     "\t\ttags.push_back(tag);\n"
     "\t}\n"
     "\tfor (const auto &base : EnabledLanguages()) {\n"
     "\t\ttags.push_back(base);\n"
     "\t}\n"
     "\treturn KeyboardCandidates(tags);\n"
     "}\n\n"
     "} // namespace\n\nstruct Transcriber::Heard {\n"),
    (SPEECH_TRANSCRIBER,
     "\tstd::vector<float> probabilities;\n\tbool tooLong = false;\n",
     "\tstd::vector<float> probabilities;\n\tint speechMs = 0;\n\tbool tooLong = false;\n"),
    (SPEECH_TRANSCRIBER,
     "\t\t\tresult.samples,\n\t\t\t*stopped);\n",
     "\t\t\tresult.samples,\n\t\t\t*stopped,\n\t\t\tresult.speechMs);\n"),
    (SPEECH_TRANSCRIBER,
     "\t\tresult.labels,\n\t\tresult.probabilities);\n",
     "\t\tresult.labels,\n\t\tresult.probabilities,\n\t\tPersonLanguages(),\n\t\tresult.speechMs);\n"),
    (SPEECH_TRANSCRIBER,
     "#include \"media/media_audio_waveform.h\"\n"
     "#include \"speech/speech_catalog.h\"\n"
     "#include \"speech/speech_native.h\"\n",
     "#include \"lang/lang_instance.h\"\n"
     "#include \"media/media_audio_waveform.h\"\n"
     "#include \"platform/platform_specific.h\"\n"
     "#include \"speech/speech_catalog.h\"\n"
     "#include \"speech/speech_native.h\"\n"
     "#include \"speech/speech_routing.h\"\n"
     "#include \"speech/speech_settings.h\"\n"),
    (SPEECH_STORE_H,
     "[[nodiscard]] bool AutoDownload(not_null<Main::Session*> session);\n",
     "// pluma: the language of Pluma's people, first among a recorded message's.\n"
     "[[nodiscard]] inline QString HomeLanguage() {\n"
     "\treturn u\"ru\"_q;\n"
     "}\n\n"
     "[[nodiscard]] bool AutoDownload(not_null<Main::Session*> session);\n"),
    (SPEECH_STORE_H,
     "\tvoid checkLanguageIdentifier();\n",
     "\tvoid checkLanguageIdentifier();\n"
     "\tvoid preloadHomeLanguage();\n"),
    (SPEECH_STORE_H,
     "\tuint64 _lidChecked = 0;\n",
     "\tuint64 _lidChecked = 0;\n"
     "\tbase::flat_map<uint64, int> _preloadTries; // pluma\n"),
    (SPEECH_STORE,
     "#include \"base/platform/base_platform_file_utilities.h\"\n",
     "#include \"base/platform/base_platform_file_utilities.h\"\n"
     "#include \"core/application.h\"\n"
     "#include \"core/core_settings.h\"\n"),
    (SPEECH_STORE,
     "constexpr auto kChunkSize = 64 * 1024;\n",
     "constexpr auto kChunkSize = 64 * 1024;\n"
     "constexpr auto kPreloadTries = 2; // pluma\n"
     "constexpr auto kPreloadDeclinedKey = std::string_view(\n"
     "\t\"speech.preload_declined\");\n"),
    (SPEECH_STORE,
     "template <typename Installed>\n[[nodiscard]] auto FindInstalled(",
     "// pluma: the person deleted the models: none comes by itself until one is\n"
     "// needed.\n"
     "[[nodiscard]] bool PreloadDeclined() {\n"
     "\treturn Core::App().settings().readPref<bool>(kPreloadDeclinedKey, false);\n"
     "}\n\n"
     "void SetPreloadDeclined(bool declined) {\n"
     "\tif (PreloadDeclined() != declined) {\n"
     "\t\tCore::App().settings().writePref<bool>(kPreloadDeclinedKey, declined);\n"
     "\t}\n"
     "}\n\n"
     "template <typename Installed>\n[[nodiscard]] auto FindInstalled("),
    (SPEECH_STORE,
     "void Store::deleteAll(FnMut<void(bool ok)> done) {\n",
     "void Store::deleteAll(FnMut<void(bool ok)> done) {\n"
     "\tSetPreloadDeclined(true); // pluma\n"),
    (SPEECH_STORE,
     "\tif (!entries) {\n"
     "\t\tdone({});\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tstartDownload(key, *entries, crl::guard(",
     "\tif (!entries) {\n"
     "\t\tdone({});\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tSetPreloadDeclined(false); // pluma: models are wanted again\n"
     "\tstartDownload(key, *entries, crl::guard("),
    (SPEECH_STORE,
     "\t} else {\n"
     "\t\tstartDownload(key, *entries, std::move(done));\n"
     "\t}\n",
     "\t} else {\n"
     "\t\tSetPreloadDeclined(false); // pluma: models are wanted again\n"
     "\t\tstartDownload(key, *entries, std::move(done));\n"
     "\t}\n"),
    (SPEECH_STORE,
     "\t\t\tcheckLanguageIdentifier();\n",
     "\t\t\tcheckLanguageIdentifier();\n"
     "\t\t\tpreloadHomeLanguage();\n"),
    (SPEECH_STORE,
     "void Store::armStalls() {\n",
     "// pluma: Russian with the VAD, and tinylid, before anyone asks for them.\n"
     "void Store::preloadHomeLanguage() {\n"
     "\tconst auto session = source();\n"
     "\tif (!session\n"
     "\t\t|| !_catalog->supported(session)\n"
     "\t\t|| !AutoDownload(session)\n"
     "\t\t|| PreloadDeclined()) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tconst auto ahead = [&](const QString &key) {\n"
     "\t\tif (downloaded(key) || _downloads.contains(key)) {\n"
     "\t\t\treturn;\n"
     "\t\t}\n"
     "\t\tconst auto entries = wanted(key, true);\n"
     "\t\tif (!entries) {\n"
     "\t\t\treturn;\n"
     "\t\t}\n"
     "\t\t// A file that fails again and again isn't asked for without end.\n"
     "\t\tauto start = false;\n"
     "\t\tfor (const auto &entry : *entries) {\n"
     "\t\t\tif (_preloadTries[entry.document.id]++ < kPreloadTries) {\n"
     "\t\t\t\tstart = true;\n"
     "\t\t\t}\n"
     "\t\t}\n"
     "\t\tif (start) {\n"
     "\t\t\tstartDownload(key, *entries, nullptr);\n"
     "\t\t}\n"
     "\t};\n"
     "\tahead(LanguageIdentifierKey());\n"
     "\tif (const auto model = _catalog->model(HomeLanguage())) {\n"
     "\t\tahead(model->key);\n"
     "\t}\n"
     "}\n\n"
     "void Store::armStalls() {\n"),
)


def speech_language(tree):
    for rel, old, new in SPEECH_LANGUAGE_EDITS:
        tree.replace(rel, old, new)


def verify_speech_language(tree):
    for rel, _, new in SPEECH_LANGUAGE_EDITS:
        if tree.read(rel).count(new) != 1:
            line = next((x for x in new.splitlines() if "pluma" in x), new.splitlines()[0])
            raise PatchError(f"{rel}: the language of recorded messages, {line.strip()!r}, is not there")


def speech_language_edited():
    """The files speech_language() edits."""
    return tuple(dict.fromkeys(rel for rel, _, _ in SPEECH_LANGUAGE_EDITS))


# --- The screens of the login code -------------------------------------------
# Task 076 of the server repository. The server tells by the type of
# auth.sentCode where the code went, so that the screen says the truth:
# - sentCodeTypeApp: to the person's other Pluma session; the native screen,
#   with "Didn't get the code?" in place of "Send code via SMS";
# - sentCodeTypeFragmentSms: to the person's own Telegram, in a message from
#   the server's account; url is tg://resolve of that account, or empty. The
#   layout of upstream's Fragment screen (intro_code.cpp:52-57, :94-100,
#   :365-371, :422-436) with Pluma's texts and no Fragment logo: Pluma has no
#   Fragment numbers;
# - sentCodeTypeSms: the code did not reach Telegram (Pluma sends no SMS).
#   The same layout: the path in Telegram's privacy settings, a button to
#   them, and "Send again" after the countdown of next_type and timeout.
# "Didn't get the code?" calls auth.resendCode, on the same screen, which
# then follows the new answer; upstream took every resent code for an SMS
# (intro_code.cpp:469). With no next_type nothing more can be sent: a box
# sends the person to the administrator; nothing leads to Telegram's support.
# The buttons open the real Telegram with tg://, which Pluma does not handle
# (SCHEME_FILES); Telegram Desktop routes tg://settings/phone_privacy to
# Privacy > Phone Number (core/deep_links/deep_links_settings.cpp:2125-2128).
# Whether an app handles tg:// is not known reliably on the desktop systems
# (sandboxes of Flatpak and Snap, xdg-open succeeding without a handler), so
# the buttons show always, as the task's design says for Desktop.
# The texts name the real Telegram: they are added after rebrand(), and
# verify_brand() keeps them by key and exact value. Other languages come from
# the server's language pack of tdesktop.
INTRO_CODE = SOURCES + "/intro/intro_code.cpp"
INTRO_CODE_H = SOURCES + "/intro/intro_code.h"
INTRO_STEP = SOURCES + "/intro/intro_step.cpp"
INTRO_STEP_H = SOURCES + "/intro/intro_step.h"
INTRO_WIDGET = SOURCES + "/intro/intro_widget.cpp"
INTRO_WIDGET_H = SOURCES + "/intro/intro_widget.h"
MAIN_WINDOW = SOURCES + "/window/main_window.cpp"
MAIN_WINDOW_H = SOURCES + "/window/main_window.h"
MAINWINDOW = SOURCES + "/mainwindow.cpp"
MAINWINDOW_H = SOURCES + "/mainwindow.h"

# The built-in English, as lang.strings writes it, after this entry.
LOGIN_CODE_STRINGS_AFTER = '"lng_intro_fragment_button" = "Open Fragment";\n'
LOGIN_CODE_STRINGS = {
    "lng_pluma_code_telegram_title": "Check Telegram",
    "lng_pluma_code_telegram_about": "We've sent the code for **{phone_number}** to your Telegram, "
                                     "in a message from the Pluma account.",
    "lng_pluma_code_telegram_button": "Open Telegram",
    "lng_pluma_code_no_code": "Didn't get the code?",
    "lng_pluma_code_failed_title": "Code didn't reach Telegram",
    "lng_pluma_code_failed_about": "The code for **{phone_number}** didn't reach your Telegram. "
                                   "Let Telegram find you by your number: **Settings → Privacy and Security "
                                   "→ Phone Number → Who can find me by my number? → Everybody**."
                                   "\\n\\nNo Telegram? Ask the administrator for the code and enter it here.",
    "lng_pluma_code_failed_button": "Open Telegram settings",
    "lng_pluma_code_resend_in": "Send again in {time}",
    "lng_pluma_code_resend": "Send again",
    "lng_pluma_code_sending": "Sending…",
    "lng_pluma_code_admin_title": "Ask the administrator",
    "lng_pluma_code_admin_text": "Ask the Pluma administrator for your code and enter it here.",
}

# The one tg:// link of the sources, which opens Telegram's own settings.
TELEGRAM_SETTINGS_LINK = 'u"tg://settings/phone_privacy"_q'

LOGIN_CODE_TITLE_OLD = """\
\tsetTitleText(_isFragment.value(
\t) | rpl::map([=](bool isFragment) {
\t\treturn !isFragment
\t\t\t? rpl::single(Ui::FormatPhone(getData()->phone))
\t\t\t: tr::lng_intro_fragment_title();
\t}) | rpl::flatten_latest());
"""
LOGIN_CODE_TITLE_NEW = """\
\t// pluma: the code in the person's own Telegram, or not delivered there
\t// (task 076); Pluma has no Fragment numbers.
\tsetTitleText(_mode.value(
\t) | rpl::map([=](Mode mode) {
\t\treturn (mode == Mode::Telegram)
\t\t\t? tr::lng_pluma_code_telegram_title()
\t\t\t: (mode == Mode::Undelivered)
\t\t\t? tr::lng_pluma_code_failed_title()
\t\t\t: rpl::single(Ui::FormatPhone(getData()->phone));
\t}) | rpl::flatten_latest());

\t// pluma: on the screens of task 076 a description longer than the three
\t// lines upstream lays out above the field moves the field, the row under
\t// it and the button down by what it has more; the native screens keep
\t// upstream's layout.
\trpl::combine(
\t\tdescriptionHeightValue(),
\t\t_mode.value()
\t) | rpl::on_next([=](int height, Mode mode) {
\t\tconst auto room = st::introDescription.style.lineHeight * 3;
\t\tsetContentShift((mode == Mode::Telegram || mode == Mode::Undelivered)
\t\t\t? std::max(height - room, 0)
\t\t\t: 0);
\t}, lifetime());
\tcontentShiftValue(
\t) | rpl::on_next([=](int) {
\t\tupdateControlsGeometry();
\t}, lifetime());
"""

LOGIN_CODE_CALL_TEXT_OLD = "void CodeWidget::updateCallText() {\n\tauto text = ([this]() -> QString {\n"
LOGIN_CODE_CALL_TEXT_NEW = """\
void CodeWidget::updateCallText() {
\t// pluma: the screens of task 076 have no call. The row under the field
\t// holds the countdown to "Send again" (the server's timeout, or its
\t// FLOOD_WAIT), the request being sent, or the link.
\tconst auto mode = _mode.current();
\tif (mode != Mode::Default) {
\t\tconst auto resendAt = std::max(
\t\t\t(mode == Mode::Undelivered)
\t\t\t\t? getData()->codeResendAt
\t\t\t\t: crl::time(0),
\t\t\t_resendFloodUntil);
\t\tconst auto left = int(std::max(
\t\t\t(resendAt - crl::now() + 999) / 1000,
\t\t\tcrl::time(0)));
\t\tif (!left) {
\t\t\t_resendTimer.cancel();
\t\t} else if (!_resendTimer.isActive()) {
\t\t\t_resendTimer.callEach(1000);
\t\t}
\t\tconst auto text = _noTelegramCodeRequestId
\t\t\t? tr::lng_pluma_code_sending(tr::now)
\t\t\t: left
\t\t\t? tr::lng_pluma_code_resend_in(
\t\t\t\ttr::now,
\t\t\t\tlt_time,
\t\t\t\tu"%1:%2"_q.arg(left / 60).arg(left % 60, 2, 10, QChar('0')))
\t\t\t: QString();
\t\t_noTelegramCode->setText(
\t\t\t(mode == Mode::Undelivered && getData()->codeResendable)
\t\t\t\t? tr::lng_pluma_code_resend(tr::now)
\t\t\t\t: tr::lng_pluma_code_no_code(tr::now));
\t\t_noTelegramCode->setVisible(text.isEmpty() && !animating());
\t\t_callLabel->setText(text);
\t\t_callLabel->setVisible(!text.isEmpty() && !animating());
\t\treturn;
\t}
\tauto text = ([this]() -> QString {
"""

LOGIN_CODE_DESC_TEXT = """\
\tconst auto byTelegram = getData()->codeByTelegram;
\t// pluma: the code went to the person's own Telegram (FragmentSms), or
\t// did not reach it (Sms: Pluma sends no SMS); task 076.
\tconst auto mode = getData()->codeInTelegram
\t\t? Mode::Telegram
\t\t: getData()->codeUndelivered
\t\t? Mode::Undelivered
\t\t: byTelegram
\t\t? Mode::App
\t\t: Mode::Default;
\t_mode.force_assign(mode);
\tconst auto phone = [&] {
\t\treturn rpl::single(
\t\t\tTextWithEntities::Simple(Ui::FormatPhone(getData()->phone)));
\t};
\tconst auto emailPattern = !getData()->emailPatternSetup.isEmpty()
\t\t? getData()->emailPatternSetup
\t\t: getData()->emailPatternLogin;
\tsetDescriptionText(!emailPattern.isEmpty()
\t\t? tr::lng_intro_email_confirm_subtitle(
\t\t\tlt_email,
\t\t\trpl::single(Ui::Text::WrapEmailPattern(emailPattern)),
\t\t\ttr::marked)
\t\t: (mode == Mode::Telegram)
\t\t? tr::lng_pluma_code_telegram_about(
\t\t\tlt_phone_number,
\t\t\tphone(),
\t\t\ttr::rich)
\t\t: (mode == Mode::Undelivered)
\t\t? tr::lng_pluma_code_failed_about(
\t\t\tlt_phone_number,
\t\t\tphone(),
\t\t\ttr::rich)
\t\t: (byTelegram ? tr::lng_code_from_telegram : tr::lng_code_desc)(
\t\t\ttr::rich));
\tif (mode != Mode::Default) {
\t\t_callTimer.cancel();
\t} else {
\t\t_noTelegramCode->hide();
\t\t_callStatus = getData()->callStatus;
\t\t_callTimeout = getData()->callTimeout;
\t\tif (_callStatus == CallStatus::Waiting && !_callTimer.isActive()) {
\t\t\t_callTimer.callEach(1000);
\t\t}
\t}
\tupdateCallText();"""

LOGIN_CODE_SUBMIT = """\
\t// pluma: the buttons of task 076 open the real Telegram: the chat with
\t// the code, or its privacy settings of the phone number.
\tconst auto mode = _mode.current();
\tif (mode == Mode::Undelivered) {
\t\tFile::OpenUrl(""" + TELEGRAM_SETTINGS_LINK + """);
\t} else if (mode == Mode::Telegram
\t\t&& !getData()->codeByFragmentUrl.isEmpty()) {
\t\tFile::OpenUrl(getData()->codeByFragmentUrl);
\t} else {
\t\t_code->requestCode();
\t}"""

LOGIN_CODE_NEXT_TEXT = """\
\treturn _mode.value(
\t) | rpl::map([=](Mode mode) {
\t\t// pluma: no chat to open, no button (task 076).
\t\treturn (mode == Mode::Telegram)
\t\t\t? (getData()->codeByFragmentUrl.isEmpty()
\t\t\t\t? rpl::single(QString())
\t\t\t\t: tr::lng_pluma_code_telegram_button())
\t\t\t: (mode == Mode::Undelivered)
\t\t\t? tr::lng_pluma_code_failed_button()
\t\t\t: Step::nextButtonText();
\t}) | rpl::flatten_latest();"""

LOGIN_CODE_NEXT_STYLE = """\
\t// pluma: the step's own button, with no Fragment logo (task 076).
\treturn rpl::single(static_cast<const style::RoundButton*>(nullptr));"""

LOGIN_CODE_NO_CODE = """\
\tif (_noTelegramCodeRequestId) {
\t\treturn;
\t}
\t// pluma: with nothing more to send the code by, the administrator gives
\t// it; no SMS and no Telegram support (task 076).
\tif (!getData()->codeResendable) {
\t\tshowAdministratorBox();
\t\treturn;
\t}
\t_noTelegramCodeRequestId = api().request(MTPauth_ResendCode(
\t\tMTP_flags(0),
\t\tMTP_string(getData()->phone),
\t\tMTP_bytes(getData()->phoneHash),
\t\tMTPstring() // reason
\t)).done([=](const MTPauth_SentCode &result) {
\t\tnoTelegramCodeDone(result);
\t}).fail([=](const MTP::Error &error) {
\t\tnoTelegramCodeFail(error);
\t}).handleFloodErrors().send();
\tupdateCallText(); // pluma: "Sending..." in the row"""

LOGIN_CODE_NO_CODE_FAIL = """\
\t_noTelegramCodeRequestId = 0;
\tconst auto &type = error.type();
\tconst auto flood = MTP::IsFloodError(error);
\tconst auto unavailable = (type == u"SEND_CODE_UNAVAILABLE"_q);
\tif (flood) {
\t\t// pluma: no "Send again" before the wait of FLOOD_WAIT_X is over.
\t\tconst auto seconds = type.mid(type.lastIndexOf('_') + 1).toInt();
\t\t_resendFloodUntil = crl::now() + seconds * crl::time(1000);
\t} else if (unavailable) {
\t\t// pluma: nothing more to send the code by (task 076).
\t\tgetData()->codeResendable = false;
\t}
\tupdateCallText(); // pluma: the link or the countdown back in the row
\tif (flood) {
\t\tshowCodeError(tr::lng_flood_error());
\t} else if (unavailable) {
\t\tshowAdministratorBox(); // pluma
\t} else if (type == u"PHONE_CODE_EXPIRED"_q) {
\t\tgoBack(); // pluma: as codeSubmitFail, not the error's name
\t} else if (!MTP::IgnoreError(error)) {
\t\tshowCodeError(rpl::single(Lang::ErrorText(type))); // pluma: the code to the log (task 118)
\t}"""

LOGIN_CODE_ADMINISTRATOR_BOX = """\
void CodeWidget::showAdministratorBox() {
\t// pluma: with nothing more to send the code by, the administrator gives
\t// it (task 076).
\tUi::show(Ui::MakeInformBox({
\t\t.text = tr::lng_pluma_code_admin_text(),
\t\t.title = tr::lng_pluma_code_admin_title(),
\t}));
}
"""

# Whole functions of intro_code.cpp: (head, body, what the replaced one had).
LOGIN_CODE_BODIES = (
    ("void CodeWidget::updateDescText() {\n", LOGIN_CODE_DESC_TEXT,
     ("_isFragment = isFragment;", "tr::lng_intro_fragment_about(", "_callTimer.callEach(1000);")),
    ("void CodeWidget::submit() {\n", LOGIN_CODE_SUBMIT, ("File::OpenUrl(getData()->codeByFragmentUrl);",)),
    ("rpl::producer<QString> CodeWidget::nextButtonText() const {\n", LOGIN_CODE_NEXT_TEXT,
     ("tr::lng_intro_fragment_button()",)),
    ("rpl::producer<const style::RoundButton*> CodeWidget::nextButtonStyle() const {\n", LOGIN_CODE_NEXT_STYLE,
     ("&st::introFragmentButton",)),
    ("void CodeWidget::noTelegramCode() {\n", LOGIN_CODE_NO_CODE, ("MTPauth_ResendCode(", "noTelegramCodeFail(error);")),
    ("void CodeWidget::noTelegramCodeFail(const MTP::Error &error) {\n", LOGIN_CODE_NO_CODE_FAIL,
     ('u"SEND_CODE_UNAVAILABLE"_q',)),
)

LOGIN_CODE_EDITS = (
    # The data of the step: what the server answered (intro_step.cpp:359-372).
    (INTRO_WIDGET_H, "\tQString codeByFragmentUrl;\n",
     "\tQString codeByFragmentUrl;\n"
     "\t// pluma: the code went to the person's own Telegram (FragmentSms) or\n"
     "\t// did not reach it (Sms: Pluma sends no SMS), whether auth.resendCode\n"
     "\t// has another way (next_type) and from when (timeout); task 076.\n"
     "\tbool codeInTelegram = false;\n"
     "\tbool codeUndelivered = false;\n"
     "\tbool codeResendable = false;\n"
     "\tcrl::time codeResendAt = 0;\n"),
    (INTRO_STEP, "\tgetData()->codeByTelegram = false;\n\tgetData()->codeByFragmentUrl = QString();\n",
     "\tgetData()->codeByTelegram = false;\n\tgetData()->codeByFragmentUrl = QString();\n"
     "\t// pluma: task 076 (Data::codeInTelegram).\n"
     "\tgetData()->codeInTelegram = false;\n"
     "\tgetData()->codeUndelivered = false;\n"
     "\tgetData()->codeResendable = data.vnext_type().has_value();\n"
     "\tconst auto timeout = data.vtimeout().value_or(0);\n"
     "\tgetData()->codeResendAt = (timeout > 0)\n"
     "\t\t? (crl::now() + timeout * crl::time(1000))\n"
     "\t\t: 0;\n"),
    (INTRO_STEP, "\t}, [&](const MTPDauth_sentCodeTypeSms &data) {\n\t\tgetData()->codeLength = data.vlength().v;\n",
     "\t}, [&](const MTPDauth_sentCodeTypeSms &data) {\n"
     "\t\tgetData()->codeUndelivered = true; // pluma\n"
     "\t\tgetData()->codeLength = data.vlength().v;\n"),
    (INTRO_STEP, "\t\tgetData()->codeByFragmentUrl = qs(data.vurl());\n",
     "\t\tgetData()->codeInTelegram = true; // pluma\n"
     "\t\tgetData()->codeByFragmentUrl = qs(data.vurl());\n"),
    # A step's description may move what is under it (the code step's texts):
    # by contentShift, animated on the step on view. The content rises as
    # far as the window needs to keep the next button and the language link
    # under it in view, and the window keeps the height the step needs, as
    # it does for its bars (Window::MainWindow::computeMinHeight()).
    (INTRO_STEP_H, "\t[[nodiscard]] int contentTop() const;\n",
     "\t[[nodiscard]] int contentTop() const;\n"
     "\t// pluma: how far a longer description moves the content under it,\n"
     "\t// the next button included, and the height the step then needs, or\n"
     "\t// 0 when the window's own minimum is enough (task 076).\n"
     "\t[[nodiscard]] int contentShift() const {\n"
     "\t\treturn _contentShift.current();\n"
     "\t}\n"
     "\t[[nodiscard]] rpl::producer<int> contentShiftValue() const {\n"
     "\t\treturn _contentShift.value();\n"
     "\t}\n"
     "\t[[nodiscard]] rpl::producer<int> requiredHeightValue() const {\n"
     "\t\treturn _requiredHeight.value();\n"
     "\t}\n"),
    (INTRO_STEP_H, "\tvoid setDescriptionText(v::text::data &&descriptionText);\n",
     "\tvoid setDescriptionText(v::text::data &&descriptionText);\n"
     "\t[[nodiscard]] rpl::producer<int> descriptionHeightValue() const; // pluma\n"
     "\tvoid setContentShift(int shift); // pluma\n"),
    (INTRO_STEP_H, "\t[[nodiscard]] QPixmap prepareSlideAnimation();\n",
     "\t[[nodiscard]] QPixmap prepareSlideAnimation( // pluma\n"
     "\t\tint top,\n"
     "\t\tint slideHeight);\n"
     "\t[[nodiscard]] static int ContentBelowNextTop(); // pluma\n"),
    (INTRO_STEP_H, "\tobject_ptr<Ui::FadeWrap<Ui::FlatLabel>> _description;\n",
     "\tobject_ptr<Ui::FadeWrap<Ui::FlatLabel>> _description;\n"
     "\t// pluma: task 076.\n"
     "\trpl::variable<int> _contentShift = 0;\n"
     "\tint _contentShiftTo = 0;\n"
     "\tUi::Animations::Simple _contentShiftAnimation;\n"
     "\trpl::variable<int> _requiredHeight = 0;\n"),
    (INTRO_STEP_H, "\tstd::unique_ptr<Ui::SlideAnimation> _slideAnimation;\n",
     "\tstd::unique_ptr<Ui::SlideAnimation> _slideAnimation;\n"
     "\tint _slideTop = 0; // pluma: of both steps' snapshots\n"
     "\tint _slideHeight = 0;\n"),
    (INTRO_STEP, "\t_descriptionText = v::text::take_marked(std::move(descriptionText));\n}\n",
     "\t_descriptionText = v::text::take_marked(std::move(descriptionText));\n}\n"
     "\n"
     "rpl::producer<int> Step::descriptionHeightValue() const { // pluma\n"
     "\treturn _description->entity()->heightValue();\n"
     "}\n"
     "\n"
     "int Step::ContentBelowNextTop() { // pluma\n"
     "\t// The next button, the language link under it at its own height\n"
     "\t// (Widget::updateControlsGeometry) and the margin of the bottom ones.\n"
     "\treturn st::introNextButton.height\n"
     "\t\t+ 2 * st::defaultLinkButton.font->height\n"
     "\t\t+ st::introResetBottom;\n"
     "}\n"
     "\n"
     "void Step::setContentShift(int shift) { // pluma\n"
     "\tif (_contentShiftTo == shift) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\t_contentShiftTo = shift;\n"
     "\t_requiredHeight = shift\n"
     "\t\t? (st::introStepTopMin\n"
     "\t\t\t+ st::introNextTop\n"
     "\t\t\t+ shift\n"
     "\t\t\t+ ContentBelowNextTop())\n"
     "\t\t: 0;\n"
     "\tconst auto apply = [=] {\n"
     "\t\t_contentShift = int(base::SafeRound(\n"
     "\t\t\t_contentShiftAnimation.value(_contentShiftTo)));\n"
     "\t\tupdateLabelsPosition();\n"
     "\t};\n"
     "\t// The step on view moves with its next button; one yet to slide in,\n"
     "\t// or sliding, is laid out at once.\n"
     "\tif (isHidden() || animating()) {\n"
     "\t\t_contentShiftAnimation.stop();\n"
     "\t\tapply();\n"
     "\t} else {\n"
     "\t\t_contentShiftAnimation.start(\n"
     "\t\t\tapply,\n"
     "\t\t\t_contentShift.current(),\n"
     "\t\t\tshift,\n"
     "\t\t\tst::introSlideDuration);\n"
     "\t}\n"
     "}\n"),
    (INTRO_STEP, "\tauto result = (height() - st::introHeight) / 2;\n\taccumulate_max(result, st::introStepTopMin);\n",
     "\tauto result = (height() - st::introHeight) / 2;\n"
     "\t// pluma: content moved down by a longer description rises as far as\n"
     "\t// the next button and the language link need to stay in view.\n"
     "\tif (const auto shift = contentShift()) {\n"
     "\t\taccumulate_min(\n"
     "\t\t\tresult,\n"
     "\t\t\theight() - st::introNextTop - shift - ContentBelowNextTop());\n"
     "\t}\n"
     "\taccumulate_max(result, st::introStepTopMin);\n"),
    (INTRO_STEP, "\t\tauto leftSnapshot = after->prepareSlideAnimation();\n"
                 "\t\tauto rightSnapshot = prepareSlideAnimation();\n",
     "\t\t// pluma: one rect for both steps, which a longer description may\n"
     "\t\t// make taller or move (task 076).\n"
     "\t\t_slideTop = std::min(contentTop(), after->contentTop());\n"
     "\t\t_slideHeight = std::max(\n"
     "\t\t\tcontentTop() + contentShift(),\n"
     "\t\t\tafter->contentTop() + after->contentShift())\n"
     "\t\t\t+ st::introStepHeight\n"
     "\t\t\t- _slideTop;\n"
     "\t\tauto leftSnapshot = after->prepareSlideAnimation(\n"
     "\t\t\t_slideTop,\n"
     "\t\t\t_slideHeight);\n"
     "\t\tauto rightSnapshot = prepareSlideAnimation(_slideTop, _slideHeight);\n"),
    (INTRO_STEP, "QPixmap Step::prepareSlideAnimation() {\n\tauto grabLeft = (width() - st::introStepWidth) / 2;\n"
                 "\tauto grabTop = contentTop();\n\treturn Ui::GrabWidget(\n\t\tthis,\n"
                 "\t\tQRect(grabLeft, grabTop, st::introStepWidth, st::introStepHeight));\n",
     "QPixmap Step::prepareSlideAnimation(int top, int slideHeight) { // pluma\n"
     "\tauto grabLeft = (width() - st::introStepWidth) / 2;\n"
     "\treturn Ui::GrabWidget(\n"
     "\t\tthis,\n"
     "\t\tQRect(grabLeft, top, st::introStepWidth, slideHeight));\n"),
    (INTRO_STEP, "\t\t_slideAnimation->paintFrame(p, (width() - st::introStepWidth) / 2, contentTop(), width());\n",
     "\t\t_slideAnimation->paintFrame(\n"
     "\t\t\tp,\n"
     "\t\t\t(width() - st::introStepWidth) / 2,\n"
     "\t\t\t_slideTop, // pluma\n"
     "\t\t\twidth());\n"),
    (INTRO_STEP, "\t\t\t[=] { update(0, contentTop(), width(), st::introStepHeight); },\n",
     "\t\t\t[=] { update(0, _slideTop, width(), _slideHeight); }, // pluma\n"),
    (INTRO_STEP, "\t\tif (!QRect(0, contentTop(), width(), st::introStepHeight).intersects(clip)) {\n",
     "\t\tif (!QRect(\n"
     "\t\t\t\t0,\n"
     "\t\t\t\tcontentTop(),\n"
     "\t\t\t\twidth(),\n"
     "\t\t\t\tst::introStepHeight + contentShift() // pluma\n"
     "\t\t\t).intersects(clip)) {\n"),
    # The next button and the window follow the step on view.
    (INTRO_WIDGET, "\tauto nextTopTo = getStep()->contentTop() + st::introNextTop;\n"
                   "\tauto nextTop = anim::interpolate(_nextTopFrom, nextTopTo, shown);\n",
     "\tauto nextTopTo = getStep()->contentTop()\n"
     "\t\t+ st::introNextTop\n"
     "\t\t+ getStep()->contentShift(); // pluma: under a longer description\n"
     "\tauto nextTop = anim::interpolate(\n"
     "\t\t_nextTopFrom,\n"
     "\t\tnextTopTo,\n"
     "\t\tshown * _nextMoveAnimation.value(1.)); // pluma\n"),
    (INTRO_WIDGET, "\t\t\twasStep->hasCover() ? anim::linear : anim::easeOutCirc);\n\t}\n",
     "\t\t\twasStep->hasCover() ? anim::linear : anim::easeOutCirc);\n"
     "\t} else if (wasStep->contentTop() + wasStep->contentShift()\n"
     "\t\t!= getStep()->contentTop() + getStep()->contentShift()) {\n"
     "\t\t// pluma: under a longer description the button moves to its\n"
     "\t\t// place with the slide (task 076).\n"
     "\t\t_nextTopFrom = wasStep->contentTop()\n"
     "\t\t\t+ st::introNextTop\n"
     "\t\t\t+ wasStep->contentShift();\n"
     "\t\t_nextMoveAnimation.start(\n"
     "\t\t\t[this] { updateControlsGeometry(); },\n"
     "\t\t\t0.,\n"
     "\t\t\t1.,\n"
     "\t\t\tst::introSlideDuration);\n"
     "\t}\n"),
    (INTRO_WIDGET, "\t}, getStep()->lifetime());\n\n\tgetStep()->nextButtonFocusRequests() | rpl::on_next([=] {\n",
     "\t}, getStep()->lifetime());\n"
     "\n"
     "\t// pluma: the button follows the step's description, and the window\n"
     "\t// keeps the height the step needs (task 076). A step left in the\n"
     "\t// history is not on view.\n"
     "\tconst auto step = getStep();\n"
     "\tstep->contentShiftValue(\n"
     "\t) | rpl::on_next([=](int) {\n"
     "\t\tif (getStep() == step) {\n"
     "\t\t\tupdateControlsGeometry();\n"
     "\t\t}\n"
     "\t}, step->lifetime());\n"
     "\tstep->requiredHeightValue(\n"
     "\t) | rpl::on_next([=](int height) {\n"
     "\t\tif (getStep() == step) {\n"
     "\t\t\t_requiredHeight = height;\n"
     "\t\t}\n"
     "\t}, step->lifetime());\n"
     "\n"
     "\tgetStep()->nextButtonFocusRequests() | rpl::on_next([=] {\n"),
    (INTRO_WIDGET_H, "\t[[nodiscard]] rpl::producer<> showSettingsRequested() const;\n",
     "\t[[nodiscard]] rpl::producer<> showSettingsRequested() const;\n"
     "\n"
     "\t// pluma: the height the step on view needs, or 0 when the window's\n"
     "\t// own minimum is enough (task 076).\n"
     "\t[[nodiscard]] int requiredHeight() const {\n"
     "\t\treturn _requiredHeight.current();\n"
     "\t}\n"
     "\t[[nodiscard]] rpl::producer<int> requiredHeightValue() const {\n"
     "\t\treturn _requiredHeight.value();\n"
     "\t}\n"),
    (INTRO_WIDGET_H, "\tint _controlsTopFrom = 0;\n",
     "\tint _controlsTopFrom = 0;\n"
     "\tUi::Animations::Simple _nextMoveAnimation; // pluma\n"
     "\trpl::variable<int> _requiredHeight = 0; // pluma\n"),
    (MAIN_WINDOW_H, "\tvirtual QRect computeDesktopRect() const;\n",
     "\tvirtual QRect computeDesktopRect() const;\n"
     "\n"
     "\t// pluma: what the body's content needs above windowMinHeight\n"
     "\t// (task 076).\n"
     "\t[[nodiscard]] virtual int bodyMinHeightAdd() const {\n"
     "\t\treturn 0;\n"
     "\t}\n"),
    (MAIN_WINDOW, "\treturn outdated + screenReader + st::windowMinHeight;\n",
     "\treturn outdated\n"
     "\t\t+ screenReader\n"
     "\t\t+ st::windowMinHeight\n"
     "\t\t+ bodyMinHeightAdd(); // pluma\n"),
    (MAINWINDOW_H, "\tvoid clearWidgetsHook() override;\n",
     "\tvoid clearWidgetsHook() override;\n"
     "\t[[nodiscard]] int bodyMinHeightAdd() const override; // pluma\n"),
    (MAINWINDOW, "\tclearWidgets();\n\t_intro = std::move(created);\n",
     "\tclearWidgets();\n"
     "\t_intro = std::move(created);\n"
     "\t// pluma: the window keeps the height the login code screens need\n"
     "\t// (task 076).\n"
     "\t_intro->requiredHeightValue(\n"
     "\t) | rpl::skip(1) | rpl::on_next([=](int) {\n"
     "\t\trecountGeometryConstraints();\n"
     "\t}, _intro->lifetime());\n"),
    (MAINWINDOW, "\t_main.destroy();\n\t_intro.destroy();\n",
     "\t_main.destroy();\n"
     "\t// pluma: without the intro the window's own minimum height.\n"
     "\tconst auto introHeight = _intro ? _intro->requiredHeight() : 0;\n"
     "\t_intro.destroy();\n"
     "\tif (introHeight) {\n"
     "\t\tsetMinimumSize(QSize(computeMinWidth(), computeMinHeight()));\n"
     "\t}\n"),
    (MAINWINDOW, "QPixmap MainWindow::grabForSlideAnimation() {\n",
     "int MainWindow::bodyMinHeightAdd() const { // pluma\n"
     "\treturn _intro\n"
     "\t\t? std::max(_intro->requiredHeight() - st::windowMinHeight, 0)\n"
     "\t\t: 0;\n"
     "}\n"
     "\n"
     "QPixmap MainWindow::grabForSlideAnimation() {\n"),
    # The code step.
    (INTRO_CODE_H, "\trpl::variable<bool> _isFragment = false;\n",
     "\t// pluma: what the screen says of the code's delivery (task 076).\n"
     "\tenum class Mode {\n"
     "\t\tDefault,\n"
     "\t\tApp,\n"
     "\t\tTelegram,\n"
     "\t\tUndelivered,\n"
     "\t};\n"
     "\trpl::variable<Mode> _mode = Mode::Default;\n"),
    (INTRO_CODE_H, "\tbase::Timer _callTimer;\n",
     "\tbase::Timer _callTimer;\n"
     "\tbase::Timer _resendTimer; // pluma: the countdown to \"Send again\"\n"
     "\tcrl::time _resendFloodUntil = 0; // pluma: and the server's FLOOD_WAIT\n"),
    (INTRO_CODE_H, "\tvoid noTelegramCodeFail(const MTP::Error &result);\n",
     "\tvoid noTelegramCodeFail(const MTP::Error &result);\n"
     "\tvoid showAdministratorBox(); // pluma\n"),
    (INTRO_CODE, "\n} // namespace details\n} // namespace Intro\n",
     "\n" + LOGIN_CODE_ADMINISTRATOR_BOX + "\n} // namespace details\n} // namespace Intro\n"),
    (INTRO_CODE, ", _callTimer([=] { sendCall(); })\n",
     ", _callTimer([=] { sendCall(); })\n"
     ", _resendTimer([=] { updateCallText(); }) // pluma\n"),
    (INTRO_CODE, LOGIN_CODE_TITLE_OLD, LOGIN_CODE_TITLE_NEW),
    (INTRO_CODE, "\treturn contentTop() + st::introErrorBelowLinkTop;\n",
     "\treturn contentTop()\n"
     "\t\t+ st::introErrorBelowLinkTop\n"
     "\t\t+ contentShift(); // pluma: under a longer description\n"),
    (INTRO_CODE, LOGIN_CODE_CALL_TEXT_OLD, LOGIN_CODE_CALL_TEXT_NEW),
    (INTRO_CODE, "\t\tcontentTop() + st::introStepFieldTop + st::introPhoneTop * 3);\n",
     "\t\tcontentTop()\n"
     "\t\t\t+ st::introStepFieldTop\n"
     "\t\t\t+ st::introPhoneTop * 3\n"
     "\t\t\t+ contentShift()); // pluma: under a longer description\n"),
    (INTRO_CODE, "\tif (getData()->codeByTelegram) {\n\t\t_noTelegramCode->show();\n\t} else {\n"
                 "\t\t_callLabel->show();\n\t}\n\tsetInnerFocus();\n",
     "\t// pluma: the row under the field of task 076's screens.\n"
     "\tif (_mode.current() != Mode::Default) {\n"
     "\t\tupdateCallText();\n"
     "\t} else {\n"
     "\t\t_callLabel->show();\n"
     "\t}\n"
     "\tsetInnerFocus();\n"),
    (INTRO_CODE, "\t_callTimer.cancel();\n\tapiClear();\n",
     "\t_callTimer.cancel();\n"
     "\t_resendTimer.cancel(); // pluma\n"
     "\tapiClear();\n"),
    (INTRO_CODE, "\t\tgetData()->codeByTelegram = false;\n\t\tupdateDescText();\n",
     "\t\t// pluma: the answer decides the screen (task 076); upstream took\n"
     "\t\t// every resent code for an SMS.\n"
     "\t\tupdateDescText();\n"),
)


def login_code_edited():
    """The files login_code_screens() edits."""
    return (LANG, INTRO_CODE, INTRO_CODE_H, INTRO_STEP, INTRO_STEP_H, INTRO_WIDGET, INTRO_WIDGET_H, MAIN_WINDOW,
            MAIN_WINDOW_H, MAINWINDOW, MAINWINDOW_H)


def login_code_strings():
    return "".join(f'"{key}" = "{value}";\n' for key, value in LOGIN_CODE_STRINGS.items())


def login_code_screens(tree):
    """Runs after rebrand(): its texts name the real Telegram."""
    tree.replace(LANG, LOGIN_CODE_STRINGS_AFTER, LOGIN_CODE_STRINGS_AFTER + login_code_strings())
    for rel, old, new in LOGIN_CODE_EDITS:
        tree.replace(rel, old, new)
    for head, body, had in LOGIN_CODE_BODIES:
        tree.replace_body(INTRO_CODE, head, "\n}\n", body, must_contain=had)


def verify_login_code_screens(tree):
    entries = [(m["key"], m["value"]) for m in lang_entries(tree.read(LANG))]
    for key, value in LOGIN_CODE_STRINGS.items():
        if entries.count((key, value)) != 1 or [k for k, _ in entries].count(key) != 1:
            raise PatchError(f"{LANG}: {key} is not the text of the login code screens (task 076)")
    for rel, old, new in LOGIN_CODE_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the edit of the login code screens (task 076) is not there")
    code = tree.read(INTRO_CODE)
    for head, body, _ in LOGIN_CODE_BODIES:
        if code.count(head + body + "\n}\n") != 1:
            raise PatchError(f"{INTRO_CODE}: {head.strip()} is not the one of the login code screens (task 076)")
    for rel in (INTRO_CODE, INTRO_CODE_H):
        if "_isFragment" in tree.read(rel) or "introFragmentButton" in tree.read(rel):
            raise PatchError(f"{rel}: the code step still shows Fragment's screen")


# --- Call parameters from the server (task 077) ------------------------------
# The quality of a 1:1 call is set in tgcalls by literals that no setting
# reaches (docs/tasks/077-research of the server repository, audio.md and
# video.md, read again at the tgcalls commit 26bf14d0 this release pins). The server
# sends values in phoneCall.custom_parameters, a JSON object; tgcalls already
# parses it into a map for its network_* keys (v2/InstanceV2Impl.cpp, the
# constructor), and tdesktop passes it since 7.5 (calls_call.cpp,
# createAndStartController, which CALL_PARAMETERS_GUARDS checks). Each key
# replaces one literal where tgcalls sets it today. A key that is absent, not a number or outside
# the range the server accepts (pkg/phonecalls/parameters.go) keeps
# upstream's value, so a server that sends nothing gets Telegram's behaviour,
# for an A/B comparison. The server's kbit/s count 1000 bit/s, while upstream
# writes its own rates as kbit * 1024 (32 * 1024), so the members hold bit/s:
#   audio_ptime_ms          Opus packet time of the sender, 60 ms upstream
#                           (10, 20, 40, 60 or 120);
#   audio_max_bitrate_kbps  the Opus cap, 32 * 1024 bit/s upstream (6-128);
#   audio_min_bitrate_kbps  with the cap, the range the bandwidth estimate
#                           moves Opus in (WebRTC-Audio-Allocation); upstream
#                           holds Opus at the cap (min = max,
#                           WebRtcAudioSendStream::UpdateAllowedBitrateRange)
#                           (6-128);
#   audio_jitter_min_ms     the receiver's jitter buffer floor, 50 ms
#                           upstream (1-500);
#   audio_rnnoise           RNNoise after the classic noise suppressor, as in
#                           group calls; off upstream (true/false);
#   video_max_bitrate_kbps  the camera cap, 1000 * 1024 bit/s upstream
#                           (100-20000);
#   screen_max_bitrate_kbps the screen cap; upstream sets none, WebRTC's
#                           default by frame size applies (100-20000);
#   start_bitrate_kbps      the start of the bandwidth estimate (CallConfig
#                           bitrate_config); upstream sets none, WebRTC starts
#                           at 300 kbit/s (30-20000);
#   video_fps               the rate the camera is adapted to, 30 upstream
#                           (VideoCaptureInterfaceImpl.cpp, kMaxCaptureFramerate), set on
#                           the capture when the call takes the camera, as on
#                           iOS (1-60). It acts on macOS only: there
#                           adaptVideoSource drops frames of the 30 the camera
#                           captures (DarwinInterface.mm 120-121,
#                           VideoCapturerInterfaceImpl.mm 236); on Windows and
#                           Linux adaptVideoSource does nothing
#                           (DesktopInterface.cpp 45-46) and the camera runs at
#                           the 30 it asks the device for (VideoCameraCapturer
#                           .cpp 21-23), which the key does not change.
#                           The rate stays on the capture object: a call
#                           moved to a conference hands it over
#                           (calls_call.cpp 448), so on macOS the
#                           conference keeps the call's rate;
#   screen_fps              the rate of a shared screen, upstream 24 on Windows
#                           and Linux (VideoCapturerInterfaceImpl.cpp 48-51)
#                           and 25 on macOS (DesktopSharingCapturer.mm 72-76)
#                           (1-60);
#   screen_max_size_px      the long side of a shared screen; upstream halves a
#                           frame at least twice 1280x720 (1920x1080 on macOS)
#                           and sends a smaller one whole
#                           (DesktopCaptureSourceHelper.cpp,
#                           SourceFrameCallbackImpl::OnCaptureResult); with the
#                           key a larger frame is scaled down to it whole and a
#                           smaller one is sent as it is (320-3840).
# The screen capture is not the call's: tdesktop makes it outside the call and
# shares it in the process (calls_instance.cpp 1028-1049,
# Instance::getVideoCapture; the source previews of
# desktop_capture_choose_source.cpp make their own). So the engine sets the two
# screen keys process-wide (SetCallScreenCaptureLimits) when it starts and
# clears them when it goes, and only the screen capturers of a call
# (DesktopCaptureSourceData::followsCallLimits) read them, on every frame, so
# a share started before the call connected follows them too. One private
# call runs at a time, and none beside a group call (calls_instance.cpp 705,
# 346): a group call's screen, made by the same capturer
# (calls_group_call.cpp 2903-2906), keeps upstream's values, and a call moved
# to a conference hands its capture over with upstream's from its end.
# The library version the server negotiates between native clients, 9.0.0,
# runs InstanceV2Impl, the engine edited here.
TGCALLS = "Telegram/ThirdParty/tgcalls"
TGCALLS_V2 = TGCALLS + "/tgcalls/v2/InstanceV2Impl.cpp"
TGCALLS_CUSTOM_PARAMETERS = TGCALLS + "/tgcalls/v2/CustomParameters.h"
TGCALLS_CAPTURE = TGCALLS + "/tgcalls/VideoCaptureInterfaceImpl.cpp"
TGCALLS_CAPTURE_HEADER = TGCALLS + "/tgcalls/VideoCaptureInterfaceImpl.h"
TGCALLS_SCREEN_SOURCE = TGCALLS + "/tgcalls/desktop_capturer/DesktopCaptureSource.h"
TGCALLS_SCREEN_HELPER = TGCALLS + "/tgcalls/desktop_capturer/DesktopCaptureSourceHelper.cpp"
TGCALLS_SCREEN_HELPER_HEADER = TGCALLS + "/tgcalls/desktop_capturer/DesktopCaptureSourceHelper.h"
TGCALLS_SCREEN_WINDOWS_LINUX = TGCALLS + "/tgcalls/platform/tdesktop/VideoCapturerInterfaceImpl.cpp"
TGCALLS_SCREEN_MACOS = TGCALLS + "/tgcalls/platform/darwin/DesktopSharingCapturer.mm"
CALLS_CALL = SOURCES + "/calls/calls_call.cpp"
CALL_PARAMETERS_EDITS = (
    (TGCALLS_CUSTOM_PARAMETERS,
     "} // namespace tgcalls\n\n#endif\n",
     "// pluma: an integer key read against upstream's own value. An absent key, a\n"
     "// value that is not a number or one outside [minValue, maxValue] reads as\n"
     "// defaultValue, so a server value of 0 differs from an absent key and a value\n"
     "// out of range keeps upstream's behaviour. A fraction is truncated.\n"
     "inline int getCustomParameterIntOr(std::map<std::string, json11::Json> const &parameters, std::string const &name, "
     "int defaultValue, int minValue, int maxValue) {\n"
     "    const auto value = parameters.find(name);\n"
     "    if (value != parameters.end() && value->second.is_number()) {\n"
     "        const double number = value->second.number_value();\n"
     "        if (number >= minValue && number <= maxValue) {\n"
     "            return static_cast<int>(number);\n"
     "        }\n"
     "    }\n"
     "    return defaultValue;\n"
     "}\n"
     "\n"
     "// pluma: a rate key in kbit/s of the server, which counts 1000 bit/s, as\n"
     "// bit/s; defaultBps (upstream's own value, which counts a kbit as 1024 bit)\n"
     "// when the key is absent, not a number or outside [minKbps, maxKbps].\n"
     "// minKbps is above 0.\n"
     "inline int getCustomParameterKbpsAsBps(std::map<std::string, json11::Json> const &parameters, std::string const &name, "
     "int defaultBps, int minKbps, int maxKbps) {\n"
     "    const int kbps = getCustomParameterIntOr(parameters, name, 0, minKbps, maxKbps);\n"
     "    return kbps > 0 ? kbps * 1000 : defaultBps;\n"
     "}\n"
     "\n"
     "} // namespace tgcalls\n\n#endif\n"),
    (TGCALLS_V2,
     "#include <random>\n#include <sstream>\n",
     "#include <random>\n#include <sstream>\n"
     "// pluma: the field trials, the noise suppression and the screen limits of a\n"
     "// call (task 077).\n"
     "#include <mutex>\n"
     "#include <set>\n"
     "#include \"desktop_capturer/DesktopCaptureSourceHelper.h\"\n"
     "#include \"group/GroupAudioCapturePostProcessor.h\"\n"),
    (TGCALLS_V2,
     "class OutgoingAudioChannel {\n",
     "// pluma: WebRTC keeps the pointer to the field trial string it is given\n"
     "// (DeprecatedGlobalFieldTrials::Set) and reads it until the next\n"
     "// call replaces it, which may come from another engine. Each distinct\n"
     "// string a call builds therefore stays allocated for the life of the\n"
     "// process; the server sends a few distinct values at most.\n"
     "static const char *PersistentFieldTrials(std::string const &fieldTrials) {\n"
     "    static std::mutex mutex;\n"
     "    static std::set<std::string> *strings = new std::set<std::string>();\n"
     "    std::lock_guard<std::mutex> lock(mutex);\n"
     "    return strings->insert(fieldTrials).first->c_str();\n"
     "}\n"
     "\n"
     "#if USE_RNNOISE\n"
     "// pluma: RNNoise on the captured voice when the server asks for it with\n"
     "// audio_rnnoise (task 077), by the processor group calls run it in; the\n"
     "// classic noise suppressor stays on before it, as there. Upstream's own\n"
     "// processor of a call follows: it adds the sound of a shared screen.\n"
     "class RnnoiseCapturePostProcessor : public webrtc::CustomProcessing {\n"
     "public:\n"
     "    explicit RnnoiseCapturePostProcessor(std::unique_ptr<webrtc::CustomProcessing> next) :\n"
     "    _denoise(std::make_unique<AudioCapturePostProcessor>(\n"
     "        [](GroupLevelValue const &) {},\n"
     "        std::make_shared<NoiseSuppressionConfiguration>(true),\n"
     "        nullptr,\n"
     "        nullptr)),\n"
     "    _next(std::move(next)) {\n"
     "    }\n"
     "\n"
     "private:\n"
     "    void Initialize(int sample_rate_hz, int num_channels) override {\n"
     "        _denoise->Initialize(sample_rate_hz, num_channels);\n"
     "        _next->Initialize(sample_rate_hz, num_channels);\n"
     "    }\n"
     "\n"
     "    void Process(webrtc::AudioBuffer *buffer) override {\n"
     "        _denoise->Process(buffer);\n"
     "        _next->Process(buffer);\n"
     "    }\n"
     "\n"
     "    std::string ToString() const override {\n"
     "        return \"RnnoiseCapturePostProcessor\";\n"
     "    }\n"
     "\n"
     "    void SetRuntimeSetting(webrtc::AudioProcessing::RuntimeSetting setting) override {\n"
     "    }\n"
     "\n"
     "    std::unique_ptr<webrtc::CustomProcessing> _denoise;\n"
     "    std::unique_ptr<webrtc::CustomProcessing> _next;\n"
     "};\n"
     "#endif\n"
     "\n"
     "class OutgoingAudioChannel {\n"),
    (TGCALLS_V2,
     "        std::shared_ptr<Threads> threads\n    ) :\n    _threads(threads),\n    _ssrc(mediaContent.ssrc),\n    _call(call),\n",
     "        std::shared_ptr<Threads> threads,\n"
     "        int packetTimeMs // pluma: the Opus packet time, upstream 60 ms\n"
     "    ) :\n    _threads(threads),\n    _ssrc(mediaContent.ssrc),\n    _call(call),\n"),
    (TGCALLS_V2,
     "                codec.SetParam(webrtc::kCodecParamPTime, 60);\n",
     "                codec.SetParam(webrtc::kCodecParamPTime, packetTimeMs); // pluma: upstream 60\n"),
    (TGCALLS_V2,
     "        std::function<void(float)> onAudioLevelUpdated,\n        std::shared_ptr<Threads> threads) :\n",
     "        std::function<void(float)> onAudioLevelUpdated,\n"
     "        std::shared_ptr<Threads> threads,\n"
     "        int jitterBufferMinDelayMs) : // pluma: the jitter buffer floor, upstream 50 ms\n"),
    (TGCALLS_V2,
     "        audioOptions.audio_jitter_buffer_min_delay_ms = 50;\n",
     "        audioOptions.audio_jitter_buffer_min_delay_ms = jitterBufferMinDelayMs; // pluma: upstream 50\n"),
    (TGCALLS_V2,
     "        webrtc::DeprecatedGlobalFieldTrials::Set(\n"
     "            \"WebRTC-Audio-MinimizeResamplingOnMobile/Enabled/\"\n"
     "            \"WebRTC-Audio-iOS-Holding/Enabled/\"\n"
     "            \"WebRTC-IceFieldTrials/skip_relay_to_non_relay_connections:true/\"\n"
     "        );\n"
     "        \n"
     "        if (!descriptor.config.customParameters.empty()) {\n"
     "            std::string parsingError;\n"
     "            auto customParametersJson = json11::Json::parse(descriptor.config.customParameters, parsingError);\n"
     "            if (customParametersJson.is_object()) {\n"
     "                _customParameters = customParametersJson.object_items();\n"
     "            }\n"
     "        }\n",
     "        if (!descriptor.config.customParameters.empty()) {\n"
     "            std::string parsingError;\n"
     "            auto customParametersJson = json11::Json::parse(descriptor.config.customParameters, parsingError);\n"
     "            if (customParametersJson.is_object()) {\n"
     "                _customParameters = customParametersJson.object_items();\n"
     "            }\n"
     "        }\n"
     "\n"
     "        // pluma: the quality of the call from the server's custom parameters\n"
     "        // (task 077), read before the field trials, which depend on them. An\n"
     "        // absent key keeps upstream's value; the server's kbit/s count 1000\n"
     "        // bit/s, the members hold bit/s.\n"
     "        _audioPtimeMs = getCustomParameterIntOr(_customParameters, \"audio_ptime_ms\", 60, 10, 120);\n"
     "        if (_audioPtimeMs != 10 && _audioPtimeMs != 20 && _audioPtimeMs != 40 && _audioPtimeMs != 120) {\n"
     "            _audioPtimeMs = 60; // the server sends 10, 20, 40, 60 or 120 ms\n"
     "        }\n"
     "        _audioMaxBitrateBps = getCustomParameterKbpsAsBps(_customParameters, \"audio_max_bitrate_kbps\", 32 * 1024, 6, 128);\n"
     "        const int audioMinBitrateBps = getCustomParameterKbpsAsBps(_customParameters, \"audio_min_bitrate_kbps\", 0, 6, 128);\n"
     "        _audioJitterBufferMinDelayMs = getCustomParameterIntOr(_customParameters, \"audio_jitter_min_ms\", 50, 1, 500);\n"
     "        _audioRnnoise = getCustomParameterBool(_customParameters, \"audio_rnnoise\");\n"
     "        _videoMaxBitrateBps = getCustomParameterKbpsAsBps(_customParameters, \"video_max_bitrate_kbps\", 1000 * 1024, 100, 20000);\n"
     "        _screencastMaxBitrateBps = getCustomParameterKbpsAsBps(_customParameters, \"screen_max_bitrate_kbps\", 0, 100, 20000);\n"
     "        _startBitrateBps = getCustomParameterKbpsAsBps(_customParameters, \"start_bitrate_kbps\", 0, 30, 20000);\n"
     "        _videoFps = getCustomParameterIntOr(_customParameters, \"video_fps\", 0, 1, 60);\n"
     "        const int screenFps = getCustomParameterIntOr(_customParameters, \"screen_fps\", 0, 1, 60);\n"
     "        const int screenMaxSidePx = getCustomParameterIntOr(_customParameters, \"screen_max_size_px\", 0, 320, 3840);\n"
     "        // The screen capture is the process's, not the call's: this call owns\n"
     "        // its limits until the destructor clears them; 0 keeps upstream's.\n"
     "        SetCallScreenCaptureLimits(this, screenMaxSidePx, screenFps);\n"
     "\n"
     "        std::string fieldTrials =\n"
     "            \"WebRTC-Audio-MinimizeResamplingOnMobile/Enabled/\"\n"
     "            \"WebRTC-Audio-iOS-Holding/Enabled/\"\n"
     "            \"WebRTC-IceFieldTrials/skip_relay_to_non_relay_connections:true/\";\n"
     "        // Without a range the send stream holds Opus at its target (min = max,\n"
     "        // WebRtcAudioSendStream::UpdateAllowedBitrateRange); the trial lets the\n"
     "        // bandwidth estimate move it between the two\n"
     "        // (AudioSendStream::GetMinMaxBitrateConstraints).\n"
     "        if (audioMinBitrateBps != 0 && audioMinBitrateBps <= _audioMaxBitrateBps) {\n"
     "            fieldTrials += \"WebRTC-Audio-Allocation/min:\" + std::to_string(audioMinBitrateBps) + \"bps,max:\" "
     "+ std::to_string(_audioMaxBitrateBps) + \"bps/\";\n"
     "        }\n"
     "        webrtc::DeprecatedGlobalFieldTrials::Set(PersistentFieldTrials(fieldTrials));\n"
     "        RTC_LOG(LS_INFO) << \"Call quality: ptime \" << _audioPtimeMs << \" ms, audio \" << audioMinBitrateBps << \"-\" "
     "<< _audioMaxBitrateBps << \" bps, jitter floor \" << _audioJitterBufferMinDelayMs << \" ms, rnnoise \" "
     "<< _audioRnnoise << \", video \" << _videoMaxBitrateBps << \", screen \" << _screencastMaxBitrateBps "
     "<< \", start \" << _startBitrateBps << \" bps, camera \" << _videoFps << \" fps, screen \" << screenMaxSidePx "
     "<< \" px at \" << screenFps << \" fps\";\n"),
    (TGCALLS_V2,
     "            callConfig.audio_state = _channelManager->media_engine()->voice().GetAudioState();\n",
     "            callConfig.audio_state = _channelManager->media_engine()->voice().GetAudioState();\n"
     "            // pluma: the start of the bandwidth estimate; upstream keeps WebRTC's 300 kbit/s.\n"
     "            if (_startBitrateBps != 0) {\n"
     "                callConfig.bitrate_config.start_bitrate_bps = _startBitrateBps;\n"
     "            }\n"),
    (TGCALLS_V2,
     "                            outgoingAudioContent.value(),\n                            _threads\n                        ));\n",
     "                            outgoingAudioContent.value(),\n"
     "                            _threads,\n"
     "                            _audioPtimeMs\n"
     "                        ));\n"),
    (TGCALLS_V2,
     "                            _audioLevelUpdated,\n                            _threads\n                        ));\n",
     "                            _audioLevelUpdated,\n"
     "                            _threads,\n"
     "                            _audioJitterBufferMinDelayMs\n"
     "                        ));\n"),
    (TGCALLS_V2,
     "        audioProcessingBuilder.SetCapturePostProcessing(std::make_unique<AudioInjectionPostProcessor>("
     "&_externalAudioSamples, &_externalAudioSamplesMutex));\n",
     "        std::unique_ptr<webrtc::CustomProcessing> capturePostProcessor = std::make_unique<AudioInjectionPostProcessor>("
     "&_externalAudioSamples, &_externalAudioSamplesMutex);\n"
     "#if USE_RNNOISE\n"
     "        // pluma: RNNoise on the captured voice when the server switches it on.\n"
     "        if (_audioRnnoise) {\n"
     "            capturePostProcessor = std::make_unique<RnnoiseCapturePostProcessor>(std::move(capturePostProcessor));\n"
     "        }\n"
     "#endif\n"
     "        audioProcessingBuilder.SetCapturePostProcessing(std::move(capturePostProcessor));\n"),
    (TGCALLS_V2,
     "        if (_outgoingAudioChannel) {\n"
     "            _outgoingAudioChannel->setMaxBitrate(32 * 1024);\n"
     "        }\n"
     "        if (_outgoingVideoChannel) {\n"
     "            _outgoingVideoChannel->setMaxBitrate(1000 * 1024);\n"
     "        }\n",
     "        // pluma: the caps of the custom parameters; upstream's are 32 and 1000 kbit, the screen has none.\n"
     "        if (_outgoingAudioChannel) {\n"
     "            _outgoingAudioChannel->setMaxBitrate(_audioMaxBitrateBps);\n"
     "        }\n"
     "        if (_outgoingVideoChannel) {\n"
     "            _outgoingVideoChannel->setMaxBitrate(_videoMaxBitrateBps);\n"
     "        }\n"
     "        if (_outgoingScreencastChannel && _screencastMaxBitrateBps != 0) {\n"
     "            _outgoingScreencastChannel->setMaxBitrate(_screencastMaxBitrateBps);\n"
     "        }\n"),
    (TGCALLS_V2,
     "    std::map<std::string, json11::Json> _customParameters;\n",
     "    std::map<std::string, json11::Json> _customParameters;\n"
     "    // pluma: the quality of the call, read from _customParameters in the\n"
     "    // constructor; upstream's values until then.\n"
     "    int _audioPtimeMs = 60;\n"
     "    int _audioMaxBitrateBps = 32 * 1024;\n"
     "    int _audioJitterBufferMinDelayMs = 50;\n"
     "    bool _audioRnnoise = false;\n"
     "    int _videoMaxBitrateBps = 1000 * 1024;\n"
     "    int _screencastMaxBitrateBps = 0;\n"
     "    int _startBitrateBps = 0;\n"
     "    int _videoFps = 0; // the capture's own adaptation, 30\n"),
    # The screen limits belong to the call that set them until it goes.
    (TGCALLS_V2,
     "    ~InstanceV2ImplInternal() {\n",
     "    ~InstanceV2ImplInternal() {\n"
     "        ClearCallScreenCaptureLimits(this); // pluma: task 077\n"),
    # The camera's frame rate, as on iOS.
    (TGCALLS_V2,
     "                _videoCapture = videoCapture;\n                _screencastCapture = nullptr;\n",
     "                _videoCapture = videoCapture;\n"
     "                _screencastCapture = nullptr;\n"
     "                // pluma: 30 upstream; phoneCall.custom_parameters may set it (task 077).\n"
     "                if (_videoFps != 0) {\n"
     "                    videoCaptureImpl->setAdaptationFramerate(_videoFps);\n"
     "                }\n"),
    (TGCALLS_CAPTURE_HEADER,
     "    void setPreferredAspectRatio(float aspectRatio);\n",
     "    void setPreferredAspectRatio(float aspectRatio);\n"
     "    void setAdaptationFramerate(int framerate); // pluma: task 077\n"),
    (TGCALLS_CAPTURE_HEADER,
     "    bool _isScreenCapture = false;\n",
     "    bool _isScreenCapture = false;\n"
     "    int _adaptationFramerate = 0; // pluma: 0 is upstream's own rate, kMaxCaptureFramerate (task 077)\n"),
    (TGCALLS_CAPTURE,
     "void VideoCaptureInterfaceObject::setPreferredAspectRatio(float aspectRatio) {\n"
     "    _preferredAspectRatio = aspectRatio;\n"
     "    updateAspectRateAdaptation();\n"
     "}\n",
     "void VideoCaptureInterfaceObject::setPreferredAspectRatio(float aspectRatio) {\n"
     "    _preferredAspectRatio = aspectRatio;\n"
     "    updateAspectRateAdaptation();\n"
     "}\n"
     "\n"
     "// pluma: the frame rate the camera is adapted to, 30 upstream (task 077).\n"
     "void VideoCaptureInterfaceObject::setAdaptationFramerate(int framerate) {\n"
     "    if (_adaptationFramerate != framerate) {\n"
     "        _adaptationFramerate = framerate;\n"
     "        updateAspectRateAdaptation();\n"
     "    }\n"
     "}\n"),
    (TGCALLS_CAPTURE,
     "adaptVideoSource(_videoSource, (int)width, (int)height, kMaxCaptureFramerate);\n",
     "adaptVideoSource(_videoSource, (int)width, (int)height, "
     "_adaptationFramerate ? _adaptationFramerate : kMaxCaptureFramerate);\n"),
    (TGCALLS_CAPTURE,
     "adaptVideoSource(_videoSource, _videoCapturerResolution.first, _videoCapturerResolution.second, kMaxCaptureFramerate);\n",
     "adaptVideoSource(_videoSource, _videoCapturerResolution.first, _videoCapturerResolution.second, "
     "_adaptationFramerate ? _adaptationFramerate : kMaxCaptureFramerate);\n"),
    # The screen limits of the private call in progress, read by the screen
    # capturers of calls on every frame.
    (TGCALLS_SCREEN_SOURCE,
     "\tbool captureMouse = true;\n\n\tstd::string cachedKey() const;\n",
     "\tbool captureMouse = true;\n"
     "\t// pluma: a screen shared in a call follows the limits of the private call\n"
     "\t// in progress (SetCallScreenCaptureLimits, task 077) where it sets them,\n"
     "\t// in place of aspectSize's halving and fps; source previews do not.\n"
     "\tbool followsCallLimits = false;\n"
     "\n"
     "\tstd::string cachedKey() const;\n"),
    (TGCALLS_SCREEN_HELPER_HEADER,
     "bool ShouldBeDesktopCapture(const std::string &uniqueKey);\n",
     "bool ShouldBeDesktopCapture(const std::string &uniqueKey);\n"
     "\n"
     "// pluma: the long side in pixels and the frame rate of a screen shared in\n"
     "// the private call in progress, from its custom_parameters (task 077); 0\n"
     "// keeps the capture's own value. The capture belongs to the process, not to\n"
     "// the call, so the call that set the limits last owns them until it clears\n"
     "// them; a clear by another call does nothing.\n"
     "void SetCallScreenCaptureLimits(const void *call, int maxSide, int fps);\n"
     "void ClearCallScreenCaptureLimits(const void *call);\n"),
    (TGCALLS_SCREEN_HELPER,
     "#include <vector>\n#include <functional>\n",
     "#include <vector>\n#include <functional>\n"
     "// pluma: the screen limits of a private call (task 077).\n"
     "#include <atomic>\n"
     "#include <mutex>\n"),
    (TGCALLS_SCREEN_HELPER,
     "class SourceFrameCallbackImpl : public webrtc::DesktopCapturer::Callback {\n"
     "public:\n"
     "    SourceFrameCallbackImpl(DesktopSize size, int fps);\n",
     "// pluma: the limits of SetCallScreenCaptureLimits. The owner changes under\n"
     "// the mutex; the capture reads the values on every frame without it.\n"
     "std::mutex CallScreenLimitsMutex;\n"
     "const void *CallScreenLimitsOwner = nullptr;\n"
     "std::atomic<int> CallScreenMaxSide{ 0 };\n"
     "std::atomic<int> CallScreenFps{ 0 };\n"
     "\n"
     "class SourceFrameCallbackImpl : public webrtc::DesktopCapturer::Callback {\n"
     "public:\n"
     "    SourceFrameCallbackImpl(DesktopSize size, int fps, bool followsCallLimits);\n"),
    (TGCALLS_SCREEN_HELPER,
     "    DesktopSize size_;\n",
     "    DesktopSize size_;\n"
     "    bool followsCallLimits_ = false; // pluma: task 077\n"),
    (TGCALLS_SCREEN_HELPER,
     "SourceFrameCallbackImpl::SourceFrameCallbackImpl(DesktopSize size, int fps)\n: size_(size) {\n}\n",
     "SourceFrameCallbackImpl::SourceFrameCallbackImpl(DesktopSize size, int fps, bool followsCallLimits)\n"
     ": size_(size)\n"
     ", followsCallLimits_(followsCallLimits) {\n"
     "}\n"),
    (TGCALLS_SCREEN_HELPER,
     "        ? DesktopSize{ frameSize.width() / 2, frameSize.height() / 2 }\n"
     "        : DesktopSize{ frameSize.width(), frameSize.height() };\n",
     "        ? DesktopSize{ frameSize.width() / 2, frameSize.height() / 2 }\n"
     "        : DesktopSize{ frameSize.width(), frameSize.height() };\n"
     "    // pluma: the long side the private call sets, if any: a larger frame is\n"
     "    // scaled down to it whole, a smaller one is sent as it is (task 077).\n"
     "    if (const auto maxSide = followsCallLimits_ ? CallScreenMaxSide.load() : 0) {\n"
     "        const auto longSide = std::max(frameSize.width(), frameSize.height());\n"
     "        fittedSize = (longSide > maxSide)\n"
     "            ? DesktopSize{\n"
     "                int((long long)frameSize.width() * maxSide / longSide),\n"
     "                int((long long)frameSize.height() * maxSide / longSide) }\n"
     "            : DesktopSize{ frameSize.width(), frameSize.height() };\n"
     "    }\n"),
    (TGCALLS_SCREEN_HELPER,
     "    bool _currentlyOnPause = false;\n    double _delayMs = 0.;\n",
     "    bool _currentlyOnPause = false;\n"
     "    double _delayMs = 0.;\n"
     "    bool _followsCallLimits = false; // pluma: task 077\n"),
    (TGCALLS_SCREEN_HELPER,
     ", _callback(data.aspectSize, data.fps)\n, _delayMs(1000. / data.fps) {\n",
     ", _callback(data.aspectSize, data.fps, data.followsCallLimits)\n"
     ", _delayMs(1000. / data.fps)\n"
     ", _followsCallLimits(data.followsCallLimits) {\n"),
    (TGCALLS_SCREEN_HELPER,
     "    _scheduler.runDelayed(_delayMs, [=, this] {\n",
     "    // pluma: the frame rate the private call sets, if any (task 077).\n"
     "    const auto callFps = _followsCallLimits ? CallScreenFps.load() : 0;\n"
     "    _scheduler.runDelayed((callFps > 0) ? (1000. / callFps) : _delayMs, [=, this] {\n"),
    (TGCALLS_SCREEN_HELPER,
     "bool ShouldBeDesktopCapture(const std::string &uniqueKey) {\n"
     "    return (uniqueKey.find(\"desktop_capturer_\") == 0);\n"
     "}\n",
     "bool ShouldBeDesktopCapture(const std::string &uniqueKey) {\n"
     "    return (uniqueKey.find(\"desktop_capturer_\") == 0);\n"
     "}\n"
     "\n"
     "// pluma: task 077.\n"
     "void SetCallScreenCaptureLimits(const void *call, int maxSide, int fps) {\n"
     "    std::lock_guard<std::mutex> lock(CallScreenLimitsMutex);\n"
     "    CallScreenLimitsOwner = call;\n"
     "    CallScreenMaxSide = maxSide;\n"
     "    CallScreenFps = fps;\n"
     "}\n"
     "\n"
     "void ClearCallScreenCaptureLimits(const void *call) {\n"
     "    std::lock_guard<std::mutex> lock(CallScreenLimitsMutex);\n"
     "    if (CallScreenLimitsOwner == call) {\n"
     "        CallScreenLimitsOwner = nullptr;\n"
     "        CallScreenMaxSide = 0;\n"
     "        CallScreenFps = 0;\n"
     "    }\n"
     "}\n"),
    # The screen capturers of calls: Windows and Linux, macOS.
    (TGCALLS_SCREEN_WINDOWS_LINUX,
     "\t\t\t/*.fps = */24.,\n\t\t\t/*.captureMouse = */true,\n\t\t};\n",
     "\t\t\t/*.fps = */24.,\n"
     "\t\t\t/*.captureMouse = */true,\n"
     "\t\t\t/*.followsCallLimits = */true, // pluma: task 077\n"
     "\t\t};\n"),
    (TGCALLS_SCREEN_MACOS,
     "\t        /*.fps = */25,\n\t        /*.captureMouse = */true,\n        };\n",
     "\t        /*.fps = */25,\n"
     "\t        /*.captureMouse = */true,\n"
     "\t        /*.followsCallLimits = */true, // pluma: task 077\n"
     "        };\n"),
)
# The keys the edits read, each exactly once.
CALL_PARAMETER_KEYS = ("audio_ptime_ms", "audio_max_bitrate_kbps", "audio_min_bitrate_kbps", "audio_jitter_min_ms",
                       "audio_rnnoise", "video_max_bitrate_kbps", "screen_max_bitrate_kbps", "start_bitrate_kbps",
                       "video_fps", "screen_fps", "screen_max_size_px")
# What the edits replace may stay nowhere else: another place that sets the
# same value would escape the server's (upstream adding one stops the patch
# until it is read).
CALL_PARAMETERS_GUARDS = (
    (TGCALLS_V2, "kCodecParamPTime", 1),
    (TGCALLS_V2, "audio_jitter_buffer_min_delay_ms", 1),
    (TGCALLS_V2, "DeprecatedGlobalFieldTrials::Set(", 1),
    (TGCALLS_V2, "->setMaxBitrate(", 3),
    (TGCALLS_V2, "SetCapturePostProcessing(", 1),
    (TGCALLS_V2, "bitrate_config", 1),
    (TGCALLS_V2, "new OutgoingAudioChannel(", 2),
    (TGCALLS_V2, "new IncomingV2AudioChannel(", 1),
    (CALLS_CALL, "tgcalls::Descriptor descriptor = {", 1),
    (CALLS_CALL, "\t\t\t.customParameters = customParameters,\n", 1),
    (CALLS_CALL, "call.vcustom_parameters()", 2),
    (TGCALLS_V2, "setAdaptationFramerate(", 1),
    (TGCALLS_V2, "SetCallScreenCaptureLimits(", 1),
    (TGCALLS_V2, "ClearCallScreenCaptureLimits(", 1),
    (TGCALLS_CAPTURE, "adaptVideoSource(", 2),
    (TGCALLS_SCREEN_HELPER, "OnCaptureResult(", 2),
    (TGCALLS_SCREEN_HELPER, "_scheduler.runDelayed(", 1),
) + tuple((TGCALLS_V2, f'_customParameters, "{key}"', 1) for key in CALL_PARAMETER_KEYS)


def call_parameters(tree):
    for rel, old, new in CALL_PARAMETERS_EDITS:
        tree.replace(rel, old, new)


def verify_call_parameters(tree):
    for rel, old, new in CALL_PARAMETERS_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the call parameters from the server (task 077) are not read there")
    for rel, s, count in CALL_PARAMETERS_GUARDS:
        found = tree.read(rel).count(s)
        if found != count:
            raise PatchError(f"{rel}: {found} occurrences of {s!r}, expected {count}; "
                             "another place sets what the server's call parameters should")


def call_parameters_edited():
    """The files call_parameters() edits."""
    return tuple(sorted({rel for rel, _, _ in CALL_PARAMETERS_EDITS}))


# --- The service account (task 080) -------------------------------------------
# The account of the Pluma server (@support, user.support, no last seen)
# says "service account" where a person's last seen goes, not Telegram's
# "support" (the owner's decision, 2026-11-11). Every status line of a user
# takes the words from Data::OnlineTextSpecial (OnlineText and OnlineTextFull
# of data_peer_values.cpp: the top bar of a chat, the profile, the lists of
# people, the chat preview), which says lng_status_support twice: for
# user.support and for a service user (an id that is a multiple of 1000,
# PeerData::isServiceUser). The key keeps its name and both its uses, and
# gets Pluma's words: no source is edited. This is the built-in English;
# every other language comes from the server's language pack of tdesktop,
# where the server puts the same words under this key in each language
# (pkg/langpack/override.json of the server repository).
PEER_VALUES = SOURCES + "/data/data_peer_values.cpp"
SERVICE_ACCOUNT_KEY = "lng_status_support"
SERVICE_ACCOUNT_TEXT = "service account"
SERVICE_ACCOUNT_OLD = f'"{SERVICE_ACCOUNT_KEY}" = "support";\n'
SERVICE_ACCOUNT_NEW = f'"{SERVICE_ACCOUNT_KEY}" = "{SERVICE_ACCOUNT_TEXT}";\n'
# Who the key is said of. Upstream using it for anyone else, or anywhere
# else, stops the patch until that place is read.
SERVICE_ACCOUNT_USES = tuple(
    f"\t}} else if (user->{check}()) {{\n\t\treturn tr::{SERVICE_ACCOUNT_KEY}(tr::now);\n"
    for check in ("isSupport", "isServiceUser"))


def service_account(tree):
    for s in SERVICE_ACCOUNT_USES:
        tree.expect(PEER_VALUES, s)
    tree.replace(LANG, SERVICE_ACCOUNT_OLD, SERVICE_ACCOUNT_NEW)


def verify_service_account(tree):
    entries = [m["value"] for m in lang_entries(tree.read(LANG)) if m["key"] == SERVICE_ACCOUNT_KEY]
    if entries != [SERVICE_ACCOUNT_TEXT]:
        raise PatchError(f"{LANG}: {SERVICE_ACCOUNT_KEY} is not the text of the service account (task 080)")
    for rel in tree.sources():
        text = tree.scan(rel)
        if rel == PEER_VALUES:
            for s in SERVICE_ACCOUNT_USES:
                if text.count(s) != 1:
                    raise PatchError(f"{rel}: {SERVICE_ACCOUNT_KEY} is not said of {s.split('user->')[1].split('(')[0]} "
                                     "once; who the service account (task 080) is changed")
                text = text.replace(s, "")
        if SERVICE_ACCOUNT_KEY in text:
            raise PatchError(f"{rel}: another use of {SERVICE_ACCOUNT_KEY}, "
                             "which says \"service account\" (task 080)")


def service_account_edited():
    """The files service_account() edits."""
    return (LANG,)


# --- End-to-end group calls (task 094) -----------------------------------------
# Every group call of Pluma is end-to-end (ADR 0060 of the server repository,
# the owner's decision of 2026-11-12): the call of a group or a channel keeps
# the interface and the rights of a chat's call and takes the encryption of a
# conference. Upstream encrypts conferences alone: GroupCall::conference() is
# the origin of the shared call or the start of a conference
# (calls_group_call.cpp 1236-1243), a chat's call is made with
# GroupCallOrigin::Group (data_channel.cpp 1170-1176, data_chat.cpp 242), and
# public_key and block go only with an _e2e (calls_group_call.cpp 1650-1667),
# made in the constructor and in startRejoin() for a conference alone
# (:693-698, :1559-1561). Lines are of the pinned tdesktop and tgcalls, and of
# tde2e at td 51743df, which prepare.py builds (Telegram/build/prepare/
# prepare.py 1978-1981). The edits:
# - GroupCall::e2e(): a conference, or any call but a live story. Not by the
#   server's rtmp_stream, as the task's sketch had it: the server sets that
#   flag (calls_group_call.cpp 2364-2365, data_group_call.cpp 519), and a
#   server must not be able to take a call out of its encryption.
# - _e2e for every such call: in the constructor, in startRejoin(), and in
#   rejoin() when the key of the call has gone to the server already: the
#   chain keeps the key of a join it took (tde2e Call::create refuses a key
#   used before, Call.cpp 608-617, and the server too), and rejoin() runs again without startRejoin()
#   after checkGroupCall misses the ssrc (:3752-3756, checkNextJoinAction
#   :1948-1952), a duplicate ssrc (:1876-1878) or a speaker link
#   (rejoinWithHash :1569-1574).
# - The last block is asked for before every join of a chat's call
#   (refreshLastBlockAndJoin, :1632-1636): upstream skips it while a
#   conference's version is below 2 (Data::GroupCall::blockchainMayBeEmpty),
#   which a conference keeps. On an empty chain the answer has no block and
#   the join is the zero block (tde2e_api.cpp 288-296); two first joins race,
#   the second gets CONF_WRITE_CHAIN_INVALID and asks again (joinFail,
#   :1863-1872).
# - Members of the chain who left the call are removed from it, as a
#   conference's are: Data::GroupCall tracks them for a chat's call too
#   (data_group_call.cpp 71-96, checkStaleParticipants :233-255), the call
#   gives it the members of the chain through lookupReal() and not the
#   conference's _sharedCall (trackParticipantsWithAccess :806-820), and
#   removes them with deleteConferenceCallParticipants(only_left) (:822-860;
#   setupConferenceCall :799-805 for a conference).
# - The participants list shows the emoji of the key and the members of the
#   chain who are not in the call yet for every end-to-end call
#   (calls_group_members.cpp 553, 1768). Not the buttons that add members
#   and share an invite link (:1840): those are a conference's, and a chat's
#   call keeps its own.
# - Rejoins with a new key by the rules of ADR 0060 §5, one rule for the four
#   clients. Upstream rejoins on any failure of tde2e at once ("TdE2E: Got
#   failure, scheduling rejoin!", :786-789) and on GROUPCALL_FORBIDDEN of a
#   write to the chain or of a poll (:848-853, 1909-1917, 1930-1934). A
#   rejoin also follows when sub-chain 0 lags behind the server (it named a
#   block above height + 1 and none applied) for more than 12 seconds, the
#   window tde2e forgets an epoch in plus a margin (tde2e Call.h 98-99), and
#   when for 15 seconds no frame of any sender was decrypted though some
#   came while the chain is current, the watchdog of Web K
#   (groupCallInstance.ts:51); one sender alone failing is that sender's
#   fault, not a reason. At most three rejoins in a rolling five minutes,
#   after 0, 2 and 5 seconds plus up to 1 second at random (each one changes
#   the key of everyone, and members who rejoin at once collide in
#   CONF_WRITE_CHAIN_INVALID); then the call ends with a message
#   (lng_pluma_group_call_e2e_failed), not a loop of joins. A key counts
#   once: tde2e's Call fires a failure for each block of a batch it fails to
#   apply (tde2e_api.cpp 458-505). A rejoin of the transport (a duplicate
#   ssrc, checkGroupCall) does not count. A join refused with
#   CONF_WRITE_CHAIN_INVALID asks for the last block again and joins on it
#   (joinFail, :1863-1872, retries it without end): it gives up after ten
#   refusals in a row while the last block stays the same, a chain that
#   stands, and after a hundred joins while it moves, the race of everyone
#   joining again at once after a restart of the SFU, where the last of N
#   loses up to N - 1 times in a row (the server's TestChainJoinsHerd).
# - The status report of the key, PlumaE2EStatus v1 of ADR 0060 §5: every 5
#   seconds from the join the call sends the SFU of the server, over the
#   data channel tgcalls keeps to it on the main connection (which carries
#   ReceiverVideoConstraints alone today, GroupInstanceCustomImpl.cpp
#   3512-3580), the number of the report since the join, the height of
#   sub-chain 0 applied and the prefix of the hash of its block as the
#   server stores it (tde2e Blockchain.cpp 742-760), the index each
#   sub-chain is polled from, the tde2e error the key failed with
#   (e2e_errors.h 13-40), the epochs of the last frame encrypted, those of
#   the frames decrypted and those that could not be, and per sender the
#   frames decrypted and refused by reason (Decrypt_UnknownEpoch, "Message
#   is too old", "Message is already processed", any other: tde2e Call.cpp
#   349, 482, 485) and how long ago the last was decrypted. Counters and
#   lists of epochs count since the last report; a report is made only
#   while the data channel is open, so what one could not send goes with
#   the next. At most 15 epochs a list, 8 unknown ones, 100 senders and 16
#   KiB, which the server checks (E2E_STATUS_LIMITS). Upstream drops the
#   result of every failed decryption (tde2e_api.cpp 91-100). No key,
#   nonce, emoji or byte of a frame is in it (E2E_STATUS_FIELDS lists every
#   field). tgcalls gains GroupInstanceInterface::sendE2EStatus, in both of
#   its engines.
# - No recording: the server does not record a call, which it cannot hear
#   (phone.toggleGroupCallRecord is not served, ADR 0060 §4), so the menu
#   of a call never offers it (calls_group_menu.cpp 510-512, 541-577); a
#   conference has no such entry upstream either.
# - Never as a channel: the choice of whom to join as offers the user alone,
#   and a scheduled call of a channel is no longer joined as the channel
#   (calls_choose_join_as.cpp 343, 412-437). tgcalls gets the user id of a
#   sender from its peer (calls_group_call.cpp 3310, 3435), 0 for a channel,
#   which no key can be found for; the server refuses any other join_as.
# - No RTMP and no live stories (the owner's decisions 4 and 5 of ADR 0060):
#   the menu's "Stream with…" (window_peer_menu.cpp 4401-4403, 4428-4433)
#   and the process behind it (calls_instance.cpp 191, 376-385,
#   calls_instance.h 97-99, 224), the stream URL and key of the call's
#   settings (calls_group_settings.cpp 702-786), calls_group_rtmp.cpp out of
#   the build, a new call never asks for a stream (:1304-1308), the answer
#   to a join is never read as a broadcast stream (:112-122), whose parts
#   come from the server unencrypted (InstanceMode::Stream), and a live
#   story (messageMediaVideoStream, data_stories.cpp 78-96), the one place a
#   GroupCallOrigin::VideoStream call is made, is left out as a story of an
#   unknown type. tdesktop starts no live story itself (it has no
#   stories.startLive).
# - The engine is tgcalls' own, GroupInstanceCustomImpl, as before 7.5 and as
#   on Android. Upstream's default since 7.5, GroupInstanceReferenceImpl, sends
#   H264 unless confcall_use_vp8 says VP8, whatever codecs the join response
#   lists (outgoingVideoSendsVp8), and Pluma's SFU forwards VP8 alone.
#   tdesktop_voip_legacy_calls of the app config still switches it.
# Messages in a call (calls_group_call.cpp 2451-2484, calls_group_messages.cpp
# 132, 173) stay upstream's: the server does not serve them.
GROUP_CALL = SOURCES + "/calls/group/calls_group_call.cpp"
GROUP_CALL_H = SOURCES + "/calls/group/calls_group_call.h"
GROUP_CALL_MEMBERS = SOURCES + "/calls/group/calls_group_members.cpp"
GROUP_CALL_MENU = SOURCES + "/calls/group/calls_group_menu.cpp"
GROUP_CALL_SETTINGS = SOURCES + "/calls/group/calls_group_settings.cpp"
GROUP_CALL_RTMP = SOURCES + "/calls/group/calls_group_rtmp."
GROUP_CALL_ENGINE = SOURCES + "/calls/group/calls_group_engine.cpp"
CHOOSE_JOIN_AS = SOURCES + "/calls/group/calls_choose_join_as.cpp"
CALLS_INSTANCE = SOURCES + "/calls/calls_instance.cpp"
CALLS_INSTANCE_H = SOURCES + "/calls/calls_instance.h"
DATA_GROUP_CALL = SOURCES + "/data/data_group_call.cpp"
DATA_STORIES = SOURCES + "/data/data_stories.cpp"
PEER_MENU = SOURCES + "/window/window_peer_menu.cpp"
TDE2E_API = SOURCES + "/tde2e/tde2e_api.cpp"
TDE2E_API_H = SOURCES + "/tde2e/tde2e_api.h"
TGCALLS_GROUP = TGCALLS + "/tgcalls/group/GroupInstanceCustomImpl.cpp"
TGCALLS_GROUP_H = TGCALLS + "/tgcalls/group/GroupInstanceCustomImpl.h"
TGCALLS_GROUP_INTERFACE = TGCALLS + "/tgcalls/group/GroupInstanceImpl.h"
TGCALLS_GROUP_REFERENCE = TGCALLS + "/tgcalls/group/GroupInstanceReferenceImpl.cpp"
TGCALLS_GROUP_REFERENCE_H = TGCALLS + "/tgcalls/group/GroupInstanceReferenceImpl.h"

# The built-in English, after this entry; other languages come from the
# server's language pack of tdesktop.
GROUP_CALLS_E2E_STRINGS_AFTER = '"lng_confcall_not_accessible" = "This call is no longer accessible.";\n'
GROUP_CALLS_E2E_STRINGS = {
    "lng_pluma_group_call_e2e_failed": "The encryption of this call keeps failing, so you left it. "
                                       "Join it again.",
}

# Every field of the status report, PlumaE2EStatus v1 of ADR 0060 §5, which
# the server checks: it drops a report with any other, without one of these,
# of another version or over the limits.
E2E_STATUS_FIELDS = ("colibriClass", "v", "seq", "height", "lastBlock", "offset0", "offset1", "error",
                     "sendEpochs", "decryptEpochs", "unknownEpochs", "encrypted", "encryptFailed", "senders")
E2E_STATUS_SENDER_FIELDS = ("user", "ok", "unknownEpoch", "tooOld", "duplicate", "failed", "lastOkMs")
# The limits of a report (tde2e_api.cpp) and the rules of a rejoin
# (calls_group_call.cpp), as ADR 0060 §5 sets them: {constant: its value}.
E2E_STATUS_LIMITS = {
    "kStatusReportVersion": "1",
    "kStatusMaxEpochs": "15",
    "kStatusMaxUnknownEpochs": "8",
    "kStatusMaxSenders": "100",
    "kStatusMaxSize": "16 * 1024",
}
E2E_REJOIN_RULES = {
    "kE2ERejoinsLimit": "3",
    "kE2ERejoinsPeriod": "5 * 60 * crl::time(1000)",
    "kE2ERejoinDelays[]": "{ 0, 2 * crl::time(1000), 5 * crl::time(1000) }",
    "kE2ERejoinJitter": "crl::time(1000)",
    "kE2ELaggingPeriod": "12 * crl::time(1000)",
    "kE2EUndecryptablePeriod": "15 * crl::time(1000)",
    "kE2EChainRetries": "10",
    "kE2EChainAttempts": "100",
    "kE2EStatusPeriod": "5 * crl::time(1000)",
}

GROUP_CALLS_E2E_EDITS = (
    (GROUP_CALL_ENGINE,
     "\t\tu\"tdesktop_voip_legacy_calls\"_q,\n\t\tfalse);\n",
     "\t\tu\"tdesktop_voip_legacy_calls\"_q,\n\t\ttrue); // pluma: the engine Pluma's SFU is checked with\n"),
    # e2e(), next to conference().
    (GROUP_CALL_H,
     "\t[[nodiscard]] bool conference() const;\n",
     "\t[[nodiscard]] bool conference() const;\n"
     "\t[[nodiscard]] bool e2e() const; // pluma: task 094\n"),
    (GROUP_CALL_H,
     "\tvoid initConferenceE2E();\n",
     "\tvoid initConferenceE2E();\n"
     "\t// pluma: the status report of the end-to-end key and the rules of a\n"
     "\t// rejoin with a new one (task 094, ADR 0060 §5).\n"
     "\tvoid sendE2EStatus();\n"
     "\tvoid checkE2EHealth();\n"
     "\tvoid scheduleE2ERejoin(const QString &reason);\n"),
    (GROUP_CALL_H,
     "\tstd::shared_ptr<TdE2E::EncryptDecrypt> _e2eEncryptDecrypt;\n",
     "\tstd::shared_ptr<TdE2E::EncryptDecrypt> _e2eEncryptDecrypt;\n"
     "\t// pluma: the rejoins with a new key in the period and the one waiting,\n"
     "\t// the timers of the status report and of the rules of a rejoin, the joins\n"
     "\t// refused on a chain that changed meanwhile (in a row on the same last\n"
     "\t// block, and in all), the last block read for a join and the one the\n"
     "\t// last refused join was on, and whether the key went to the server\n"
     "\t// (task 094).\n"
     "\tstd::vector<crl::time> _e2eRejoins;\n"
     "\tbase::Timer _e2eRejoinTimer;\n"
     "\tbase::Timer _e2eStatusTimer;\n"
     "\tbase::Timer _e2eCheckTimer;\n"
     "\tint _e2eChainRetries = 0;\n"
     "\tint _e2eChainAttempts = 0;\n"
     "\tQByteArray _e2eChainBlock;\n"
     "\tstd::optional<QByteArray> _e2eChainRefusedOn;\n"
     "\tbool _e2eKeySent = false;\n"),
    (GROUP_CALL,
     "constexpr auto kShortPollChainBlocksPerRequest = 50;\n",
     "constexpr auto kShortPollChainBlocksPerRequest = 50;\n"
     "// pluma: the rules of a rejoin with a new end-to-end key and its status\n"
     "// report (task 094, ADR 0060 §5). At most kE2ERejoinsLimit rejoins in a\n"
     "// rolling kE2ERejoinsPeriod, each after its delay of kE2ERejoinDelays plus up\n"
     "// to kE2ERejoinJitter at random; sub-chain 0 lagging behind the server for\n"
     "// kE2ELaggingPeriod, or no frame decrypted for kE2EUndecryptablePeriod, are\n"
     "// reasons for one, checked each kE2ECheckPeriod. A join refused because the\n"
     "// chain changed meanwhile is retried until kE2EChainRetries refusals in a row\n"
     "// on the same last block, and at most kE2EChainAttempts joins in all.\n"
     "constexpr auto kE2ERejoinsLimit = 3;\n"
     "constexpr auto kE2ERejoinsPeriod = 5 * 60 * crl::time(1000);\n"
     "constexpr crl::time kE2ERejoinDelays[] = { 0, 2 * crl::time(1000), 5 * crl::time(1000) };\n"
     "constexpr auto kE2ERejoinJitter = crl::time(1000);\n"
     "constexpr auto kE2ELaggingPeriod = 12 * crl::time(1000);\n"
     "constexpr auto kE2EUndecryptablePeriod = 15 * crl::time(1000);\n"
     "constexpr auto kE2ECheckPeriod = crl::time(1000);\n"
     "constexpr auto kE2EChainRetries = 10;\n"
     "constexpr auto kE2EChainAttempts = 100;\n"
     "constexpr auto kE2EStatusPeriod = 5 * crl::time(1000);\n"
     "static_assert(std::size(kE2ERejoinDelays) == kE2ERejoinsLimit);\n"),
    # The answer to a join is never a broadcast stream.
    (GROUP_CALL,
     "\tif (document.object().value(\"stream\").toBool()) {\n"
     "\t\treturn JoinBroadcastStream{\n"
     "\t\t\t.rtmp = document.object().value(\"rtmp\").toBool(),\n"
     "\t\t\t.rtmpInfo = {\n"
     "\t\t\t\t.url = document.object().value(\"rtmp_stream_url\").toString(),\n"
     "\t\t\t\t.key = document.object().value(\"rtmp_stream_key\").toString(),\n"
     "\t\t\t},\n"
     "\t\t};\n"
     "\t}\n",
     "\t// pluma: never a broadcast stream, RTMP or not (task 094): its parts\n"
     "\t// come from the server unencrypted, so \"stream\" in the answer would take\n"
     "\t// an end-to-end call out of its encryption.\n"),
    (GROUP_CALL,
     "\t} else if (!_sharedCall && (startInfo.migrating || startInfo.show)) {\n"
     "\t\tinitConferenceE2E();\n"
     "\t}\n",
     "\t} else if (!_sharedCall && (startInfo.migrating || startInfo.show)) {\n"
     "\t\tinitConferenceE2E();\n"
     "\t} else if (e2e()) {\n"
     "\t\t// pluma: a call of a group or a channel takes the encryption of a\n"
     "\t\t// conference (task 094).\n"
     "\t\tinitConferenceE2E();\n"
     "\t}\n"),
    (GROUP_CALL,
     "\tconst auto tde2eUserId = TdE2E::MakeUserId(_peer->session().user());\n"
     "\t_e2e = std::make_unique<TdE2E::Call>(tde2eUserId);\n",
     "\tconst auto tde2eUserId = TdE2E::MakeUserId(_peer->session().user());\n"
     "\t_e2e = std::make_unique<TdE2E::Call>(tde2eUserId);\n"
     "\t_e2eKeySent = false; // pluma: task 094\n"),
    (GROUP_CALL,
     "\t_e2e->failures() | rpl::on_next([=] {\n"
     "\t\tLOG((\"TdE2E: Got failure, scheduling rejoin!\"));\n"
     "\t\tcrl::on_main(this, [=] { startRejoin(); });\n"
     "\t}, _e2e->lifetime());\n",
     "\t// pluma: one failure of a key is one rejoin: a batch of blocks fires a\n"
     "\t// failure for each block it fails to apply (TdE2E::Call::apply). The\n"
     "\t// rejoin goes by the rules of scheduleE2ERejoin (task 094).\n"
     "\t_e2e->failures() | rpl::take(1) | rpl::on_next([=] {\n"
     "\t\tcrl::on_main(this, [=] {\n"
     "\t\t\tscheduleE2ERejoin(u\"Got failure\"_q);\n"
     "\t\t});\n"
     "\t}, _e2e->lifetime());\n"),
    (GROUP_CALL,
     "void GroupCall::trackParticipantsWithAccess() {\n"
     "\tif (!_sharedCall || !_e2e) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\n"
     "\t_e2e->participantsSetValue(\n"
     "\t) | rpl::on_next([=](const TdE2E::ParticipantsSet &set) {\n"
     "\t\tauto users = base::flat_set<UserId>();\n"
     "\t\tusers.reserve(set.list.size());\n"
     "\t\tfor (const auto &id : set.list) {\n"
     "\t\t\tusers.emplace(UserId(id.v));\n"
     "\t\t}\n"
     "\t\t_sharedCall->setParticipantsWithAccess(std::move(users));\n"
     "\t}, _e2e->lifetime());\n"
     "}\n",
     "void GroupCall::trackParticipantsWithAccess() {\n"
     "\tif (!_e2e) { // pluma: a call of a group or a channel too (task 094)\n"
     "\t\treturn;\n"
     "\t}\n"
     "\n"
     "\t_e2e->participantsSetValue(\n"
     "\t) | rpl::on_next([=](const TdE2E::ParticipantsSet &set) {\n"
     "\t\tauto users = base::flat_set<UserId>();\n"
     "\t\tusers.reserve(set.list.size());\n"
     "\t\tfor (const auto &id : set.list) {\n"
     "\t\t\tusers.emplace(UserId(id.v));\n"
     "\t\t}\n"
     "\t\t// pluma: the call's Data::GroupCall, a conference's or a chat's.\n"
     "\t\tif (const auto real = lookupReal()) {\n"
     "\t\t\treal->setParticipantsWithAccess(std::move(users));\n"
     "\t\t}\n"
     "\t}, _e2e->lifetime());\n"
     "}\n"
     "\n"
     "void GroupCall::sendE2EStatus() {\n"
     "\t// pluma: the status of the end-to-end key, to the server's SFU over the\n"
     "\t// data channel of the main connection (task 094, ADR 0060 §5). The chain\n"
     "\t// is read here, on the main thread; tgcalls makes the report only while\n"
     "\t// the data channel is open, so the frames of one it could not send go\n"
     "\t// with the next.\n"
     "\tif (!_instance || !_e2e || !_e2eEncryptDecrypt) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tconst auto status = _e2e->status();\n"
     "\tconst auto frames = _e2eEncryptDecrypt;\n"
     "\t_instance->sendE2EStatus([=] {\n"
     "\t\treturn TdE2E::StatusReport(status, *frames).toStdString();\n"
     "\t});\n"
     "}\n"
     "\n"
     "void GroupCall::checkE2EHealth() {\n"
     "\t// pluma: rules 2 and 4 of a rejoin (task 094, ADR 0060 §5); none is\n"
     "\t// checked while a join or a rejoin goes.\n"
     "\tconst auto state = _state.current();\n"
     "\tif (!_e2e\n"
     "\t\t|| !_e2eEncryptDecrypt\n"
     "\t\t|| (state != State::Joined && state != State::Connecting)\n"
     "\t\t|| _joinState.action != JoinAction::None\n"
     "\t\t|| _e2eRejoinTimer.isActive()) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tconst auto now = crl::now();\n"
     "\tconst auto lagging = _e2e->laggingSince(now);\n"
     "\tif (lagging && now - lagging > kE2ELaggingPeriod) {\n"
     "\t\tscheduleE2ERejoin(u\"Chain lags behind the server\"_q);\n"
     "\t\treturn;\n"
     "\t}\n"
     "\t// Every sender who sent frames for the period failed to be decrypted,\n"
     "\t// though the chain is current: what is wrong is on this side. One sender\n"
     "\t// alone failing is that sender's fault, caught by its own rules.\n"
     "\tconst auto frames = _e2eEncryptDecrypt->health();\n"
     "\tif (!lagging\n"
     "\t\t&& frames.failingSince\n"
     "\t\t&& now - frames.failingSince >= kE2EUndecryptablePeriod\n"
     "\t\t&& now - frames.lastFailure < kE2EUndecryptablePeriod) {\n"
     "\t\tscheduleE2ERejoin(u\"No frame decrypted\"_q);\n"
     "\t}\n"
     "}\n"
     "\n"
     "void GroupCall::scheduleE2ERejoin(const QString &reason) {\n"
     "\t// pluma: a rejoin with a new key by the rules of ADR 0060 §5 (task 094),\n"
     "\t// one at a time: at most kE2ERejoinsLimit in kE2ERejoinsPeriod, each\n"
     "\t// after a longer delay, so that members who rejoin at once do not\n"
     "\t// collide (each rejoin changes the key of everyone in the call). Then\n"
     "\t// the call ends with a message, not a loop of joins.\n"
     "\tif (_e2eRejoinTimer.isActive()) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tconst auto now = crl::now();\n"
     "\t_e2eRejoins.erase(ranges::remove_if(_e2eRejoins, [&](crl::time at) {\n"
     "\t\treturn (at + kE2ERejoinsPeriod <= now);\n"
     "\t}), end(_e2eRejoins));\n"
     "\tconst auto index = int(_e2eRejoins.size());\n"
     "\tif (index >= kE2ERejoinsLimit) {\n"
     "\t\tLOG((\"TdE2E: %1, too many rejoins, hanging up!\").arg(reason));\n"
     "\t\tUi::Toast::Show(tr::lng_pluma_group_call_e2e_failed(tr::now));\n"
     "\t\thangup();\n"
     "\t\treturn;\n"
     "\t}\n"
     "\t_e2eRejoins.push_back(now);\n"
     "\tconst auto delay = kE2ERejoinDelays[index]\n"
     "\t\t+ base::RandomIndex(int(kE2ERejoinJitter) + 1);\n"
     "\tLOG((\"TdE2E: %1, scheduling rejoin in %2 ms!\").arg(reason).arg(delay));\n"
     "\t_e2eRejoinTimer.setCallback([=] {\n"
     "\t\tconst auto state = _state.current();\n"
     "\t\tif (state == State::Joining\n"
     "\t\t\t|| state == State::Joined\n"
     "\t\t\t|| state == State::Connecting) {\n"
     "\t\t\tstartRejoin();\n"
     "\t\t}\n"
     "\t});\n"
     "\t_e2eRejoinTimer.callOnce(delay);\n"
     "}\n"),
    (GROUP_CALL,
     "void GroupCall::subscribeToReal(not_null<Data::GroupCall*> real) {\n"
     "\t_listenersHidden = real->listenersHidden();\n",
     "void GroupCall::subscribeToReal(not_null<Data::GroupCall*> real) {\n"
     "\t_listenersHidden = real->listenersHidden();\n"
     "\n"
     "\t// pluma: the members of the chain who left a call of a group or a\n"
     "\t// channel are removed from it, as a conference's are\n"
     "\t// (setupConferenceCall; task 094).\n"
     "\tif (!_sharedCall) {\n"
     "\t\treal->staleParticipantIds(\n"
     "\t\t) | rpl::on_next([=](const base::flat_set<UserId> &staleIds) {\n"
     "\t\t\tif (_e2e) {\n"
     "\t\t\t\tremoveConferenceParticipants(staleIds, true);\n"
     "\t\t\t}\n"
     "\t\t}, _lifetime);\n"
     "\t}\n"),
    (GROUP_CALL,
     "bool GroupCall::videoStream() const {\n",
     "bool GroupCall::e2e() const {\n"
     "\t// pluma: every group call but a live story is end-to-end, a call of a\n"
     "\t// group or a channel by the encryption of a conference (task 094). Not\n"
     "\t// by the server's rtmp_stream: the server may not turn it off.\n"
     "\treturn conference() || !videoStream();\n"
     "}\n"
     "\n"
     "bool GroupCall::videoStream() const {\n"),
    # A new call is never an RTMP stream.
    (GROUP_CALL,
     "void GroupCall::start(TimeId scheduleDate, bool rtmp) {\n"
     "\tusing Flag = MTPphone_CreateGroupCall::Flag;\n"
     "\t_createRequestId = _api.request(MTPphone_CreateGroupCall(\n"
     "\t\tMTP_flags((scheduleDate ? Flag::f_schedule_date : Flag(0))\n"
     "\t\t\t| (rtmp ? Flag::f_rtmp_stream : Flag(0))),\n",
     "void GroupCall::start(TimeId scheduleDate, bool) {\n"
     "\tusing Flag = MTPphone_CreateGroupCall::Flag;\n"
     "\t_createRequestId = _api.request(MTPphone_CreateGroupCall(\n"
     "\t\t// pluma: never an RTMP stream (task 094).\n"
     "\t\tMTP_flags(scheduleDate ? Flag::f_schedule_date : Flag(0)),\n"),
    (GROUP_CALL,
     "\tif (conference()) {\n"
     "\t\tinitConferenceE2E();\n"
     "\t}\n"
     "\tsetState(State::Joining);\n"
     "\trejoin();\n",
     "\tif (e2e()) { // pluma: task 094\n"
     "\t\tinitConferenceE2E();\n"
     "\t}\n"
     "\tsetState(State::Joining);\n"
     "\trejoin();\n"),
    (GROUP_CALL,
     "\t_joinState.action = JoinAction::Joining;\n"
     "\t_joinState.ssrc = 0;\n",
     "\t// pluma: a join of an end-to-end call takes a new key once the old one\n"
     "\t// went to the server: the chain keeps it (task 094).\n"
     "\tif (_e2eKeySent && e2e()) {\n"
     "\t\tinitConferenceE2E();\n"
     "\t}\n"
     "\t_joinState.action = JoinAction::Joining;\n"
     "\t_joinState.ssrc = 0;\n"),
    (GROUP_CALL,
     "\t\t\t} else if (conference()\n"
     "\t\t\t\t&& _sharedCall\n"
     "\t\t\t\t&& !_sharedCall->blockchainMayBeEmpty()\n"
     "\t\t\t\t&& !_e2e->hasLastBlock0()) {\n",
     "\t\t\t} else if (e2e()\n"
     "\t\t\t\t// pluma: a call of a group or a channel asks for the last\n"
     "\t\t\t\t// block before every join; a conference skips it while its\n"
     "\t\t\t\t// chain may be empty, as upstream does (task 094).\n"
     "\t\t\t\t&& !(_sharedCall && _sharedCall->blockchainMayBeEmpty())\n"
     "\t\t\t\t&& !_e2e->hasLastBlock0()) {\n"),
    (GROUP_CALL,
     "\t\tUi::Toast::Show(u\"Could not generate join block.\"_q);\n"
     "\t\treturn;\n"
     "\t}\n",
     "\t\t// pluma: a key, not a text in English (task 118).\n"
     "\t\tUi::Toast::Show(tr::lng_pluma_group_call_join_failed(tr::now));\n"
     "\t\treturn;\n"
     "\t}\n"
     "\t_e2eKeySent = (_e2e != nullptr); // pluma: task 094\n"),
    (GROUP_CALL,
     "\tconst auto joinBlock = _e2e->makeJoinBlock().data;\n"
     "\tAssert(!joinBlock.isEmpty());\n",
     "\tconst auto joinBlock = _e2e->makeJoinBlock().data;\n"
     "\tAssert(!joinBlock.isEmpty());\n"
     "\t_e2eKeySent = true; // pluma: task 094\n"),
    (GROUP_CALL,
     "\tif (_e2e) {\n"
     "\t\t_e2e->joined();\n",
     "\tif (_e2e) {\n"
     "\t\t_e2e->joined();\n"
     "\t\t// pluma: a new join: the report's number and its counters start\n"
     "\t\t// again, the first report goes in kE2EStatusPeriod and the rules of a\n"
     "\t\t// rejoin are checked from now (task 094, ADR 0060 §5).\n"
     "\t\t_e2eChainRetries = 0;\n"
     "\t\t_e2eChainAttempts = 0;\n"
     "\t\t_e2eChainRefusedOn = std::nullopt;\n"
     "\t\tif (_e2eEncryptDecrypt) {\n"
     "\t\t\t_e2eEncryptDecrypt->reset();\n"
     "\t\t}\n"
     "\t\t_e2eStatusTimer.setCallback([=] { sendE2EStatus(); });\n"
     "\t\t_e2eStatusTimer.callEach(kE2EStatusPeriod);\n"
     "\t\t_e2eCheckTimer.setCallback([=] { checkE2EHealth(); });\n"
     "\t\t_e2eCheckTimer.callEach(kE2ECheckPeriod);\n"),
    (GROUP_CALL,
     "\tif (_e2e) {\n"
     "\t\tif (error.startsWith(u\"CONF_WRITE_CHAIN_INVALID\"_q)) {\n"
     "\t\t\tif (_id) {\n"
     "\t\t\t\trefreshLastBlockAndJoin();\n"
     "\t\t\t} else {\n"
     "\t\t\t\thangup();\n"
     "\t\t\t}\n"
     "\t\t\treturn;\n"
     "\t\t}\n"
     "\t}\n",
     "\tif (_e2e) {\n"
     "\t\tif (error.startsWith(u\"CONF_WRITE_CHAIN_INVALID\"_q)) {\n"
     "\t\t\t// pluma: another join took the height first; the last block is\n"
     "\t\t\t// read again and joined on (task 094, ADR 0060 §5). Refusals count\n"
     "\t\t\t// against kE2EChainRetries only in a row on the same last block, a\n"
     "\t\t\t// chain that stands; while it moves, as when everyone joins again\n"
     "\t\t\t// after a restart of the SFU, a join is retried up to\n"
     "\t\t\t// kE2EChainAttempts times. Then it is the error of a join.\n"
     "\t\t\tif (!_id) {\n"
     "\t\t\t\thangup();\n"
     "\t\t\t\treturn;\n"
     "\t\t\t}\n"
     "\t\t\tif (_e2eChainRefusedOn != _e2eChainBlock) {\n"
     "\t\t\t\t_e2eChainRetries = 0;\n"
     "\t\t\t}\n"
     "\t\t\t_e2eChainRefusedOn = _e2eChainBlock;\n"
     "\t\t\tif (++_e2eChainRetries < kE2EChainRetries\n"
     "\t\t\t\t&& ++_e2eChainAttempts < kE2EChainAttempts) {\n"
     "\t\t\t\trefreshLastBlockAndJoin();\n"
     "\t\t\t\treturn;\n"
     "\t\t\t}\n"
     "\t\t}\n"
     "\t}\n"),
    # The last block a join is made on, which joinFail() compares (task 094).
    (GROUP_CALL,
     "\t\t_e2e->refreshLastBlock0({});\n",
     "\t\t_e2e->refreshLastBlock0({});\n"
     "\t\t_e2eChainBlock = QByteArray(); // pluma: task 094\n"),
    (GROUP_CALL,
     "\t\t\t\t_e2e->refreshLastBlock0(TdE2E::Block{ blocks.back().v });\n",
     "\t\t\t\t_e2e->refreshLastBlock0(TdE2E::Block{ blocks.back().v });\n"
     "\t\t\t\t_e2eChainBlock = blocks.back().v; // pluma: task 094\n"),
    # GROUPCALL_FORBIDDEN on a write to the chain or a poll of it: a rejoin by
    # the rules (task 094).
    (GROUP_CALL,
     "\t\t\t\t\"Rejoin after error '%1' in delete confcall participants\"\n"
     "\t\t\t\t).arg(type));\n"
     "\t\t\tstartRejoin();\n",
     "\t\t\t\t\"Rejoin after error '%1' in delete confcall participants\"\n"
     "\t\t\t\t).arg(type));\n"
     "\t\t\tscheduleE2ERejoin(type); // pluma: task 094\n"),
    (GROUP_CALL,
     "\t\t\tLOG((\"Call Info: Rejoin after error '%1' in get chain blocks.\"\n"
     "\t\t\t\t).arg(error.type()));\n"
     "\t\t\tstartRejoin();\n",
     "\t\t\tLOG((\"Call Info: Rejoin after error '%1' in get chain blocks.\"\n"
     "\t\t\t\t).arg(error.type()));\n"
     "\t\t\tscheduleE2ERejoin(error.type()); // pluma: task 094\n"),
    (GROUP_CALL,
     "\t\t\tLOG((\"Call Info: Rejoin after error '%1' in send confcall block.\"\n"
     "\t\t\t\t).arg(type));\n"
     "\t\t\tstartRejoin();\n",
     "\t\t\tLOG((\"Call Info: Rejoin after error '%1' in send confcall block.\"\n"
     "\t\t\t\t).arg(type));\n"
     "\t\t\tscheduleE2ERejoin(type); // pluma: task 094\n"),
    # No recording: the server does not record a call.
    (GROUP_CALL_MENU,
     "\tconst auto addEditRecording = !conference\n"
     "\t\t&& call->canManage()\n"
     "\t\t&& !real->scheduleDate();\n",
     "\t// pluma: no recording: the server does not record a call, which is end\n"
     "\t// to end (phone.toggleGroupCallRecord is not served; task 094, ADR 0060\n"
     "\t// §4).\n"
     "\tconst auto addEditRecording = false;\n"),
    (DATA_GROUP_CALL,
     "\tif (_conference) {\n"
     "\t\tsession().data().registerGroupCall(this);\n"
     "\n"
     "\t\t_participantUpdates.events(\n",
     "\tif (_conference || _videoStream) {\n"
     "\t\tsession().data().registerGroupCall(this);\n"
     "\t}\n"
     "\t// pluma: the members of the chain who left a call of a group or a\n"
     "\t// channel are found as a conference's are (task 094).\n"
     "\tif (!_videoStream) {\n"
     "\t\t_participantUpdates.events(\n"),
    (DATA_GROUP_CALL,
     "\t\t}, _checkStaleLifetime);\n"
     "\t} else if (_videoStream) {\n"
     "\t\tsession().data().registerGroupCall(this);\n"
     "\t}\n",
     "\t\t}, _checkStaleLifetime);\n"
     "\t}\n"),
    (GROUP_CALL_MEMBERS,
     "void Members::Controller::setupWithAccessUsers() {\n"
     "\tconst auto conference = _call->sharedCall().get();\n"
     "\tif (!_call->conference() || !conference) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tconference->participantsWithAccessValue(\n"
     "\t) | rpl::on_next([=](base::flat_set<UserId> &&nowIds) {\n",
     "void Members::Controller::setupWithAccessUsers() {\n"
     "\t// pluma: the members of the chain of a call of a group or a channel\n"
     "\t// too (task 094).\n"
     "\tif (!_call->e2e()) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\t_call->real(\n"
     "\t) | rpl::map([](not_null<Data::GroupCall*> real) {\n"
     "\t\treturn real->participantsWithAccessValue();\n"
     "\t}) | rpl::flatten_latest(\n"
     "\t) | rpl::on_next([=](base::flat_set<UserId> &&nowIds) {\n"),
    (GROUP_CALL_MEMBERS,
     ", _fingerprint(call->conference()\n",
     ", _fingerprint(call->e2e() // pluma: task 094\n"),
    # Never as a channel.
    (CHOOSE_JOIN_AS,
     "\tconst auto self = peer->session().user();\n"
     "\tauto info = JoinInfo{ .peer = peer, .joinAs = self };\n",
     "\tconst auto self = peer->session().user();\n"
     "\t// pluma: only the user joins a group call, which is end-to-end, never\n"
     "\t// as a channel (task 094).\n"
     "\tlist = { not_null<PeerData*>(self) };\n"
     "\tauto info = JoinInfo{ .peer = peer, .joinAs = self };\n"),
    (CHOOSE_JOIN_AS,
     "\t\t\tJoinInfo{ .peer = peer, .joinAs = peer },\n",
     "\t\t\t// pluma: never as the channel (task 094).\n"
     "\t\t\tJoinInfo{ .peer = peer, .joinAs = peer->session().user() },\n"),
    # No RTMP.
    (PEER_MENU,
     "\tconst auto rtmpCallback = [=] {\n"
     "\t\tCore::App().calls().showStartWithRtmp(controller->uiShow(), peer);\n"
     "\t};\n",
     ""),
    (PEER_MENU,
     "\t\t\t&st::menuIconReschedule);\n"
     "\t\taddAction(\n"
     "\t\t\t(livestream\n"
     "\t\t\t\t? tr::lng_menu_start_group_call_with_channel\n"
     "\t\t\t\t: tr::lng_menu_start_group_call_with)(tr::now),\n"
     "\t\t\trtmpCallback,\n"
     "\t\t\t&st::menuIconStartStreamWith);\n",
     "\t\t\t&st::menuIconReschedule);\n"
     "\t\t// pluma: no \"Stream with...\": no RTMP (task 094).\n"),
    (CALLS_INSTANCE,
     ", _startWithRtmp(std::make_unique<Group::StartRtmpProcess>())\n",
     ""),
    (CALLS_INSTANCE,
     "void Instance::showStartWithRtmp(\n"
     "\t\tstd::shared_ptr<Ui::Show> show,\n"
     "\t\tnot_null<PeerData*> peer) {\n"
     "\t_startWithRtmp->start(peer, show, [=](Group::JoinInfo info) {\n"
     "\t\tconfirmLeaveCurrent(show, peer, {}, [=](auto) {\n"
     "\t\t\t_startWithRtmp->close();\n"
     "\t\t\tcreateGroupCall(std::move(info), MTP_inputGroupCall({}, {}));\n"
     "\t\t});\n"
     "\t});\n"
     "}\n"
     "\n",
     ""),
    (CALLS_INSTANCE_H,
     "\tvoid showStartWithRtmp(\n"
     "\t\tstd::shared_ptr<Ui::Show> show,\n"
     "\t\tnot_null<PeerData*> peer);\n",
     ""),
    (CALLS_INSTANCE_H,
     "\tconst std::unique_ptr<Group::StartRtmpProcess> _startWithRtmp;\n",
     ""),
    (CALLS_INSTANCE_H,
     "class StartRtmpProcess;\n",
     ""),
    (CMAKE_APP,
     "    calls/group/calls_group_rtmp.cpp\n"
     "    calls/group/calls_group_rtmp.h\n",
     ""),
    # No live stories.
    (DATA_STORIES,
     "\t\tconst std::shared_ptr<GroupCall> &existingCall) {\n"
     "\treturn media.match([&](const MTPDmessageMediaPhoto &data)\n",
     "\t\t[[maybe_unused]] const std::shared_ptr<GroupCall> &existingCall) {\n"
     "\treturn media.match([&](const MTPDmessageMediaPhoto &data)\n"),
    (DATA_STORIES,
     "\t}, [&](const MTPDmessageMediaVideoStream &data) {\n"
     "\t\tconst auto rtmp = data.is_rtmp_stream();\n"
     "\t\treturn std::make_optional(data.vcall().match([&](\n"
     "\t\t\t\tconst MTPDinputGroupCall &data) {\n"
     "\t\t\tauto call = (existingCall\n"
     "\t\t\t\t&& existingCall->peer() == peer\n"
     "\t\t\t\t&& existingCall->id() == data.vid().v)\n"
     "\t\t\t\t? existingCall\n"
     "\t\t\t\t: std::make_shared<Data::GroupCall>(\n"
     "\t\t\t\t\tpeer,\n"
     "\t\t\t\t\tdata.vid().v,\n"
     "\t\t\t\t\tdata.vaccess_hash().v,\n"
     "\t\t\t\t\tTimeId(),\n"
     "\t\t\t\t\trtmp,\n"
     "\t\t\t\t\tGroupCallOrigin::VideoStream);\n"
     "\t\t\treturn StoryMedia{ std::move(call) };\n"
     "\t\t}, [](const auto &) {\n"
     "\t\t\treturn StoryMedia();\n"
     "\t\t}));\n",
     "\t}, [&](const MTPDmessageMediaVideoStream &) {\n"
     "\t\t// pluma: no live stories (task 094): a live story is a group call\n"
     "\t\t// without end-to-end encryption, which the server does not serve. The\n"
     "\t\t// story is left out, as one of an unknown type.\n"
     "\t\treturn std::optional<StoryMedia>();\n"),
    # The counters of the frames and the status of the chain (tde2e).
    (TDE2E_API_H,
     "#include \"base/basic_types.h\"\n"
     "#include \"base/flat_set.h\"\n",
     "#include \"base/basic_types.h\"\n"
     "#include \"base/flat_map.h\" // pluma: task 094\n"
     "#include \"base/flat_set.h\"\n"),
    (TDE2E_API_H,
     "#include <crl/crl_time.h>\n",
     "#include <crl/crl_time.h>\n"
     "\n"
     "#include <array> // pluma: task 094\n"
     "#include <mutex>\n"),
    (TDE2E_API_H,
     "\tvoid setCallId(CallId id);\n"
     "\tvoid clearCallId(CallId fromId);\n"
     "\n"
     "private:\n"
     "\tstd::atomic<uint64> _id = 0;\n"
     "\n"
     "};\n",
     "\tvoid setCallId(CallId id);\n"
     "\tvoid clearCallId(CallId fromId);\n"
     "\n"
     "\t// pluma: what the frames of the call met, for the status report of the\n"
     "\t// key and the rules of a rejoin (task 094, ADR 0060 §5). Epochs go by\n"
     "\t// the first 8 bytes of their hash.\n"
     "\tusing EpochPrefix = std::array<uint8, 8>;\n"
     "\tstruct SenderFrames {\n"
     "\t\tint64 ok = 0;\n"
     "\t\tint64 unknownEpoch = 0;\n"
     "\t\tint64 tooOld = 0;\n"
     "\t\tint64 duplicate = 0;\n"
     "\t\tint64 failed = 0;\n"
     "\t};\n"
     "\t// The frames since the last report, but sendEpochs, the epochs of the\n"
     "\t// last frame encrypted, and lastOk, when each sender was last decrypted\n"
     "\t// since the join; seq numbers the reports since the join.\n"
     "\tstruct Frames {\n"
     "\t\tint64 seq = 0;\n"
     "\t\tbase::flat_map<int64, SenderFrames> senders;\n"
     "\t\tbase::flat_map<int64, crl::time> lastOk;\n"
     "\t\tstd::vector<EpochPrefix> sendEpochs;\n"
     "\t\tstd::vector<EpochPrefix> decryptEpochs;\n"
     "\t\tstd::vector<EpochPrefix> unknownEpochs;\n"
     "\t\tint64 encrypted = 0;\n"
     "\t\tint64 encryptFailed = 0;\n"
     "\t};\n"
     "\t// The frames of the next report, numbered; its counters start again.\n"
     "\t[[nodiscard]] Frames takeFrames();\n"
     "\t// Since when no frame was decrypted though some were refused (with\n"
     "\t// Decrypt_UnknownEpoch or any error but a frame too old or seen\n"
     "\t// already), 0 while the last frame met was decrypted, and when one was\n"
     "\t// refused last.\n"
     "\tstruct Health {\n"
     "\t\tcrl::time failingSince = 0;\n"
     "\t\tcrl::time lastFailure = 0;\n"
     "\t};\n"
     "\t[[nodiscard]] Health health() const;\n"
     "\t// A new join: everything starts again.\n"
     "\tvoid reset();\n"
     "\n"
     "private:\n"
     "\tvoid countEncrypted(const EncryptionBuffer *result, int32_t prefix);\n"
     "\tvoid countDecrypted(\n"
     "\t\tint64_t userId,\n"
     "\t\tconst EncryptionBuffer &data,\n"
     "\t\tstd::optional<int> errorCode,\n"
     "\t\tconst std::string &errorMessage);\n"
     "\n"
     "\tstd::atomic<uint64> _id = 0;\n"
     "\tmutable std::mutex _framesMutex;\n"
     "\tFrames _frames;\n"
     "\tHealth _health;\n"
     "\n"
     "};\n"),
    (TDE2E_API_H,
     "\t[[nodiscard]] auto participantsSetValue() const\n"
     "\t\t-> rpl::producer<ParticipantsSet>;\n",
     "\t[[nodiscard]] auto participantsSetValue() const\n"
     "\t\t-> rpl::producer<ParticipantsSet>;\n"
     "\n"
     "\t// pluma: this side of the chain, for the status report of the key\n"
     "\t// (task 094, ADR 0060 §5): the height of sub-chain 0 applied, -1\n"
     "\t// without a state (before the join or after a failure); the first 8\n"
     "\t// bytes of SHA-256 of the block at that height in the form the server\n"
     "\t// stores it, empty without a state; the index each sub-chain is polled\n"
     "\t// from next, -1 while unknown; the tde2e error the call failed with.\n"
     "\tstruct Status {\n"
     "\t\tint height = -1;\n"
     "\t\tQByteArray lastBlock;\n"
     "\t\tint offsets[2] = { -1, -1 };\n"
     "\t\tint error = 0;\n"
     "\t};\n"
     "\t[[nodiscard]] Status status() const;\n"
     "\t// pluma: since when sub-chain 0 lags behind the server: the server named\n"
     "\t// a block above the one to apply next, and none was applied since; 0\n"
     "\t// while it does not lag (task 094, ADR 0060 §5).\n"
     "\t[[nodiscard]] crl::time laggingSince(crl::time now);\n"),
    (TDE2E_API_H,
     "\tstd::optional<CallFailure> _failure;\n",
     "\tstd::optional<CallFailure> _failure;\n"
     "\t// pluma: the tde2e error of the failure, the hash prefix of the block of\n"
     "\t// sub-chain 0 applied last, the index the server named after its last\n"
     "\t// block, and the height sub-chain 0 lags at and since when (task 094).\n"
     "\tint _failureCode = 0;\n"
     "\tQByteArray _appliedBlock0;\n"
     "\tint _serverNext0 = 0;\n"
     "\tint _laggingHeight = -1;\n"
     "\tcrl::time _laggingSince = 0;\n"),
    (TDE2E_API_H,
     "\trpl::lifetime _lifetime;\n"
     "\n"
     "};\n"
     "\n"
     "} // namespace TdE2E\n",
     "\trpl::lifetime _lifetime;\n"
     "\n"
     "};\n"
     "\n"
     "// pluma: the PlumaE2EStatus v1 message of the data channel (task 094, ADR\n"
     "// 0060 §5), of the status of the chain read on the main thread; it takes the\n"
     "// frames counted since the last report.\n"
     "[[nodiscard]] QByteArray StatusReport(\n"
     "\tconst Call::Status &status,\n"
     "\tEncryptDecrypt &frames);\n"
     "\n"
     "} // namespace TdE2E\n"),
    (TDE2E_API,
     "#include <td/e2e/e2e_api.h>\n",
     "#include <td/e2e/e2e_api.h>\n"
     "\n"
     "// pluma: the status report of the key (task 094).\n"
     "#include <QtCore/QCryptographicHash>\n"
     "#include <QtCore/QJsonArray>\n"
     "#include <QtCore/QJsonDocument>\n"
     "#include <QtCore/QJsonObject>\n"),
    (TDE2E_API,
     "#define LOG_AND_FAIL(error, reason) \\\n"
     "\tLOG_ERROR(error); \\\n"
     "\tfail(reason)\n",
     "#define LOG_AND_FAIL(error, reason) \\\n"
     "\tLOG_ERROR(error); \\\n"
     "\t_failureCode = int(error.code); /* pluma: task 094 */ \\\n"
     "\tfail(reason)\n"),
    (TDE2E_API,
     "constexpr auto kShortPollChainBlocksWaitFor = crl::time(1000);\n",
     "constexpr auto kShortPollChainBlocksWaitFor = crl::time(1000);\n"
     "\n"
     "// pluma: the status report of the key, PlumaE2EStatus v1 of ADR 0060 §5\n"
     "// (task 094): its version and limits, which the server checks, and the\n"
     "// header of a frame of tde2e (Call.cpp 286-350: the size of the unencrypted\n"
     "// prefix in the last 4 bytes; after the prefix a 32-bit head whose low byte\n"
     "// counts the epochs, at most 15, then their 32-byte hashes).\n"
     "constexpr auto kStatusReportVersion = 1;\n"
     "constexpr auto kStatusMaxEpochs = 15;\n"
     "constexpr auto kStatusMaxUnknownEpochs = 8;\n"
     "constexpr auto kStatusMaxSenders = 100;\n"
     "constexpr auto kStatusMaxSize = 16 * 1024;\n"
     "constexpr auto kFrameMaxEpochs = 15;\n"
     "constexpr auto kFrameEpochHashSize = 32;\n"
     "\n"
     "// The first 8 bytes of the hashes of the epochs of a frame of size bytes\n"
     "// whose header starts at offset.\n"
     "template <typename Callback>\n"
     "void ForEachFrameEpoch(\n"
     "\t\tconst EncryptionBuffer &frame,\n"
     "\t\tsize_t size,\n"
     "\t\tsize_t offset,\n"
     "\t\tCallback &&callback) {\n"
     "\tif (offset > size || size - offset < 4) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tconst auto head = uint32(frame[offset])\n"
     "\t\t| (uint32(frame[offset + 1]) << 8)\n"
     "\t\t| (uint32(frame[offset + 2]) << 16)\n"
     "\t\t| (uint32(frame[offset + 3]) << 24);\n"
     "\tconst auto count = int(head & 0xFF);\n"
     "\tif ((head >> 8) != 0 || count > kFrameMaxEpochs) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tauto at = offset + 4;\n"
     "\tfor (auto i = 0; i != count; ++i, at += kFrameEpochHashSize) {\n"
     "\t\tif (size - at < size_t(kFrameEpochHashSize)) {\n"
     "\t\t\treturn;\n"
     "\t\t}\n"
     "\t\tauto prefix = EncryptDecrypt::EpochPrefix();\n"
     "\t\tstd::copy_n(frame.begin() + at, prefix.size(), prefix.begin());\n"
     "\t\tcallback(prefix);\n"
     "\t}\n"
     "}\n"
     "\n"
     "// The epochs of an encrypted frame as it comes to be decrypted: the size of\n"
     "// its unencrypted prefix in its last 4 bytes.\n"
     "template <typename Callback>\n"
     "void ForEachIncomingFrameEpoch(\n"
     "\t\tconst EncryptionBuffer &frame,\n"
     "\t\tCallback &&callback) {\n"
     "\tif (frame.size() < 4) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tconst auto tail = frame.size() - 4;\n"
     "\tconst auto prefix = size_t(frame[tail])\n"
     "\t\t| (size_t(frame[tail + 1]) << 8)\n"
     "\t\t| (size_t(frame[tail + 2]) << 16)\n"
     "\t\t| (size_t(frame[tail + 3]) << 24);\n"
     "\tForEachFrameEpoch(frame, tail, prefix, callback);\n"
     "}\n"
     "\n"
     "void AddEpoch(\n"
     "\t\tstd::vector<EncryptDecrypt::EpochPrefix> &list,\n"
     "\t\tconst EncryptDecrypt::EpochPrefix &prefix,\n"
     "\t\tint limit) {\n"
     "\tif (int(list.size()) < limit\n"
     "\t\t&& std::find(begin(list), end(list), prefix) == end(list)) {\n"
     "\t\tlist.push_back(prefix);\n"
     "\t}\n"
     "}\n"
     "\n"
     "[[nodiscard]] QString EpochPrefixHex(\n"
     "\t\tconst EncryptDecrypt::EpochPrefix &prefix) {\n"
     "\treturn QString::fromLatin1(QByteArray(\n"
     "\t\treinterpret_cast<const char*>(prefix.data()),\n"
     "\t\tint(prefix.size())).toHex());\n"
     "}\n"
     "\n"
     "// The first 8 bytes of SHA-256 of a block of sub-chain 0 in the form the\n"
     "// server stores it, as the client sent it: the server gives a block out with\n"
     "// its magic plus 1 (tde2e Blockchain.cpp 742-760).\n"
     "[[nodiscard]] QByteArray StoredBlockPrefix(const QByteArray &block) {\n"
     "\tif (block.size() < 4) {\n"
     "\t\treturn QByteArray();\n"
     "\t}\n"
     "\tauto local = block;\n"
     "\tauto magic = uint32();\n"
     "\tmemcpy(&magic, local.constData(), sizeof(magic));\n"
     "\t--magic;\n"
     "\tmemcpy(local.data(), &magic, sizeof(magic));\n"
     "\treturn QCryptographicHash::hash(\n"
     "\t\tlocal,\n"
     "\t\tQCryptographicHash::Sha256).left(8);\n"
     "}\n"),
    (TDE2E_API,
     "\t\tconst auto result = encrypt\n"
     "\t\t\t? tde2e_api::call_encrypt(\n"
     "\t\t\t\tlibId,\n"
     "\t\t\t\tchannelId,\n"
     "\t\t\t\tslice,\n"
     "\t\t\t\tsize_t(unencryptedPrefixSize))\n"
     "\t\t\t: tde2e_api::call_decrypt(libId, userId, channelId, slice);\n"
     "\t\tif (!result.is_ok()) {\n"
     "\t\t\treturn {};\n"
     "\t\t}\n"
     "\t\tconst auto &value = result.value();\n"
     "\t\tconst auto start = reinterpret_cast<const uint8_t*>(value.data());\n"
     "\t\tconst auto end = start + value.size();\n"
     "\t\treturn { start, end };\n"
     "\t};\n"
     "}\n",
     "\t\tconst auto result = encrypt\n"
     "\t\t\t? tde2e_api::call_encrypt(\n"
     "\t\t\t\tlibId,\n"
     "\t\t\t\tchannelId,\n"
     "\t\t\t\tslice,\n"
     "\t\t\t\tsize_t(unencryptedPrefixSize))\n"
     "\t\t\t: tde2e_api::call_decrypt(libId, userId, channelId, slice);\n"
     "\t\tif (!result.is_ok()) {\n"
     "\t\t\t// pluma: counted for the status report (task 094).\n"
     "\t\t\tif (encrypt) {\n"
     "\t\t\t\tthat->countEncrypted(nullptr, unencryptedPrefixSize);\n"
     "\t\t\t} else {\n"
     "\t\t\t\tthat->countDecrypted(\n"
     "\t\t\t\t\tuserId,\n"
     "\t\t\t\t\tdata,\n"
     "\t\t\t\t\tint(result.error().code),\n"
     "\t\t\t\t\tresult.error().message);\n"
     "\t\t\t}\n"
     "\t\t\treturn {};\n"
     "\t\t}\n"
     "\t\tconst auto &value = result.value();\n"
     "\t\tconst auto start = reinterpret_cast<const uint8_t*>(value.data());\n"
     "\t\tconst auto end = start + value.size();\n"
     "\t\tauto buffer = EncryptionBuffer{ start, end };\n"
     "\t\tif (encrypt) {\n"
     "\t\t\tthat->countEncrypted(&buffer, unencryptedPrefixSize);\n"
     "\t\t} else {\n"
     "\t\t\tthat->countDecrypted(userId, data, std::nullopt, std::string());\n"
     "\t\t}\n"
     "\t\treturn buffer;\n"
     "\t};\n"
     "}\n"
     "\n"
     "void EncryptDecrypt::countEncrypted(\n"
     "\t\tconst EncryptionBuffer *result,\n"
     "\t\tint32_t prefix) {\n"
     "\tconst auto lock = std::lock_guard(_framesMutex);\n"
     "\tif (!result) {\n"
     "\t\t++_frames.encryptFailed;\n"
     "\t\treturn;\n"
     "\t}\n"
     "\t++_frames.encrypted;\n"
     "\t_frames.sendEpochs.clear();\n"
     "\tForEachFrameEpoch(\n"
     "\t\t*result,\n"
     "\t\tresult->size(),\n"
     "\t\tsize_t(prefix),\n"
     "\t\t[&](const EpochPrefix &p) {\n"
     "\t\t\tAddEpoch(_frames.sendEpochs, p, kStatusMaxEpochs);\n"
     "\t\t});\n"
     "}\n"
     "\n"
     "void EncryptDecrypt::countDecrypted(\n"
     "\t\tint64_t userId,\n"
     "\t\tconst EncryptionBuffer &data,\n"
     "\t\tstd::optional<int> errorCode,\n"
     "\t\tconst std::string &errorMessage) {\n"
     "\tconst auto now = crl::now();\n"
     "\tconst auto lock = std::lock_guard(_framesMutex);\n"
     "\tauto &sender = _frames.senders[userId];\n"
     "\tif (!errorCode) {\n"
     "\t\t++sender.ok;\n"
     "\t\t_frames.lastOk[userId] = now;\n"
     "\t\t_health.failingSince = 0;\n"
     "\t\tForEachIncomingFrameEpoch(data, [&](const EpochPrefix &p) {\n"
     "\t\t\tAddEpoch(_frames.decryptEpochs, p, kStatusMaxEpochs);\n"
     "\t\t});\n"
     "\t\treturn;\n"
     "\t} else if (*errorCode\n"
     "\t\t== int(tde2e_api::ErrorCode::Decrypt_UnknownEpoch)) {\n"
     "\t\t++sender.unknownEpoch;\n"
     "\t\tForEachIncomingFrameEpoch(data, [&](const EpochPrefix &p) {\n"
     "\t\t\tAddEpoch(_frames.unknownEpochs, p, kStatusMaxUnknownEpochs);\n"
     "\t\t});\n"
     "\t} else if (errorMessage == \"Message is too old\") {\n"
     "\t\t++sender.tooOld;\n"
     "\t\treturn;\n"
     "\t} else if (errorMessage == \"Message is already processed\") {\n"
     "\t\t++sender.duplicate;\n"
     "\t\treturn;\n"
     "\t} else {\n"
     "\t\t++sender.failed;\n"
     "\t}\n"
     "\tif (!_health.failingSince) {\n"
     "\t\t_health.failingSince = now;\n"
     "\t}\n"
     "\t_health.lastFailure = now;\n"
     "}\n"
     "\n"
     "auto EncryptDecrypt::takeFrames() -> Frames {\n"
     "\tconst auto lock = std::lock_guard(_framesMutex);\n"
     "\t++_frames.seq;\n"
     "\tauto result = _frames;\n"
     "\t_frames.senders.clear();\n"
     "\t_frames.decryptEpochs.clear();\n"
     "\t_frames.unknownEpochs.clear();\n"
     "\t_frames.encrypted = 0;\n"
     "\t_frames.encryptFailed = 0;\n"
     "\treturn result;\n"
     "}\n"
     "\n"
     "auto EncryptDecrypt::health() const -> Health {\n"
     "\tconst auto lock = std::lock_guard(_framesMutex);\n"
     "\treturn _health;\n"
     "}\n"
     "\n"
     "void EncryptDecrypt::reset() {\n"
     "\tconst auto lock = std::lock_guard(_framesMutex);\n"
     "\t_frames = Frames();\n"
     "\t_health = Health();\n"
     "}\n"),
    # The block of sub-chain 0 applied last, and the index the server named
    # after its last block (task 094).
    (TDE2E_API,
     "\t\tconst auto result = tde2e_api::call_apply_block(\n"
     "\t\t\tlibId(),\n"
     "\t\t\tSlice(last.data));\n"
     "\t\tif (!result.is_ok()) {\n"
     "\t\t\tLOG_AND_FAIL(result.error(), CallFailure::Unknown);\n"
     "\t\t} else {\n"
     "\t\t\t_participantsSet = ParseParticipantsSet(result.value());\n"
     "\t\t}\n",
     "\t\tconst auto result = tde2e_api::call_apply_block(\n"
     "\t\t\tlibId(),\n"
     "\t\t\tSlice(last.data));\n"
     "\t\tif (!result.is_ok()) {\n"
     "\t\t\tLOG_AND_FAIL(result.error(), CallFailure::Unknown);\n"
     "\t\t} else {\n"
     "\t\t\t_appliedBlock0 = StoredBlockPrefix(last.data); // pluma: task 094\n"
     "\t\t\t_participantsSet = ParseParticipantsSet(result.value());\n"
     "\t\t}\n"),
    (TDE2E_API,
     "\tsetId({ uint64(id.value()) });\n",
     "\tsetId({ uint64(id.value()) });\n"
     "\t_appliedBlock0 = StoredBlockPrefix(last.data); // pluma: task 094\n"),
    (TDE2E_API,
     "\tExpects(subchain >= 0 && subchain < kSubChainsCount);\n"
     "\n"
     "\tif (!subchain && !blocks.empty() && indexAfterLast > _lastBlock0Height) {\n",
     "\tExpects(subchain >= 0 && subchain < kSubChainsCount);\n"
     "\n"
     "\tif (!subchain) {\n"
     "\t\t_serverNext0 = std::max(_serverNext0, indexAfterLast); // pluma: task 094\n"
     "\t}\n"
     "\tif (!subchain && !blocks.empty() && indexAfterLast > _lastBlock0Height) {\n"),
    (TDE2E_API,
     "rpl::producer<ParticipantsSet> Call::participantsSetValue() const {\n"
     "\treturn _participantsSet.value();\n"
     "}\n",
     "rpl::producer<ParticipantsSet> Call::participantsSetValue() const {\n"
     "\treturn _participantsSet.value();\n"
     "}\n"
     "\n"
     "Call::Status Call::status() const {\n"
     "\tauto result = Status();\n"
     "\tif (_id) {\n"
     "\t\tfor (auto i = 0; i != kSubChainsCount; ++i) {\n"
     "\t\t\tresult.offsets[i] = _subchains[i].height;\n"
     "\t\t}\n"
     "\t}\n"
     "\tif (_failure) {\n"
     "\t\tresult.error = _failureCode\n"
     "\t\t\t? _failureCode\n"
     "\t\t\t: int(tde2e_api::ErrorCode::UnknownError);\n"
     "\t\treturn result;\n"
     "\t} else if (!_id || _appliedBlock0.isEmpty()) {\n"
     "\t\treturn result;\n"
     "\t}\n"
     "\tconst auto height = tde2e_api::call_get_height(libId());\n"
     "\tif (height.is_ok()) {\n"
     "\t\tresult.height = height.value();\n"
     "\t\tresult.lastBlock = _appliedBlock0;\n"
     "\t}\n"
     "\treturn result;\n"
     "}\n"
     "\n"
     "crl::time Call::laggingSince(crl::time now) {\n"
     "\tauto height = std::optional<int>();\n"
     "\tif (!failed() && _id) {\n"
     "\t\tconst auto result = tde2e_api::call_get_height(libId());\n"
     "\t\tif (result.is_ok()) {\n"
     "\t\t\theight = result.value();\n"
     "\t\t}\n"
     "\t}\n"
     "\tif (!height || _serverNext0 <= *height + 1) {\n"
     "\t\t_laggingSince = 0;\n"
     "\t} else if (!_laggingSince || _laggingHeight != *height) {\n"
     "\t\t_laggingSince = now;\n"
     "\t\t_laggingHeight = *height;\n"
     "\t}\n"
     "\treturn _laggingSince;\n"
     "}\n"
     "\n"
     "QByteArray StatusReport(\n"
     "\t\tconst Call::Status &status,\n"
     "\t\tEncryptDecrypt &frames) {\n"
     "\tconst auto taken = frames.takeFrames();\n"
     "\tconst auto now = crl::now();\n"
     "\tconst auto epochs = [](\n"
     "\t\t\tconst std::vector<EncryptDecrypt::EpochPrefix> &list) {\n"
     "\t\tauto result = QJsonArray();\n"
     "\t\tfor (const auto &prefix : list) {\n"
     "\t\t\tresult.push_back(EpochPrefixHex(prefix));\n"
     "\t\t}\n"
     "\t\treturn result;\n"
     "\t};\n"
     "\tstruct Sender {\n"
     "\t\tint64 user = 0;\n"
     "\t\tEncryptDecrypt::SenderFrames frames;\n"
     "\t\tint64 lastOkMs = -1;\n"
     "\t};\n"
     "\tauto senders = std::vector<Sender>();\n"
     "\tsenders.reserve(taken.senders.size());\n"
     "\tfor (const auto &[user, counted] : taken.senders) {\n"
     "\t\tconst auto i = taken.lastOk.find(user);\n"
     "\t\tsenders.push_back({\n"
     "\t\t\t.user = user,\n"
     "\t\t\t.frames = counted,\n"
     "\t\t\t.lastOkMs = (i != end(taken.lastOk)) ? (now - i->second) : -1,\n"
     "\t\t});\n"
     "\t}\n"
     "\t// Over the limits, the senders decrypted longest ago are left out; the\n"
     "\t// rest stay in the order of their ids.\n"
     "\tconst auto leaveOutOldest = [&] {\n"
     "\t\tsenders.erase(std::max_element(\n"
     "\t\t\tbegin(senders),\n"
     "\t\t\tend(senders),\n"
     "\t\t\t[](const Sender &a, const Sender &b) {\n"
     "\t\t\t\treturn a.lastOkMs < b.lastOkMs;\n"
     "\t\t\t}));\n"
     "\t};\n"
     "\twhile (int(senders.size()) > kStatusMaxSenders) {\n"
     "\t\tleaveOutOldest();\n"
     "\t}\n"
     "\tconst auto serialize = [&] {\n"
     "\t\tauto list = QJsonArray();\n"
     "\t\tfor (const auto &sender : senders) {\n"
     "\t\t\tlist.push_back(QJsonObject{\n"
     "\t\t\t\t{ u\"user\"_q, qint64(sender.user) },\n"
     "\t\t\t\t{ u\"ok\"_q, qint64(sender.frames.ok) },\n"
     "\t\t\t\t{ u\"unknownEpoch\"_q, qint64(sender.frames.unknownEpoch) },\n"
     "\t\t\t\t{ u\"tooOld\"_q, qint64(sender.frames.tooOld) },\n"
     "\t\t\t\t{ u\"duplicate\"_q, qint64(sender.frames.duplicate) },\n"
     "\t\t\t\t{ u\"failed\"_q, qint64(sender.frames.failed) },\n"
     "\t\t\t\t{ u\"lastOkMs\"_q, qint64(sender.lastOkMs) },\n"
     "\t\t\t});\n"
     "\t\t}\n"
     "\t\treturn QJsonDocument(QJsonObject{\n"
     "\t\t\t{ u\"colibriClass\"_q, u\"PlumaE2EStatus\"_q },\n"
     "\t\t\t{ u\"v\"_q, kStatusReportVersion },\n"
     "\t\t\t{ u\"seq\"_q, qint64(taken.seq) },\n"
     "\t\t\t{ u\"height\"_q, status.height },\n"
     "\t\t\t{ u\"lastBlock\"_q, QString::fromLatin1(status.lastBlock.toHex()) },\n"
     "\t\t\t{ u\"offset0\"_q, status.offsets[0] },\n"
     "\t\t\t{ u\"offset1\"_q, status.offsets[1] },\n"
     "\t\t\t{ u\"error\"_q, status.error },\n"
     "\t\t\t{ u\"sendEpochs\"_q, epochs(taken.sendEpochs) },\n"
     "\t\t\t{ u\"decryptEpochs\"_q, epochs(taken.decryptEpochs) },\n"
     "\t\t\t{ u\"unknownEpochs\"_q, epochs(taken.unknownEpochs) },\n"
     "\t\t\t{ u\"encrypted\"_q, qint64(taken.encrypted) },\n"
     "\t\t\t{ u\"encryptFailed\"_q, qint64(taken.encryptFailed) },\n"
     "\t\t\t{ u\"senders\"_q, list },\n"
     "\t\t}).toJson(QJsonDocument::Compact);\n"
     "\t};\n"
     "\tauto result = serialize();\n"
     "\twhile (result.size() > kStatusMaxSize && !senders.empty()) {\n"
     "\t\tleaveOutOldest();\n"
     "\t\tresult = serialize();\n"
     "\t}\n"
     "\treturn result;\n"
     "}\n"),
    # tgcalls sends the report over its data channel to the SFU, by either of
    # its engines of group calls (calls_group_engine.cpp): the one on WebRTC's
    # PeerConnection, or the older one with tdesktop_voip_legacy_calls of the
    # app config.
    (TGCALLS_GROUP_INTERFACE,
     "    virtual void internal_addCustomNetworkEvent(bool isRemoteConnected) = 0;\n",
     "    virtual void internal_addCustomNetworkEvent(bool isRemoteConnected) = 0;\n"
     "\n"
     "    // pluma: a status report of the call's end-to-end key to the SFU over\n"
     "    // the data channel, made only while it is open (task 094).\n"
     "    virtual void sendE2EStatus(std::function<std::string()> makeReport) = 0;\n"),
    (TGCALLS_GROUP_REFERENCE_H,
     "    void internal_addCustomNetworkEvent(bool isRemoteConnected) override;\n",
     "    void internal_addCustomNetworkEvent(bool isRemoteConnected) override;\n"
     "    void sendE2EStatus(std::function<std::string()> makeReport) override; // pluma: task 094\n"),
    (TGCALLS_GROUP_REFERENCE,
     "    void internal_addCustomNetworkEvent(bool) {}\n",
     "    void internal_addCustomNetworkEvent(bool) {}\n"
     "\n"
     "    // pluma: the status report of the end-to-end key (task 094, ADR 0060\n"
     "    // §5). It is made only while the data channel is open: the frames it\n"
     "    // counts stay for the next one otherwise.\n"
     "    void sendE2EStatus(std::function<std::string()> const &makeReport) {\n"
     "        if (!_dataChannel || !_isDataChannelOpen) {\n"
     "            return;\n"
     "        }\n"
     "        const auto report = makeReport();\n"
     "        if (report.empty()) {\n"
     "            return;\n"
     "        }\n"
     "        _dataChannel->Send(webrtc::DataBuffer(webrtc::CopyOnWriteBuffer(std::span<const uint8_t>("
     "reinterpret_cast<const uint8_t *>(report.data()), report.size())), false));\n"
     "    }\n"),
    (TGCALLS_GROUP_REFERENCE,
     "void GroupInstanceReferenceImpl::internal_addCustomNetworkEvent(bool) {}\n",
     "void GroupInstanceReferenceImpl::internal_addCustomNetworkEvent(bool) {}\n"
     "\n"
     "void GroupInstanceReferenceImpl::sendE2EStatus(std::function<std::string()> makeReport) {\n"
     "    _internal->perform([makeReport = std::move(makeReport)](GroupInstanceReferenceInternal *unwrapped) {\n"
     "        unwrapped->sendE2EStatus(makeReport);\n"
     "    });\n"
     "}\n"),
    (TGCALLS_GROUP_H,
     "    void internal_addCustomNetworkEvent(bool isRemoteConnected);\n"
     "\n"
     "private:\n",
     "    void internal_addCustomNetworkEvent(bool isRemoteConnected);\n"
     "\n"
     "    // pluma: a status report of the call's end-to-end key to the SFU over\n"
     "    // the data channel, made only while it is open (task 094).\n"
     "    void sendE2EStatus(std::function<std::string()> makeReport);\n"
     "\n"
     "private:\n"),
    (TGCALLS_GROUP,
     "    void maybeUpdateRemoteVideoConstraints() {\n"
     "        if (!_isDataChannelOpen) {\n",
     "    // pluma: the status report of the end-to-end key (task 094, ADR 0060\n"
     "    // §5). It is made only while the data channel is open: the frames it\n"
     "    // counts stay for the next one otherwise.\n"
     "    void sendE2EStatus(std::function<std::string()> const &makeReport) {\n"
     "        if (!_isDataChannelOpen) {\n"
     "            return;\n"
     "        }\n"
     "        auto report = makeReport();\n"
     "        if (report.empty()) {\n"
     "            return;\n"
     "        }\n"
     "        _networkManager->perform([report = std::move(report)](GroupNetworkManager *networkManager) {\n"
     "            networkManager->sendDataChannelMessage(report);\n"
     "        });\n"
     "    }\n"
     "\n"
     "    void maybeUpdateRemoteVideoConstraints() {\n"
     "        if (!_isDataChannelOpen) {\n"),
    (TGCALLS_GROUP,
     "void GroupInstanceCustomImpl::internal_addCustomNetworkEvent(bool isRemoteConnected) {\n"
     "    _internal->perform([isRemoteConnected](GroupInstanceCustomInternal *internal) {\n"
     "        internal->internal_addCustomNetworkEvent(isRemoteConnected);\n"
     "    });\n"
     "}\n",
     "void GroupInstanceCustomImpl::internal_addCustomNetworkEvent(bool isRemoteConnected) {\n"
     "    _internal->perform([isRemoteConnected](GroupInstanceCustomInternal *internal) {\n"
     "        internal->internal_addCustomNetworkEvent(isRemoteConnected);\n"
     "    });\n"
     "}\n"
     "\n"
     "void GroupInstanceCustomImpl::sendE2EStatus(std::function<std::string()> makeReport) {\n"
     "    _internal->perform([makeReport = std::move(makeReport)](GroupInstanceCustomInternal *internal) {\n"
     "        internal->sendE2EStatus(makeReport);\n"
     "    });\n"
     "}\n"),
)

# Blocks removed whole: (file, head, tail, what takes their place, texts the
# block must hold).
GROUP_CALLS_E2E_SPANS = (
    # The stream URL and key in the settings of a call (shown for an RTMP
    # stream alone).
    (GROUP_CALL_SETTINGS,
     "\tif (rtmp && !call->rtmpInfo().url.isEmpty()) {\n",
     "\t\tstate->data.fire(call->rtmpInfo());\n"
     "\n"
     "\t\taddDivider();\n"
     "\t\tUi::AddSkip(layout);\n"
     "\t}\n",
     "\t// pluma: no stream URL and key: no RTMP (task 094).\n",
     ("MTPphone_GetGroupCallStreamRtmpUrl(", "StartRtmpProcess::FillRtmpRows(")),
)


def group_calls_e2e_strings():
    return "".join(f'"{key}" = "{value}";\n' for key, value in GROUP_CALLS_E2E_STRINGS.items())


def group_calls_e2e(tree):
    for rel, old, new in GROUP_CALLS_E2E_EDITS:
        tree.replace(rel, old, new)
    for rel, head, tail, block, had in GROUP_CALLS_E2E_SPANS:
        tree.replace_block(rel, head, tail, block, must_contain=had)
    tree.replace(LANG, GROUP_CALLS_E2E_STRINGS_AFTER, GROUP_CALLS_E2E_STRINGS_AFTER + group_calls_e2e_strings())


# What the edits leave, each exactly so many times: another place that checks
# conference() or joins, creates or streams a call stops the patch until it is
# read.
GROUP_CALLS_E2E_GUARDS = (
    (GROUP_CALL_ENGINE, "make_unique<tgcalls::GroupInstance", 2),
    (GROUP_CALL, "conference()", 10),
    (GROUP_CALL, "e2e()", 5),
    (GROUP_CALL, "initConferenceE2E();", 5),
    (GROUP_CALL, "removeConferenceParticipants(", 3),
    # A rejoin with a new key goes by the rules (scheduleE2ERejoin); the
    # rejoins left are those of the transport and of membership.
    (GROUP_CALL, "scheduleE2ERejoin(", 7),
    (GROUP_CALL, "startRejoin();", 7),
    # The report goes over the main connection alone.
    (GROUP_CALL, "sendE2EStatus(", 3),
    (GROUP_CALL, "_instance->sendE2EStatus(", 1),
    (GROUP_CALL, "setInstanceMode(InstanceMode::Stream)", 1),
    (GROUP_CALL, "JoinBroadcastStream{", 0),
    (GROUP_CALL, 'value("stream")', 0),
    (GROUP_CALL_MEMBERS, "conference()", 2),
    (DATA_GROUP_CALL, "session().data().registerGroupCall(this);", 1),
    (TDE2E_API, "tde2e_api::call_encrypt(", 1),
    (TDE2E_API, "tde2e_api::call_decrypt(", 1),
    (TGCALLS_GROUP, "sendDataChannelMessage(", 2),
)
# The same in every source: {text: {file: count}}, every other file none.
GROUP_CALLS_E2E_SOURCES = {
    "MTPphone_JoinGroupCall(": {GROUP_CALL: 1},
    "MTPphone_CreateGroupCall(": {GROUP_CALL: 1},
    "MTPphone_GetGroupCallJoinAs(": {CHOOSE_JOIN_AS: 1},
    "f_rtmp_stream": {},
    "showStartWithRtmp": {},
    "StartRtmpProcess": {GROUP_CALL_RTMP + "cpp": 10, GROUP_CALL_RTMP + "h": 3},
    "MTPphone_GetGroupCallStreamRtmpUrl(": {GROUP_CALL_RTMP + "cpp": 1},
    "GroupCallOrigin::VideoStream": {GROUP_CALL: 1, DATA_GROUP_CALL: 2},
    "StartLive": {},
    # No recording but in the menu's entry that never shows.
    "toggleRecording(": {GROUP_CALL: 1, GROUP_CALL_H: 1, GROUP_CALL_MENU: 1},
    "Box(StartGroupCallRecordingBox": {GROUP_CALL_MENU: 1},
}


def verify_group_calls_e2e(tree):
    entries = [(m["key"], m["value"]) for m in lang_entries(tree.read(LANG))]
    for key, value in GROUP_CALLS_E2E_STRINGS.items():
        if entries.count((key, value)) != 1 or [k for k, _ in entries].count(key) != 1:
            raise PatchError(f"{LANG}: {key} is not the text of end-to-end group calls (task 094)")
    for rel, old, new in GROUP_CALLS_E2E_EDITS:
        text = tree.read(rel)
        # An edit that removes the text leaves nothing to find but its absence.
        if (new and text.count(new) != 1) or old in (text.replace(new, "") if new else text):
            raise PatchError(f"{rel}: the edit of end-to-end group calls (task 094) is not there")
    for rel, head, _, block, had in GROUP_CALLS_E2E_SPANS:
        text = tree.read(rel)
        if head in text or text.count(block) != 1 or any(s in text for s in had):
            raise PatchError(f"{rel}: the block removed for end-to-end group calls (task 094) is still there")
    for rel, s, count in GROUP_CALLS_E2E_GUARDS:
        found = tree.read(rel).count(s)
        if found != count:
            raise PatchError(f"{rel}: {found} occurrences of {s!r}, expected {count}; "
                             "another place decides what end-to-end group calls (task 094) should")
    for rel in tree.sources():
        text = tree.scan(rel)
        for s, allowed in GROUP_CALLS_E2E_SOURCES.items():
            if text.count(s) != allowed.get(rel, 0):
                raise PatchError(f"{rel}: {text.count(s)} occurrences of {s!r}, expected {allowed.get(rel, 0)}; "
                                 "another way into a group call that is not end-to-end (task 094)")
    if "calls_group_rtmp" in tree.read(CMAKE_APP):
        raise PatchError(f"{CMAKE_APP}: still builds the RTMP stream of a group call (task 094)")
    api = tree.read(TDE2E_API)
    report = api[api.find("QByteArray StatusReport("):]
    keys = set(re.findall(r'u"(\w+)"_q', report[:report.find("\n}\n")])) - {"PlumaE2EStatus"}
    if keys != set(E2E_STATUS_FIELDS) | set(E2E_STATUS_SENDER_FIELDS):
        raise PatchError(f"{TDE2E_API}: the status report holds {', '.join(sorted(keys))}, "
                         "not the fields of E2E_STATUS_FIELDS (task 094)")
    for rel, values in ((TDE2E_API, E2E_STATUS_LIMITS), (GROUP_CALL, E2E_REJOIN_RULES)):
        text = tree.read(rel)
        for name, value in values.items():
            found = re.findall(rf"^constexpr [\w:]+ {re.escape(name)} = (.*);$", text, re.M)
            if found != [value]:
                raise PatchError(f"{rel}: {name} is {', '.join(found) or 'missing'}, not {value} "
                                 "of ADR 0060 §5 (task 094)")


def group_calls_e2e_edited():
    """The files group_calls_e2e() edits."""
    return tuple(sorted({rel for rel, _, _ in GROUP_CALLS_E2E_EDITS}
                        | {rel for rel, _, _, _, _ in GROUP_CALLS_E2E_SPANS} | {LANG}))


# The colours of calls (task 094 of the server repository; the owner's
# decision of 2026-11-12, variant A "sage"). Telegram's iOS app draws its
# call screen in three gradients of four points, by the state of the call
# (CallBackgroundLayer.swift 108-124, PrivateCallScreen.swift 799-812 of the
# pinned iOS): connecting 568FD6/626ED5/A667D5/7664DA, connected
# ACBD65/459F8D/53A4D1/3E917A, weak signal C0508D/F09536/CE5081/FC7C4C.
# Pluma's, the same points in the same order: connecting #3a4a3c #4f6e52
# #2c3a2d #5b7a5e, connected #5b7a5e #6f8f72 #4f6e52 #7fa082, weak signal
# #8a5a44 #a86b4c #7a4e3b #b97a55. Telegram Desktop has no such gradients:
# its one-to-one call fills the background with callBgOpaque, or with the
# peer's colours of their profile (calls_panel_background.cpp 62-95), and its
# group call draws in the call palette of lib_ui's colors.palette, the same
# in every theme the theme does not override. So:
# - the one-to-one call takes the gradients of the iOS app, in Pluma's
#   colours, where it filled callBgOpaque (new keys callBgConnecting1-4,
#   callBgConnected1-4, callBgWeak1-4; PanelBackground::setState from the
#   call's state and signal bars, as iOS chooses it); the peer's own colours
#   stay upstream's;
# - the call palette takes Pluma's colours by meaning: the backgrounds of the
#   one-to-one and group calls, their lists and menus the dark sage of the
#   connecting gradient and of the palette of task 017 (#2c3a2d, #36473a,
#   #3a4a3c, #4f6e52); Telegram's blue and purple (muted, the members'
#   status) the connecting gradient or the sage accent of the dark themes
#   (#9dbb9f); green (speaking, live) the connected gradient and the light
#   sage #b2ceb4; red and pink (muted by an admin, a raised hand, the bar
#   of a scheduled call) the weak signal's;
# - the answer and hang-up buttons and leaving a call keep the green and
#   red every call app has, the ones of Classic in every theme (Telegram's
#   Night and the night base answer in blue);
# - Telegram's greys with a blue cast (the status of a one-to-one call, the
#   members who have not joined, the icons of inactive members, which the
#   call's menus also take for their disabled items, shortcuts and submenu
#   arrows: groupCallMenu in calls.style) the greys of Tinted, which lean to
#   sage: windowSubTextFgOver, windowSubTextFg and dialogsTextFg of
#   brand/palette-night.txt (task 118);
# - the volume of a member, red to blue in the code (calls_volume_item.cpp
#   262-267), the weak signal's to the accent.
# Every theme the app carries takes them: Classic (colors.palette), Tinted
# (night.tdesktop-theme) and Telegram's themes and bases (TELEGRAM_THEMES),
# which leave the new keys to Classic. verify_call_colors() stops a call
# palette with any other colour (but white and a grey without a blue cast)
# and any of Telegram's call colours in the sources of calls.
# As (key, Telegram's value in Classic or None for a new key, Pluma's value).
CALL_COLORS = (
    ("callBg", "#26282cf2", "#2c3a2df2"),
    ("callBgOpaque", "#1b1f23", "#2c3a2d"),
    ("callBgButton", "#1b1f237f", "#2c3a2d7f"),
    ("callStatusFg", "#aaabac", "#a6aea6"),
    ("callAnswerBg", "#66c95b", "#66c95b"),
    ("callAnswerRipple", "#52b149", "#52b149"),
    ("callAnswerBgOuter", "#50eb4126", "#50eb4126"),
    ("callHangupBg", "#d75a5a", "#d75a5a"),
    ("callHangupRipple", "#c04646", "#c04646"),
    ("groupCallBg", "#1a2026", "#2c3a2d"),
    ("groupCallActiveFg", "#4db8ff", "#9dbb9f"),
    ("groupCallMembersBg", "#2c333d", "#36473a"),
    ("groupCallMembersBgOver", "#323a45", "#3a4a3c"),
    ("groupCallMembersBgRipple", "#39424f", "#4f6e52"),
    ("groupCallMemberActiveIcon", "#8deb90", "#b2ceb4"),
    ("groupCallMemberActiveStatus", "#8deb90", "#b2ceb4"),
    ("groupCallMemberInactiveIcon", "#84888f", "#8c978c"),
    ("groupCallMemberInactiveStatus", "#61c0ff", "#9dbb9f"),
    ("groupCallMemberNotJoinedStatus", "#91979e", "#9aa29a"),
    ("groupCallMemberMutedIcon", "#ed7372", "#b97a55"),
    ("groupCallLive1", "#0dcc39", "#6f8f72"),
    ("groupCallLive2", "#0bb6bd", "#7fa082"),
    ("groupCallMuted1", "#0992ef", "#4f6e52"),
    ("groupCallMuted2", "#16ccfb", "#5b7a5e"),
    ("groupCallForceMutedBar1", "#c65493", "#8a5a44"),
    ("groupCallForceMutedBar2", "#7a6af1", "#5b7a5e"),
    ("groupCallForceMutedBar3", "#5f95e8", "#4f6e52"),
    ("groupCallForceMuted1", "#4f9cff", "#4f6e52"),
    ("groupCallForceMuted2", "#9b52e9", "#5b7a5e"),
    ("groupCallForceMuted3", "#eb5353", "#a86b4c"),
    ("groupCallMenuBg", "#292d33", "#36473a"),
    ("groupCallMenuBgOver", "#343940", "#3a4a3c"),
    ("groupCallMenuBgRipple", "#3a4047", "#4f6e52"),
    ("groupCallLeaveBg", "#f75c5c7f", "#f75c5c7f"),
    ("groupCallLeaveBgRipple", "#f75c5c9e", "#f75c5c9e"),
    ("callBgConnecting1", None, "#3a4a3c"),
    ("callBgConnecting2", None, "#4f6e52"),
    ("callBgConnecting3", None, "#2c3a2d"),
    ("callBgConnecting4", None, "#5b7a5e"),
    ("callBgConnected1", None, "#5b7a5e"),
    ("callBgConnected2", None, "#6f8f72"),
    ("callBgConnected3", None, "#4f6e52"),
    ("callBgConnected4", None, "#7fa082"),
    ("callBgWeak1", None, "#8a5a44"),
    ("callBgWeak2", None, "#a86b4c"),
    ("callBgWeak3", None, "#7a4e3b"),
    ("callBgWeak4", None, "#b97a55"),
)
# The keys of colors.palette that draw calls: the one-to-one call and the
# group call, their top bars and buttons. Not the arrows of the list of calls
# (callArrow*) or the bar of a call in the main window (callBar*), which
# follow the theme's accent.
CALL_KEYS = re.compile(r"(?:call|groupCall)\w+")
CALL_KEYS_OUTSIDE = re.compile(r"callArrow\w*|callBar\w*")
# Telegram's colours of calls, which no source of calls may hold: the
# gradients of its iOS app, the volume colours of tdesktop and the colours
# CALL_COLORS replaces.
TELEGRAM_CALL_COLORS = ("568fd6", "626ed5", "a667d5", "7664da", "acbd65", "459f8d", "53a4d1", "3e917a",
                        "c0508d", "f09536", "ce5081", "fc7c4c", "f66464", "d0b738", "24cd80", "3bbcec")
PANEL_BACKGROUND = SOURCES + "/calls/calls_panel_background.cpp"
PANEL_BACKGROUND_H = SOURCES + "/calls/calls_panel_background.h"
CALLS_PANEL = SOURCES + "/calls/calls_panel.cpp"
VOLUME_ITEM = SOURCES + "/calls/group/calls_volume_item.cpp"

CALL_COLORS_EDITS = (
    (PANEL_BACKGROUND_H,
     "\t[[nodiscard]] QColor cardOverlay() const;\n"
     "\n"
     "private:\n",
     "\t[[nodiscard]] QColor cardOverlay() const;\n"
     "\n"
     "\t// pluma: the state of the call the background shows when the peer has\n"
     "\t// no colours of their own, as Telegram's iOS app shows it (task 094).\n"
     "\tenum class State {\n"
     "\t\tConnecting,\n"
     "\t\tConnected,\n"
     "\t\tWeakSignal,\n"
     "\t};\n"
     "\tvoid setState(State state);\n"
     "\n"
     "private:\n"),
    (PANEL_BACKGROUND_H,
     "\tstd::optional<Data::ColorProfileSet> _colors;\n",
     "\tstd::optional<Data::ColorProfileSet> _colors;\n"
     "\tState _state = State::Connecting; // pluma: task 094\n"),
    (PANEL_BACKGROUND,
     "constexpr auto kDarkOverlayOpacity = 0.14;\n"
     "constexpr auto kDarkenAboveLightness = 0.3;\n"
     "\n"
     "} // namespace\n",
     "constexpr auto kDarkOverlayOpacity = 0.14;\n"
     "constexpr auto kDarkenAboveLightness = 0.3;\n"
     "\n"
     "// pluma: the gradient of each state of the call, in Pluma's colours of\n"
     "// calls (task 094): Telegram's iOS app draws its call screen in three such\n"
     "// gradients, while connecting, connected and on a weak signal\n"
     "// (CallBackgroundLayer.swift 108-124), where Telegram Desktop fills one\n"
     "// colour. The last colour is the middle of the gradient (updateBrush).\n"
     "[[nodiscard]] std::vector<QColor> StateColors(PanelBackground::State state) {\n"
     "\tswitch (state) {\n"
     "\tcase PanelBackground::State::Connected: return {\n"
     "\t\tst::callBgConnected1->c,\n"
     "\t\tst::callBgConnected2->c,\n"
     "\t\tst::callBgConnected3->c,\n"
     "\t\tst::callBgConnected4->c,\n"
     "\t};\n"
     "\tcase PanelBackground::State::WeakSignal: return {\n"
     "\t\tst::callBgWeak1->c,\n"
     "\t\tst::callBgWeak2->c,\n"
     "\t\tst::callBgWeak3->c,\n"
     "\t\tst::callBgWeak4->c,\n"
     "\t};\n"
     "\tcase PanelBackground::State::Connecting: break;\n"
     "\t}\n"
     "\treturn {\n"
     "\t\tst::callBgConnecting1->c,\n"
     "\t\tst::callBgConnecting2->c,\n"
     "\t\tst::callBgConnecting3->c,\n"
     "\t\tst::callBgConnecting4->c,\n"
     "\t};\n"
     "}\n"
     "\n"
     "} // namespace\n"),
    (PANEL_BACKGROUND,
     "\tupdateColors();\n"
     "\tupdateEmojiId();\n"
     "\n"
     "\t_peer->session().changes().peerFlagsValue(\n",
     "\tupdateColors();\n"
     "\tupdateEmojiId();\n"
     "\n"
     "\t// pluma: the gradient of the call's state is made of the palette, which\n"
     "\t// upstream's fill of callBgOpaque read on each paint (task 094).\n"
     "\tstyle::PaletteChanged(\n"
     "\t) | rpl::on_next([=] {\n"
     "\t\t_brushSize = QSize();\n"
     "\t\tif (_updateCallback) {\n"
     "\t\t\t_updateCallback();\n"
     "\t\t}\n"
     "\t}, _lifetime);\n"
     "\n"
     "\t_peer->session().changes().peerFlagsValue(\n"),
    (PANEL_BACKGROUND,
     "\tif (!_colors || _colors->bg.empty()) {\n"
     "\t\tfor (const auto &rect : region) {\n"
     "\t\t\tp.fillRect(rect, st::callBgOpaque);\n"
     "\t\t}\n"
     "\t\treturn;\n"
     "\t}\n"
     "\n"
     "\tconst auto &colors = _colors->bg;\n"
     "\tif (colors.size() == 1) {\n",
     "\t// pluma: without colours of the peer's own, the gradient of the call's\n"
     "\t// state (task 094).\n"
     "\tconst auto own = _colors && !_colors->bg.empty();\n"
     "\tconst auto colors = own ? _colors->bg : StateColors(_state);\n"
     "\tif (colors.size() == 1) {\n"),
    (PANEL_BACKGROUND,
     "\t\tfor (const auto &rect : region) {\n"
     "\t\t\tp.fillRect(rect, _brush);\n"
     "\t\t}\n"
     "\t}\n"
     "\n"
     "\tconst auto emojiId = _currentEmojiId;\n",
     "\t\tfor (const auto &rect : region) {\n"
     "\t\t\tp.fillRect(rect, _brush);\n"
     "\t\t}\n"
     "\t}\n"
     "\tif (!own) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\n"
     "\tconst auto emojiId = _currentEmojiId;\n"),
    (PANEL_BACKGROUND,
     "rpl::lifetime &PanelBackground::lifetime() {\n"
     "\treturn _lifetime;\n"
     "}\n",
     "void PanelBackground::setState(State state) {\n"
     "\tif (_state == state) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\t_state = state;\n"
     "\t_brushSize = QSize();\n"
     "\tif (_updateCallback) {\n"
     "\t\t_updateCallback();\n"
     "\t}\n"
     "}\n"
     "\n"
     "rpl::lifetime &PanelBackground::lifetime() {\n"
     "\treturn _lifetime;\n"
     "}\n"),
    (CALLS_PANEL,
     "\t_background = std::make_unique<PanelBackground>(\n"
     "\t\t_user,\n"
     "\t\t[=] {\n"
     "\t\t\tupdateTextColors();\n"
     "\t\t\twidget()->update();\n"
     "\t\t});\n",
     "\t_background = std::make_unique<PanelBackground>(\n"
     "\t\t_user,\n"
     "\t\t[=] {\n"
     "\t\t\tupdateTextColors();\n"
     "\t\t\twidget()->update();\n"
     "\t\t});\n"
     "\n"
     "\t// pluma: the background shows the state of the call as Telegram's iOS\n"
     "\t// app does (PrivateCallScreen.swift 799-812): connecting until the call\n"
     "\t// is established and after it ends, then connected, or a weak signal\n"
     "\t// with no bar of it, which iOS takes as a quality of 0.2 or less of 4\n"
     "\t// bars (CallControllerNodeV2.swift 484) (task 094).\n"
     "\trpl::combine(\n"
     "\t\t_call->stateValue(),\n"
     "\t\t_call->signalBarCountValue()\n"
     "\t) | rpl::on_next([=](State state, int bars) {\n"
     "\t\tusing BackgroundState = PanelBackground::State;\n"
     "\t\t_background->setState((state != State::Established)\n"
     "\t\t\t? BackgroundState::Connecting\n"
     "\t\t\t: (bars == 0)\n"
     "\t\t\t? BackgroundState::WeakSignal\n"
     "\t\t\t: BackgroundState::Connected);\n"
     "\t}, _callLifetime);\n"),
    (VOLUME_ITEM,
     "\tconst auto colors = std::array<QColor, 4>{ {\n"
     "\t\tUi::ColorFromSerialized(0xF66464),\n"
     "\t\tUi::ColorFromSerialized(0xD0B738),\n"
     "\t\tUi::ColorFromSerialized(0x24CD80),\n"
     "\t\tUi::ColorFromSerialized(0x3BBCEC),\n"
     "\t} };\n",
     "\t// pluma: Pluma's colours of calls from quiet to loud, as Telegram's red,\n"
     "\t// yellow, green and blue: those of a weak signal, of a connected call and\n"
     "\t// the accent (task 094).\n"
     "\tconst auto colors = std::array<QColor, 4>{ {\n"
     "\t\tUi::ColorFromSerialized(0xB97A55),\n"
     "\t\tUi::ColorFromSerialized(0xA86B4C),\n"
     "\t\tUi::ColorFromSerialized(0x7FA082),\n"
     "\t\tUi::ColorFromSerialized(0x9DBB9F),\n"
     "\t} };\n"),
)


def call_colors_table():
    """The rows of CALL_COLORS as brand tables have them: key, Telegram's
    value ("-" for a new key), Pluma's."""
    return [(key, old or "-", new) for key, old, new in CALL_COLORS]


def theme_call_colors(text, where):
    """The colours of a theme with every key of CALL_COLORS it sets made
    Pluma's; a key it leaves out stays to Classic."""
    for key, _, new in CALL_COLORS:
        line = re.compile(rf"^{key}:[^;\n]*;", re.M)
        found = len(line.findall(text))
        if found > 1:
            raise PatchError(f"{where}: {found} occurrences of '{key}:', expected one or none")
        text = line.sub(f"{key}: {new};", text)
    return text


def call_colors(tree):
    """Pluma's colours of calls (task 094): CALL_COLORS in every theme, the
    gradients of the one-to-one call and the volume (CALL_COLORS_EDITS)."""
    tree.write(PALETTE, recolor(tree.read(PALETTE), call_colors_table(), PALETTE))
    night = night_colors(tree.read_bytes(NIGHT_THEME))
    tree.write_bytes(NIGHT_THEME, night_theme(theme_call_colors(night, NIGHT_THEME)))
    for rel in TELEGRAM_THEMES:
        data = tree.read_bytes(rel)
        tree.write_bytes(rel, with_colors(data, theme_call_colors(zipped_colors(data, rel), rel)))
    for rel, old, new in CALL_COLORS_EDITS:
        tree.replace(rel, old, new)


def is_neutral(value):
    """White, black or a grey: #rrggbb(aa) whose channels differ by less than
    an eighth, and whose blue is not above both red and green, as in
    Telegram's greys of calls (#aaabac, #91979e)."""
    m = re.fullmatch(r"#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?", value)
    if not m:
        return False
    r, g, b = (int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
    return max(r, g, b) - min(r, g, b) < 0.12 * 255 and b <= max(r, g)


def call_sources(tree):
    """The sources that draw calls: those of calls/ and the call controls
    and bars of ui/."""
    return [rel for rel in tree.sources()
            if rel.startswith(SOURCES + "/calls/")
            or re.match(re.escape(SOURCES) + r"/ui/(?:controls/call_|chat/group_call_)", rel)]


def verify_call_colors(tree):
    """Pluma's colours of calls in every theme the app carries and nothing of
    Telegram's in the sources of calls (task 094)."""
    day = palette_values(tree.read(PALETTE))
    themes = [(PALETTE, day), (NIGHT_THEME, {**day, **palette_values(night_colors(tree.read_bytes(NIGHT_THEME)))})]
    themes += [(rel, {**day, **palette_values(zipped_colors(tree.read_bytes(rel), rel))}) for rel in TELEGRAM_THEMES]
    pluma = {key: new for key, _, new in CALL_COLORS}
    keys = [key for key in day if CALL_KEYS.fullmatch(key) and not CALL_KEYS_OUTSIDE.fullmatch(key)]
    for key in pluma:
        if key not in keys:
            raise PatchError(f"{PALETTE}: no {key} of the colours of calls (task 094)")
    for where, values in themes:
        for key in keys:
            color = resolve(values, key)
            if key in pluma:
                if color.lower() != pluma[key]:
                    raise PatchError(f"{where}: {key} of calls is {color}, not Pluma's {pluma[key]} (task 094)")
            elif not is_neutral(color):
                raise PatchError(f"{where}: {key} of calls is {color}, not a colour of CALL_COLORS (task 094)")
    for rel, old, new in CALL_COLORS_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the edit of the colours of calls (task 094) is not there")
    telegram = re.compile(r"(?:#|0x)(" + "|".join(TELEGRAM_CALL_COLORS + tuple(
        old[1:7] for _, old, new in CALL_COLORS if old and old != new)) + r")(?![0-9a-fA-F])", re.I)
    styles = [p.relative_to(tree.root).as_posix() for p in sorted((tree.root / SOURCES / "calls").rglob("*.style"))]
    for rel in call_sources(tree) + styles:
        m = telegram.search(tree.read(rel))
        if m:
            raise PatchError(f"{rel}: Telegram's colour of calls {m.group(0)} (task 094)")


def call_colors_edited():
    """The text files call_colors() edits."""
    return tuple(dict.fromkeys((PALETTE,) + tuple(rel for rel, _, _ in CALL_COLORS_EDITS)))


# --- HTTPS CDN (task 107) ------------------------------------------------------
# Large files of the Pluma server come over HTTPS from its CDN (task 107, ADR
# 0071 of the server repository). The server marks nothing by cdn_supported,
# which tdesktop sets on every cloud file (download_manager_mtproto.cpp
# 580-582): a session that can take the HTTPS CDN says so with pluma_cdn = 1
# in the params of initConnection (prepareInitParams, session_private.cpp
# 549-570, beside tz_offset). The server then answers upload.getFile with
# upload.fileCdnRedirect whose file_token is "PLH1" | id (32 bytes) | expiry
# (uint32, big-endian) | the URL (UTF-8, to the end); the key, the IV and the
# hashes come in the redirect and from upload.getCdnFileHashes of the master,
# as for Telegram's CDN. The client fetches the encrypted blocks itself and
# decrypts and checks them as upstream does for upload.getCdnFile. The edits
# (lines of the pinned tdesktop):
# - storage/download_cdn_https.{h,cpp}, new: CdnHttpsLoader, one
#   QNetworkAccessManager in its own thread, as WebLoadManager keeps it
#   (file_download_web.cpp 154-169), with the results on the main thread
#   (crl::on_main). A request is GET of one block, "Range: bytes=a-b", no
#   cache (AlwaysNetwork; the manager has no cache), no redirects, no
#   cookies, "Accept-Encoding: identity", "User-Agent: Pluma". It takes only
#   206 with exactly "Content-Range: bytes a-b/total" of the block and the
#   file's size, and a body of b - a + 1 bytes. Timeouts: 5 seconds to send
#   the request (requestSent), 10 seconds of silence (setTransferTimeout), 30
#   seconds for the whole request. A network error (a body broken off
#   included), a timeout or a 5xx is retried once after 300 to 800 ms;
#   TLS and the whole request's timeout are not. Its ids are negative, so
#   that they never meet the ids of MTProto requests (GetNextRequestId,
#   mtp_instance.cpp 45-51, counts up from 1).
# - The HTTPS CDN is allowed while no proxy is on or the proxy is SOCKS5 or
#   HTTP, which carry the app's HTTP too (Sandbox::refreshGlobalProxy,
#   core/sandbox.cpp 714-731); an MTProto or WEB proxy would leave it going
#   around the proxy (the owner's decision of 2026-11-16). Three transport
#   failures in a row stop asking for it in the whole app for 10 minutes.
# - DownloadMtprotoTask (download_manager_mtproto.{h,cpp}): cdn_supported
#   only while the HTTPS CDN is allowed, this download has not fallen back
#   and the size of the file is known (mtpFileLoader's fullSize,
#   LoaderMtproto's size). switchToCDN (982-992) takes a "PLH1" token as the
#   HTTPS address and makes no session to the CDN's datacenter; a fresh
#   address for the same key keeps what is on the way. sendRequest (519-528)
#   sends the HTTPS request for a block while the address is there. The
#   decryption and the hash check of cdnPartLoaded (685-721) serve both, as
#   cdnBytesReceived: a block reaches the file only with its hash, asked of
#   the master (upload.getCdnFileHashes) when the redirect did not bring it.
# - 403 or 410 asks the master for a fresh address (getFile with
#   cdn_supported), at most 3 times a download. Anything else, a wrong hash
#   included (cancelOnFail upstream, 710-714, 768-773, 790-796), falls back:
#   the rest of the download, and the blocks that wait for their hashes,
#   from the master without cdn_supported; the blocks already in the file
#   stay. upload.reuploadCdnFile is never asked for HTTPS.
# - cancelRequest (898-909) and the resend of changeCDNParams (1033-1035)
#   cancel an HTTPS request in the loader, not in MTProto.
# A development build (ci/configure.sh dev, --dev-cdn-http) also takes plain
# http:// to the development server alone; verify_cdn_https() stops a build
# for the real server that has it.
DOWNLOAD_MANAGER = SOURCES + "/storage/download_manager_mtproto.cpp"
DOWNLOAD_MANAGER_H = SOURCES + "/storage/download_manager_mtproto.h"
FILE_DOWNLOAD_MTPROTO_H = SOURCES + "/storage/file_download_mtproto.h"
STREAMING_LOADER_MTPROTO_H = SOURCES + "/media/streaming/media_streaming_loader_mtproto.h"
SESSION_PRIVATE = SOURCES + "/mtproto/session_private.cpp"
CDN_HTTPS = SOURCES + "/storage/download_cdn_https.cpp"
CDN_HTTPS_H = SOURCES + "/storage/download_cdn_https.h"

CDN_HTTPS_HEADER = """\
/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "base/weak_ptr.h"

#include <QtNetwork/QNetworkReply>

class QNetworkAccessManager;

namespace Storage {

enum class CdnHttpsError {
\tRefresh, // 403 or 410: the address expired, the master gives a new one.
\tTransport, // The network, a timeout, TLS, a 5xx after the retry.
\tResponse, // Any other answer, or the block cannot go over HTTPS now.
};

// Blocks of large files from the HTTPS CDN of the Pluma server (task 107 of
// the server repository). The address comes in the file_token of
// upload.fileCdnRedirect; the key, the IV and the hashes over MTProto.
class CdnHttpsLoader final : public base::has_weak_ptr {
public:
\tusing Done = Fn<void(mtpRequestId, QByteArray)>;
\tusing Fail = Fn<void(mtpRequestId, CdnHttpsError)>;

\tCdnHttpsLoader();
\t~CdnHttpsLoader();

\t[[nodiscard]] static std::shared_ptr<CdnHttpsLoader> Instance();

\t// Main thread: whether a download may ask the master for the HTTPS CDN
\t// now, and what came of the last request.
\t[[nodiscard]] static bool Allowed();
\tstatic void ReportSuccess();
\tstatic void ReportTransportFailure();

\t// The address in a file_token of the Pluma server ("PLH1"), or an empty
\t// one when the token is malformed or the address is not allowed.
\t[[nodiscard]] static bool IsHttpsToken(const QByteArray &token);
\t[[nodiscard]] static QString UrlFromToken(const QByteArray &token);

\t// Main thread. The block [offset, offset + limit) of a file of total
\t// bytes, cut at its end; done or fail come on the main thread unless
\t// the request is cancelled first.
\t[[nodiscard]] mtpRequestId get(
\t\tconst QString &url,
\t\tint64 offset,
\t\tint limit,
\t\tint64 total,
\t\tDone done,
\t\tFail fail);
\tvoid cancel(mtpRequestId requestId);

private:
\tstruct Request {
\t\tQString url;
\t\tint64 offset = 0;
\t\tint limit = 0;
\t\tint64 total = 0;
\t};
\tenum class Stop {
\t\tNone,
\t\tTimeout,
\t\tTooSlow,
\t\tTooLong,
\t};
\tstruct Sent {
\t\tRequest request;
\t\tQPointer<QNetworkReply> reply;
\t\tbool retried = false;
\t\tbool started = false;
\t\tStop stopped = Stop::None;
\t};
\tstruct Handlers {
\t\tDone done;
\t\tFail fail;
\t};
\tusing Result = std::variant<QByteArray, CdnHttpsError>;

\t// Worker thread.
\tvoid send(mtpRequestId requestId, Request request, bool retried);
\t[[nodiscard]] Sent *findSent(
\t\tmtpRequestId requestId,
\t\tnot_null<QNetworkReply*> reply);
\tvoid stop(
\t\tmtpRequestId requestId,
\t\tnot_null<QNetworkReply*> reply,
\t\tStop reason);
\tvoid finished(mtpRequestId requestId, not_null<QNetworkReply*> reply);
\tvoid resend(mtpRequestId requestId);
\tvoid abort(mtpRequestId requestId);
\tvoid clear();
\tvoid queueResult(mtpRequestId requestId, Result result);

\t// Main thread.
\tvoid deliver(mtpRequestId requestId, Result &&result);

\tQThread _thread;
\tstd::unique_ptr<QNetworkAccessManager> _network;

\t// Main thread.
\tbase::flat_map<mtpRequestId, Handlers> _handlers;

\t// Worker thread.
\tbase::flat_map<mtpRequestId, Sent> _sent;

};

} // namespace Storage
"""

CDN_HTTPS_DEV_MARK = "@DEV_HTTP@\n"
CDN_HTTPS_SOURCE = """\
/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "storage/download_cdn_https.h"

#include "base/random.h"
#include "core/application.h"
#include "core/core_settings.h"
#include "mtproto/mtproto_proxy_data.h"

#include <QtCore/QTimer>
#include <QtNetwork/QNetworkAccessManager>
#include <QtNetwork/QNetworkRequest>

namespace Storage {
namespace {

// The file_token of the Pluma server's redirect: "PLH1", the id of the
// file (32 bytes), the expiry (uint32, big-endian) and the address (UTF-8)
// to the end.
constexpr auto kTokenTag = "PLH1";
constexpr auto kTokenHeaderSize = 4 + 32 + 4;

constexpr auto kSendTimeout = 5 * crl::time(1000);
constexpr auto kSilenceTimeout = 10 * crl::time(1000);
constexpr auto kRequestTimeout = 30 * crl::time(1000);
constexpr auto kRetryDelayMin = crl::time(300);
constexpr auto kRetryDelayMax = crl::time(800);
constexpr auto kPauseAfterFailures = 3;
constexpr auto kPause = 10 * 60 * crl::time(1000);

std::weak_ptr<CdnHttpsLoader> GlobalLoader;

// Main thread.
int TransportFailures = 0;
crl::time PausedTill = 0;
mtpRequestId LastRequestId = 0;

[[nodiscard]] mtpRequestId NextRequestId() {
\t// Negative: the ids of MTProto requests are positive.
\tLastRequestId = (LastRequestId
\t\t<= std::numeric_limits<mtpRequestId>::min() / 2)
\t\t? -1
\t\t: (LastRequestId - 1);
\treturn LastRequestId;
}

// The HTTPS CDN goes through the proxy of the app (Sandbox::
// refreshGlobalProxy): a SOCKS5 or HTTP proxy carries it, with an MTProto
// or WEB proxy it would go around the proxy.
[[nodiscard]] bool ProxyAllows() {
\tif (!Core::IsAppLaunched()) {
\t\treturn false;
\t}
\tconst auto &settings = Core::App().settings().proxy();
\tif (!settings.isEnabled()) {
\t\treturn true;
\t}
\tconst auto type = settings.selected().type;
\treturn (type == MTP::ProxyData::Type::Socks5)
\t\t|| (type == MTP::ProxyData::Type::Http);
}

// The logs name the host alone: the address carries the signature.
[[nodiscard]] QString HostOf(const QString &url) {
\treturn QUrl(url).host();
}

} // namespace

CdnHttpsLoader::CdnHttpsLoader()
: _network(std::make_unique<QNetworkAccessManager>()) {
\t// No cache: the manager has none, and every request asks the network.
\t// No redirects: any answer but 206 is refused.
\t_network->setRedirectPolicy(QNetworkRequest::ManualRedirectPolicy);
\t_network->setTransferTimeout(int(kSilenceTimeout));
\t_network->moveToThread(&_thread);
\tQObject::connect(&_thread, &QThread::finished, [=] {
\t\tclear();
\t\t_network = nullptr;
\t});
\t_thread.start();
}

CdnHttpsLoader::~CdnHttpsLoader() {
\t_thread.quit();
\t_thread.wait();
}

std::shared_ptr<CdnHttpsLoader> CdnHttpsLoader::Instance() {
\tauto result = GlobalLoader.lock();
\tif (!result) {
\t\tGlobalLoader = result = std::make_shared<CdnHttpsLoader>();
\t}
\treturn result;
}

bool CdnHttpsLoader::Allowed() {
\treturn (crl::now() >= PausedTill) && ProxyAllows();
}

void CdnHttpsLoader::ReportSuccess() {
\tTransportFailures = 0;
}

void CdnHttpsLoader::ReportTransportFailure() {
\tif (++TransportFailures < kPauseAfterFailures) {
\t\treturn;
\t}
\tTransportFailures = 0;
\tPausedTill = crl::now() + kPause;
\tLOG(("CDN Info: %1 HTTPS failures in a row, "
\t\t"downloads go to the master for %2 minutes."
\t\t).arg(kPauseAfterFailures
\t\t).arg(kPause / (60 * crl::time(1000))));
}

bool CdnHttpsLoader::IsHttpsToken(const QByteArray &token) {
\treturn token.startsWith(kTokenTag);
}

QString CdnHttpsLoader::UrlFromToken(const QByteArray &token) {
\tif (!IsHttpsToken(token) || token.size() <= kTokenHeaderSize) {
\t\treturn QString();
\t}
\tconst auto raw = token.mid(kTokenHeaderSize);
\tconst auto result = QString::fromUtf8(raw);
\tconst auto url = QUrl(result, QUrl::StrictMode);
\tif (result.toUtf8() != raw
\t\t|| !url.isValid()
\t\t|| url.host().isEmpty()
\t\t|| !url.userInfo().isEmpty()) {
\t\treturn QString();
\t}
\tif (result.startsWith(u"https://"_q)) {
\t\treturn result;
\t}
@DEV_HTTP@
\treturn QString();
}

mtpRequestId CdnHttpsLoader::get(
\t\tconst QString &url,
\t\tint64 offset,
\t\tint limit,
\t\tint64 total,
\t\tDone done,
\t\tFail fail) {
\tconst auto requestId = NextRequestId();
\t_handlers.emplace(
\t\trequestId,
\t\tHandlers{ std::move(done), std::move(fail) });
\tif (!ProxyAllows() || limit <= 0 || offset < 0 || offset >= total) {
\t\t// The proxy is one that does not carry it now, or the block is not
\t\t// of the file: the download goes on from the master.
\t\tcrl::on_main(this, [=] {
\t\t\tdeliver(requestId, CdnHttpsError::Response);
\t\t});
\t\treturn requestId;
\t}
\tconst auto request = Request{ url, offset, limit, total };
\tInvokeQueued(_network.get(), [=] {
\t\tsend(requestId, request, false);
\t});
\treturn requestId;
}

void CdnHttpsLoader::cancel(mtpRequestId requestId) {
\tif (_handlers.remove(requestId)) {
\t\tInvokeQueued(_network.get(), [=] {
\t\t\tabort(requestId);
\t\t});
\t}
}

void CdnHttpsLoader::deliver(mtpRequestId requestId, Result &&result) {
\tconst auto i = _handlers.find(requestId);
\tif (i == end(_handlers)) {
\t\treturn;
\t}
\tconst auto handlers = std::move(i->second);
\t_handlers.erase(i);
\tif (const auto bytes = std::get_if<QByteArray>(&result)) {
\t\thandlers.done(requestId, std::move(*bytes));
\t} else {
\t\thandlers.fail(requestId, std::get<CdnHttpsError>(result));
\t}
}

void CdnHttpsLoader::send(
\t\tmtpRequestId requestId,
\t\tRequest request,
\t\tbool retried) {
\tconst auto last = std::min(
\t\trequest.offset + request.limit,
\t\trequest.total) - 1;
\tauto http = QNetworkRequest(QUrl(request.url));
\thttp.setRawHeader(
\t\t"Range",
\t\tu"bytes=%1-%2"_q.arg(request.offset).arg(last).toUtf8());
\thttp.setRawHeader("Accept-Encoding", "identity");
\thttp.setRawHeader("User-Agent", "Pluma");
\thttp.setAttribute(
\t\tQNetworkRequest::CacheLoadControlAttribute,
\t\tQNetworkRequest::AlwaysNetwork);
\thttp.setAttribute(QNetworkRequest::CacheSaveControlAttribute, false);
\thttp.setAttribute(
\t\tQNetworkRequest::CookieLoadControlAttribute,
\t\tQNetworkRequest::Manual);
\thttp.setAttribute(
\t\tQNetworkRequest::CookieSaveControlAttribute,
\t\tQNetworkRequest::Manual);
\tconst auto reply = _network->get(http);
\t_sent[requestId] = Sent{ request, reply, retried };
\tconst auto length = last - request.offset + 1;
\t// The request went out, or the answer began, in time.
\tconst auto started = [=] {
\t\tif (const auto sent = findSent(requestId, reply)) {
\t\t\tsent->started = true;
\t\t}
\t};
\tQObject::connect(reply, &QNetworkReply::requestSent, reply, started);
\tQObject::connect(reply, &QNetworkReply::metaDataChanged, reply, started);
\tQObject::connect(reply, &QNetworkReply::downloadProgress, reply, [=](
\t\t\tqint64 received,
\t\t\tqint64) {
\t\tstarted();
\t\tif (received > length) {
\t\t\tstop(requestId, reply, Stop::TooLong);
\t\t}
\t});
\tQObject::connect(reply, &QNetworkReply::finished, reply, [=] {
\t\tfinished(requestId, reply);
\t});
\tQTimer::singleShot(int(kSendTimeout), reply, [=] {
\t\tconst auto sent = findSent(requestId, reply);
\t\tif (sent && !sent->started) {
\t\t\tstop(requestId, reply, Stop::Timeout);
\t\t}
\t});
\tQTimer::singleShot(int(kRequestTimeout), reply, [=] {
\t\tstop(requestId, reply, Stop::TooSlow);
\t});
}

auto CdnHttpsLoader::findSent(
\tmtpRequestId requestId,
\tnot_null<QNetworkReply*> reply)
-> Sent* {
\tconst auto i = _sent.find(requestId);
\treturn (i != end(_sent) && i->second.reply == reply.get())
\t\t? &i->second
\t\t: nullptr;
}

void CdnHttpsLoader::stop(
\t\tmtpRequestId requestId,
\t\tnot_null<QNetworkReply*> reply,
\t\tStop reason) {
\tif (const auto sent = findSent(requestId, reply)) {
\t\tsent->stopped = reason;
\t\treply->abort(); // finished() follows at once.
\t}
}

void CdnHttpsLoader::finished(
\t\tmtpRequestId requestId,
\t\tnot_null<QNetworkReply*> reply) {
\tconst auto sent = findSent(requestId, reply);
\tif (!sent) {
\t\treturn;
\t}
\treply->deleteLater();
\tsent->reply = nullptr;
\tconst auto request = sent->request;
\tconst auto status = reply->attribute(
\t\tQNetworkRequest::HttpStatusCodeAttribute);
\tconst auto code = status.isValid() ? status.toInt() : 0;
\tconst auto error = reply->error();
\tauto retry = false;
\tauto result = [&]() -> Result {
\t\tif (sent->stopped == Stop::TooLong) {
\t\t\treturn CdnHttpsError::Response;
\t\t} else if (sent->stopped == Stop::TooSlow) {
\t\t\t// The whole request is out of time: no retry.
\t\t\treturn CdnHttpsError::Transport;
\t\t} else if (sent->stopped == Stop::Timeout) {
\t\t\tretry = true;
\t\t\treturn CdnHttpsError::Transport;
\t\t} else if (!code
\t\t\t|| (error != QNetworkReply::NoError
\t\t\t\t&& error < QNetworkReply::ContentAccessDenied)) {
\t\t\t// No answer, or one broken off by the network, the proxy or
\t\t\t// the silence timeout; TLS is not mended by a retry.
\t\t\tretry = (error != QNetworkReply::SslHandshakeFailedError);
\t\t\treturn CdnHttpsError::Transport;
\t\t} else if (code == 403 || code == 410) {
\t\t\treturn CdnHttpsError::Refresh;
\t\t} else if (code >= 500 && code < 600) {
\t\t\tretry = true;
\t\t\treturn CdnHttpsError::Transport;
\t\t} else if (code != 206) {
\t\t\treturn CdnHttpsError::Response;
\t\t}
\t\t// Exactly the block asked for, of a file of the size the client
\t\t// knows; the last block of the file is shorter.
\t\tconst auto last = std::min(
\t\t\trequest.offset + request.limit,
\t\t\trequest.total) - 1;
\t\tconst auto range = u"bytes %1-%2/%3"_q.arg(
\t\t\trequest.offset
\t\t).arg(last).arg(request.total).toUtf8();
\t\tif (reply->rawHeader("Content-Range") != range) {
\t\t\treturn CdnHttpsError::Response;
\t\t}
\t\tauto bytes = reply->readAll();
\t\tif (bytes.size() != last - request.offset + 1) {
\t\t\treturn CdnHttpsError::Response;
\t\t}
\t\treturn bytes;
\t}();
\tif (std::holds_alternative<CdnHttpsError>(result)) {
\t\tLOG(("CDN Error: HTTPS block at %1 from %2, status %3, error %4."
\t\t\t).arg(request.offset
\t\t\t).arg(HostOf(request.url)
\t\t\t).arg(code
\t\t\t).arg(int(error)));
\t\tif (retry && !sent->retried) {
\t\t\tsent->retried = true;
\t\t\tconst auto delay = kRetryDelayMin + base::RandomIndex(
\t\t\t\tint(kRetryDelayMax - kRetryDelayMin) + 1);
\t\t\tQTimer::singleShot(int(delay), _network.get(), [=] {
\t\t\t\tresend(requestId);
\t\t\t});
\t\t\treturn;
\t\t}
\t}
\t_sent.remove(requestId);
\tqueueResult(requestId, std::move(result));
}

void CdnHttpsLoader::resend(mtpRequestId requestId) {
\tconst auto i = _sent.find(requestId);
\tif (i != end(_sent) && !i->second.reply) {
\t\tsend(requestId, i->second.request, true);
\t}
}

void CdnHttpsLoader::abort(mtpRequestId requestId) {
\tconst auto i = _sent.find(requestId);
\tif (i == end(_sent)) {
\t\treturn;
\t}
\tconst auto reply = i->second.reply;
\t_sent.erase(i);
\tif (reply) {
\t\treply->disconnect();
\t\treply->abort();
\t\treply->deleteLater();
\t}
}

void CdnHttpsLoader::clear() {
\t// The manager deletes its replies after this.
\tfor (const auto &[requestId, sent] : base::take(_sent)) {
\t\tif (const auto reply = sent.reply.data()) {
\t\t\treply->disconnect();
\t\t\treply->abort();
\t\t}
\t}
}

void CdnHttpsLoader::queueResult(mtpRequestId requestId, Result result) {
\tcrl::on_main(this, [=, data = std::move(result)]() mutable {
\t\tdeliver(requestId, std::move(data));
\t});
}

} // namespace Storage
"""


def cdn_https_source(dev_host):
    """download_cdn_https.cpp; a development build also takes plain HTTP
    to its server."""
    dev = ("\t// pluma: a development build, plain HTTP to the development\n"
           "\t// server alone.\n"
           f'\tif (result.startsWith(u"http://"_q) && url.host() == u"{dev_host}"_q) {{\n'
           "\t\treturn result;\n"
           "\t}\n") if dev_host else ""
    return CDN_HTTPS_SOURCE.replace(CDN_HTTPS_DEV_MARK, dev)


CDN_HTTPS_EDITS = (
    (DOWNLOAD_MANAGER_H,
     "class DownloadMtprotoTask;\n"
     "\n"
     "class DownloadManagerMtproto final : public base::has_weak_ptr {\n",
     "class DownloadMtprotoTask;\n"
     "class CdnHttpsLoader; // pluma: the HTTPS CDN (task 107)\n"
     "enum class CdnHttpsError;\n"
     "\n"
     "class DownloadManagerMtproto final : public base::has_weak_ptr {\n"),
    (DOWNLOAD_MANAGER_H,
     "\tvirtual bool setWebFileSizeHook(int64 size);\n",
     "\tvirtual bool setWebFileSizeHook(int64 size);\n"
     "\t// pluma: the size of the file, 0 when unknown (task 107).\n"
     "\t[[nodiscard]] virtual int64 cdnHttpsFileSize() const;\n"),
    (DOWNLOAD_MANAGER_H,
     "\tbool cdnPartFailed(const MTP::Error &error, mtpRequestId requestId);\n",
     "\tbool cdnPartFailed(const MTP::Error &error, mtpRequestId requestId);\n"
     "\n"
     "\t// pluma: the HTTPS CDN (task 107).\n"
     "\t[[nodiscard]] bool cdnHttpsSupported() const;\n"
     "\t[[nodiscard]] mtpRequestId cdnHttpsSend(const RequestData &requestData);\n"
     "\tvoid cdnHttpsLoaded(mtpRequestId requestId, QByteArray bytes);\n"
     "\tvoid cdnHttpsFailed(mtpRequestId requestId, CdnHttpsError error);\n"
     "\tvoid cdnBytesReceived(\n"
     "\t\tconst RequestData &requestData,\n"
     "\t\tQByteArray encrypted);\n"
     "\tvoid fallBackToMaster(const RequestData &requestData);\n"
     "\tvoid restartFromMaster(const RequestData &requestData);\n"
     "\tvoid abortRequest(mtpRequestId requestId);\n"),
    (DOWNLOAD_MANAGER_H,
     "\tmtpRequestId _cdnHashesRequestId = 0;\n",
     "\tmtpRequestId _cdnHashesRequestId = 0;\n"
     "\n"
     "\t// pluma: the HTTPS CDN (task 107).\n"
     "\tstd::shared_ptr<CdnHttpsLoader> _cdnHttps;\n"
     "\tQString _cdnHttpsUrl;\n"
     "\tint _cdnHttpsRefreshes = 0;\n"
     "\tbool _cdnHttpsDisabled = false;\n"),
    (FILE_DOWNLOAD_MTPROTO_H,
     "\tbool setWebFileSizeHook(int64 size) override;\n",
     "\tbool setWebFileSizeHook(int64 size) override;\n"
     "\tint64 cdnHttpsFileSize() const override { // pluma: task 107\n"
     "\t\treturn fullSize();\n"
     "\t}\n"),
    (STREAMING_LOADER_MTPROTO_H,
     "\tvoid cancelOnFail() override;\n",
     "\tvoid cancelOnFail() override;\n"
     "\tint64 cdnHttpsFileSize() const override { // pluma: task 107\n"
     "\t\treturn _size;\n"
     "\t}\n"),
    (DOWNLOAD_MANAGER,
     '#include "base/openssl_help.h"\n',
     '#include "base/openssl_help.h"\n'
     '#include "storage/download_cdn_https.h" // pluma: task 107\n'),
    (DOWNLOAD_MANAGER,
     "constexpr auto kBadRequestDurationThreshold = 8 * crl::time(1000);\n",
     "constexpr auto kBadRequestDurationThreshold = 8 * crl::time(1000);\n"
     "\n"
     "// pluma: fresh addresses of the HTTPS CDN a download may ask for after\n"
     "// 403 or 410 (task 107).\n"
     "constexpr auto kMaxCdnHttpsRefreshes = 3;\n"),
    (DOWNLOAD_MANAGER,
     "\tif (_cdnDcId) {\n"
     "\t\treturn api().request(MTPupload_GetCdnFile(\n",
     "\tif (_cdnDcId) {\n"
     "\t\tif (!_cdnHttpsUrl.isEmpty()) {\n"
     "\t\t\treturn cdnHttpsSend(requestData); // pluma: task 107\n"
     "\t\t}\n"
     "\t\treturn api().request(MTPupload_GetCdnFile(\n"),
    (DOWNLOAD_MANAGER,
     "\t\t\tMTP_flags(MTPupload_GetFile::Flag::f_cdn_supported),\n",
     "\t\t\t// pluma: only for the HTTPS CDN, while it may serve (task 107).\n"
     "\t\t\tMTP_flags(cdnHttpsSupported()\n"
     "\t\t\t\t? MTPupload_GetFile::Flag::f_cdn_supported\n"
     "\t\t\t\t: MTPupload_GetFile::Flag(0)),\n"),
    (DOWNLOAD_MANAGER,
     "\t\tauto key = bytes::make_span(_cdnEncryptionKey);\n"
     "\t\tauto iv = bytes::make_span(_cdnEncryptionIV);\n"
     "\t\tExpects(key.size() == MTP::CTRState::KeySize);\n"
     "\t\tExpects(iv.size() == MTP::CTRState::IvecSize);\n"
     "\n"
     "\t\tauto state = MTP::CTRState();\n"
     "\t\tauto ivec = bytes::make_span(state.ivec);\n"
     "\t\tstd::copy(iv.begin(), iv.end(), ivec.begin());\n"
     "\n"
     "\t\tauto counterOffset = static_cast<uint32>(requestData.offset >> 4);\n"
     "\t\tstate.ivec[15] = static_cast<uchar>(counterOffset & 0xFF);\n"
     "\t\tstate.ivec[14] = static_cast<uchar>((counterOffset >> 8) & 0xFF);\n"
     "\t\tstate.ivec[13] = static_cast<uchar>((counterOffset >> 16) & 0xFF);\n"
     "\t\tstate.ivec[12] = static_cast<uchar>((counterOffset >> 24) & 0xFF);\n"
     "\n"
     "\t\tauto decryptInPlace = data.vbytes().v;\n"
     "\t\tauto buffer = bytes::make_detached_span(decryptInPlace);\n"
     "\t\tMTP::aesCtrEncrypt(buffer, key.data(), &state);\n"
     "\n"
     "\t\tswitch (checkCdnFileHash(requestData.offset, buffer)) {\n"
     "\t\tcase CheckCdnHashResult::NoHash: {\n"
     "\t\t\t_cdnUncheckedParts.emplace(requestData, decryptInPlace);\n"
     "\t\t\trequestMoreCdnFileHashes();\n"
     "\t\t} return;\n"
     "\n"
     "\t\tcase CheckCdnHashResult::Invalid: {\n"
     "\t\t\tLOG((\"API Error: Wrong cdnFileHash for offset %1.\"\n"
     "\t\t\t\t).arg(requestData.offset));\n"
     "\t\t\tcancelOnFail();\n"
     "\t\t} return;\n"
     "\n"
     "\t\tcase CheckCdnHashResult::Good: {\n"
     "\t\t\tpartLoaded(requestData.offset, decryptInPlace);\n"
     "\t\t} return;\n"
     "\t\t}\n"
     "\t\tUnexpected(\"Result of checkCdnFileHash()\");\n"
     "\t});\n"
     "}\n",
     "\t\tcdnBytesReceived(requestData, data.vbytes().v); // pluma: task 107\n"
     "\t});\n"
     "}\n"
     "\n"
     "// pluma: the blocks of upload.getCdnFile and of the HTTPS CDN (task 107).\n"
     "void DownloadMtprotoTask::cdnBytesReceived(\n"
     "\t\tconst RequestData &requestData,\n"
     "\t\tQByteArray encrypted) {\n"
     "\tauto key = bytes::make_span(_cdnEncryptionKey);\n"
     "\tauto iv = bytes::make_span(_cdnEncryptionIV);\n"
     "\tExpects(key.size() == MTP::CTRState::KeySize);\n"
     "\tExpects(iv.size() == MTP::CTRState::IvecSize);\n"
     "\n"
     "\tauto state = MTP::CTRState();\n"
     "\tauto ivec = bytes::make_span(state.ivec);\n"
     "\tstd::copy(iv.begin(), iv.end(), ivec.begin());\n"
     "\n"
     "\tauto counterOffset = static_cast<uint32>(requestData.offset >> 4);\n"
     "\tstate.ivec[15] = static_cast<uchar>(counterOffset & 0xFF);\n"
     "\tstate.ivec[14] = static_cast<uchar>((counterOffset >> 8) & 0xFF);\n"
     "\tstate.ivec[13] = static_cast<uchar>((counterOffset >> 16) & 0xFF);\n"
     "\tstate.ivec[12] = static_cast<uchar>((counterOffset >> 24) & 0xFF);\n"
     "\n"
     "\tauto decryptInPlace = std::move(encrypted);\n"
     "\tauto buffer = bytes::make_detached_span(decryptInPlace);\n"
     "\tMTP::aesCtrEncrypt(buffer, key.data(), &state);\n"
     "\n"
     "\tswitch (checkCdnFileHash(requestData.offset, buffer)) {\n"
     "\tcase CheckCdnHashResult::NoHash: {\n"
     "\t\t_cdnUncheckedParts.emplace(requestData, decryptInPlace);\n"
     "\t\trequestMoreCdnFileHashes();\n"
     "\t} return;\n"
     "\n"
     "\tcase CheckCdnHashResult::Invalid: {\n"
     "\t\tLOG((\"API Error: Wrong cdnFileHash for offset %1.\"\n"
     "\t\t\t).arg(requestData.offset));\n"
     "\t\tif (!_cdnHttpsUrl.isEmpty()) {\n"
     "\t\t\tfallBackToMaster(requestData);\n"
     "\t\t} else {\n"
     "\t\t\tcancelOnFail();\n"
     "\t\t}\n"
     "\t} return;\n"
     "\n"
     "\tcase CheckCdnHashResult::Good: {\n"
     "\t\tpartLoaded(requestData.offset, decryptInPlace);\n"
     "\t} return;\n"
     "\t}\n"
     "\tUnexpected(\"Result of checkCdnFileHash()\");\n"
     "}\n"),
    (DOWNLOAD_MANAGER,
     "\t\t\tLOG((\"API Error: Wrong cdnFileHash for offset %1.\"\n"
     "\t\t\t\t).arg(uncheckedData.offset));\n"
     "\t\t\tfailFinishedRequest(requestData, true);\n"
     "\t\t\treturn;\n",
     "\t\t\tLOG((\"API Error: Wrong cdnFileHash for offset %1.\"\n"
     "\t\t\t\t).arg(uncheckedData.offset));\n"
     "\t\t\tif (!_cdnHttpsUrl.isEmpty()) {\n"
     "\t\t\t\t// pluma: from the bad block; the block the hashes were\n"
     "\t\t\t\t// asked for may be in the file already (task 107).\n"
     "\t\t\t\tfallBackToMaster(uncheckedData);\n"
     "\t\t\t} else {\n"
     "\t\t\t\tfailFinishedRequest(requestData, true);\n"
     "\t\t\t}\n"
     "\t\t\treturn;\n"),
    (DOWNLOAD_MANAGER,
     "\t\t\t\"after getCdnFileHashes request.\"\n"
     "\t\t\t).arg(requestData.offset));\n"
     "\t\tfailFinishedRequest(requestData, true);\n"
     "\t\treturn;\n",
     "\t\t\t\"after getCdnFileHashes request.\"\n"
     "\t\t\t).arg(requestData.offset));\n"
     "\t\tif (!_cdnHttpsUrl.isEmpty()) {\n"
     "\t\t\tfallBackToMaster(requestData); // pluma: task 107\n"
     "\t\t} else {\n"
     "\t\t\tfailFinishedRequest(requestData, true);\n"
     "\t\t}\n"
     "\t\treturn;\n"),
    (DOWNLOAD_MANAGER,
     "\tconst auto hashes = (_cdnHashesRequestId == requestId);\n"
     "\tapi().request(requestId).cancel();\n",
     "\tconst auto hashes = (_cdnHashesRequestId == requestId);\n"
     "\tabortRequest(requestId); // pluma: an HTTPS request too (task 107)\n"),
    (DOWNLOAD_MANAGER,
     "\tif (MTP::IsDefaultHandledError(error)) {\n"
     "\t\treturn false;\n"
     "\t}\n"
     "\n"
     "\tif (error.type() == u\"FILE_TOKEN_INVALID\"_q\n",
     "\tif (MTP::IsDefaultHandledError(error)) {\n"
     "\t\treturn false;\n"
     "\t}\n"
     "\n"
     "\tif (!_cdnHttpsUrl.isEmpty()) {\n"
     "\t\t// pluma: the master has no hashes for the HTTPS CDN's block; the\n"
     "\t\t// rest of the download from the master (task 107).\n"
     "\t\tfallBackToMaster(finishSentRequest(\n"
     "\t\t\trequestId,\n"
     "\t\t\tFinishRequestReason::Redirect));\n"
     "\t\treturn true;\n"
     "\t}\n"
     "\tif (error.type() == u\"FILE_TOKEN_INVALID\"_q\n"),
    (DOWNLOAD_MANAGER,
     "void DownloadMtprotoTask::switchToCDN(\n"
     "\t\tconst RequestData &requestData,\n"
     "\t\tconst MTPDupload_fileCdnRedirect &redirect) {\n"
     "\tchangeCDNParams(\n",
     "void DownloadMtprotoTask::switchToCDN(\n"
     "\t\tconst RequestData &requestData,\n"
     "\t\tconst MTPDupload_fileCdnRedirect &redirect) {\n"
     "\t// pluma: the Pluma server's redirect leads to its HTTPS CDN, the\n"
     "\t// address in the token; no session to the CDN's datacenter (task 107).\n"
     "\tconst auto &token = redirect.vfile_token().v;\n"
     "\tif (CdnHttpsLoader::IsHttpsToken(token)) {\n"
     "\t\tconst auto url = CdnHttpsLoader::UrlFromToken(token);\n"
     "\t\tconst auto &key = redirect.vencryption_key().v;\n"
     "\t\tconst auto &iv = redirect.vencryption_iv().v;\n"
     "\t\tif (url.isEmpty()\n"
     "\t\t\t|| _cdnHttpsDisabled\n"
     "\t\t\t|| cdnHttpsFileSize() <= 0\n"
     "\t\t\t|| !redirect.vdc_id().v\n"
     "\t\t\t|| key.size() != MTP::CTRState::KeySize\n"
     "\t\t\t|| iv.size() != MTP::CTRState::IvecSize) {\n"
     "\t\t\tLOG((\"CDN Error: Bad HTTPS redirect for offset %1.\"\n"
     "\t\t\t\t).arg(requestData.offset));\n"
     "\t\t\tfallBackToMaster(requestData);\n"
     "\t\t\treturn;\n"
     "\t\t} else if (!_cdnHttpsUrl.isEmpty()\n"
     "\t\t\t&& _cdnEncryptionKey == key\n"
     "\t\t\t&& _cdnEncryptionIV == iv) {\n"
     "\t\t\t// The same file at a fresh address: what is on the way goes on.\n"
     "\t\t\t_cdnToken = token;\n"
     "\t\t\t_cdnHttpsUrl = url;\n"
     "\t\t\taddCdnHashes(redirect.vfile_hashes().v);\n"
     "\t\t\tmakeRequest(requestData);\n"
     "\t\t\treturn;\n"
     "\t\t}\n"
     "\t\t_cdnHttpsUrl = url;\n"
     "\t} else {\n"
     "\t\t_cdnHttpsUrl = QString();\n"
     "\t}\n"
     "\tchangeCDNParams(\n"),
    (DOWNLOAD_MANAGER,
     "\t\t\tconst auto requestId = _sentRequests.begin()->first;\n"
     "\t\t\tapi().request(requestId).cancel();\n",
     "\t\t\tconst auto requestId = _sentRequests.begin()->first;\n"
     "\t\t\tabortRequest(requestId); // pluma: an HTTPS request too (task 107)\n"),
    (DOWNLOAD_MANAGER,
     "\t\t_owner->checkSendNextAfterSuccess(this->dcId());\n"
     "\t}\n"
     "}\n"
     "\n"
     "} // namespace Storage\n",
     "\t\t_owner->checkSendNextAfterSuccess(this->dcId());\n"
     "\t}\n"
     "}\n"
     "\n"
     "// pluma: the HTTPS CDN (task 107).\n"
     "int64 DownloadMtprotoTask::cdnHttpsFileSize() const {\n"
     "\treturn 0;\n"
     "}\n"
     "\n"
     "bool DownloadMtprotoTask::cdnHttpsSupported() const {\n"
     "\treturn !_cdnHttpsDisabled\n"
     "\t\t&& (cdnHttpsFileSize() > 0)\n"
     "\t\t&& CdnHttpsLoader::Allowed();\n"
     "}\n"
     "\n"
     "mtpRequestId DownloadMtprotoTask::cdnHttpsSend(\n"
     "\t\tconst RequestData &requestData) {\n"
     "\tif (!_cdnHttps) {\n"
     "\t\t_cdnHttps = CdnHttpsLoader::Instance();\n"
     "\t}\n"
     "\tconst auto weak = base::make_weak(this);\n"
     "\treturn _cdnHttps->get(\n"
     "\t\t_cdnHttpsUrl,\n"
     "\t\trequestData.offset,\n"
     "\t\tStorage::kDownloadPartSize,\n"
     "\t\tcdnHttpsFileSize(),\n"
     "\t\t[=](mtpRequestId id, QByteArray bytes) {\n"
     "\t\t\tif (const auto strong = weak.get()) {\n"
     "\t\t\t\tstrong->cdnHttpsLoaded(id, std::move(bytes));\n"
     "\t\t\t}\n"
     "\t\t},\n"
     "\t\t[=](mtpRequestId id, CdnHttpsError error) {\n"
     "\t\t\tif (const auto strong = weak.get()) {\n"
     "\t\t\t\tstrong->cdnHttpsFailed(id, error);\n"
     "\t\t\t}\n"
     "\t\t});\n"
     "}\n"
     "\n"
     "void DownloadMtprotoTask::cdnHttpsLoaded(\n"
     "\t\tmtpRequestId requestId,\n"
     "\t\tQByteArray bytes) {\n"
     "\tif (!_sentRequests.contains(requestId)) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tCdnHttpsLoader::ReportSuccess();\n"
     "\tconst auto requestData = finishSentRequest(\n"
     "\t\trequestId,\n"
     "\t\tFinishRequestReason::Success);\n"
     "\tconst auto owner = _owner;\n"
     "\tconst auto dcId = this->dcId();\n"
     "\tconst auto guard = gsl::finally([=] {\n"
     "\t\t// 'this' may be deleted at this point.\n"
     "\t\towner->checkSendNextAfterSuccess(dcId);\n"
     "\t});\n"
     "\tcdnBytesReceived(requestData, std::move(bytes));\n"
     "}\n"
     "\n"
     "void DownloadMtprotoTask::cdnHttpsFailed(\n"
     "\t\tmtpRequestId requestId,\n"
     "\t\tCdnHttpsError error) {\n"
     "\tif (!_sentRequests.contains(requestId)) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tconst auto requestData = finishSentRequest(\n"
     "\t\trequestId,\n"
     "\t\tFinishRequestReason::Redirect);\n"
     "\tif (error == CdnHttpsError::Refresh\n"
     "\t\t&& ++_cdnHttpsRefreshes <= kMaxCdnHttpsRefreshes) {\n"
     "\t\t// The address expired: the master gives a fresh one.\n"
     "\t\trestartFromMaster(requestData);\n"
     "\t\treturn;\n"
     "\t} else if (error == CdnHttpsError::Transport) {\n"
     "\t\tCdnHttpsLoader::ReportTransportFailure();\n"
     "\t}\n"
     "\tfallBackToMaster(requestData);\n"
     "}\n"
     "\n"
     "void DownloadMtprotoTask::fallBackToMaster(const RequestData &requestData) {\n"
     "\tLOG((\"CDN Info: The rest of a download from the master, offset %1.\"\n"
     "\t\t).arg(requestData.offset));\n"
     "\t_cdnHttpsDisabled = true;\n"
     "\trestartFromMaster(requestData);\n"
     "}\n"
     "\n"
     "// What is on the way, and the blocks waiting for their hashes, are asked\n"
     "// of the master again; the blocks in the file stay.\n"
     "void DownloadMtprotoTask::restartFromMaster(\n"
     "\t\tconst RequestData &requestData) {\n"
     "\tauto resend = base::flat_set<RequestData>();\n"
     "\tresend.emplace(requestData);\n"
     "\tfor (const auto &[data, bytes] : base::take(_cdnUncheckedParts)) {\n"
     "\t\tresend.emplace(data);\n"
     "\t}\n"
     "\twhile (!_sentRequests.empty()) {\n"
     "\t\tconst auto requestId = _sentRequests.begin()->first;\n"
     "\t\tconst auto hashes = (_cdnHashesRequestId == requestId);\n"
     "\t\tabortRequest(requestId);\n"
     "\t\tconst auto data = finishSentRequest(\n"
     "\t\t\trequestId,\n"
     "\t\t\tFinishRequestReason::Redirect);\n"
     "\t\tif (!hashes) {\n"
     "\t\t\tresend.emplace(data);\n"
     "\t\t}\n"
     "\t}\n"
     "\t_cdnDcId = 0;\n"
     "\t_cdnToken = QByteArray();\n"
     "\t_cdnEncryptionKey = QByteArray();\n"
     "\t_cdnEncryptionIV = QByteArray();\n"
     "\t_cdnHttpsUrl = QString();\n"
     "\tfor (const auto &data : resend) {\n"
     "\t\tmakeRequest(data);\n"
     "\t}\n"
     "}\n"
     "\n"
     "void DownloadMtprotoTask::abortRequest(mtpRequestId requestId) {\n"
     "\tif (requestId < 0) {\n"
     "\t\tif (_cdnHttps) {\n"
     "\t\t\t_cdnHttps->cancel(requestId);\n"
     "\t\t}\n"
     "\t} else {\n"
     "\t\tapi().request(requestId).cancel();\n"
     "\t}\n"
     "}\n"
     "\n"
     "} // namespace Storage\n"),
    (SESSION_PRIVATE,
     "\treturn MTP_vector<MTPJSONObjectValue>(\n"
     "\t\t1,\n"
     "\t\tMTP_jsonObjectValue(\n"
     "\t\t\tMTP_string(\"tz_offset\"),\n"
     "\t\t\tMTP_jsonNumber(MTP_double(rounded))));\n",
     "\treturn MTP_vector<MTPJSONObjectValue>(QVector<MTPJSONObjectValue>{\n"
     "\t\tMTP_jsonObjectValue(\n"
     "\t\t\tMTP_string(\"tz_offset\"),\n"
     "\t\t\tMTP_jsonNumber(MTP_double(rounded))),\n"
     "\t\t// pluma: large files may come from the HTTPS CDN (task 107).\n"
     "\t\tMTP_jsonObjectValue(\n"
     "\t\t\tMTP_string(\"pluma_cdn\"),\n"
     "\t\t\tMTP_jsonNumber(MTP_double(1))),\n"
     "\t});\n"),
    (CMAKE_APP,
     "    storage/download_manager_mtproto.cpp\n"
     "    storage/download_manager_mtproto.h\n",
     "    storage/download_cdn_https.cpp\n"
     "    storage/download_cdn_https.h\n"
     "    storage/download_manager_mtproto.cpp\n"
     "    storage/download_manager_mtproto.h\n"),
    # The loader's QNetworkAccessManager brings QtNetwork's DNS lookups into
    # the static Windows link, and they need the system's dnsapi.
    (CMAKE_APP,
     "    if (DESKTOP_APP_WIN7_BASELINE)\n"
     "        target_link_libraries(Telegram PRIVATE desktop-app::win_directx_helper)\n",
     "    # pluma: QtNetwork's DNS lookups of the HTTPS CDN loader (task 107).\n"
     "    target_link_libraries(Telegram PRIVATE dnsapi)\n"
     "\n"
     "    if (DESKTOP_APP_WIN7_BASELINE)\n"
     "        target_link_libraries(Telegram PRIVATE desktop-app::win_directx_helper)\n"),
)

# What the edits leave, each exactly so many times: another request for
# upload.getFile with cdn_supported, another way to the CDN's datacenter or
# another cancel that leaves an HTTPS request running stops the patch until
# it is read.
CDN_HTTPS_GUARDS = (
    (DOWNLOAD_MANAGER, "f_cdn_supported", 1),
    (DOWNLOAD_MANAGER, "MTPupload_GetCdnFile(", 1),
    (DOWNLOAD_MANAGER, "MTPupload_ReuploadCdnFile(", 1),
    (DOWNLOAD_MANAGER, "api().request(requestId).cancel();", 1),
    (DOWNLOAD_MANAGER, "abortRequest(requestId);", 3),
    (DOWNLOAD_MANAGER, "fallBackToMaster(", 7),
    (DOWNLOAD_MANAGER, "cdnBytesReceived(", 3),
    (DOWNLOAD_MANAGER, "changeCDNParams(", 3),
    (SESSION_PRIVATE, '"pluma_cdn"', 1),
    (CMAKE_APP, "storage/download_cdn_https.", 2),
    (CMAKE_APP, "target_link_libraries(Telegram PRIVATE dnsapi)", 1),
)
# Sources that may set cdn_supported: the download task alone.
CDN_HTTPS_FLAG = "f_cdn_supported"
# A log line of the HTTPS CDN names the host, the status and the offset,
# never the address, the token, the key or the IV.
CDN_HTTPS_LOG = re.compile(r"\b(?:DEBUG_)?LOG\(\((.*?)\)\);", re.S)
CDN_HTTPS_LOG_HOST = re.compile(r"\bHostOf\([\w.]+\)")
CDN_HTTPS_LOG_SECRETS = re.compile(r"\b(?:url|_cdnHttpsUrl|token|_cdnToken|key|iv|_cdnEncryptionKey|"
                                   r"_cdnEncryptionIV|raw|result|bytes|encrypted|decryptInPlace|range)\b")


def cdn_https(tree, c):
    for rel in (CDN_HTTPS, CDN_HTTPS_H):
        if (tree.root / rel).exists():
            raise PatchError(f"{rel}: upstream has a file of this name; the HTTPS CDN (task 107) would replace it")
    for rel, old, new in CDN_HTTPS_EDITS:
        tree.replace(rel, old, new)
    tree.write(CDN_HTTPS_H, CDN_HTTPS_HEADER)
    tree.write(CDN_HTTPS, cdn_https_source(c.dev_cdn_http))


def verify_cdn_https(tree, c):
    source = tree.read(CDN_HTTPS)
    if not c.dev_cdn_http and ('u"http://"_q' in source or "a development build" in source):
        raise PatchError(f"{CDN_HTTPS}: a build for the real server takes plain HTTP (a development build's)")
    for rel, text in ((CDN_HTTPS_H, CDN_HTTPS_HEADER), (CDN_HTTPS, cdn_https_source(c.dev_cdn_http))):
        if tree.read(rel) != text:
            raise PatchError(f"{rel}: not the HTTPS CDN of task 107")
    for rel, old, new in CDN_HTTPS_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the edit of the HTTPS CDN (task 107) is not there")
    for rel, s, count in CDN_HTTPS_GUARDS:
        found = tree.read(rel).count(s)
        if found != count:
            raise PatchError(f"{rel}: {found} occurrences of {s!r}, expected {count}; "
                             "another place decides what the HTTPS CDN (task 107) should")
    for rel in tree.sources():
        if rel != DOWNLOAD_MANAGER and CDN_HTTPS_FLAG in tree.scan(rel):
            raise PatchError(f"{rel}: asks for upload.getFile with cdn_supported outside the HTTPS CDN (task 107)")
    for rel in (CDN_HTTPS, DOWNLOAD_MANAGER):
        for m in CDN_HTTPS_LOG.finditer(tree.read(rel)):
            args = CDN_HTTPS_LOG_HOST.sub("", re.sub(r'"(?:[^"\\\n]|\\.)*"', "", m.group(1)))
            found = CDN_HTTPS_LOG_SECRETS.search(args)
            if found:
                raise PatchError(f"{rel}: a log line of downloads writes {found.group(0)!r}; "
                                 "the HTTPS CDN (task 107) logs the host, the status and the offset alone")


def cdn_https_edited():
    """The upstream files cdn_https() edits."""
    return tuple(sorted({rel for rel, _, _ in CDN_HTTPS_EDITS}))


# --- Edges through a CDN (task 109) ----------------------------------------------
# Where the address of the Pluma server is blocked or freezes, the app reaches
# it through an edge: MTProto over WebSocket in TLS, wss://<edge>/apiws on port
# 443 of a CDN or of a node of the server's (task 109, ADR 0072 of the server
# repository, its contract of the clients). The binary messages carry the bytes of the
# TCP transport to datacenter 1, the obfuscated header first, as Web K sends
# them; the server pings every 20 seconds. The edges of the build come from
# PLUMA_EDGE_WS_URLS (--edge-ws-urls; empty, none of this is in the build).
# The edits (lines of the pinned tdesktop):
# - mtproto/details/mtproto_edge_socket.{h,cpp}, new: EdgeSocket, an
#   AbstractSocket on Core::WebSocketClient (core/websocket_client.cpp), as
#   WebProxySocket is one on its transport (mtproto_web_proxy_socket.cpp):
#   "Sec-WebSocket-Protocol: binary", "User-Agent: Pluma", messages of at
#   most 1 MiB, isGoodStartNonce as TcpSocket's, debugPostfix "_edge". The
#   client answers ping with pong itself (websocket_client.cpp 233-234) and
#   reports every frame (onActivity, 209-211): 45 seconds without one, the
#   connection is dead. Its callbacks come from inside its socket's signals,
#   so the events go in the queue, as TcpSocket's do.
# - core/websocket_client.{h,cpp}: the upgrade request (sendUpgradeRequest,
#   76-97) sends no User-Agent; a userAgent of the client's adds one, and the
#   other users of the client (webauthn, wallet) leave it empty.
# - mtproto/details/mtproto_edge_route.{h,cpp}, new: the list of the build;
#   pluma_edge of help.getAppConfig ({"v":1,"ws":[...],"order":[...],
#   "sticky_s":1800}), taken in AppConfig::refresh (main_app_config.cpp
#   323-367) and kept in tdata/pluma_edge for the next start (a value that is
#   not valid, or none, is the build's list again); "the edges go first
#   until", in memory alone.
# - mtproto/connection_tcp.cpp (connectToServer, 535-541): an edge's address
#   in the place of the IP address takes an EdgeSocket, never with a proxy.
# - mtproto/session_private.{h,cpp}: connectToServer (1011-1114) adds a test
#   connection for every edge after the direct addresses (1059-1075) to
#   datacenter 1, unless a proxy is on (it takes the edges' place as it takes
#   the direct path's). appendTestConnection (203-205) gives the direct
#   addresses upstream's priorities above the edges, and the edges theirs in
#   the order of the list; while the edges go first, the other way round.
#   tdesktop takes the first connection that answers its fake req_pq and
#   waits 2 seconds (kWaitForBetterTimeout, 34) for one of a higher priority
#   (onConnected, 2369-2402; confirmBestConnection, 2416-2438). An edge chosen
#   while the direct path went first, or freezes of two direct connections
#   in a row, put the edges first for sticky_s; then the direct path is
#   tried first again at the next connection. A freeze of the connection in
#   use: a request sent on it (onSentSome, 1136) and no byte back (onReceived-
#   Some, 1159) for 15 seconds, or until tdesktop drops it for that silence
#   itself (waitReceivedFailed, 1214-1236; 4 to 64 seconds by the size of the
#   request), whichever comes first. Two freezes within 10 minutes are a
#   row: a path that freezes after its first kilobytes (task 092) answers
#   the handshake of every new connection and, while the app is idle, its
#   requests for a minute or more, so neither the bytes nor the time of a
#   connection that works ends a row. The second freeze in a row reconnects
#   at once.
EDGE_ROUTE = SOURCES + "/mtproto/details/mtproto_edge_route.cpp"
EDGE_ROUTE_H = SOURCES + "/mtproto/details/mtproto_edge_route.h"
EDGE_SOCKET = SOURCES + "/mtproto/details/mtproto_edge_socket.cpp"
EDGE_SOCKET_H = SOURCES + "/mtproto/details/mtproto_edge_socket.h"
CONNECTION_TCP = SOURCES + "/mtproto/connection_tcp.cpp"
SESSION_PRIVATE_H = SOURCES + "/mtproto/session_private.h"
WEBSOCKET_CLIENT = SOURCES + "/core/websocket_client.cpp"
WEBSOCKET_CLIENT_H = SOURCES + "/core/websocket_client.h"
MAIN_APP_CONFIG = SOURCES + "/main/main_app_config.cpp"
MAX_EDGES = 4
# PLUMA_EDGE_WS_URLS: wss://, a host name (TLS checks the name), an optional
# port, a path.
EDGE_URL = re.compile(r"wss://(?P<host>[a-z0-9.-]+)(?::(?P<port>[0-9]{1,5}))?(?P<path>/[A-Za-z0-9._~/-]*)")
EDGE_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
EDGE_BUILT_IN_MARK = "//BUILT-IN EDGES\n"

EDGE_ROUTE_HEADER = """\
/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "scheme.h"

#include <QtCore/QJsonValue>

namespace MTP::details {

// The edges of the Pluma server (task 109 of the server repository): its
// MTProto over WebSocket in TLS through a CDN, wss://<edge>/apiws, for
// where the direct address is blocked or freezes. They are the last
// addresses of datacenter 1, in the order of their list, unless the
// server's pluma_edge puts them first, or the direct path failed and they
// go first for its sticky_s. No proxy of the user's takes them.

// The datacenter the edges lead to.
inline constexpr auto kEdgeDcId = 1;
inline constexpr auto kMaxEdges = 4;

struct EdgePlan {
\tstd::vector<QString> urls;
\tbool first = false;

\t// While the probes of task 113 choose: the paths to connect through,
\t// best first, PathDirect() or an edge's URL; the paths not there are
\t// kept out of the race in this network. Empty: urls and first decide.
\tstd::vector<QString> order;
};

// Any thread: the edges for a connection to datacenter 1 now.
[[nodiscard]] EdgePlan EdgeCurrentPlan();

// Any thread: a connection went through an edge while the direct path went
// first, or the direct path froze; the edges go first for sticky_s, and
// then the direct path is tried first again.
void EdgeTakeOver();

// Main thread: the pluma_edge value of help.getAppConfig, nullptr when the
// key is not there. The last value accepted is kept in tdata/pluma_edge;
// without one, or with a value that is not valid, the build's own list.
void EdgeApplyAppConfig(const MTPJSONValue *value);

// An address of the edges' in the place of an IP address.
[[nodiscard]] bool IsEdgeAddress(const QString &address);

// A value of the app config as JSON.
[[nodiscard]] QJsonValue EdgeJson(const MTPJSONValue &value);

// The priorities of the test connections of SessionPrivate: upstream gives
// the direct addresses 0 to 4; the edges go below them in the order of
// their list, or above them while they go first.
[[nodiscard]] inline int EdgePriority(int index, bool first) {
\treturn (first ? 5 : 0) + (kMaxEdges - 1 - index);
}
[[nodiscard]] inline int DirectPriority(int upstream, bool edgesFirst) {
\treturn upstream + (edgesFirst ? 0 : kMaxEdges);
}

// While the probes of task 113 choose: the paths of EdgePlan::order in
// bands of 5 for upstream's 0 to 4 of the direct addresses, the first of
// the order highest; an edge is at the bottom of its band.
[[nodiscard]] inline int PathPriority(int rank, int count, int upstream) {
\treturn (count - rank) * 5 + upstream;
}

} // namespace MTP::details
"""

EDGE_ROUTE_SOURCE = """\
/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "mtproto/details/mtproto_edge_route.h"

#include "mtproto/details/mtproto_path_select.h"
#include "settings.h"

#include <QtCore/QJsonArray>
#include <QtCore/QJsonDocument>
#include <QtCore/QJsonObject>
#include <QtCore/QSaveFile>
#include <QtCore/QUrl>

#include <array>
#include <cmath>
#include <mutex>

namespace MTP::details {
namespace {

constexpr auto kStickyDefault = 1800 * crl::time(1000);
constexpr auto kStickyMin = 60;
constexpr auto kStickyMax = 86400;
constexpr auto kMaxFileSize = 4096;

struct EdgeConfig {
\tstd::vector<QString> urls;
\tbool first = false;
\tcrl::time sticky = kStickyDefault;

\tfriend inline bool operator==(
\t\tconst EdgeConfig &,
\t\tconst EdgeConfig &) = default;
};

struct State {
\tstd::mutex mutex;
\tbool loaded = false;
\tstd::optional<EdgeConfig> received;
\tcrl::time firstUntil = 0;
};

// The edges of the build (PLUMA_EDGE_WS_URLS of the repository).
[[nodiscard]] const EdgeConfig &BuiltIn() {
\tstatic const auto result = EdgeConfig{
\t\t.urls = {
//BUILT-IN EDGES
\t\t},
\t\t.first = false, // The direct path first.
\t\t.sticky = kStickyDefault,
\t};
\treturn result;
}

[[nodiscard]] State &Global() {
\tstatic State result;
\treturn result;
}

[[nodiscard]] QString FilePath() {
\treturn cWorkingDir() + u"tdata/pluma_edge"_q;
}

// The server in the network of the client (task 173), without TLS: MTProto
// is encrypted and knows the server by its key, as at the direct address.
[[nodiscard]] bool IsPrivateAddress(const QString &host) {
\tconst auto parts = host.split('.');
\tif (parts.size() != 4) {
\t\treturn false;
\t}
\tauto bytes = std::array<uint, 4>();
\tfor (auto i = 0; i != 4; ++i) {
\t\tauto ok = false;
\t\tbytes[i] = parts[i].toUInt(&ok);
\t\tif (!ok || bytes[i] > 255) {
\t\t\treturn false;
\t\t}
\t}
\treturn (bytes[0] == 10)
\t\t|| (bytes[0] == 172 && bytes[1] >= 16 && bytes[1] < 32)
\t\t|| (bytes[0] == 192 && bytes[1] == 168);
}

[[nodiscard]] bool IsEdgeUrl(const QString &text) {
\tif (!IsEdgeAddress(text)) {
\t\treturn false;
\t}
\tconst auto url = QUrl(text, QUrl::StrictMode);
\tif (url.scheme() == u"ws"_q
\t\t&& (url.port() <= 0 || !IsPrivateAddress(url.host()))) {
\t\treturn false;
\t}
\treturn url.isValid()
\t\t&& !url.host().isEmpty()
\t\t&& url.userInfo().isEmpty()
\t\t&& url.path().startsWith('/')
\t\t&& !url.hasQuery()
\t\t&& !url.hasFragment();
}

// {"v":1,"ws":["wss://<edge>/apiws"],"order":["direct","edge"],
// "sticky_s":1800}: from 1 to 4 different addresses, the order either way,
// sticky_s from 60 to 86400 seconds.
[[nodiscard]] std::optional<EdgeConfig> Parse(const QJsonObject &object) {
\tconst auto version = object.value(u"v"_q);
\tconst auto ws = object.value(u"ws"_q);
\tconst auto order = object.value(u"order"_q).toArray();
\tconst auto sticky = object.value(u"sticky_s"_q);
\tif (!version.isDouble()
\t\t|| version.toDouble() != 1.
\t\t|| !ws.isArray()
\t\t|| ws.toArray().isEmpty()
\t\t|| ws.toArray().size() > kMaxEdges
\t\t|| order.size() != 2
\t\t|| !sticky.isDouble()) {
\t\treturn std::nullopt;
\t}
\tauto result = EdgeConfig();
\tfor (const auto &entry : ws.toArray()) {
\t\tconst auto url = entry.toString();
\t\tif (!entry.isString()
\t\t\t|| !IsEdgeUrl(url)
\t\t\t|| ranges::contains(result.urls, url)) {
\t\t\treturn std::nullopt;
\t\t}
\t\tresult.urls.push_back(url);
\t}
\tconst auto first = order[0].toString();
\tconst auto second = order[1].toString();
\tif (first == u"edge"_q && second == u"direct"_q) {
\t\tresult.first = true;
\t} else if (first != u"direct"_q || second != u"edge"_q) {
\t\treturn std::nullopt;
\t}
\tconst auto seconds = sticky.toDouble();
\tif (seconds != std::floor(seconds)
\t\t|| seconds < kStickyMin
\t\t|| seconds > kStickyMax) {
\t\treturn std::nullopt;
\t}
\tresult.sticky = crl::time(seconds) * 1000;
\treturn result;
}

[[nodiscard]] QJsonValue ToJson(const MTPJSONValue &value) {
\treturn value.match([](const MTPDjsonNull &) {
\t\treturn QJsonValue();
\t}, [](const MTPDjsonBool &data) {
\t\treturn QJsonValue(mtpIsTrue(data.vvalue()));
\t}, [](const MTPDjsonNumber &data) {
\t\treturn QJsonValue(data.vvalue().v);
\t}, [](const MTPDjsonString &data) {
\t\treturn QJsonValue(qs(data.vvalue()));
\t}, [](const MTPDjsonArray &data) {
\t\tauto result = QJsonArray();
\t\tfor (const auto &entry : data.vvalue().v) {
\t\t\tresult.push_back(ToJson(entry));
\t\t}
\t\treturn QJsonValue(result);
\t}, [](const MTPDjsonObject &data) {
\t\tauto result = QJsonObject();
\t\tfor (const auto &entry : data.vvalue().v) {
\t\t\tentry.match([&](const MTPDjsonObjectValue &pair) {
\t\t\t\tresult.insert(qs(pair.vkey()), ToJson(pair.vvalue()));
\t\t\t});
\t\t}
\t\treturn QJsonValue(result);
\t});
}

// Under the mutex: the value kept from the last run, read once.
void LoadOnce(State &state) {
\tif (state.loaded) {
\t\treturn;
\t}
\tstate.loaded = true;
\tauto file = QFile(FilePath());
\tif (!file.open(QIODevice::ReadOnly)) {
\t\treturn;
\t}
\tconst auto document = QJsonDocument::fromJson(file.read(kMaxFileSize));
\tif (document.isObject()) {
\t\tstate.received = Parse(document.object());
\t}
}

[[nodiscard]] const EdgeConfig &Current(const State &state) {
\treturn state.received ? *state.received : BuiltIn();
}

void Save(const QByteArray &serialized) {
\tif (serialized.isEmpty()) {
\t\tQFile::remove(FilePath());
\t\treturn;
\t}
\tauto file = QSaveFile(FilePath());
\tif (!file.open(QIODevice::WriteOnly)
\t\t|| file.write(serialized) != serialized.size()
\t\t|| !file.commit()) {
\t\tLOG(("MTP Error: could not keep the edges of the app config."));
\t}
}

} // namespace

EdgePlan EdgeCurrentPlan() {
\tauto result = EdgePlan();
\tauto edgesFirst = false;
\t{
\t\tauto &state = Global();
\t\tconst auto lock = std::lock_guard(state.mutex);
\t\tLoadOnce(state);
\t\tif (state.firstUntil && crl::now() >= state.firstUntil) {
\t\t\tstate.firstUntil = 0;
\t\t\tLOG(("MTP Info: the direct path goes first again."));
\t\t}
\t\tconst auto &config = Current(state);
\t\tresult = EdgePlan{
\t\t\t.urls = config.urls,
\t\t\t.first = config.first || (state.firstUntil != 0),
\t\t};
\t\tedgesFirst = config.first;
\t}
\t// The probes of task 113 order the paths by the server's order and the
\t// memory of this network; "the edges go first until" is not theirs.
\tif (!result.urls.empty()) {
\t\tresult.order = PathOrder(result.urls, edgesFirst);
\t}
\treturn result;
}

void EdgeTakeOver() {
\tauto &state = Global();
\tconst auto lock = std::lock_guard(state.mutex);
\tLoadOnce(state);
\tconst auto &config = Current(state);
\tif (config.first || state.firstUntil) {
\t\treturn;
\t}
\tstate.firstUntil = std::max(crl::now() + config.sticky, crl::time(1));
\tLOG(("MTP Info: the edges go first for %1 s."
\t\t).arg(config.sticky / crl::time(1000)));
}

void EdgeApplyAppConfig(const MTPJSONValue *value) {
\tauto parsed = std::optional<EdgeConfig>();
\tauto serialized = QByteArray();
\tif (value) {
\t\tconst auto json = ToJson(*value);
\t\tif (json.isObject()) {
\t\t\tparsed = Parse(json.toObject());
\t\t}
\t\tif (parsed) {
\t\t\tserialized = QJsonDocument(
\t\t\t\tjson.toObject()).toJson(QJsonDocument::Compact);
\t\t} else {
\t\t\tLOG(("API Error: pluma_edge of the app config is not valid."));
\t\t}
\t}
\tauto &state = Global();
\t{
\t\tconst auto lock = std::lock_guard(state.mutex);
\t\tif (state.loaded && state.received == parsed) {
\t\t\treturn;
\t\t}
\t\tstate.loaded = true;
\t\tstate.received = std::move(parsed);
\t}
\tSave(serialized);
}

bool IsEdgeAddress(const QString &address) {
\treturn address.startsWith(u"wss://"_q)
\t\t|| address.startsWith(u"ws://"_q);
}

QJsonValue EdgeJson(const MTPJSONValue &value) {
\treturn ToJson(value);
}

} // namespace MTP::details
"""

EDGE_SOCKET_HEADER = """\
/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "mtproto/details/mtproto_abstract_socket.h"
#include "base/timer.h"

#include <QtCore/QByteArray>

namespace Core {
class WebSocketClient;
} // namespace Core

namespace MTP::details {

// A connection to datacenter 1 through an edge of the Pluma server (task
// 109 of the server repository): the bytes of the TCP transport, the
// obfuscated header first, in binary messages of wss://<edge>/apiws.
class EdgeSocket final : public AbstractSocket {
public:
\texplicit EdgeSocket(not_null<QThread*> thread);
\t~EdgeSocket();

\t// The address is the edge's wss:// URL; the port is used when it names
\t// none.
\tvoid connectToHost(const QString &address, int port) override;
\tbool isGoodStartNonce(bytes::const_span nonce) override;
\tvoid timedOut() override;
\tbool isConnected() override;
\tbool hasBytesAvailable() override;
\tint64 read(bytes::span buffer) override;
\tvoid write(bytes::const_span prefix, bytes::const_span buffer) override;

\tint32 debugState() override;
\tQString debugPostfix() const override;

private:
\tenum class State {
\t\tNotConnected,
\t\tConnecting,
\t\tConnected,
\t\tClosed,
\t};

\tvoid clientConnected();
\tvoid clientData(const QByteArray &data);
\tvoid clientClosed();
\tvoid silent();
\tvoid fail();
\tvoid closeClient();

\tstd::unique_ptr<Core::WebSocketClient> _client;
\tbase::Timer _silence;
\tQByteArray _incoming;
\tint _incomingOffset = 0;
\tState _state = State::NotConnected;
\tbool _readyReadQueued = false;

};

} // namespace MTP::details
"""

EDGE_SOCKET_SOURCE = """\
/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "mtproto/details/mtproto_edge_socket.h"

#include "core/websocket_client.h"
#include "base/invoke_queued.h"

#include <QtCore/QtEndian>
#include <QtCore/QUrl>

namespace MTP::details {
namespace {

// The server pings every 20 seconds; nothing at all for this long is a
// dead connection.
constexpr auto kSilenceTimeout = 45 * crl::time(1000);

// The largest binary message sent.
constexpr auto kMaxMessageSize = 1024 * 1024;

} // namespace

EdgeSocket::EdgeSocket(not_null<QThread*> thread)
: AbstractSocket(thread)
, _silence(thread, [=] { silent(); }) {
}

EdgeSocket::~EdgeSocket() {
\tcloseClient();
}

void EdgeSocket::connectToHost(const QString &address, int port) {
\tExpects(_state == State::NotConnected);

\t_state = State::Connecting;
\tconst auto url = QUrl(address);
\t_client = std::make_unique<Core::WebSocketClient>();
\t_client->userAgent = u"Pluma"_q;
\t_client->plain = (url.scheme() == u"ws"_q);
\t_client->onConnected = [=] {
\t\tclientConnected();
\t};
\t_client->onBinary = [=](QByteArray data) {
\t\tclientData(data);
\t};
\t_client->onClosed = [=] {
\t\tclientClosed();
\t};
\t_client->onActivity = [=] {
\t\t_silence.callOnce(kSilenceTimeout);
\t};
\t_client->connectTo(
\t\turl.host(),
\t\turl.port(port),
\t\turl.path(QUrl::FullyEncoded),
\t\tu"binary"_q);
}

bool EdgeSocket::isGoodStartNonce(bytes::const_span nonce) {
\tExpects(nonce.size() >= 2 * sizeof(uint32));

\tconst auto bytes = nonce.data();
\tconst auto zero = gsl::to_integer<uchar>(nonce.front());
\tconst auto first = qFromUnaligned<uint32>(bytes);
\tconst auto second = qFromUnaligned<uint32>(bytes + sizeof(uint32));
\treturn (zero != 0xEFU)
\t\t&& (first != 0x44414548U)
\t\t&& (first != 0x54534F50U)
\t\t&& (first != 0x20544547U)
\t\t&& (first != 0xEEEEEEEEU)
\t\t&& (first != 0xDDDDDDDDU)
\t\t&& (first != 0x02010316U)
\t\t&& (second != 0x00000000U);
}

void EdgeSocket::timedOut() {
}

bool EdgeSocket::isConnected() {
\treturn (_state == State::Connected);
}

bool EdgeSocket::hasBytesAvailable() {
\treturn (_incomingOffset < _incoming.size());
}

int64 EdgeSocket::read(bytes::span buffer) {
\tconst auto available = _incoming.size() - _incomingOffset;
\tif (available <= 0) {
\t\treturn 0;
\t}
\tconst auto count = int(std::min<std::size_t>(available, buffer.size()));
\tif (!count) {
\t\treturn 0;
\t}
\tbytes::copy(
\t\tbuffer,
\t\tbytes::make_span(_incoming).subspan(_incomingOffset, count));
\t_incomingOffset += count;
\tif (_incomingOffset == _incoming.size()) {
\t\t_incoming.clear();
\t\t_incomingOffset = 0;
\t} else if (_incomingOffset >= 64 * 1024
\t\t&& _incomingOffset >= _incoming.size() / 2) {
\t\t_incoming.remove(0, _incomingOffset);
\t\t_incomingOffset = 0;
\t}
\treturn count;
}

void EdgeSocket::write(bytes::const_span prefix, bytes::const_span buffer) {
\tExpects(!buffer.empty());

\tif (_state != State::Connected) {
\t\treturn;
\t}
\tauto data = QByteArray(
\t\tint(prefix.size() + buffer.size()),
\t\tQt::Uninitialized);
\tif (!prefix.empty()) {
\t\tmemcpy(data.data(), prefix.data(), prefix.size());
\t}
\tmemcpy(data.data() + prefix.size(), buffer.data(), buffer.size());
\tif (data.size() <= kMaxMessageSize) {
\t\t_client->sendBinary(data);
\t\treturn;
\t}
\tfor (auto offset = 0; offset < data.size(); offset += kMaxMessageSize) {
\t\t_client->sendBinary(data.mid(offset, kMaxMessageSize));
\t}
}

int32 EdgeSocket::debugState() {
\treturn int32(_state);
}

QString EdgeSocket::debugPostfix() const {
\treturn u"_edge"_q;
}

// The client calls back from inside its socket's signals: what follows
// may destroy this socket, so it goes in the queue (as TcpSocket's does).
void EdgeSocket::clientConnected() {
\tif (_state != State::Connecting) {
\t\treturn;
\t}
\t_state = State::Connected;
\t_silence.callOnce(kSilenceTimeout);
\tInvokeQueued(this, [=] {
\t\t_connected.fire({});
\t});
}

void EdgeSocket::clientData(const QByteArray &data) {
\tif (_state != State::Connected || data.isEmpty()) {
\t\treturn;
\t}
\t_incoming.append(data);
\tif (!_readyReadQueued) {
\t\t_readyReadQueued = true;
\t\tInvokeQueued(this, [=] {
\t\t\t_readyReadQueued = false;
\t\t\t_readyRead.fire({});
\t\t});
\t}
}

void EdgeSocket::clientClosed() {
\tif (_state == State::Closed) {
\t\treturn;
\t}
\tDEBUG_LOG(("Socket %1 Error: the edge closed the connection."
\t\t).arg(_debugId));
\tfail();
}

void EdgeSocket::silent() {
\tif (_state != State::Connected) {
\t\treturn;
\t}
\tDEBUG_LOG(("Socket %1 Error: nothing from the edge for %2 ms."
\t\t).arg(_debugId
\t\t).arg(kSilenceTimeout));
\tcloseClient();
\tfail();
}

void EdgeSocket::fail() {
\t_state = State::Closed;
\t_silence.cancel();
\tInvokeQueued(this, [=] {
\t\t_error.fire({});
\t});
}

void EdgeSocket::closeClient() {
\tif (const auto client = base::take(_client)) {
\t\tclient->onConnected = nullptr;
\t\tclient->onBinary = nullptr;
\t\tclient->onClosed = nullptr;
\t\tclient->onActivity = nullptr;
\t\tclient->close();
\t}
}

} // namespace MTP::details
"""


def edge_route_source(urls):
    """mtproto_edge_route.cpp with the edges of the build."""
    return EDGE_ROUTE_SOURCE.replace(EDGE_BUILT_IN_MARK, "".join(f'\t\t\tu"{url}"_q,\n' for url in urls))


EDGE_FILES = ((EDGE_ROUTE_H, lambda c: EDGE_ROUTE_HEADER), (EDGE_ROUTE, lambda c: edge_route_source(c.edge_urls)),
              (EDGE_SOCKET_H, lambda c: EDGE_SOCKET_HEADER), (EDGE_SOCKET, lambda c: EDGE_SOCKET_SOURCE))

EDGE_EDITS = (
    (WEBSOCKET_CLIENT_H,
     "\tstd::function<void()> onClosed;\n"
     "\tstd::function<void()> onActivity;\n",
     "\tstd::function<void()> onClosed;\n"
     "\tstd::function<void()> onActivity;\n"
     "\n"
     "\t// pluma: the User-Agent of the upgrade request, none when empty (the\n"
     "\t// edges of task 109).\n"
     "\tQString userAgent;\n"
     "\n"
     "\t// pluma: no TLS, for the server in the local network (task 173).\n"
     "\tbool plain = false;\n"),
    (WEBSOCKET_CLIENT,
     "\tconnect(&_socket, &QSslSocket::readyRead, this, [=] {\n",
     "\tconnect(&_socket, &QSslSocket::connected, this, [=] {\n"
     "\t\tif (plain) { // pluma: task 173\n"
     "\t\t\tonSslConnected();\n"
     "\t\t}\n"
     "\t});\n"
     "\tconnect(&_socket, &QSslSocket::readyRead, this, [=] {\n"),
    (WEBSOCKET_CLIENT,
     "\t_socket.connectToHostEncrypted(host, quint16(port));\n",
     "\tif (plain) { // pluma: task 173\n"
     "\t\t_socket.connectToHost(host, quint16(port));\n"
     "\t\treturn;\n"
     "\t}\n"
     "\t_socket.connectToHostEncrypted(host, quint16(port));\n"),
    (WEBSOCKET_CLIENT,
     "\tif (!_subprotocol.isEmpty()) {\n"
     "\t\trequest += u\"Sec-WebSocket-Protocol: \"_q + _subprotocol + u\"\\r\\n\"_q;\n"
     "\t}\n"
     "\trequest += u\"\\r\\n\"_q;\n",
     "\tif (!_subprotocol.isEmpty()) {\n"
     "\t\trequest += u\"Sec-WebSocket-Protocol: \"_q + _subprotocol + u\"\\r\\n\"_q;\n"
     "\t}\n"
     "\tif (!userAgent.isEmpty()) { // pluma: the edges of task 109\n"
     "\t\trequest += u\"User-Agent: \"_q + userAgent + u\"\\r\\n\"_q;\n"
     "\t}\n"
     "\trequest += u\"\\r\\n\"_q;\n"),
    (CONNECTION_TCP,
     "#include \"mtproto/details/mtproto_web_proxy_socket.h\"\n",
     "#include \"mtproto/details/mtproto_edge_route.h\"\n"
     "#include \"mtproto/details/mtproto_edge_socket.h\"\n"
     "#include \"mtproto/details/mtproto_web_proxy_socket.h\"\n"),
    (CONNECTION_TCP,
     "\t_socket = (_proxy.type == ProxyData::Type::Web)\n"
     "\t\t? std::make_unique<WebProxySocket>(thread(), _proxy)\n"
     "\t\t: AbstractSocket::Create(\n",
     "\t_socket = (_proxy.type == ProxyData::Type::Web)\n"
     "\t\t? std::make_unique<WebProxySocket>(thread(), _proxy)\n"
     "\t\t// pluma: an edge of the Pluma server (task 109), never through a\n"
     "\t\t// proxy.\n"
     "\t\t: (_proxy.type == ProxyData::Type::None && IsEdgeAddress(address))\n"
     "\t\t? std::make_unique<EdgeSocket>(thread())\n"
     "\t\t: AbstractSocket::Create(\n"),
    (SESSION_PRIVATE_H,
     "#include \"base/timer.h\"\n",
     "#include \"mtproto/details/mtproto_edge_route.h\"\n"
     "#include \"mtproto/details/mtproto_path_select.h\"\n"
     "#include \"base/timer.h\"\n"),
    (SESSION_PRIVATE_H,
     "\tstruct TestConnection {\n"
     "\t\tConnectionPointer data;\n"
     "\t\tint priority = 0;\n"
     "\t};\n",
     "\tstruct TestConnection {\n"
     "\t\tConnectionPointer data;\n"
     "\t\tint priority = 0;\n"
     "\t\t// pluma: the edge's URL, empty for the direct path (tasks 109, 113).\n"
     "\t\tQString edge;\n"
     "\t};\n"),
    (SESSION_PRIVATE_H,
     "\tvoid waitBetterFailed();\n",
     "\tvoid waitBetterFailed();\n"
     "\tvoid connectionChosen(const QString &edge); // pluma: tasks 109, 113\n"
     "\tbool directFroze(); // pluma: task 109\n"
     "\tvoid directSilenceFailed(); // pluma: task 109\n"),
    (SESSION_PRIVATE_H,
     "\tcrl::time _bindMessageSent = 0;\n"
     "\n"
     "};\n",
     "\tcrl::time _bindMessageSent = 0;\n"
     "\n"
     "\t// pluma: the edges of the Pluma server (task 109).\n"
     "\tEdgePlan _edges;\n"
     "\tbool _throughEdge = false;\n"
     "\tbase::Timer _directSilenceTimer;\n"
     "\tcrl::time _directFrozeAt = 0;\n"
     "\tint _directFreezes = 0;\n"
     "\tbool _directFrozen = false;\n"
     "\n"
     "\t// pluma: the probes of the paths to datacenter 1, of its main session\n"
     "\t// (task 113).\n"
     "\tstd::unique_ptr<PathProber> _pathProber;\n"
     "\n"
     "};\n"),
    (SESSION_PRIVATE,
     "constexpr auto kFastRequestDuration = crl::time(500);\n",
     "constexpr auto kFastRequestDuration = crl::time(500);\n"
     "\n"
     "// pluma: a request on the direct connection in use and no byte back for\n"
     "// this long, or until the connection is dropped for it, is a freeze; so\n"
     "// many connections in a row, each freeze within kDirectFreezeRow of the\n"
     "// one before, and the edges go first (task 109).\n"
     "constexpr auto kDirectSilenceTimeout = 15 * crl::time(1000);\n"
     "constexpr auto kDirectFreezesToEdges = 2;\n"
     "constexpr auto kDirectFreezeRow = 10 * 60 * crl::time(1000);\n"),
    (SESSION_PRIVATE,
     ", _reInitGeneration(_sessionData->reInitGeneration()) {\n",
     ", _reInitGeneration(_sessionData->reInitGeneration())\n"
     "// pluma: the freezes of the direct path (task 109).\n"
     ", _directSilenceTimer(thread, [=] { directSilenceFailed(); }) {\n"),
    (SESSION_PRIVATE,
     "\tconst auto priority = (qthelp::is_ipv6(ip) ? (OptionPreferIPv6.value() ? 2 : 0) : 1)\n"
     "\t\t+ (protocol == DcOptions::Variants::Tcp ? 1 : 0)\n"
     "\t\t+ (protocolSecret.empty() ? 0 : 1);\n"
     "\t_testConnections.push_back({\n"
     "\t\tAbstractConnection::Create(\n"
     "\t\t\t_instance,\n"
     "\t\t\tprotocol,\n"
     "\t\t\tthread(),\n"
     "\t\t\tprotocolSecret,\n"
     "\t\t\t_options->proxy),\n"
     "\t\tpriority\n"
     "\t});\n",
     "\t// pluma: the edges of the Pluma server (task 109) in the order of their\n"
     "\t// list, below the direct addresses or, while they go first, above them;\n"
     "\t// while the probes choose (task 113), the paths in their order, and\n"
     "\t// none of the paths kept out of the race in this network.\n"
     "\tconst auto edge = ranges::find(_edges.urls, ip);\n"
     "\tconst auto throughEdge = (edge != end(_edges.urls));\n"
     "\tconst auto upstream = (qthelp::is_ipv6(ip) ? (OptionPreferIPv6.value() ? 2 : 0) : 1)\n"
     "\t\t+ (protocol == DcOptions::Variants::Tcp ? 1 : 0)\n"
     "\t\t+ (protocolSecret.empty() ? 0 : 1);\n"
     "\tconst auto path = ranges::find(\n"
     "\t\t_edges.order,\n"
     "\t\tthroughEdge ? ip : PathDirect());\n"
     "\tif (!_edges.order.empty() && path == end(_edges.order)) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tconst auto priority = !_edges.order.empty()\n"
     "\t\t? PathPriority(\n"
     "\t\t\tint(path - begin(_edges.order)),\n"
     "\t\t\tint(_edges.order.size()),\n"
     "\t\t\tthroughEdge ? 0 : upstream)\n"
     "\t\t: throughEdge\n"
     "\t\t? EdgePriority(int(edge - begin(_edges.urls)), _edges.first)\n"
     "\t\t: DirectPriority(upstream, _edges.first);\n"
     "\t_testConnections.push_back({\n"
     "\t\tAbstractConnection::Create(\n"
     "\t\t\t_instance,\n"
     "\t\t\tprotocol,\n"
     "\t\t\tthread(),\n"
     "\t\t\tprotocolSecret,\n"
     "\t\t\t_options->proxy),\n"
     "\t\tpriority,\n"
     "\t\tthroughEdge ? ip : QString(),\n"
     "\t});\n"),
    (SESSION_PRIVATE,
     "\t_options = std::make_unique<SessionOptions>(_sessionData->options());\n"
     "\n"
     "\tconst auto bareDc = BareDcId(_shiftedDcId);\n",
     "\t_options = std::make_unique<SessionOptions>(_sessionData->options());\n"
     "\n"
     "\tconst auto bareDc = BareDcId(_shiftedDcId);\n"
     "\n"
     "\t// pluma: the edges of the Pluma server (task 109), to datacenter 1 and\n"
     "\t// without a proxy: the user's proxy takes their place as it takes the\n"
     "\t// direct path's.\n"
     "\t_edges = (bareDc == kEdgeDcId\n"
     "\t\t&& _options->proxy.type == ProxyData::Type::None)\n"
     "\t\t? EdgeCurrentPlan()\n"
     "\t\t: EdgePlan();\n"),
    (SESSION_PRIVATE,
     "\t\t\t\t\tappendTestConnection(\n"
     "\t\t\t\t\t\tstatic_cast<Variants::Protocol>(protocol),\n"
     "\t\t\t\t\t\tQString::fromStdString(endpoint.ip),\n"
     "\t\t\t\t\t\tendpoint.port,\n"
     "\t\t\t\t\t\tendpoint.secret);\n"
     "\t\t\t\t}\n"
     "\t\t\t}\n"
     "\t\t}\n"
     "\t}\n"
     "\tif (_testConnections.empty()) {\n",
     "\t\t\t\t\tappendTestConnection(\n"
     "\t\t\t\t\t\tstatic_cast<Variants::Protocol>(protocol),\n"
     "\t\t\t\t\t\tQString::fromStdString(endpoint.ip),\n"
     "\t\t\t\t\t\tendpoint.port,\n"
     "\t\t\t\t\t\tendpoint.secret);\n"
     "\t\t\t\t}\n"
     "\t\t\t}\n"
     "\t\t}\n"
     "\t\t// pluma: the edges of the Pluma server (task 109), the bytes of TCP\n"
     "\t\t// over WebSocket.\n"
     "\t\tfor (const auto &url : _edges.urls) {\n"
     "\t\t\tappendTestConnection(Variants::Tcp, url, 443, {});\n"
     "\t\t}\n"
     "\t}\n"
     "\tif (_testConnections.empty()) {\n"),
    (SESSION_PRIVATE,
     "void SessionPrivate::onSentSome(uint64 size, bool behindUnanswered) {\n"
     "\tif (!_waitForReceivedTimer.isActive()) {\n",
     "void SessionPrivate::onSentSome(uint64 size, bool behindUnanswered) {\n"
     "\t// pluma: on a direct connection, while the edges wait behind it (task\n"
     "\t// 109), the time without a byte back starts with this request.\n"
     "\tif (_connection\n"
     "\t\t&& !_throughEdge\n"
     "\t\t&& !_edges.urls.empty()\n"
     "\t\t&& (!_edges.first || !_edges.order.empty())\n"
     "\t\t&& !_directSilenceTimer.isActive()) {\n"
     "\t\t_directSilenceTimer.callOnce(kDirectSilenceTimeout);\n"
     "\t}\n"
     "\tif (!_waitForReceivedTimer.isActive()) {\n"),
    (SESSION_PRIVATE,
     "void SessionPrivate::onReceivedSome() {\n"
     "\tif (_oldConnection) {\n",
     "void SessionPrivate::onReceivedSome() {\n"
     "\t// pluma: the direct connection in use answers (task 109).\n"
     "\tif (_connection && !_throughEdge) {\n"
     "\t\t_directSilenceTimer.cancel();\n"
     "\t}\n"
     "\tif (_oldConnection) {\n"),
    (SESSION_PRIVATE,
     "\t\tDEBUG_LOG((\"MTP Info: connection through IPv4 succeed.\"));\n"
     "\t\t_waitForBetterTimer.cancel();\n"
     "\t\t_connection = std::move(i->data);\n",
     "\t\tDEBUG_LOG((\"MTP Info: connection through IPv4 succeed.\"));\n"
     "\t\t_waitForBetterTimer.cancel();\n"
     "\t\tconnectionChosen(i->edge); // pluma: task 109\n"
     "\t\t_connection = std::move(i->data);\n"),
    (SESSION_PRIVATE,
     "\tDEBUG_LOG((\"MTP Info: can't connect through better, using %1.\"\n"
     "\t\t).arg(i->data->tag()));\n"
     "\n"
     "\t_connection = std::move(i->data);\n",
     "\tDEBUG_LOG((\"MTP Info: can't connect through better, using %1.\"\n"
     "\t\t).arg(i->data->tag()));\n"
     "\n"
     "\tconnectionChosen(i->edge); // pluma: task 109\n"
     "\t_connection = std::move(i->data);\n"),
    (SESSION_PRIVATE,
     "void SessionPrivate::waitBetterFailed() {\n"
     "\tconfirmBestConnection();\n"
     "}\n",
     "void SessionPrivate::waitBetterFailed() {\n"
     "\tconfirmBestConnection();\n"
     "}\n"
     "\n"
     "// pluma: the edges of the Pluma server (task 109) and the choice of the\n"
     "// path by probes (task 113), which the main session of datacenter 1 runs.\n"
     "void SessionPrivate::connectionChosen(const QString &edge) {\n"
     "\tconst auto throughEdge = !edge.isEmpty();\n"
     "\t_throughEdge = throughEdge;\n"
     "\t_directSilenceTimer.cancel();\n"
     "\t_directFrozen = false;\n"
     "\tif (_shiftedDcId == kEdgeDcId && !_edges.urls.empty()) {\n"
     "\t\tif (!_pathProber) {\n"
     "\t\t\t_pathProber = std::make_unique<PathProber>(_instance, thread());\n"
     "\t\t}\n"
     "\t\t_pathProber->connected(throughEdge ? edge : PathDirect());\n"
     "\t} else {\n"
     "\t\t_pathProber = nullptr;\n"
     "\t}\n"
     "\tif (!throughEdge) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\t_directFreezes = 0;\n"
     "\tif (!_edges.first && _edges.order.empty()) {\n"
     "\t\t// The direct path did not connect in time.\n"
     "\t\tEdgeTakeOver();\n"
     "\t}\n"
     "}\n"
     "\n"
     "// A request on the direct connection in use got no byte back: for the\n"
     "// time of a freeze, or until the connection is dropped for it. Once a\n"
     "// connection; the second connection in a row (within kDirectFreezeRow of\n"
     "// the first) puts the edges first, or, while the probes choose, the best\n"
     "// path that passed one.\n"
     "bool SessionPrivate::directFroze() {\n"
     "\t_directSilenceTimer.cancel();\n"
     "\tif (!_connection\n"
     "\t\t|| _throughEdge\n"
     "\t\t|| _directFrozen\n"
     "\t\t|| _edges.urls.empty()\n"
     "\t\t|| (_edges.first && _edges.order.empty())) {\n"
     "\t\treturn false;\n"
     "\t}\n"
     "\t_directFrozen = true;\n"
     "\tconst auto now = crl::now();\n"
     "\tif (_directFreezes && now - _directFrozeAt > kDirectFreezeRow) {\n"
     "\t\t_directFreezes = 0;\n"
     "\t}\n"
     "\t_directFrozeAt = now;\n"
     "\tif (++_directFreezes < kDirectFreezesToEdges) {\n"
     "\t\tDEBUG_LOG((\"MTP Info: the direct path to %1 froze.\"\n"
     "\t\t\t).arg(_shiftedDcId));\n"
     "\t\treturn false;\n"
     "\t}\n"
     "\tLOG((\"MTP Info: the direct path to %1 froze %2 times in a row.\"\n"
     "\t\t).arg(_shiftedDcId\n"
     "\t\t).arg(kDirectFreezesToEdges));\n"
     "\t_directFreezes = 0;\n"
     "\tif (!PathFroze()) {\n"
     "\t\tEdgeTakeOver();\n"
     "\t}\n"
     "\treturn true;\n"
     "}\n"
     "\n"
     "void SessionPrivate::directSilenceFailed() {\n"
     "\tif (!directFroze()) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tdoDisconnect();\n"
     "\tif (_retryTimer.isActive()) {\n"
     "\t\treturn;\n"
     "\t}\n"
     "\tInvokeQueued(this, [=] { connectToServer(); });\n"
     "}\n"),
    (SESSION_PRIVATE,
     "void SessionPrivate::waitReceivedFailed() {\n"
     "\tExpects(_options != nullptr);\n"
     "\n",
     "void SessionPrivate::waitReceivedFailed() {\n"
     "\tExpects(_options != nullptr);\n"
     "\n"
     "\t// pluma: dropped for its silence, the direct connection froze; the\n"
     "\t// reconnection below takes the edges first after the second (task\n"
     "\t// 109).\n"
     "\tdirectFroze();\n"
     "\n"),
    (MAIN_APP_CONFIG,
     "#include \"main/main_session.h\"\n",
     "#include \"main/main_session.h\"\n"
     "#include \"mtproto/details/mtproto_edge_route.h\"\n"
     "#include \"mtproto/details/mtproto_path_select.h\"\n"),
    (MAIN_APP_CONFIG,
     "\t\t\tupdateIgnoredRestrictionReasons(std::move(was));\n",
     "\t\t\tupdateIgnoredRestrictionReasons(std::move(was));\n"
     "\n"
     "\t\t\t// pluma: the edges of the Pluma server (task 109).\n"
     "\t\t\t// For a client in the network of the server itself they come\n"
     "\t\t\t// in pluma_lan, its local address first (task 173).\n"
     "\t\t\tconst auto lan = _data.find(u\"pluma_lan\"_q);\n"
     "\t\t\tconst auto edge = (lan != end(_data))\n"
     "\t\t\t\t? lan\n"
     "\t\t\t\t: _data.find(u\"pluma_edge\"_q);\n"
     "\t\t\tMTP::details::EdgeApplyAppConfig(\n"
     "\t\t\t\t(edge != end(_data)) ? &edge->second : nullptr);\n"
     "\n"
     "\t\t\t// pluma: the parameters of the path probes (task 113).\n"
     "\t\t\tconst auto probe = _data.find(u\"pluma_probe\"_q);\n"
     "\t\t\tMTP::details::PathApplyAppConfig(\n"
     "\t\t\t\t(probe != end(_data)) ? &probe->second : nullptr);\n"),
    (CMAKE_APP,
     "    mtproto/details/mtproto_web_proxy_socket.cpp\n"
     "    mtproto/details/mtproto_web_proxy_socket.h\n",
     "    mtproto/details/mtproto_edge_route.cpp\n"
     "    mtproto/details/mtproto_edge_route.h\n"
     "    mtproto/details/mtproto_edge_socket.cpp\n"
     "    mtproto/details/mtproto_edge_socket.h\n"
     "    mtproto/details/mtproto_path_rules.h\n"
     "    mtproto/details/mtproto_path_select.cpp\n"
     "    mtproto/details/mtproto_path_select.h\n"
     "    mtproto/details/mtproto_web_proxy_socket.cpp\n"
     "    mtproto/details/mtproto_web_proxy_socket.h\n"),
)

# What the edits leave, each exactly so many times: another socket, another
# test connection, another reader of pluma_edge or a lost choice stops the
# patch until it is read.
EDGE_GUARDS = (
    (CONNECTION_TCP, "std::make_unique<EdgeSocket>(", 1),
    (CONNECTION_TCP, "IsEdgeAddress(", 1),
    (SESSION_PRIVATE, "appendTestConnection(", 4),
    (SESSION_PRIVATE, "EdgeCurrentPlan()", 1),
    (SESSION_PRIVATE, "EdgeTakeOver();", 2),
    (SESSION_PRIVATE, "connectionChosen(", 3),
    (SESSION_PRIVATE, "directFroze()", 3),
    (SESSION_PRIVATE, "_connection = std::move(", 2),
    (SESSION_PRIVATE, "EdgePriority(", 1),
    (SESSION_PRIVATE, "DirectPriority(", 1),
    (WEBSOCKET_CLIENT, "User-Agent", 1),
    (MAIN_APP_CONFIG, "u\"pluma_edge\"_q", 1),
    (MAIN_APP_CONFIG, "EdgeApplyAppConfig(", 1),
    (CMAKE_APP, "mtproto/details/mtproto_edge_", 4),
)
# The priorities of mtproto_edge_route.h, read back: the edges below every
# direct address of upstream's 0 to 4 by default, above them while they go
# first, each in the order of the list.
EDGE_PRIORITY = re.compile(r"return \(first \? (\d+) : (\d+)\) \+ \(kMaxEdges - 1 - index\);\n")
DIRECT_PRIORITY = re.compile(r"return upstream \+ \(edgesFirst \? (\d+) : kMaxEdges\);\n")
EDGE_DEFAULT_ORDER = "\t\t.first = false, // The direct path first.\n"


def parse_edge_urls(text):
    """PLUMA_EDGE_WS_URLS: from 1 to 4 addresses wss://<host>[:port]/<path>,
    by commas, in the order the app tries them; empty, the build has no
    edges."""
    if not text.strip():
        return ()
    urls = tuple(url.strip() for url in text.split(","))
    if len(urls) > MAX_EDGES:
        raise PatchError(f"PLUMA_EDGE_WS_URLS: {len(urls)} edges, at most {MAX_EDGES}")
    for url in urls:
        m = EDGE_URL.fullmatch(url)
        if not m:
            raise PatchError(f"PLUMA_EDGE_WS_URLS: {url!r} is not wss://<host>/<path>")
        host, port = m.group("host"), m.group("port")
        labels = host.split(".")
        if len(labels) < 2 or not all(EDGE_LABEL.fullmatch(label) for label in labels) or not re.search("[a-z]", labels[-1]):
            raise PatchError(f"PLUMA_EDGE_WS_URLS: {host!r} is not a host name (TLS checks the edge by its name)")
        if EXTERNAL_HOSTS.search(host) or LINK_TME.search(host):
            raise PatchError(f"PLUMA_EDGE_WS_URLS: {host!r} is Telegram's")
        if port is not None and not 0 < int(port) < 65536:
            raise PatchError(f"PLUMA_EDGE_WS_URLS: {url!r}: the port is not a port")
    if len(set(urls)) != len(urls):
        raise PatchError("PLUMA_EDGE_WS_URLS: an edge is there twice")
    return urls


def edges(tree, c):
    """The edges through a CDN (task 109); nothing without PLUMA_EDGE_WS_URLS."""
    if not c.edge_urls:
        return
    for rel, _ in EDGE_FILES:
        if (tree.root / rel).exists():
            raise PatchError(f"{rel}: upstream has a file of this name; the edges (task 109) would replace it")
    for rel, old, new in EDGE_EDITS:
        tree.replace(rel, old, new)
    for rel, text in EDGE_FILES:
        tree.write(rel, text(c))


def check_edge_priorities(header):
    """The priorities of the test connections, read back from the header."""
    edge, direct, max_edges = EDGE_PRIORITY.findall(header), DIRECT_PRIORITY.findall(header), \
        re.findall(r"inline constexpr auto kMaxEdges = (\d+);\n", header)
    if len(edge) != 1 or len(direct) != 1 or max_edges != [str(MAX_EDGES)]:
        raise PatchError(f"{EDGE_ROUTE_H}: the priorities of the edges are not where the patch reads them")
    first_base, last_base = (int(x) for x in edge[0])
    direct_first_shift = int(direct[0])
    upstream = range(0, 5)  # appendTestConnection, session_private.cpp 203-205
    for first in (False, True):
        edges_ = [(first_base if first else last_base) + MAX_EDGES - 1 - i for i in range(MAX_EDGES)]
        directs = [p + (direct_first_shift if first else MAX_EDGES) for p in upstream]
        if min(edges_) < 0 or edges_ != sorted(edges_, reverse=True) or len(set(edges_)) != MAX_EDGES:
            raise PatchError(f"{EDGE_ROUTE_H}: the edges do not keep the order of their list")
        if (min(edges_) <= max(directs)) if first else (max(edges_) >= min(directs)):
            raise PatchError(f"{EDGE_ROUTE_H}: the edges are not {'above' if first else 'below'} "
                             "the direct addresses " + ("while they go first" if first else "by default"))


def verify_edges(tree, c):
    if not c.edge_urls:
        for rel, _ in EDGE_FILES:
            if (tree.root / rel).exists():
                raise PatchError(f"{rel}: a build without PLUMA_EDGE_WS_URLS has the edges (task 109)")
        for rel, _, new in EDGE_EDITS:
            if new in tree.read(rel):
                raise PatchError(f"{rel}: a build without PLUMA_EDGE_WS_URLS has the edges (task 109)")
        return
    check_edge_priorities(tree.read(EDGE_ROUTE_H))
    source = tree.read(EDGE_ROUTE)
    built_in = tuple(re.findall(r'^\t\t\tu"([^"]*)"_q,\n', source, re.M))
    if built_in != c.edge_urls or not all(url.startswith("wss://") for url in built_in):
        raise PatchError(f"{EDGE_ROUTE}: the edges of the build are not PLUMA_EDGE_WS_URLS")
    if source.count(EDGE_DEFAULT_ORDER) != 1:
        raise PatchError(f"{EDGE_ROUTE}: the direct path does not go first by default")
    for rel, text in EDGE_FILES:
        if tree.read(rel) != text(c):
            raise PatchError(f"{rel}: not the edges of task 109")
    for rel, old, new in EDGE_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the edit of the edges (task 109) is not there")
    for rel, s, count in EDGE_GUARDS:
        found = tree.read(rel).count(s)
        if found != count:
            raise PatchError(f"{rel}: {found} occurrences of {s!r}, expected {count}; "
                             "another place decides what the edges (task 109) should")
    for rel in tree.sources():
        if rel not in (CONNECTION_TCP, EDGE_SOCKET, EDGE_SOCKET_H) and "EdgeSocket" in tree.scan(rel):
            raise PatchError(f"{rel}: makes a connection through an edge outside the edges (task 109)")


def edges_edited():
    """The upstream files edges() edits."""
    return tuple(dict.fromkeys(rel for rel, _, _ in EDGE_EDITS))


# --- The path to datacenter 1 by probes (task 113) ----------------------------
# The edges of task 109 come to the race beside the direct path, but which
# path a connection takes is decided by a req_pq of a few hundred bytes,
# which also passes a path that freezes after its first ~16 KB (task 092 of
# the server repository): from Russia the app found the edges only after
# two freezes, 25 to 30 seconds, at every start. The gateway answers a
# probe of the size asked (pluma.probe, pluma.probeData; the contract is in
# docs/tasks/113-smart-path-selection.md of the server, "Контракт пробы"),
# and the app chooses the path by such probes (ADR 0073). The sessions
# connect at once in the order of the memory of this network, as before;
# the probes run beside them, on connections of their own. The edits
# (lines of the pinned tdesktop):
# - path-selection/, three new files in mtproto/details: the rules without
#   Qt (mtproto_path_rules.h: pluma_probe, the bytes of the probe and its
#   answer, the outcome, the score, the memory by network, the choice; its
#   test is path-selection/rules_test.cpp, which ci/path_rules_test.py
#   builds and runs), and the selector with the prober
#   (mtproto_path_select.{h,cpp}): the memory in tdata/pluma_edge_paths, the
#   key of the network (the country of pluma_probe and a hash of the kinds
#   and prefixes of the interfaces), the rounds of probes and the switches;
# - mtproto/connection_tcp.{h,cpp}: a connection made to probe its path asks
#   req_pq_multi in place of the fake req_pq (socketConnected, 413-422),
#   and after resPQ (socketPacket, 610-621) gives every packet to the
#   prober instead of the queue; every read (socketRead, 312-316) is timed;
#   sendPathProbe writes pluma.probe as prepareNotSecurePacket lays out an
#   unencrypted message, without the padding inside message_data_length
#   (connection_abstract.h 172-208) the gateway refuses for the probe;
# - mtproto/session_private.cpp: the main session of datacenter 1 makes the
#   prober when it connects (connectionChosen of task 109); onSentSome (1136)
#   and onReceivedSome (1159) feed its watch of requests without an answer,
#   and the sessions of files to datacenter 1 tell it a transfer is going on
#   (isDownloadDcId, isUploadDcId, facade.h 58, 106);
#   the priorities of the test connections (appendTestConnection, 196-214)
#   follow the order of the probes, and the paths kept out of the race in
#   this network are not tried (the edits of task 109, changed with it);
# - mtproto/mtp_instance.cpp: a switch of the path restarts the sessions of
#   datacenter 1 of every account (Instance::Private::restart, 620-627), as
#   a change of the network's reachability restarts them all (335-338);
# - main/main_app_config.cpp: pluma_probe with pluma_edge after every full
#   help.getAppConfig (refresh, 323-367), and the app config asked again
#   when the network changes (the constructor, 27-35);
# - core/application.cpp: updateNonIdle (1434-1439) marks a user who did
#   something; the periodic probes wait for one.
PATH_DIR = pathlib.Path(__file__).resolve().parent.parent / "path-selection"
PATH_RULES_H = SOURCES + "/mtproto/details/mtproto_path_rules.h"
PATH_SELECT_H = SOURCES + "/mtproto/details/mtproto_path_select.h"
PATH_SELECT = SOURCES + "/mtproto/details/mtproto_path_select.cpp"
CONNECTION_TCP_H = SOURCES + "/mtproto/connection_tcp.h"
PATH_FILES = ((PATH_RULES_H, "mtproto_path_rules.h"), (PATH_SELECT_H, "mtproto_path_select.h"),
              (PATH_SELECT, "mtproto_path_select.cpp"))

PATH_EDITS = (
    (CONNECTION_TCP_H,
     "\tQString transport() const override;\n"
     "\tQString tag() const override;\n"
     "\n"
     "\t~TcpConnection();\n",
     "\tQString transport() const override;\n"
     "\tQString tag() const override;\n"
     "\n"
     "\t// pluma: the probe of a path (task 113). Set before connectToServer,\n"
     "\t// the connection asks req_pq_multi in place of the fake req_pq and,\n"
     "\t// once connected() by its resPQ, carries pluma.probe and its answer\n"
     "\t// instead of requests: ready when the socket connects, read with the\n"
     "\t// count of every read off it, packet with every packet after resPQ.\n"
     "\tstruct PathProbe {\n"
     "\t\tFn<void()> ready;\n"
     "\t\tFn<void(int count)> read;\n"
     "\t\tFn<void(bytes::const_span packet)> packet;\n"
     "\t};\n"
     "\tvoid setPathProbe(PathProbe callbacks);\n"
     "\tvoid sendPathProbe(bytes::const_span message);\n"
     "\n"
     "\t~TcpConnection();\n"),
    (CONNECTION_TCP_H,
     "\trpl::lifetime _connectedLifetime;\n"
     "\trpl::lifetime _lifetime;\n"
     "\n"
     "};\n",
     "\trpl::lifetime _connectedLifetime;\n"
     "\trpl::lifetime _lifetime;\n"
     "\n"
     "\tstd::unique_ptr<PathProbe> _pathProbe; // pluma: task 113\n"
     "\n"
     "};\n"),
    (CONNECTION_TCP,
     "#include \"base/qthelp_url.h\"\n",
     "#include \"base/qthelp_url.h\"\n"
     "#include \"base/unixtime.h\"\n"),
    (CONNECTION_TCP,
     "\t\t\taesCtrEncrypt(read, _receiveKey, &_receiveState);\n"
     "\t\t\tCONNECTION_LOG_INFO(u\"Read %1 bytes\"_q.arg(readCount));\n",
     "\t\t\taesCtrEncrypt(read, _receiveKey, &_receiveState);\n"
     "\t\t\tCONNECTION_LOG_INFO(u\"Read %1 bytes\"_q.arg(readCount));\n"
     "\t\t\tif (_pathProbe) { // pluma: the time of every read (task 113)\n"
     "\t\t\t\t_pathProbe->read(int(readCount));\n"
     "\t\t\t}\n"),
    (CONNECTION_TCP,
     "\tauto buffer = preparePQFake(_checkNonce);\n",
     "\t// pluma: a probe of its path asks as the clients that probe do, so\n"
     "\t// that its round trip is theirs (task 113).\n"
     "\tauto buffer = _pathProbe\n"
     "\t\t? prepareNotSecurePacket(\n"
     "\t\t\tMTPReq_pq_multi(_checkNonce),\n"
     "\t\t\tbase::unixtime::mtproto_msg_id())\n"
     "\t\t: preparePQFake(_checkNonce);\n"),
    (CONNECTION_TCP,
     "\t_pingTime = crl::now();\n"
     "\tsendData(std::move(buffer));\n"
     "}\n",
     "\t_pingTime = crl::now();\n"
     "\tsendData(std::move(buffer));\n"
     "\tif (_pathProbe) { // pluma: task 113\n"
     "\t\t_pathProbe->ready();\n"
     "\t}\n"
     "}\n"),
    (CONNECTION_TCP,
     "\t} else if (_status == Status::Ready) {\n"
     "\t\t_receivedQueue.push_back(data);\n"
     "\t\treceivedData();\n",
     "\t} else if (_status == Status::Ready && _pathProbe) {\n"
     "\t\t// pluma: the answer to the probe of the path (task 113).\n"
     "\t\t_pathProbe->packet(bytes::make_span(data));\n"
     "\t} else if (_status == Status::Ready) {\n"
     "\t\t_receivedQueue.push_back(data);\n"
     "\t\treceivedData();\n"),
    (CONNECTION_TCP,
     "TcpConnection::~TcpConnection() = default;\n",
     "// pluma: the probe of a path (task 113).\n"
     "void TcpConnection::setPathProbe(PathProbe callbacks) {\n"
     "\tExpects(_status == Status::Waiting);\n"
     "\tExpects(_socket == nullptr);\n"
     "\n"
     "\t_pathProbe = std::make_unique<PathProbe>(std::move(callbacks));\n"
     "}\n"
     "\n"
     "// The unencrypted message as prepareNotSecurePacket lays it out, but\n"
     "// with message_data_length the exact size of pluma.probe: the gateway\n"
     "// takes no padding inside it.\n"
     "void TcpConnection::sendPathProbe(bytes::const_span message) {\n"
     "\tExpects(_pathProbe != nullptr);\n"
     "\tExpects(_status == Status::Ready);\n"
     "\tExpects(!message.empty() && !(message.size() % sizeof(mtpPrime)));\n"
     "\n"
     "\t// 2 ints of TCP, auth_key_id, msg_id, message_data_length.\n"
     "\tconstexpr auto kPrefixInts = 7;\n"
     "\tconst auto ints = int(message.size() / sizeof(mtpPrime));\n"
     "\tauto buffer = mtpBuffer(kPrefixInts + ints);\n"
     "\tqToUnaligned(base::unixtime::mtproto_msg_id(), &buffer[4]);\n"
     "\tbuffer[6] = mtpPrime(message.size());\n"
     "\tbytes::copy(\n"
     "\t\tbytes::make_span(buffer).subspan(kPrefixInts * sizeof(mtpPrime)),\n"
     "\t\tmessage);\n"
     "\tsendData(std::move(buffer));\n"
     "}\n"
     "\n"
     "TcpConnection::~TcpConnection() = default;\n"),
    (SESSION_PRIVATE,
     "\tif (!_firstSentAt) {\n"
     "\t\t_firstSentAt = crl::now();\n"
     "\t}\n"
     "}\n",
     "\tif (!_firstSentAt) {\n"
     "\t\t_firstSentAt = crl::now();\n"
     "\t}\n"
     "\t// pluma: requests without an answer, and transfers (task 113).\n"
     "\tif (_pathProber) {\n"
     "\t\t_pathProber->sent();\n"
     "\t} else if (BareDcId(_shiftedDcId) == kEdgeDcId\n"
     "\t\t&& (isDownloadDcId(_shiftedDcId) || isUploadDcId(_shiftedDcId))) {\n"
     "\t\tPathFileActivity();\n"
     "\t}\n"
     "}\n"),
    (SESSION_PRIVATE,
     "\t\t_firstSentAt = -1;\n"
     "\t}\n"
     "}\n",
     "\t\t_firstSentAt = -1;\n"
     "\t}\n"
     "\t// pluma: an answer, and transfers (task 113).\n"
     "\tif (_pathProber) {\n"
     "\t\t_pathProber->received();\n"
     "\t} else if (BareDcId(_shiftedDcId) == kEdgeDcId\n"
     "\t\t&& (isDownloadDcId(_shiftedDcId) || isUploadDcId(_shiftedDcId))) {\n"
     "\t\tPathFileActivity();\n"
     "\t}\n"
     "}\n"),
    (INSTANCE,
     "#include \"mtproto/details/mtproto_rsa_public_key.h\"\n",
     "#include \"mtproto/details/mtproto_path_select.h\"\n"
     "#include \"mtproto/details/mtproto_rsa_public_key.h\"\n"),
    (INSTANCE,
     "\t_networkReachability->availableChanges(\n"
     "\t) | rpl::on_next([=](bool available) {\n"
     "\t\trestart();\n"
     "\t}, _lifetime);\n",
     "\t_networkReachability->availableChanges(\n"
     "\t) | rpl::on_next([=](bool available) {\n"
     "\t\trestart();\n"
     "\t}, _lifetime);\n"
     "\n"
     "\t// pluma: the path to datacenter 1 changed (task 113).\n"
     "\tdetails::PathSwitches(\n"
     "\t) | rpl::on_next([=] {\n"
     "\t\trestart(ShiftedDcId(details::kEdgeDcId));\n"
     "\t}, _lifetime);\n"),
    (MAIN_APP_CONFIG,
     "AppConfig::AppConfig(not_null<Account*> account) : _account(account) {\n",
     "AppConfig::AppConfig(not_null<Account*> account) : _account(account) {\n"
     "\t// pluma: another network may be another country, and pluma_edge and\n"
     "\t// pluma_probe of the app config go by it (task 113).\n"
     "\tMTP::details::PathNetworkChanges(\n"
     "\t) | rpl::on_next([=] {\n"
     "\t\trefresh(true);\n"
     "\t}, _lifetime);\n"
     "\n"),
    (APPLICATION,
     "#include \"mtproto/mtproto_dc_options.h\"\n",
     "#include \"mtproto/details/mtproto_path_select.h\"\n"
     "#include \"mtproto/mtproto_dc_options.h\"\n"),
    (APPLICATION,
     "void Application::updateNonIdle() {\n"
     "\t_lastNonIdleTime = crl::now();\n",
     "void Application::updateNonIdle() {\n"
     "\t_lastNonIdleTime = crl::now();\n"
     "\tMTP::details::PathUserActive(); // pluma: task 113\n"),
)

# What the edits leave, each exactly so many times: another reader of
# pluma_probe, another prober, another place that probes or restarts for a
# switch stops the patch until it is read.
PATH_GUARDS = (
    (CONNECTION_TCP, "_pathProbe->", 3),
    (CONNECTION_TCP, "MTPReq_pq_multi(", 1),
    (SESSION_PRIVATE, "PathPriority(", 1),
    (SESSION_PRIVATE, "PathFroze()", 1),
    (SESSION_PRIVATE, "std::make_unique<PathProber>(", 1),
    (SESSION_PRIVATE, "_pathProber->", 3),
    (SESSION_PRIVATE, "PathFileActivity();", 2),
    (INSTANCE, "PathSwitches(", 1),
    (MAIN_APP_CONFIG, "u\"pluma_probe\"_q", 1),
    (MAIN_APP_CONFIG, "PathApplyAppConfig(", 1),
    (MAIN_APP_CONFIG, "PathNetworkChanges(", 1),
    (APPLICATION, "PathUserActive();", 1),
    (CMAKE_APP, "mtproto/details/mtproto_path_", 3),
)
# The protocol of the contract, read back from the rules.
PATH_CONTRACT = ("inline constexpr uint32_t kProbeId = 0x5C316D30U;\n",
                 "inline constexpr uint32_t kProbeDataId = 0x6AB3780BU;\n",
                 "inline constexpr int kChunk = 16384;\n",
                 "inline constexpr int kDownMin = 16384;\n",
                 "inline constexpr int kDownMax = 524288;\n",
                 'inline const std::string kDirect = "direct";\n')
PATH_PRIORITY = re.compile(r"return \(count - rank\) \* (\d+) \+ upstream;\n")


def path_files():
    """The new sources of task 113, as path-selection/ has them."""
    return {rel: (PATH_DIR / name).read_text(encoding="utf-8") for rel, name in PATH_FILES}


def paths(tree, c):
    """The choice of the path by probes (task 113), with the edges of task
    109: nothing without PLUMA_EDGE_WS_URLS, there is one path then."""
    if not c.edge_urls:
        return
    files = path_files()
    for rel in files:
        if (tree.root / rel).exists():
            raise PatchError(f"{rel}: upstream has a file of this name; the probes (task 113) would replace it")
    for rel, old, new in PATH_EDITS:
        tree.replace(rel, old, new)
    for rel, text in files.items():
        tree.write(rel, text)


def check_path_priorities(header):
    """The bands of PathPriority, read back from the header: wide enough for
    upstream's 0 to 4 of the direct addresses, the first of the order
    highest, no band below 0."""
    found = PATH_PRIORITY.findall(header)
    if len(found) != 1 or int(found[0]) < 5:
        raise PatchError(f"{EDGE_ROUTE_H}: the bands of the paths are not where the patch reads them, "
                         "or narrower than upstream's priorities")


def verify_paths(tree, c):
    files = path_files()
    if not c.edge_urls:
        for rel in files:
            if (tree.root / rel).exists():
                raise PatchError(f"{rel}: a build without PLUMA_EDGE_WS_URLS has the probes (task 113)")
        for rel, _, new in PATH_EDITS:
            if new in tree.read(rel):
                raise PatchError(f"{rel}: a build without PLUMA_EDGE_WS_URLS has the probes (task 113)")
        return
    check_path_priorities(tree.read(EDGE_ROUTE_H))
    for rel, text in files.items():
        if tree.read(rel) != text:
            raise PatchError(f"{rel}: not the probes of task 113 (path-selection/)")
    rules = tree.read(PATH_RULES_H)
    for line in PATH_CONTRACT:
        if rules.count(line) != 1:
            raise PatchError(f"{PATH_RULES_H}: {line.strip()!r} is not the contract of the probe (task 113)")
    if re.search(r'^#include [<"](?!(?:algorithm|cmath|cstddef|cstdint|cstring|map|optional|string|vector)>)',
                 rules, re.M):
        raise PatchError(f"{PATH_RULES_H}: includes more than the standard library; its test builds it alone")
    for rel, old, new in PATH_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the edit of the probes (task 113) is not there")
    for rel, s, count in PATH_GUARDS:
        found = tree.read(rel).count(s)
        if found != count:
            raise PatchError(f"{rel}: {found} occurrences of {s!r}, expected {count}; "
                             "another place decides what the probes (task 113) should")
    for rel in tree.sources():
        if rel not in (CONNECTION_TCP, CONNECTION_TCP_H, PATH_SELECT, PATH_SELECT_H) and (
                "setPathProbe(" in tree.scan(rel) or "sendPathProbe(" in tree.scan(rel)):
            raise PatchError(f"{rel}: probes a path outside the probes (task 113)")


def paths_edited():
    """The upstream files paths() edits."""
    return tuple(dict.fromkeys(rel for rel, _, _ in PATH_EDITS))


# --- The location picker on MapLibre (task 112) -------------------------------
# Upstream's picker of a point on the map (Ui::LocationPicker, of the
# attachment menu, a poll's media, a business's address and the editor of
# rich messages) is a page of the app's resources, picker_html, that loads
# Mapbox GL JS 3.4.0 from api.mapbox.com and opens it with
# tdesktop_config_map.maps of the app config as the Mapbox token; without
# that key there is no "Location" (LocationPicker::Available,
# location_picker.cpp 343-351). The Pluma server puts there the address of
# its own maps, https://<host>/<key>, and pluma_maps_styles, the languages of
# their labels (task 112 of the server repository). The edits (lines of the
# pinned tdesktop):
# - the page loads MapLibre GL JS 5.24.0 from the app's resources
#   (location-picker/, MAPLIBRE_FILES; PickerContent, 100-143), and its
#   picker.js (location-picker/picker.js) shows the server's style, light or
#   dark as the app's theme, in the language MapsStyle chooses by the
#   server's rule (docs/ops/maps.md of the server repository);
# - macOS and Linux fetch the server through the page's own address, as
#   upstream fetched Mapbox: lib_webview's dataRequestRedirectHost is the
#   server's host (setupWebview, 406). Windows fetches it directly (the
#   server answers with CORS); lib_webview reads dataRequestRedirectHost on
#   macOS (webview_mac.mm processRedirect) and Linux
#   (webview_linux_http_server.cpp processRedirect) alone, for https
#   without a port, which MapsBase demands;
# - a map that cannot start (MapLibre needs WebGL 2) closes the webview and
#   shows upstream's error of the webview (showWebviewError);
# - the four places that open the picker pass pluma_maps_styles
#   (LocationPickerConfig::mapsStyles); the fifth checks Available() alone.
# The address of a point stays the system's (CLGeocoder on macOS, the
# coordinates on Windows and Linux): the server sends no geo token, and the
# geocoder of Mapbox (current_geo_location.cpp, ResolveLocationAddressGeneric)
# runs only with one. No other source names api.mapbox.com (MAPBOX_HOSTS).
LOCATION_PICKER = SOURCES + "/ui/controls/location_picker.cpp"
LOCATION_PICKER_H = SOURCES + "/ui/controls/location_picker.h"
CREATE_POLL_BOX = SOURCES + "/boxes/create_poll_box.cpp"
BUSINESS_LOCATION = SOURCES + "/settings/business/settings_location.cpp"
GEO_LOCATION = SOURCES + "/core/current_geo_location.cpp"
PICKER_HTML = "Telegram/Resources/picker_html"
PICKER_JS = PICKER_HTML + "/picker.js"
PICKER_QRC = "Telegram/Resources/qrc/telegram/picker.qrc"
# The files of the page in this repository.
PICKER_DIR = pathlib.Path(__file__).resolve().parent.parent / "location-picker"
# Upstream's picker.js, which the patch replaces only while it is this one.
PICKER_JS_UPSTREAM = "32691b345ebdbc3e746a959405a1d35b3c93f3ebe7860681b1d3fc1eb2a694ef"
MAPLIBRE_VERSION = "5.24.0"
# MapLibre GL JS as npm publishes it (location-picker/README.md): the file
# here, its name in the resources of the picker, its SHA-256.
MAPLIBRE_FILES = (
    ("maplibre-gl.js", "maplibre-gl.js", "45a9b07a9189ce56054c620a947ccf41e291e58c95e9b61533b740aaa65ee5cb"),
    ("maplibre-gl.css", "maplibre-gl.css", "ab1e70d59ec40465bae7e7030da2f3ccf28133fd502e62bd598eefbadfd7a732"),
    ("maplibre-gl-LICENSE.txt", "maplibre-gl-license.txt",
     "ee5fc05a0677eaf69601d2c7db0d9ecd6cc27c3abc1d0733bc9ed34707cf8ef2"),
)


def maps_styles_item(indent):
    """The styles of the server in the config of the picker, at the indent of
    the fields around."""
    return (f"{indent}.mapsStyles = appConfig.get<std::vector<QString>>(\n"
            f"{indent}\tu\"pluma_maps_styles\"_q,\n"
            f"{indent}\tstd::vector<QString>()), // pluma: task 112\n")


LOCATION_PICKER_EDITS = (
    (LOCATION_PICKER,
     "#include <QtCore/QJsonValue>\n",
     "#include <QtCore/QJsonValue>\n"
     "#include <QtCore/QUrl> // pluma: the address of the maps (task 112)\n"),
    (LOCATION_PICKER,
     "[[nodiscard]] QSize PickerInnerSize() {\n",
     "// pluma: the address of the Pluma server's maps, which the app config\n"
     "// gives in tdesktop_config_map in place of a Mapbox token (task 112):\n"
     "// https, with no port, user, query or fragment, since lib_webview\n"
     "// fetches the server for the page on macOS and Linux only at such an\n"
     "// address (dataRequestRedirectHost). Anything else leaves the picker out.\n"
     "[[nodiscard]] QUrl MapsBase(const QString &value) {\n"
     "\tconst auto result = QUrl(value, QUrl::StrictMode);\n"
     "\treturn (result.isValid()\n"
     "\t\t&& !result.isRelative()\n"
     "\t\t&& result.scheme() == u\"https\"_q\n"
     "\t\t&& !result.host().isEmpty()\n"
     "\t\t&& result.userInfo().isEmpty()\n"
     "\t\t&& result.port() == -1\n"
     "\t\t&& !result.hasQuery()\n"
     "\t\t&& !result.hasFragment())\n"
     "\t\t? result\n"
     "\t\t: QUrl();\n"
     "}\n"
     "\n"
     "// pluma: the language of the map's labels by the rule of the server\n"
     "// (docs/ops/maps.md of the server repository): the interface's when the\n"
     "// server has its style, Russian for be, kk, ky, tg, uz, hy and az,\n"
     "// English for the rest; the server's first style when it lacks that one.\n"
     "[[nodiscard]] QString MapsStyle(const std::vector<QString> &styles) {\n"
     "\tstatic const auto kRussianLabels = std::array{\n"
     "\t\tu\"be\"_q,\n"
     "\t\tu\"kk\"_q,\n"
     "\t\tu\"ky\"_q,\n"
     "\t\tu\"tg\"_q,\n"
     "\t\tu\"uz\"_q,\n"
     "\t\tu\"hy\"_q,\n"
     "\t\tu\"az\"_q,\n"
     "\t};\n"
     "\tconst auto baseId = Lang::GetInstance().baseId();\n"
     "\tconst auto id = (baseId.isEmpty()\n"
     "\t\t? Lang::GetInstance().id()\n"
     "\t\t: baseId).toLower();\n"
     "\tauto language = QString();\n"
     "\tfor (const auto ch : id) {\n"
     "\t\tconst auto code = ch.unicode();\n"
     "\t\tif (code < 'a' || code > 'z') {\n"
     "\t\t\tbreak;\n"
     "\t\t}\n"
     "\t\tlanguage.append(ch);\n"
     "\t}\n"
     "\tconst auto chosen = (!language.isEmpty()\n"
     "\t\t&& ranges::contains(styles, language))\n"
     "\t\t? language\n"
     "\t\t: ranges::contains(kRussianLabels, language)\n"
     "\t\t? u\"ru\"_q\n"
     "\t\t: u\"en\"_q;\n"
     "\treturn (styles.empty() || ranges::contains(styles, chosen))\n"
     "\t\t? chosen\n"
     "\t\t: styles.front();\n"
     "}\n"
     "\n"
     "[[nodiscard]] QSize PickerInnerSize() {\n"),
    (LOCATION_PICKER,
     "\t\t<script src='https://api.mapbox.com/mapbox-gl-js/v3.4.0/mapbox-gl.js'></script>\n"
     "\t\t<link href='https://api.mapbox.com/mapbox-gl-js/v3.4.0/mapbox-gl.css' rel='stylesheet' />\n",
     "\t\t<!-- pluma: MapLibre GL JS from the app's resources (task 112). -->\n"
     "\t\t<script src=\"/location/maplibre-gl.js\"></script>\n"
     "\t\t<link rel=\"stylesheet\" href=\"/location/maplibre-gl.css\" />\n"),
    (LOCATION_PICKER,
     "\t\t&& !config.mapsToken.isEmpty();\n",
     "\t\t&& !MapsBase(config.mapsToken).isEmpty(); // pluma: the server's maps\n"),
    (LOCATION_PICKER,
     "\t\t\t.dataRequestRedirectHost = u\"api.mapbox.com\"_q,\n",
     "\t\t\t// pluma: macOS and Linux fetch the server's maps for the page.\n"
     "\t\t\t.dataRequestRedirectHost = MapsBase(_config.mapsToken).host(\n"
     "\t\t\t\tQUrl::FullyEncoded),\n"),
    (LOCATION_PICKER,
     "\t\t\t} else if (event == u\"move_start\"_q) {\n",
     "\t\t\t} else if (event == u\"error\"_q) {\n"
     "\t\t\t\t// pluma: the map could not start (MapLibre needs WebGL 2).\n"
     "\t\t\t\tdelete base::take(_mapButton);\n"
     "\t\t\t\tbase::take(_webview);\n"
     "\t\t\t\tshowWebviewError();\n"
     "\t\t\t} else if (event == u\"move_start\"_q) {\n"),
    (LOCATION_PICKER,
     "\tconst auto token = _config.mapsToken.toUtf8();\n"
     "\tconst auto center = DefaultCenter(_initialProvided);\n"
     "\tconst auto bounds = DefaultBounds();\n"
     "\tconst auto params = \"token: '\" + token + \"'\"\n",
     "\t// pluma: the server's maps and the language of their labels.\n"
     "\tconst auto base = MapsBase(_config.mapsToken).toEncoded();\n"
     "\tconst auto style = MapsStyle(_config.mapsStyles).toUtf8();\n"
     "\tconst auto center = DefaultCenter(_initialProvided);\n"
     "\tconst auto bounds = DefaultBounds();\n"
     "\tconst auto params = \"base: '\" + EscapeForScriptString(base) + \"'\"\n"
     "\t\t+ \", style: '\" + EscapeForScriptString(style) + \"'\"\n"),
    (LOCATION_PICKER_H,
     "\tQString mapsToken;\n\tQString geoToken;\n};\n",
     "\tQString mapsToken;\n"
     "\tQString geoToken;\n"
     "\tstd::vector<QString> mapsStyles; // pluma: pluma_maps_styles (task 112)\n"
     "};\n"),
    # Ui::ResolveMapsConfig, the config of chats, stories and the rich editor.
    (LOCATION_PICKER,
     "\t\t.geoToken = map[u\"geo\"_q],\n\t};\n",
     "\t\t.geoToken = map[u\"geo\"_q],\n" + maps_styles_item("\t\t") + "\t};\n"),
    (CREATE_POLL_BOX,
     "\n\t\t\t.geoToken = map[u\"geo\"_q],\n\t\t};\n",
     "\n\t\t\t.geoToken = map[u\"geo\"_q],\n" + maps_styles_item("\t\t\t") + "\t\t};\n"),
    (BUSINESS_LOCATION,
     "\t\t.geoToken = map[u\"bgeo\"_q],\n\t};\n",
     "\t\t.geoToken = map[u\"bgeo\"_q],\n" + maps_styles_item("\t\t") + "\t};\n"),
    (PICKER_QRC,
     "    <file alias=\"picker.js\">../../picker_html/picker.js</file>\n",
     "    <file alias=\"picker.js\">../../picker_html/picker.js</file>\n"
     + "".join(f"    <file alias=\"{name}\">../../picker_html/{name}</file>\n" for _, name, _ in MAPLIBRE_FILES)),
)
# Every place that makes the config of the picker: those that open it pass
# the styles (LOCATION_PICKER_EDITS), the poll's menu checks Available()
# alone. Another one stops the patch until it is read.
MAPS_CONFIG_PLACES = {
    LOCATION_PICKER: 1,
    CREATE_POLL_BOX: 2,
    BUSINESS_LOCATION: 1,
}
MAPS_CONFIG_PLACE = ".mapsToken = map[u\""
# Mapbox's host after the patch: its geocoder alone, which needs a geo token
# the server does not send.
MAPBOX_HOST = "api.mapbox.com"
MAPBOX_HOSTS = {GEO_LOCATION: 1}
MAPBOX_GEOCODER_GUARD = (GEO_LOCATION, "\t\tif (!result && !token.isEmpty()) {\n\t\t\tResolveLocationAddressGeneric(\n")


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def maplibre_files():
    """The files of the page: {path in the checkout: bytes}, checked against
    their SHA-256."""
    files = {}
    for source, name, digest in MAPLIBRE_FILES:
        data = (PICKER_DIR / source).read_bytes()
        if sha256_hex(data) != digest:
            raise PatchError(f"location-picker/{source}: not MapLibre GL JS {MAPLIBRE_VERSION} (SHA-256)")
        files[PICKER_HTML + "/" + name] = data
    files[PICKER_JS] = (PICKER_DIR / "picker.js").read_bytes()
    return files


def maplibre_picker(tree):
    if sha256_hex(tree.read_bytes(PICKER_JS)) != PICKER_JS_UPSTREAM:
        raise PatchError(f"{PICKER_JS}: not the page of tdesktop 7.5.0; read it again for the picker on MapLibre (task 112)")
    files = maplibre_files()
    for rel in files:
        if rel != PICKER_JS and (tree.root / rel).exists():
            raise PatchError(f"{rel}: upstream has a file of this name; the picker on MapLibre (task 112) would replace it")
    tree.expect(*MAPBOX_GEOCODER_GUARD)
    for rel, old, new in LOCATION_PICKER_EDITS:
        tree.replace(rel, old, new)
    for rel, data in files.items():
        tree.write_bytes(rel, data)


def verify_maplibre_picker(tree):
    for rel, data in maplibre_files().items():
        if tree.read_bytes(rel) != data:
            raise PatchError(f"{rel}: not the page of the picker on MapLibre (task 112)")
    for rel, old, new in LOCATION_PICKER_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the edit of the picker on MapLibre (task 112) is not there")
    rel, s = MAPBOX_GEOCODER_GUARD
    if tree.read(rel).count(s) != 1:
        raise PatchError(f"{rel}: the geocoder of Mapbox no longer waits for a geo token; "
                         "the picker on MapLibre (task 112) relies on it")
    places, hosts = {}, {}
    for rel in tree.sources():
        text = tree.scan(rel)
        if text.count(MAPS_CONFIG_PLACE):
            places[rel] = text.count(MAPS_CONFIG_PLACE)
        if text.count(MAPBOX_HOST):
            hosts[rel] = text.count(MAPBOX_HOST)
    for found, expected, what in ((places, MAPS_CONFIG_PLACES, "the config of the location picker is made"),
                                  (hosts, MAPBOX_HOSTS, f"{MAPBOX_HOST} is named")):
        if found != expected:
            diff = sorted(k for k in set(found) | set(expected) if found.get(k) != expected.get(k))
            raise PatchError(f"{', '.join(diff)}: {what} in another place; "
                             "read it for the picker on MapLibre (task 112)")
    for rel in (PICKER_JS, PICKER_HTML + "/picker.css"):
        if "mapbox" in tree.read(rel).lower():
            raise PatchError(f"{rel}: the page of the picker still names Mapbox (task 112)")


def maplibre_picker_edited():
    """The upstream files maplibre_picker() edits."""
    return tuple(dict.fromkeys(rel for rel, _, _ in LOCATION_PICKER_EDITS))


# --- Pluma's colours and texts everywhere (task 118) ---------------------------
# What the audit of 2026-11-21 found still Telegram's in colour or untranslated
# in reachable places (lines of the pinned tdesktop):
# - Cocoon, Telegram's network that its translations run on, in the menu of
#   the translation bar: "Translations are powered by Cocoon" and its box
#   (history_view_translate_bar.cpp 487-514), false in Pluma, whose server
#   translates (task 101). The item and the separator above it go; the box
#   stays reachable only from the header of a summary
#   (history_view_summary_header.cpp 71), which the server never gives
#   (messages.summarizeText is not served), and from the AI editor, which the
#   patch closes (NO_AI_EDITOR_EDITS).
# - The pin of the location picker (task 112) in MapLibre's #3FB1CE
#   (location_picker.cpp 134): the accent of the theme, which the page gets
#   as --td-window-bg-active beside --td-window-bg (ComputeStyles, 78-83).
# - The volume menu shared by the video editor's audio and a one-to-one call
#   since 7.5.2 (menu_volume_item.cpp 160-165), a copy of the volume of a
#   group call member: the same colours as CALL_COLORS_EDITS gives that one.
# - The default wallpaper (data_wall_paper.cpp 695-706), Telegram's green
#   gradient, and the tile of Classic that shows it: the gradient of Pluma's
#   Web K (W-030 of the server repository), in the same four points. A
#   default wallpaper saved with Telegram's colours (Local::writeBackground,
#   ChatBackground::set, window_theme.cpp 772-776) takes Pluma's.
# - The HTML export: links, quotes and the active colour in Telegram's blues,
#   its dark mode in Telegram's palette of group calls (style.css 51-1720,
#   rich_message.css 17-272): the light colours of brand/palette-day.txt,
#   the dark ones of CALL_COLORS, by the comments the dark mode names them
#   with.
# - The page of a WEB proxy in the browser (web_proxy_transport.cpp
#   1617-1618), in Telegram's blue and greys: the light palette's.
# - The links of the built-in English that read t.me/: a group's public link
#   (lng_group_about3), the Premium limits (lng_premium_double_limits_about_
#   links), the links a fact check takes (lng_factcheck_links, which the app
#   takes pluma.chat for too: LINK_HOSTS). The server's language pack writes
#   the same for tdesktop.
# - Texts without a key: the errors of group calls and conferences, which the
#   end-to-end calls of task 094 meet more often than Telegram does
#   (calls_group_call.cpp, calls_group_common.cpp 493-525: a raw error code
#   or an English sentence; the toast of a join block that could not be made,
#   calls_group_call.cpp 1650-1656, is the edit of task 094 there), a message that failed in a call's chat
#   (calls_group_messages_ui.cpp 676), the name of a window to share
#   (desktop_capture_choose_source.cpp 466), the raw error of a one-to-one call
#   (calls_call.cpp 1663-1670) and its "{user}" left unreplaced
#   (calls_panel.cpp 878), every text of Lang::Hard (lang_hardcoded.h: the
#   server's errors in two-step verification and recovery email, a call of an
#   incompatible app, the title of favourite stickers, autostart, the proxy
#   settings, Passport), an unknown error of recording (history_widget.cpp
#   1425, history_view_compose_controls.cpp 4543), a WebView that does not
#   start (location_picker.cpp, payments_panel.cpp, iv_controller.cpp,
#   iv_markdown_embed_overlay.cpp: the built-in key lng_bot_webview_failed of
#   the same text), the box after a crash of OpenGL (application.cpp
#   537-546). The English stays upstream's; UI_POLISH_STRINGS adds the keys,
#   which the server's language pack translates (own.json, patchkeys.json).
HISTORY_TRANSLATE_BAR = SOURCES + "/history/view/history_view_translate_bar.cpp"
MENU_VOLUME_ITEM = SOURCES + "/ui/controls/menu_volume_item.cpp"
DATA_WALL_PAPER = SOURCES + "/data/data_wall_paper.cpp"
WINDOW_THEME = SOURCES + "/window/themes/window_theme.cpp"
WEB_PROXY_TRANSPORT = SOURCES + "/mtproto/web_proxy/web_proxy_transport.cpp"
GROUP_CALL_COMMON = SOURCES + "/calls/group/calls_group_common.cpp"
GROUP_CALL_MESSAGES_UI = SOURCES + "/calls/group/calls_group_messages_ui.cpp"
CHOOSE_SOURCE = SOURCES + "/calls/group/ui/desktop_capture_choose_source.cpp"
LANG_HARDCODED = SOURCES + "/lang/lang_hardcoded.h"
COMPOSE_CONTROLS = SOURCES + "/history/view/controls/history_view_compose_controls.cpp"
PAYMENTS_PANEL = SOURCES + "/payments/ui/payments_panel.cpp"
IV_CONTROLLER = SOURCES + "/iv/iv_controller.cpp"
IV_EMBED_OVERLAY = SOURCES + "/iv/markdown/iv_markdown_embed_overlay.cpp"

# The keys the edits use, with their English (upstream's text where there
# was one), after the entry UI_POLISH_STRINGS_AFTER.
UI_POLISH_STRINGS_AFTER = '"lng_group_call_screen_title" = "Screen {index}";\n'
UI_POLISH_STRINGS = {
    "lng_pluma_group_call_window_title": "Window {index}",
    "lng_pluma_group_call_join_failed": "Couldn't join the call. Please try again.",
    "lng_pluma_group_call_create_failed": "Couldn't create the call. Please try again.",
    "lng_pluma_group_call_message_failed": "Failed to send the message.",
    "lng_pluma_call_failed": "Couldn't make the call. Please try again.",
    "lng_pluma_call_error_incompatible": "{user}'s app is using an incompatible protocol. "
                                         "They need to update their app before you can call them.",
    "lng_pluma_faved_set_title": "Favorite stickers",
    "lng_pluma_server_error": "Internal server error.",
    "lng_pluma_clear_path_failed": "Clear failed :(",
    "lng_pluma_proxy_config_error": "The proxy you are using is not configured correctly. "
                                    "Do you want to disable it and use your system connection settings?",
    "lng_pluma_no_authorization_bot": "Could not get authorization bot.",
    "lng_pluma_secure_save_error": "Error saving value.",
    "lng_pluma_secure_accept_error": "Error accepting form.",
    "lng_pluma_passport_corrupted": "It seems your Pluma Passport data was corrupted.\\n\\n"
                                    "You can reset your Pluma Passport and restart this authorization.",
    "lng_pluma_passport_corrupted_change": "It seems your Pluma Passport data was corrupted.\\n\\n"
                                           "You can reset your Pluma Passport and change your cloud password.",
    "lng_pluma_passport_corrupted_reset": "Reset",
    "lng_pluma_passport_corrupted_reset_sure": "Are you sure you want to reset your Pluma Passport data?",
    "lng_pluma_unknown_scan_error": "Unknown scan read error.",
    "lng_pluma_email_confirmation_expired": "This email confirmation has expired. "
                                            "Please setup two-step verification once again.",
    "lng_pluma_autostart_error": "Could not register for autostart.",
    "lng_pluma_unknown_error": "Unknown error.",
    "lng_pluma_opengl_crash_text": "There may be a problem with your graphics drivers and OpenGL. "
                                   "Try updating your drivers.\\n\\nOpenGL has been disabled. You can try "
                                   "to enable it again or keep it disabled if crashes continue.",
    "lng_pluma_opengl_keep_disabled": "Keep Disabled",
}
# Lang::Hard, each function the text of a key (lang_hardcoded.h): (function,
# key, the arguments after tr::now). The call of an incompatible app keeps
# "{user}", which its callers replace.
LANG_HARD = (
    ("FavedSetTitle", "lng_pluma_faved_set_title", ""),
    ("CallErrorIncompatible", "lng_pluma_call_error_incompatible", ", lt_user, u\"{user}\"_q"),
    ("ServerError", "lng_pluma_server_error", ""),
    ("ClearPathFailed", "lng_pluma_clear_path_failed", ""),
    ("ProxyConfigError", "lng_pluma_proxy_config_error", ""),
    ("NoAuthorizationBot", "lng_pluma_no_authorization_bot", ""),
    ("SecureSaveError", "lng_pluma_secure_save_error", ""),
    ("SecureAcceptError", "lng_pluma_secure_accept_error", ""),
    ("PassportCorrupted", "lng_pluma_passport_corrupted", ""),
    ("PassportCorruptedChange", "lng_pluma_passport_corrupted_change", ""),
    ("PassportCorruptedReset", "lng_pluma_passport_corrupted_reset", ""),
    ("PassportCorruptedResetSure", "lng_pluma_passport_corrupted_reset_sure", ""),
    ("UnknownSecureScanError", "lng_pluma_unknown_scan_error", ""),
    ("EmailConfirmationExpired", "lng_pluma_email_confirmation_expired", ""),
    ("AutostartEnableError", "lng_pluma_autostart_error", ""),
)
LANG_HARD_HEAD = "namespace Lang {\nnamespace Hard {\n"
LANG_HARD_TAIL = "} // namespace Hard\n} // namespace Lang\n"


def lang_hard_body():
    return ("\n// pluma: each text is a key of the language pack, translated as the\n"
            "// rest of the app is; the English is upstream's (task 118).\n"
            + "".join(f"inline QString {name}() {{\n\treturn tr::{key}(tr::now{args});\n}}\n\n"
                      for name, key, args in LANG_HARD))


# The colours of the HTML export: (Telegram's, Pluma's, how many times in
# style.css, in rich_message.css). An eight-digit colour keeps its alpha.
EXPORT_COLORS = (
    ("#168acd", "#4f6e52", 8, 1),  # windowActiveTextFg: links
    ("#3892db", "#5b7a5e", 2, 1),  # the bar of quotes and replies: windowBgActive
    ("#40a6e2", "#5b7a5e", 1, 0),  # windowBgActive
    ("#4db8ff", "#9dbb9f", 11, 2),  # groupCallActiveFg
    ("#61c0ff", "#9dbb9f", 1, 0),  # groupCallMemberInactiveStatus
    ("#1a2026", "#2c3a2d", 7, 1),  # groupCallBg
    ("#2c333d", "#36473a", 13, 9),  # groupCallMembersBg
    ("#323a45", "#3a4a3c", 9, 4),  # groupCallMembersBgOver
    ("#39424f", "#4f6e52", 2, 0),  # groupCallMembersBgRipple
    ("#91979e", "#9aa29a", 3, 3),  # groupCallMemberNotJoinedStatus
)

UI_POLISH_EDITS = (
    (HISTORY_TRANSLATE_BAR,
     "\t\t&st::menuIconCancel);\n"
     "\t_menu->addSeparator();\n"
     "\n"
     "\tconst auto cocoon = ChatHelpers::GenerateLocalTgsSticker(\n"
     "\t\t&_history->session(),\n"
     "\t\tu\"cocoon\"_q,\n"
     "\t\ttrue);\n"
     "\tauto item = base::make_unique_q<Ui::Menu::MultilineAction>(\n"
     "\t\t_menu->menu(),\n"
     "\t\tst::defaultMenu,\n"
     "\t\tst::historyTranslateCocoonLabel,\n"
     "\t\tQPoint(\n"
     "\t\t\tst::defaultMenu.itemPadding.left(),\n"
     "\t\t\tst::defaultMenu.itemPadding.top()),\n"
     "\t\ttr::lng_translate_cocoon_menu(\n"
     "\t\t\ttr::now,\n"
     "\t\t\tlt_emoji,\n"
     "\t\t\tData::SingleCustomEmoji(cocoon),\n"
     "\t\t\tlt_link,\n"
     "\t\t\ttr::link(tr::lng_translate_cocoon_link(tr::now, tr::bold)),\n"
     "\t\t\ttr::rich),\n"
     "\t\tCore::TextContext({\n"
     "\t\t\t.session = &_history->session(),\n"
     "\t\t\t.customEmojiLoopLimit = -1,\n"
     "\t\t}));\n"
     "\titem->clicks(\n"
     "\t) | rpl::on_next([controller = _controller] {\n"
     "\t\tcontroller->show(Box(Ui::AboutCocoonBox));\n"
     "\t}, item->lifetime());\n"
     "\t_menu->addAction(std::move(item));\n",
     "\t\t&st::menuIconCancel);\n"
     "\t// pluma: no \"Translations are powered by Cocoon\": the Pluma server\n"
     "\t// translates (task 101), Cocoon is Telegram's (task 118).\n"),
    (LOCATION_PICKER,
     "\t\t{ \"window-bg\", &st::windowBg },\n"
     "\t};\n",
     "\t\t{ \"window-bg\", &st::windowBg },\n"
     "\t\t// pluma: the pin in the theme's accent (task 118).\n"
     "\t\t{ \"window-bg-active\", &st::windowBgActive },\n"
     "\t};\n"),
    (LOCATION_PICKER,
     "\t<path fill=\"#3FB1CE\" d=\"M27,13.5C27,19.07 ",
     # The SVG is in a raw string R"( ... )": the style ends in ";" so that
     # no ')"' closes the string early.
     "\t<path style=\"fill: var(--td-window-bg-active);\" d=\"M27,13.5C27,19.07 "),
    (LOCATION_PICKER,
     "\t\t: TextWithEntities{ u\"Error: Could not initialize WebView.\"_q };\n",
     "\t\t: TextWithEntities{ tr::lng_bot_webview_failed(tr::now) }; // pluma: task 118\n"),
    (PAYMENTS_PANEL,
     "\t\t\tshowCriticalError({ \"Error: Could not initialize WebView.\" });\n",
     "\t\t\t// pluma: a key, not a text in English (task 118).\n"
     "\t\t\tshowCriticalError({ tr::lng_bot_webview_failed(tr::now) });\n"),
    (IV_CONTROLLER,
     "\t\tshowWebviewError({ \"Error: Could not initialize WebView.\" });\n",
     "\t\t// pluma: a key, not a text in English (task 118).\n"
     "\t\tshowWebviewError({ tr::lng_bot_webview_failed(tr::now) });\n"),
    (IV_EMBED_OVERLAY,
     "\treturn { u\"Error: Could not initialize WebView.\"_q };\n",
     "\treturn { tr::lng_bot_webview_failed(tr::now) }; // pluma: task 118\n"),
    (MENU_VOLUME_ITEM,
     "\tconst auto colors = std::array<QColor, 4>{ {\n"
     "\t\tUi::ColorFromSerialized(0xF66464),\n"
     "\t\tUi::ColorFromSerialized(0xD0B738),\n"
     "\t\tUi::ColorFromSerialized(0x24CD80),\n"
     "\t\tUi::ColorFromSerialized(0x3BBCEC),\n"
     "\t} };\n",
     "\t// pluma: the colours of the volume of a call member (task 118).\n"
     "\tconst auto colors = std::array<QColor, 4>{ {\n"
     "\t\tUi::ColorFromSerialized(0xB97A55),\n"
     "\t\tUi::ColorFromSerialized(0xA86B4C),\n"
     "\t\tUi::ColorFromSerialized(0x7FA082),\n"
     "\t\tUi::ColorFromSerialized(0x9DBB9F),\n"
     "\t} };\n"),
    (DATA_WALL_PAPER,
     "\t).withPatternIntensity(50).withBackgroundColors({\n"
     "\t\tQColor(219, 221, 187),\n"
     "\t\tQColor(107, 165, 135),\n"
     "\t\tQColor(213, 216, 141),\n"
     "\t\tQColor(136, 184, 132),\n"
     "\t});\n",
     "\t).withPatternIntensity(50).withBackgroundColors({\n"
     "\t\t// pluma: the gradient of Pluma's Web K in the same points (task 118).\n"
     "\t\tQColor(213, 221, 211),\n"
     "\t\tQColor(143, 169, 146),\n"
     "\t\tQColor(201, 212, 197),\n"
     "\t\tQColor(163, 184, 164),\n"
     "\t});\n"),
    (WINDOW_THEME,
     "\t\t} else if (Data::IsDefaultWallPaper(_paper)\n"
     "\t\t\t|| (_paper.backgroundColors().empty() && image.isNull())) {\n"
     "\t\t\tsetPaper(Data::DefaultWallPaper().withParamsFrom(_paper));\n",
     "\t\t} else if (Data::IsDefaultWallPaper(_paper)\n"
     "\t\t\t|| (_paper.backgroundColors().empty() && image.isNull())) {\n"
     "\t\t\t// pluma: the default wallpaper saved with Telegram's colours\n"
     "\t\t\t// takes Pluma's, the rest of it as it was saved (task 118).\n"
     "\t\t\tconst auto telegram = std::vector<QColor>{\n"
     "\t\t\t\tQColor(219, 221, 187),\n"
     "\t\t\t\tQColor(107, 165, 135),\n"
     "\t\t\t\tQColor(213, 216, 141),\n"
     "\t\t\t\tQColor(136, 184, 132),\n"
     "\t\t\t};\n"
     "\t\t\tconst auto saved = (_paper.backgroundColors() == telegram)\n"
     "\t\t\t\t? _paper.withBackgroundColors({})\n"
     "\t\t\t\t: _paper;\n"
     "\t\t\tsetPaper(Data::DefaultWallPaper().withParamsFrom(saved));\n"),
    (WEB_PROXY_TRANSPORT,
     "\tconst auto html = uR\"HTML(<!doctype html>\n",
     "\t// pluma: the light colours of Pluma's palette (task 118).\n"
     "\tconst auto html = uR\"HTML(<!doctype html>\n"),
    (WEB_PROXY_TRANSPORT, "background:#f4f6f8;color:#17212b}", "background:#f1f2f0;color:#111111}"),
    (WEB_PROXY_TRANSPORT, "#state{color:#5288c1}", "#state{color:#5b7a5e}"),
    (WEB_PROXY_TRANSPORT, "border:1px solid #dce3e9;", "border:1px solid #e3eae2;"),
    (WEB_PROXY_TRANSPORT, ".traffic dt{font-size:.8rem;color:#6c7883}", ".traffic dt{font-size:.8rem;color:#6b6f6b}"),
    (WEB_PROXY_TRANSPORT, "color:#5288c1;font-size:.8rem;", "color:#5b7a5e;font-size:.8rem;"),
    (WEB_PROXY_TRANSPORT, ".note{font-size:.8rem;color:#6c7883}", ".note{font-size:.8rem;color:#6b6f6b}"),
    (LANG, '"lng_group_about3" = "Public links such as t.me/title";\n',
     '"lng_group_about3" = "Public links such as pluma.chat/title";\n'),
    (LANG, '"lng_premium_double_limits_about_links#one" = "Reserve up to {count} t.me/username link";\n',
     '"lng_premium_double_limits_about_links#one" = "Reserve up to {count} pluma.chat/username link";\n'),
    (LANG, '"lng_premium_double_limits_about_links#other" = "Reserve up to {count} t.me/username links";\n',
     '"lng_premium_double_limits_about_links#other" = "Reserve up to {count} pluma.chat/username links";\n'),
    (LANG, '"lng_factcheck_links" = "Only **t.me/** links are allowed.";\n',
     '"lng_factcheck_links" = "Only **pluma.chat/** links are allowed.";\n'),
    (GROUP_CALL,
     "\t\t\tUi::Toast::Show(u\"Bad Updates in GroupCallChainBlocks.\"_q);\n",
     "\t\t\tUi::Toast::Show(tr::lng_pluma_group_call_join_failed(tr::now)); // pluma: task 118\n"),
    (GROUP_CALL,
     "\t\tLOG((\"Call Error: Could not get last block, error: %1\").arg(type));\n"
     "\t\thangup();\n"
     "\t\tUi::Toast::Show(error.type());\n",
     "\t\tLOG((\"Call Error: Could not get last block, error: %1\").arg(type));\n"
     "\t\thangup();\n"
     "\t\t// pluma: the code goes to the log above, not to the user (task 118).\n"
     "\t\tUi::Toast::Show(tr::lng_pluma_group_call_join_failed(tr::now));\n"),
    (GROUP_CALL,
     "\t\t? tr::lng_confcall_not_accessible(tr::now)\n"
     "\t\t: error);\n",
     "\t\t? tr::lng_confcall_not_accessible(tr::now)\n"
     "\t\t// pluma: the code goes to the log above, not to the user (task 118).\n"
     "\t\t: tr::lng_pluma_group_call_join_failed(tr::now));\n"),
    (GROUP_CALL_COMMON,
     "\tconst auto fail = [=](QString error) {\n"
     "\t\tshow->showToast(error);\n",
     "\tconst auto fail = [=](QString error) {\n"
     "\t\t// pluma: the code goes to the log, not to the user (task 118).\n"
     "\t\tLOG((\"Call Error: Could not create a call, error: %1\").arg(error));\n"
     "\t\tshow->showToast(tr::lng_pluma_group_call_create_failed(tr::now));\n"),
    (GROUP_CALL_MESSAGES_UI,
     "\t\t\ttr::italic(u\"Failed to send the message.\"_q)),\n",
     "\t\t\ttr::italic(tr::lng_pluma_group_call_message_failed(tr::now))), // pluma: task 118\n"),
    (CHOOSE_SOURCE,
     "\t\t\t: \"Window \" + QString::number(++windowIndex);\n",
     "\t\t\t: tr::lng_pluma_group_call_window_title( // pluma: task 118\n"
     "\t\t\t\ttr::now,\n"
     "\t\t\t\tlt_index,\n"
     "\t\t\t\tQString::number(++windowIndex));\n"),
    (CALLS_CALL,
     "\t\t\t_user->name())\n"
     "\t\t: error;\n",
     "\t\t\t_user->name())\n"
     "\t\t// pluma: the code goes to the log, not to the user (task 118).\n"
     "\t\t: tr::lng_pluma_call_failed(tr::now);\n"
     "\tLOG((\"Call Error: Request failed, error: %1\").arg(error));\n"),
    (CALLS_PANEL,
     "\t\t\t\treturn Lang::Hard::CallErrorIncompatible();\n",
     "\t\t\t\t// pluma: the name in place of \"{user}\" (task 118).\n"
     "\t\t\t\treturn Lang::Hard::CallErrorIncompatible().replace(\n"
     "\t\t\t\t\tu\"{user}\"_q,\n"
     "\t\t\t\t\t_user->name());\n"),
    (LANG_HARDCODED,
     "#pragma once\n",
     "#pragma once\n\n#include \"lang_auto.h\" // pluma: the keys of Lang::Hard (task 118)\n"),
    (HISTORY_WIDGET,
     "\t\t\tcontroller()->showToast(u\"Unknown error.\"_q);\n",
     "\t\t\tcontroller()->showToast(tr::lng_pluma_unknown_error(tr::now)); // pluma: task 118\n"),
    (COMPOSE_CONTROLS,
     "\t\t\t_show->showToast(u\"Unknown error.\"_q);\n",
     "\t\t\t_show->showToast(tr::lng_pluma_unknown_error(tr::now)); // pluma: task 118\n"),
    (APPLICATION,
     "\t\t.text = \"\"\n"
     "\t\t\"There may be a problem with your graphics drivers and OpenGL. \"\n"
     "\t\t\"Try updating your drivers.\\n\\n\"\n"
     "\t\t\"OpenGL has been disabled. You can try to enable it again \"\n"
     "\t\t\"or keep it disabled if crashes continue.\",\n"
     "\t\t.confirmed = enable,\n"
     "\t\t.cancelled = keepDisabled,\n"
     "\t\t.confirmText = \"Enable\",\n"
     "\t\t.cancelText = \"Keep Disabled\",\n",
     "\t\t// pluma: keys, not texts in English (task 118).\n"
     "\t\t.text = tr::lng_pluma_opengl_crash_text(tr::now),\n"
     "\t\t.confirmed = enable,\n"
     "\t\t.cancelled = keepDisabled,\n"
     "\t\t.confirmText = tr::lng_sure_enable(tr::now),\n"
     "\t\t.cancelText = tr::lng_pluma_opengl_keep_disabled(tr::now),\n"),
)
# What the edits leave: the other ways to the box about Cocoon, which nothing
# reaches (above), each exactly so many times; a new one stops the patch
# until it is read.
UI_POLISH_GUARDS = (
    (SOURCES + "/history/view/history_view_summary_header.cpp", "Box(Ui::AboutCocoonBox)", 1),
    (SOURCES + "/boxes/create_ai_box.cpp", "Box(Ui::AboutCocoonBox)", 1),
    (SOURCES + "/boxes/compose_ai_box.cpp", "Box(Ui::AboutCocoonBox)", 2),
)
# What no source may hold after the edits: Telegram's colours of the volume
# of a call outside the sources of calls (whose own verify_call_colors()
# checks), the texts given keys above. "Call not found!" and "Call link not
# found!" stay as codes for the log.
VOLUME_COLORS = re.compile(r"0x(?:F66464|D0B738|24CD80|3BBCEC)\b", re.I)
UI_POLISH_GONE = re.compile(r"Error: Could not initialize WebView"
                            r"|\"(?:Unknown error\.|Failed to send the message\.|Window )\""
                            r"|Toast::Show\(u\"Could not generate join block", re.I)


def ui_polish_strings():
    return "".join(f'"{key}" = "{value}";\n' for key, value in UI_POLISH_STRINGS.items())


def export_colors(tree):
    for rel, index in ((EXPORT_CSS, 2), (EXPORT_RICH_CSS, 3)):
        for row in EXPORT_COLORS:
            old, new, count = row[0], row[1], row[index]
            text = tree.read(rel)
            found = len(re.findall(re.escape(old), text, re.I))
            if found != count:
                raise PatchError(f"{rel}: {found} occurrences of {old}, expected {count}; upstream changed it")
            tree.write(rel, re.sub(re.escape(old), new, text, flags=re.I))


def ui_polish(tree):
    for rel, old, new in UI_POLISH_EDITS:
        tree.replace(rel, old, new)
    tree.replace_body(LANG_HARDCODED, LANG_HARD_HEAD, LANG_HARD_TAIL, lang_hard_body(),
                      must_contain=tuple(f"inline QString {name}() {{\n" for name, _, _ in LANG_HARD))
    tree.replace(LANG, UI_POLISH_STRINGS_AFTER, UI_POLISH_STRINGS_AFTER + ui_polish_strings())
    export_colors(tree)


def verify_ui_polish(tree):
    entries = [(m["key"], m["value"]) for m in lang_entries(tree.read(LANG))]
    for key, value in UI_POLISH_STRINGS.items():
        if entries.count((key, value)) != 1 or [k for k, _ in entries].count(key) != 1:
            raise PatchError(f"{LANG}: {key} is not the text of task 118")
    for rel, old, new in UI_POLISH_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the edit of task 118 is not there")
    hard = tree.read(LANG_HARDCODED)
    functions = re.findall(r"inline QString (\w+)\(\) \{\n\treturn ([^\n]*);\n\}", hard)
    if (functions != [(name, f"tr::{key}(tr::now{args})") for name, key, args in LANG_HARD]
            or hard.count("inline ") != len(LANG_HARD) or '_q;' in hard):
        raise PatchError(f"{LANG_HARDCODED}: Lang::Hard is not the keys of LANG_HARD (task 118)")
    for rel, s, count in UI_POLISH_GUARDS:
        found = tree.read(rel).count(s)
        if found != count:
            raise PatchError(f"{rel}: {found} occurrences of {s!r}, expected {count}; "
                             "another way to the box about Cocoon (task 118)")
    calls = set(call_sources(tree))
    for rel in tree.sources():
        text = tree.scan(rel)
        m = UI_POLISH_GONE.search(text) or (rel not in calls and VOLUME_COLORS.search(text))
        if m:
            raise PatchError(f"{rel}: {m.group(0)!r}, which task 118 gave Pluma's colour or a key")
    for rel in (EXPORT_CSS, EXPORT_RICH_CSS):
        text = tree.read(rel)
        for old, _, _, _ in EXPORT_COLORS:
            if old.lower() in text.lower():
                raise PatchError(f"{rel}: Telegram's {old} in the export (task 118)")
    # Every key of Pluma's the sources use is in the built-in English, and
    # every one there is used: the language pack of the server has the same.
    defined = {key for key, _ in entries if key.startswith("lng_pluma_")}
    used = {}
    for rel in tree.sources():
        for key in re.findall(r"\btr::(lng_pluma_\w+)\b", tree.scan(rel)):
            used.setdefault(key, rel)
    for key in sorted(set(used) - defined):
        raise PatchError(f"{used[key]}: {key} is not in {LANG} (task 118)")
    # A string of the Music section may be another client's: its table is one for
    # the five (music/strings.json).
    for key in sorted(key for key in defined - set(used) if not key.startswith("lng_pluma_music")):
        raise PatchError(f"{LANG}: {key} is used by no source (task 118)")


def ui_polish_edited():
    """The text files ui_polish() edits."""
    return tuple(dict.fromkeys(tuple(rel for rel, _, _ in UI_POLISH_EDITS)
                               + (LANG_HARDCODED, LANG, EXPORT_CSS, EXPORT_RICH_CSS)))


# --- @all in groups -----------------------------------------------------------
# Task 119 (ADR 0076): "@all" in a group or a megagroup mentions every member.
# The server makes it a messageEntityMention without a user and stores who may
# write it in chatBannedRights: mention_all (bit 31) restricts it, and
# mention_all_known (bit 30), which the server neither stores nor returns,
# marks every chatBannedRights of an app that knows bit 31 (an app without
# the mark keeps the stored bit). The app: the two flags in its schema, the
# mark in every chatBannedRights it sends, the row "@all" first in the
# mentions where the user may mention everyone, a click on "@all" opening
# nothing, the right in the permissions of a group and of a member, the line
# of the admin log, and the text of the server's refusal.
PARTICIPANT_STATUS_H = SOURCES + "/data/data_chat_participant_status.h"
PARTICIPANT_STATUS = SOURCES + "/data/data_chat_participant_status.cpp"
FIELD_AUTOCOMPLETE_H = SOURCES + "/chat_helpers/field_autocomplete.h"
PERMISSIONS_BOX = SOURCES + "/boxes/peers/edit_peer_permissions_box.cpp"
ADMIN_LOG_ITEM = SOURCES + "/history/admin_log/history_admin_log_item.cpp"
API_CHAT_PARTICIPANTS = SOURCES + "/api/api_chat_participants.cpp"
APIWRAP = SOURCES + "/apiwrap.cpp"
CHAT_SECTION = SOURCES + "/history/view/history_view_chat_section.cpp"
SCHEDULED_SECTION = SOURCES + "/history/view/history_view_scheduled_section.cpp"
EDIT_CAPTION_BOX = SOURCES + "/boxes/edit_caption_box.cpp"
SEND_FILES_BOX = SOURCES + "/boxes/send_files_box.cpp"

# The server's refusal of "@all" to a member without the right, or in a
# megagroup above pluma_mention_all_max_members (ADR 0076, 7).
MENTION_ALL_ERROR = "CHAT_SEND_MENTION_ALL_FORBIDDEN"
# The keys, with their English (pkg/langpack/own.json of the server has them
# in every language), after the entry MENTION_ALL_STRINGS_AFTER.
MENTION_ALL_STRINGS_AFTER = '"lng_rights_group_pin" = "Pin messages";\n'
MENTION_ALL_STRINGS = {
    "lng_pluma_mention_all": "Mention everyone",
    "lng_pluma_mention_all_right": "Mention Everyone (@all)",
    "lng_pluma_mention_all_forbidden": "Only admins can mention everyone in this group.",
}
# The constructor of layer 236 and Pluma's flags on it (the server's
# tools/tllayergen/schema/pluma.tl). A flag "?true" takes no bytes and is
# not in the constructor's id (generate_tl.py of lib_tl drops it from the
# line it hashes), so an app without them reads the same bytes.
MENTION_ALL_TL = ("manage_linked_peers:flags.28?true until_date:int = ChatBannedRights;\n",
                  "manage_linked_peers:flags.28?true mention_all_known:flags.30?true "
                  "mention_all:flags.31?true until_date:int = ChatBannedRights;\n")


def mention_all_error_branch(indent, *lines):
    """The branch of an edit's failure for the refusal of "@all": indent is
    the depth of its "} else if", lines the statements in it."""
    t = "\t" * indent
    return (f'{t}}} else if (error == u"{MENTION_ALL_ERROR}"_q) {{\n'
            f'{t}\t// pluma: "@all" only for admins (task 119).\n'
            + "".join(f"{t}\t{line}\n" for line in lines))


MENTION_ALL_EDITS = (
    (API_TL,) + MENTION_ALL_TL,
    # ChatRestriction mirrors the bits of chatBannedRights.
    (PARTICIPANT_STATUS_H,
     "\tManageLinkedPeers = (1 << 28),\n};\ninline constexpr bool is_flag_type(ChatRestriction) { return true; }\n",
     "\tManageLinkedPeers = (1 << 28),\n"
     "\t// pluma: chatBannedRights.mention_all, \"@all\" in groups (task 119).\n"
     "\tMentionAll = int(1U << 31),\n"
     "};\ninline constexpr bool is_flag_type(ChatRestriction) { return true; }\n"),
    (PARTICIPANT_STATUS_H,
     "#pragma once\n\nclass PeerData;\n",
     "#pragma once\n\n#include \"data/data_msg_id.h\" // pluma: CanMentionAll\n\nclass PeerData;\n"),
    (PARTICIPANT_STATUS_H,
     "[[nodiscard]] SendError RestrictionError(\n"
     "\tnot_null<PeerData*> peer,\n"
     "\tChatRestriction restriction);\n",
     "[[nodiscard]] SendError RestrictionError(\n"
     "\tnot_null<PeerData*> peer,\n"
     "\tChatRestriction restriction);\n"
     "\n"
     "// pluma: whether the user may mention everyone with \"@all\" there\n"
     "// (task 119); threadTop is the message the thread starts with, if any.\n"
     "[[nodiscard]] bool CanMentionAll(\n"
     "\tnot_null<PeerData*> peer,\n"
     "\tMsgId threadTop = MsgId());\n"
     "\n"),
    (PARTICIPANT_STATUS,
     '#include "main/main_session.h"\n',
     '#include "main/main_session.h"\n'
     '#include "main/main_app_config.h" // pluma: CanMentionAll\n'
     '#include "data/data_session.h" // pluma: CanMentionAll\n'
     '#include "history/history_item.h" // pluma: CanMentionAll\n'),
    (PARTICIPANT_STATUS,
     "\t\t\t| (data.is_manage_linked_peers()\n"
     "\t\t\t\t? Flag::ManageLinkedPeers\n"
     "\t\t\t\t: Flag());\n"
     "\t});\n"
     "}\n"
     "\n"
     "[[nodiscard]] TimeId ChatBannedRightsUntilDate(\n",
     "\t\t\t| (data.is_manage_linked_peers()\n"
     "\t\t\t\t? Flag::ManageLinkedPeers\n"
     "\t\t\t\t: Flag())\n"
     "\t\t\t// pluma: \"@all\" in groups (task 119).\n"
     "\t\t\t| (data.is_mention_all() ? Flag::MentionAll : Flag());\n"
     "\t});\n"
     "}\n"
     "\n"
     "[[nodiscard]] TimeId ChatBannedRightsUntilDate(\n"),
    # Every chatBannedRights the app sends is made here (verify_mention_all),
    # so every one has the mark.
    (PARTICIPANT_STATUS,
     "\t\t\t| ((flags & R::ManageLinkedPeers)\n"
     "\t\t\t\t? Flag::f_manage_linked_peers\n"
     "\t\t\t\t: Flag())),\n"
     "\t\tMTP_int(info.until));\n",
     "\t\t\t| ((flags & R::ManageLinkedPeers)\n"
     "\t\t\t\t? Flag::f_manage_linked_peers\n"
     "\t\t\t\t: Flag())\n"
     "\t\t\t// pluma: \"@all\" in groups, and the mark that this app knows\n"
     "\t\t\t// the bit: without it the server keeps the stored one (task 119).\n"
     "\t\t\t| ((flags & R::MentionAll) ? Flag::f_mention_all : Flag())\n"
     "\t\t\t| Flag::f_mention_all_known),\n"
     "\t\tMTP_int(info.until));\n"),
    # Who may write "@all", as the server checks it (ADR 0076): a group or a
    # megagroup, not a monoforum, not the comments to a channel post (the top
    # of the thread is a post's copy); the creator and the admins always
    # (PeerData::amRestricted, data_peer.cpp), the others without the
    # restriction of their own or of everyone; in a megagroup of at most
    # pluma_mention_all_max_members members.
    (PARTICIPANT_STATUS,
     "ChatRestrictions AllSendRestrictions() {\n",
     "// pluma: \"@all\" in groups (task 119).\n"
     "bool CanMentionAll(not_null<PeerData*> peer, MsgId threadTop) {\n"
     "\tconstexpr auto kMaxMembersDefault = 10000;\n"
     "\tif (const auto chat = peer->asChat()) {\n"
     "\t\treturn chat->amIn()\n"
     "\t\t\t&& !chat->amRestricted(ChatRestriction::MentionAll);\n"
     "\t}\n"
     "\tconst auto channel = peer->asChannel();\n"
     "\tif (!channel || !channel->isMegagroup() || channel->isMonoforum()) {\n"
     "\t\treturn false;\n"
     "\t} else if (threadTop) {\n"
     "\t\tconst auto top = channel->owner().message(channel, threadTop);\n"
     "\t\tif (top && top->isDiscussionPost()) {\n"
     "\t\t\treturn false;\n"
     "\t\t}\n"
     "\t}\n"
     "\tconst auto maxMembers = channel->session().appConfig().get<int>(\n"
     "\t\tu\"pluma_mention_all_max_members\"_q,\n"
     "\t\tkMaxMembersDefault);\n"
     "\treturn channel->amIn()\n"
     "\t\t&& (channel->membersCount() <= maxMembers)\n"
     "\t\t&& !channel->amRestricted(ChatRestriction::MentionAll);\n"
     "}\n"
     "\n"
     "ChatRestrictions AllSendRestrictions() {\n"),
    # The unblocking of a member sends the empty rights with the mark too.
    (API_CHAT_PARTICIPANTS,
     "\t\tMTP_chatBannedRights(MTP_flags(0), MTP_int(0))\n",
     "\t\tRestrictionsToMTP(ChatRestrictionsInfo()) // pluma: the mark (task 119)\n"),
    # The right among the others, after pinning, in the permissions of a
    # group and in the restrictions of a member (one list for both).
    (PERMISSIONS_BOX,
     "\t\t{ Flag::PinMessages, tr::lng_rights_group_pin(tr::now) },\n"
     "\t\t{ Flag::EditRank, (options.isUserSpecific\n",
     "\t\t{ Flag::PinMessages, tr::lng_rights_group_pin(tr::now) },\n"
     "\t\t{ Flag::MentionAll, tr::lng_pluma_mention_all_right(tr::now) }, // pluma\n"
     "\t\t{ Flag::EditRank, (options.isUserSpecific\n"),
    (PERMISSIONS_BOX,
     "\t\t| Flag::SendOther\n\t\t| Flag::EditRank);\n}\n",
     "\t\t| Flag::SendOther\n\t\t| Flag::EditRank\n\t\t| Flag::MentionAll); // pluma: \"@all\" (task 119)\n}\n"),
    (ADMIN_LOG_ITEM,
     "\t\t{ Flag::PinMessages, tr::lng_admin_log_admin_pin_messages },\n"
     "\t\t{ Flag::EditRank, isUserSpecific\n",
     "\t\t{ Flag::PinMessages, tr::lng_admin_log_admin_pin_messages },\n"
     "\t\t{ Flag::MentionAll, tr::lng_pluma_mention_all_right }, // pluma\n"
     "\t\t{ Flag::EditRank, isUserSpecific\n"),
    # The row "@all": a mention row without a user, the group's picture.
    (FIELD_AUTOCOMPLETE_H,
     "\tstruct MentionChosen {\n\t\tnot_null<UserData*> user;\n",
     "\tstruct MentionChosen {\n\t\tUserData *user = nullptr; // pluma: none for \"@all\" (task 119)\n"),
    (FIELD_AUTOCOMPLETE_H,
     "\tvoid setModerateKeyActivateCallback(Fn<bool(int)> callback) {\n"
     "\t\t_moderateKeyActivateCallback = std::move(callback);\n"
     "\t}\n",
     "\tvoid setModerateKeyActivateCallback(Fn<bool(int)> callback) {\n"
     "\t\t_moderateKeyActivateCallback = std::move(callback);\n"
     "\t}\n"
     "\t// pluma: the thread the field writes to, for \"@all\" (task 119).\n"
     "\tvoid setThreadTop(Fn<MsgId()> threadTop) {\n"
     "\t\t_threadTop = std::move(threadTop);\n"
     "\t}\n"),
    (FIELD_AUTOCOMPLETE_H,
     "\tFn<bool(int)> _moderateKeyActivateCallback;\n\n};\n",
     "\tFn<bool(int)> _moderateKeyActivateCallback;\n"
     "\tFn<MsgId()> _threadTop; // pluma: \"@all\" (task 119)\n\n};\n"),
    (FIELD_AUTOCOMPLETE_H,
     "\tFn<bool(int)> moderateKeyActivateCallback;\n};\nvoid InitFieldAutocomplete(\n",
     "\tFn<bool(int)> moderateKeyActivateCallback;\n"
     "\tFn<MsgId()> threadTop; // pluma: \"@all\" (task 119)\n"
     "};\nvoid InitFieldAutocomplete(\n"),
    (FIELD_AUTOCOMPLETE,
     '#include "data/data_chat.h"\n#include "data/data_document.h"\n',
     '#include "data/data_chat.h"\n'
     '#include "data/data_chat_participant_status.h" // pluma: CanMentionAll\n'
     '#include "data/data_document.h"\n'),
    (FIELD_AUTOCOMPLETE,
     "\tnot_null<UserData*> user;\n\tSource source = Source::MentionCandidate;\n"
     "\tUi::Text::String name;\n\tUi::PeerUserpicView userpic;\n",
     "\tUserData *user = nullptr; // pluma: none in the row \"@all\" (task 119)\n"
     "\tSource source = Source::MentionCandidate;\n"
     "\tUi::Text::String name;\n\tUi::PeerUserpicView userpic;\n"
     "\tPeerData *group = nullptr; // pluma: the group of the row \"@all\"\n"),
    (FIELD_AUTOCOMPLETE,
     "\t} else if (_type == Type::Mentions) {\n\t\tusing Source = MentionRow::Source;\n",
     "\t} else if (_type == Type::Mentions) {\n"
     "\t\tusing Source = MentionRow::Source;\n"
     "\t\t// pluma: \"@all\" first, where the user may mention everyone\n"
     "\t\t// (task 119); typed in full and alone it is hidden below, as an\n"
     "\t\t// exact username.\n"
     "\t\tconst auto group = _chat\n"
     "\t\t\t? static_cast<PeerData*>(_chat)\n"
     "\t\t\t: static_cast<PeerData*>(_channel);\n"
     "\t\tif (group\n"
     "\t\t\t&& (_filter.size() <= 3)\n"
     "\t\t\t&& u\"all\"_q.startsWith(_filter, Qt::CaseInsensitive)\n"
     "\t\t\t&& Data::CanMentionAll(\n"
     "\t\t\t\tgroup,\n"
     "\t\t\t\t_threadTop ? _threadTop() : MsgId())) {\n"
     "\t\t\tmrows.push_back({\n"
     "\t\t\t\t.userpic = group->activeUserpicView(),\n"
     "\t\t\t\t.group = group,\n"
     "\t\t\t});\n"
     "\t\t}\n"),
    # Typed in full, the row stays only beside members of such a name: Enter
    # would choose the first of them otherwise.
    (FIELD_AUTOCOMPLETE,
     "\t\t\t\t\tpushMentionRow(user, Source::MentionCandidate);\n"
     "\t\t\t\t}\n\t\t\t}\n\t\t}\n\t} else if (_type == Type::Hashtags) {\n",
     "\t\t\t\t\tpushMentionRow(user, Source::MentionCandidate);\n"
     "\t\t\t\t}\n\t\t\t}\n\t\t}\n"
     "\t\tif (_filter.size() == 3 && mrows.size() == 1 && mrows.front().group) {\n"
     "\t\t\tmrows.clear(); // pluma: \"@all\" typed in full, Enter sends\n"
     "\t\t}\n"
     "\t} else if (_type == Type::Hashtags) {\n"),
    (FIELD_AUTOCOMPLETE,
     "\t\t\tauto &row = _mrows->at(i);\n"
     "\t\t\tconst auto user = row.user;\n"
     "\t\t\tconst auto username = PrimaryUsername(user);\n",
     "\t\t\tauto &row = _mrows->at(i);\n"
     "\t\t\tconst auto user = row.user;\n"
     "\t\t\t// pluma: the row \"@all\" shows the group (task 119).\n"
     "\t\t\tconst auto peer = user\n"
     "\t\t\t\t? not_null<PeerData*>(user)\n"
     "\t\t\t\t: not_null<PeerData*>(row.group);\n"
     "\t\t\tconst auto username = user ? PrimaryUsername(user) : u\"all\"_q;\n"),
    (FIELD_AUTOCOMPLETE,
     "\t\t\t\trow.name.setText(\n"
     "\t\t\t\t\tst::msgNameStyle,\n"
     "\t\t\t\t\tuser->name(),\n",
     "\t\t\t\trow.name.setText(\n"
     "\t\t\t\t\tst::msgNameStyle,\n"
     "\t\t\t\t\t(user // pluma: \"@all\"\n"
     "\t\t\t\t\t\t? user->name()\n"
     "\t\t\t\t\t\t: tr::lng_pluma_mention_all(tr::now)),\n"),
    (FIELD_AUTOCOMPLETE,
     "\t\t\tuser->loadUserpic();\n"
     "\t\t\tuser->paintUserpicLeft(\n"
     "\t\t\t\tp,\n"
     "\t\t\t\trow.userpic,\n"
     "\t\t\t\tst::mentionPadding.left(),\n"
     "\t\t\t\ttop + st::mentionPadding.top(),\n"
     "\t\t\t\twidth(),\n"
     "\t\t\t\tst::mentionPhotoSize);\n"
     "\n"
     "\t\t\tp.setPen(selected ? st::mentionNameFgOver : st::mentionNameFg);\n"
     "\t\t\trow.name.drawElided(p, mentionLeft, textTop, nameWidth);\n",
     "\t\t\tpeer->loadUserpic(); // pluma: \"@all\"\n"
     "\t\t\tpeer->paintUserpicLeft(\n"
     "\t\t\t\tp,\n"
     "\t\t\t\trow.userpic,\n"
     "\t\t\t\tst::mentionPadding.left(),\n"
     "\t\t\t\ttop + st::mentionPadding.top(),\n"
     "\t\t\t\twidth(),\n"
     "\t\t\t\tst::mentionPhotoSize);\n"
     "\n"
     "\t\t\tp.setPen(selected ? st::mentionNameFgOver : st::mentionNameFg);\n"
     "\t\t\trow.name.drawElided(p, mentionLeft, textTop, nameWidth);\n"),
    (FIELD_AUTOCOMPLETE,
     "\t\t\tconst auto user = _mrows->at(index).user;\n"
     "\t\t\t_mentionChosen.fire({ user, PrimaryUsername(user), method });\n",
     "\t\t\tconst auto user = _mrows->at(index).user;\n"
     "\t\t\t_mentionChosen.fire({\n"
     "\t\t\t\tuser,\n"
     "\t\t\t\tuser ? PrimaryUsername(user) : u\"all\"_q, // pluma: \"@all\"\n"
     "\t\t\t\tmethod,\n"
     "\t\t\t});\n"),
    # "@all " in the field, as a typed username (insertTag adds the space).
    (FIELD_AUTOCOMPLETE,
     "\t) | rpl::on_next([=](FieldAutocomplete::MentionChosen data) {\n"
     "\t\tconst auto user = data.user;\n",
     "\t) | rpl::on_next([=](FieldAutocomplete::MentionChosen data) {\n"
     "\t\tif (!data.user) {\n"
     "\t\t\tfield->insertTag('@' + data.mention); // pluma: \"@all\" (task 119)\n"
     "\t\t\treturn;\n"
     "\t\t}\n"
     "\t\tconst auto user = data.user;\n"),
    (FIELD_AUTOCOMPLETE,
     "\traw->setModerateKeyActivateCallback(\n"
     "\t\tstd::move(descriptor.moderateKeyActivateCallback));\n",
     "\traw->setModerateKeyActivateCallback(\n"
     "\t\tstd::move(descriptor.moderateKeyActivateCallback));\n"
     "\traw->setThreadTop(std::move(descriptor.threadTop)); // pluma\n"),
    # The fields of a thread: the composer of a chat section (the comments to
    # a post have the post's copy as their root), the caption of files sent
    # into a thread, the caption of a message being edited.
    (COMPOSE_CONTROLS,
     "\t\t\t\treturn _moderateKeyActivateCallback(key);\n"
     "\t\t\t})\n"
     "\t\t\t: nullptr),\n"
     "\t});\n",
     "\t\t\t\treturn _moderateKeyActivateCallback(key);\n"
     "\t\t\t})\n"
     "\t\t\t: nullptr),\n"
     "\t\t.threadTop = [=] { return _topicRootId; }, // pluma: \"@all\" (task 119)\n"
     "\t});\n"),
    (SEND_FILES_BOX,
     "\t\t.sendMenuDetails = _sendMenuDetails,\n\t});\n",
     "\t\t.sendMenuDetails = _sendMenuDetails,\n"
     "\t\t.threadTop = [=] { return _replyTo.topicRootId; }, // pluma: \"@all\"\n"
     "\t});\n"),
    (EDIT_CAPTION_BOX,
     "\t\t.peer = _historyItem->history()->peer,\n"
     "\t\t.features = [=] {\n"
     "\t\t\tauto result = ChatHelpers::ComposeFeatures();\n"
     "\t\t\tresult.autocompleteCommands = false;\n"
     "\t\t\tresult.suggestStickersByEmoji = false;\n"
     "\t\t\treturn result;\n"
     "\t\t},\n"
     "\t});\n",
     "\t\t.peer = _historyItem->history()->peer,\n"
     "\t\t.features = [=] {\n"
     "\t\t\tauto result = ChatHelpers::ComposeFeatures();\n"
     "\t\t\tresult.autocompleteCommands = false;\n"
     "\t\t\tresult.suggestStickersByEmoji = false;\n"
     "\t\t\treturn result;\n"
     "\t\t},\n"
     "\t\t.threadTop = [=] { return _historyItem->replyToTop(); }, // pluma\n"
     "\t});\n"),
    # A mention "@all" opens nothing: no user is "all" (a username has at
    # least 5 characters), and the mention is of the group.
    (CLICK_HANDLER_TYPES,
     "void MentionClickHandler::onClick(ClickContext context) const {\n"
     "\tconst auto button = context.button;\n",
     "void MentionClickHandler::onClick(ClickContext context) const {\n"
     "\tif (!_tag.mid(1).compare(u\"all\"_q, Qt::CaseInsensitive)) {\n"
     "\t\treturn; // pluma: \"@all\" mentions everyone of a group (task 119)\n"
     "\t}\n"
     "\tconst auto button = context.button;\n"),
    # The server's refusal: of a message, and of an edit (the text of an
    # edit's other errors is "This message can't be edited").
    (APIWRAP,
     '\t} else if (error == u"PREMIUM_ACCOUNT_REQUIRED"_q) {\n',
     f'\t}} else if (show && error == u"{MENTION_ALL_ERROR}"_q) {{\n'
     '\t\t// pluma: "@all" only for admins (task 119).\n'
     '\t\tshow->showToast(tr::lng_pluma_mention_all_forbidden(tr::now));\n'
     '\t} else if (error == u"PREMIUM_ACCOUNT_REQUIRED"_q) {\n'),
    (HISTORY_WIDGET,
     '\t\t\t\tcontroller()->showToast(tr::lng_edit_error(tr::now));\n'
     '\t\t\t} else if (error == u"MESSAGE_NOT_MODIFIED"_q) {\n'
     '\t\t\t\tcancelEdit();\n',
     '\t\t\t\tcontroller()->showToast(tr::lng_edit_error(tr::now));\n'
     + mention_all_error_branch(3, "controller()->showToast(tr::lng_pluma_mention_all_forbidden(tr::now));")
     + '\t\t\t} else if (error == u"MESSAGE_NOT_MODIFIED"_q) {\n'
     '\t\t\t\tcancelEdit();\n'),
    (CHAT_SECTION,
     '\t\t\t\tcontroller()->showToast(tr::lng_edit_error(tr::now));\n'
     '\t\t\t} else if (error == u"MESSAGE_NOT_MODIFIED"_q) {\n'
     '\t\t\t\t_composeControls->cancelEditMessage();\n',
     '\t\t\t\tcontroller()->showToast(tr::lng_edit_error(tr::now));\n'
     + mention_all_error_branch(3, "controller()->showToast(tr::lng_pluma_mention_all_forbidden(tr::now));")
     + '\t\t\t} else if (error == u"MESSAGE_NOT_MODIFIED"_q) {\n'
     '\t\t\t\t_composeControls->cancelEditMessage();\n'),
    (SCHEDULED_SECTION,
     '\t\t\tcontroller()->showToast(tr::lng_edit_error(tr::now));\n'
     '\t\t} else if (error == u"MESSAGE_NOT_MODIFIED"_q) {\n'
     '\t\t\t_composeControls->cancelEditMessage();\n',
     '\t\t\tcontroller()->showToast(tr::lng_edit_error(tr::now));\n'
     + mention_all_error_branch(2, "controller()->showToast(tr::lng_pluma_mention_all_forbidden(tr::now));")
     + '\t\t} else if (error == u"MESSAGE_NOT_MODIFIED"_q) {\n'
     '\t\t\t_composeControls->cancelEditMessage();\n'),
    (EDIT_CAPTION_BOX,
     '\t\t\t_error = tr::lng_edit_error(tr::now);\n'
     '\t\t\tupdate();\n'
     '\t\t} else if (error == u"MESSAGE_NOT_MODIFIED"_q) {\n'
     '\t\t\tcloseAfterSave();\n',
     '\t\t\t_error = tr::lng_edit_error(tr::now);\n'
     '\t\t\tupdate();\n'
     + mention_all_error_branch(2, "_error = tr::lng_pluma_mention_all_forbidden(tr::now);", "update();")
     + '\t\t} else if (error == u"MESSAGE_NOT_MODIFIED"_q) {\n'
     '\t\t\tcloseAfterSave();\n'),
)
# The places the refusal is shown: the failure of a message and of an edit
# in the main section, a chat section, the scheduled section, the caption box.
MENTION_ALL_ERROR_PLACES = {APIWRAP: 1, HISTORY_WIDGET: 1, CHAT_SECTION: 1, SCHEDULED_SECTION: 1,
                            EDIT_CAPTION_BOX: 1}
# A chatBannedRights is made in one place only, which sets the mark.
MAKES_BANNED_RIGHTS = re.compile(r"\bMTP_chatBannedRights\(")
# An enumerator of ChatRestriction on bit 31 other than MentionAll.
BIT_31 = re.compile(r"\b1U?\s*<<\s*31\b")


def mention_all_strings():
    return "".join(f'"{key}" = "{value}";\n' for key, value in MENTION_ALL_STRINGS.items())


def mention_all(tree):
    for rel, old, new in MENTION_ALL_EDITS:
        tree.replace(rel, old, new)
    tree.replace(LANG, MENTION_ALL_STRINGS_AFTER, MENTION_ALL_STRINGS_AFTER + mention_all_strings())


def verify_mention_all(tree):
    entries = [(m["key"], m["value"]) for m in lang_entries(tree.read(LANG))]
    for key, value in MENTION_ALL_STRINGS.items():
        if entries.count((key, value)) != 1 or [k for k, _ in entries].count(key) != 1:
            raise PatchError(f"{LANG}: {key} is not the text of task 119")
    for rel, old, new in MENTION_ALL_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: the edit of task 119 is not there")
    tl = [line for line in tree.read(API_TL).splitlines(keepends=True) if line.startswith("chatBannedRights#")]
    if len(tl) != 1 or not tl[0].endswith(MENTION_ALL_TL[1]):
        raise PatchError(f"{API_TL}: chatBannedRights is not the one with mention_all of task 119")
    status = tree.read(PARTICIPANT_STATUS_H)
    restriction = status[status.index("enum class ChatRestriction {"):]
    restriction = restriction[:restriction.index("\n};\n")]
    if len(BIT_31.findall(restriction)) != 1 or restriction.count("MentionAll = ") != 1:
        raise PatchError(f"{PARTICIPANT_STATUS_H}: ChatRestriction has bit 31 other than MentionAll (task 119)")
    for rel in tree.sources():
        text = tree.scan(rel)
        made = len(MAKES_BANNED_RIGHTS.findall(text))
        if made != (1 if rel == PARTICIPANT_STATUS else 0):
            raise PatchError(f"{rel}: {made} chatBannedRights made outside RestrictionsToMTP, "
                             "which sets the mark of \"@all\" (task 119)")
        shown = text.count(f'u"{MENTION_ALL_ERROR}"_q')
        if shown != MENTION_ALL_ERROR_PLACES.get(rel, 0):
            raise PatchError(f"{rel}: {shown} refusals of \"@all\", expected "
                             f"{MENTION_ALL_ERROR_PLACES.get(rel, 0)} (task 119)")


def mention_all_edited():
    """The text files mention_all() edits."""
    return tuple(dict.fromkeys(tuple(rel for rel, _, _ in MENTION_ALL_EDITS) + (LANG,)))



# --- Texts of the server's errors (task 118) ----------------------------------
# The owner's decision of 2026-11-21: a toast or box that showed the raw code
# of an error of the server (error.type(), "Error: " + code) shows a text of
# the language pack, and the code goes to the log. Lang::ErrorText
# (lang_keys.cpp) maps a code to a key; a text that is not a code (upper
# case, digits, underscores) stays as it is, so a place that shows a code or
# a text of the pack takes either.
LANG_KEYS_H = SOURCES + "/lang/lang_keys.h"
LANG_KEYS = SOURCES + "/lang/lang_keys.cpp"
# Lang::ErrorText is defined here, in the app's own target: lang_keys.cpp is
# built in td_lang, which has neither LOG nor the precompiled header's ranges.
LANG_INSTANCE = SOURCES + "/lang/lang_instance.cpp"
PASSPORT_FORM = SOURCES + "/passport/passport_form_controller.cpp"
CHECKOUT_PROCESS = SOURCES + "/payments/payments_checkout_process.cpp"
MTP_RESPONSE_H = SOURCES + "/mtproto/mtproto_response.h"
SESSION_CONTROLLER = SOURCES + "/window/window_session_controller.cpp"
STARREF_COMMON = SOURCES + "/info/bot/starref/info_bot_starref_common.cpp"
STARREF_JOIN = SOURCES + "/info/bot/starref/info_bot_starref_join_widget.cpp"
TRANSFER_GIFT_BOX = SOURCES + "/boxes/transfer_gift_box.cpp"
URL_AUTH_BOX = SOURCES + "/boxes/url_auth_box.cpp"

# Pluma's keys with their English, after the entry ERROR_TEXT_STRINGS_AFTER.
ERROR_TEXT_STRINGS_AFTER = '"lng_flood_error" = "Too many tries. Please try again later.";\n'
ERROR_TEXT_STRINGS = {
    "lng_pluma_error_unknown": "Something went wrong. Please try again later.",
    "lng_pluma_error_chat_inaccessible": "Sorry, this chat is not accessible.",
    "lng_pluma_error_user_inaccessible": "Sorry, this user is not accessible.",
    "lng_pluma_error_privacy": "Sorry, you can't do this because of the user's privacy settings.",
    "lng_pluma_error_too_long": "Sorry, this text is too long.",
}
# Each key with the codes it is for, each code once: Telegram's own text
# where upstream shows one for the code (lang.strings and the code that
# compares the code), Pluma's else. The codes are those the Pluma server
# answers (rpc_error_codes.go of its teamgram-proto), ERR_ENTERPRISE_IS_BLOCKED
# and METHOD_NOT_IMPL for what it does not serve. FLOOD_WAIT_* and
# FLOOD_PREMIUM_WAIT_* take lng_flood_error (as MTP::IsFloodError), any other
# code ERROR_TEXT_FALLBACK.
ERROR_TEXTS = (
    ("lng_cant_do_this", ("CHAT_ADMIN_REQUIRED", "CHAT_WRITE_FORBIDDEN", "RIGHT_FORBIDDEN", "USER_RESTRICTED",
                          "MESSAGE_AUTHOR_REQUIRED", "PREMIUM_ACCOUNT_REQUIRED", "BOT_ACCESS_FORBIDDEN",
                          "BOT_METHOD_INVALID", "BOT_WEBVIEW_DISABLED", "BROADCAST_REQUIRED",
                          "ERR_ENTERPRISE_IS_BLOCKED", "METHOD_NOT_IMPL")),
    ("lng_pluma_error_chat_inaccessible", ("CHANNEL_PRIVATE", "CHANNEL_INVALID", "CHAT_ID_INVALID", "PEER_ID_INVALID",
                                           "USER_BANNED_IN_CHANNEL", "CHANNEL_PUBLIC_GROUP_NA",
                                           "BROADCAST_ID_INVALID", "MEGAGROUP_ID_INVALID")),
    ("lng_pluma_error_user_inaccessible", ("USER_ID_INVALID", "PARTICIPANT_ID_INVALID", "INPUT_USER_DEACTIVATED",
                                           "USER_DEACTIVATED", "CONTACT_ID_INVALID", "BOT_INVALID")),
    ("lng_pluma_error_privacy", ("USER_PRIVACY_RESTRICTED", "USER_IS_BLOCKED")),
    ("lng_pluma_error_too_long", ("MESSAGE_TOO_LONG", "MEDIA_CAPTION_TOO_LONG", "CHAT_ABOUT_TOO_LONG")),
    ("lng_message_not_found", ("MESSAGE_ID_INVALID", "MSG_ID_INVALID")),
    ("lng_edit_error", ("MESSAGE_NOT_MODIFIED", "MESSAGE_EDIT_TIME_EXPIRED")),
    ("lng_username_invalid", ("USERNAME_INVALID",)),
    ("lng_username_occupied", ("USERNAME_OCCUPIED",)),
    ("lng_group_invite_bad_link", ("INVITE_HASH_EXPIRED", "INVITE_HASH_INVALID", "INVITE_HASH_EMPTY",
                                   "INVITE_SLUG_EXPIRED", "INVITE_SLUG_EMPTY")),
    ("lng_group_full", ("USERS_TOO_MUCH",)),
    ("lng_group_request_sent", ("INVITE_REQUEST_SENT",)),
    ("lng_error_schedule_limit", ("SCHEDULE_TOO_MUCH",)),
    ("lng_error_noforwards_user", ("CHAT_FORWARDS_RESTRICTED",)),
    ("lng_failed_add_not_mutual", ("USER_NOT_MUTUAL_CONTACT",)),
    ("lng_cant_invite_banned", ("USER_KICKED",)),
    ("lng_error_cant_add_bot", ("BOT_GROUPS_BLOCKED",)),
    ("lng_cant_invite_bot_to_channel", ("USER_BOT",)),
    ("lng_error_admin_limit", ("ADMINS_TOO_MUCH",)),
    ("lng_error_user_admin_invalid", ("USER_ADMIN_INVALID",)),
    ("lng_error_add_admin_not_member", ("CHAT_ADMIN_INVITE_REQUIRED",)),
    ("lng_error_you_blocked_user", ("YOU_BLOCKED_USER",)),
    ("lng_stickers_not_found", ("STICKERSET_INVALID",)),
    ("lng_edit_media_invalid_file", ("MEDIA_INVALID",)),
    ("lng_bad_phone", ("PHONE_NUMBER_INVALID",)),
    ("lng_bad_code", ("PHONE_CODE_INVALID", "PHONE_CODE_EMPTY")),
    ("lng_signin_wrong_code", ("CODE_INVALID",)),
    ("lng_error_phone_flood", ("PHONE_NUMBER_FLOOD",)),
    ("lng_bad_name", ("FIRSTNAME_INVALID", "LASTNAME_INVALID")),
    ("lng_cloud_password_bad_email", ("EMAIL_INVALID",)),
    ("lng_signin_bad_password", ("PASSWORD_HASH_INVALID",)),
)
ERROR_TEXT_FALLBACK = "lng_pluma_error_unknown"
ERROR_TEXT_DECLARATION = (
    "[[nodiscard]] tr::phrase<> WeekdayFull(int index);\n\n} // namespace Lang\n",
    "[[nodiscard]] tr::phrase<> WeekdayFull(int index);\n\n"
    "// pluma: the text a user sees for an error of the server: the code of an\n"
    "// RPC error becomes a text of the language pack and goes to the log; any\n"
    "// other text stays as it is (task 118).\n"
    "[[nodiscard]] QString ErrorText(const QString &error);\n\n} // namespace Lang\n")
ERROR_TEXT_DEFINITION_AFTER = "} // namespace details\n"


def error_text_definition():
    """Lang::ErrorText of ERROR_TEXTS."""
    known = "".join(f'\t\tKnown{{ "{code}", tr::{key} }},\n' for key, codes in ERROR_TEXTS for code in codes)
    return ("\n// pluma: Telegram's text for a code where upstream shows one, Pluma's\n"
            "// else; the codes are those the Pluma server answers (task 118).\n"
            "QString ErrorText(const QString &error) {\n"
            "\tconst auto code = !error.isEmpty() && ranges::all_of(error, [](QChar ch) {\n"
            "\t\tconst auto c = ch.unicode();\n"
            "\t\treturn (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || (c == '_');\n"
            "\t});\n"
            "\tif (!code) {\n"
            "\t\treturn error;\n"
            "\t}\n"
            "\tLOG((\"Server Error: %1, shown as a text.\").arg(error));\n"
            "\tif (error.startsWith(u\"FLOOD_WAIT_\"_q)\n"
            "\t\t|| error.startsWith(u\"FLOOD_PREMIUM_WAIT_\"_q)) {\n"
            "\t\treturn tr::lng_flood_error(tr::now);\n"
            "\t}\n"
            "\tstruct Known {\n"
            "\t\tconst char *code = nullptr;\n"
            "\t\ttr::phrase<> phrase;\n"
            "\t};\n"
            "\tstatic const auto kKnown = std::array{\n"
            + known +
            "\t};\n"
            "\tfor (const auto &known : kKnown) {\n"
            "\t\tif (error == QLatin1String(known.code)) {\n"
            "\t\t\treturn known.phrase(tr::now);\n"
            "\t\t}\n"
            "\t}\n"
            f"\treturn tr::{ERROR_TEXT_FALLBACK}(tr::now);\n"
            "}\n")


def error_text_wrap(call):
    """'f(arg)' as 'f(Lang::ErrorText(arg))'."""
    i = call.index("(")
    return call[:i + 1] + "Lang::ErrorText(" + call[i + 1:-1] + "))"


# The places that showed a code, as (file, the call, how many times the file
# has it, all of them such places): the argument, the code of the error
# (error.type(), or the QString a request's fail gives), is wrapped in
# Lang::ErrorText. Upstream line numbers of 7.4.1 in the registry entry.
ERROR_TEXT_CALLS = tuple((SOURCES + "/" + rel, call, count) for rel, call, count in (
    ("api/api_compose_with_ai.cpp", "showToast(type)", 1),
    ("api/api_earn.cpp", "showToast(message)", 1),
    ("api/api_suggest_post.cpp", "showToast(error.type())", 3),
    ("apiwrap.cpp", "showToast(error)", 2),
    ("boxes/compose_ai_box.cpp", "showError(error.type())", 2),
    ("boxes/create_ai_box.cpp", "showToast(error.type())", 1),
    ("boxes/create_ai_tone_box.cpp", "showToast(error.type())", 1),
    ("boxes/edit_todo_list_box.cpp", "showToast(error)", 1),
    ("boxes/filters/edit_filter_links.cpp", "showToast(error)", 1),
    ("boxes/gift_premium_box.cpp", "showToast(error)", 1),
    ("boxes/peers/community_box.cpp", "showToast(error.type())", 1),
    ("boxes/peers/create_managed_bot_box.cpp", "showToast(type)", 1),
    ("boxes/peers/edit_participants_box.cpp", "showToast(error.type())", 5),
    ("boxes/peers/edit_participants_box.cpp", "showToast(errorType)", 1),
    ("boxes/peers/edit_peer_color_box.cpp", "showToast(error.type())", 1),
    ("boxes/peers/edit_peer_color_box.cpp", "showToast(type)", 1),
    ("boxes/peers/edit_peer_info_box.cpp", "showToast(error.type())", 9),
    ("boxes/peers/edit_peer_info_box.cpp", "showToast(type)", 3),
    ("boxes/peers/manage_community_box.cpp", "showToast(error.type())", 1),
    ("boxes/peers/verify_peers_box.cpp", "showToast(error)", 2),
    ("boxes/preview_ai_tone_box.cpp", "showToast(error.type())", 2),
    ("boxes/send_gif_with_caption_box.cpp", "showToast(e)", 1),
    ("boxes/star_gift_box.cpp", "showToast(error.type())", 3),
    ("boxes/star_gift_box.cpp", "showToast(type)", 3),
    ("boxes/sticker_set_box.cpp", "showToast(error)", 1),
    ("boxes/sticker_set_cover.cpp", "showToast(error.type())", 1),
    ("boxes/sticker_set_box.cpp", "showToast(error.type())", 3),
    ("boxes/transfer_gift_box.cpp", "showToast(error.type())", 2),
    ("boxes/transfer_gift_box.cpp", "showToast(type)", 1),
    ("boxes/url_auth_box.cpp", "showToast(error.type())", 1),
    ("core/local_url_handlers.cpp", "showToast(error.type())", 1),
    ("data/components/recent_shared_media_gifts.cpp", "showToast(error.type())", 1),
    ("history/view/media/history_view_premium_gift.cpp", "showToast(error.type())", 1),
    ("info/bot/earn/info_bot_earn_list.cpp", "showToast(error)", 1),
    ("info/channel_statistics/boosts/create_giveaway_box.cpp", "showToast(error)", 3),
    ("info/channel_statistics/earn/info_channel_earn_list.cpp", "showToast(e)", 1),
    ("info/channel_statistics/earn/info_channel_earn_list.cpp", "showToast(error)", 2),
    ("info/community_requests/info_community_requests_widget.cpp", "showToast(error)", 2),
    ("info/peer_gifts/info_peer_gifts_collections.cpp", "showToast(error.type())", 1),
    ("info/peer_gifts/info_peer_gifts_widget.cpp", "showToast(error.type())", 5),
    ("info/profile/info_profile_actions.cpp", "showToast(error)", 1),
    ("info/stories/info_stories_albums.cpp", "showToast(type)", 1),
    ("info/stories/info_stories_inner_widget.cpp", "showToast(error.type())", 1),
    ("inline_bots/bot_attach_web_view.cpp", "showToast(error.type())", 4),
    ("intro/intro_code.cpp", "rpl::single(err)", 1),
    ("intro/intro_password_check.cpp", "rpl::single(type)", 2),
    ("intro/intro_phone.cpp", "rpl::single(err)", 1),
    ("intro/intro_qr.cpp", "rpl::single(error)", 1),
    ("intro/intro_qr.cpp", "rpl::single(error.type())", 1),
    ("intro/intro_signup.cpp", "rpl::single(err)", 1),
    ("intro/intro_widget.cpp", "rpl::single(type)", 1),
    ("settings/business/settings_away_message.cpp", "showToast(error)", 1),
    ("settings/business/settings_greeting.cpp", "showToast(error)", 1),
    ("settings/business/settings_working_hours.cpp", "showToast(error)", 1),
    ("settings/sections/settings_business.cpp", "showToast(error)", 1),
    ("settings/sections/settings_credits.cpp", "showToast(error)", 1),
    ("settings/settings_credits_graphics.cpp", "showToast(e)", 2),
    ("settings/settings_credits_graphics.cpp", "showToast(error)", 1),
    ("settings/settings_credits_graphics.cpp", "showToast(error.type())", 2),
    ("ui/boxes/peer_qr_box.cpp", "showToast(error)", 1),
    ("wallet/wallet_collectibles.cpp", "showToast(error.type())", 1),
    ("wallet/wallet_ton_connect.cpp", "showToast(error)", 1),
    ("window/themes/window_theme_editor_box.cpp", "showToast(error)", 1),
    ("window/window_peer_menu.cpp", "showToast(error.type())", 1),
    ("window/window_peer_menu.cpp", "showToast(error)", 1),
))
# The places that showed "Error: " or "Failed: " and a code, a code after a
# text, or a code as the second choice: (file, old, new, how many times).
ERROR_TEXT_EDITS = (
    (LOCAL_URL_HANDLERS, 'u"Error: "_q + error.type()', "Lang::ErrorText(error.type())", 5),
    (SESSION_CONTROLLER, 'u"Error: "_q + error.type()', "Lang::ErrorText(error.type())", 3),
    (SESSION_CONTROLLER, 'showToast(u"Error: "_q + type);', "showToast(Lang::ErrorText(type));", 1),
    (STARREF_COMMON, 'u"Failed: "_q + error.type()', "Lang::ErrorText(error.type())", 1),
    (STARREF_COMMON, 'showToast(u"Failed: "_q + error);', "showToast(Lang::ErrorText(error));", 1),
    (STARREF_JOIN, 'u"Failed: "_q + error.type()', "Lang::ErrorText(error.type())", 1),
    (TRANSFER_GIFT_BOX, "\t\t\t\t? Lang::Hard::ServerError()\n\t\t\t\t: error.type());\n",
     "\t\t\t\t? Lang::Hard::ServerError()\n\t\t\t\t: Lang::ErrorText(error.type()));\n", 1),
    (URL_AUTH_BOX, "\t\t\t\t\t\t\t\ttr::now)\n\t\t\t\t\t\t\t: error.type());\n",
     "\t\t\t\t\t\t\t\ttr::now)\n\t\t\t\t\t\t\t: Lang::ErrorText(error.type()));\n", 1),
    (PASSPORT_FORM, 'Lang::Hard::SecureAcceptError() + "\\n" + error.type()));\n',
     'Lang::Hard::SecureAcceptError() + "\\n" + Lang::ErrorText(error.type())));\n', 1),
    (PASSPORT_FORM, "\t\t\t+ '\\n'\n\t\t\t+ error.type()));\n",
     "\t\t\t+ '\\n'\n\t\t\t+ Lang::ErrorText(error.type())));\n", 1),
    (PASSPORT_FORM, 'Lang::Hard::SecureSaveError() + "\\n" + error.type()));\n',
     'Lang::Hard::SecureSaveError() + "\\n" + Lang::ErrorText(error.type())));\n', 1),
    (PASSPORT_FORM, "\t\t\t_passwordError.fire_copy(error.type());\n",
     "\t\t\t_passwordError.fire(Lang::ErrorText(error.type()));\n", 1),
    (PASSPORT_FORM, "\t\t\t\t\tverificationError(nonconst, error.type());\n",
     "\t\t\t\t\tverificationError(nonconst, Lang::ErrorText(error.type()));\n", 2),
    (PASSPORT_FORM, '\t\t\ttr::lng_passport_form_error(tr::now) + "\\n" + error);\n',
     '\t\t\ttr::lng_passport_form_error(tr::now) + "\\n" + Lang::ErrorText(error));\n', 1),
    (CHECKOUT_PROCESS, '\t\t\t_panel->showCriticalError({ "Error: " + id });\n',
     "\t\t\t_panel->showCriticalError({ Lang::ErrorText(id) });\n", 1),
    (CHECKOUT_PROCESS, '\t\t\tshowToast({ "Error: " + id });\n',
     "\t\t\tshowToast({ Lang::ErrorText(id) });\n", 2),
    # After Telegram's text that the card has not been billed: the code
    # alone, which goes to the log.
    (CHECKOUT_PROCESS, '\t\t\tshowToast({ "Error: " + id + ". Your card has not been billed." });\n',
     '\t\t\tLOG(("Payments Error: %1").arg(id)); // pluma: not to the user (task 118)\n', 1),
    # MTP::ShowErrorFallback, which any request's fail may call.
    (MTP_RESPONSE_H, "#include \"base/flat_set.h\"\n\nclass QDebug;\n",
     "#include \"base/flat_set.h\"\n"
     "\n"
     "namespace Lang {\n"
     "[[nodiscard]] QString ErrorText(const QString &error); // pluma: task 118\n"
     "} // namespace Lang\n"
     "\n"
     "class QDebug;\n", 1),
    (MTP_RESPONSE_H, "\t\tshow->showToast(error.type());\n",
     "\t\tshow->showToast(Lang::ErrorText(error.type())); // pluma: task 118\n", 1),
)
# A UI call whose argument has the code of an error not wrapped in
# Lang::ErrorText (verify_error_texts). The sources that compare codes pass
# them to these calls only through a variable, which ERROR_TEXT_CALLS lists.
ERROR_TEXT_SINK = re.compile(r"\b(?:showToast|Toast::Show|showError|showPhoneError|showCodeError|"
                             r"showCriticalError|MakeInformBox|showServerError)\(")
ERROR_TEXT_RAW = re.compile(r"(?<!ErrorText\()(?<![=!]= )\b\w+\.type\(\)(?!\s*[=!]=)|\"(?:Error|Failed): \"")


def ui_call_args(text):
    """The argument texts of the UI calls of ERROR_TEXT_SINK in a source."""
    for m in ERROR_TEXT_SINK.finditer(text):
        depth = 0
        for j in range(m.end() - 1, len(text)):
            if text[j] == "(":
                depth += 1
            elif text[j] == ")":
                depth -= 1
                if not depth:
                    yield text[m.end():j]
                    break


def error_text_strings():
    return "".join(f'"{key}" = "{value}";\n' for key, value in ERROR_TEXT_STRINGS.items())


def error_texts(tree):
    """Texts of the language pack in place of the codes of the server's
    errors (task 118)."""
    tree.replace(LANG, ERROR_TEXT_STRINGS_AFTER, ERROR_TEXT_STRINGS_AFTER + error_text_strings())
    tree.replace(LANG_KEYS_H, *ERROR_TEXT_DECLARATION)
    tree.replace(LANG_INSTANCE, ERROR_TEXT_DEFINITION_AFTER, ERROR_TEXT_DEFINITION_AFTER + error_text_definition())
    for rel, call, count in ERROR_TEXT_CALLS:
        tree.replace(rel, call, error_text_wrap(call), count=count)
    for rel, old, new, count in ERROR_TEXT_EDITS:
        tree.replace(rel, old, new, count=count)


def verify_error_texts(tree):
    entries = [(m["key"], m["value"]) for m in lang_entries(tree.read(LANG))]
    keys = {key for key, _ in entries}
    for key, value in ERROR_TEXT_STRINGS.items():
        if entries.count((key, value)) != 1 or [k for k, _ in entries].count(key) != 1:
            raise PatchError(f"{LANG}: {key} is not the text of task 118")
    codes = [code for _, cs in ERROR_TEXTS for code in cs]
    if len(codes) != len(set(codes)):
        raise PatchError("ERROR_TEXTS: a code has two keys")
    for key, _ in ERROR_TEXTS + ((ERROR_TEXT_FALLBACK, ()), ("lng_flood_error", ())):
        if key not in keys:
            raise PatchError(f"{LANG}: no {key}, the text of an error of the server (task 118)")
    if tree.read(LANG_KEYS_H).count(ERROR_TEXT_DECLARATION[1]) != 1 \
            or tree.read(LANG_INSTANCE).count(error_text_definition()) != 1:
        raise PatchError(f"{LANG_INSTANCE}: Lang::ErrorText is not that of ERROR_TEXTS (task 118)")
    # A place may take the text of both tables (local_url_handlers.cpp).
    for rel, call, count in ERROR_TEXT_CALLS:
        text = tree.read(rel)
        if text.count(error_text_wrap(call)) < count or call in text:
            raise PatchError(f"{rel}: {call} shows the code of an error, not its text (task 118)")
    for rel, old, new, count in ERROR_TEXT_EDITS:
        text = tree.read(rel)
        if text.count(new) < count or old in text:
            raise PatchError(f"{rel}: the edit of task 118 is not there")
    for rel in tree.sources():
        raw = sum(1 for args in ui_call_args(tree.scan(rel)) if ERROR_TEXT_RAW.search(args))
        if raw:
            raise PatchError(f"{rel}: places that show the code of an error: {raw} (task 118)")


def error_texts_edited():
    """The text files error_texts() edits."""
    return tuple(dict.fromkeys((LANG, LANG_KEYS_H, LANG_INSTANCE) + tuple(rel for rel, _, _ in ERROR_TEXT_CALLS)
                               + tuple(rel for rel, _, _, _ in ERROR_TEXT_EDITS)))


# --- The Music section ----------------------------------------------------------
# Task 141 of the server repository (ADR 0077, sections 11 and 12). The section is
# code of its own, too large to be strings of this script: real sources in
# music/src of this repository, which the patch copies into
# Telegram/SourceFiles/pluma_music and lists for CMake, so that the build compiles
# them with the app (ci/build-linux.sh, ci/windows.sh, ci/macos.sh: the build jobs
# of CI).
# - The .cpp and .h files join the sources of the Telegram target, the .style
#   files the styles of td_ui (generated as styles/style_<name>.h); the listing
#   is made from the folder, in its order. Upstream has no such folder, and the
#   patch replaces none of its files.
# - music/strings.json is the section's table of texts, one for the five clients,
#   with the key of each (ci/music.py, the same file in the five repositories,
#   checks it). The app bundles English alone (the other languages come from the
#   server's pack, pkg/langpack/own.json); its keys go to lang.strings before its
#   end.
# - The texts the user sees are keys of the table: a literal given to a widget
#   or a call that shows text fails the check, and so does a key of the section
#   the table lacks. A key the app does not use is no error: the string may be
#   another client's.
# - The section talks to Pluma only (ADR 0077, section 12): no string literal of
#   the catalog and no text of the table may name a host, an IP address or a URL,
#   except what MUSIC_HOSTS_ALLOWED allows; the addresses of Pluma come from the
#   server.
# - The name of the engine behind the section never shows (ENGINE_NAME_SHA256).
MUSIC = pathlib.Path(__file__).resolve().parent.parent / "music"
MUSIC_SOURCES = MUSIC / "src"
MUSIC_FOLDER = "pluma_music"
MUSIC_TREE = f"{SOURCES}/{MUSIC_FOLDER}"
TD_UI_CMAKE = "Telegram/cmake/td_ui.cmake"
MUSIC_SUFFIXES = (".cpp", ".h", ".style")
MUSIC_LANGUAGES = ("en",)
MUSIC_KEY_USE = re.compile(r"\btr::(lng_pluma_music\w*)\b")
# Where the listing goes: the sources of the Telegram target, after its
# styles; the styles of td_ui, at the end of their list; the keys, before the
# end of lang.strings.
MUSIC_SOURCES_AFTER = "nice_target_sources(Telegram ${src_loc}\nPRIVATE\n    ${style_files}\n\n"
MUSIC_STYLES_BEFORE = ")\n\nset(dependent_style_files\n"
MUSIC_STRINGS_BEFORE = "\n// Keys finished\n"
# The hosts the section may name, Pluma's own: the one a sign-in to another music
# service starts at, which the links of the app must not lead away from.
MUSIC_HOSTS_ALLOWED = frozenset({"oauth.sckra.dev"})
# The widgets and calls that show the text they are given. A literal with a
# letter in their arguments is a text the user sees, which must be a key of
# the table instead.
MUSIC_TEXT_SINKS = re.compile(
    r"\b(?:setText|setMarkedText|setTitle|setSubtitle|setPlaceholder|setAbout|setDescription|setTooltip"
    r"|setToolTip|setAccessibleName|showToast|Toast::Show|single|FlatLabel|RoundButton|FlatButton|LinkButton"
    r"|SettingsButton|addAction|AddButton\w*|AddSubsectionTitle|AddDividerText|MakeInformBox|MakeConfirmBox"
    r"|InformBox|ConfirmBox)\s*\(|\b(?:CreateChild|object_ptr|make_unique)\s*<[^<>;]*(?:<[^<>;]*>[^<>;]*)*>\s*\(")
CODE_ESCAPE = re.compile(r"\\(?:x([0-9A-Fa-f]{2})|u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8}))")

# Addresses in a text. A host name is a dotted name whose last label is a
# top-level domain this check knows: every country's and the common generic
# ones. A dotted name of the code (a class, a file) ends otherwise.
ADDRESS_COUNTRY_TLDS = frozenset("""
ac ad ae af ag ai al am ao aq ar as at au aw ax az ba bb bd be bf bg bh bi bj bm bn bo bq br bs bt bv bw by
bz ca cc cd cf cg ch ci ck cl cm cn co cr cu cv cw cx cy cz de dj dk dm do dz ec ee eg er es et eu fi fj fk
fm fo fr ga gb gd ge gf gg gh gi gl gm gn gp gq gr gs gt gu gw gy hk hm hn hr ht hu id ie il im in io iq ir
is it je jm jo jp ke kg kh ki km kn kp kr kw ky kz la lb lc li lk lr ls lt lu lv ly ma mc md me mg mh mk ml
mm mn mo mp mq mr ms mt mu mv mw mx my mz na nc ne nf ng ni nl no np nr nu nz om pa pe pf pg ph pk pl pm pn
pr ps pt pw py qa re ro rs ru rw sa sb sc sd se sg sh si sj sk sl sm sn so sr ss st su sv sx sy sz tc td tf
tg th tj tk tl tm tn to tr tt tv tw tz ua ug uk us uy uz va vc ve vg vi vn vu wf ws ye yt za zm zw
""".split())
ADDRESS_GENERIC_TLDS = frozenset("""
com net org info biz name pro edu gov mil int arpa aero asia cat coop jobs mobi museum post tel travel xxx
app dev page cloud online site website web space store shop tech top xyz club live stream video audio music
radio media news blog link click world today life fun digital network services systems solutions agency
studio design art email zone one global group company center academy expert guru support host hosting
download watch tube movie film show photo photos pics pictures gallery social chat game games play band fans
rocks ninja lol wtf local localdomain internal lan home onion test example invalid google youtube apple
amazon microsoft yandex spotify deezer
""".split())
ADDRESS_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://([^/?#\s\"'\\]*)", re.I)
ADDRESS_SCHEME = re.compile(r"(?<![\w.+-])(?:https?|wss?|s?ftps?|rtmps?|rtsp|mailto)(?![\w+-])", re.I)
ADDRESS_IPV4 = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])")
ADDRESS_IPV6 = re.compile(r"(?<![\w:.])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![\w:.])")
ADDRESS_HOST = re.compile(r"(?<![\w.-])(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+([a-z]{2,63})(?![\w-])", re.I)
ADDRESS_LOCALHOST = re.compile(r"(?<![\w.-])localhost(?![\w-])", re.I)

# The name of the engine behind the Music section (ADR 0077, section 3) never
# shows: in the app, in its strings and in this repository. Its terms forbid the
# name, and the check carries only its SHA-256, so as not to name it either.
# Words are split at changes of case and at anything but letters and digits.
ENGINE_NAME_SHA256 = "e5cd9f39c603e01d4b322fdd96c2fc0e385bf4eaebee85e5682879c6ae4f3a57"
WORD_PART = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|[0-9]+")


def engine_name_found(text):
    """Whether text names the engine of the Music section."""
    for word in re.findall(r"[A-Za-z0-9]+", text):
        for part in WORD_PART.findall(word):
            if hashlib.sha256(part.lower().encode()).hexdigest() == ENGINE_NAME_SHA256:
                return True
    return False


def addresses(text):
    """The host names, IP addresses and URLs text names, but those
    MUSIC_HOSTS_ALLOWED allows."""
    allowed = MUSIC_HOSTS_ALLOWED
    found = []
    for m in ADDRESS_URL.finditer(text):
        host = m.group(1).rpartition("@")[2]
        host = host[1:host.find("]")] if host.startswith("[") else host.partition(":")[0]
        if host.lower() not in allowed:
            found.append(m.group(0))
    rest = ADDRESS_URL.sub(" ", text)
    found += [m.group(0) for m in ADDRESS_SCHEME.finditer(rest)]
    for regex in (ADDRESS_IPV4, ADDRESS_IPV6):
        for m in regex.finditer(rest):
            try:
                ipaddress.ip_address(m.group(0))
            except ValueError:
                continue
            if m.group(0).lower() not in allowed:
                found.append(m.group(0))
    for m in ADDRESS_HOST.finditer(rest):
        tld = m.group(1).lower()
        if (tld in ADDRESS_COUNTRY_TLDS or tld in ADDRESS_GENERIC_TLDS) and m.group(0).lower() not in allowed:
            found.append(m.group(0))
    found += [m.group(0) for m in ADDRESS_LOCALHOST.finditer(rest) if m.group(0).lower() not in allowed]
    return found


def _code_literal(m):
    """The text of a string literal CODE_STRING found, its escapes of
    characters read; None for a comment or a character."""
    s = m.group(0)
    if s.startswith(("/", "'")):
        return None
    body = m.group(2) if s.startswith("R") else s[1:-1]
    return CODE_ESCAPE.sub(lambda e: chr(int(next(g for g in e.groups() if g), 16)), body)


def code_literals(text):
    """The string literals of C++ or style source, comments aside."""
    return [literal for literal in map(_code_literal, CODE_STRING.finditer(text)) if literal is not None]


def _call_arguments(text, start):
    """What lies between the parenthesis that opens at start - 1 and the one
    that closes it."""
    depth = 1
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[start:i]
    return text[start:]


def code_user_texts(text):
    """The literals with a letter given to a widget or a call that shows
    text."""
    literals = []

    def mask(m):
        literal = _code_literal(m)
        if literal is None:
            return " " if m.group(0).startswith("/") else "' '"
        literals.append(literal)
        return f'"\0{len(literals) - 1}\0"'

    masked = CODE_STRING.sub(mask, text)
    found = []
    for m in MUSIC_TEXT_SINKS.finditer(masked):
        for index in re.findall(r'"\0(\d+)\0"', _call_arguments(masked, m.end())):
            literal = literals[int(index)]
            if any(ch.isalpha() for ch in literal):
                found.append(f'{m.group(0)}"{literal}"')
    return found


# --- round videos longer than a minute ------------------------------------------
# Owner, 2026-12-26 (task 169): a round video is not cut at 60 seconds. It is
# recorded up to the length of a voice message (history_view_voice_record_bar.cpp,
# kAudioVoiceMaxLength, 100 minutes).
# Owner, 2026-12-27 (task 170): the ring that counted the minute is a living
# contour: two soft waves around the circle grow with the voice, a thin ring
# stays; on a pause the waves lie down. One formula in the five clients, in
# units of 1/166 of the circle's radius. The loudness is counted here: the
# recorder's own level takes the samples as unsigned, so any sound is loudest.
# The strip of
# little frames shown over the recording keeps the size upstream gives it for a
# minute: when it is full, every other frame goes, and the next ones are taken
# half as often.
ROUND_VIDEO_RECORDER = SOURCES + "/ui/controls/round_video_recorder.cpp"
ROUND_VIDEO_RECORDER_H = SOURCES + "/ui/controls/round_video_recorder.h"
ROUND_VIDEO_LENGTH_EDITS = (
    (ROUND_VIDEO_RECORDER,
     "constexpr auto kMaxDuration = 60 * crl::time(1000);\n",
     "// pluma: no limit of a minute, only the voice messages'; the\n"
     "// minithumbs are of a minute.\n"
     "constexpr auto kMaxDuration = 100 * 60 * crl::time(1000);\n"
     "constexpr auto kThumbsDuration = 60 * crl::time(1000);\n"),
    (ROUND_VIDEO_RECORDER,
     "\tcrl::time _minithumbNextTimestamp = 0;\n",
     "\tcrl::time _minithumbNextTimestamp = 0;\n"
     "\tcrl::time _minithumbStep = crl::time(1000) / kMinithumbsPerSecond;\n"),
    (ROUND_VIDEO_RECORDER,
     "\t_minithumbNextTimestamp = 0;\n\t_finished = false;\n",
     "\t_minithumbNextTimestamp = 0;\n"
     "\tif (_minithumbsCount > 0) {\n"
     "\t\t_minithumbStep = std::max(\n"
     "\t\t\t_minithumbStep,\n"
     "\t\t\t_previous.duration / _minithumbsCount);\n"
     "\t}\n"
     "\t_finished = false;\n"),
    (ROUND_VIDEO_RECORDER,
     "\t_minithumbNextTimestamp += crl::time(1000) / kMinithumbsPerSecond;\n",
     "\tconst auto capacity = kMinithumbsInRow\n"
     "\t\t* (_minithumbs.height() / _minithumbSize);\n"
     "\tif (_minithumbsCount >= capacity) {\n"
     "\t\tconst auto tile = [&](int index) {\n"
     "\t\t\treturn QRect(\n"
     "\t\t\t\t(index % kMinithumbsInRow) * _minithumbSize,\n"
     "\t\t\t\t(index / kMinithumbsInRow) * _minithumbSize,\n"
     "\t\t\t\t_minithumbSize,\n"
     "\t\t\t\t_minithumbSize);\n"
     "\t\t};\n"
     "\t\tconst auto half = _minithumbsCount / 2;\n"
     "\t\tauto p = QPainter(&_minithumbs);\n"
     "\t\tp.setCompositionMode(QPainter::CompositionMode_Source);\n"
     "\t\tfor (auto i = 1; i < half; ++i) {\n"
     "\t\t\tp.drawImage(tile(i), _minithumbs.copy(tile(i * 2)));\n"
     "\t\t}\n"
     "\t\t_minithumbsCount = half;\n"
     "\t\t_minithumbStep *= 2;\n"
     "\t}\n"
     "\t_minithumbNextTimestamp += _minithumbStep;\n"),
    (ROUND_VIDEO_RECORDER,
     "\tconst auto seconds = (kMaxDuration + 999) / 1000;\n",
     "\tconst auto seconds = (kThumbsDuration + 999) / 1000;\n"),
    (ROUND_VIDEO_RECORDER,
     "\t\tconst auto progress = (update.samples * crl::time(1000))\n"
     "\t\t\t/ float64(kAudioFrequency * kMaxDuration);\n"
     "\t\tprogressTo(progress);\n",
     "\t\tif (update.samples > 0) {\n"
     "\t\t\tprogressTo(1.);\n"
     "\t\t\tif (!_contourAnimation.animating()) {\n"
     "\t\t\t\t_contourLast = 0;\n"
     "\t\t\t\t_contourAnimation.start();\n"
     "\t\t\t}\n"
     "\t\t}\n"),
    (ROUND_VIDEO_RECORDER,
     "Fn<void(Media::Capture::Chunk)> RoundVideoRecorder::audioChunkProcessor() {\n"
     "\treturn [weak = _private.weak()](Media::Capture::Chunk chunk) {\n",
     "Fn<void(Media::Capture::Chunk)> RoundVideoRecorder::audioChunkProcessor() {\n"
     "\treturn [weak = _private.weak(), voice = _voice](\n"
     "\t\t\tMedia::Capture::Chunk chunk) {\n"
     "\t\tvoice->store(VoiceLevel(chunk));\n"),
    (ROUND_VIDEO_RECORDER,
     "[[nodiscard]] QImage CircularTextImage(\n",
     "// pluma: 0 at -45 dB and below, 1 at -12 dB and above.\n"
     "[[nodiscard]] float64 VoiceLevel(const Media::Capture::Chunk &chunk) {\n"
     "\tconst auto count = int(chunk.samples.size() / sizeof(int16));\n"
     "\tif (!count) {\n"
     "\t\treturn 0.;\n"
     "\t}\n"
     "\tconst auto data = reinterpret_cast<const int16*>(\n"
     "\t\tchunk.samples.constData());\n"
     "\tauto sum = 0.;\n"
     "\tfor (auto i = 0; i != count; ++i) {\n"
     "\t\tconst auto value = data[i] / 32768.;\n"
     "\t\tsum += value * value;\n"
     "\t}\n"
     "\tconst auto decibels = 10. * std::log10(std::max(1e-10, sum / count));\n"
     "\treturn std::clamp((decibels + 45.) / 33., 0., 1.);\n"
     "}\n\n"
     "// pluma: a soft wave around the circle being recorded.\n"
     "[[nodiscard]] QPainterPath ContourWave(\n"
     "\t\tQPointF center,\n"
     "\t\tfloat64 radius,\n"
     "\t\tfloat64 amplitude,\n"
     "\t\tfloat64 phase) {\n"
     "\tconstexpr auto kPoints = 120;\n"
     "\tauto points = QPolygonF();\n"
     "\tpoints.reserve(kPoints);\n"
     "\tfor (auto i = 0; i != kPoints; ++i) {\n"
     "\t\tconst auto angle = i * 2. * M_PI / kPoints;\n"
     "\t\tconst auto wave = std::sin(angle * 3 + phase)\n"
     "\t\t\t+ 0.7 * std::sin(angle * 5 - phase * 1.3)\n"
     "\t\t\t+ 0.5 * std::sin(angle * 2 + phase * 0.7);\n"
     "\t\tconst auto r = radius + amplitude * (1. + wave * 0.42);\n"
     "\t\tpoints.push_back(center\n"
     "\t\t\t+ QPointF(std::cos(angle) * r, std::sin(angle) * r));\n"
     "\t}\n"
     "\tauto result = QPainterPath();\n"
     "\tresult.addPolygon(points);\n"
     "\tresult.closeSubpath();\n"
     "\treturn result;\n"
     "}\n\n"
     "[[nodiscard]] QImage CircularTextImage(\n"),
    (ROUND_VIDEO_RECORDER,
     "\treturn progressAnimationCallback(now);\n}) {\n",
     "\treturn progressAnimationCallback(now);\n})\n"
     ", _contourAnimation([=](crl::time now) {\n"
     "\treturn contourAnimationCallback(now);\n}) {\n"),
    (ROUND_VIDEO_RECORDER,
     "void RoundVideoRecorder::preparePlaceholder(const QImage &placeholder) {\n",
     "bool RoundVideoRecorder::contourAnimationCallback(crl::time now) {\n"
     "\tconst auto dt = _contourLast\n"
     "\t\t? std::min((now - _contourLast) / 1000., 0.05)\n"
     "\t\t: 0.;\n"
     "\t_contourLast = now;\n"
     "\tconst auto level = _paused ? 0. : _voice->load();\n"
     "\t_contourLevel += (level - _contourLevel)\n"
     "\t\t* std::min(1., dt * (level > _contourLevel ? 14. : 5.));\n"
     "\t_contourLive += ((_paused ? 0. : 1.) - _contourLive)\n"
     "\t\t* std::min(1., dt * 6.);\n"
     "\t_contourTime += dt * _contourLive;\n"
     "\t_preview->update();\n"
     "\tif (_paused && _contourLive < 0.01) {\n"
     "\t\t_contourLive = 0.;\n"
     "\t\treturn false;\n"
     "\t}\n"
     "\treturn true;\n"
     "}\n\n"
     "void RoundVideoRecorder::preparePlaceholder(const QImage &placeholder) {\n"),
    (ROUND_VIDEO_RECORDER,
     "\t\t\tp.drawImage(inner, _framePrepared);\n\n"
     "\t\t\tauto hq = PainterHighQualityEnabler(p);\n"
     "\t\t\tp.setPen(QPen(\n"
     "\t\t\t\tQt::white,\n"
     "\t\t\t\t_progressStroke,\n"
     "\t\t\t\tQt::SolidLine,\n"
     "\t\t\t\tQt::RoundCap));\n"
     "\t\t\tp.setBrush(Qt::NoBrush);\n"
     "\t\t\tconst auto add = _progressStroke * 3 / 2.;\n"
     "\t\t\tconst auto full = arc::kFullLength;\n"
     "\t\t\tconst auto length = int(base::SafeRound(\n"
     "\t\t\t\t_progressShown.current() * full));\n"
     "\t\t\tp.drawArc(\n"
     "\t\t\t\tQRectF(inner).marginsAdded({ add, add, add, add }),\n"
     "\t\t\t\t(full / 4) - length,\n"
     "\t\t\t\tlength);\n",
     "\t\t\tauto hq = PainterHighQualityEnabler(p);\n"
     "\t\t\tconst auto dark = (st::windowBg->c.lightness() < 128);\n"
     "\t\t\tconst auto unit = inner.width() / 332.;\n"
     "\t\t\tconst auto center = QRectF(inner).center();\n"
     "\t\t\tconst auto radius = inner.width() / 2. + unit;\n"
     "\t\t\tif (_contourLive > 0. && !anim::Disabled()) {\n"
     "\t\t\t\tconst auto loud = std::sqrt(_contourLevel);\n"
     "\t\t\t\tauto wave = dark\n"
     "\t\t\t\t\t? QColor(0x9d, 0xbb, 0x9f)\n"
     "\t\t\t\t\t: QColor(0x5b, 0x7a, 0x5e);\n"
     "\t\t\t\tp.setPen(Qt::NoPen);\n"
     "\t\t\t\twave.setAlphaF(0.3);\n"
     "\t\t\t\tp.setBrush(wave);\n"
     "\t\t\t\tp.drawPath(ContourWave(\n"
     "\t\t\t\t\tcenter,\n"
     "\t\t\t\t\tradius,\n"
     "\t\t\t\t\t(4.5 + 9. * loud) * _contourLive * unit,\n"
     "\t\t\t\t\t_contourTime * 1.1));\n"
     "\t\t\t\twave.setAlphaF(0.45);\n"
     "\t\t\t\tp.setBrush(wave);\n"
     "\t\t\t\tp.drawPath(ContourWave(\n"
     "\t\t\t\t\tcenter,\n"
     "\t\t\t\t\tradius,\n"
     "\t\t\t\t\t(2.8 + 5.2 * loud) * _contourLive * unit,\n"
     "\t\t\t\t\t2. - _contourTime * 1.5));\n"
     "\t\t\t}\n"
     "\t\t\tp.drawImage(inner, _framePrepared);\n\n"
     "\t\t\tauto ring = dark\n"
     "\t\t\t\t? QColor(0xb2, 0xce, 0xb4)\n"
     "\t\t\t\t: QColor(0x6f, 0x8f, 0x72);\n"
     "\t\t\tring.setAlphaF(0.45 + 0.55 * _contourLive);\n"
     "\t\t\tp.setPen(QPen(ring, _progressStroke));\n"
     "\t\t\tp.setBrush(Qt::NoBrush);\n"
     "\t\t\tp.drawEllipse(center, radius, radius);\n"),
    (ROUND_VIDEO_RECORDER_H,
     "\tbool progressAnimationCallback(crl::time now);\n",
     "\tbool progressAnimationCallback(crl::time now);\n"
     "\tbool contourAnimationCallback(crl::time now); // pluma\n"),
    (ROUND_VIDEO_RECORDER_H,
     "\tUi::Animations::Basic _progressAnimation;\n",
     "\tUi::Animations::Basic _progressAnimation;\n"
     "\t// pluma: the living contour.\n"
     "\tUi::Animations::Basic _contourAnimation;\n"
     "\tstd::shared_ptr<std::atomic<float64>> _voice\n"
     "\t\t= std::make_shared<std::atomic<float64>>(0.);\n"
     "\tfloat64 _contourLevel = 0.;\n"
     "\tfloat64 _contourLive = 0.;\n"
     "\tfloat64 _contourTime = 0.;\n"
     "\tcrl::time _contourLast = 0;\n"),
)


def round_video_length(tree):
    for rel, old, new in ROUND_VIDEO_LENGTH_EDITS:
        tree.replace(rel, old, new)


def verify_round_video_length(tree):
    for rel, old, new in ROUND_VIDEO_LENGTH_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or old in text.replace(new, ""):
            raise PatchError(f"{rel}: a round video still ends at a minute")


def music_sources():
    """{path in the tree: text} of the catalog, music/src."""
    files = {}
    for p in sorted(MUSIC_SOURCES.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(MUSIC_SOURCES).as_posix()
        if p.suffix not in MUSIC_SUFFIXES or "/" in rel:
            raise PatchError(f"music/src/{rel}: the catalog holds .cpp, .h and .style files alone, in one folder")
        files[f"{MUSIC_TREE}/{rel}"] = p.read_text(encoding="utf-8")
    if not any(rel.endswith(".cpp") for rel in files):
        raise PatchError("music/src: no sources")
    for rel in files:
        # The name keeps the generated style_<name>.h and the objects apart
        # from upstream's.
        if not pathlib.PurePosixPath(rel).name.startswith(MUSIC_FOLDER):
            raise PatchError(f"{rel}: the names of the catalog start with {MUSIC_FOLDER}")
    return files


def music_listing(files):
    """The lines of the sources for the Telegram target and of the styles for
    td_ui, in the order of the folder."""
    names = sorted(rel[len(SOURCES) + 1:] for rel in files)
    sources = "".join(f"    {name}\n" for name in names if not name.endswith(".style"))
    styles = "".join(f"    {name}\n" for name in names if name.endswith(".style"))
    return sources, styles


def lang_text(text):
    """A text of the pack as the value of an entry of lang.strings."""
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def music_strings():
    """{key: English} of music/strings.json, checked (ci/music.py): the app's
    keys in the language it bundles."""
    try:
        entries = music_catalog.strings("tdesktop", MUSIC_LANGUAGES, MUSIC)
    except music_catalog.CatalogError as e:
        raise PatchError(str(e)) from None
    out = {}
    for key, texts in entries:
        text = texts["en"]
        where = f"music/strings.json: {key} in en"
        entry = f'"{key}" = "{lang_text(text)}";'
        if not LANG_ENTRY.fullmatch(entry):
            raise PatchError(f"{where}: not a text lang.strings can hold: {text[:80]!r}")
        out[key] = text
    return out


def music_entries(strings):
    return "".join(f'"{key}" = "{lang_text(text)}";\n' for key, text in strings.items())


def check_music_sources(files, keys):
    """The catalog's sources: no address in a literal, no text the user sees
    outside the table, every key of the section in the table, no engine."""
    for rel, text in files.items():
        if engine_name_found(rel) or engine_name_found(text):
            raise PatchError(f"{rel}: names the engine of the Music section")
        for literal in code_literals(text):
            found = addresses(literal)
            if found:
                raise PatchError(f"{rel}: the literal {literal[:80]!r} names {found[0]!r}; "
                                 "the Music section talks to Pluma only")
        texts = code_user_texts(text)
        if texts:
            raise PatchError(f"{rel}: {texts[0][:80]!r} shows a text that is not a key of music/strings.json")
        for key in MUSIC_KEY_USE.findall(text):
            if key not in keys:
                raise PatchError(f"{rel}: tr::{key} is not in music/strings.json")


def music(tree):
    files = music_sources()
    strings = music_strings()
    check_music_sources(files, strings)
    # Everything checked before anything is written: the folder and the keys
    # are not upstream's, and the listing has its places.
    folder = tree.root / MUSIC_TREE
    if folder.is_file() or (folder.is_dir() and any(p.is_file() for p in folder.rglob("*"))):
        raise PatchError(f"{MUSIC_TREE}: upstream has the folder of the Music section")
    entries = {m["key"] for m in lang_entries(tree.read(LANG))}
    for key in strings:
        if key in entries:
            raise PatchError(f"{LANG}: upstream has the key {key}")
    tree.expect(CMAKE_APP, MUSIC_SOURCES_AFTER)
    tree.expect(TD_UI_CMAKE, MUSIC_STYLES_BEFORE)
    tree.expect(LANG, MUSIC_STRINGS_BEFORE)
    sources, styles = music_listing(files)
    tree.replace(CMAKE_APP, MUSIC_SOURCES_AFTER, MUSIC_SOURCES_AFTER + sources + "\n")
    tree.replace(TD_UI_CMAKE, MUSIC_STYLES_BEFORE, styles + MUSIC_STYLES_BEFORE)
    tree.replace(LANG, MUSIC_STRINGS_BEFORE, "\n" + music_entries(strings) + MUSIC_STRINGS_BEFORE)
    for rel, text in files.items():
        tree.write(rel, text)


def verify_music(tree):
    files = music_sources()
    strings = music_strings()
    folder = tree.root / MUSIC_TREE
    there = {p.relative_to(tree.root).as_posix() for p in folder.rglob("*") if p.is_file()} if folder.is_dir() else set()
    if there != set(files):
        raise PatchError(f"{MUSIC_TREE}: {', '.join(sorted(there ^ set(files))[:3])} "
                         "differ from the catalog of the Music section (music/src)")
    copied = {rel: tree.read(rel) for rel in files}
    if copied != files:
        raise PatchError(f"{', '.join(rel for rel in files if copied[rel] != files[rel])}: "
                         "not the catalog of the Music section (music/src)")
    check_music_sources(copied, strings)
    # Each file of the folder is listed once, in its place, and nothing else of it.
    sources, styles = music_listing(files)
    cmake = tree.read(CMAKE_APP)
    ui = tree.read(TD_UI_CMAKE)
    if cmake.count(MUSIC_SOURCES_AFTER + sources + "\n") != 1 or ui.count(styles + MUSIC_STYLES_BEFORE) != 1:
        raise PatchError(f"{CMAKE_APP}, {TD_UI_CMAKE}: the Music section is not listed as music/src has it")
    if sorted(re.findall(rf"(?m)^\s*({MUSIC_FOLDER}/\S+)$", cmake + ui)) != sorted(
            rel[len(SOURCES) + 1:] for rel in files):
        raise PatchError(f"{CMAKE_APP}, {TD_UI_CMAKE}: the files of the Music section are not listed once each")
    entries = [(m["key"], m["value"]) for m in lang_entries(tree.read(LANG))]
    for key, text in strings.items():
        if entries.count((key, lang_text(text))) != 1 or [k for k, _ in entries].count(key) != 1:
            raise PatchError(f"{LANG}: {key} is not the text of music/strings.json")
    used = set()
    for rel in tree.sources():
        used.update(MUSIC_KEY_USE.findall(tree.scan(rel)))
    if used - set(strings):
        raise PatchError(f"tr::{sorted(used - set(strings))[0]}: not in music/strings.json")


def music_edited():
    """The upstream files music() edits."""
    return (CMAKE_APP, TD_UI_CMAKE, LANG)


# --- The Music section's schema ---------------------------------------------------
# Task 143 of the server repository (ADR 0077, sections 6 and 8). The section has
# constructors and methods of its own, which no layer of Telegram has:
# music/pluma_own.tl is the server's file of them (tools/tllayergen/schema), kept
# here as it is. The edits (lines of the pinned tdesktop):
# - its lines join api.tl, constructors before the functions and methods at the
#   end, and the build's generator (codegen/scheme/codegen_scheme.py) makes the
#   types of them; it counts each id again and leaves out a line whose id is
#   another. The layer stays Telegram's.
# - prepareInitParams is the one source of the params of initConnection, and
#   session_private.cpp the one place that sends it (735-747), for every session
#   of every MTP instance and datacenter: a datacenter object starts with its
#   connection not inited (mtproto_dcenter.h 64), so each run of the app says its
#   params anew. pluma_music goes in there, with PlumaMusic::kCapability of the
#   catalog; 0, a build that cannot show the section's media, says nothing.
# - The section's media are matched where every media of a message must be: in
#   a chat it is PlumaMusic::MessageMedia of the catalog (task 150). An export
#   of a chat has no kind for it and names it as media it does not support.
# - Nothing is asked for again after an update: tdesktop keeps no messages
#   between runs. What it stores for an account is the list lsk* of
#   storage/storage_account.cpp (77-111), with drafts, stickers and settings
#   and no message; histories come from the server in every run.
# The unknown privacy key and the unknown updates need no edit: TLToKey
# (api_user_privacy.cpp 129-162) answers nullopt to a key it has no case for, and
# applyUpdateNoPtsCheck (api_updates.cpp 1405) passes over such an update.
MUSIC_SCHEMA = MUSIC / "pluma_own.tl"
MUSIC_CAPABILITY_H = f"{MUSIC_TREE}/pluma_music_capability.h"
MUSIC_CAPABILITY = re.compile(r"(?m)^inline constexpr auto kCapability = (\d+);$")
MUSIC_PARAM = "pluma_music"
MUSIC_FUNCTIONS = "\n---functions---\n"
MUSIC_LAYER = "\n// LAYER "
HISTORY_ITEM_HELPERS = SOURCES + "/history/history_item_helpers.cpp"
EXPORT_TYPES = SOURCES + "/export/data/export_data_types.cpp"
MUSIC_MEDIA = ("messageMediaPlumaTrack", "messageMediaPlumaAlbum", "messageMediaPlumaPlaylist")


def _before(line, added):
    """An edit that puts added before a line of upstream."""
    return line, added + line


def _music_media(capture, result, body):
    """The handlers of the section's media in a match, after the one of the
    unsupported media."""
    return "".join(f"\t}}, [{capture}](const MTPD{name} &{'data' if 'data' in body else ''}){result} {{ // pluma\n{body}"
                   for name in MUSIC_MEDIA)


MUSIC_SCHEMA_EDITS = (
    (HISTORY_ITEM_HELPERS,
     "\t}, [](const MTPDmessageMediaUnsupported &) {\n\t\treturn Result::Unsupported;\n",
     "\t}, [](const MTPDmessageMediaUnsupported &) {\n\t\treturn Result::Unsupported;\n"
     + _music_media("", "", "\t\treturn Result::Good;\n")),
    (HISTORY_ITEM, *_before('#include "platform/platform_notifications_manager.h"\n',
                            '#include "pluma_music/pluma_music_media.h" // pluma\n')),
    (HISTORY_ITEM,
     "\t}, [](const MTPDmessageMediaUnsupported &) -> Result {\n\t\treturn nullptr;\n",
     "\t}, [](const MTPDmessageMediaUnsupported &) -> Result {\n\t\treturn nullptr;\n"
     + _music_media("&", " -> Result", "\t\treturn PlumaMusic::MessageMedia::Create(item, data);\n")),
    (EXPORT_TYPES,
     "\t}, [&](const MTPDmessageMediaUnsupported &data) {\n\t\tresult.content = UnsupportedMedia();\n",
     "\t}, [&](const MTPDmessageMediaUnsupported &data) {\n\t\tresult.content = UnsupportedMedia();\n"
     + _music_media("&", "", "\t\tresult.content = UnsupportedMedia();\n")),
    (SESSION_PRIVATE,
     '#include "base/platform/base_platform_info.h"\n\n#include <ksandbox.h>\n',
     '#include "base/platform/base_platform_info.h"\n#include "pluma_music/pluma_music_capability.h"\n\n#include <ksandbox.h>\n'),
    (SESSION_PRIVATE,
     "\t\t\tMTP_jsonObject(prepareInitParams()),\n",
     "\t\t\tMTP_jsonObject(PlumaMusic::WithCapability(prepareInitParams())), // pluma: the Music section\n"),
)
# Every match over the media of a message with a case for each: the compiler
# asks for the section's in these alone. A new one of upstream stops the patch
# until it is read.
MUSIC_MEDIA_MATCHES = {HISTORY_ITEM_HELPERS: 1, HISTORY_ITEM: 1, EXPORT_TYPES: 1,
                       SOURCES + "/data/data_stories.cpp": 0}


def music_schema_lines():
    """The constructors and the methods of music/pluma_own.tl, their lines alone."""
    # A version of the capability has its own part: constructors, then methods.
    parts = {"types": "", "functions": ""}
    now = "types"
    for line in MUSIC_SCHEMA.read_text(encoding="utf-8").splitlines():
        if line.startswith("---"):
            now = line.strip("-")
            if now not in parts:
                raise PatchError(f"music/pluma_own.tl: {line!r} is neither constructors nor methods")
        elif line and not line.startswith("//"):
            parts[now] += line + "\n"
    constructors, methods = parts["types"], parts["functions"]
    if not constructors or not methods:
        raise PatchError("music/pluma_own.tl: no constructors or no methods")
    return constructors, methods


def music_schema_blocks():
    head = "\n// pluma: the Music section, music/pluma_own.tl of pluma-desktop, which is the server's file.\n\n"
    return tuple(head + lines for lines in music_schema_lines())


def music_capability(text):
    """The version of the capability the catalog declares; 0 is none."""
    found = MUSIC_CAPABILITY.findall(text)
    if len(found) != 1:
        raise PatchError(f"{MUSIC_CAPABILITY_H}: {len(found)} definitions of kCapability")
    version = int(found[0])
    known = [int(v) for v in re.findall(r"(?m)^// capability: music (\d+)$", MUSIC_SCHEMA.read_text(encoding="utf-8"))]
    if version > max(known, default=0):
        raise PatchError(f"{MUSIC_CAPABILITY_H}: kCapability {version}, music/pluma_own.tl has {known}")
    return version


def music_schema(tree):
    constructors, methods = music_schema_blocks()
    tree.expect(API_TL, MUSIC_FUNCTIONS)
    tree.expect(API_TL, MUSIC_LAYER)
    known = set(re.findall(r"(?m)^([\w.]+#[0-9a-f]+) ", tree.read(API_TL)))
    ids = {x.partition("#")[2].zfill(8) for x in known}
    names = {x.partition("#")[0] for x in known}
    for line in (constructors + methods).splitlines():
        name, _, number = line.partition(" ")[0].partition("#")
        if number and (name in names or number in ids):
            raise PatchError(f"{API_TL}: upstream has {name} or its id {number}")
    tree.replace(API_TL, MUSIC_FUNCTIONS, constructors + MUSIC_FUNCTIONS)
    tree.replace(API_TL, MUSIC_LAYER, methods + MUSIC_LAYER)
    for rel, old, new in MUSIC_SCHEMA_EDITS:
        tree.replace(rel, old, new)


def verify_music_schema(tree):
    constructors, methods = music_schema_blocks()
    api = tree.read(API_TL)
    if api.count(constructors + MUSIC_FUNCTIONS) != 1 or api.count(methods + MUSIC_LAYER) != 1:
        raise PatchError(f"{API_TL}: the Music section's lines are not those of music/pluma_own.tl")
    for rel, old, new in MUSIC_SCHEMA_EDITS:
        text = tree.read(rel)
        if text.count(new) != 1 or text.count(old) != new.count(old):
            raise PatchError(f"{rel}: the schema of the Music section, {new.strip().splitlines()[-1].strip()!r}, is not there")
    music_capability(tree.read(MUSIC_CAPABILITY_H))
    # One initConnection, its params with the capability; the param in the catalog alone.
    said, sent, matched = {}, {}, {}
    for rel in tree.sources():
        text = tree.scan(rel)
        if f'MTP_string("{MUSIC_PARAM}")' in text:
            said[rel] = text.count(f'MTP_string("{MUSIC_PARAM}")')
        if "MTPInitConnection<SerializedRequest>(" in text:
            sent[rel] = text.count("MTPInitConnection<SerializedRequest>(")
        if "MTPDmessageMediaUnsupported &" in text:
            matched[rel] = text.count(f"MTPD{MUSIC_MEDIA[0]} &")
    if said != {MUSIC_CAPABILITY_H: 1}:
        raise PatchError(f"{MUSIC_PARAM} is said in {said or 'no file'}, expected {MUSIC_CAPABILITY_H} once")
    if sent != {SESSION_PRIVATE: 1} or tree.read(SESSION_PRIVATE).count("prepareInitParams()") != 2:
        raise PatchError(f"{SESSION_PRIVATE}: initConnection is sent from {sent}, expected here once")
    if matched != MUSIC_MEDIA_MATCHES:
        raise PatchError(f"the media of a message are matched in {matched}, expected {MUSIC_MEDIA_MATCHES}")


def music_schema_edited():
    """The upstream files music_schema() edits."""
    return (API_TL,) + tuple(dict.fromkeys(rel for rel, _, _ in MUSIC_SCHEMA_EDITS))


# --- The Music section in the app -------------------------------------------------
# Tasks 144-155 of the server repository (ADR 0077, sections 6-11). The code
# of the section is music/src; what follows are the places of the app that reach
# it, one line or a few each:
# - the session owns the section's data (Session::plumaMusic), cleared with the
#   messages, as the player's are; updatePlumaMusicLibrary goes there;
# - a track plays in the app's own player as a local message around its document.
#   Such a message has no playlist of a chat, so the player asks the section's
#   queue for the next and the previous track (moveInPlaylist and the two
#   "available"), starts where it is told (playFrom: a place that is given is
#   stronger than the one the app remembers), leaves the listening report of
#   Telegram's music aside and never saves the file when its bytes stop coming;
# - the reference of its document is got anew by plumaMusic.getTrackFile;
# - the entry is where News stands in the main menu, and over the folders strip;
#   the section takes the place of the chats list by the way News does;
# - a message with a track plays as a song of its chat: the playlist of the app
#   asks the section for its file when its turn comes, and goes on from it while
#   the server prepares it. The shared music shows it in a row of its own;
# - what is sent goes by messages.sendMedia as a location does (SendSimpleMedia),
#   and a forwarded track gets the window with the line of its timecode, which is
#   video_timestamp of messages.forwardMessages;
# - what a person listens to is read where "online" is: the title of a chat, the
#   list of chats and the pills of a profile. Its privacy is a key of its own;
# - the downloaded music is a folder beside the cache of the account.
MUSIC_ICONS = MUSIC / "icons"
MUSIC_ICONS_TREE = f"{ICONS}/{MUSIC_FOLDER}"
MUSIC_PLAYER = SOURCES + "/media/player/media_player_instance.cpp"
MUSIC_PLAYER_H = SOURCES + "/media/player/media_player_instance.h"
MUSIC_LISTEN_TRACKER = SOURCES + "/media/player/media_player_listen_tracker.cpp"
MUSIC_PLAYER_WIDGET = SOURCES + "/media/player/media_player_widget.cpp"
MUSIC_MAIN_WIDGET = SOURCES + "/mainwidget.cpp"
MUSIC_MAIN_WIDGET_H = SOURCES + "/mainwidget.h"
MUSIC_API_WRAP = SOURCES + "/apiwrap.cpp"
MUSIC_API_UPDATES = SOURCES + "/api/api_updates.cpp"
MUSIC_DATA_SESSION = SOURCES + "/data/data_session.cpp"
MUSIC_FILTERS_MENU = SOURCES + "/window/window_filters_menu.cpp"
MUSIC_PLAYER_WIDGET_H = SOURCES + "/media/player/media_player_widget.h"
MUSIC_USER_PRIVACY = SOURCES + "/api/api_user_privacy.cpp"
MUSIC_USER_PRIVACY_H = SOURCES + "/api/api_user_privacy.h"
MUSIC_PRIVACY_SETTINGS = SOURCES + "/settings/sections/settings_privacy_security.cpp"
MUSIC_TOP_BAR = SOURCES + "/history/view/history_view_top_bar_widget.cpp"
MUSIC_TOP_BAR_H = SOURCES + "/history/view/history_view_top_bar_widget.h"
MUSIC_DIALOGS_LAYOUT = SOURCES + "/dialogs/ui/dialogs_layout.cpp"
MUSIC_PILLS = SOURCES + "/info/profile/info_profile_pills.cpp"
MUSIC_PILLS_H = SOURCES + "/info/profile/info_profile_pills.h"
MUSIC_LOCAL_STORAGE = SOURCES + "/settings/sections/settings_local_storage.cpp"
MUSIC_STORAGE_ACCOUNT = SOURCES + "/storage/storage_account.cpp"
MUSIC_STORAGE_ACCOUNT_H = SOURCES + "/storage/storage_account.h"
MUSIC_API_SENDING = SOURCES + "/api/api_sending.cpp"
MUSIC_API_SENDING_H = SOURCES + "/api/api_sending.h"
MUSIC_SHARE_BOX = SOURCES + "/boxes/share_box.cpp"
MUSIC_PEER_MENU = SOURCES + "/window/window_peer_menu.cpp"
MUSIC_ATTACH_MENU = SOURCES + "/inline_bots/bot_attach_web_view.cpp"
MUSIC_PLAYER_PANEL = SOURCES + "/media/player/media_player_panel.cpp"
MUSIC_SHARED_MEDIA = SOURCES + "/info/media/info_media_provider.cpp"
MUSIC_CONTEXT_MENU = SOURCES + "/history/view/history_view_context_menu.cpp"
MUSIC_HISTORY_INNER = SOURCES + "/history/history_inner_widget.cpp"
MUSIC_FILTERS_MENU_H = SOURCES + "/window/window_filters_menu.h"
MUSIC_PLAYER_INCLUDE = '#include "pluma_music/pluma_music_player.h" // pluma\n'
MUSIC_LISTENING_INCLUDE = '#include "pluma_music/pluma_music_listening.h" // pluma\n'
MUSIC_STYLE_INCLUDE = '#include "styles/style_pluma_music.h" // pluma\n'
MUSIC_SHARE_INCLUDE = '#include "pluma_music/pluma_music_share.h" // pluma\n'
MUSIC_BAR_INCLUDE = '#include "pluma_music/pluma_music_bar.h" // pluma\n'
MUSIC_ATTACH_INCLUDE = '#include "pluma_music/pluma_music_attach.h" // pluma\n'
MUSIC_CHAT_INCLUDE = '#include "pluma_music/pluma_music_chat.h" // pluma\n'
MUSIC_SECTION_INCLUDE = '#include "pluma_music/pluma_music_section.h" // pluma\n'
MUSIC_SESSION_INCLUDE = '#include "pluma_music/pluma_music_session.h" // pluma\n'


MUSIC_SECTION_EDITS = (
    # The data of the section, of the session.
    (MAIN_SESSION_H, *_before("namespace Main {\n\nclass Account;\n",
                              "namespace PlumaMusic {\nclass Music;\n} // namespace PlumaMusic\n\n")),
    (MAIN_SESSION_H, *_before("\t[[nodiscard]] Data::Passkeys &passkeys() const {\n",
                              "\t[[nodiscard]] PlumaMusic::Music &plumaMusic() const { // pluma\n"
                              "\t\treturn *_plumaMusic;\n\t}\n")),
    (MAIN_SESSION_H, "\tconst std::unique_ptr<Data::Passkeys> _passkeys;\n",
     "\tconst std::unique_ptr<Data::Passkeys> _passkeys;\n"
     "\tconst std::unique_ptr<PlumaMusic::Music> _plumaMusic; // pluma\n"),
    (MAIN_SESSION, '#include "data/components/passkeys.h"\n',
     '#include "data/components/passkeys.h"\n' + MUSIC_SESSION_INCLUDE),
    (MAIN_SESSION, ", _passkeys(std::make_unique<Data::Passkeys>(this))\n",
     ", _passkeys(std::make_unique<Data::Passkeys>(this))\n"
     ", _plumaMusic(std::make_unique<PlumaMusic::Music>(this)) // pluma\n"),
    (MUSIC_DATA_SESSION, '#include "data/data_saved_music.h"\n',
     '#include "data/data_saved_music.h"\n' + MUSIC_SESSION_INCLUDE),
    (MUSIC_DATA_SESSION, "\t_savedMusic->clear();\n",
     "\t_savedMusic->clear();\n\t_session->plumaMusic().clear(); // pluma\n"),
    (MUSIC_API_UPDATES, *_before('#include "main/main_session.h"\n', MUSIC_LISTENING_INCLUDE + MUSIC_SESSION_INCLUDE)),
    (MUSIC_API_UPDATES, *_before(
        "\tcase mtpc_updateSavedRingtones: {\n",
        "\t// pluma: the library of the Music section changed on another device.\n"
        "\tcase mtpc_updatePlumaMusicLibrary: {\n"
        "\t\tsession().plumaMusic().applyLibraryUpdate();\n"
        "\t} break;\n\n"
        "\t// pluma: what a person listens to.\n"
        "\tcase mtpc_updatePlumaUserListening: {\n"
        "\t\tsession().plumaMusic().listening().apply(\n"
        "\t\t\tupdate.c_updatePlumaUserListening().vlistening());\n"
        "\t} break;\n\n")),
    # The document of a track.
    (MUSIC_API_WRAP, *_before('#include "main/main_session.h"\n', MUSIC_PLAYER_INCLUDE)),
    (MUSIC_API_WRAP, *_before(
        "\t\t\tif (const auto iv = item->Get<HistoryMessageMediaForInstantView>()) {\n",
        "\t\t\t// pluma: a track of the Music section.\n"
        "\t\t\tif (const auto player = PlumaMusic::Player::Playing(item)) {\n"
        "\t\t\t\tplayer->refreshFileReference(item, std::move(handler));\n"
        "\t\t\t\treturn;\n\t\t\t}\n")),
    # The player.
    (MUSIC_PLAYER_H, *_before(
        "\tvoid playPause(\n\t\tconst AudioMsgId &audioId,\n",
        "\t// pluma: from a place that is stronger than the one remembered.\n"
        "\tvoid playFrom(\n\t\tconst AudioMsgId &audioId,\n\t\tcrl::time position,\n"
        "\t\tstd::optional<PlaylistContext> context = {});\n"
        "\t// The clip of a track plays as the track itself; what it is shown by.\n"
        "\tbool plumaPlayClip(\n\t\tconst AudioMsgId &audioId,\n\t\tnot_null<DocumentData*> clip,\n"
        "\t\tcrl::time position);\n"
        "\t[[nodiscard]] Streaming::Instance *plumaClip() const;\n")),
    (MUSIC_PLAYER_H, "\tAudioMsgId _pendingContextFor;\n",
     "\tAudioMsgId _pendingContextFor;\n\tstd::optional<crl::time> _playFrom; // pluma\n"
     "\tbool _plumaClip = false; // pluma: what starts now is the clip of a track\n"),
    (MUSIC_PLAYER, *_before('#include "storage/storage_account.h"\n', MUSIC_PLAYER_INCLUDE)),
    (MUSIC_PLAYER, *_before(
        "\tif (moveInItem(data, delta, autonext)) {\n",
        "\t// pluma: a track of the Music section has its own queue.\n"
        "\tif (const auto player = PlumaMusic::Player::Of(data->current)) {\n"
        "\t\treturn player->move(delta);\n\t}\n")),
    (MUSIC_PLAYER, *_before(
        "\tif (trackInItem(data, -1)) {\n",
        "\tif (const auto player = PlumaMusic::Player::Of(data->current)) { // pluma\n"
        "\t\treturn player->canMove(-1);\n\t}\n")),
    (MUSIC_PLAYER, *_before(
        "\tif (trackInItem(data, 1)) {\n",
        "\tif (const auto player = PlumaMusic::Player::Of(data->current)) { // pluma\n"
        "\t\treturn player->canMove(1);\n\t}\n")),
    (MUSIC_PLAYER, "\t\tdata->playlistChanges.events(),\n",
     "\t\tdata->playlistChanges.events(),\n\t\tPlumaMusic::Player::QueueChanges(), // pluma\n"),
    (MUSIC_PLAYER, *_before(
        "void Instance::playPause(\n\t\tconst AudioMsgId &audioId,\n",
        "// pluma: the Music section.\n"
        "void Instance::playFrom(\n\t\tconst AudioMsgId &audioId,\n\t\tcrl::time position,\n"
        "\t\tstd::optional<PlaylistContext> context) {\n"
        "\t_playFrom = std::max(position, crl::time(0));\n"
        "\tplay(audioId, context);\n"
        "\t_playFrom = std::nullopt;\n"
        "}\n\n"
        "bool Instance::plumaPlayClip(\n\t\tconst AudioMsgId &audioId,\n\t\tnot_null<DocumentData*> clip,\n"
        "\t\tcrl::time position) {\n"
        "\tauto shared = clip->owner().streaming().sharedDocument(\n\t\tclip,\n\t\taudioId.contextId());\n"
        "\tif (!shared) {\n\t\treturn false;\n\t}\n"
        "\t_plumaClip = true;\n"
        "\t_playFrom = std::max(position, crl::time(0));\n"
        "\tplayStreamed(audioId, std::move(shared));\n"
        "\t_playFrom = std::nullopt;\n"
        "\t_plumaClip = false;\n"
        "\treturn true;\n"
        "}\n\n"
        "Streaming::Instance *Instance::plumaClip() const {\n"
        "\tconst auto data = getData(AudioMsgId::Type::Song);\n"
        "\tconst auto streamed = data ? data->streamed.get() : nullptr;\n"
        "\treturn (streamed && streamed->plumaClip)\n\t\t? &streamed->instance\n\t\t: nullptr;\n"
        "}\n\n")),
    (MUSIC_PLAYER, "\tQSize videoSize;\n\tbool clearing = false;\n",
     "\tQSize videoSize;\n\tbool plumaClip = false; // pluma\n\tbool clearing = false;\n"),
    (MUSIC_PLAYER, "\tdata->streamed->instance.lockPlayer();\n",
     "\tdata->streamed->plumaClip = _plumaClip; // pluma\n\tdata->streamed->instance.lockPlayer();\n"),
    (MUSIC_PLAYER, "\tresult.mode = (document && document->isVideoMessage())\n",
     "\tconst auto now = getData(audioId.type()); // pluma\n"
     "\tconst auto clip = now && now->streamed && now->streamed->plumaClip;\n"
     "\tresult.mode = (clip || (document && document->isVideoMessage()))\n"),
    (MUSIC_PLAYER, "\tdata->streamed->instance.play(streamingOptions(audioId));\n",
     "\tdata->streamed->instance.play(streamingOptions(\n"
     "\t\taudioId,\n\t\t_playFrom.value_or(-1))); // pluma\n"),
    (MUSIC_PLAYER, "\tif (error == Streaming::Error::NotStreamable\n",
     "\tif (const auto player = PlumaMusic::Player::Playing(data->streamed->id)) {\n"
     "\t\t// pluma: the queue goes on with a new document of the track.\n"
     "\t\tplayer->streamFailed(contextId);\n"
     "\t} else if (error == Streaming::Error::NotStreamable\n"),
    # The page of a sign-in to another music service opens the app back (task 166).
    (LOCAL_URL_HANDLERS, *_before('#include "main/main_session.h"\n', '#include "pluma_music/pluma_music_transfers.h" // pluma\n')),
    (LOCAL_URL_HANDLERS, *_before(
        "bool OpenMediaTimestamp(\n",
        "// pluma: the Music section.\n"
        "bool FinishMusicSignIn(\n\t\tWindow::SessionController *controller,\n\t\tconst Match &match,\n"
        "\t\tconst QVariant &context) {\n"
        "\treturn PlumaMusic::SignedInByLink(match->captured(1));\n}\n\n")),
    (LOCAL_URL_HANDLERS, "\t\t{\n\t\t\tu\"^join/?\\\\?invite=",
     "\t\t{ // pluma\n\t\t\tu\"^musicsignin/?\\\\?(.+)$\"_q,\n\t\t\tFinishMusicSignIn\n\t\t},\n"
     "\t\t{\n\t\t\tu\"^join/?\\\\?invite="),
    (MUSIC_LISTEN_TRACKER, *_before('#include "main/main_session.h"\n', MUSIC_PLAYER_INCLUDE)),
    (MUSIC_LISTEN_TRACKER, "\tif (!document || !document->isSong()) {\n",
     "\tif (!document\n\t\t|| !document->isSong()\n"
     "\t\t|| PlumaMusic::Player::Playing(state.id)) { // pluma: it reports itself\n"),
    # A press on the name of the track opens the section.
    (MUSIC_PLAYER_WIDGET, *_before('#include "main/main_session.h"\n', MUSIC_BAR_INCLUDE + MUSIC_PLAYER_INCLUDE + MUSIC_SHARE_INCLUDE)),
    (MUSIC_PLAYER_WIDGET,
     "\t\t&& (document->session().uniqueId()\n\t\t\t!= _controller->session().uniqueId());\n",
     "\t\t&& ((document->session().uniqueId()\n\t\t\t!= _controller->session().uniqueId())\n"
     "\t\t\t|| PlumaMusic::Player::Playing(current)); // pluma: opens the player\n"),
    (MUSIC_MAIN_WIDGET, *_before('#include "main/main_session.h"\n', MUSIC_SECTION_INCLUDE)),
    (MUSIC_MAIN_WIDGET,
     "\t\t\t\tnot_null<const HistoryItem*> item) {\n\t\t\tconst auto peer = item->history()->peer;\n",
     "\t\t\t\tnot_null<const HistoryItem*> item) {\n"
     "\t\t\tif (PlumaMusic::ShowForTrack(_controller, item)) { // pluma\n\t\t\t\treturn;\n\t\t\t}\n"
     "\t\t\tconst auto peer = item->history()->peer;\n"),
    # The wide layout: the pages of the section stand where the chats do, with a bar of
    # the player of their own, and the section follows what is there.
    (MUSIC_MAIN_WIDGET_H, *_before("\t[[nodiscard]] Window::SectionWidget *firstSection() const;\n",
     "\t// pluma: the Music section beside the chats, and its bar of the player.\n"
     "\t[[nodiscard]] Window::SectionWidget *plumaMainSection() const;\n"
     "\t[[nodiscard]] bool plumaPlayerHidden() const;\n"
     "\tvoid plumaPlayerUpdated();\n")),
    (MUSIC_MAIN_WIDGET, *_before("int MainWidget::getMainSectionTop() const {\n",
     "// pluma: a page of the Music section has a bar of the player of its own.\n"
     "Window::SectionWidget *MainWidget::plumaMainSection() const {\n\treturn _mainSection.data();\n}\n\n"
     "bool MainWidget::plumaPlayerHidden() const {\n"
     "\treturn !isOneColumn() && PlumaMusic::ShowsPlayer(_mainSection.data());\n}\n\n"
     "void MainWidget::plumaPlayerUpdated() {\n\tupdateControlsGeometry();\n}\n\n")),
    (MUSIC_MAIN_WIDGET,
     "\treturn _callTopBarHeight + _exportTopBarHeight + _playerHeight;\n",
     "\treturn _callTopBarHeight\n\t\t+ _exportTopBarHeight\n"
     "\t\t+ (plumaPlayerHidden() ? 0 : _playerHeight); // pluma\n"),
    (MUSIC_MAIN_WIDGET,
     "\t\t\t_player->moveToLeft(\n\t\t\t\tdialogsWidth,\n"
     "\t\t\t\t_callTopBarHeight + _exportTopBarHeight);\n",
     "\t\t\t_player->moveToLeft(\n\t\t\t\tdialogsWidth,\n"
     "\t\t\t\t(plumaPlayerHidden() // pluma\n"
     "\t\t\t\t\t? (-2 * _player->height())\n"
     "\t\t\t\t\t: (_callTopBarHeight + _exportTopBarHeight)));\n"),
    (MUSIC_MAIN_WIDGET,
     "\t_controller->setMainSectionShown(_mainSection || _history->peer());\n",
     "\t_controller->setMainSectionShown(_mainSection || _history->peer());\n"
     "\tPlumaMusic::MainSectionChanged(_controller); // pluma\n"),
    # The music of a chat (task 150): a message with a track plays as a song of it.
    (MUSIC_PLAYER,
     "\tconst auto jumpByItem = [&](not_null<HistoryItem*> item) {\n"
     "\t\tif (const auto media = item->media()) {\n",
     "\tconst auto jumpByItem = [&](not_null<HistoryItem*> item) {\n"
     "\t\t// pluma: a track of the Music section, whose file is asked for now.\n"
     "\t\tif (PlumaMusic::Player::PlayMessage(item, PlaylistContext{\n"
     "\t\t\tdata->topicRootId,\n\t\t\tdata->monoforumPeerId,\n"
     "\t\t}, delta)) {\n\t\t\treturn true;\n\t\t}\n"
     "\t\tif (const auto media = item->media()) {\n"),
    (MUSIC_PLAYER,
     "\tconst auto newIndex = *data->playlistIndex\n"
     "\t\t+ (order(data) == OrderMode::Reverse ? -delta : delta);\n",
     "\t// pluma: while a track is prepared the chat goes on from it.\n"
     "\tconst auto awaited = PlumaMusic::Player::Awaited(data->history);\n"
     "\tconst auto awaitedIndex = (awaited && data->playlistSlice)\n"
     "\t\t? data->playlistSlice->indexOf(awaited)\n"
     "\t\t: std::nullopt;\n"
     "\tconst auto newIndex = awaitedIndex.value_or(*data->playlistIndex)\n"
     "\t\t+ (order(data) == OrderMode::Reverse ? -delta : delta);\n"),
    (MUSIC_PLAYER_PANEL, *_before('#include "styles/style_overview.h"\n', MUSIC_CHAT_INCLUDE)),
    (MUSIC_PLAYER_PANEL,
     "\t\tif (!document\n\t\t\t|| !document->isSharedMediaMusic()\n",
     "\t\tconst auto section = PlumaMusic::IsTrackMessage(item); // pluma\n"
     "\t\tif ((!section && (!document || !document->isSharedMediaMusic()))\n"),
    (MUSIC_SHARED_MEDIA, *_before('#include "styles/style_chat_helpers.h"\n', MUSIC_CHAT_INCLUDE)),
    (MUSIC_SHARED_MEDIA,
     "\tcase Type::MusicFile:\n\t\tif (const auto file = getFile()) {\n",
     "\tcase Type::MusicFile:\n"
     "\t\tif (auto track = PlumaMusic::CreateSharedTrack(delegate, item)) { // pluma\n"
     "\t\t\treturn track;\n\t\t}\n"
     "\t\tif (const auto file = getFile()) {\n"),
    (HISTORY_ITEM,
     "\t} else if (media && media->poll()) {\n\t\treturn ChatRestriction::SendPolls;\n",
     "\t} else if (media && media->poll()) {\n\t\treturn ChatRestriction::SendPolls;\n"
     "\t} else if (PlumaMusic::MessageMedia::Of(this)) { // pluma\n"
     "\t\treturn ChatRestriction::SendMusic;\n"),
    (MUSIC_CONTEXT_MENU, *_before('#include "main/main_session.h"\n', MUSIC_CHAT_INCLUDE)),
    (MUSIC_CONTEXT_MENU,
     "\tFillContextMenuItems(result, list, request, hasPollOption);\n",
     "\tFillContextMenuItems(result, list, request, hasPollOption);\n"
     "\tPlumaMusic::AddMessageActions(result.get(), list->controller(), item); // pluma\n"),
    (MUSIC_HISTORY_INNER, *_before('#include "main/main_session.h"\n', MUSIC_CHAT_INCLUDE)),
    (MUSIC_HISTORY_INNER,
     "\t\t\t\t\t} else if (media->gift()) {\n\t\t\t\t\t\tHistoryView::AddGiftMessageAction(\n",
     "\t\t\t\t\t} else if (PlumaMusic::IsMusicMessage(item)) { // pluma\n"
     "\t\t\t\t\t\tPlumaMusic::AddMessageActions(_menu, controller, item);\n"
     "\t\t\t\t\t} else if (media->gift()) {\n\t\t\t\t\t\tHistoryView::AddGiftMessageAction(\n"),
    # What is sent (tasks 151 and 152).
    (MUSIC_API_SENDING_H, *_before("bool SendDice(MessageToSend &message);\n",
     "// pluma: a track, an album or a playlist of the Music section. failed gets\n"
     "// the type of the error and says whether it told the person of it.\n"
     "void SendPlumaMusic(\n\tSendAction action,\n\tconst MTPInputMedia &media,\n"
     "\tFn<void()> done,\n\tFn<bool(const QString &)> failed);\n\n")),
    (MUSIC_API_SENDING, "void SendSimpleMedia(SendAction action, MTPInputMedia inputMedia) {\n",
     "void SendSimpleMedia(\n\t\tSendAction action,\n\t\tMTPInputMedia inputMedia,\n"
     "\t\tFn<void()> done = nullptr, // pluma\n"
     "\t\tFn<bool(const QString &)> failed = nullptr) {\n"),
    (MUSIC_API_SENDING,
     "\t\t), [=](const MTPUpdates &result, const MTP::Response &response) {\n"
     "\t}, [=](const MTP::Error &error, const MTP::Response &response) {\n"
     "\t\tapi->sendMessageFail(error, peer, randomId);\n",
     "\t\t), [=](const MTPUpdates &result, const MTP::Response &response) {\n"
     "\t\tif (done) { // pluma\n\t\t\tdone();\n\t\t}\n"
     "\t}, [=](const MTP::Error &error, const MTP::Response &response) {\n"
     "\t\tif (failed && failed(error.type())) { // pluma\n\t\t\treturn;\n\t\t}\n"
     "\t\tapi->sendMessageFail(error, peer, randomId);\n"),
    (MUSIC_API_SENDING, *_before(
        "void SendLocation(SendAction action, float64 lat, float64 lon) {\n",
        "void SendPlumaMusic( // pluma\n\t\tSendAction action,\n\t\tconst MTPInputMedia &media,\n"
        "\t\tFn<void()> done,\n\t\tFn<bool(const QString &)> failed) {\n"
        "\tSendSimpleMedia(action, media, std::move(done), std::move(failed));\n}\n\n")),
    (MUSIC_SHARE_BOX, *_before('#include "main/main_session.h"\n', MUSIC_SHARE_INCLUDE)),
    (MUSIC_SHARE_BOX,
     "\t\tWindow::SessionController *controller) {\n\tconst auto history = item->history();\n",
     "\t\tWindow::SessionController *controller) {\n"
     "\tif (PlumaMusic::ShowForward(show, { 1, item->fullId() })) { // pluma\n\t\treturn;\n\t}\n"
     "\tconst auto history = item->history();\n"),
    (MUSIC_PEER_MENU, *_before('#include "main/main_session.h"\n', MUSIC_SHARE_INCLUDE)),
    (MUSIC_PEER_MENU,
     "\t\tstd::shared_ptr<ChatHelpers::Show> show,\n\t\tData::ForwardDraft &&draft,\n"
     "\t\tFn<void()> &&successCallback) {\n",
     "\t\tstd::shared_ptr<ChatHelpers::Show> show,\n\t\tData::ForwardDraft &&draft,\n"
     "\t\tFn<void()> &&successCallback) {\n"
     "\t// pluma: a track is forwarded with the line of its timecode.\n"
     "\tif (const auto box = PlumaMusic::ShowForward(\n"
     "\t\t\tshow,\n\t\t\tdraft.ids,\n\t\t\tsuccessCallback)) {\n\t\treturn box;\n\t}\n"),
    (MUSIC_ATTACH_MENU, *_before('#include "main/main_session.h"\n', MUSIC_ATTACH_INCLUDE)),
    (MUSIC_ATTACH_MENU,
     "\t\t}, &st::menuIconPhoto);\n\t}\n\tconst auto fileTypes = ChatRestriction::SendVideos\n",
     "\t\t}, &st::menuIconPhoto);\n\t}\n"
     "\t// pluma: the Music section stands second, the music of files is behind it.\n"
     "\tconst auto plumaMusic = PlumaMusic::CanAttach(controller, peer);\n"
     "\tconst auto showMusicFiles = [=] {\n"
     "\t\tconst auto box = controller->show(\n"
     "\t\t\tBox(MusicAttachBox, controller, peer, actionFactory));\n"
     "\t\tif (const auto strong = box.get()) {\n"
     "\t\t\tQObject::connect(parent, &QObject::destroyed, strong, [=] {\n"
     "\t\t\t\tstrong->closeBox();\n\t\t\t});\n\t\t}\n\t};\n"
     "\tif (plumaMusic) {\n"
     "\t\traw->addAction(tr::lng_pluma_music_title(tr::now), [=] {\n"
     "\t\t\tconst auto box = controller->show(Box(\n"
     "\t\t\t\tPlumaMusic::AttachBox,\n\t\t\t\tcontroller,\n\t\t\t\tpeer,\n"
     "\t\t\t\tactionFactory,\n\t\t\t\tcrl::guard(parent, showMusicFiles)));\n"
     "\t\t\tif (const auto strong = box.get()) {\n"
     "\t\t\t\tQObject::connect(parent, &QObject::destroyed, strong, [=] {\n"
     "\t\t\t\t\tstrong->closeBox();\n\t\t\t\t});\n\t\t\t}\n"
     "\t\t}, &st::plumaMusicMenuIcon);\n\t}\n"
     "\tconst auto fileTypes = ChatRestriction::SendVideos\n"),
    (MUSIC_ATTACH_MENU, "\tif (Data::CanSend(peer, ChatRestriction::SendMusic, false)) {\n",
     "\tif (!plumaMusic // pluma\n\t\t&& Data::CanSend(peer, ChatRestriction::SendMusic, false)) {\n"),
    (MUSIC_ATTACH_MENU, '#include "styles/style_menu_icons.h"\n',
     '#include "styles/style_menu_icons.h"\n#include "styles/style_pluma_music.h" // pluma\n'),
    # The queue of a chat, as the full player shows it (task 149).
    (MUSIC_PLAYER_H, *_before(
        "\t[[nodiscard]] bool nextAvailable(AudioMsgId::Type type) const;\n",
        "\t// pluma: the music of the chat after the one that plays.\n"
        "\t[[nodiscard]] std::vector<FullMsgId> plumaUpcoming(int limit) const;\n")),
    (MUSIC_PLAYER, *_before(
        "bool Instance::previousAvailable(AudioMsgId::Type type) const {\n",
        "// pluma: in the order it goes; with the shuffle nobody knows it yet.\n"
        "std::vector<FullMsgId> Instance::plumaUpcoming(int limit) const {\n"
        "\tauto result = std::vector<FullMsgId>();\n"
        "\tconst auto data = &_songData;\n"
        "\tconst auto mode = order(data);\n"
        "\tif (!data->playlistIndex\n\t\t|| !data->playlistSlice\n"
        "\t\t|| mode == OrderMode::Shuffle) {\n\t\treturn result;\n\t}\n"
        "\tconst auto by = (mode == OrderMode::Reverse) ? -1 : 1;\n"
        "\tconst auto size = int(data->playlistSlice->size());\n"
        "\tfor (auto i = *data->playlistIndex + by\n"
        "\t\t; i >= 0 && i < size && int(result.size()) < limit\n"
        "\t\t; i += by) {\n\t\tresult.push_back((*data->playlistSlice)[i]);\n\t}\n"
        "\treturn result;\n}\n\n")),
    # "Forward" in the bar over the chats, beside the other buttons.
    (MUSIC_PLAYER_WIDGET_H, "\tobject_ptr<Ui::IconButton> _repeatToggle;\n",
     "\tobject_ptr<Ui::IconButton> _plumaForward; // pluma\n\tobject_ptr<Ui::IconButton> _repeatToggle;\n"),
    (MUSIC_PLAYER_WIDGET, ", _repeatToggle(rightControls(), st::mediaPlayerRepeatButton)\n",
     ", _plumaForward(rightControls(), st::plumaMusicBarForward) // pluma\n"
     ", _repeatToggle(rightControls(), st::mediaPlayerRepeatButton)\n"),
    (MUSIC_PLAYER_WIDGET,
     "\t_repeatToggle->setAccessibleName(tr::lng_schedule_repeat_label(tr::now));\n",
     "\t_repeatToggle->setAccessibleName(tr::lng_schedule_repeat_label(tr::now));\n"
     "\t// pluma: a track of the Music section is sent from here too.\n"
     "\t_plumaForward->setAccessibleName(tr::lng_context_forward_msg(tr::now));\n"
     "\t_plumaForward->setClickedCallback([=] {\n"
     "\t\tPlumaMusic::ShareCurrent(_controller);\n\t});\n"),
    (MUSIC_PLAYER_WIDGET, "\t_volumeToggle->moveToRight(right, 0); right += _volumeToggle->width();\n",
     "\t_volumeToggle->moveToRight(right, 0); right += _volumeToggle->width();\n"
     "\tif (!_plumaForward->isHidden()) { // pluma\n"
     "\t\t_plumaForward->moveToRight(right, 0); right += _plumaForward->width();\n\t}\n"),
    (MUSIC_PLAYER_WIDGET, "\t_repeatToggle->setVisible(_type == AudioMsgId::Type::Song);\n",
     "\t_plumaForward->setVisible((_type == AudioMsgId::Type::Song) // pluma\n"
     "\t\t&& PlumaMusic::CanShareCurrent(_controller));\n"
     "\t_repeatToggle->setVisible(_type == AudioMsgId::Type::Song);\n"),
    (MUSIC_PLAYER_WIDGET, "\t\tresult += _repeatToggle->width()\n",
     "\t\tif (!_plumaForward->isHidden()) { // pluma\n"
     "\t\t\tresult += _plumaForward->width();\n\t\t}\n"
     "\t\tresult += _repeatToggle->width()\n"),
    (MUSIC_PLAYER_WIDGET, *_before('#include "styles/style_media_player.h"\n', MUSIC_STYLE_INCLUDE)),
    # The section's music has its cover in the bar, and one speed: with no button of it
    # the speed chosen for audio files would stay with no way back (the owner, 2026-12-22).
    (MUSIC_PLAYER_WIDGET_H, *_before("namespace Media {\nenum class OrderMode;\n",
     "namespace PlumaMusic { // pluma\nclass ChatsBarCover;\n} // namespace PlumaMusic\n\n")),
    (MUSIC_PLAYER_WIDGET_H, "\tobject_ptr<Ui::FlatLabel> _nameLabel;\n",
     "\tobject_ptr<PlumaMusic::ChatsBarCover> _plumaCover; // pluma\n\tobject_ptr<Ui::FlatLabel> _nameLabel;\n"),
    (MUSIC_PLAYER_WIDGET, ", _nameLabel(this, st::mediaPlayerName)\n",
     ", _plumaCover(this) // pluma\n, _nameLabel(this, st::mediaPlayerName)\n"),
    (MUSIC_PLAYER_WIDGET, "\tresult += st::mediaPlayerPadding;\n\treturn result;\n}\n\nint Widget::getNameRight() const {\n",
     "\tresult += st::mediaPlayerPadding;\n"
     "\tif (!_plumaCover->isHidden()) { // pluma\n"
     "\t\tresult += _plumaCover->width() + st::mediaPlayerPadding;\n\t}\n"
     "\treturn result;\n}\n\nint Widget::getNameRight() const {\n"),
    (MUSIC_PLAYER_WIDGET, "\t_nameLabel->resizeToNaturalWidth(widthForName);\n",
     "\t_plumaCover->moveToLeft( // pluma\n"
     "\t\tleft - st::mediaPlayerPadding - _plumaCover->width(),\n"
     "\t\t(st::mediaPlayerHeight - _plumaCover->height()) / 2);\n"
     "\t_nameLabel->resizeToNaturalWidth(widthForName);\n"),
    (MUSIC_PLAYER_WIDGET, "\t_speedController->reloadFromLookup();\n\n\tauto textWithEntities",
     "\t_speedController->reloadFromLookup();\n\t_plumaCover->showFor(current); // pluma\n\n\tauto textWithEntities"),
    (MUSIC_PLAYER_WIDGET, "\treturn _lastSongId.changeablePlaybackSpeed()\n",
     "\treturn _lastSongId.changeablePlaybackSpeed()\n"
     "\t\t&& !_plumaOneSpeed // pluma\n"),
    # kept, not asked for later: the account of the last one may be gone by then
    (MUSIC_PLAYER_WIDGET_H, "\tAudioMsgId _lastSongId;\n",
     "\tAudioMsgId _lastSongId;\n\tbool _plumaOneSpeed = false; // pluma\n"),
    (MUSIC_PLAYER_WIDGET, "\t_lastSongId = current;\n",
     "\t_lastSongId = current;\n"
     "\t_plumaOneSpeed = PlumaMusic::Player::Playing(current); // pluma\n"),
    (MUSIC_PLAYER, "\tif (!audioId.changeablePlaybackSpeed()) {\n\t\treturn 1.;\n",
     "\tif (!audioId.changeablePlaybackSpeed()\n"
     "\t\t|| PlumaMusic::Player::Playing(audioId)) { // pluma: it has one speed\n\t\treturn 1.;\n"),
    # What people listen to (task 154).
    (MUSIC_USER_PRIVACY_H, "\t\tSavedMusic,\n", "\t\tSavedMusic,\n\t\tPlumaListening, // pluma\n"),
    (MUSIC_USER_PRIVACY, "\tcase Key::SavedMusic: return MTP_inputPrivacyKeySavedMusic();\n",
     "\tcase Key::SavedMusic: return MTP_inputPrivacyKeySavedMusic();\n"
     "\tcase Key::PlumaListening: return MTP_inputPrivacyKeyPlumaListening();\n"),
    (MUSIC_USER_PRIVACY, "\tcase mtpc_inputPrivacyKeySavedMusic: return Key::SavedMusic;\n",
     "\tcase mtpc_inputPrivacyKeySavedMusic: return Key::SavedMusic;\n"
     "\tcase mtpc_privacyKeyPlumaListening:\n"
     "\tcase mtpc_inputPrivacyKeyPlumaListening: return Key::PlumaListening;\n"),
    (MUSIC_PRIVACY_SETTINGS, *_before('#include "main/main_session.h"\n',
     '#include "pluma_music/pluma_music_privacy.h" // pluma\n' + MUSIC_SECTION_INCLUDE)),
    (MUSIC_PRIVACY_SETTINGS, *_before(
        "\tbuilder.addPrivacyButton({\n\t\t.id = u\"privacy/groups\"_q,\n",
        "\t// pluma: what plays now, apart from the music of the profile.\n"
        "\tif (PlumaMusic::Available(builder.session())) {\n"
        "\t\tbuilder.addPrivacyButton({\n"
        "\t\t\t.id = u\"privacy/listening\"_q,\n"
        "\t\t\t.title = tr::lng_pluma_music_listening_privacy(),\n"
        "\t\t\t.key = Key::PlumaListening,\n"
        "\t\t\t.controllerFactory = [] {\n"
        "\t\t\t\treturn std::make_unique<PlumaMusic::ListeningPrivacyController>();\n"
        "\t\t\t},\n"
        "\t\t\t.keywords = { u\"music\"_q, u\"listening\"_q },\n"
        "\t\t});\n\t}\n\n")),
    (MUSIC_TOP_BAR, *_before('#include "main/main_session.h"\n', MUSIC_LISTENING_INCLUDE + MUSIC_SESSION_INCLUDE)),
    (MUSIC_TOP_BAR, "\t\t\ttitlePeerTextOnline = Data::OnlineTextActive(user, now);\n",
     "\t\t\ttitlePeerTextOnline = Data::OnlineTextActive(user, now);\n"
     "\t\t\t// pluma: what the person listens to stands where \"online\" does.\n"
     "\t\t\tconst auto listening = session().plumaMusic().listening().status(user);\n"
     "\t\t\t_plumaListening = !listening.isEmpty();\n"
     "\t\t\tif (_plumaListening) {\n"
     "\t\t\t\ttext = listening;\n\t\t\t\ttitlePeerTextOnline = true;\n\t\t\t}\n"),
    (MUSIC_TOP_BAR, "\tQString text;\n\tconst auto now = base::unixtime::now();\n"
     "\tbool titlePeerTextOnline = false;\n",
     "\tQString text;\n\tconst auto now = base::unixtime::now();\n"
     "\tbool titlePeerTextOnline = false;\n\t_plumaListening = false; // pluma\n"),
    (MUSIC_TOP_BAR,
     "\t\t\t? st::historyStatusFgActive\n\t\t\t: st::historyStatusFg);\n"
     "\t\t_titlePeerText.drawLeftElided(\n",
     "\t\t\t? st::historyStatusFgActive\n\t\t\t: st::historyStatusFg);\n"
     "\t\tif (_plumaListening) { // pluma: the bars that move while music plays\n"
     "\t\t\tconst auto skip = PlumaMusic::PaintStatusBars(p, left, top);\n"
     "\t\t\tleft += skip;\n\t\t\tavailableWidth -= skip;\n"
     "\t\t\t_plumaBarsTimer.callOnce(PlumaMusic::kBarsFrame);\n\t\t}\n"
     "\t\t_titlePeerText.drawLeftElided(\n"),
    (MUSIC_TOP_BAR, ", _onlineUpdater([=] { updateOnlineDisplay(); }) {\n",
     ", _onlineUpdater([=] { updateOnlineDisplay(); })\n"
     ", _plumaBarsTimer([=] { update(); }) { // pluma\n"
     "\tcontroller->session().plumaMusic().listening().changes(\n"
     "\t) | rpl::on_next([=](not_null<UserData*> user) {\n"
     "\t\tif (_activeChat.key.peer() == user) {\n\t\t\tupdateOnlineDisplay();\n\t\t}\n"
     "\t}, lifetime());\n"),
    (MUSIC_TOP_BAR_H, "\tbase::Timer _onlineUpdater;\n",
     "\tbase::Timer _onlineUpdater;\n\tbool _plumaListening = false; // pluma\n\tbase::Timer _plumaBarsTimer;\n"),
    (MUSIC_DIALOGS_LAYOUT, *_before('#include "main/main_session.h"\n', MUSIC_LISTENING_INCLUDE + MUSIC_SESSION_INCLUDE)),
    (MUSIC_DIALOGS_LAYOUT,
     "\t\tauto badgeWidth = 0;\n\t\tif ((history || sublist) && !context.search) {\n",
     "\t\t// pluma: the mark of a person who listens to music now.\n"
     "\t\tconst auto plumaBars = (history && from->isUser())\n"
     "\t\t\t? PlumaMusic::ListeningMarkWidth(from->asUser())\n\t\t\t: 0;\n"
     "\t\trectForName.setWidth(rectForName.width() - plumaBars);\n"
     "\t\tauto badgeWidth = 0;\n\t\tif ((history || sublist) && !context.search) {\n"),
    (MUSIC_DIALOGS_LAYOUT,
     "\t\tif (drawMuteIcon) {\n\t\t\tconst auto &muteIcon = ThreeStateIcon(\n"
     "\t\t\t\tst::dialogsMuteIcon,\n\t\t\t\tcontext.active,\n\t\t\t\tcontext.selected);\n"
     "\t\t\tconst auto nameW = std::min(\n",
     "\t\tif (plumaBars) { // pluma\n"
     "\t\t\tPlumaMusic::PaintListeningMark(\n\t\t\t\tp,\n"
     "\t\t\t\tQPoint(\n"
     "\t\t\t\t\trectForName.left()\n"
     "\t\t\t\t\t\t+ std::min(rowName.maxWidth(), rectForName.width())\n"
     "\t\t\t\t\t\t+ badgeWidth,\n"
     "\t\t\t\t\trectForName.top()),\n"
     "\t\t\t\tcontext.active);\n"
     "\t\t\tbadgeWidth += plumaBars;\n\t\t}\n"
     "\t\tif (drawMuteIcon) {\n\t\t\tconst auto &muteIcon = ThreeStateIcon(\n"
     "\t\t\t\tst::dialogsMuteIcon,\n\t\t\t\tcontext.active,\n\t\t\t\tcontext.selected);\n"
     "\t\t\tconst auto nameW = std::min(\n"),
    # The strip in a profile stands beside the one of the profile's music.
    (MUSIC_PILLS_H, "\tconst std::unique_ptr<MusicButton> _music;\n",
     "\tconst std::unique_ptr<MusicButton> _music;\n"
     "\tconst std::unique_ptr<MusicButton> _plumaListening; // pluma\n"),
    (MUSIC_PILLS, "namespace Info::Profile {\nnamespace {\n\nconstexpr auto kFadeStart = 0.6;\n",
     MUSIC_LISTENING_INCLUDE + MUSIC_SESSION_INCLUDE
     + "namespace Info::Profile {\nnamespace {\n\nconstexpr auto kFadeStart = 0.6;\n"),
    (MUSIC_PILLS, ", _music(std::make_unique<MusicButton>(parent)) {\n",
     ", _music(std::make_unique<MusicButton>(parent))\n"
     ", _plumaListening(std::make_unique<MusicButton>(parent)) { // pluma\n"
     "\tPlumaMusic::SetupListeningPill(_plumaListening.get(), controller, user);\n"
     "\trpl::duplicate(edgeColor) | rpl::on_next([=](std::optional<QColor> color) {\n"
     "\t\t_plumaListening->setOverrideBg(color);\n\t}, _lifetime);\n"),
    (MUSIC_PILLS,
     "\t\t_reserve = rpl::combine(\n\t\t\tbalance->shownValue(),\n\t\t\tmusic->shownValue()\n"
     "\t\t) | rpl::map([](bool hasBalance, bool hasMusic) {\n\t\t\treturn (hasBalance || hasMusic)\n",
     "\t\t_reserve = rpl::combine(\n\t\t\tbalance->shownValue(),\n\t\t\tmusic->shownValue(),\n"
     "\t\t\t_plumaListening->shownValue() // pluma\n"
     "\t\t) | rpl::map([](bool hasBalance, bool hasMusic, bool listening) {\n"
     "\t\t\treturn (hasBalance || hasMusic || listening)\n"),
    (MUSIC_PILLS, "\t\tmusic->naturalWidthValue() | rpl::to_empty,\n",
     "\t\t_plumaListening->naturalWidthValue() | rpl::to_empty, // pluma\n"
     "\t\t_plumaListening->shownValue() | rpl::to_empty,\n"
     "\t\tmusic->naturalWidthValue() | rpl::to_empty,\n"),
    (MUSIC_PILLS, "\t_music->setOpacity(opacity);\n",
     "\t_music->setOpacity(opacity);\n\t_plumaListening->setOpacity(opacity); // pluma\n"),
    (MUSIC_PILLS, "\t\t_music->move(_music->x(), _top);\n",
     "\t\t_music->move(_music->x(), _top);\n"
     "\t\t_plumaListening->move(_plumaListening->x(), _top); // pluma\n"),
    (MUSIC_PILLS,
     "\tconst auto available = _outerWidth - rect::m::sum::h(padding);\n"
     "\tif (available <= 0) {\n\t\treturn;\n\t}\n",
     "\t// pluma: the track that plays now goes first; the rest shares what is left.\n"
     "\tconst auto whole = _outerWidth - rect::m::sum::h(padding);\n"
     "\tconst auto alone = _balance->isHidden() && _music->isHidden();\n"
     "\tconst auto listening = _plumaListening->isHidden()\n\t\t? 0\n"
     "\t\t: std::min(\n\t\t\t_plumaListening->naturalWidth(),\n"
     "\t\t\talone ? whole : (whole / 2));\n"
     "\tif (listening > 0) {\n\t\t_plumaListening->resizeToWidth(listening);\n\t}\n"
     "\tconst auto listeningSkip = (listening > 0 && !alone)\n"
     "\t\t? (listening + st::infoProfileTopBarPillsGap)\n\t\t: listening;\n"
     "\tconst auto available = whole - listeningSkip;\n"
     "\tif (available <= 0) {\n"
     "\t\t_plumaListening->move(padding.left() + (whole - listening) / 2, _top);\n"
     "\t\treturn;\n\t}\n"),
    (MUSIC_PILLS,
     "\tconst auto left = padding.left()\n\t\t+ (available - musicWidth - gap - balanceWidth) / 2;\n",
     "\tconst auto left = padding.left()\n\t\t+ (available - musicWidth - gap - balanceWidth) / 2\n"
     "\t\t+ listeningSkip; // pluma\n"
     "\t_plumaListening->move(left - listeningSkip, _top);\n"),
    # The downloaded music in the settings of the storage (task 153). It goes
    # with the account, not with the cache.
    (MUSIC_LOCAL_STORAGE, *_before('#include "main/main_session.h"\n',
     MUSIC_SECTION_INCLUDE + '#include "pluma_music/pluma_music_storage.h" // pluma\n')),
    (MUSIC_LOCAL_STORAGE,
     "\taddAbout(tr::lng_local_storage_about());\n",
     "\taddAbout(tr::lng_local_storage_about());\n\n"
     "\tif (PlumaMusic::Available(&controller()->session())) { // pluma\n"
     "\t\tconst auto musicIsland = AddIsland(container);\n"
     "\t\tPlumaMusic::FillStorage(musicIsland, controller());\n"
     "\t\tUi::AddSkip(musicIsland, st::localStorageIslandPadding);\n"
     "\t\taddAbout(tr::lng_pluma_music_downloaded_music_text());\n\t}\n"),
    (MUSIC_STORAGE_ACCOUNT_H, "\t[[nodiscard]] QString cachePath() const;\n",
     "\t[[nodiscard]] QString cachePath() const;\n"
     "\t[[nodiscard]] QString plumaMusicPath() const; // pluma: the downloaded music\n"),
    (MUSIC_STORAGE_ACCOUNT, *_before("QString Account::cachePath() const {\n",
     "// pluma: beside the cache, so that its cleaning leaves the music alone.\n"
     "QString Account::plumaMusicPath() const {\n"
     "\tExpects(!_databasePath.isEmpty());\n\n"
     "\treturn _databasePath + u\"pluma_music/\"_q;\n}\n\n")),
    (MUSIC_STORAGE_ACCOUNT, "\t\ttemp = _tempPath,\n\t\tnames = std::move(names),\n",
     "\t\ttemp = _tempPath,\n\t\tmusic = plumaMusicPath(), // pluma\n\t\tnames = std::move(names),\n"),
    (MUSIC_STORAGE_ACCOUNT, "\t\tQDir(temp).removeRecursively();\n\t});\n",
     "\t\tQDir(temp).removeRecursively();\n\t\tQDir(music).removeRecursively(); // pluma\n\t});\n"),
    # The entries.
    (MAIN_MENU, *_before('#include "main/main_session.h"\n', MUSIC_SECTION_INCLUDE)),
    (MAIN_MENU, *_before('#include "styles/style_menu_icons.h"\n', '#include "styles/style_pluma_music.h" // pluma\n')),
    (MAIN_MENU, *_before(
        "\t\tconst auto showNews = [=](Qt::KeyboardModifiers modifiers) {\n",
        "\t\t// pluma: the Music section, where News stands. The date is past: no \"new\" badge.\n"
        "\t\taddBadgedAction(\n"
        "\t\t\ttr::lng_pluma_music_title(),\n"
        "\t\t\t{ &st::plumaMusicMenuIcon },\n"
        "\t\t\tPlumaMusic::AvailableValue(session),\n"
        "\t\t\tQDate(2026, 1, 1)\n"
        "\t\t)->setClickedCallback([=] {\n"
        "\t\t\tcontroller->window().hideSettingsAndLayer();\n"
        "\t\t\tPlumaMusic::Show(controller);\n"
        "\t\t\tcontroller->removeLayerBlackout();\n"
        "\t\t});\n")),
    (MUSIC_FILTERS_MENU_H, "\tUi::SideBarButton _menu;\n",
     "\tUi::SideBarButton _menu;\n\tUi::SideBarButton _music; // pluma: the Music section\n"),
    (MUSIC_FILTERS_MENU, *_before('#include "main/main_session.h"\n', MUSIC_SECTION_INCLUDE)),
    (MUSIC_FILTERS_MENU, *_before('#include "styles/style_window.h"\n', '#include "styles/style_pluma_music.h" // pluma\n')),
    (MUSIC_FILTERS_MENU, ", _menu(&_outer, TextWithEntities(), st::windowFiltersMainMenu)\n",
     ", _menu(&_outer, TextWithEntities(), st::windowFiltersMainMenu)\n"
     ", _music( // pluma\n\t&_outer,\n\t{ tr::lng_pluma_music_title(tr::now) },\n\tst::plumaMusicSideBarButton)\n"),
    (MUSIC_FILTERS_MENU,
     "\t_parent->heightValue(\n\t) | rpl::on_next([=](int height) {\n",
     "\t// pluma: over the folders, in one press from the chats.\n"
     "\t_music.setClickedCallback([=] {\n\t\tPlumaMusic::Show(_session);\n\t});\n"
     "\tPlumaMusic::ShownValue(_session) | rpl::on_next([=](bool shown) {\n"
     "\t\t_music.setActive(shown);\n"
     "\t\tconst auto i = _filters.find(_activeFilterId);\n"
     "\t\tif (i != end(_filters)) {\n"
     "\t\t\ti->second->setActive(!shown);\n"
     "\t\t}\n"
     "\t}, _outer.lifetime());\n"
     "\trpl::combine(\n\t\t_parent->heightValue(),\n"
     "\t\tPlumaMusic::AvailableValue(&_session->session())\n"
     "\t) | rpl::on_next([=](int height, bool music) {\n"),
    (MUSIC_FILTERS_MENU,
     "\t\t_menu.move(0, 0);\n\t\t_scroll.setGeometry(\n"
     "\t\t\t{ 0, _menu.height(), width, height - _menu.height() });\n",
     "\t\t_menu.move(0, 0);\n"
     "\t\t_music.resizeToWidth(width);\n"
     "\t\t_music.move(0, _menu.height());\n"
     "\t\t_music.setVisible(music);\n"
     "\t\tconst auto top = _menu.height() + (music ? _music.height() : 0);\n"
     "\t\t_scroll.setGeometry({ 0, top, width, height - top });\n"),
)


def music_icons():
    """{path in the tree: text} of music/icons, the section's own icons."""
    files = {}
    for p in sorted(MUSIC_ICONS.iterdir()):
        if p.suffix != ".svg" or not re.fullmatch(r"[a-z_]+", p.stem):
            raise PatchError(f"music/icons/{p.name}: the folder holds .svg icons alone")
        text = p.read_text(encoding="utf-8")
        # The one address an SVG has to name is its namespace.
        found = addresses(text.replace('xmlns="http://www.w3.org/2000/svg"', ""))
        if found or engine_name_found(text) or not text.startswith("<svg "):
            raise PatchError(f"music/icons/{p.name}: {found[0] if found else 'not an icon of the section'}")
        files[f"{MUSIC_ICONS_TREE}/{p.name}"] = text
    return files


def music_section(tree):
    icons = music_icons()
    folder = tree.root / MUSIC_ICONS_TREE
    if folder.is_dir() and any(folder.iterdir()):
        raise PatchError(f"{MUSIC_ICONS_TREE}: upstream has the folder of the Music section's icons")
    for rel, old, _ in MUSIC_SECTION_EDITS:
        tree.expect(rel, old)
    for rel, text in icons.items():
        tree.write(rel, text)
    for rel, old, new in MUSIC_SECTION_EDITS:
        tree.replace(rel, old, new)


def verify_music_section(tree):
    for rel, text in music_icons().items():
        if tree.read(rel) != text:
            raise PatchError(f"{rel}: not the icon of music/icons")
    for rel, _, new in MUSIC_SECTION_EDITS:
        if tree.read(rel).count(new) != 1:
            raise PatchError(f"{rel}: the Music section's {new.strip().splitlines()[0].strip()!r} is not there once")
    # A song the app's player loads by itself would leave the queue out: three
    # places ask it, the fourth (plumaUpcoming) is the queue of a chat.
    player = tree.read(MUSIC_PLAYER)
    if player.count("PlumaMusic::Player::Of(data->current)") != 3:
        raise PatchError(f"{MUSIC_PLAYER}: the queue of the Music section is asked in other places than three")


def music_section_edited():
    """The upstream files music_section() edits."""
    return tuple(dict.fromkeys(rel for rel, _, _ in MUSIC_SECTION_EDITS))


def main(argv=None):
    args = argv if argv is not None else sys.argv[1:]
    if args == ["--paths"]:
        print("\n".join(UPSTREAM_PATHS))
        return 0
    if args == ["--submodule-paths"]:
        print("\n".join(f"{sub} {path}" for sub, path in SUBMODULE_PATHS))
        return 0
    if len(args) == 2 and args[0] == "--strings":
        try:
            counts = lang_counts(pathlib.Path(args[1]).read_bytes().decode("utf-8"))
        except PatchError as e:
            print(f"patch: {e}", file=sys.stderr)
            return 1
        print("\n".join(f"{key} {count}" for key, count in counts.items()))
        return 0
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                 epilog="patch.py --paths and --submodule-paths print the upstream paths the patch reads; "
                                        "patch.py --strings <lang.strings> the table of brand/strings.txt.")
    ap.add_argument("--source", required=True, help="the tdesktop checkout")
    ap.add_argument("--upstream", required=True, help="upstream.env")
    ap.add_argument("--app", required=True, help="config/app.env")
    ap.add_argument("--server-ipv4", required=True)
    ap.add_argument("--server-port", required=True)
    ap.add_argument("--server-ipv6", default="")
    ap.add_argument("--rsa-public-key", required=True, help="PKCS#1 PEM of the server key")
    ap.add_argument("--update-keys", required=True, help="the folder of Pluma's update root key and manifest (config/update)")
    ap.add_argument("--build", type=int, default=0, help="the build number, added to AppVersion")
    ap.add_argument("--update-prefix", default="", help="the update prefix instead of PLUMA_UPDATE_PREFIX (a development build)")
    ap.add_argument("--data-name", default="", help="the name of the data folder instead of the app's (a development build)")
    ap.add_argument("--dev-cdn-http", default="",
                    help="the address the HTTPS CDN may also be plain HTTP at (a development build)")
    ap.add_argument("--edge-ws-urls", default="",
                    help="the edges of the server, wss:// addresses by commas in the order tried (PLUMA_EDGE_WS_URLS)")
    a = ap.parse_args(args)
    try:
        app = load_env(a.app)
        if a.update_prefix:
            app["PLUMA_UPDATE_PREFIX"] = a.update_prefix
        if a.data_name:
            app["PLUMA_DATA_NAME"] = a.data_name
        c = Config(load_env(a.upstream), app, a.server_ipv4, a.server_port, a.server_ipv6,
                   pathlib.Path(a.rsa_public_key).read_text(), read_update_keys(a.update_keys), a.build,
                   a.dev_cdn_http, a.edge_ws_urls)
        tree = Tree(a.source)
        if (tree.root / MARKER).exists():
            raise PatchError(f"{a.source} is patched already; fetch it again (ci/fetch-upstream.sh)")
        patch(tree, c)
        verify(tree, c)
    except PatchError as e:
        print(f"patch: {e}", file=sys.stderr)
        return 1
    address = c.ipv4 + (f", {c.ipv6}" if c.ipv6 else "")
    print(f"patch: {c.app_id} \"{c.app_name}\" {c.release_version}, api_id {c.api_id}, layer {c.layer}, "
          f"server {address} port {c.port}, server key {c.fingerprint:#018x} ({c.fingerprint}), "
          f"edges {', '.join(c.edge_urls) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
