"""The catalog of the Music section and its checks (task 141 of the server
repository, ADR 0077 sections 11 and 12).

The section's code is not kept as Python strings in patch.py: the files under
music/<client>/ are real sources, which the patch copies into the upstream
tree and the build compiles. Their texts are keys of the table
music/strings.json, one table for the five clients, with the key of each
client and the text of every language a client bundles.

Two rules hold for everything here:
- the client speaks only to Pluma: no URL, IP address or host name in the
  catalog or the texts, except the addresses of ALLOWED_HOSTS;
- the name of the engine behind the section appears nowhere in the repository.

The same file, with the same table, is in pluma-android, pluma-desktop,
pluma-ios, pluma-macos and pluma-web: a new string goes into all five
(ci/music_test.py compares them with the checkouts PLUMA_CLIENT_REPOS names).
In the last three each patch.py says where its catalog goes and which reader
takes which file; Android and Desktop take the strings alone from here, and
their patch.py reads their Java and C++. Standard library only.
"""

import ipaddress
import json
import pathlib
import re
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
CATALOG = ROOT / "music"

# The clients of the table, by the names the server's language pack gives them
# (pkg/langpack own.json and patchkeys.json), and the form of their keys
# (ADR 0077 section 11).
KEY_FORMS = {
    "android": re.compile(r"PlumaMusic(?:[A-Z][A-Za-z0-9]*)*"),
    "ios": re.compile(r"Pluma\.Music(?:\.[A-Z][A-Za-z0-9]*)*"),
    "macos": re.compile(r"Pluma\.Music(?:\.[A-Z][A-Za-z0-9]*)*"),
    "tdesktop": re.compile(r"lng_pluma_music(?:_[a-z0-9]+)*"),
    "webk": re.compile(r"Pluma\.Music(?:\.[A-Z][A-Za-z0-9]*)*"),
}
LANGUAGE = re.compile(r"[a-z]{2,3}(?:-[a-z0-9]+)?")

# Pluma's addresses a file of the catalog may name. What the section fetches goes
# through MTProto to the server the app is built for; the one page it opens is the
# sign-in to another music service, in the browser of the system.
ALLOWED_HOSTS = frozenset({"oauth.sckra.dev"})

# The engine's name, by its code points, so that this file does not carry it.
# Its trademark rules keep it out of our code, names, strings and requests.
ENGINE_NAME = "".join(map(chr, (79, 99, 116, 111)))
ENGINE_NAME_WORD = re.compile("(?<![A-Za-z])" + "".join(f"[{ch.upper()}{ch.lower()}]" for ch in ENGINE_NAME)
                              + "(?![a-z])")


class CatalogError(Exception):
    pass


# --- Addresses -----------------------------------------------------------------

URL = re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]*)://([^\s/?#\"'`<>\\]*)")
IPV4 = re.compile(r"(?<![0-9A-Za-z_.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![0-9A-Za-z_]|\.\d)")
IPV6 = re.compile(r"(?<![0-9A-Za-z_:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![0-9A-Za-z_:])")
HOST = re.compile(r"(?<![A-Za-z0-9_-])(?<![A-Za-z0-9_-]\.)((?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+([A-Za-z]{2,63}))"
                  r"(?![A-Za-z0-9_-]|\.[A-Za-z0-9])")
LOCALHOST = re.compile(r"(?<![A-Za-z0-9_.-])localhost(?![A-Za-z0-9_-])", re.IGNORECASE)

# The top-level domains a name in a string is taken for a host by: the country
# codes (ISO 3166-1, with uk, eu and su) and the generic ones in wide use. A
# member path such as track.title is no host; a dotted string ending in one of
# these is.
COUNTRY_DOMAINS = frozenset("""
    ad ae af ag ai al am ao aq ar as at au aw ax az ba bb bd be bf bg bh bi bj bl bm bn bo bq br bs bt bv bw by bz
    ca cc cd cf cg ch ci ck cl cm cn co cr cu cv cw cx cy cz de dj dk dm do dz ec ee eg eh er es et fi fj fk fm fo
    fr ga gb gd ge gf gg gh gi gl gm gn gp gq gr gs gt gu gw gy hk hm hn hr ht hu id ie il im in io iq ir is it je
    jm jo jp ke kg kh ki km kn kp kr kw ky kz la lb lc li lk lr ls lt lu lv ly ma mc md me mf mg mh mk ml mm mn mo
    mp mq mr ms mt mu mv mw mx my mz na nc ne nf ng ni nl no np nr nu nz om pa pe pf pg ph pk pl pm pn pr ps pt pw
    py qa re ro rs ru rw sa sb sc sd se sg sh si sj sk sl sm sn so sr ss st sv sx sy sz tc td tf tg th tj tk tl tm
    tn to tr tt tv tw tz ua ug um us uy uz va vc ve vg vi vn vu wf ws ye yt za zm zw uk eu su ac
""".split())
GENERIC_DOMAINS = frozenset("""
    com net org info biz edu gov mil int arpa name pro mobi tel asia xxx aero coop museum jobs travel cat post
    app dev page cloud online site website web tech io ai xyz top club store shop space live stream music audio
    video media news blog link digital network host hosting email today world global center agency studio art
    fm radio tube watch film movie movies show social chat zone one plus fun cool rocks lol wiki help support
    google youtube apple amazon microsoft yandex vk mail
""".split())
TOP_DOMAINS = COUNTRY_DOMAINS | GENERIC_DOMAINS


def _allowed(host):
    return host.lower().rstrip(".") in ALLOWED_HOSTS


def foreign_addresses(text, literals, exempt=frozenset()):
    """(line, what) of every URL, IP address or host name in a file that is
    not one of ALLOWED_HOSTS. URLs and IP addresses count anywhere in the
    text, comments included; host names count in the literals (line, text)
    a reader found, as outside them a dotted name is a member path. exempt
    are literals that are no address: the table's string keys."""
    found = []

    def line_of(pos):
        return text.count("\n", 0, pos) + 1

    for m in URL.finditer(text):
        if not _allowed(m.group(2).rpartition("@")[2].split(":")[0]):
            found.append((line_of(m.start()), m.group(0)))
    for m in IPV4.finditer(text):
        if all(int(octet) <= 255 for octet in m.groups()) and not _allowed(m.group(0)):
            found.append((line_of(m.start()), m.group(0)))
    for m in IPV6.finditer(text):
        try:
            ipaddress.IPv6Address(m.group(0))
        except ValueError:
            continue
        if m.group(0) != "::" and not _allowed(m.group(0)):
            found.append((line_of(m.start()), m.group(0)))
    for line, literal in literals:
        if literal in exempt:
            continue
        for m in HOST.finditer(literal):
            if literal[max(0, m.start() - 3):m.start()] == "://":
                continue  # the host of a URL, which counts as the URL
            if m.group(2).lower() in TOP_DOMAINS and not _allowed(m.group(1)):
                found.append((line + literal.count("\n", 0, m.start()), m.group(1)))
        for m in LOCALHOST.finditer(literal):
            found.append((line + literal.count("\n", 0, m.start()), m.group(0)))
    return sorted(set(found))


# --- Readers of literals -------------------------------------------------------
# Each returns [(line, text)] of the string literals of a file, the pieces of an
# interpolated one joined by a space, and fails on text it cannot read to the
# end (an unterminated string or comment): a file the check cannot read does
# not pass it.


class _Reader:
    def __init__(self, name, text):
        self.name = name
        self.text = text
        self.out = []

    def line(self, pos):
        return self.text.count("\n", 0, pos) + 1

    def fail(self, pos, what):
        raise CatalogError(f"{self.name}:{self.line(pos)}: {what}; the check cannot read the file")

    def skip_line_comment(self, i):
        j = self.text.find("\n", i)
        return len(self.text) if j < 0 else j

    def skip_block_comment(self, i, nested):
        depth, j = 0, i
        while j < len(self.text):
            if self.text.startswith("/*", j):
                depth, j = depth + 1, j + 2
                continue
            if self.text.startswith("*/", j):
                depth, j = depth - 1, j + 2
                if depth == 0 or not nested:
                    return j
                continue
            j += 1
        self.fail(i, "an unterminated comment")


_SWIFT_STRING = re.compile(r'(#*)("""|")')


class _SwiftReader(_Reader):
    def code(self, i, interpolation):
        """Code from i to the end, or past the bracket that closes an
        interpolation."""
        text, depth = self.text, 0
        while i < len(text):
            c = text[i]
            if text.startswith("//", i):
                i = self.skip_line_comment(i)
                continue
            if text.startswith("/*", i):
                i = self.skip_block_comment(i, nested=True)
                continue
            if c in "#\"":
                m = _SWIFT_STRING.match(text, i)
                if m and (c == '"' or m.group(1)):
                    i = self.string(i, m.end(), len(m.group(1)), m.group(2))
                    continue
            if c == "(":
                depth += 1
            elif c == ")":
                if interpolation and depth == 0:
                    return i + 1
                depth -= 1
            i += 1
        if interpolation:
            self.fail(i, "an unterminated interpolation")
        return i

    def string(self, start, i, hashes, quote):
        text, pounds = self.text, "#" * hashes
        end, escape = quote + pounds, "\\" + pounds
        parts = []
        while i < len(text):
            if text.startswith(end, i):
                self.out.append((self.line(start), "".join(parts)))
                return i + len(end)
            if text.startswith(escape, i):
                k = i + len(escape)
                if text.startswith("(", k):
                    parts.append(" ")
                    i = self.code(k + 1, interpolation=True)
                    continue
                parts.append(text[i:k + 1])
                i = k + 1
                continue
            if quote == '"' and text[i] == "\n":
                break
            parts.append(text[i])
            i += 1
        self.fail(start, "an unterminated string")


# Where a slash starts a regular expression and not a division: after these
# characters or keywords. Not after < or >, where in TSX it closes a tag.
_TS_REGEX_AFTER = re.compile(r"(?:[(,=:\[!&|?{};+\-*%~^]|\breturn|\btypeof|\bcase|\bdo|\belse|\bin|\bof|^)\s*$")


class _TsReader(_Reader):
    def code(self, i, interpolation):
        text, depth = self.text, 0
        while i < len(text):
            c = text[i]
            if text.startswith("//", i):
                i = self.skip_line_comment(i)
                continue
            if text.startswith("/*", i):
                i = self.skip_block_comment(i, nested=False)
                continue
            if c in "'\"":
                i = self.quoted(i, c)
                continue
            if c == "`":
                i = self.template(i)
                continue
            # "/>" closes a tag of TSX, however deep it stands
            if c == "/" and not text.startswith("/>", i) and _TS_REGEX_AFTER.search(text[max(0, i - 16):i]):
                i = self.regex(i)
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                if interpolation and depth == 0:
                    return i + 1
                depth -= 1
            i += 1
        if interpolation:
            self.fail(i, "an unterminated interpolation")
        return i

    def quoted(self, start, quote):
        text, i, parts = self.text, start + 1, []
        while i < len(text) and text[i] != "\n":
            if text[i] == "\\":
                parts.append(text[i:i + 2])
                i += 2
                continue
            if text[i] == quote:
                self.out.append((self.line(start), "".join(parts)))
                return i + 1
            parts.append(text[i])
            i += 1
        self.fail(start, "an unterminated string")

    def template(self, start):
        text, i, parts = self.text, start + 1, []
        while i < len(text):
            if text[i] == "\\":
                parts.append(text[i:i + 2])
                i += 2
                continue
            if text[i] == "`":
                self.out.append((self.line(start), "".join(parts)))
                return i + 1
            if text.startswith("${", i):
                parts.append(" ")
                i = self.code(i + 2, interpolation=True)
                continue
            parts.append(text[i])
            i += 1
        self.fail(start, "an unterminated template")

    def regex(self, start):
        text, i, in_class = self.text, start + 1, False
        while i < len(text) and text[i] != "\n":
            c = text[i]
            if c == "\\":
                i += 2
                continue
            if c == "[":
                in_class = True
            elif c == "]":
                in_class = False
            elif c == "/" and not in_class:
                self.out.append((self.line(start), text[start + 1:i]))
                return i + 1
            i += 1
        self.fail(start, "an unterminated regular expression")


class _StarlarkReader(_Reader):
    def code(self, i, interpolation):
        text = self.text
        while i < len(text):
            c = text[i]
            if c == "#":
                i = self.skip_line_comment(i)
                continue
            if c in "'\"":
                quote = c * 3 if text.startswith(c * 3, i) else c
                i = self.string(i, quote)
                continue
            i += 1
        return i

    def string(self, start, quote):
        text, i, parts = self.text, start + len(quote), []
        while i < len(text):
            if text[i] == "\\":
                parts.append(text[i:i + 2])
                i += 2
                continue
            if text.startswith(quote, i):
                self.out.append((self.line(start), "".join(parts)))
                return i + len(quote)
            if len(quote) == 1 and text[i] == "\n":
                break
            parts.append(text[i])
            i += 1
        self.fail(start, "an unterminated string")


class _ScssReader(_Reader):
    """Sass in its SCSS syntax: the quoted strings, and what url() takes
    without quotes. A quote may stand in a comment."""

    def code(self, i, interpolation):
        text = self.text
        while i < len(text):
            c = text[i]
            if text.startswith("//", i) and not text.startswith("://", i - 1):
                i = self.skip_line_comment(i)
                continue
            if text.startswith("/*", i):
                i = self.skip_block_comment(i, nested=False)
                continue
            if c in "'\"":
                i = self.string(i, c)
                continue
            m = _SCSS_URL.match(text, i)
            if m:
                self.out.append((self.line(i), m.group(1)))
                i = m.end()
                continue
            i += 1
        return i

    def string(self, start, quote):
        text, i, parts = self.text, start + 1, []
        while i < len(text) and text[i] != "\n":
            if text[i] == "\\":
                parts.append(text[i:i + 2])
                i += 2
                continue
            if text[i] == quote:
                self.out.append((self.line(start), "".join(parts)))
                return i + 1
            parts.append(text[i])
            i += 1
        self.fail(start, "an unterminated string")


_SCSS_URL = re.compile(r"(?i)url\(\s*([^'\"\s)][^\s)]*)\s*\)")

READERS = {"swift": _SwiftReader, "ts": _TsReader, "scss": _ScssReader, "starlark": _StarlarkReader}


def literals(name, text, reader):
    """[(line, text)] of the string literals of a file the named reader takes."""
    r = READERS[reader](name, text)
    r.code(0, interpolation=False)
    return r.out


def check_file(name, text, reader, exempt=frozenset()):
    """A file of the catalog, as it is in the repository or in the tree: no
    address but Pluma's, no engine name."""
    m = ENGINE_NAME_WORD.search(text)
    if m:
        raise CatalogError(f"{name}:{text.count(chr(10), 0, m.start()) + 1}: names the engine")
    found = foreign_addresses(text, literals(name, text, reader), exempt)
    if found:
        line, what = found[0]
        raise CatalogError(f"{name}:{line}: {what!r} is not an address of Pluma; the section speaks only to Pluma")


# --- The catalog ---------------------------------------------------------------


def reader_of(rel, readers):
    """The reader of a file, by its name or its suffix; a file the check has
    no reader for has no place in the catalog."""
    name = rel.rsplit("/", 1)[-1]
    reader = readers.get(name) or readers.get(pathlib.PurePosixPath(name).suffix)
    if not reader:
        raise CatalogError(f"music/{rel}: no reader for this kind of file ({', '.join(sorted(readers))})")
    return reader


def catalog_files(client, readers, catalog=None):
    """[(path within the client's catalog, text)] of music/<client>/, sorted;
    each file read and checked."""
    base = (catalog or CATALOG) / client
    if not base.is_dir():
        raise CatalogError(f"music/{client}: missing")
    files = []
    for p in sorted(base.rglob("*")):
        rel = p.relative_to(base).as_posix()
        if p.is_symlink():
            raise CatalogError(f"music/{client}/{rel}: a symbolic link; the catalog holds files")
        if p.is_dir():
            continue
        if any(part.startswith(".") for part in rel.split("/")):
            raise CatalogError(f"music/{client}/{rel}: a hidden file")
        reader = reader_of(f"{client}/{rel}", readers)
        try:
            text = p.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            raise CatalogError(f"music/{client}/{rel}: not UTF-8 text") from None
        check_file(f"music/{client}/{rel}", text, reader, table_keys(catalog))
        files.append((rel, text))
    if not files:
        raise CatalogError(f"music/{client}: no files")
    return files


# --- The strings ---------------------------------------------------------------


def load_table(catalog=None):
    path = (catalog or CATALOG) / "strings.json"
    try:
        table = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise CatalogError(f"music/strings.json: {e}") from None
    if not isinstance(table, dict) or set(table) != {"strings"} or not isinstance(table["strings"], list):
        raise CatalogError('music/strings.json: not {"strings": [...]}')
    return table["strings"]


def table_keys(catalog=None):
    """Every client's key of every string: literals that are no address."""
    return frozenset(key for entry in load_table(catalog) if isinstance(entry, dict)
                     for key in (entry.get("keys") or {}).values() if isinstance(key, str))


def strings(client, bundled, catalog=None):
    """[(key, {language: text})] of the client's strings, in the table's order.

    The table is checked whole, for all five clients, so that each repository
    keeps it complete: every string has a key of each client in its form, no
    key is there twice, and the client's bundled languages have a text. A
    string only some of the clients show has its keys all the same. A text
    is one line with no parameter (the table has no form for them yet, and no
    client's conversion), no name of Telegram, no address and no engine
    name."""
    entries = load_table(catalog)
    seen = {c: set() for c in KEY_FORMS}
    out = []
    for n, entry in enumerate(entries, 1):
        where = f"music/strings.json: string {n}"
        if not isinstance(entry, dict) or set(entry) != {"keys", "text"}:
            raise CatalogError(f'{where}: not {{"keys": {{...}}, "text": {{...}}}}')
        keys, text = entry["keys"], entry["text"]
        if not isinstance(keys, dict) or set(keys) != set(KEY_FORMS):
            raise CatalogError(f"{where}: keys of {sorted(keys) if isinstance(keys, dict) else keys!r}, "
                               f"expected one of each of {', '.join(sorted(KEY_FORMS))}")
        for c, form in KEY_FORMS.items():
            key = keys[c]
            if not isinstance(key, str) or not form.fullmatch(key):
                raise CatalogError(f"{where}: {c} key {key!r} is not of the form {form.pattern}")
            if key in seen[c]:
                raise CatalogError(f"{where}: {c} key {key} is there twice")
            seen[c].add(key)
        if not isinstance(text, dict) or "en" not in text:
            raise CatalogError(f"{where} ({keys[client]}): no English text")
        for lang, value in text.items():
            if not LANGUAGE.fullmatch(lang):
                raise CatalogError(f"{where} ({keys[client]}): {lang!r} is not a language code")
            check_text(f"{where} ({keys[client]}, {lang})", value)
        missing = [lang for lang in bundled if lang not in text]
        if missing:
            raise CatalogError(f"{where} ({keys[client]}): no text in {', '.join(missing)}, which the {client} app bundles")
        out.append((keys[client], {lang: text[lang] for lang in bundled}))
    return out


def check_text(where, value):
    if not isinstance(value, str) or not value.strip():
        raise CatalogError(f"{where}: an empty text")
    if value != value.strip() or re.search(r"[\x00-\x1f\x7f]", value):
        raise CatalogError(f"{where}: not one line without surrounding spaces")
    if re.search(r"[%{}]", value):
        raise CatalogError(f"{where}: a parameter; the table has no form for them yet")
    if re.search(r"(?i)telegram|телеграм", value):
        raise CatalogError(f"{where}: names Telegram")
    if ENGINE_NAME_WORD.search(value):
        raise CatalogError(f"{where}: names the engine")
    found = foreign_addresses(value, [(1, value)])
    if found:
        raise CatalogError(f"{where}: {found[0][1]!r} is not an address of Pluma")


# --- The repository ------------------------------------------------------------


def repository_files(root=ROOT):
    """The repository's files, tracked and new, without what it ignores (the
    upstream checkout, the build's output)."""
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                         capture_output=True, check=True).stdout
    return sorted({name for name in out.decode("utf-8").split("\0") if name})


def engine_name_hits(root=ROOT):
    """[(path, line)] where the repository names the engine: in a file's name
    or in a text file (binary files, such as the brand's images, are not
    read)."""
    hits = []
    for rel in repository_files(root):
        if ENGINE_NAME_WORD.search(rel):
            hits.append((rel, 0))
        p = pathlib.Path(root) / rel
        if not p.is_file() or p.is_symlink():
            continue
        data = p.read_bytes()
        if b"\0" in data:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        for m in ENGINE_NAME_WORD.finditer(text):
            hits.append((rel, text.count("\n", 0, m.start()) + 1))
    return hits
