#!/usr/bin/env python3
"""Tests of ci/music.py, the same in the repositories of the five clients."""
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import music  # noqa: E402

KEYS = {"android": "PlumaMusicTitle", "ios": "Pluma.Music.Title", "macos": "Pluma.Music.Title",
        "tdesktop": "lng_pluma_music_title", "webk": "Pluma.Music.Title"}


def catalog(root, table=None, files=None):
    """A catalog in root: music/strings.json and {path: text} under music/."""
    base = pathlib.Path(root) / "music"
    base.mkdir(parents=True, exist_ok=True)
    (base / "strings.json").write_text(json.dumps(table if table is not None else {"strings": []}))
    for rel, text in (files or {}).items():
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return base


class RepositoryTest(unittest.TestCase):
    def test_engine_name_nowhere(self):
        self.assertEqual(music.engine_name_hits(), [])

    def test_table(self):
        # The table of this repository holds for every client, with the section's title in it.
        for client, title in {"android": "PlumaMusic", "ios": "Pluma.Music.Title", "macos": "Pluma.Music.Title",
                              "tdesktop": "lng_pluma_music_title", "webk": "Pluma.Music.Title"}.items():
            self.assertEqual(dict(music.strings(client, ("en",)))[title], {"en": "Music"})

    @unittest.skipUnless(os.environ.get("PLUMA_CLIENT_REPOS"),
                         "PLUMA_CLIENT_REPOS names no checkouts of the clients (paths with : between)")
    def test_one_table_for_the_clients(self):
        for repo in os.environ["PLUMA_CLIENT_REPOS"].split(":"):
            for rel in ("music/strings.json", "ci/music.py", "ci/music_test.py"):
                with self.subTest(repo=repo, file=rel):
                    self.assertEqual((pathlib.Path(repo) / rel).read_bytes(), (music.ROOT / rel).read_bytes())

    def test_the_one_address_allowed(self):
        self.assertEqual(music.ALLOWED_HOSTS, frozenset({"oauth.sckra.dev"}))


class EngineNameTest(unittest.TestCase):
    def test_word(self):
        name = music.ENGINE_NAME
        for text in (name, name.lower(), name.upper(), f"{name}Client", f"{name.lower()}_music", f".{name.lower()}-family",
                     f"the {name} engine"):
            self.assertTrue(music.ENGINE_NAME_WORD.search(text), text)
        for text in ("October", "octopus", "Doctor", "protocol"):
            self.assertFalse(music.ENGINE_NAME_WORD.search(text), text)

    def test_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "a.txt").write_text(f"line\nthe {music.ENGINE_NAME} engine\n")
            (root / "b.png").write_bytes(b"\x89PNG\0" + music.ENGINE_NAME.encode())
            (root / f"{music.ENGINE_NAME.lower()}.md").write_text("")
            (root / "c.txt").write_text("in October\n")
            names = ["a.txt", "b.png", f"{music.ENGINE_NAME.lower()}.md", "c.txt"]
            with mock.patch.object(music, "repository_files", return_value=names):
                self.assertEqual(music.engine_name_hits(root), [("a.txt", 2), (f"{music.ENGINE_NAME.lower()}.md", 0)])


class AddressTest(unittest.TestCase):
    def found(self, text, reader="ts", exempt=frozenset()):
        return [what for _, what in music.foreign_addresses(text, music.literals("f", text, reader), exempt)]

    def test_urls_anywhere(self):
        self.assertEqual(self.found("// see https://example.org/a\nconst a = 1;\n"), ["https://example.org"])
        self.assertEqual(self.found("const u = 'wss://edge.example/apiws';\n"), ["wss://edge.example"])
        self.assertEqual(self.found('let u = URL(string: "https://\\(host)/x")\n', "swift"), ["https://"])
        self.assertEqual(self.found("x = 'ftp://a'\n", "starlark"), ["ftp://a"])

    def test_ip_addresses_anywhere(self):
        self.assertEqual(self.found("const a = '203.0.113.7';\n"), ["203.0.113.7"])
        self.assertEqual(self.found("// at 10.0.0.1\n"), ["10.0.0.1"])
        self.assertEqual(self.found("const a = '2001:db8::7';\n"), ["2001:db8::7"])
        self.assertEqual(self.found("const a = '::1';\n"), ["::1"])
        # Times, versions and ranges are no addresses.
        self.assertEqual(self.found("const t = '12:30:45', v = '1.2.3', r = 300.1.1.1;\n"), [])

    def test_host_names_in_literals(self):
        self.assertEqual(self.found("const h = 'i.ytimg.com';\n"), ["i.ytimg.com"])
        self.assertEqual(self.found("const h = `${a}.example.org`;\n"), ["example.org"])
        self.assertEqual(self.found('let h = "music.youtube.com"\n', "swift"), ["music.youtube.com"])
        self.assertEqual(self.found('let h = #"cdn.example.net"#\n', "swift"), ["cdn.example.net"])
        self.assertEqual(self.found("const h = 'mail to a@b.ru.';\n"), ["b.ru"])
        self.assertEqual(self.found("const h = 'LOCALHOST:8080';\n"), ["LOCALHOST"])
        # A host at the start of a string that ends like a URL's scheme.
        self.assertEqual(self.found("const h = 'cdn.example.com is://';\n"), ["cdn.example.com", "is://"])

    def test_member_paths(self):
        # A dotted name outside a literal is code; inside one, a name whose
        # last part is no top-level domain is not taken for a host.
        self.assertEqual(self.found("const id = track.id; this.audio.play();\n"), [])
        self.assertEqual(self.found("const f = 'cover.png', d = 'peermedia.sendaudio.loom';\n"), [])
        self.assertEqual(self.found('let a = self.view.frame.size\n', "swift"), [])

    def test_keys_of_the_table(self):
        text = "const k = 'Pluma.Music.Live';\n"
        self.assertEqual(self.found(text), ["Pluma.Music.Live"])
        self.assertEqual(self.found(text, exempt={"Pluma.Music.Live"}), [])

    def test_allowed_hosts(self):
        text = "// https://pluma.chat/music\nconst h = 'pluma.chat', a = 'https://other.example/x';\n"
        with mock.patch.object(music, "ALLOWED_HOSTS", frozenset({"pluma.chat"})):
            self.assertEqual(self.found(text), ["https://other.example"])


class ReaderTest(unittest.TestCase):
    def texts(self, text, reader):
        return [s for _, s in music.literals("f", text, reader)]

    def test_swift(self):
        text = ('// a "comment" with an apostrophe\'s\n'
                '/* nested /* "x" */ still */\n'
                'let a = "one \\(f("two")) three"\n'
                'let b = #"raw "quoted" \\#(c)"#\n'
                'let m = """\n  multi "line"\n  """\n'
                '#if DEBUG\n#endif\n')
        self.assertEqual(self.texts(text, "swift"),
                         ["two", "one   three", 'raw "quoted"  ', '\n  multi "line"\n  '])

    def test_ts(self):
        text = ("// it's a comment\n"
                "const a = 'x\\'y', b = \"q\";\n"
                "const t = `a ${f(`inner`)} b`;\n"
                "const r = /'[/]'/g, d = x / y / z;\n"
                "const v = <div class=\"c\">{a}</div>;\n")
        self.assertEqual(self.texts(text, "ts"), ["x\\'y", "q", "inner", "a   b", "'[/]'", "c"])
        text = "const v = (\n                    <A\n                      b='c'\n                    />\n);\n"
        self.assertEqual(self.texts(text, "ts"), ["c"])

    def test_scss(self):
        text = ("// it's\n/* \"open */\n@use \"../mixins\" as *;\n.a:after { content: ' '; }\n"
                ".b { background: url(//example.org/x.png) }\n.c { color: #fff; }\n")
        self.assertEqual(self.texts(text, "scss"), ["../mixins", " ", "//example.org/x.png"])
        with self.assertRaisesRegex(music.CatalogError, "not an address of Pluma"):
            music.check_file("a.scss", text, "scss")
        with self.assertRaisesRegex(music.CatalogError, "unterminated"):
            self.texts(".a { content: 'open }\n", "scss")

    def test_starlark(self):
        text = '# it\'s\nswift_library(\n    name = "PlumaMusicUI",\n    srcs = glob([\'Sources/**/*.swift\']),\n)\n'
        self.assertEqual(self.texts(text, "starlark"), ["PlumaMusicUI", "Sources/**/*.swift"])

    def test_unreadable(self):
        for text, reader in (('let a = "open\n', "swift"), ("const a = 'open\n", "ts"), ("/* open", "ts"),
                             ("const t = `a ${b`;\n", "ts"), ('x = "open\n', "starlark"),
                             ('let a = "\\(f(x)"\n', "swift")):
            with self.assertRaises(music.CatalogError, msg=text):
                music.literals("f", text, reader)


class CatalogTest(unittest.TestCase):
    READERS = {".ts": "ts", ".tsx": "ts"}

    def files(self, files, table=None):
        with tempfile.TemporaryDirectory() as d:
            return music.catalog_files("web", self.READERS, catalog(d, table, files))

    def test_files(self):
        self.assertEqual(self.files({"web/index.ts": "export {};\n", "web/a/b.tsx": "export const x = 1;\n"}),
                         [("a/b.tsx", "export const x = 1;\n"), ("index.ts", "export {};\n")])

    def test_refused(self):
        name = music.ENGINE_NAME
        for files, what in (({"web/a.scss": "a {}\n"}, "no reader"),
                            ({"web/.hidden.ts": ""}, "hidden"),
                            ({"web/a.ts": b"\xff\xfe"}, "not UTF-8"),
                            ({"web/a.ts": "// https://example.org\n"}, "not an address of Pluma"),
                            ({"web/a.ts": f"// {name}\n"}, "names the engine"),
                            ({"other/a.ts": ""}, "missing"),
                            ({"web/a/.keep": ""}, "hidden")):
            with self.assertRaisesRegex(music.CatalogError, what, msg=files):
                self.files(files)
        with self.assertRaisesRegex(music.CatalogError, "no files"):
            with tempfile.TemporaryDirectory() as d:
                (catalog(d) / "web").mkdir()
                music.catalog_files("web", self.READERS, pathlib.Path(d) / "music")

    def test_symbolic_link(self):
        with tempfile.TemporaryDirectory() as d:
            base = catalog(d, files={"web/a.ts": ""})
            os.symlink(base / "web/a.ts", base / "web/b.ts")
            with self.assertRaisesRegex(music.CatalogError, "symbolic link"):
                music.catalog_files("web", self.READERS, base)

    def test_keys_are_no_addresses(self):
        table = {"strings": [{"keys": dict(KEYS, webk="Pluma.Music.Live"), "text": {"en": "Live"}}]}
        self.assertEqual(self.files({"web/a.ts": "const k = 'Pluma.Music.Live';\n"}, table),
                         [("a.ts", "const k = 'Pluma.Music.Live';\n")])


class StringsTest(unittest.TestCase):
    def strings(self, entries, client="ios", bundled=("en",)):
        with tempfile.TemporaryDirectory() as d:
            return music.strings(client, bundled, catalog(d, {"strings": entries}))

    def test_strings(self):
        entries = [{"keys": KEYS, "text": {"en": "Music", "ru": "Музыка"}},
                   {"keys": {"android": "PlumaMusicSearch", "ios": "Pluma.Music.Search.Title",
                             "macos": "Pluma.Music.Search.Title", "tdesktop": "lng_pluma_music_search",
                             "webk": "Pluma.Music.Search"},
                    "text": {"en": "Search Music", "ru": "Поиск музыки"}}]
        self.assertEqual(self.strings(entries), [("Pluma.Music.Title", {"en": "Music"}),
                                                 ("Pluma.Music.Search.Title", {"en": "Search Music"})])
        self.assertEqual(self.strings(entries, "tdesktop", ("en", "ru")),
                         [("lng_pluma_music_title", {"en": "Music", "ru": "Музыка"}),
                          ("lng_pluma_music_search", {"en": "Search Music", "ru": "Поиск музыки"})])

    def test_refused(self):
        def entry(keys=None, **text):
            return {"keys": dict(KEYS, **(keys or {})), "text": text or {"en": "Music"}}

        cases = (
            ([{"keys": {"ios": "Pluma.Music.Title"}, "text": {"en": "Music"}}], "expected one of each"),
            ([entry({"ios": "Pluma.Title"})], "is not of the form"),
            ([entry({"tdesktop": "lng_music_title"})], "is not of the form"),
            ([entry({"android": "Music"})], "is not of the form"),
            ([entry({"ios": "Pluma.Music.title"})], "is not of the form"),
            ([entry(), entry()], "is there twice"),
            ([entry(ru="Музыка")], "no English"),
            ([entry(en="Music", RU="x")], "not a language code"),
            ([entry(en="")], "empty"),
            ([entry(en=" Music")], "one line"),
            ([entry(en="Music\nnow")], "one line"),
            ([entry(en="%d tracks")], "parameter"),
            ([entry(en="{count} tracks")], "parameter"),
            ([entry(en="Music in Telegram")], "names Telegram"),
            ([entry(en="Music", ru="Музыка в Телеграме")], "names Telegram"),
            ([entry(en=f"{music.ENGINE_NAME} music")], "names the engine"),
            ([entry(en="Open music.youtube.com")], "not an address"),
            ([{"keys": KEYS, "text": {"en": "Music"}, "id": 1}], "not {"),
        )
        for entries, what in cases:
            with self.assertRaisesRegex(music.CatalogError, what, msg=entries):
                self.strings(entries)
        with self.assertRaisesRegex(music.CatalogError, "no text in ru"):
            self.strings([entry()], "android", ("en", "ru"))
        with tempfile.TemporaryDirectory() as d:
            (catalog(d) / "strings.json").write_text('{"strings": {}}')
            with self.assertRaisesRegex(music.CatalogError, "not"):
                music.strings("ios", ("en",), pathlib.Path(d) / "music")


if __name__ == "__main__":
    unittest.main()
