#!/usr/bin/env python3
import base64
import binascii
import hashlib
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
import unittest.mock
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import ed25519  # noqa: E402
import patch  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Telegram's production and test server keys, as tdesktop carries them,
# with the fingerprints the server announces for them.
TELEGRAM_PROD = """-----BEGIN RSA PUBLIC KEY-----
MIIBCgKCAQEA6LszBcC1LGzyr992NzE0ieY+BSaOW622Aa9Bd4ZHLl+TuFQ4lo4g
5nKaMBwK/BIb9xUfg0Q29/2mgIR6Zr9krM7HjuIcCzFvDtr+L0GQjae9H0pRB2OO
62cECs5HKhT5DZ98K33vmWiLowc621dQuwKWSQKjWf50XYFw42h21P2KXUGyp2y/
+aEyZ+uVgLLQbRA1dEjSDZ2iGRy12Mk5gpYc397aYp438fsJoHIgJ2lgMv5h7WY9
t6N/byY9Nw9p21Og3AoXSL2q/2IJ1WRUhebgAdGVMlV1fkuOQoEzR7EdpqtQD9Cs
5+bfo3Nhmcyvk5ftB0WkJ9z6bNZ7yxrP8wIDAQAB
-----END RSA PUBLIC KEY-----"""

TELEGRAM_TEST = """-----BEGIN RSA PUBLIC KEY-----
MIIBCgKCAQEAyMEdY1aR+sCR3ZSJrtztKTKqigvO/vBfqACJLZtS7QMgCGXJ6XIR
yy7mx66W0/sOFa7/1mAZtEoIokDP3ShoqF4fVNb6XeqgQfaUHd8wJpDWHcR2OFwv
plUUI1PLTktZ9uW2WE23b+ixNwJjJGwBDJPQEQFBE+vfmH0JP503wr5INS1poWg/
j25sIWeYPHYeOrFp/eXaqhISP6G+q2IeTaWTXpwZj4LzXq5YOpk4bYEQ6mvRq7D1
aHWfYmlEGepfaYR8Q0YqvvhYtMte3ITnuSJs171+GDqpdKcSwHnd6FudwGO4pcCO
j4WcDuXc2CTHgH8gFTNhp/Y8/SpDOhvn9QIDAQAB
-----END RSA PUBLIC KEY-----"""

# A 2048-bit key of no server, for a server build.
OTHER_KEY = """-----BEGIN RSA PUBLIC KEY-----
MIIBCgKCAQEAmVCNU9+WBRzHykS1SspkijEuCZxIep2MXqf7c0d+6QcgEdMWTZjh
wBLkrfGiDtNvsVD5ij8JQZpFJvXohmKdh5UZb0mBLKOJFCpvSqSp0Ia3GJxkUG1t
BTvVvC34pf0wLoJQPULUs5bORnzubr+MEIn5maS2yXyI0blKrop9utO3ke7FSpAw
Q6c0Bs+LgoJq8vAhBsetZWVRImNPx8jgrnGts/oIvepCds6NQjPNEsEcraWHoVrM
pPrdMoxq2eXN5HmKAGwqJc68udQzrXH3tF0evqNMI2g2dUI/gjsD5F7q4/gJbAC8
b9dKEFwjKCugpszC92HAbuFIxS8VG/fNvQIDAQAB
-----END RSA PUBLIC KEY-----"""

# A 1024-bit key.
SHORT_KEY = """-----BEGIN RSA PUBLIC KEY-----
MIGJAoGBALq+uxafbIeJrZUD2Toafbh0znXSHjOEGmp0OYsbqh1WOL//KGwa8WcM
vJey5IOJDKqmyFBURdP6+0IuF3RgEvhPrCXTLFLSWgGTIZOUGkGO/NOVyzzKP9I4
cHpcIp/hW3HkD564M7f9BbGSkXItXbTwpiEWj0kXJ0b0I1OSFYxRAgMBAAE=
-----END RSA PUBLIC KEY-----"""

# Telegram's former key of its update packages, which may stay in
# _other/packer.cpp only.
UPDATE_KEY = """-----BEGIN RSA PUBLIC KEY-----
MIGJAoGBAMA4ViQrjkPZ9xj0lrer3r23JvxOnrtE8nI69XLGSr+sRERz9YnUptnU
BZpkIfKaRcl6XzNJiN28cVwO1Ui5JSa814UAiDHzWUqCaXUiUEQ6NmNTneiGx2sQ
+9PKKlb8mmr3BB9A45ZNwLT6G9AK3+qkZLHojeSA+m84/a6GP4svAgMBAAE=
-----END RSA PUBLIC KEY-----"""

# Telegram's root key of its update packages (update system v2).
TELEGRAM_UPDATE_ROOT = """-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEARgB8IFZWA08OzifsbPQ3SRdGbON2ecPVsMm1Qo7QNR0=
-----END PUBLIC KEY-----
"""

DEV_KEY = (ROOT / "config/dev/server_public.pem").read_text()

# Pluma's update root key and manifest, of throwaway keys: (root, manifest,
# signature) as bytes, and the same for a manifest made in the test.
ROOT_SEED, RELEASE_SEED = bytes(range(1, 33)), bytes(range(33, 65))


def update_manifest(**over):
    x = base64.urlsafe_b64encode(ed25519.public_key(RELEASE_SEED)).rstrip(b"=").decode()
    data = {"format": 1, "manifest_version": 1, "issued": 1762646400,
            "keys": [{"id": "pluma-1", "alg": "Ed25519", "x": x}],
            "channels": {"stable": [["pluma-1"]]}, "revoked": []}
    data.update(over)
    return json.dumps(data, separators=(",", ":")).encode()


def update_keys(manifest=None, seed=ROOT_SEED):
    manifest = manifest or update_manifest()
    return (ed25519.public_pem(ed25519.public_key(seed)).encode(), manifest, ed25519.sign(seed, manifest))


UPDATE_KEYS = update_keys()


def fingerprint(pem):
    return patch.key_fingerprint(*patch.parse_pkcs1_public_key(pem))


def cpp_literal(pem):
    """A key as tdesktop writes it in a string literal."""
    n, e = patch.parse_pkcs1_public_key(pem)
    return 'const char *k = "\\\n' + patch.cpp_key(patch.canonical_pem(n, e)) + '";\n'


class KeyTest(unittest.TestCase):
    def test_telegram_fingerprints(self):
        self.assertEqual(fingerprint(TELEGRAM_PROD), 0xD09D1D85DE64FD85)
        self.assertEqual(fingerprint(TELEGRAM_TEST), 0xB25898DF208D2603)
        self.assertEqual((fingerprint(TELEGRAM_PROD), fingerprint(TELEGRAM_TEST)), patch.TELEGRAM_FINGERPRINTS)

    def test_dev_key_fingerprint(self):
        # The fingerprint the server prints for the development key
        # (tools/genserverkey in the server repository).
        self.assertEqual(fingerprint(DEV_KEY), 14037083214707814241)

    def test_canonical_pem_round_trip(self):
        n, e = patch.parse_pkcs1_public_key(TELEGRAM_PROD)
        self.assertEqual("\n".join(patch.canonical_pem(n, e)), TELEGRAM_PROD)

    def test_rejects_other_formats(self):
        with self.assertRaises(patch.PatchError):
            patch.parse_pkcs1_public_key(TELEGRAM_PROD.replace("RSA PUBLIC KEY", "PUBLIC KEY"))
        with self.assertRaises(patch.PatchError):
            patch.parse_pkcs1_public_key(TELEGRAM_PROD.replace("5nKaMBwK", "5nKa*BwK"))

    def test_cpp_literal_holds_the_key(self):
        literal = cpp_literal(DEV_KEY)
        self.assertTrue(literal.startswith('const char *k = "\\\n-----BEGIN RSA PUBLIC KEY-----\\n\\\nMIIB'))
        self.assertTrue(literal.endswith('\\n\\\n-----END RSA PUBLIC KEY-----";\n'))
        n, e = patch.parse_pkcs1_public_key(DEV_KEY)
        self.assertEqual([k[:2] for k in patch.embedded_keys(literal)], [(n, e)])


# The edges of a build for the real server (task 109): a CDN's and a node's.
EDGE_URLS = ("wss://e7a1b.gcorecdn.com/apiws", "wss://ru.pluma.chat/apiws")


def config(**over):
    upstream = patch.load_env(ROOT / "upstream.env")
    app = patch.load_env(ROOT / "config/app.env")
    app.update(over.pop("app", {}))
    args = dict(server_ipv4="203.0.113.7", server_port="443", server_ipv6="", rsa_pem=OTHER_KEY,
                update_keys=UPDATE_KEYS, build=57, edge_ws_urls=",".join(EDGE_URLS))
    args.update(over)
    return patch.Config(upstream, app, **args)


class ConfigTest(unittest.TestCase):
    def test_repository_config(self):
        c = config(server_ipv6="2001:db8::1")
        self.assertEqual((c.app_name, c.app_id, c.api_id, c.layer), ("Pluma", "chat.pluma.desktop", 10003, 237))
        self.assertEqual(c.ipv6, "2001:0db8:0000:0000:0000:0000:0000:0001")
        self.assertEqual(c.aumid, "Pluma.PlumaDesktop")
        self.assertEqual(len({c.app_guid, c.instance_guid, c.toast_clsid}), 3)

    def test_dev_server(self):
        dev = patch.load_env(ROOT / "config/dev/server.env")
        c = config(server_ipv4=dev["PLUMA_SERVER_IPV4"], server_port=dev["PLUMA_SERVER_PORT"], rsa_pem=DEV_KEY)
        self.assertEqual((c.ipv4, c.port, c.fingerprint), ("127.0.0.1", 10443, 14037083214707814241))

    def test_data_folder(self):
        # A build for the real server keeps its data in the app's folder; a
        # development build in one of its own, so that neither reads the
        # other's (the server's address among it).
        self.assertEqual(config().data_name, "Pluma")
        dev = patch.load_env(ROOT / "config/dev/server.env")
        self.assertEqual(config(app={"PLUMA_DATA_NAME": dev["PLUMA_DATA_NAME"]}).data_name, "PlumaDev")
        for bad in ("pluma dev", "TelegramDev", "P"):
            with self.subTest(name=bad), self.assertRaises(patch.PatchError):
                config(app={"PLUMA_DATA_NAME": bad})

    def test_rejects(self):
        telegram_guid = "53F49750-6209-4FBF-9CA8-7A333C87D1ED"
        for over in (
            {"server_ipv4": "pluma.chat"},
            {"server_ipv4": "2001:db8::1"},
            {"server_ipv4": "149.154.167.50"},
            {"server_ipv6": "2001:67c:4e8:f002::a"},
            {"server_ipv6": "203.0.113.7"},
            {"server_port": "0"},
            {"server_port": "https"},
            {"rsa_pem": SHORT_KEY},
            {"rsa_pem": TELEGRAM_PROD},
            {"app": {"PLUMA_API_HASH": "C62739C93DC105640862BF4DCEA3BA1D"}},
            {"app": {"PLUMA_API_ID": "0"}},
            {"app": {"PLUMA_APP_NAME": "Pluma Desktop"}},
            {"app": {"PLUMA_APP_NAME": "TelegramPluma"}},
            {"app": {"PLUMA_APP_ID": "org.telegram.desktop"}},
            {"app": {"PLUMA_APP_ID": "Pluma"}},
            {"app": {"PLUMA_WINDOWS_APP_USER_MODEL_ID": "Telegram.TelegramDesktop"}},
            {"app": {"PLUMA_WINDOWS_APP_USER_MODEL_ID": "Pluma Desktop"}},
            {"app": {"PLUMA_WINDOWS_APP_GUID": telegram_guid}},
            {"app": {"PLUMA_INSTANCE_GUID": "87a94ab0-e370-4cde-98d3-acc110c5967d"}},
            {"app": {"PLUMA_TOAST_ACTIVATOR_CLSID": "not-a-guid"}},
            {"app": {"PLUMA_TOAST_ACTIVATOR_CLSID": "BB4EA67A-F90A-4B50-B202-49660CE32557"}},
            {"update_keys": (b"not a key",) + UPDATE_KEYS[1:]},
            {"update_keys": (TELEGRAM_UPDATE_ROOT.encode(),) + UPDATE_KEYS[1:]},
            {"update_keys": UPDATE_KEYS[:2] + (bytes(64),)},
            {"update_keys": update_keys(b"not json")},
            {"update_keys": update_keys(update_manifest(format=2))},
            {"update_keys": update_keys(update_manifest(channels={"beta": [["pluma-1"]]}))},
            {"update_keys": update_keys(update_manifest(channels={"stable": [["nobody"]]}))},
            {"update_keys": update_keys(update_manifest(channels={"stable": [["pluma-1"]], "beta": [["pluma-1"]]}))},
            {"update_keys": update_keys(update_manifest(revoked=["pluma-1"]))},
            {"update_keys": update_keys(update_manifest(keys=[{"id": "pluma-1", "alg": "ES256", "crv": "P-256",
                                                                "x": "A" * 43, "y": "A" * 43}]))},
            {"update_keys": update_keys(update_manifest(keys=[{"id": "pluma-1", "alg": "Ed25519",
                                                                "x": "C8sDZ7G_3-v5DPKBjqcU6hCNFJjC1z8ggFcCyoVLtC0"}]))},
            {"app": {"PLUMA_UPDATE_PREFIX": "http://pluma.chat/dl/desktop"}},
            {"app": {"PLUMA_UPDATE_PREFIX": "https://pluma.chat/dl/desktop/"}},
            {"app": {"PLUMA_UPDATE_PREFIX": "https://td.telegram.org"}},
            {"build": -1},
            {"build": 100000},
            {"dev_cdn_http": "pluma.chat"},
            {"dev_cdn_http": "http://127.0.0.1"},
            {"edge_ws_urls": "ws://e7a1b.gcorecdn.com/apiws"},
            {"edge_ws_urls": "https://e7a1b.gcorecdn.com/apiws"},
            {"edge_ws_urls": "wss://e7a1b.gcorecdn.com"},
            {"edge_ws_urls": "wss://e7a1b.gcorecdn.com/apiws?x=1"},
            {"edge_ws_urls": "wss://user@e7a1b.gcorecdn.com/apiws"},
            {"edge_ws_urls": "wss://E7A1B.gcorecdn.com/apiws"},
            {"edge_ws_urls": "wss://203.0.113.7/apiws"},
            {"edge_ws_urls": "wss://[2001:db8::1]/apiws"},
            {"edge_ws_urls": "wss://localhost/apiws"},
            {"edge_ws_urls": "wss://-x.example.com/apiws"},
            {"edge_ws_urls": "wss://edge.web.telegram.org/apiws"},
            {"edge_ws_urls": "wss://t.me/apiws"},
            {"edge_ws_urls": "wss://e7a1b.gcorecdn.com:0/apiws"},
            {"edge_ws_urls": "wss://e7a1b.gcorecdn.com:65536/apiws"},
            {"edge_ws_urls": "wss://a.example.com/apiws,,wss://b.example.com/apiws"},
            {"edge_ws_urls": "wss://a.example.com/apiws,wss://a.example.com/apiws"},
            {"edge_ws_urls": ",".join(f"wss://e{i}.example.com/apiws" for i in range(5))},
        ):
            with self.subTest(over=over), self.assertRaises(patch.PatchError):
                config(**over)


class EdgeConfigTest(unittest.TestCase):
    """PLUMA_EDGE_WS_URLS (task 109)."""

    def test_edges(self):
        self.assertEqual(config().edge_urls, EDGE_URLS)
        self.assertEqual(config(edge_ws_urls=" wss://a.example.com/apiws , wss://b.example.com:8443/x/y ").edge_urls,
                         ("wss://a.example.com/apiws", "wss://b.example.com:8443/x/y"))
        four = ",".join(f"wss://e{i}.example.com/apiws" for i in range(4))
        self.assertEqual(len(config(edge_ws_urls=four).edge_urls), 4)
        # None: the build has no edges.
        for empty in ("", "  "):
            self.assertEqual(config(edge_ws_urls=empty).edge_urls, ())

    def test_priorities(self):
        """The priorities of the header: the edges below upstream's 0 to 4
        of the direct addresses by default, above them while they go first,
        in the order of their list; changed numbers stop the check."""
        header = patch.EDGE_ROUTE_HEADER
        patch.check_edge_priorities(header)
        for old, new, message in (
                ("(first ? 5 : 0)", "(first ? 5 : 4)", "below the direct addresses by default"),
                ("(first ? 5 : 0)", "(first ? 4 : 0)", "above the direct addresses while they go first"),
                ("(edgesFirst ? 0 : kMaxEdges)", "(edgesFirst ? 1 : kMaxEdges)", "above the direct addresses"),
                ("kMaxEdges - 1 - index", "index", "where the patch reads them"),
                ("kMaxEdges = 4;", "kMaxEdges = 5;", "where the patch reads them")):
            with self.subTest(new=new):
                self.assertIn(old, header)
                with self.assertRaisesRegex(patch.PatchError, message):
                    patch.check_edge_priorities(header.replace(old, new))

    def test_path_priorities(self):
        """The bands of the paths while the probes choose (task 113): as
        wide as upstream's 0 to 4 of the direct addresses; narrower bands,
        or numbers elsewhere, stop the check."""
        header = patch.EDGE_ROUTE_HEADER
        patch.check_path_priorities(header)
        for old, new in (("(count - rank) * 5 + upstream", "(count - rank) * 4 + upstream"),
                         ("(count - rank) * 5 + upstream", "(count - rank) * 5 + upstream / 2"),
                         ("(count - rank) * 5 + upstream", "rank * 5 + upstream")):
            with self.subTest(new=new), self.assertRaisesRegex(patch.PatchError, "bands of the paths"):
                patch.check_path_priorities(header.replace(old, new))
        # The first of the order goes highest, every band above the one
        # after it whatever upstream's priority in it.
        bands = 5
        for count in range(1, 6):
            ranks = [[(count - rank) * bands + upstream for upstream in range(5)] for rank in range(count)]
            for higher, lower in zip(ranks, ranks[1:]):
                self.assertGreater(min(higher), max(lower))
            self.assertGreaterEqual(min(ranks[-1]), 0)

    def test_configure_passes_the_edges(self):
        """A build for the server takes EDGE_WS_URLS, which the workflow
        sets from the repository variable PLUMA_EDGE_WS_URLS wherever it
        patches; a development build PLUMA_EDGE_WS_URLS of its environment."""
        script = (ROOT / "ci/configure.sh").read_text()
        dev_case = script[script.index("dev)\n"):script.index("server)\n")]
        server_case = script[script.index("server)\n"):script.index("*)\n")]
        self.assertIn("\tedge_urls=${PLUMA_EDGE_WS_URLS:-}\n", dev_case)
        self.assertIn("\tedge_urls=${EDGE_WS_URLS:-}\n", server_case)
        self.assertEqual(script.count("edge_urls="), 2)
        self.assertIn('--edge-ws-urls "$edge_urls"\n', script)
        workflow = (ROOT / ".github/workflows/desktop.yml").read_text()
        servers = workflow.count("          SERVER_IPV4: ${{ vars.PLUMA_SERVER_IPV4 }}\n")
        self.assertEqual(servers, 4)
        self.assertEqual(workflow.count("          EDGE_WS_URLS: ${{ vars.PLUMA_EDGE_WS_URLS }}\n"), servers)
        self.assertEqual(workflow.count("EDGE_WS_URLS"), servers * 2)


class ScanTest(unittest.TestCase):
    def test_finds_telegram_addresses(self):
        text = ('{ 1, "149.154.175.50" , 443 }, { 2, "95.161.76.100", 443 }, '
                '{ 1, "2001:0b28:f23d:f001:0000:0000:0000:000a", 443 }, "2001:67c:4e8:f004::b"')
        self.assertEqual(patch.telegram_addresses(text),
                         ["149.154.175.50", "95.161.76.100", "2001:b28:f23d:f001::a", "2001:67c:4e8:f004::b"])

    def test_ignores_other_numbers(self):
        text = 'AppVersionStr = "7.0.9"; "127.0.0.1"; 1.149.154.175; "2001:db8::1"; 12:30:45; "8.8.8.8"'
        self.assertEqual(patch.telegram_addresses(text), [])

    def test_keys_in_cpp_literals(self):
        found = patch.embedded_keys(cpp_literal(TELEGRAM_TEST))
        self.assertEqual([k[:2] for k in found], [patch.parse_pkcs1_public_key(TELEGRAM_TEST)])
        self.assertEqual(found[0][2], patch.TELEGRAM_KEY_LINES[1])

    def test_ignores_code_around_the_markers(self):
        # mtproto_rsa_public_key.cpp tells the formats apart.
        source = 'if (array.indexOf("BEGIN RSA PUBLIC KEY") >= 0) {\n// "-----BEGIN RSA PUBLIC KEY----- ..." format\n'
        self.assertEqual(patch.embedded_keys(source), [])

    def test_constructions(self):
        for text in ("_loader = std::make_unique<SpecialConfigRequest>([=] {",
                     "x = std::make_unique<details::DomainResolver>(f);",
                     "auto r = new MTP::details::DomainResolver(f);",
                     "SpecialConfigRequest request(callback, false, domain);",
                     "DomainResolver{f}"):
            with self.subTest(text=text):
                self.assertIsNotNone(patch.CONSTRUCTION.search(text))
        for text in ("std::unique_ptr<SpecialConfigRequest> _specialLoader;", "class DomainResolver;",
                     "// (MTP::details::DomainResolver).", "#include \"mtproto/special_config_request.h\""):
            with self.subTest(text=text):
                self.assertIsNone(patch.CONSTRUCTION.search(text))


class TreeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.dir.name)
        for rel in (patch.VERSION_H, patch.CMAKE_APP):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        (root / "a.txt").write_bytes(b"one two two\nvoid f() {\n\tbody;\n}\n")
        (root / "b.txt").write_bytes(b"one\r\ntwo\r\n")
        self.tree = patch.Tree(root)

    def tearDown(self):
        self.dir.cleanup()

    def test_replace_counts(self):
        with self.assertRaises(patch.PatchError):
            self.tree.replace("a.txt", "two", "2")
        with self.assertRaises(patch.PatchError):
            self.tree.replace("a.txt", "three", "3")
        self.tree.replace("a.txt", "two", "2", count=2)
        self.assertTrue(self.tree.read("a.txt").startswith("one 2 2\n"))

    def test_replace_body(self):
        with self.assertRaises(patch.PatchError):
            self.tree.replace_body("a.txt", "void f() {\n", "\n}\n", "\tother;", must_contain=("missing",))
        self.tree.replace_body("a.txt", "void f() {\n", "\n}\n", "\tother;", must_contain=("body;",))
        self.assertEqual(self.tree.read("a.txt"), "one two two\nvoid f() {\n\tother;\n}\n")

    def test_replace_block(self):
        with self.assertRaises(patch.PatchError):
            self.tree.replace_block("a.txt", "void g() {", "\n}\n", "")
        self.tree.replace_block("a.txt", "void f() {", "\n}\n", "int x;\n", must_contain=("body;",))
        self.assertEqual(self.tree.read("a.txt"), "one two two\nint x;\n")

    def test_keeps_line_endings(self):
        self.tree.replace("b.txt", "two", "2")
        self.assertEqual((self.tree.root / "b.txt").read_bytes(), b"one\r\n2\r\n")
        with self.assertRaises(patch.PatchError):
            self.tree.lf_only("b.txt")
        self.tree.lf_only("a.txt")

    def test_not_a_checkout(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(patch.PatchError):
            patch.Tree(d)


class BrandTest(unittest.TestCase):
    def test_tree_is_the_assets(self):
        tree = patch.BRAND / "tree"
        files = sorted(p.relative_to(tree).as_posix() for p in tree.rglob("*") if p.is_file())
        self.assertEqual(files, sorted(path for path, _ in patch.ASSETS))
        self.assertEqual(len(set(path for path, _ in patch.ASSETS)), len(patch.ASSETS))

    def test_strings_table(self):
        strings = patch.load_strings()
        self.assertEqual(strings["lng_intro_qr_title"], 1)
        self.assertNotIn("lng_about_text1_api", strings)

    def test_palette_tables(self):
        day = patch.load_table(patch.BRAND / "palette-day.txt")
        night = patch.load_table(patch.BRAND / "palette-night.txt")
        self.assertIn(("windowBgActive", "#40a7e3", "#5b7a5e"), day)
        self.assertIn(("windowBg", "#17212b", "#131513"), night)
        # People's colours are IDENTITY_COLORS's, the same in every theme.
        people = {key for key, _, _, _ in patch.IDENTITY_COLORS}
        self.assertEqual([key for key, _, _ in day + night if key in people], [])

    def test_identity_tables(self):
        # Every theme names Telegram's values of the keys that differ by theme.
        own = {key for key, telegram, _, _ in patch.IDENTITY_COLORS if telegram is None}
        for theme, (_, names) in patch.IDENTITY_THEMES.items():
            with self.subTest(theme=theme):
                self.assertEqual(set(names), own)
        self.assertEqual(set(patch.IDENTITY_THEMES), {patch.PALETTE, patch.NIGHT_THEME, *patch.TELEGRAM_THEMES})
        for key, telegram, on_light, on_dark in patch.IDENTITY_COLORS:
            with self.subTest(key=key):
                self.assertTrue(telegram is None or patch.is_blue(telegram))
                self.assertFalse(any(patch.is_blue(color) for color in (on_light, on_dark) if color))
        # The export's avatars: the middle of the sage and the teal gradients.
        self.assertEqual(patch.middle("#000000", "#ffffff"), "#808080")
        self.assertEqual((patch.export_userpic(4), patch.export_userpic(7)), ("#6d8d70", "#44b4ae"))

    def test_identity(self):
        light = ("historyPeer4NameFg: windowActiveTextFg; // blue\nhistoryPeer4UserpicBg: #5caffa;\n"
                 "historyPeer4UserpicBg2: #408acf | historyPeer4UserpicBg;\nhistoryPeer7NameFg: #2996ad;\n"
                 "historyPeer7UserpicBg: #5bcbe3;\nhistoryPeer7UserpicBg2: #359ad4 | historyPeer7UserpicBg;\n")
        self.assertEqual(patch.identity(light, patch.PALETTE),
                         "historyPeer4NameFg: #4f6e52; // blue\nhistoryPeer4UserpicBg: #7fa082;\n"
                         "historyPeer4UserpicBg2: #5b7a5e | historyPeer4UserpicBg;\nhistoryPeer7NameFg: #1f8a80;\n"
                         "historyPeer7UserpicBg: #5bcbc4;\nhistoryPeer7UserpicBg2: #2c9c98 | historyPeer7UserpicBg;\n")
        # A dark theme has a cyan name of its own.
        dark = light.replace("windowActiveTextFg", "#65bdf3").replace("#2996ad", "#62d4e3")
        self.assertEqual(patch.palette_values(patch.identity(dark, patch.NIGHT_THEME)),
                         {"historyPeer4NameFg": "#9dbb9f", "historyPeer4UserpicBg": "#7fa082",
                          "historyPeer4UserpicBg2": "#5b7a5e | historyPeer4UserpicBg",
                          "historyPeer7NameFg": "#53ccc6", "historyPeer7UserpicBg": "#5bcbc4",
                          "historyPeer7UserpicBg2": "#2c9c98 | historyPeer7UserpicBg"})
        # Another colour, a key twice or none, a changed name kept: the patch
        # stops.
        for theme, text in ((patch.PALETTE, light.replace("#5caffa", "#5caffb")),
                            (patch.PALETTE, light + "historyPeer4UserpicBg: #5caffa;\n"),
                            (patch.PALETTE, light.replace("historyPeer7NameFg:", "historyPeer7NameFgOld:")),
                            (patch.NIGHT_THEME, dark.replace("#62d4e3", "#62d4e4"))):
            with self.subTest(text=text), self.assertRaises(patch.PatchError):
                patch.identity(text, theme)

    def test_with_colors(self):
        theme = patch.theme_zip(((patch.THEME_COLORS, b"a: #111111;\n"), ("background.jpg", b"\xff\xd8jpeg")))
        out = patch.with_colors(theme, "a: #222222;\n")
        self.assertEqual(out, patch.with_colors(theme, "a: #222222;\n"))
        self.assertEqual(patch.zipped_colors(out, "t"), "a: #222222;\n")
        with zipfile.ZipFile(io.BytesIO(out)) as z:
            self.assertEqual(z.namelist(), [patch.THEME_COLORS, "background.jpg"])
            self.assertEqual(z.read("background.jpg"), b"\xff\xd8jpeg")
        for data in (patch.theme_zip((("background.png", b""),)), b"colors"):
            with self.subTest(data=data[:8]), self.assertRaises(patch.PatchError):
                patch.zipped_colors(data, "t")

    def test_verified_badge_table(self):
        # The rosette is the accent of each palette and the check the colour
        # of text on it; neither is a blue.
        day = dict((key, new) for key, _, new in patch.load_table(patch.BRAND / "palette-day.txt"))
        night = dict((key, new) for key, _, new in patch.load_table(patch.BRAND / "palette-night.txt"))
        self.assertEqual(patch.VERIFIED_BADGE["dialogsVerifiedIconBg"], (day["windowBgActive"], night["windowBgActive"]))
        self.assertEqual(patch.VERIFIED_BADGE["profileVerifiedCheckBg"], (day["windowBgActive"], night["windowBgActive"]))
        self.assertEqual(patch.VERIFIED_BADGE["profileVerifiedCheckFg"], ("#ffffff", night["profileVerifiedCheckFg"]))
        self.assertEqual(patch.VERIFIED_BADGE["dialogsVerifiedIconFgActive"],
                         (day["dialogsBgActive"], night["dialogsBgActive"]))
        for key, colors in patch.VERIFIED_BADGE.items():
            with self.subTest(key=key):
                self.assertEqual(len(colors), 2)
                self.assertFalse(any(patch.is_blue(color) for color in colors))

    def test_verified_badge(self):
        day = "".join(f"{key}: {light};\n" for key, (light, _) in patch.VERIFIED_BADGE.items())
        night = {key: dark for key, (_, dark) in patch.VERIFIED_BADGE.items()}
        style = ('dialogsVerifiedIcon: icon {\n\t{ "dialogs/dialogs_verified_star", dialogsVerifiedIconBg },\n'
                 '\t{ "dialogs/dialogs_verified_check", dialogsVerifiedIconFg },\n}\n'
                 'infoVerifiedStar: icon {{ "profile_verified_star", profileVerifiedCheckBg }};\n')
        cover = 'verified: icon {{ "profile_verified_star", groupCallMembersFg }};\n'
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)

            def write(rel, text):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text, encoding="utf-8")
            for rel in (patch.VERSION_H, patch.CMAKE_APP):
                write(rel, "")
            write(patch.SOURCES + "/dialogs/dialogs.style", style)
            write(patch.VERIFIED_ON_COVER[1], cover)
            tree = patch.Tree(root)
            values = patch.palette_values(day)
            patch.verify_verified_badge(tree, values, {**values, **night})
            # A reference resolves to the colour it names.
            referred = {**values, "windowBgActive": "#5b7a5e", "dialogsVerifiedIconBg": "windowBgActive"}
            patch.verify_verified_badge(tree, referred, {**referred, **night})
            # Another colour in either theme, a key gone, another key in a
            # style, the cover's colour elsewhere, no icon at all: verify()
            # stops.
            for light, dark, rel, text in (
                    ({**values, "profileVerifiedCheckBg": "#8a5cf5"}, None, None, None),
                    (values, {"dialogsVerifiedIconFg": "#ffffff"}, None, None),
                    ({k: v for k, v in values.items() if k != "dialogsVerifiedIconFgActive"}, None, None, None),
                    (values, None, patch.SOURCES + "/dialogs/dialogs.style",
                     style.replace("dialogsVerifiedIconBg }", "activeButtonBg }")),
                    (values, None, patch.SOURCES + "/info/info.style", cover),
                    (values, None, patch.SOURCES + "/dialogs/dialogs.style", "")):
                with self.subTest(rel=rel, text=text):
                    if rel:
                        write(rel, text)
                    if rel == patch.SOURCES + "/dialogs/dialogs.style" and not text:
                        (root / patch.VERIFIED_ON_COVER[1]).unlink()
                    with self.assertRaises(patch.PatchError):
                        patch.verify_verified_badge(tree, light, {**light, **night, **(dark or {})})
                    write(patch.SOURCES + "/dialogs/dialogs.style", style)
                    write(patch.VERIFIED_ON_COVER[1], cover)
                    (root / patch.SOURCES / "info/info.style").unlink(missing_ok=True)

    def test_name_telegram(self):
        self.assertEqual(patch.name_telegram("Telegram Desktop and Telegram's cloud", "Pluma"),
                         ("Pluma and Pluma's cloud", 2))
        self.assertEqual(patch.name_telegram("See https://telegram.org/faq and t.me/TelegramTips on Telegram.", "Pluma"),
                         ("See https://telegram.org/faq and t.me/TelegramTips on Pluma.", 1))
        self.assertEqual(patch.name_telegram("{telegram}", "Pluma"), ("{telegram}", 0))

    def test_lang_entries(self):
        text = '/*\nTelegram\n*/\n"lng_a" = "Open Telegram";\n"lng_b" =  "x \\"Telegram\\"";\n'
        self.assertEqual(patch.lang_counts(text), {"lng_a": 1, "lng_b": 1})
        with self.assertRaises(patch.PatchError):
            patch.lang_counts(text + '"lng_c" = "multi\nline";\n')

    def test_recolor(self):
        text = "a: #111111; // one\nb: a;\nc: #222222 | a;\n"
        self.assertEqual(patch.recolor(text, [("a", "#111111", "#333333"), ("c", "#222222 | a", "#444444"),
                                              ("d", "-", "#555555")], "t"),
                         "a: #333333; // one\nb: a;\nc: #444444;\nd: #555555; // pluma\n")
        for rows in ([("a", "#111112", "#333333")], [("b", "c", "#333333")], [("a", "-", "#333333")]):
            with self.subTest(rows=rows), self.assertRaises(patch.PatchError):
                patch.recolor(text, rows, "t")

    def test_load_table_errors(self):
        with tempfile.TemporaryDirectory() as d:
            for line in ("a #111 -> #222", "a: #111 #222", "a: #111 -> #222\na: #333 -> #444"):
                with self.subTest(line=line), self.assertRaises(patch.PatchError):
                    path = pathlib.Path(d) / "t.txt"
                    path.write_text(line + "\n")
                    patch.load_table(path)

    def test_is_blue(self):
        for color in ("#40a7e3", "#5288c1", "#2b5278", "#6ab3f3cc", "#3390ec"):
            with self.subTest(color=color):
                self.assertTrue(patch.is_blue(color))
        for color in ("#5b7a5e", "#9dbb9f", "#131513", "#17212b", "#997be1", "#ffffff", "windowBg"):
            with self.subTest(color=color):
                self.assertFalse(patch.is_blue(color))

    def test_resolve(self):
        values = patch.palette_values("a: #111111;\nb: a;\nc: #222222 | b;\nd: c; // x\n")
        self.assertEqual([patch.resolve(values, k) for k in "abcd"], ["#111111", "#111111", "#222222", "#222222"])

    def test_night_theme_is_stable(self):
        a = patch.night_theme("windowBg: #131513;\n")
        self.assertEqual(a, patch.night_theme("windowBg: #131513;\n"))
        self.assertEqual(patch.night_colors(a), "windowBg: #131513;\n")
        with zipfile.ZipFile(io.BytesIO(a)) as z:
            self.assertEqual(z.read(patch.NIGHT_BACKGROUND)[:8], b"\x89PNG\r\n\x1a\n")

    def test_link_literals(self):
        text = ('// t.me/x\nauto a = u"https://t.me/x"_q; auto b = u"^(www\\.)?(t\\.me)$"_q;\n'
                r'auto c = R"((?:t\.me|pluma\.chat)\/)"; auto d = "part.messages"; auto e = "at.me"; /* t.me */' '\n'
                'auto f = u"pluma.chat/+"_q; auto g = "web.pluma.chat"; auto h = "pluma.chatroom";\n')
        self.assertEqual(patch.link_literals(text, patch.LINK_TME), 3)
        self.assertEqual(patch.link_literals(text, patch.LINK_PLUMA), 3)

    def test_code_telegram(self):
        text = ('// Telegram\n#include "telegram.h"\nauto a = u"Telegram Desktop"_q; auto b = "TelegramWebviewProxy";\n'
                'auto c = "https://desktop.telegram.org"; auto d = \'"\'; auto e = R"(Telegram)";\n')
        self.assertEqual(patch.code_telegram(text), 2)

    def test_base_rows(self):
        colors = "windowBgActive: #40a7e3;\nmsgOutBg: #effdde; // out\nmsgFileThumbLinkInFg: #4aabf5;\n"
        table = "windowBgActive: #40a7e3 -> #5b7a5e\nmsgOutBg: #e0ffd0 -> #e3eae2\nbotKbBg: #ffffff -> #f1f2f0\n" \
                "historyPeerSavedMessagesBg: - -> #6f8f72\n"
        with tempfile.TemporaryDirectory() as d:
            brand = pathlib.Path(d)
            (brand / "table.txt").write_text(table)
            bases = {"base": ("table.txt", (("msgFileThumbLinkInFg", "#4aabf5", "lightButtonFg"),))}
            with unittest.mock.patch.object(patch, "BRAND", brand), \
                    unittest.mock.patch.object(patch, "BASE_TABLES", bases):
                rows = patch.base_rows(colors, "base")
                # The base's own value, whatever the table's; a key the base
                # does not set stays to Classic; a new key is added.
                self.assertEqual(rows, [("windowBgActive", "#40a7e3", "#5b7a5e"), ("msgOutBg", "#effdde", "#e3eae2"),
                                        ("historyPeerSavedMessagesBg", "-", "#6f8f72"),
                                        ("msgFileThumbLinkInFg", "#4aabf5", "lightButtonFg")])
                self.assertEqual(patch.recolor(colors, rows, "base"),
                                 "windowBgActive: #5b7a5e;\nmsgOutBg: #e3eae2; // out\n"
                                 "msgFileThumbLinkInFg: lightButtonFg;\nhistoryPeerSavedMessagesBg: #6f8f72; // pluma\n")
                with self.assertRaisesRegex(patch.PatchError, "base: msgFileThumbLinkInFg is #4aabf6, not #4aabf5"):
                    patch.base_rows(colors.replace("#4aabf5", "#4aabf6"), "base")


# --- the patch on the pinned upstream ------------------------------------------

S = patch.SOURCES
DC, INSTANCE, LOADER, LINUX, WIN_APP_ID = patch.DC_OPTIONS, patch.INSTANCE, patch.CONFIG_LOADER, patch.LINUX, patch.WIN_APP_ID
BIRTHDAY = patch.BIRTHDAY_CONTACTS

# Damage to each place the patch edits or checks, as (file, text in the
# pinned upstream, replacement): every one must stop the patch with an error
# that names the file.
DAMAGE = (
    (patch.API_TL, "// LAYER 237\n", "// LAYER 238\n"),
    (patch.VERSION_H, 'AppVersionStr = "7.5.2";', 'AppVersionStr = "7.5.3";'),
    (patch.QT_VERSION_PY, "os.environ['QT'] = '6.12.1'", "os.environ['QT'] = '6.12.2'"),
    (patch.BUILDING_WIN, "**10.0.26100.0** SDK version", "**10.0.26200.0** SDK version"),
    (patch.BUILDING_WIN, "-vcvars_ver=14.44", "-vcvars_ver=14.50"),
    (patch.LINUX_WORKFLOW, "/download/v4.13.6/ccache-4.13.6-", "/download/v4.14.0/ccache-4.14.0-"),
    (patch.DOCKER_ENV + "/build.sh", 'cmake --build ../out --config "${CONFIG:-Release}" ${KEEP_GOING:+-- -k 0}', "cmake --build ../out --config Release"),
    (patch.DOCKER_ENV + "/build.sh", './configure.sh "$@"', './configure.sh'),
    (patch.DOCKER_ENV + "/gen_dockerfile.py", 'LTO=checkEnv("LTO", True),', 'LTO=checkEnv("ENABLE_LTO", True),'),
    (patch.PREPARE, "        elif arg == 'silent':\n", "        elif arg == 'quiet':\n"),
    # Back to packages MSYS2 has removed.
    (patch.PREPARE, "        mingw-w64-ucrt-x86_64-gperf ^\n", "        mingw-w64-x86_64-gperf ^\n"),
    (patch.PREPARE, '    if not "%SKIP_DUMPSYMS%"=="1" msbuild', '    if not "%SKIP_DUMP%"=="1" msbuild'),
    (patch.HELPER_CMAKE, "com.tdesktop.Telegram.WidgetHelper", "com.tdesktop.Telegram.Widgets"),
    (patch.HELPER_CMAKE, "if (NOT DESKTOP_APP_SPECIAL_TARGET)", "if (DESKTOP_APP_USE_PACKAGED)"),
    (patch.HELPER_ENTITLEMENTS, "hardened-heap", "hardened-heaps"),
    (patch.HELP_LOGOUT[0], "\t\t\tst::logoutIconContactSupport,\n", "\t\t\tst::logoutIconSupport,\n"),
    # The macOS release variants: a Qt stage with another scope in between
    # (as a later upstream has), a tg_owt that joins its Debug builds otherwise.
    (patch.PREPARE, "    CONFIGURATIONS=-debug-and-release\nmac_asserts:\n",
     "    CONFIGURATIONS=-debug-and-release\nmac_qt:\n    QT_EXTRA=1\nmac_asserts:\n"),
    (patch.PREPARE, "    lipo -create Debug.arm64/libtg_owt.a Debug.x86_64/libtg_owt.a -output Debug/libtg_owt.a\n",
     "    lipo -create Debug.*/libtg_owt.a -output Debug/libtg_owt.a\n"),
    (patch.PREPARE, "stage('python', \"\"\"\n",
     "stage('python', \"\"\"\nwin:\n    pacman -S --noconfirm mingw-w64-x86_64-cmake\n"),
    (patch.CMAKE_VARIABLES, "option(DESKTOP_APP_DISABLE_AUTOUPDATE ", "option(DESKTOP_APP_NO_AUTOUPDATE "),
    (DC, '{ 5, "149.154.171.5"  , 443 },', '{ 5, "149.154.171.6"  , 443 },'),
    (DC, "MIIBCgKCAQEA6LszBcC1LGzyr992NzE0ieY+BSaOW622Aa9Bd4ZHLl+TuFQ4lo4g", "MIIBCgKCAQEA6LszBcC1LGzyr992NzE0ieY+BSaOW622Aa9Bd4ZHLl+TuFQ4lo4h"),
    (DC, "\t\t: gsl::make_span(kPublicRSAKeys);\n", "\t\t: gsl::make_span(kProductionPublicRSAKeys);\n"),
    (DC, "void DcOptions::constructFromBuiltIn() {\n", "void DcOptions::constructFromBuiltIn(bool test) {\n"),
    (patch.INSTANCE_H, "kDefaultMainDc = 2;", "kDefaultMainDc = 4;"),
    (LOADER, "void ConfigLoader::createSpecialLoader() {\n", "void ConfigLoader::createSpecialLoader(bool force) {\n"),
    (INSTANCE, "void Instance::Private::syncHttpUnixtime() {\n", "void Instance::Private::syncHttpUnixtime(bool force) {\n"),
    (INSTANCE, "\t\t_domainResolver = std::make_unique<DomainResolver>([=](\n", "\t\t_domainResolver.reset(new DomainResolver([=](\n"),
    (patch.SPECIAL_CONFIG, 'constexpr auto kPublicKey = "', 'constexpr auto kSpecialConfigKey = "'),
    (patch.PROXY_DATA, "return (type == Type::Socks5 || type == Type::Mtproto)", "return (type == Type::Mtproto)"),
    # Updates: the keys, the file names of the feed, the universal package
    # for armac, the version compared, the empty MTProto checker, the wait
    # between checks.
    (patch.UPDATE_ROOT, "MCowBQYDK2VwAyEARgB8IFZWA08OzifsbPQ3SRdGbON2ecPVsMm1Qo7QNR0=", "MCowBQYDK2VwAyEARgB8IFZWA08OzifsbPQ3SRdGbON2ecPVsMm1Qo7QNR1="),
    (patch.UPDATE_MANIFEST, '"manifest_version":2', '"manifest_version":3'),
    (patch.UPDATE_CHECKER, "\t\t\tstd::make_unique<MtpChecker>(\n", "\t\t\tstd::make_unique<MtpUpdateChecker>(\n"),
    (patch.UPDATE_CHECKER, '"^td-update-(win|mac|linux)-(x86|x64|arm)-\\\\d+"', '"^td-update-(win|mac|linux|freebsd)-(x86|x64|arm)-\\\\d+"'),
    (patch.UPDATE_CHECKER, "\t\t: uint64(AppVersion);\n", "\t\t: uint64(CurrentBuild);\n"),
    (patch.UPDATE_CHECKER, "\t\t} else if (versionNum <= AppVersion) {\n", "\t\t} else if (versionNum < AppVersion) {\n"),
    (patch.UPDATE_CHANNEL, "\t\tquint32(AppVersion),\n", "\t\tquint32(AppVersion + 1),\n"),
    (patch.UPDATE_UNPACK, "\t\t|| sourceSize != compressedSize\n", ""),
    (patch.UPDATE_VERIFY, '\t} else if (key == "armac") {\n\t\treturn Target{ Os::Mac, Arch::Arm };\n', '\t} else if (key == "armac") {\n\t\treturn Target{ Os::Mac, Arch::X86 };\n'),
    (patch.CONFIG_H, "\tUpdateDelayConstPart = 8 * 3600,", "\tUpdateDelayConstPart = 12 * 3600,"),
    (patch.CMAKE_OPTIONS, "    target_compile_definitions(Telegram PRIVATE TDESKTOP_DISABLE_AUTOUPDATE)\n",
     "    target_compile_definitions(Telegram PRIVATE TDESKTOP_DISABLE_AUTOUPDATE=1)\n"),
    (patch.APPLICATION, "\t\tInvokeQueued(this, [] { RegisterUrlScheme(); });\n", "\t\tInvokeQueued(this, [] { RegisterUrlSchemes(); });\n"),
    (patch.APPLICATION, '\t\t.protocol = u"tg"_q,\n', '\t\t.protocol = u"telegram"_q,\n'),
    (patch.PLIST, "\t\t\t\t<string>tonsite</string>\n", ""),
    (patch.PLIST, "\t\t\t\t<string>ton</string>\n", ""),
    (patch.VERSION_H, '"Telegram Desktop"_cs', '"Telegram"_cs'),
    (patch.CONFIG_H, "87A94AB0-E370-4cde-98D3-ACC110C5967D", "87A94AB0-E370-4CDE-98D3-ACC110C5967D"),
    (patch.LAUNCHER, 'setApplicationName(u"TelegramDesktop"_q)', 'setApplicationName(u"Telegram"_q)'),
    (LINUX, '\t\treturn u"org.telegram.desktop"_q;\n', '\t\treturn u"org.telegram.Desktop"_q;\n'),
    (LINUX, 'u"/.TelegramDesktop/"_q', 'u"/.telegram-desktop/"_q'),
    (patch.DESKTOP_FILE, "Name=Telegram\n", "Name=Telegram Desktop\n"),
    (patch.DESKTOP_FILE, "MimeType=x-scheme-handler/tg;x-scheme-handler/tonsite;x-scheme-handler/ton;\n", "MimeType=x-scheme-handler/tg;\n"),
    (WIN_APP_ID, 'L"Telegram.TelegramDesktop";', 'L"Telegram.Desktop";'),
    (WIN_APP_ID, '\tQString path = systemShortcutPath() + u"Telegram.lnk"_q;\n', '\tQString path = systemShortcutPath() + u"Telegram Desktop.lnk"_q;\n'),
    (patch.WIN_TOAST, '("F11932D3-6110-4BBC-9B02-B2EC07A1BD19")', '("F11932D3-6110-4BBC-9B02-B2EC07A1BD20")'),
    (patch.WIN_SPECIFIC, '+ "\\\\Telegram.lnk";\n\t\t}\n\t\tif (SUCCEEDED(commonDesktopRes))', '+ "\\\\Telegram Desktop.lnk";\n\t\t}\n\t\tif (SUCCEEDED(commonDesktopRes))'),
    (patch.WIN_RC, 'VALUE "FileDescription", "Telegram Desktop"', 'VALUE "FileDescription", "Telegram"'),
    (patch.CMAKE_APP, 'set(bundle_identifier "com.tdesktop.Telegram")', 'set(bundle_identifier "com.tdesktop.TelegramDesktop")'),
    # The brand: the strings that name Telegram, what stays, the code.
    (patch.LANG, '"lng_menu_contacts" = "Contacts";', '"lng_menu_contacts" = "Telegram Contacts";'),
    (patch.LANG, '"lng_open_from_tray" = "Open Telegram";', '"lng_open_from_tray" = "Open Telegram Desktop or Telegram";'),
    (patch.LANG, '"lng_about_text1_api" = "Telegram API";', '"lng_about_text1_api" = "the Telegram API";'),
    (S + "/intro/intro_start.cpp", 'u"Telegram Desktop"_q', 'u"Telegram"_q'),
    (patch.EXPORT_HTML, '" joined Telegram";', '" has joined Telegram";'),
    (S + "/window/main_window.cpp", "namespace {\n", 'namespace {\nconst auto kTitle = "Telegram";\n'),
    # plm:// links.
    (patch.INTRO_QR, '"tg://login?token="', '"https://t.me/login?token="'),
    (S + "/core/sandbox.cpp", "namespace {\n", 'namespace {\nconst auto kLink = "tg://resolve";\n'),
    (patch.TEXT_ENTITY, 'addOne(QString::fromLatin1("tg")); // local urls', 'addOne(QString::fromLatin1("tg")); // local'),
    (patch.QTHELP_URL, '|| equals(qstr("tg"))', '|| equals(qstr("tg")) || equals(qstr("tg2"))'),
    # pluma.chat links: the hosts recognised, the links built, a new t.me
    # link or one gone, and an upstream that takes .chat as a domain itself.
    (patch.LOCAL_URL_HANDLERS, r'u"^(https?://)?(www\\.)?(telegram\\.(me|dog)|t\\.me)/(.+)$"_q',
     r'u"^(https?://)?(www\\.)?(telegram\\.(me|dog)|t\\.me)/(.*)$"_q'),
    (patch.CLICK_HANDLER_TYPES, r'"(^|\\.)(telegram\\.(me|dog)|t\\.me)$",', r'"(^|\\.)(telegram\\.(me|dog|org)|t\\.me)$",'),
    (patch.CLICK_HANDLER_TYPES, '\t\tu"fragment.com"_q,\n', '\t\tu"tdesktop.com"_q,\n'),
    (patch.CLICK_HANDLER_TYPES, '\t\tu"whitelisted_domains"_q,\n', '\t\tu"allowed_domains"_q,\n'),
    (patch.CLICK_HANDLER_TYPES, '\t\t|| !HostInDomains(url.host(), WhitelistedDomains(my))\n',
     '\t\t|| !HostInDomains(url.host().toLower(), WhitelistedDomains(my))\n'),
    (patch.CLICK_HANDLER_TYPES, '[[nodiscard]] bool HostInAnyWhitelist(const QString &host) {\n',
     '[[nodiscard]] bool HostInAnyList(const QString &host) {\n'),
    # A check of the whitelist that the patch does not know.
    (patch.CLICK_HANDLER_TYPES, 'bool UrlRequiresConfirmation(\n',
     'bool UrlOnList(const QString &host) {\n\treturn HostInDomains(host, DefaultWhitelistedDomains());\n}\n\n'
     'bool UrlRequiresConfirmation(\n'),
    (S + "/boxes/connection_box.cpp", "(?:www\\.)?(?:t\\.me|telegram\\.me|telegram\\.dog)", "(?:www\\.)?(?:t\\.me|telegram\\.me)"),
    (S + "/boxes/peers/edit_peer_invite_links.cpp", '\t\tu"t.me/joinchat/"_q,\n', '\t\tu"telegram.me/joinchat/"_q,\n'),
    (S + "/mtproto/mtproto_config.h", 'internalLinksDomain = u"https://t.me/"_q;', 'internalLinksDomain = u"https://telegram.me/"_q;'),
    (S + "/history/history_item.cpp", 'u"https://t.me/c/%1/%2"_q', 'u"https://t.me/c/%1/%2/"_q'),
    (S + "/core/sandbox.cpp", "namespace {\n", 'namespace {\nconst auto kLink = "https://t.me/durov";\n'),
    (S + "/boxes/sticker_set_box.cpp", 'u"https://t.me/stickers"_q', 'u"https://telegram.me/stickers"_q'),
    (patch.TEXT_ENTITY, '\taddOne(QString::fromLatin1("cat"));\n',
     '\taddOne(QString::fromLatin1("cat"));\n\taddOne(QString::fromLatin1("chat"));\n'),
    # The colours.
    (patch.PALETTE, "windowBgActive: #40a7e3;", "windowBgActive: #40a7e4;"),
    (patch.PALETTE, "// basic\n", "// basic\nnewAccentFg: #3390ec;\n"),
    (patch.EMBEDDED_THEMES, '\t\t\tqColor("5288c1")\n\t\t},', '\t\t\tqColor("5288c2")\n\t\t},'),
    (patch.INTRO_QR, "QColor(0x40, 0xA7, 0xE3); // Default windowBgActive.", "QColor(0x40, 0xA7, 0xE3);"),
    # People's colours: another cyan name, the export's rule of blue avatars.
    (patch.PALETTE, "historyPeer7NameFg: #2996ad;", "historyPeer7NameFg: #2996ae;"),
    # The verified badge: a colour of its own (not blue), its icons in other
    # keys.
    (patch.PALETTE, "dialogsVerifiedIconBg: windowBgActive;", "dialogsVerifiedIconBg: #8a5cf5;"),
    (S + "/dialogs/dialogs.style", '{ "dialogs/dialogs_verified_star", dialogsVerifiedIconBgOver },',
     '{ "dialogs/dialogs_verified_star", activeButtonBg },'),
    (S + "/info/info.style", '{{ "profile_verified_check", profileVerifiedCheckFg }}',
     '{{ "profile_verified_check", windowFgActive }}'),
    (patch.EXPORT_CSS, ".userpic4,\n.media_audio_file .fill,", ".userpic4,\n.media_audio .fill,"),
    # The ways into Telegram's services.
    (patch.SETTINGS_MAIN, "OpenAskQuestionConfirm(controller); },", "OpenAskQuestion(controller); },"),
    (patch.SETTINGS_INTRO, "\t\tOpenFaq(nullptr);\n", "\t\tOpenFaq({});\n"),
    (patch.ABOUT_BOX, "\taddText(Text3());\n", "\taddText(Text3(), true);\n"),
    (patch.MAIN_MENU, 'u"https://desktop.telegram.org"_q));', 'u"https://telegram.org/apps"_q));'),
    (patch.BANNED_BOX, '"login@stel.com"', '"recover@telegram.org"'),
    (patch.DATA_PEER, "static auto result = Window::LogoNoMargin().scaledToWidth(", "static auto result = Window::Logo().scaledToWidth("),
    (patch.ENTITLEMENTS, "<key>com.apple.security.device.camera</key>", "<key>com.apple.security.device.usb</key>"),
    # The banner of contacts' birthdays: the Premium check, the gift box, the
    # offer of a gift, the toast of its closing.
    (BIRTHDAY, "\treturn session->premiumCanBuy()\n", "\treturn session->premiumPossible()\n"),
    (BIRTHDAY, "\t\t\t\tUi::ChooseStarGiftRecipient(controller);\n", "\t\t\t\tUi::ChooseStarGiftRecipient(controller, users);\n"),
    (BIRTHDAY, "? tr::lng_dialogs_suggestions_birthday_contact_about(", "? tr::lng_dialogs_suggestions_birthday_gift_about("),
    (BIRTHDAY, "tr::lng_dialogs_suggestions_birthday_contact_dismiss(", "tr::lng_dialogs_suggestions_birthday_contacts_dismiss("),
    # The gift of a chat and of a profile on a contact's birthday.
    (patch.HISTORY_WIDGET, "\t\t&& !user->isBot()\n\t\t&& ((disallowed & Type::SendHide)\n",
     "\t\t&& !user->isBot()\n\t\t&& !user->isInaccessible()\n\t\t&& ((disallowed & Type::SendHide)\n"),
    (patch.PROFILE_ACTIONS, "const auto disable = !today && user->session().premiumCanBuy();",
     "const auto disable = !today && user->session().premiumPossible();"),
    # The tags of Saved Messages: each Premium check the patch replaces, and
    # what it leaves to upstream (the limit of tags, no custom emoji).
    (patch.MAIN_SESSION_H, "\t[[nodiscard]] bool premiumCanBuy() const;\n", "\t[[nodiscard]] bool premiumCanBuy();\n"),
    (patch.MAIN_SESSION, "\treturn _premiumPossible.current();\n", "\treturn _premiumPossible.current() && !premium();\n"),
    (patch.SECTION_WIDGET, "\t\tif (controller->session().premium()) {\n\t\t\treturn false;\n",
     "\t\tif (controller->session().premiumPossible()) {\n\t\t\treturn false;\n"),
    (patch.VIEW_ELEMENT, "\t\t\t\t\tif (item->history()->session().premium()) {\n",
     "\t\t\t\t\tif (item->history()->session().premiumPossible()) {\n"),
    (patch.REACTIONS_SELECTOR, "\t\t: item->history()->session().premium()\n",
     "\t\t: item->history()->session().premiumPossible()\n"),
    (patch.SEARCH_TAGS, "\t\tData::AmPremiumValue(&owner->session())\n", "\t\tData::AmPremiumValue(owner)\n"),
    (patch.DATA_REACTIONS, ': config->get<int>("reactions_user_max_default", 1);',
     ": 1;"),
    (patch.DATA_REACTIONS, "\t\tresult.customAllowed = premiumPossible;\n",
     "\t\tresult.customAllowed = true;\n"),
    # Line endings the patch would not match.
    (patch.LAUNCHER, "void Launcher::init() {\n", "void Launcher::init() {\r\n"),
    # Traces of Telegram elsewhere in the sources: verify() must find them.
    (S + "/mtproto/session_private.cpp", "namespace MTP {\n",
     'namespace MTP {\nconst auto kFallback = "149.154.167.51";\n'),
    (S + "/mtproto/connection_tcp.cpp", "namespace MTP {\n",
     'namespace MTP {\nconst auto kFallback = "2001:67c:4e8:f004::b";\n'),
    (S + "/core/sandbox.cpp", "namespace {\n",
     "namespace {\n// MIIBCgKCAQEA6LszBcC1LGzyr992NzE0ieY+BSaOW622Aa9Bd4ZHLl+TuFQ4lo4g\n"),
    (S + "/core/sandbox.cpp", "namespace {\n", "namespace {\n" + cpp_literal(DEV_KEY)),
    (S + "/core/sandbox.cpp", "namespace {\n", "namespace {\n" + cpp_literal(UPDATE_KEY)),
    (LOADER, "void ConfigLoader::refreshSpecialLoader() {\n",
     "void ConfigLoader::refreshSpecialLoader() {\n"
     "\t_specialLoader = std::make_unique<SpecialConfigRequest>(nullptr, false, QString(), QString());\n"),
    (INSTANCE, "void Instance::Private::start() {\n",
     "void Instance::Private::start() {\n\t_domainResolver.reset(new details::DomainResolver(nullptr));\n"),
    # "@all" (task 119): a layer that takes the bits of Pluma's flags, the
    # places of the edits moved.
    (patch.API_TL, "manage_linked_peers:flags.28?true until_date:int = ChatBannedRights;",
     "manage_linked_peers:flags.28?true send_all:flags.30?true until_date:int = ChatBannedRights;"),
    (patch.PARTICIPANT_STATUS, "\t\tMTP_int(info.until));\n", "\t\tMTP_int(info.until)\n\t);\n"),
    (patch.FIELD_AUTOCOMPLETE, "\t\t\t_mentionChosen.fire({ user, PrimaryUsername(user), method });\n",
     "\t\t\t_mentionChosen.fire({ user, user->username(), method });\n"),
    (patch.CLICK_HANDLER_TYPES, "void MentionClickHandler::onClick(ClickContext context) const {\n",
     "void MentionClickHandler::onClick(ClickContext context) const { // \n"),
    (patch.API_CHAT_PARTICIPANTS, "\t\tMTP_chatBannedRights(MTP_flags(0), MTP_int(0))\n",
     "\t\tMTP_chatBannedRights(MTP_flags(0), MTP_int(1))\n"),
    # A chatBannedRights made elsewhere would go without the mark.
    (S + "/api/api_updates.cpp", "namespace Api {\n",
     "namespace Api {\nconst auto kNone = MTP_chatBannedRights(MTP_flags(0), MTP_int(0));\n"),
)


def prepare_scopes(text, part):
    """The platform scopes (win, mac, ...) of the lines of part, a text of
    one stage of prepare.py, as its filterByPlatform reads them: a line
    "name:" opens a scope, a lone "release:" keeps the platform's, and the
    lines before the first scope are common to all platforms."""
    def scopes(lines, scope):
        found = set()
        for line in lines:
            m = re.match(r"(!?)([a-z0-9_]+):", line)
            if m and m.group(2) not in ("depends", "version"):
                if m.group(2) != "release":
                    scope = m.group(1) + m.group(2)
            elif line.strip():
                found.add(scope)
        return found, scope

    start = text.index(part)
    _, scope = scopes(text[text.rindex("stage(", 0, start):start].split("\n")[1:], "common")
    # mac_asserts is a further condition on macOS, not another platform.
    return {s[:-len("_asserts")] if s.endswith("_asserts") else s for s in scopes(part.split("\n"), scope)[0]}


def upstream_files():
    """The files the patch reads, as {path: bytes} of the pinned commit, or
    None without a checkout of it in ./upstream (ci/fetch-upstream.sh)."""
    env = patch.load_env(ROOT / "upstream.env")
    git = ["git", "-C", str(ROOT / "upstream")]
    try:
        head = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    if head != env["UPSTREAM_REF"]:
        return None
    archives = [("", subprocess.run(git + ["archive", "--format=tar", "HEAD", *patch.UPSTREAM_PATHS],
                                    capture_output=True, check=True).stdout)]
    for sub in sorted({s for s, _ in patch.SUBMODULE_PATHS}):
        paths = [p for s, p in patch.SUBMODULE_PATHS if s == sub]
        archives.append((sub + "/", subprocess.run(["git", "-C", str(ROOT / "upstream" / sub), "archive", "--format=tar",
                                                    "HEAD", *paths], capture_output=True, check=True).stdout))
    files = {}
    for prefix, archive in archives:
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            for m in tar.getmembers():
                if m.isfile():
                    files[prefix + m.name] = tar.extractfile(m).read()
    return files


class ErrorTextTest(unittest.TestCase):
    """The texts of the server's errors (task 118), without the upstream."""

    def test_table(self):
        codes = [code for _, cs in patch.ERROR_TEXTS for code in cs]
        self.assertEqual(len(codes), len(set(codes)))
        for code in codes:
            self.assertRegex(code, r"^[A-Z][A-Z0-9_]*$")
            self.assertFalse(code.startswith(("FLOOD_WAIT_", "FLOOD_PREMIUM_WAIT_")), code)
        keys = [key for key, _ in patch.ERROR_TEXTS]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertIn(patch.ERROR_TEXT_FALLBACK, patch.ERROR_TEXT_STRINGS)
        self.assertNotIn(patch.ERROR_TEXT_FALLBACK, keys)
        self.assertEqual({key for key in keys if key.startswith("lng_pluma_")} | {patch.ERROR_TEXT_FALLBACK},
                         set(patch.ERROR_TEXT_STRINGS))
        for key in patch.ERROR_TEXT_STRINGS:
            self.assertTrue(key.startswith("lng_pluma_error_"), key)

    def test_definition(self):
        definition = patch.error_text_definition()
        for key, codes in patch.ERROR_TEXTS:
            for code in codes:
                self.assertEqual(definition.count(f'Known{{ "{code}", tr::{key} }},\n'), 1, code)
        self.assertIn(f"\treturn tr::{patch.ERROR_TEXT_FALLBACK}(tr::now);\n}}\n", definition)
        self.assertIn('LOG(("Server Error: %1, shown as a text.").arg(error));', definition)
        self.assertIn("\tif (!code) {\n\t\treturn error;\n\t}\n", definition)

    def test_wrap(self):
        self.assertEqual(patch.error_text_wrap("showToast(error.type())"), "showToast(Lang::ErrorText(error.type()))")
        self.assertEqual(patch.error_text_wrap("rpl::single(err)"), "rpl::single(Lang::ErrorText(err))")

    def test_raw(self):
        raw = ("show->showToast(error.type());", 'showToast(u"Error: "_q + type);', 'showToast({ "Error: " + id });',
               "x ? tr::lng_flood_error(tr::now) : error.type()")
        kept = ("showToast(Lang::ErrorText(error.type()));", '(error.type() == u"URL_EXPIRED"_q)',
                "(error.type() == falseError.type())", "showToast(tr::lng_attach_failed(tr::now));")
        for text in raw:
            self.assertTrue(patch.ERROR_TEXT_RAW.search(text), text)
        for text in kept:
            self.assertFalse(patch.ERROR_TEXT_RAW.search(text), text)
        self.assertEqual(list(patch.ui_call_args("a->showToast(f(error.type()), x); showError(rpl::single(t));")),
                         ["f(error.type()), x", "rpl::single(t)"])


class RecordingTree(patch.Tree):
    """A tree that remembers what the patch wrote."""

    def __init__(self, root, written):
        super().__init__(root)
        self.written = written

    def write_bytes(self, rel, data):
        self.written.add(str(rel))
        super().write_bytes(rel, data)


# Every premium sticker edit, damaged in the pinned upstream, stops the patch
# with the file's name.
DAMAGE += tuple((rel, old, old.replace("premium", "promium").replace("Premium", "Promium").replace("Bottom", "Top").replace("_lockIcon", "_icon"))
                for rel, old, _, _ in patch.PREMIUM_STICKERS)
# Every edit of the AI editor, damaged in the pinned upstream, stops the patch
# with the file's name.
DAMAGE += tuple((rel, old, old.replace("\t", "    ", 1)) for rel, old, _ in patch.NO_AI_EDITOR_EDITS)
# News and speech recognition; the text of the dictation goes after rebrand().
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in patch.NEWS_AND_SPEECH_EDITS if rel != patch.LANG)
DAMAGE += ((patch.LANG, "like Enhance, sends the text to Telegram.", "like Enhance, sends it to Telegram."),)
# Every edit of the language of a recorded message.
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in patch.SPEECH_LANGUAGE_EDITS)
# Every edit of the call parameters, damaged in the pinned upstream (tdesktop
# and its tgcalls), stops the patch with the file's name.
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in patch.CALL_PARAMETERS_EDITS)
# The service account: the entry whose text is replaced and each use of its
# key, damaged in the pinned upstream, stop the patch with the file's name.
DAMAGE += ((patch.LANG, patch.SERVICE_ACCOUNT_OLD, '"lng_status_support" = "help desk";\n'),)
DAMAGE += tuple((patch.PEER_VALUES, s, s.replace("lng_status_support", "lng_status_bot")) for s in patch.SERVICE_ACCOUNT_USES)
# The transcribe button: upstream's condition that hides it on a view-once
# message, damaged in the pinned upstream, stops the patch with the file's name.
DAMAGE += tuple((rel, s, s.replace("ttlSeconds", "ttl")) for rel, s in patch.TRANSCRIBE_TTL_CHECKS)
DAMAGE += tuple((rel, s, s.replace("TranscribeButton", "TranscribeButton2")) for rel, s in patch.TRANSCRIBE_BUTTONS.items())
# Every edit of end-to-end group calls (task 094), and each block it removes,
# damaged in the pinned upstream (tdesktop and its tgcalls), stops the patch
# with the file's name; so does the entry of lang.strings the text follows.
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in patch.GROUP_CALLS_E2E_EDITS)
DAMAGE += tuple((rel, s, s[:-2] + "~" + s[-1]) for rel, head, tail, _, _ in patch.GROUP_CALLS_E2E_SPANS for s in (head, tail))
DAMAGE += ((patch.LANG, patch.GROUP_CALLS_E2E_STRINGS_AFTER, patch.GROUP_CALLS_E2E_STRINGS_AFTER.replace("no longer", "not")),)
# The colours of calls: every edit, damaged in the pinned upstream, and a
# colour of calls upstream changed in Classic, stop the patch with the file's
# name.
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in patch.CALL_COLORS_EDITS)
DAMAGE += ((patch.PALETTE, "\ngroupCallMuted1: #0992ef;", "\ngroupCallMuted1: #0992ee;"),)
# The HTTPS CDN (task 107): every edit, damaged in the pinned upstream, and
# cdn_supported asked for in another source, stop the patch with the file's
# name.
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in patch.CDN_HTTPS_EDITS)
DAMAGE += ((S + "/storage/file_download_web.cpp", "namespace {\n",
            "namespace {\n// MTPupload_GetFile::Flag::f_cdn_supported\n"),)
# The edges (task 109): every edit, damaged in the pinned upstream, a socket
# made elsewhere, and another test connection stop the patch with the
# file's name.
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in patch.EDGE_EDITS)
DAMAGE += ((S + "/mtproto/details/mtproto_tcp_socket.cpp", "namespace MTP::details {\n",
            "namespace MTP::details {\n// std::make_unique<EdgeSocket>(thread)\n"),
           (S + "/mtproto/session_private.cpp", "void SessionPrivate::restart() {\n",
            "void SessionPrivate::restart() {\n\t// appendTestConnection(Variants::Tcp, {}, 0, {});\n"))

# The probes of the paths (task 113): every edit, damaged in the pinned
# upstream, and a connection probed elsewhere stop the patch with the
# file's name.
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in patch.PATH_EDITS)
DAMAGE += ((S + "/mtproto/connection_http.cpp", "namespace MTP {\n",
            "namespace MTP {\n// setPathProbe(\n"),)

# The Business edits (task 105) and the text they rely on, damaged in the
# pinned upstream, stop the patch with the file's name.
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in patch.BUSINESS_EDITS)
DAMAGE += tuple((rel, kept, kept[:-2] + "~" + kept[-1]) for rel, kept in patch.BUSINESS_KEPT)

# Pluma's colours and keys everywhere (task 118): every edit, the entry the
# keys follow, the body of Lang::Hard and a colour of the export upstream
# added or changed, damaged in the pinned upstream, stop the patch with the
# file's name.
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in patch.UI_POLISH_EDITS
                if rel != patch.LANG)
DAMAGE += ((patch.LANG, '"lng_group_about3" = "Public links such as t.me/title";',
            '"lng_group_about3" = "Public links such as t.me/name";'),
           (patch.LANG, patch.UI_POLISH_STRINGS_AFTER, patch.UI_POLISH_STRINGS_AFTER.replace("Screen", "Display")),
           (patch.LANG_HARDCODED, "inline QString ServerError() {", "inline QString InternalError() {"),
           (patch.EXPORT_CSS, "    color: #3892db;", "    color: #3892dc;"),
           (patch.EXPORT_RICH_CSS, "a { color: #168acd;", "a { color: #168acd; border-color: #168acd;"))
# The owner's decisions on task 118: the tiles and contrast of Day and Night,
# the Premium palette and star, a saved built-in theme read from the build,
# and every place that showed the code of an error, damaged in the pinned
# upstream, and a Premium colour upstream changed, stop the patch with the
# file's name.
DAMAGE += tuple((patch.EMBEDDED_THEMES, old, old[:-2] + "~" + old[-1])
                for old, _ in (patch.EMBEDDED_DAY, patch.EMBEDDED_NIGHT_GREEN, patch.NIGHT_GREEN_CONTRAST,
                               patch.PREMIUM_IGNORED))
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in (patch.PREMIUM_STAR, patch.SAVED_BUILT_IN_THEME))
DAMAGE += ((patch.PALETTE, "\npremiumButtonBg3: #db5c9d;", "\npremiumButtonBg3: #db5c9e;"),
           (patch.LANG_KEYS_H, patch.ERROR_TEXT_DECLARATION[0], patch.ERROR_TEXT_DECLARATION[0].replace("int", "long")),
           (patch.LANG_INSTANCE, patch.ERROR_TEXT_DEFINITION_AFTER, patch.ERROR_TEXT_DEFINITION_AFTER.replace("details", "detail")),
           (patch.LANG, patch.ERROR_TEXT_STRINGS_AFTER, patch.ERROR_TEXT_STRINGS_AFTER.replace("tries", "attempts")))
DAMAGE += tuple((rel, call, call[:-2] + "~" + call[-1]) for rel, call, _ in patch.ERROR_TEXT_CALLS)
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _, _ in patch.ERROR_TEXT_EDITS)
# The picker on MapLibre (task 112): every edit, the geocoder's wait for a
# token and upstream's page, damaged in the pinned upstream, stop the patch
# with the file's name.
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in patch.LOCATION_PICKER_EDITS)
DAMAGE += ((patch.MAPBOX_GEOCODER_GUARD[0], patch.MAPBOX_GEOCODER_GUARD[1],
            patch.MAPBOX_GEOCODER_GUARD[1].replace("!result && ", "")),
           (patch.PICKER_JS, "\tflySpeed: 2.4,\n", "\tflySpeed: 2.5,\n"))
# The places of the Music section (task 141): the sources of the Telegram
# target, the styles of td_ui and the end of lang.strings, damaged in the
# pinned upstream, stop the patch with the file's name.
DAMAGE += ((patch.CMAKE_APP, patch.MUSIC_SOURCES_AFTER, patch.MUSIC_SOURCES_AFTER.replace("PRIVATE", "PUBLIC")),
           (patch.TD_UI_CMAKE, patch.MUSIC_STYLES_BEFORE, patch.MUSIC_STYLES_BEFORE.replace("set(", "list(APPEND ")),
           (patch.LANG, patch.MUSIC_STRINGS_BEFORE, "\n// Keys done\n"))
# The schema of the Music section (task 143): every edit, the places of api.tl,
# a constructor of the section in it, and one more match over the media of a
# message or one more initConnection, damaged in the pinned upstream, stop the
# patch with the file's name.
DAMAGE += tuple((rel, old, old[:-2] + "~" + old[-1]) for rel, old, _ in patch.MUSIC_SCHEMA_EDITS)
DAMAGE += ((patch.API_TL, patch.MUSIC_FUNCTIONS, "\n---methods---\n"),
           (patch.API_TL, patch.MUSIC_FUNCTIONS, "\nplumaMusicTrack#1 = PlumaMusicTrack;\n" + patch.MUSIC_FUNCTIONS),
           (patch.API_TL, patch.MUSIC_FUNCTIONS, "\nsomethingElse#45dcbe4 id:long = SomethingElse;\n" + patch.MUSIC_FUNCTIONS),
           (S + "/data/data_poll.cpp", "\t}, [](const auto &) {\n\t});\n}\n\nconst PollAnswer *AnswerByOption(\n",
            "\t}, [](const MTPDmessageMediaUnsupported &) {\n\t}, [](const auto &) {\n\t});\n}\n\nconst PollAnswer *AnswerByOption(\n"),
           (patch.SESSION_PRIVATE, "\t\tinitSizeInInts = (tl::count_length(initWrapper) >> 2) + 2;\n",
            "\t\tinitWrapper = MTPInitConnection<SerializedRequest>();\n\t\tinitSizeInInts = (tl::count_length(initWrapper) >> 2) + 2;\n"))


@unittest.skipIf(not os.environ.get("CI") and upstream_files() is None,
                 "no checkout of the pinned upstream (ci/fetch-upstream.sh sparse)")
class UpstreamTest(unittest.TestCase):
    """The patch on the commit upstream.env pins. CI fetches it first, and
    there these tests never skip."""

    @classmethod
    def setUpClass(cls):
        cls.files = upstream_files()
        if cls.files is None:
            raise AssertionError("no checkout of the pinned upstream in ./upstream (ci/fetch-upstream.sh sparse)")
        cls.dir = tempfile.TemporaryDirectory()
        cls.root = pathlib.Path(cls.dir.name)
        for name, data in cls.files.items():
            p = cls.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def setUp(self):
        self.written = set()

    def tearDown(self):
        # Back to the pinned upstream: what the patch or a test wrote.
        for rel in self.written:
            if rel in self.files:
                (self.root / rel).write_bytes(self.files[rel])
            else:
                (self.root / rel).unlink(missing_ok=True)
        self.written.clear()

    def run_patch(self, **over):
        c = config(**over)
        tree = RecordingTree(self.root, self.written)
        patch.patch(tree, c)
        patch.verify(tree, c)
        return tree, c

    def test_updates(self):
        tree, c = self.run_patch()
        version = tree.read(patch.VERSION_H)
        # AppVersion stays upstream's; the updater compares the build number.
        self.assertIn("constexpr auto AppVersion = 7005002;\n", version)
        self.assertIn("constexpr auto PlumaBuild = 57; // pluma: the build number, which the updater compares\n", version)
        self.assertEqual(c.release_version, "7.5.2.00057")
        self.assertIn('\treturn AutoupdatePrefix("https://pluma.chat/dl/desktop"); // pluma: the Pluma server\n',
                      tree.read(patch.LOCAL_STORAGE))
        self.assertEqual(tree.read_bytes(patch.UPDATE_ROOT), UPDATE_KEYS[0])
        self.assertEqual(tree.read_bytes(patch.UPDATE_MANIFEST), UPDATE_KEYS[1])
        self.assertEqual(tree.read_bytes(patch.UPDATE_MANIFEST_SIG), UPDATE_KEYS[2])
        checker = tree.read(patch.UPDATE_CHECKER)
        self.assertNotIn("MtpChecker>(", checker)
        self.assertIn("\t\tstartImplementation(&_mtpImplementation, nullptr);\n", checker)
        self.assertNotIn("<= AppVersion", checker)
        self.assertNotIn(": uint64(AppVersion);", checker)
        self.assertEqual(checker.count("PlumaBuild"), 2)
        self.assertIn('"^(tx64upd|tmacupd|tlinuxupd)\\\\d+$|"', checker)
        self.assertIn('u"tupdates/temp/Pluma.app/Contents/Frameworks/Updater"_q', checker)
        channel = tree.read(patch.UPDATE_CHANNEL)
        self.assertIn("quint32(PlumaBuild), // pluma", channel)
        self.assertNotIn("quint32(AppVersion)", channel)
        self.assertIn('key == "armac") {\n\t\t// pluma: one universal package serves Intel and Apple processors.\n\t\treturn Target{ Os::Mac, Arch::X64 };\n',
                      tree.read(patch.UPDATE_VERIFY))
        self.assertIn('NSString *appName = @"Pluma.app";', tree.read(patch.UPDATER_OSX))
        win = tree.read(patch.UPDATER_WIN)
        self.assertIn("Uninstall\\\\{BB4EA67A-F90A-4B50-B202-49660CE32557}_is1", win)
        self.assertIn('const WCHAR *appURL = L"https://pluma.chat";', win)
        self.assertNotIn('L"Telegram Desktop"', win)
        self.assertIn('L"Failed to update Pluma :(', win)
        config_h = tree.read(patch.CONFIG_H)
        self.assertIn("\tUpdateDelayConstPart = 50 * 60, // pluma: 50 minutes min time between update check requests\n", config_h)
        self.assertIn("\tUpdateDelayRandPart = 20 * 60, // pluma: 20 minutes max - min time between update check requests\n", config_h)
        self.assertNotIn("8 * 3600", config_h)

    def test_update_delay_is_verified(self):
        """verify() stops on upstream's 8 to 16 hours between checks."""
        tree, c = self.run_patch()
        tree.write(patch.CONFIG_H, tree.read(patch.CONFIG_H).replace(patch.UPDATE_DELAY_NEW, patch.UPDATE_DELAY_OLD))
        with self.assertRaisesRegex(patch.PatchError, "every hour"):
            patch.verify(tree, c)

    def test_update_keys_are_verified(self):
        """verify() looks at the keys on their own: Telegram's left in the
        tree, a manifest edited after the patch."""
        for rel, data in ((patch.UPDATE_ROOT, self.files[patch.UPDATE_ROOT]),
                          (patch.UPDATE_MANIFEST, self.files[patch.UPDATE_MANIFEST]),
                          (patch.UPDATE_MANIFEST_SIG, bytes(64))):
            with self.subTest(rel=rel):
                self.tearDown()
                tree, c = self.run_patch()
                tree.write_bytes(rel, data)
                with self.assertRaisesRegex(patch.PatchError, "update"):
                    patch.verify(tree, c)

    def test_wallet_is_off(self):
        tree, _ = self.run_patch()
        self.assertIn('return get<bool>(u"wallet_available"_q, false);', tree.read(S + "/main/main_app_config.cpp"))

    def test_no_star_or_store_on_new_surfaces(self):
        tree, _ = self.run_patch()
        message = tree.read(S + "/history/view/history_view_message.cpp")
        self.assertIn("if ((from->isPremium() // pluma: no star by a name (ADR 0041)\n", message)
        self.assertIn("badge->showOn(rpl::single(session->premiumBadgesShown()));",
                      tree.read(S + "/settings/sections/settings_privacy_security.cpp"))
        self.assertIn("if (true // pluma: the server does not serve account.updateEmojiStatus\n",
                      tree.read(S + "/menu/menu_emoji_status.cpp"))
        self.assertIn("\t\t&& session().premiumCanBuy()\n\t\t&& ((disallowed & Type::SendHide)\n",
                      tree.read(S + "/history/view/controls/history_view_compose_controls.cpp"))
        self.assertIn("return rpl::single(controller->session().premiumCanBuy());",
                      tree.read(S + "/info/profile/info_profile_qr_gifts.cpp"))

    def test_scheme_lists_take_plm(self):
        tree, c = self.run_patch()
        for rel, _, new in patch.SCHEME_LISTS:
            self.assertIn('u"plm"_q, // pluma\n', tree.read(rel))
        rel = patch.SCHEME_LISTS[0][0]
        tree.write(rel, tree.read(rel).replace('\t\tu"plm"_q, // pluma\n', ""))
        with self.assertRaisesRegex(patch.PatchError, "does not take plm"):
            patch.verify(tree, c)

    def test_new_hosts_stop_the_patch(self):
        for literal in ('u"https://toncenter.com"_q', 'u"https://telegram.org/x"_q', 'u"https://tonviewer.com/x"_q',
                        'u"https://x.fragment.com/"_q'):
            with self.subTest(literal=literal):
                self.tearDown()
                tree, c = self.run_patch()
                rel = S + "/core/sandbox.cpp"
                tree.write(rel, f'const auto kUrl = {literal};\n' + tree.read(rel))
                with self.assertRaisesRegex(patch.PatchError, "HOSTS_KEPT"):
                    patch.verify(tree, c)

    def test_build_scripts_keep_the_updater(self):
        # The upstream's option defaults to ON without a special target
        # (cmake/variables.cmake 14-39); the patch stops on ON.
        for script in ("ci/build-linux.sh", "ci/macos.sh", "ci/windows.sh"):
            text = (ROOT / script).read_text()
            self.assertIn("-D DESKTOP_APP_DISABLE_AUTOUPDATE=OFF", text, script)
            self.assertIn("-D DESKTOP_APP_DISABLE_CRASH_REPORTS=ON", text, script)

    def test_update_prefix_of_a_development_build(self):
        tree, _ = self.run_patch(app={"PLUMA_UPDATE_PREFIX": "https://127.0.0.1/dl/desktop"})
        self.assertIn('AutoupdatePrefix("https://127.0.0.1/dl/desktop")', tree.read(patch.LOCAL_STORAGE))

    def test_patch(self):
        tree, c = self.run_patch(server_ipv6="2001:db8::7", server_port="8443")
        dc = tree.read(DC)
        self.assertIn('\tapplyOneGuarded(1, Flag::f_static | 0, "203.0.113.7", 8443, {});\n', dc)
        self.assertIn('\tapplyOneGuarded(1, Flag::f_static | Flag::f_ipv6, "2001:0db8:0000:0000:0000:0000:0000:0007", 8443, {});\n', dc)
        self.assertEqual(dc.count(c.rsa_pem[1] + "\\n\\\n"), 2)
        self.assertEqual(tree.read(patch.SPECIAL_CONFIG).count(c.rsa_pem[1]), 1)
        self.assertNotIn("SpecialConfigRequest>(", tree.read(LOADER) + tree.read(INSTANCE))
        self.assertNotIn("DomainResolver>(", tree.read(INSTANCE))
        self.assertIn("static constexpr auto kDefaultMainDc = 1;", tree.read(patch.INSTANCE_H))
        self.assertIn(patch.CMAKE_DEFINITIONS, tree.read(patch.CMAKE_OPTIONS))
        version = tree.read(patch.VERSION_H)
        self.assertIn('constexpr auto AppName = "Pluma"_cs;\n', version)
        self.assertIn(f'constexpr auto AppId = "{{{c.app_guid}}}"_cs;', version)
        self.assertIn(f'"{{{c.instance_guid}}}"', tree.read(patch.CONFIG_H))
        self.assertIn('\t\treturn u"chat.pluma.desktop"_q;\n', tree.read(LINUX))
        self.assertIn('L"Pluma.PlumaDesktop";', tree.read(WIN_APP_ID))
        self.assertEqual(tree.read(WIN_APP_ID).count('"Pluma.lnk"_q'), 2)
        self.assertIn(f'DECLSPEC_UUID("{c.toast_clsid}")', tree.read(patch.WIN_TOAST))
        self.assertIn('set(bundle_identifier "chat.pluma.desktop")', tree.read(patch.CMAKE_APP))
        plist = tree.read(patch.PLIST)
        self.assertIn("<key>CFBundleURLSchemes</key>\n\t\t\t<array>\n\t\t\t\t<string>plm</string>\n\t\t\t</array>", plist)
        self.assertIn("\t<key>CFBundleName</key>\n\t<string>Pluma</string>\n", plist)
        desktop = tree.read(patch.DESKTOP_FILE)
        self.assertIn("\nExec=Pluma -- %U\n", desktop)
        self.assertIn("\nMimeType=x-scheme-handler/plm;\n", desktop)
        self.assertIn("server key 0x", tree.read(patch.MARKER))
        prepare = tree.read(patch.PREPARE)
        self.assertIn("    'ThirdParty\\\\msys64\\\\ucrt64\\\\bin',\n", prepare)
        self.assertIn("msys2-base-x86_64-20260927.sfx.exe", prepare)
        self.assertEqual(prepare.count("        mingw-w64-ucrt-x86_64-"), 5)
        # macOS: Qt and tg_owt in their release variants alone; Windows
        # builds both, Qt with debug information, as before.
        self.assertIn('release:\n    CONFIGURATIONS=-release\nmac_asserts:\n    ASSERTS=-force-asserts\nmac:\n    rm -rf "$USED_PREFIX/Qt-$QT"\n'
                      '    ./configure -prefix "$USED_PREFIX/Qt-$QT" \\\n        $CONFIGURATIONS \\\n'
                      '        $ASSERTS \\\n        -opensource \\\n', prepare)
        self.assertNotIn("Debug.x86_64/libtg_owt.a", prepare)
        self.assertIn("lipo -create Release.arm64/libtg_owt.a Release.x86_64/libtg_owt.a", prepare)
        self.assertIn("    SET CONFIGURATIONS=-debug-and-release\n", prepare)
        self.assertEqual(prepare.count("-force-debug-info"), 1)

    def test_brand(self):
        tree, _ = self.run_patch()
        # The name.
        lang = tree.read(patch.LANG)
        for line in ('"lng_intro_qr_title" = "Scan From Mobile Pluma";\n', '"lng_premium_summary_title" = "Pluma Premium";\n',
                     '"lng_telegram_features_url" = "https://t.me/TelegramTips";\n',
                     '"lng_about_text1_api" = "Telegram API";\n', '"lng_auction_change_to_me" =  "Do you want'):
            self.assertIn(line, lang)
        self.assertEqual(patch.lang_counts(self.files[patch.LANG].decode("utf-8")), patch.load_strings())
        # Telegram is left in the texts of the login code screens alone,
        # which name the real one (task 076).
        self.assertEqual(patch.lang_counts(lang), {k: patch.name_telegram(v, "")[1]
                                                   for k, v in patch.LOGIN_CODE_STRINGS.items() if "Telegram" in v})
        self.assertIn('box->setTitle(u"Pluma"_q);', tree.read(patch.ABOUT_BOX))
        self.assertIn('setTitleText(rpl::single(u"Pluma"_q));', tree.read(S + "/intro/intro_start.cpp"))
        # plm:// links.
        self.assertIn('_qrCodes.fire_copy("plm://login?token=" + encoded);', tree.read(patch.INTRO_QR))
        self.assertIn('return openCustomUrl("plm://", LocalUrlHandlers(), url, context);', tree.read(patch.APPLICATION))
        application = tree.read(patch.APPLICATION)
        self.assertIn('\t\t.protocol = u"plm"_q,\n\t\t.protocolName = u"Pluma Link"_q,\n', application)
        self.assertNotIn('u"tonsite"_q,\n\t\t.protocolName', application)
        self.assertIn('addOne(QString::fromLatin1("plm"));', tree.read(patch.TEXT_ENTITY))
        # The icons and the colours.
        for path, _ in patch.ASSETS:
            self.assertEqual(tree.read_bytes(path), (patch.BRAND / "tree" / path).read_bytes())
        self.assertIn("\nwindowBgActive: #5b7a5e; //", tree.read(patch.PALETTE))
        night = patch.palette_values(patch.night_colors(tree.read_bytes(patch.NIGHT_THEME)))
        self.assertEqual((night["windowBg"], night["msgOutBg"], night["historyPeerSavedMessagesBg"]),
                         ("#131513", "#2c3a2d", "#7fa082"))
        self.assertIn('qColor("9dbb9f") // pluma', tree.read(patch.EMBEDDED_THEMES))
        self.assertIn("QColor(0x5B, 0x7A, 0x5E)", tree.read(patch.CONNECTION_BOX))
        # What leads to Telegram's services.
        self.assertNotIn("Text3", tree.read(patch.ABOUT_BOX))
        self.assertNotIn("login@stel.com", tree.read(patch.BANNED_BOX))
        self.assertNotIn("desktop.telegram.org", tree.read(patch.MAIN_MENU))
        self.assertNotIn("isNotificationsUser()", tree.read(patch.DATA_PEER))
        self.assertNotIn("OpenFaq", tree.read(patch.SETTINGS_INTRO))
        self.assertIn("void BuildHelpSection(SectionBuilder &builder) {\n\t// pluma:", tree.read(patch.SETTINGS_MAIN))

    def test_people_colours(self):
        """People's blue is sage and cyan teal in every theme, the dark ones
        with names of their own; the themes of Telegram keep their other
        colours and files; the export's avatars take the middle of the
        gradients."""
        def files(data):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                return {name: z.read(name) for name in z.namelist()}

        tree, _ = self.run_patch()
        palette = patch.palette_values(tree.read(patch.PALETTE))
        self.assertEqual([palette[key] for key in ("historyPeer4NameFg", "historyPeer4NameFgSelected",
                                                   "historyPeer4UserpicBg", "historyPeer4UserpicBg2",
                                                   "historyPeer7NameFg", "historyPeer7UserpicBg2")],
                         ["#4f6e52", "historyPeer4NameFg", "#7fa082", "#5b7a5e | historyPeer4UserpicBg",
                          "#1f8a80", "#2c9c98 | historyPeer7UserpicBg"])
        night = patch.palette_values(patch.night_colors(tree.read_bytes(patch.NIGHT_THEME)))
        self.assertEqual([night[key] for key in ("historyPeer4NameFg", "historyPeer4UserpicBg2",
                                                 "historyPeer7NameFg", "historyPeer7UserpicBg")],
                         ["#9dbb9f", "#5b7a5e", "#53ccc6", "#5bcbc4"])
        for rel in patch.TELEGRAM_THEMES:
            with self.subTest(rel=rel):
                dark = patch.IDENTITY_THEMES[rel][0]
                people = {key: on_dark if dark else on_light for key, _, on_light, on_dark in patch.IDENTITY_COLORS}
                pinned, patched = files(self.files[rel]), files(tree.read_bytes(rel))
                self.assertEqual(list(pinned), list(patched))
                for name in pinned:
                    if name == patch.NIGHT_BACKGROUND and rel in patch.DAY_NIGHT_BACKGROUNDS:
                        self.assertEqual(patched[name], patch.png_1x1(patch.DAY_NIGHT_BACKGROUNDS[rel]))
                    elif name != patch.THEME_COLORS:
                        self.assertEqual(pinned[name], patched[name])
                before, after = (patch.palette_values(f[patch.THEME_COLORS].decode("utf-8")) for f in (pinned, patched))
                # And the colours of calls (CALL_COLORS) of those the theme sets,
                # and in the bases of chat themes and in Day and Night their
                # tables (BASE_TABLES, DAY_NIGHT_TABLES).
                calls = {key: color for key, _, color in patch.CALL_COLORS if key in before and before[key] != color}
                bases = {}
                if rel in patch.theme_tables():
                    colors = pinned[patch.THEME_COLORS].decode("utf-8")
                    bases = {key: new for key, old, new in patch.base_rows(colors, rel) if before.get(key) != new}
                self.assertEqual({key: after[key] for key in after if after.get(key) != before.get(key)},
                                 {**bases, **{key: color for key, color in people.items() if color}, **calls})
        # The avatars of Saved Messages, Replies and My Notes: Classic and
        # Tinted take the palettes' sage, and so do the bases and Day and
        # Night, which take their tables (task 118).
        day = patch.palette_values(tree.read(patch.PALETTE))
        saved = {}
        for rel in patch.IDENTITY_THEMES:
            values = {**day, **patch.palette_values(tree.read(rel) if rel == patch.PALETTE
                                                    else patch.zipped_colors(tree.read_bytes(rel), rel))}
            saved[rel] = tuple(patch.resolve(values, key)
                               for key in ("historyPeerSavedMessagesBg", "historyPeerSavedMessagesBg2"))
        self.assertEqual(saved, {patch.PALETTE: ("#6f8f72", "#5b7a5e"), patch.NIGHT_THEME: ("#7fa082", "#5b7a5e"),
                                 patch.DAY_BLUE_THEME: saved[patch.PALETTE],
                                 patch.NIGHT_GREEN_THEME: saved[patch.NIGHT_THEME],
                                 patch.DAY_BASE_THEME: saved[patch.PALETTE],
                                 patch.NIGHT_BASE_THEME: saved[patch.NIGHT_THEME]})
        css = tree.read(patch.EXPORT_CSS)
        self.assertIn(".color_blue,\n.media_audio_file .fill,\n.media_voice_message .fill {\n"
                      "    background-color: #4f9cd9;\n}\n"
                      ".userpic4 {\n    background-color: #6d8d70; /* pluma */\n}\n", css)
        self.assertIn(".color_sea,\n.media_location .fill,\n.media_video .fill {\n"
                      "    background-color: #47bcd1;\n}\n"
                      ".userpic7 {\n    background-color: #44b4ae; /* pluma */\n}\n", css)

    def test_chat_theme_bases(self):
        """The bases of chat themes take Pluma's palettes (task 118): each key
        of the table the base sets has the table's value, the night base's own
        blues Tinted's, and no Telegram blue is left but KEPT_BLUE's; the rest
        of each base stays its own."""
        tree, c = self.run_patch()
        day = patch.palette_values(tree.read(patch.PALETTE))
        for rel, (table, own) in patch.BASE_TABLES.items():
            with self.subTest(rel=rel):
                before = patch.palette_values(patch.zipped_colors(self.files[rel], rel))
                after = patch.palette_values(patch.zipped_colors(tree.read_bytes(rel), rel))
                table_rows = patch.load_table(patch.BRAND / table) + list(own)
                rows = {key: new for key, old, new in table_rows if key in before or old == "-"}
                for key, value in rows.items():
                    self.assertEqual(after[key].split("|")[0].strip(), value.split("|")[0].strip(), key)
                people = {key for key, *_ in patch.IDENTITY_COLORS}
                calls = {key for key, _, _ in patch.CALL_COLORS}
                for key in before:
                    if key not in rows and key not in people and key not in calls:
                        self.assertEqual(after[key], before[key], key)
                values = {**day, **after}
                for key in values:
                    color = patch.resolve(values, key)
                    if not patch.KEPT_BLUE.fullmatch(key):
                        self.assertFalse(patch.is_blue(color) or color[1:7].lower() in patch.TELEGRAM_BLUES,
                                         (key, color))
        # The accent the colorizer starts from is the accent of each base:
        # Classic's for the day base, Tinted's for the night base.
        embedded = tree.read(patch.EMBEDDED_THEMES)
        self.assertIn('qColor("5b7a5e") // pluma', embedded)
        self.assertIn('qColor("9dbb9f") // pluma', embedded)
        for rel, accent in ((patch.DAY_BASE_THEME, "#5b7a5e"), (patch.NIGHT_BASE_THEME, "#9dbb9f")):
            values = {**day, **patch.palette_values(patch.zipped_colors(tree.read_bytes(rel), rel))}
            self.assertEqual(patch.resolve(values, "windowBgActive"), accent, rel)
        # verify() finds Telegram's blue back in a base.
        rel = patch.NIGHT_BASE_THEME
        patched = tree.read_bytes(rel)
        self.written.add(rel)
        tree.write_bytes(rel, patch.with_colors(patched, patch.zipped_colors(patched, rel).replace(
            "\nmsgFileThumbLinkInFg: lightButtonFg;", "\nmsgFileThumbLinkInFg: #4aabf5;")))
        try:
            with self.assertRaisesRegex(patch.PatchError, "night-custom-base.*msgFileThumbLinkInFg is Telegram's blue"):
                patch.verify(tree, c)
        finally:
            tree.write_bytes(rel, patched)

    def test_people_colours_are_verified(self):
        """verify() finds people's colours other than IDENTITY_COLORS's in a
        theme or in the export, Telegram's blue among them, however the edits
        were made."""
        tree, c = self.run_patch()
        damage = (
            # Not blue: only the check of IDENTITY_COLORS sees these.
            (patch.PALETTE, lambda d: d.replace(b"historyPeer4NameFg: #4f6e52;", b"historyPeer4NameFg: #5b7a5e;")),
            (patch.NIGHT_THEME, lambda d: patch.night_theme(patch.night_colors(d).replace(
                "historyPeer7NameFg: #53ccc6;", "historyPeer7NameFg: #1f8a80;"))),
            # Telegram's blue back in its themes, and in the export.
            (patch.DAY_BLUE_THEME, lambda d: patch.with_colors(d, patch.zipped_colors(d, "").replace(
                "historyPeer4NameFg: #4f6e52;", "historyPeer4NameFg: #168acd;"))),
            (patch.NIGHT_BASE_THEME, lambda d: patch.with_colors(d, patch.zipped_colors(d, "").replace(
                "historyPeer4UserpicBg2: #5b7a5e;", "historyPeer4UserpicBg2: #408acf;"))),
            (patch.EXPORT_CSS, lambda d: d + b".userpic4 {\n    background-color: #4f9cd9;\n}\n"),
        )
        for rel, damaged in damage:
            with self.subTest(rel=rel):
                patched = tree.read_bytes(rel)
                self.assertNotEqual(damaged(patched), patched, "the damage does not apply to the patched file")
                tree.write_bytes(rel, damaged(patched))
                with self.assertRaises(patch.PatchError) as e:
                    patch.verify(tree, c)
                self.assertIn(pathlib.PurePath(rel).name, str(e.exception))
                tree.write_bytes(rel, patched)

    def test_people_colours_kept(self):
        """A colour of IDENTITY_COLORS set to None stays Telegram's as
        written, a reference to another key too, and verify() accepts it."""
        table = tuple((key, telegram, None if key == "historyPeer4NameFg" else on_light, on_dark)
                      for key, telegram, on_light, on_dark in patch.IDENTITY_COLORS)
        with unittest.mock.patch.object(patch, "IDENTITY_COLORS", table):
            tree, _ = self.run_patch()
        for rel, colors in ((patch.PALETTE, tree.read(patch.PALETTE)),
                            (patch.DAY_BLUE_THEME, patch.zipped_colors(tree.read_bytes(patch.DAY_BLUE_THEME), ""))):
            with self.subTest(rel=rel):
                self.assertEqual(patch.palette_values(colors)["historyPeer4NameFg"], "windowActiveTextFg")

    def test_verified_badge(self):
        """The verified badge is Pluma's accent with the colour of text on it
        in Classic and Tinted, everywhere it is drawn, and in the bases of chat
        themes and Day and Night, which take their palettes (task 118)."""
        tree, c = self.run_patch()
        day = patch.palette_values(tree.read(patch.PALETTE))
        night = {**day, **patch.palette_values(patch.night_colors(tree.read_bytes(patch.NIGHT_THEME)))}
        for i, values in enumerate((day, night)):
            self.assertEqual({key: patch.resolve(values, key) for key in patch.VERIFIED_BADGE},
                             {key: colors[i] for key, colors in patch.VERIFIED_BADGE.items()})
        self.assertEqual(set(patch.theme_tables()), set(patch.TELEGRAM_THEMES))
        for rel in patch.TELEGRAM_THEMES:
            with self.subTest(rel=rel):
                after = {**day, **patch.palette_values(patch.zipped_colors(tree.read_bytes(rel), rel))}
                i = int(patch.IDENTITY_THEMES[rel][0])
                self.assertEqual({key: patch.resolve(after, key) for key in patch.VERIFIED_BADGE},
                                 {key: colors[i] for key, colors in patch.VERIFIED_BADGE.items()})
        # The accent picker of Tinted keeps the check readable on the accent.
        self.assertIn('{ qstr("profileVerifiedCheckFg"), Pair{ cColor("9dbb9f"), cColor("ffffff") } }',
                      tree.read(patch.EMBEDDED_THEMES))
        # verify() finds another colour of the badge in either theme,
        # however the edits were made.
        damage = (
            (patch.PALETTE, lambda d: d.replace(b"\nprofileVerifiedCheckBg: windowBgActive;",
                                                b"\nprofileVerifiedCheckBg: #8a5cf5;")),
            (patch.NIGHT_THEME, lambda d: patch.night_theme(patch.night_colors(d).replace(
                "dialogsVerifiedIconFg: #131513;", "dialogsVerifiedIconFg: #ffffff;"))),
        )
        for rel, damaged in damage:
            with self.subTest(rel=rel):
                patched = tree.read_bytes(rel)
                self.assertNotEqual(damaged(patched), patched, "the damage does not apply to the patched file")
                tree.write_bytes(rel, damaged(patched))
                with self.assertRaises(patch.PatchError) as e:
                    patch.verify(tree, c)
                self.assertIn(pathlib.PurePath(rel).name, str(e.exception))
                self.assertIn("verified badge", str(e.exception))
                tree.write_bytes(rel, patched)

    def test_birthday_banner(self):
        """The banner of contacts' birthdays shows without Premium, a click
        opens the chat or a box "Birthdays" with them, and no text of it
        offers a gift."""
        tree, _ = self.run_patch()
        text = tree.read(BIRTHDAY)
        self.assertIn("\treturn session->promoSuggestions().current(kSugBirthdayContacts.utf8());\n}\n", text)
        self.assertIn("\t\t\tif (isSingle) {\n\t\t\t\tcontroller->showPeerHistory(first);\n\t\t\t} else {\n"
                      "\t\t\t\tcontroller->show(Box<PeerListBox>(\n"
                      "\t\t\t\t\tstd::make_unique<BirthdayContactsController>(\n", text)
        self.assertIn("class BirthdayContactsController final : public ContactsBoxController {\n", text)
        # Its search filters the few rows by name and sends no contacts.search.
        self.assertIn("\t: ContactsBoxController(session, nullptr)\n", text)
        self.assertIn("\t\t\t\t\t\tbox->setTitle(tr::lng_gift_subtitle_birthdays());\n"
                      "\t\t\t\t\t\tbox->addButton(tr::lng_close(), [=] {\n", text)
        self.assertIn("\t\tcontent->setHideCallback([=] {\n\t\t\tpromo->dismiss(kSugBirthdayContacts.utf8());\n"
                      "\t\t\trecompute();\n\t\t});\n", text)
        self.assertIn('#include "boxes/peer_list_controllers.h"\n', text)
        for gone in ("premiumCanBuy", "StarGift", "star_gift_box.h", "showToast", "_birthday_contact_about",
                     "_birthday_contacts_about", "_birthday_contact_dismiss"):
            self.assertNotIn(gone, text)
        # Its texts are keys of the built-in English, and none offers a gift.
        lang = {m["key"].split("#")[0]: m["value"] for m in patch.lang_entries(tree.read(patch.LANG))}
        keys = set(re.findall(r"\btr::(lng_\w+)\(", text))
        self.assertEqual(keys, {"lng_dialogs_suggestions_birthday_contact_title",
                                "lng_dialogs_suggestions_birthday_contacts_title", "lng_context_send_message",
                                "lng_gift_subtitle_birthdays", "lng_close"})
        self.assertEqual(lang["lng_context_send_message"], "Send message")
        self.assertEqual(lang["lng_gift_subtitle_birthdays"], "Birthdays")
        for key in keys:
            self.assertNotIn("gift", lang[key].lower(), key)
        # The chat it opens and the contact's profile offer no gift while
        # Premium cannot be bought.
        self.assertIn("\t\t&& !user->isBot()\n\t\t// pluma: no gift while Premium cannot be bought.\n"
                      "\t\t&& session().premiumCanBuy()\n\t\t&& ((disallowed & Type::SendHide)\n",
                      tree.read(patch.HISTORY_WIDGET))
        self.assertIn("\t\tconst auto disable = !today || !user->session().premiumCanBuy();\n",
                      tree.read(patch.PROFILE_ACTIONS))
        # The banner shows although it loads the birthdays first: upstream
        # hands a wrap made late over itself since 7.4 (deliver() of
        # TopBarSuggestionValue); the patch no longer does.
        self.assertIn("\t\t\t\t\t\tdeliver();\n", tree.read(S + "/dialogs/dialogs_top_bar_suggestion.cpp"))

    def test_premium_stickers(self):
        """Premium stickers work without Premium: the function stands at the
        gates of premium stickers alone, and custom emoji keep their lock."""
        tree, _ = self.run_patch()
        self.assertIn("\t[[nodiscard]] bool premiumPossible() const;\n\t// pluma: premium stickers, which need Premium upstream.\n"
                      "\t[[nodiscard]] bool premiumStickersAvailable() const;\n", tree.read(patch.MAIN_SESSION_H))
        self.assertIn("\nbool Session::premiumStickersAvailable() const {\n\t// pluma: for every user, Premium or not; the "
                      "server has no Premium.\n\treturn true;\n}\n", tree.read(patch.MAIN_SESSION))
        self.assertIn("\t\t|| document->session().premium()\n\t\t|| document->session().premiumStickersAvailable()) {\n"
                      "\t\treturn false;\n\t}\n\tShowStickerPreviewBox(std::move(show), document);\n", tree.read(patch.SECTION_WIDGET))
        self.assertEqual(tree.read(patch.STICKERS_LIST_WIDGET).count("&& !session().premiumStickersAvailable();\n"), 6)
        self.assertIn("\t\t_premium = premium || unlocked;\n", tree.read(patch.STICKER_SET_BOX))
        # Emoji still show the lock.
        self.assertIn(", _premiumMark(std::make_unique<StickerPremiumMark>(\n\t&session(),\n\tst::emojiPremiumLock))\n",
                      tree.read(patch.SOURCES + "/chat_helpers/emoji_list_widget.cpp"))
        self.assertNotIn("premiumStickersAvailable", tree.read(patch.SOURCES + "/chat_helpers/emoji_list_widget.cpp"))
        # Only the gates ask it.
        users = {rel for rel in tree.sources() if "premiumStickersAvailable" in tree.read(rel)}
        expected = {rel for rel, _, new, _ in patch.PREMIUM_STICKERS if "premiumStickersAvailable" in new}
        self.assertEqual(users, expected)
        self.assertIn("premiumStickersAvailable", tree.read(patch.STICKER_SET_BOX))
        for rel, old, _, count in patch.PREMIUM_STICKERS:
            with self.subTest(rel=rel, old=old[:50]):
                self.assertEqual(self.files[rel].decode("utf-8").count(old), count)

    def test_saved_tags(self):
        """The tags of Saved Messages work without Premium: savedTagsAvailable()
        takes the place of premium() at the tag gates alone, and the limit of
        tags and the custom emoji stay upstream's."""
        tree, _ = self.run_patch()
        self.assertIn("\t[[nodiscard]] bool premiumCanBuy() const;\n\t// pluma: the tags of Saved Messages, which need "
                      "Premium upstream.\n\t[[nodiscard]] bool savedTagsAvailable() const;\n",
                      tree.read(patch.MAIN_SESSION_H))
        self.assertIn("\nbool Session::savedTagsAvailable() const {\n\t// pluma: for every user, Premium or not; the "
                      "server has no Premium.\n\treturn true;\n}\n", tree.read(patch.MAIN_SESSION))
        gates = {
            patch.SECTION_WIDGET: "\tif (item->reactionsAreTags()) {\n\t\t// pluma: the tags without Premium.\n"
                                  "\t\tif (controller->session().savedTagsAvailable()) {\n\t\t\treturn false;\n\t\t}\n"
                                  "\t\tShowPremiumPreviewBox(controller, PremiumFeature::TagsForMessages);\n",
            patch.VIEW_ELEMENT: "\t\t\t\t\tif (item->history()->session().savedTagsAvailable()) {\n"
                                "\t\t\t\t\t\tconst auto tag = Data::SearchTagToQuery(id);\n",
            patch.REACTIONS_SELECTOR: "\t\t: item->history()->session().savedTagsAvailable()\n"
                                      "\t\t? TextWithEntities{ tr::lng_add_tag_about(tr::now) }\n",
            patch.SEARCH_TAGS: "\t\tstd::move(tags),\n\t\t// pluma: not Data::AmPremiumValue.\n"
                               "\t\trpl::single(owner->session().savedTagsAvailable())\n\t) | rpl::on_next([=](\n",
        }
        for rel, s in gates.items():
            with self.subTest(rel=rel):
                self.assertIn(s, tree.read(rel))
        self.assertNotIn("Data::AmPremiumValue(", tree.read(patch.SEARCH_TAGS))
        # Nothing else asks for it: no other Premium feature opens.
        users = {rel for rel in tree.sources() if "savedTagsAvailable" in tree.read(rel)}
        self.assertEqual(users, {patch.MAIN_SESSION_H, patch.MAIN_SESSION, *gates})
        for rel in gates:
            self.assertEqual(tree.read(rel).count("savedTagsAvailable()"), 1, rel)
        # Each file changes by the patch's lines alone: one premium() less,
        # and the text is upstream's otherwise.
        for rel, old, new in patch.SAVED_TAGS:
            with self.subTest(rel=rel):
                expected = self.files[rel].decode("utf-8").replace(old, new)
                for sticker_rel, sticker_old, sticker_new, _ in patch.PREMIUM_STICKERS:
                    if sticker_rel == rel:
                        expected = expected.replace(sticker_old, sticker_new)
                for link_rel, link, _ in patch.LINK_BUILDERS:  # a topic link of VIEW_ELEMENT
                    if link_rel == rel:
                        expected = expected.replace(link, link.replace("t.me", patch.LINK_HOST))
                for premium_rel, premium_old, premium_new in patch.PREMIUM_FOR_EVERYONE_EDITS:  # the star by a name
                    if premium_rel == rel:
                        expected = expected.replace(premium_old, premium_new)
                for music_rel, music_old, music_new in patch.MUSIC_SECTION_EDITS:  # the session's Music
                    if music_rel == rel:
                        expected = expected.replace(music_old, music_new)
                self.assertEqual(tree.read(rel), expected)
        # The rest stays upstream's: the server's limit of tags on a message
        # for a user without Premium, no custom emoji among the tags.
        reactions = tree.read(patch.DATA_REACTIONS)
        for s in patch.SAVED_TAGS_KEPT:
            self.assertIn(s, reactions)
        # No new text: the hint is a key the built-in English has.
        lang = {m["key"].split("#")[0]: m["value"] for m in patch.lang_entries(tree.read(patch.LANG))}
        self.assertEqual(lang["lng_add_tag_about"], "Tag this message with an emoji for quick search.")

    def test_links(self):
        """pluma.chat links beside t.me's: the expressions the app matches
        links with, read from the patched sources, and the links it builds."""
        tree, _ = self.run_patch()

        def literals(text):
            # The string literals of a C++ fragment, as the compiler joins them.
            return "".join(m.group(1).encode().decode("unicode_escape")
                           for m in re.finditer(r'"((?:[^"\\\n]|\\.)*)"', text))

        handlers = tree.read(patch.LOCAL_URL_HANDLERS)
        line = handlers[handlers.index("\tauto telegramMeMatch = "):]
        convert = re.compile(literals(line[:line.index("_q")]), re.I)
        for url, path in (("https://pluma.chat/durov", "durov"), ("pluma.chat/+AbC-d_1", "+AbC-d_1"),
                          ("HTTP://PLUMA.CHAT/c/1/2", "c/1/2"), ("https://pluma.chat/addstickers/set", "addstickers/set"),
                          ("https://t.me/durov", "durov"), ("https://www.telegram.me/durov", "durov"),
                          ("telegram.dog/+123", "+123")):
            m = convert.search(url)
            self.assertIsNotNone(m, url)
            self.assertEqual(m.group(5), path, url)
        for url in ("https://web.pluma.chat/x", "https://www.pluma.chat/x", "https://notpluma.chat/x",
                    "https://pluma.chat.example.com/x", "https://pluma.chat/", "https://example.com/pluma.chat/x"):
            self.assertIsNone(convert.search(url), url)

        # The site's own pages: the converter returns them before the line
        # above, as they are, so they open in the browser.
        start = handlers.index("QString TryConvertUrlToLocal(QString url) {\n")
        site_at = handlers.index("\tif (regex_match(u\"^(https?://)?pluma", start)
        self.assertLess(site_at, handlers.index("\tauto telegramMeMatch = ", start))
        self.assertEqual(handlers[site_at:].split("\n")[1:3], ["\t\treturn url;", "\t}"])
        site = re.compile(literals(handlers[site_at:handlers.index("_q", site_at)]), re.I)
        self.assertEqual(len(patch.SITE_PATHS), 21)
        for url in ("https://pluma.chat", "pluma.chat", "https://pluma.chat/", "https://pluma.chat/?utm=1",
                    "https://pluma.chat#top", "https://pluma.chat/iphone", "HTTPS://PLUMA.CHAT/Android/",
                    "https://pluma.chat/windows?ref=x", "https://pluma.chat/en", "https://pluma.chat/en/iphone",
                    "https://pluma.chat/dl/desktop/x.zip", "https://pluma.chat/_l/abc", "https://pluma.chat/assets/a.css",
                    "https://pluma.chat/.well-known/apple-app-site-association", "https://pluma.chat/favicon.svg",
                    "https://pluma.chat/og.png", "https://pluma.chat/apple-touch-icon.png", "https://pluma.chat/404.html",
                    "https://pluma.chat/progress.json?t=1", "https://pluma.chat/collect", "https://pluma.chat/pero#a",
                    "http://pluma.chat/ipad", "pluma.chat/mac", "pluma.chat/linux", "pluma.chat/web", "pluma.chat/app",
                    "pluma.chat/ios"):
            self.assertIsNotNone(site.search(url), url)
        for url in ("https://pluma.chat/durov", "https://pluma.chat/+AbC-d_1", "https://pluma.chat/c/1/2",
                    "https://pluma.chat/addstickers/set", "https://pluma.chat/iphoneuser", "https://pluma.chat/myapp",
                    "https://pluma.chat/en_x", "https://pluma.chat/og.pngx", "https://pluma.chat/ogxpng",
                    "https://pluma.chat/joinchat/abc", "https://pluma.chat/proxy?server=a", "https://t.me/iphone",
                    "https://www.pluma.chat/iphone", "https://web.pluma.chat/", "https://pluma.chat.example.com/",
                    "https://example.com/pluma.chat/iphone"):
            self.assertIsNone(site.search(url), url)

        types = tree.read(patch.CLICK_HANDLER_TYPES)
        start = types.index("bool IsTelegramShortLinkHost(")
        short = re.compile(literals(types[start:types.index("url.host()", start)]), re.I)
        start = types.index("DefaultWhitelistedDomains() {")
        domains = re.findall(r'u"([a-z.]+)"_q', types[start:types.index("}", start)])
        self.assertIn("pluma.chat", domains)

        start = types.index("bool HostOpensWithoutAsking(")
        under = re.search(r'!host\.endsWith\(u"([a-z.]+)"_q, Qt::CaseInsensitive\)\n\t\t&& HostInDomains\(host, domains\);',
                          types[start:]).group(1)

        def in_list(host):
            # HostInDomains: the domain itself or a name under it.
            host = host.lower()
            return any(host == d or host.endswith("." + d) for d in domains)

        def trusted(host):
            return not host.lower().endswith(under) and in_list(host)

        for host, is_short, is_trusted in (("pluma.chat", True, True), ("PLUMA.chat", True, True),
                                           ("web.pluma.chat", False, False), ("WWW.Pluma.Chat", False, False),
                                           ("evilpluma.chat", False, False),
                                           ("pluma.chat.example.com", False, False), ("t.me", True, True),
                                           ("user.t.me", True, True), ("telegram.org", False, True),
                                           ("telegra.ph", False, True), ("fragment.com", False, True),
                                           ("example.com", False, False)):
            self.assertEqual(bool(short.search(host)), is_short, host)
            self.assertEqual(trusted(host), is_trusted, host)
        # The tokens of a foreign login are stripped from the web client too.
        self.assertTrue(in_list("web.pluma.chat"))
        self.assertIn("return HostInDomains(host, DefaultWhitelistedDomains())\n", types)
        # The server's list, which names pluma.chat alone, only adds.
        self.assertIn("\tauto result = DefaultWhitelistedDomains();\n", types)
        self.assertIn("\t\t|| !HostOpensWithoutAsking(url.host(), WhitelistedDomains(my)) // pluma\n", types)
        self.assertIn("\treturn !HostOpensWithoutAsking( // pluma\n\t\turl.host(),\n", types)

        box = tree.read(S + "/boxes/connection_box.cpp")
        raw = box[box.index('R"((?:https?:'):]
        proxy = re.compile(raw[3:raw.index(')",')], re.I)
        self.assertEqual(proxy.findall("pluma.chat/proxy?server=a&port=1 and www.t.me/socks?server=b"),
                         ["pluma.chat/proxy?server=a&port=1", "www.t.me/socks?server=b"])

        # The links the app builds, and the names of invite links.
        for rel, text in ((S + "/mtproto/mtproto_config.h", 'QString internalLinksDomain = u"https://pluma.chat/"_q;\n'),
                          (S + "/boxes/language_box.cpp", 'const auto link = u"https://pluma.chat/setlanguage/"_q + row->data.id;'),
                          (S + "/history/history_item.cpp", 'u"https://pluma.chat/c/%1/%2"_q'),
                          (S + "/settings/sections/settings_information.cpp", 'return empty ? "pluma.chat/username" : label;'),
                          (S + "/boxes/peers/create_managed_bot_box.cpp", 'u"pluma.chat/"_q + full);'),
                          (S + "/boxes/choose_filter_box.cpp", 'startsWith(u"https://pluma.chat/"_q)) { // pluma\n\t\t\ttext = text.mid(19);'),
                          (S + "/boxes/peers/edit_peer_invite_links.cpp", '.replace(\n\t\tu"pluma.chat/+"_q, // pluma\n\t\tQString()\n\t);'),
                          (patch.TEXT_ENTITY, 'addOne(QString::fromLatin1("chat")); // pluma')):
            self.assertIn(text, tree.read(rel), rel)
        self.assertEqual(len("https://pluma.chat/"), 19)
        builders = {rel for rel, _, _ in patch.LINK_BUILDERS}
        for rel in builders - {S + "/boxes/peers/create_managed_bot_box.cpp"}:
            self.assertNotIn('"https://t.me/', tree.read(rel), rel)
        # Each file differs from the pinned upstream by its edits alone (and
        # by the other edits there: plm:// in place of tg://, the tags of
        # Saved Messages, the colour of QR codes, the name, "@all",
        # the texts of the server's errors, the Music section).
        for rel in patch.links_edited():
            if rel == patch.TEXT_ENTITY:
                continue  # its plm, which the brand's checks cover
            text = self.files[rel].decode("utf-8")
            edits = ([(o, n) for r, o, n in patch.LINK_HOSTS + patch.SAVED_TAGS + patch.QR_COLORS + patch.BIRTHDAY_GIFTS if r == rel]
                     + [(o, n) for r, o, n, _ in patch.PREMIUM_STICKERS if r == rel]
                     + [(o, n.replace("{name}", "Pluma")) for r, o, n, _ in patch.CODE_NAMES if r == rel]
                     + [(o, o.replace("t.me", patch.LINK_HOST)) for r, o, _ in patch.LINK_BUILDERS if r == rel]
                     + [(o, n) for r, o, n in patch.MENTION_ALL_EDITS if r == rel]
                     + [(c, patch.error_text_wrap(c)) for r, c, _ in patch.ERROR_TEXT_CALLS if r == rel]
                     + [(o, n) for r, o, n, _ in patch.ERROR_TEXT_EDITS if r == rel]
                     + [(o, n) for r, o, n in patch.MUSIC_SCHEMA_EDITS + patch.MUSIC_SECTION_EDITS if r == rel])
            for old, new in edits:
                text = text.replace(old, new)
            self.assertEqual(tree.read(rel).replace("plm://", "tg://"), text, rel)
        self.assertEqual(tree.read(patch.TEXT_ENTITY).count('addOne(QString::fromLatin1("chat"));'), 1)

    def test_site_links_are_verified(self):
        """verify() stops a converter that takes a page of the site as a
        username, or a username as a page, however the edits were made."""
        tree, c = self.run_patch()
        rel = patch.LOCAL_URL_HANDLERS
        patched = tree.read(rel)
        for old, new in (("|collect|", "|"), ("|/?([?#].*)?)$", ")$"), ("([/?#].*)?|", "(.*)?|"),
                         ("favicon\\\\.svg", "favicon.svg"), ("\t\treturn url;\n\t}\n\t// pluma: pluma.chat", "\t}\n\t// pluma: pluma.chat")):
            with self.subTest(old=old):
                self.assertEqual(patched.count(old), 1, old)
                tree.write_bytes(rel, patched.replace(old, new).encode())
                with self.assertRaises(patch.PatchError) as e:
                    patch.verify(tree, c)
                self.assertIn("local_url_handlers.cpp", str(e.exception))
                tree.write_bytes(rel, patched.encode())
        # The check sits after the converter's other edits too: moved below
        # the line that takes pluma.chat as the app's, it stops the patch.
        line = patched[patched.index("\t// pluma: the pages of the site"):patched.index("\t// pluma: pluma.chat links are internal")]
        moved = patched.replace(line, "")
        at = moved.index("\tif (telegramMeMatch) {\n")
        tree.write_bytes(rel, (moved[:at] + line + moved[at:]).encode())
        with self.assertRaises(patch.PatchError):
            patch.verify(tree, c)
        tree.write_bytes(rel, patched.encode())
        patch.verify(tree, c)

    def test_help_and_gift_links(self):
        """plm://settings/faq, /ask-question and /features have no route, and
        the links to the gift box ask whether Premium can be bought; a new
        way to either stops the patch."""
        tree, c = self.run_patch()
        text = tree.read(patch.DEEP_LINKS_SETTINGS)
        for gone in ('u"faq"_q', 'u"ask-question"_q', 'u"features"_q', "ShowFaq", "OpenFaq(", "OpenFeatures(",
                     "OpenAskQuestionConfirm("):
            self.assertNotIn(gone, text)
        self.assertEqual(len(re.findall(
            r"if \(!ctx\.controller->session\(\)\.premiumCanBuy\(\)\) \{\n\t\t\t\treturn Result::Unsupported;\n\t\t\t\}\n"
            r"\t\t\tUi::(?:ChooseStarGiftRecipient|ShowStarGiftBox)\(", text)), 2)
        handlers = tree.read(patch.LOCAL_URL_HANDLERS)
        self.assertIn("\tif (!controller || !controller->session().premiumCanBuy()) {\n\t\treturn false;\n\t}\n"
                      "\tUi::ChooseStarGiftRecipient(controller);\n", handlers)
        route = 'router.add(u"settings"_q, {\n\t\t.path = u"saved-messages"_q,\n'
        self.assertIn(route, text)
        for added, what in (("\t\t::Settings::OpenFaq(nullptr);\n", "FAQ"),
                            ("\t\tUi::ShowStarGiftBox(ctx.controller, ctx.controller->session().user());\n", "gift")):
            with self.subTest(what=what):
                tree.write(patch.DEEP_LINKS_SETTINGS, text.replace("\t" + route, added + "\t" + route, 1))
                with self.assertRaises(patch.PatchError) as e:
                    patch.verify(tree, c)
                self.assertIn("deep_links_settings.cpp", str(e.exception))

    def test_login_code_screens(self):
        """The screens of the login code (task 076): Pluma's texts naming
        the real Telegram, kept by key and exact value; one tg:// link, to
        Telegram's settings; no Fragment screen. Each check stops a tree
        that lacks what it checks."""
        tree, c = self.run_patch()
        lang = tree.read(patch.LANG)
        self.assertIn('"lng_intro_fragment_button" = "Open Fragment";\n"lng_pluma_code_telegram_title" = "Check Telegram";\n',
                      lang)
        self.assertIn('"lng_pluma_code_failed_about" = "The code for **{phone_number}** didn\'t reach your Telegram. '
                      'Let Telegram find you by your number: **Settings \u2192 Privacy and Security \u2192 Phone Number '
                      '\u2192 Who can find me by my number? \u2192 Everybody**.\\n\\nNo Telegram? Ask the administrator '
                      'for the code and enter it here.";\n', lang)
        self.assertIn('"lng_pluma_code_resend_in" = "Send again in {time}";\n', lang)
        code = tree.read(patch.INTRO_CODE)
        self.assertEqual(code.count("tg://"), 1)
        self.assertIn('\t\tFile::OpenUrl(u"tg://settings/phone_privacy"_q);\n', code)
        self.assertNotIn("introFragmentButton", code)
        self.assertNotIn("getData()->codeByTelegram = false;", code)
        self.assertIn("\t\tgetData()->codeUndelivered = true; // pluma\n", tree.read(patch.INTRO_STEP))

        def stops(rel, text, where):
            tree.write(rel, text)
            with self.assertRaises(patch.PatchError) as e:
                patch.verify(tree, c)
            self.assertIn(where, str(e.exception))
            tree.write(rel, patched)

        # The texts: renamed, renamed and changed, lost, or a new one naming
        # Telegram beside them.
        patched = lang
        failed = '"lng_pluma_code_failed_title" = "Code didn\'t reach Telegram";\n'
        stops(patch.LANG, lang.replace(failed, failed.replace("Telegram", "Pluma")), "lng_pluma_code_failed_title")
        stops(patch.LANG, lang.replace(failed, failed.replace("reach", "get to")), "lng_pluma_code_failed_title")
        stops(patch.LANG, lang.replace(failed, ""), "lng_pluma_code_failed_title")
        stops(patch.LANG, lang.replace(failed, failed + '"lng_pluma_code_other" = "Open Telegram";\n'),
              "lng_pluma_code_other")
        # The code: another tg:// link, or none; an edit or a function undone.
        patched = code
        stops(patch.INTRO_CODE, code.replace("File::OpenUrl(getData()->codeByFragmentUrl);",
                                             'File::OpenUrl(u"tg://resolve?domain=x"_q);'), "intro_code.cpp")
        stops(patch.INTRO_CODE, code.replace(patch.TELEGRAM_SETTINGS_LINK, 'u"tg://settings"_q'), "intro_code.cpp")
        stops(patch.INTRO_CODE, code.replace(patch.TELEGRAM_SETTINGS_LINK, 'u"plm://settings/phone_privacy"_q'),
              "intro_code.cpp")
        for rel, old, new in patch.LOGIN_CODE_EDITS:
            with self.subTest(rel=rel, new=new[:60]):
                patched = tree.read(rel)
                stops(rel, patched.replace(new, old), pathlib.PurePath(rel).name)
        patched = code
        for head, body, _ in patch.LOGIN_CODE_BODIES:
            with self.subTest(head=head):
                stops(patch.INTRO_CODE, code.replace(body, "\t_code->requestCode();"), "intro_code.cpp")
        patch.verify(tree, c)

    def test_login_code_screens_layout(self):
        """The description of the screens of task 076 moves the content
        under it by what it has over upstream's three lines, the native
        screens not at all; the content rises and the window keeps its
        height so that the next button and the language link stay in view;
        the button and the slide follow the description."""
        tree, _ = self.run_patch()
        S = patch.SOURCES

        def body(rel, head):
            text = tree.read(rel)
            start = text.index(head)
            return text[start:text.index("\n}\n", start)]

        code = tree.read(patch.INTRO_CODE)
        self.assertIn("\t\tconst auto room = st::introDescription.style.lineHeight * 3;\n"
                      "\t\tsetContentShift((mode == Mode::Telegram || mode == Mode::Undelivered)\n"
                      "\t\t\t? std::max(height - room, 0)\n\t\t\t: 0);\n", code)
        self.assertNotIn("introLinkTop;\n\t\tsetContentShift", code)
        top = body(patch.INTRO_STEP, "int Step::contentTop() const {\n")
        self.assertLess(top.index("height() - st::introNextTop - shift - ContentBelowNextTop());"),
                        top.index("accumulate_max(result, st::introStepTopMin);"))
        shift = body(patch.INTRO_STEP, "void Step::setContentShift(int shift) { // pluma\n")
        self.assertIn("_contentShiftAnimation.start(", shift)
        self.assertIn("st::introStepTopMin\n\t\t\t+ st::introNextTop\n\t\t\t+ shift\n\t\t\t+ ContentBelowNextTop())",
                      shift)
        # The slide shows the whole of both steps.
        step = tree.read(patch.INTRO_STEP)
        self.assertIn("\t\tauto rightSnapshot = prepareSlideAnimation(_slideTop, _slideHeight);\n", step)
        self.assertIn("\t\t\t[=] { update(0, _slideTop, width(), _slideHeight); }, // pluma\n", step)
        self.assertNotIn("st::introStepWidth, st::introStepHeight));", step)
        # The next button moves with the slide and with the description.
        widget = tree.read(patch.INTRO_WIDGET)
        self.assertIn("\t\t_nextMoveAnimation.start(\n", body(patch.INTRO_WIDGET, "void Widget::historyMove("))
        self.assertIn("\t\tshown * _nextMoveAnimation.value(1.)); // pluma\n", widget)
        self.assertIn("\t\t\t_requiredHeight = height;\n", body(patch.INTRO_WIDGET, "void Widget::setupStep() {\n"))
        # The window keeps the height the intro needs, and drops it with it.
        self.assertIn("\t\t+ st::windowMinHeight\n\t\t+ bodyMinHeightAdd(); // pluma",
                      body(S + "/window/main_window.cpp", "int MainWindow::computeMinHeight() const {\n"))
        main = tree.read(S + "/mainwindow.cpp")
        self.assertIn("\t\t? std::max(_intro->requiredHeight() - st::windowMinHeight, 0)\n", main)
        self.assertIn("\t\trecountGeometryConstraints();\n",
                      body(S + "/mainwindow.cpp", "void MainWindow::setupIntro("))
        self.assertIn("\t\tsetMinimumSize(QSize(computeMinWidth(), computeMinHeight()));\n",
                      body(S + "/mainwindow.cpp", "void MainWindow::clearWidgetsHook() {\n"))

    def test_login_code_screens_resend(self):
        """The answers of auth.resendCode on the screens of task 076: the
        countdown of FLOOD_WAIT, the administrator when nothing more can be
        sent, the phone entry when the code expired; no link while a request
        is on its way or the step slides."""
        tree, _ = self.run_patch()
        code = tree.read(patch.INTRO_CODE)
        start = code.index("void CodeWidget::noTelegramCodeFail(")
        fail = code[start:code.index("\n}\n", start)]
        # The state first, then the row, then what may leave the step.
        order = ["_resendFloodUntil = crl::now() + seconds * crl::time(1000);",
                 "getData()->codeResendable = false;",
                 "updateCallText();",
                 "showCodeError(tr::lng_flood_error());",
                 "showAdministratorBox(); // pluma",
                 "goBack();"]
        self.assertEqual([fail.index(s) for s in order], sorted(fail.index(s) for s in order))
        self.assertNotIn('error.type() != u"SEND_CODE_UNAVAILABLE"_q', fail)
        start = code.index("void CodeWidget::updateCallText() {\n")
        row = code[start:code.index("\n}\n", start)]
        self.assertIn("\t\t\t_resendFloodUntil);\n", row)
        self.assertIn("\t\t_noTelegramCode->setVisible(text.isEmpty() && !animating());\n", row)
        self.assertIn("\t\t\t? tr::lng_pluma_code_sending(tr::now)\n", row)
        self.assertEqual(code.count("\t\tshowAdministratorBox();\n"), 1)
        self.assertEqual(code.count("Ui::MakeInformBox({\n\t\t.text = tr::lng_pluma_code_admin_text(),"), 1)

    def test_service_account(self):
        """The service account (task 080): "service account" in place of a
        last seen, for user.support and for a service user, under
        Telegram's key, which nothing else uses; no source is edited."""
        tree, _ = self.run_patch()
        lang = tree.read(patch.LANG)
        self.assertIn('"lng_status_service_notifications" = "service notifications";\n'
                      '"lng_status_support" = "service account";\n"lng_status_bot" = "bot";\n', lang)
        self.assertNotIn('= "support";', lang)
        self.assertEqual(tree.read_bytes(patch.PEER_VALUES), self.files[patch.PEER_VALUES])
        values = tree.read(patch.PEER_VALUES)
        special = values[values.index("std::optional<QString> OnlineTextSpecial("):
                         values.index("std::optional<QString> OnlineTextCommon(")]
        for s in patch.SERVICE_ACCOUNT_USES:
            self.assertEqual(special.count(s), 1)
        # Another place that says the key stops the check.
        other = S + "/history/view/history_view_top_bar_widget.cpp"
        self.written.add(other)
        tree.write(other, tree.read(other) + "// tr::lng_status_support(tr::now)\n")
        with self.assertRaisesRegex(patch.PatchError, "history_view_top_bar_widget.cpp: another use of lng_status_support"):
            patch.verify_service_account(tree)

    def test_news_and_speech(self):
        """News shows only when the app config says so; voice messages are
        recognised on the device unless the user chose the cloud."""
        tree, _ = self.run_patch()
        self.assertIn('u"news_feed"_q,\n\t\tu"disabled"_q);', tree.read(patch.NEWS_FEED))
        self.assertIn("readPref<bool>(kVoiceCloudKey, false);", tree.read(patch.SPEECH_SETTINGS))
        lang = tree.read(patch.LANG)
        self.assertIn('"lng_dictation_info_private_text" = "Transcription is done on your device.";\n', lang)
        self.assertIn('"lng_dictation_info_models_title" = "Models by Telegram";\n', lang)
        # Every entry of News asks NewsAvailable.
        for rel in ("/window/window_main_menu.cpp", "/window/window_session_controller.cpp"):
            self.assertIn("Api::NewsAvailable", tree.read(S + rel))
        # Another reader of either stops the check.
        for rel, s, message in (("/window/window_main_menu.cpp", 'u"news_feed"_q', "news_feed"),
                                ("/api/api_transcribes.cpp", "kVoiceCloudKey", "the device and the cloud")):
            self.written.add(S + rel)
            text = tree.read(S + rel)
            tree.write(S + rel, text + f"// {s}\n")
            with self.assertRaisesRegex(patch.PatchError, message):
                patch.verify_news_and_speech(tree)
            tree.write(S + rel, text)
        patch.verify_news_and_speech(tree)

    def test_group_calls_e2e(self):
        """Every group call is end to end (task 094): a chat's call takes the
        encryption of a conference, never as a channel, and no RTMP or live
        story is left."""
        tree, _ = self.run_patch()
        call = tree.read(patch.GROUP_CALL)
        self.assertIn("bool GroupCall::e2e() const {\n", call)
        self.assertIn("\treturn conference() || !videoStream();\n}\n", call)
        # The key is made for a chat's call in the constructor, and again for
        # each join once the old key went to the server.
        self.assertIn("\t} else if (e2e()) {\n\t\t// pluma: a call of a group or a channel takes the encryption of a\n"
                      "\t\t// conference (task 094).\n\t\tinitConferenceE2E();\n\t}\n", call)
        self.assertIn("\tif (_e2eKeySent && e2e()) {\n\t\tinitConferenceE2E();\n\t}\n"
                      "\t_joinState.action = JoinAction::Joining;\n", call)
        # Every join of a chat's call asks for the last block first.
        self.assertIn("\t\t\t\t&& !(_sharedCall && _sharedCall->blockchainMayBeEmpty())\n"
                      "\t\t\t\t&& !_e2e->hasLastBlock0()) {\n\t\t\t\trefreshLastBlockAndJoin();\n", call)
        # public_key and block go with every join of an end-to-end call: upstream's
        # condition, on the _e2e every such call has.
        self.assertIn("| (_e2e ? (Flag::f_public_key | Flag::f_block) : Flag());\n", call)
        # A failing key counts once against the limit of rejoins, however
        # many blocks of a batch fail with it; every rejoin with a new key
        # goes by the rules of ADR 0060 §5: at most 3 in 5 minutes, after 0, 2
        # and 5 seconds plus up to 1 at random, then the call ends.
        self.assertIn("\t_e2e->failures() | rpl::take(1) | rpl::on_next([=] {\n"
                      "\t\tcrl::on_main(this, [=] {\n\t\t\tscheduleE2ERejoin(u\"Got failure\"_q);\n", call)
        self.assertNotIn("TdE2E: Got failure, scheduling rejoin!", call)
        self.assertIn("\tif (index >= kE2ERejoinsLimit) {\n", call)
        self.assertIn("\tconst auto delay = kE2ERejoinDelays[index]\n"
                      "\t\t+ base::RandomIndex(int(kE2ERejoinJitter) + 1);\n", call)
        for name, value in patch.E2E_REJOIN_RULES.items():
            self.assertRegex(call, rf"\nconstexpr [\w:]+ {re.escape(name)} = {re.escape(value)};\n")
        # GROUPCALL_FORBIDDEN on a write to the chain or a poll of it, a
        # chain lagging behind the server and frames no one decrypts are
        # reasons for one.
        self.assertEqual(call.count("scheduleE2ERejoin(type); // pluma: task 094\n"), 2)
        self.assertEqual(call.count("scheduleE2ERejoin(error.type()); // pluma: task 094\n"), 1)
        self.assertIn("\tif (lagging && now - lagging > kE2ELaggingPeriod) {\n", call)
        self.assertIn("\t\t&& now - frames.failingSince >= kE2EUndecryptablePeriod\n", call)
        # A refused join counts against the limit only on the same last block
        # as the refusal before it: while the chain moves, a hundred joins.
        self.assertIn("\t\t\tif (_e2eChainRefusedOn != _e2eChainBlock) {\n\t\t\t\t_e2eChainRetries = 0;\n\t\t\t}\n"
                      "\t\t\t_e2eChainRefusedOn = _e2eChainBlock;\n"
                      "\t\t\tif (++_e2eChainRetries < kE2EChainRetries\n"
                      "\t\t\t\t&& ++_e2eChainAttempts < kE2EChainAttempts) {\n"
                      "\t\t\t\trefreshLastBlockAndJoin();\n", call)
        self.assertIn("\t\t_e2e->refreshLastBlock0({});\n\t\t_e2eChainBlock = QByteArray(); // pluma: task 094\n", call)
        self.assertIn("\t\t\t\t_e2e->refreshLastBlock0(TdE2E::Block{ blocks.back().v });\n"
                      "\t\t\t\t_e2eChainBlock = blocks.back().v; // pluma: task 094\n", call)
        self.assertIn("\t\t_e2eChainRetries = 0;\n\t\t_e2eChainAttempts = 0;\n"
                      "\t\t_e2eChainRefusedOn = std::nullopt;\n", call)
        self.assertNotIn("<= kE2EChainRetries", call)
        self.assertNotIn('value("stream")', call)
        self.assertNotIn("f_rtmp_stream", call)
        # The report goes every 5 seconds from each join, which numbers it
        # from 1 again, over the data channel of the main connection while it
        # is open.
        self.assertIn("\t\t_e2eEncryptDecrypt->reset();\n\t\t}\n"
                      "\t\t_e2eStatusTimer.setCallback([=] { sendE2EStatus(); });\n"
                      "\t\t_e2eStatusTimer.callEach(kE2EStatusPeriod);\n", call)
        self.assertIn("\t_instance->sendE2EStatus([=] {\n", call)
        self.assertIn("    void sendE2EStatus(std::function<std::string()> makeReport);\n",
                      tree.read(patch.TGCALLS_GROUP_H))
        group = tree.read(patch.TGCALLS_GROUP)
        self.assertIn("        if (!_isDataChannelOpen) {\n            return;\n        }\n"
                      "        auto report = makeReport();\n", group)
        # No recording.
        menu = tree.read(patch.GROUP_CALL_MENU)
        self.assertIn("\tconst auto addEditRecording = false;\n", menu)
        self.assertEqual(self.files[patch.GROUP_CALL_MENU].decode("utf-8").count("addEditRecording"), 2)
        self.assertEqual(menu.count("addEditRecording"), 2)
        # Data::GroupCall tracks who left the chain for a chat's call too.
        data = tree.read(patch.DATA_GROUP_CALL)
        self.assertIn("\tif (!_videoStream) {\n\t\t_participantUpdates.events(\n", data)
        # The emoji of the key in the list of participants.
        self.assertIn(", _fingerprint(call->e2e() // pluma: task 094\n", tree.read(patch.GROUP_CALL_MEMBERS))
        # Only the user joins.
        join_as = tree.read(patch.CHOOSE_JOIN_AS)
        self.assertIn("\tlist = { not_null<PeerData*>(self) };\n", join_as)
        self.assertNotIn(".joinAs = peer }", join_as)
        # No RTMP and no live stories.
        self.assertNotIn("lng_menu_start_group_call_with", tree.read(patch.PEER_MENU))
        self.assertNotIn("calls_group_rtmp", tree.read(patch.CMAKE_APP))
        self.assertNotIn("MTPphone_GetGroupCallStreamRtmpUrl", tree.read(patch.GROUP_CALL_SETTINGS))
        self.assertNotIn("GroupCallOrigin::VideoStream", tree.read(patch.DATA_STORIES))
        self.assertIn('"lng_pluma_group_call_e2e_failed" = "The encryption of this call keeps failing, so you left it. '
                      'Join it again.";\n', tree.read(patch.LANG))
        # The report holds the fields of E2E_STATUS_FIELDS and no other.
        api = tree.read(patch.TDE2E_API)
        report = api[api.index("QByteArray StatusReport("):]
        report = report[:report.index("\n}\n")]
        self.assertEqual(set(re.findall(r'u"(\w+)"_q', report)) - {"PlumaE2EStatus"},
                         set(patch.E2E_STATUS_FIELDS) | set(patch.E2E_STATUS_SENDER_FIELDS))
        self.assertIn('{ u"colibriClass"_q, u"PlumaE2EStatus"_q },', report)
        for name, value in patch.E2E_STATUS_LIMITS.items():
            self.assertIn(f"\nconstexpr auto {name} = {value};\n", api)
        # Counters since the last report: takeFrames() clears them, but the
        # epochs of the last frame encrypted and when each sender was last
        # decrypted.
        take = api[api.index("auto EncryptDecrypt::takeFrames() -> Frames {\n"):]
        take = take[:take.index("\n}\n")]
        self.assertEqual(re.findall(r"_frames\.(\w+)\.clear\(\)|_frames\.(\w+) = 0;", take),
                         [("senders", ""), ("decryptEpochs", ""), ("unknownEpochs", ""), ("", "encrypted"),
                          ("", "encryptFailed")])

    def test_group_calls_e2e_changes_nothing_else(self):
        """Every file differs from the patch without task 094 by the edits of
        task 094 alone."""
        # Without the keys of task 118 in either run: one of them replaces
        # a text an edit of task 094 keeps, and the check of the texts of
        # errors finds the code that text showed.
        polish = (unittest.mock.patch.object(patch, "ui_polish"),
                  unittest.mock.patch.object(patch, "verify_ui_polish"),
                  unittest.mock.patch.object(patch, "verify_error_texts"))
        with unittest.mock.patch.object(patch, "group_calls_e2e"), \
                unittest.mock.patch.object(patch, "verify_group_calls_e2e"), polish[0], polish[1], polish[2]:
            self.run_patch()
        names = sorted(set(self.files) | self.written)
        before = {rel: (self.root / rel).read_bytes() for rel in names if (self.root / rel).is_file()}
        self.tearDown()
        with polish[0], polish[1], polish[2]:
            self.run_patch()
        after = {rel: (self.root / rel).read_bytes() for rel in names if (self.root / rel).is_file()}
        self.assertEqual(set(before), set(after))
        expected = dict(before)
        for rel in patch.group_calls_e2e_edited():
            text = before[rel].decode("utf-8")
            for r, old, new in patch.GROUP_CALLS_E2E_EDITS:
                if r == rel:
                    text = text.replace(old, new)
            for r, head, tail, block, _ in patch.GROUP_CALLS_E2E_SPANS:
                if r == rel:
                    start = text.index(head)
                    text = text[:start] + block + text[text.index(tail, start) + len(tail):]
            if rel == patch.LANG:
                text = text.replace(patch.GROUP_CALLS_E2E_STRINGS_AFTER,
                                    patch.GROUP_CALLS_E2E_STRINGS_AFTER + patch.group_calls_e2e_strings())
            expected[rel] = text.encode("utf-8")
        changed = sorted(rel for rel in names if before.get(rel) != after.get(rel))
        self.assertEqual(changed, sorted(patch.group_calls_e2e_edited()))
        for rel in changed:
            self.assertEqual(after[rel], expected[rel], rel)

    def test_group_calls_e2e_is_verified(self):
        """verify() stops a tree where an edit of task 094 is undone, a new
        place checks what it decides, or another way leads into a group call
        that is not end to end."""
        tree, c = self.run_patch()
        patch.verify_group_calls_e2e(tree)

        def stops(rel, text, message):
            patched = tree.read(rel)
            self.written.add(rel)
            tree.write(rel, text(patched))
            try:
                with self.assertRaisesRegex(patch.PatchError, re.escape(pathlib.PurePath(rel).name) + ".*" + message):
                    patch.verify_group_calls_e2e(tree)
            finally:
                tree.write(rel, patched)

        for i, (rel, old, new) in enumerate(patch.GROUP_CALLS_E2E_EDITS):
            with self.subTest(edit=i):
                if new:
                    stops(rel, lambda t: t.replace(new, old), "task 094")
                else:
                    stops(rel, lambda t: t + old, "task 094")
        for rel, head, _, _, _ in patch.GROUP_CALLS_E2E_SPANS:
            with self.subTest(span=rel):
                stops(rel, lambda t: t + head, "still there")
        for rel, s, _ in patch.GROUP_CALLS_E2E_GUARDS:
            with self.subTest(guard=s):
                stops(rel, lambda t: t + s + "\n", "another place decides")
        other = S + "/calls/calls_top_bar.cpp"
        for s in patch.GROUP_CALLS_E2E_SOURCES:
            with self.subTest(source=s):
                stops(other, lambda t: t + "// " + s + "\n", "another way into a group call")
        # A field more in the report, even with the edit that makes it.
        i, (rel, old, new) = next((i, e) for i, e in enumerate(patch.GROUP_CALLS_E2E_EDITS)
                                  if e[0] == patch.TDE2E_API and "QByteArray StatusReport(" in e[2])
        more = new.replace('\t\t\t{ u"senders"_q, list },\n', '\t\t\t{ u"senders"_q, list },\n\t\t\t{ u"nonce"_q, 0 },\n')
        self.assertNotEqual(more, new)
        edits = patch.GROUP_CALLS_E2E_EDITS[:i] + ((rel, old, more),) + patch.GROUP_CALLS_E2E_EDITS[i + 1:]
        with self.subTest(report="a field more"), unittest.mock.patch.object(patch, "GROUP_CALLS_E2E_EDITS", edits):
            stops(patch.TDE2E_API, lambda t: t.replace(new, more), "E2E_STATUS_FIELDS")
        with self.subTest(cmake="rtmp"):
            stops(patch.CMAKE_APP, lambda t: t + "    calls/group/calls_group_rtmp.cpp\n", "RTMP stream")
        # A limit of the report or a rule of a rejoin other than ADR 0060's,
        # even with the edit that makes it.
        for rel, old_value, new_value in ((patch.TDE2E_API, "constexpr auto kStatusMaxSenders = 100;\n",
                                           "constexpr auto kStatusMaxSenders = 128;\n"),
                                          (patch.GROUP_CALL, "constexpr auto kE2ERejoinsLimit = 3;\n",
                                           "constexpr auto kE2ERejoinsLimit = 5;\n")):
            i, (r, old, new) = next((i, e) for i, e in enumerate(patch.GROUP_CALLS_E2E_EDITS)
                                    if e[0] == rel and old_value in e[2])
            other = new.replace(old_value, new_value)
            edits = patch.GROUP_CALLS_E2E_EDITS[:i] + ((r, old, other),) + patch.GROUP_CALLS_E2E_EDITS[i + 1:]
            with self.subTest(limit=new_value), unittest.mock.patch.object(patch, "GROUP_CALLS_E2E_EDITS", edits):
                stops(rel, lambda t: t.replace(new, other), "ADR 0060")
        patch.verify(tree, c)

    def test_call_colors(self):
        """The colours of calls are Pluma's (task 094): the call palette in
        every theme, the gradients of the one-to-one call by its state and
        the volume of a member."""
        tree, _ = self.run_patch()
        day = patch.palette_values(tree.read(patch.PALETTE))
        themes = {patch.PALETTE: day,
                  patch.NIGHT_THEME: {**day, **patch.palette_values(patch.night_colors(tree.read_bytes(patch.NIGHT_THEME)))}}
        for rel in patch.TELEGRAM_THEMES:
            themes[rel] = {**day, **patch.palette_values(patch.zipped_colors(tree.read_bytes(rel), rel))}
        for where, values in themes.items():
            for key, _, pluma in patch.CALL_COLORS:
                with self.subTest(theme=where, key=key):
                    self.assertEqual(patch.resolve(values, key), pluma)
        # Telegram's values were there before: in Classic, and in the themes
        # that set the key (Telegram's Night answers in blue).
        before = patch.palette_values(self.files[patch.PALETTE].decode("utf-8"))
        for key, telegram, _ in patch.CALL_COLORS:
            self.assertEqual(before.get(key), telegram, key)
        night = patch.palette_values(patch.night_colors(self.files[patch.NIGHT_THEME]))
        self.assertEqual(night["callAnswerBg"], "#488fc9")
        self.assertEqual(night["callBg"], "#14191ff5")
        # The one-to-one call: the gradient of its state where upstream
        # filled callBgOpaque, chosen as Telegram's iOS app chooses it.
        background = tree.read(patch.PANEL_BACKGROUND)
        self.assertNotIn("p.fillRect(rect, st::callBgOpaque);", background)
        self.assertIn("\tconst auto colors = own ? _colors->bg : StateColors(_state);\n", background)
        for state in ("Connecting", "Connected", "Weak"):
            for i in range(1, 5):
                self.assertEqual(background.count(f"st::callBg{state}{i}->c"), 1, (state, i))
        self.assertIn("\t\t_background->setState((state != State::Established)\n"
                      "\t\t\t? BackgroundState::Connecting\n\t\t\t: (bars == 0)\n"
                      "\t\t\t? BackgroundState::WeakSignal\n\t\t\t: BackgroundState::Connected);\n",
                      tree.read(patch.CALLS_PANEL))
        volume = tree.read(patch.VOLUME_ITEM)
        for color in ("0xB97A55", "0xA86B4C", "0x7FA082", "0x9DBB9F"):
            self.assertIn(f"Ui::ColorFromSerialized({color}),", volume)

    def test_call_colors_change_nothing_else(self):
        """Every file differs from the patch without Pluma's colours of calls
        by those colours alone."""
        # Without them the call palette is Telegram's blue, which
        # verify_brand() stops too.
        with unittest.mock.patch.object(patch, "call_colors"), \
                unittest.mock.patch.object(patch, "verify_call_colors"), \
                unittest.mock.patch.object(patch, "verify_brand"):
            self.run_patch()
        names = sorted(set(self.files) | self.written)
        before = {rel: (self.root / rel).read_bytes() for rel in names if (self.root / rel).is_file()}
        self.tearDown()
        self.run_patch()
        after = {rel: (self.root / rel).read_bytes() for rel in names if (self.root / rel).is_file()}
        changed = sorted(rel for rel in names if before.get(rel) != after.get(rel))
        pluma = {key: value for key, _, value in patch.CALL_COLORS}

        def colors(rel, data):
            return patch.palette_values(patch.night_colors(data) if rel == patch.NIGHT_THEME
                                        else patch.zipped_colors(data, rel))
        # The themes that set a key of calls; Day (day-blue) sets none.
        themes = [rel for rel in (patch.NIGHT_THEME, *patch.TELEGRAM_THEMES)
                  if any(pluma.get(key, value) != value for key, value in colors(rel, before[rel]).items())]
        self.assertNotIn(patch.DAY_BLUE_THEME, themes)
        self.assertEqual(changed, sorted(patch.call_colors_edited() + tuple(themes)))
        for rel in patch.call_colors_edited():
            text = before[rel].decode("utf-8")
            if rel == patch.PALETTE:
                text = patch.recolor(text, patch.call_colors_table(), rel)
            for r, old, new in patch.CALL_COLORS_EDITS:
                if r == rel:
                    text = text.replace(old, new)
            self.assertEqual(after[rel].decode("utf-8"), text, rel)
        # The themes differ in the keys of calls they set, nothing else.
        for rel in themes:
            old, new = colors(rel, before[rel]), colors(rel, after[rel])
            self.assertEqual(set(old), set(new), rel)
            self.assertEqual({key for key in old if old[key] != new[key]},
                             {key for key in old if key in pluma and old[key] != pluma[key]}, rel)

    def test_call_colors_are_verified(self):
        """verify() stops Telegram's colour of calls in any theme or source of
        calls, a colour of calls not in CALL_COLORS, and an edit undone."""
        tree, c = self.run_patch()
        patch.verify_call_colors(tree)

        def stops(rel, change, message):
            self.written.add(rel)
            data = tree.read_bytes(rel)
            tree.write_bytes(rel, change(data))
            try:
                with self.assertRaisesRegex(patch.PatchError, re.escape(pathlib.PurePath(rel).name) + ".*" + message):
                    patch.verify_call_colors(tree)
            finally:
                tree.write_bytes(rel, data)

        def text(f):
            return lambda data: f(data.decode("utf-8")).encode("utf-8")

        stops(patch.PALETTE, text(lambda t: t.replace("\ngroupCallBg: #2c3a2d;", "\ngroupCallBg: #1a2026;")),
              "groupCallBg of calls is #1a2026")
        stops(patch.PALETTE, text(lambda t: t.replace("\ncallBgWeak2: #a86b4c;", "\ncallBgWeak2: #f09536;")),
              "callBgWeak2")
        stops(patch.PALETTE, text(lambda t: t.replace("\ngroupCallMembersFg: #ffffff;", "\ngroupCallMembersFg: #61c0ff;")),
              "groupCallMembersFg of calls is #61c0ff, not a colour of CALL_COLORS")
        # A grey with Telegram's blue cast (task 118).
        stops(patch.PALETTE, text(lambda t: t.replace("\ngroupCallMembersFg: #ffffff;", "\ngroupCallMembersFg: #91979e;")),
              "groupCallMembersFg of calls is #91979e, not a colour of CALL_COLORS")
        stops(patch.PALETTE, text(lambda t: t + "groupCallSpeaking: #8deb90;\n"), "groupCallSpeaking")
        stops(patch.NIGHT_THEME, lambda data: patch.night_theme(patch.night_colors(data) + "callAnswerBg: #488fc9;\n"),
              "callAnswerBg of calls is #488fc9")
        base = patch.DAY_BASE_THEME
        self.assertIn("\ngroupCallLive1: #6f8f72;", patch.zipped_colors(tree.read_bytes(base), base))
        stops(base, lambda data: patch.with_colors(data, patch.zipped_colors(data, base).replace(
            "\ngroupCallLive1: #6f8f72;", "\ngroupCallLive1: #0dcc39;")), "groupCallLive1")
        for rel, old, new in patch.CALL_COLORS_EDITS:
            with self.subTest(edit=new[:60]):
                stops(rel, text(lambda t: t.replace(new, old)), "task 094")
        for rel, hex_ in ((S + "/calls/calls_top_bar.cpp", "0x568FD6"), (S + "/calls/group/calls_group_panel.cpp", "#7664da"),
                          (S + "/calls/calls.style", "#0992ef"), (S + "/ui/controls/call_mute_button.cpp", "0xf66464")):
            with self.subTest(source=rel):
                stops(rel, text(lambda t: t + f"// {hex_}\n"), "Telegram's colour of calls")
        patch.verify(tree, c)

    def test_cdn_https(self):
        tree, c = self.run_patch()
        self.assertIsNone(c.dev_cdn_http)
        header, source = tree.read(patch.CDN_HTTPS_H), tree.read(patch.CDN_HTTPS)
        self.assertEqual(header, patch.CDN_HTTPS_HEADER)
        self.assertEqual(source, patch.cdn_https_source(None))
        # The token of the server (ADR 0071): "PLH1", 32 bytes of id, 4 of
        # expiry, the address; https:// alone in a build for the real server.
        self.assertIn('constexpr auto kTokenTag = "PLH1";\n', source)
        self.assertIn("constexpr auto kTokenHeaderSize = 4 + 32 + 4;\n", source)
        self.assertIn('\tif (result.startsWith(u"https://"_q)) {\n\t\treturn result;\n\t}\n\treturn QString();\n', source)
        self.assertNotIn("http://", source.replace("https://", ""))
        self.assertNotIn(patch.CDN_HTTPS_DEV_MARK.strip(), source)
        # The contract of the clients: one range a request, 206 alone, no
        # cache, no redirects, the timeouts, one retry, the pause.
        for s in ('u"bytes=%1-%2"_q', 'u"bytes %1-%2/%3"_q', '"Accept-Encoding", "identity"', '"User-Agent", "Pluma"',
                  "QNetworkRequest::AlwaysNetwork", "QNetworkRequest::ManualRedirectPolicy",
                  "constexpr auto kSendTimeout = 5 * crl::time(1000);",
                  "constexpr auto kSilenceTimeout = 10 * crl::time(1000);",
                  "constexpr auto kRequestTimeout = 30 * crl::time(1000);",
                  "constexpr auto kRetryDelayMin = crl::time(300);", "constexpr auto kRetryDelayMax = crl::time(800);",
                  "constexpr auto kPauseAfterFailures = 3;", "constexpr auto kPause = 10 * 60 * crl::time(1000);",
                  "(code == 403 || code == 410)", "code != 206", "(type == MTP::ProxyData::Type::Socks5)"):
            self.assertEqual(source.count(s), 1, s)
        self.assertNotIn("QNetworkDiskCache", source)
        # The whole request's timeout is not retried; a body the network
        # broke off is, though its status came.
        self.assertEqual(source.count("stop(requestId, reply, Stop::TooSlow);"), 1)
        self.assertEqual(source.count("stop(requestId, reply, Stop::Timeout);"), 1)
        self.assertIn("\t\t} else if (!code\n\t\t\t|| (error != QNetworkReply::NoError\n"
                      "\t\t\t\t&& error < QNetworkReply::ContentAccessDenied)) {\n", source)
        manager = tree.read(patch.DOWNLOAD_MANAGER)
        # A wrong hash among the checked blocks falls back from that block:
        # the offset the hashes were asked for may be in the file already.
        hashes_done = manager[manager.index("void DownloadMtprotoTask::getCdnFileHashesDone("):]
        hashes_done = hashes_done[:hashes_done.index("\n}\n")]
        self.assertIn("\t\t\t\tfallBackToMaster(uncheckedData);\n", hashes_done)
        self.assertEqual(hashes_done.count("fallBackToMaster(requestData)"), 1)
        self.assertIn("\t\t\tMTP_flags(cdnHttpsSupported()\n\t\t\t\t? MTPupload_GetFile::Flag::f_cdn_supported\n", manager)
        self.assertIn("constexpr auto kMaxCdnHttpsRefreshes = 3;\n", manager)
        self.assertNotIn("MTPupload_ReuploadCdnFile(\n", manager[manager.index("void DownloadMtprotoTask::cdnHttpsFailed("):])
        session = tree.read(patch.SESSION_PRIVATE)
        self.assertIn('\t\t\tMTP_string("pluma_cdn"),\n\t\t\tMTP_jsonNumber(MTP_double(1))),\n', session)
        self.assertIn('\t\t\tMTP_string("tz_offset"),\n', session)
        cmake = tree.read(patch.CMAKE_APP)
        self.assertIn("    storage/download_cdn_https.cpp\n    storage/download_cdn_https.h\n"
                      "    storage/download_manager_mtproto.cpp\n", cmake)
        self.assertIn("\t\treturn fullSize();\n", tree.read(patch.FILE_DOWNLOAD_MTPROTO_H))
        self.assertIn("\t\treturn _size;\n", tree.read(patch.STREAMING_LOADER_MTPROTO_H))

    def test_cdn_https_of_a_development_build(self):
        dev = patch.load_env(ROOT / "config/dev/server.env")
        tree, c = self.run_patch(dev_cdn_http=dev["PLUMA_SERVER_IPV4"])
        self.assertEqual(c.dev_cdn_http, "127.0.0.1")
        source = tree.read(patch.CDN_HTTPS)
        self.assertEqual(source, patch.cdn_https_source("127.0.0.1"))
        self.assertIn('\tif (result.startsWith(u"http://"_q) && url.host() == u"127.0.0.1"_q) {\n\t\treturn result;\n', source)
        # The same tree is no build for the real server.
        server = config()
        with self.assertRaisesRegex(patch.PatchError, "download_cdn_https.cpp.*plain HTTP"):
            patch.verify_cdn_https(tree, server)
        # Only configure.sh dev passes the address.
        script = (ROOT / "ci/configure.sh").read_text()
        dev_case = script[script.index("dev)\n"):script.index("server)\n")]
        self.assertIn("\tdev_cdn_http=$PLUMA_SERVER_IPV4\n", dev_case)
        self.assertEqual(script.count("dev_cdn_http="), 1)
        self.assertIn('${dev_cdn_http:+--dev-cdn-http "$dev_cdn_http"}', script)

    def test_cdn_https_is_verified(self):
        """verify() stops a tree where an edit of task 107 is undone, the new
        files differ or are not built, another place asks for cdn_supported
        or cancels a request in MTProto alone, or a log line of downloads
        writes the address, the token or the key."""
        tree, c = self.run_patch()
        patch.verify_cdn_https(tree, c)

        def stops(rel, text, message):
            patched = tree.read(rel)
            self.written.add(rel)
            tree.write(rel, text(patched))
            try:
                with self.assertRaisesRegex(patch.PatchError, re.escape(pathlib.PurePath(rel).name) + ".*" + message):
                    patch.verify_cdn_https(tree, c)
            finally:
                tree.write(rel, patched)

        for i, (rel, old, new) in enumerate(patch.CDN_HTTPS_EDITS):
            with self.subTest(edit=i):
                stops(rel, lambda t: t.replace(new, old), "task 107")
        with self.subTest(source="plain HTTP"):
            stops(patch.CDN_HTTPS, lambda _: patch.cdn_https_source("127.0.0.1"), "plain HTTP")
        with self.subTest(source="changed"):
            stops(patch.CDN_HTTPS, lambda t: t.replace("kPauseAfterFailures = 3;", "kPauseAfterFailures = 5;"),
                  "not the HTTPS CDN")
            stops(patch.CDN_HTTPS_H, lambda t: t + "\n", "not the HTTPS CDN")
        for rel, s, _ in patch.CDN_HTTPS_GUARDS:
            with self.subTest(guard=s):
                stops(rel, lambda t: t + "// " + s + "\n", "another place decides")
        with self.subTest(flag="elsewhere"):
            stops(S + "/apiwrap.cpp", lambda t: t + "// MTPupload_GetFile::Flag::f_cdn_supported\n",
                  "outside the HTTPS CDN")
        for line in ('\tLOG(("CDN Error: %1").arg(request.url));\n',
                     '\tLOG(("CDN Error: %1").arg(QString::fromLatin1(_cdnToken.toHex())));\n',
                     '\tDEBUG_LOG(("CDN: %1").arg(_cdnHttpsUrl));\n'):
            with self.subTest(log=line):
                head = "void DownloadMtprotoTask::loadPart(int sessionIndex) {\n"
                stops(patch.DOWNLOAD_MANAGER, lambda t: t.replace(head, head + line), "log line")
        patch.verify(tree, c)

    def test_cdn_https_files_are_new(self):
        """The patch stops when upstream comes with a file of the new names."""
        self.written.add(patch.CDN_HTTPS)
        (self.root / patch.CDN_HTTPS).write_text("// upstream\n")
        with self.assertRaisesRegex(patch.PatchError, "download_cdn_https.cpp.*upstream has a file"):
            self.run_patch()

    def test_edges(self):
        tree, c = self.run_patch()
        self.assertEqual(c.edge_urls, EDGE_URLS)
        self.assertEqual(tree.read(patch.EDGE_ROUTE_H), patch.EDGE_ROUTE_HEADER)
        self.assertEqual(tree.read(patch.EDGE_SOCKET_H), patch.EDGE_SOCKET_HEADER)
        self.assertEqual(tree.read(patch.EDGE_SOCKET), patch.EDGE_SOCKET_SOURCE)
        route = tree.read(patch.EDGE_ROUTE)
        self.assertIn("\t\t.urls = {\n"
                      '\t\t\tu"wss://e7a1b.gcorecdn.com/apiws"_q,\n'
                      '\t\t\tu"wss://ru.pluma.chat/apiws"_q,\n'
                      "\t\t},\n"
                      "\t\t.first = false, // The direct path first.\n", route)
        self.assertNotIn(patch.EDGE_BUILT_IN_MARK, route)
        # The contract of the clients: the key of the app config, its
        # limits, the file it is kept in, sticky_s.
        for s in ('object.value(u"v"_q)', 'object.value(u"ws"_q)', 'object.value(u"order"_q)',
                  'object.value(u"sticky_s"_q)', "constexpr auto kStickyDefault = 1800 * crl::time(1000);",
                  "constexpr auto kStickyMin = 60;", "constexpr auto kStickyMax = 86400;",
                  'cWorkingDir() + u"tdata/pluma_edge"_q', 'address.startsWith(u"wss://"_q)',
                  "ws.toArray().size() > kMaxEdges", "ranges::contains(result.urls, url)"):
            self.assertEqual(route.count(s), 1, s)
        # The server in the local network (task 173): without TLS, at a
        # private address only.
        for s in ('address.startsWith(u"ws://"_q)', "url.port() <= 0 || !IsPrivateAddress(url.host())"):
            self.assertEqual(route.count(s), 1, s)
        socket = tree.read(patch.EDGE_SOCKET)
        for s in ('_client->plain = (url.scheme() == u"ws"_q);', '_client->userAgent = u"Pluma"_q;', 'u"binary"_q);', "constexpr auto kSilenceTimeout = 45 * crl::time(1000);",
                  "constexpr auto kMaxMessageSize = 1024 * 1024;", "_silence.callOnce(kSilenceTimeout);"):
            self.assertIn(s, socket)
        # The client answers ping with pong itself, as the contract asks.
        client = tree.read(patch.WEBSOCKET_CLIENT)
        self.assertIn("\t\tcase kOpcodePing:\n\t\t\twriteFrame(payload, kOpcodePong);\n", client)
        self.assertIn('\t\trequest += u"User-Agent: "_q + userAgent + u"\\r\\n"_q;\n', client)
        session = tree.read(patch.SESSION_PRIVATE)
        self.assertIn("constexpr auto kDirectSilenceTimeout = 15 * crl::time(1000);\n"
                      "constexpr auto kDirectFreezesToEdges = 2;\n"
                      "constexpr auto kDirectFreezeRow = 10 * 60 * crl::time(1000);\n", session)
        self.assertIn("\t\tfor (const auto &url : _edges.urls) {\n"
                      "\t\t\tappendTestConnection(Variants::Tcp, url, 443, {});\n", session)
        # The edges after every direct address, within the branch of no
        # MTProto proxy.
        connect = session[session.index("void SessionPrivate::connectToServer(bool afterConfig) {\n"):]
        connect = connect[:connect.index("\n}\n")]
        self.assertLess(connect.index("QString::fromStdString(endpoint.ip),"), connect.index("_edges.urls) {"))
        self.assertLess(connect.index("_edges = (bareDc == kEdgeDcId\n\t\t&& _options->proxy.type == ProxyData::Type::None)"),
                        connect.index("appendTestConnection(DcOptions::Variants::Tcp, {}, 0, {});"))
        self.assertIn('\t\t: (_proxy.type == ProxyData::Type::None && IsEdgeAddress(address))\n'
                      '\t\t? std::make_unique<EdgeSocket>(thread())\n', tree.read(patch.CONNECTION_TCP))
        self.assertIn("\tEdgePlan _edges;\n", tree.read(patch.SESSION_PRIVATE_H))
        self.assertIn("\t\t\tconst auto lan = _data.find(u\"pluma_lan\"_q);\n"
                      "\t\t\tconst auto edge = (lan != end(_data))\n\t\t\t\t? lan\n"
                      "\t\t\t\t: _data.find(u\"pluma_edge\"_q);\n", tree.read(patch.MAIN_APP_CONFIG))
        self.assertIn("    mtproto/details/mtproto_edge_route.cpp\n    mtproto/details/mtproto_edge_route.h\n"
                      "    mtproto/details/mtproto_edge_socket.cpp\n    mtproto/details/mtproto_edge_socket.h\n"
                      "    mtproto/details/mtproto_path_rules.h\n", tree.read(patch.CMAKE_APP))

    def test_no_edges(self):
        """A build without PLUMA_EDGE_WS_URLS has none of the edges, and the
        sources the edges edit are upstream's (or task 107's)."""
        tree, c = self.run_patch(edge_ws_urls="")
        self.assertEqual(c.edge_urls, ())
        for rel, _ in patch.EDGE_FILES:
            self.assertFalse((self.root / rel).exists(), rel)
        for rel in (patch.CONNECTION_TCP, patch.SESSION_PRIVATE_H, patch.WEBSOCKET_CLIENT, patch.WEBSOCKET_CLIENT_H):
            self.assertEqual(tree.read_bytes(rel), self.files[rel], rel)
        for rel, _, new in patch.EDGE_EDITS:
            self.assertNotIn(new, tree.read(rel))
        # Nor the probes of task 113: one path, nothing to choose.
        for rel, _ in patch.PATH_FILES:
            self.assertFalse((self.root / rel).exists(), rel)
        self.assertEqual(tree.read_bytes(patch.CONNECTION_TCP_H), self.files[patch.CONNECTION_TCP_H])
        for rel, _, new in patch.PATH_EDITS:
            self.assertNotIn(new, tree.read(rel))
        patch.verify_paths(tree, c)
        # The same tree is no build with edges, and the other way round.
        with self.assertRaisesRegex(patch.PatchError, "mtproto_edge_route.h: missing"):
            patch.verify_edges(tree, config())

    def test_edges_are_verified(self):
        """verify() stops a tree where an edit of task 109 is undone, the new
        files differ, the edges of the build are not the variable's or not
        wss://, the edges go above the direct path by default, another place
        makes a test connection or an edge's socket."""
        tree, c = self.run_patch()
        patch.verify_edges(tree, c)

        def stops(rel, text, message):
            patched = tree.read(rel)
            self.written.add(rel)
            tree.write(rel, text(patched))
            try:
                with self.assertRaisesRegex(patch.PatchError, re.escape(pathlib.PurePath(rel).name) + ".*" + message):
                    patch.verify_edges(tree, c)
            finally:
                tree.write(rel, patched)

        for i, (rel, old, new) in enumerate(patch.EDGE_EDITS):
            with self.subTest(edit=i):
                stops(rel, lambda t: t.replace(new, old), "task 109")
        with self.subTest(lost="the edges' test connections"):
            stops(patch.SESSION_PRIVATE, lambda t: t.replace("\t\t\tappendTestConnection(Variants::Tcp, url, 443, {});\n", ""),
                  "task 109")
        with self.subTest(order="edges above the direct path by default"):
            stops(patch.EDGE_ROUTE_H, lambda t: t.replace("(first ? 5 : 0)", "(first ? 5 : 9)"),
                  "below the direct addresses by default")
            stops(patch.EDGE_ROUTE, lambda t: t.replace(patch.EDGE_DEFAULT_ORDER, "\t\t.first = true,\n"),
                  "does not go first")
        with self.subTest(url="not wss://"):
            stops(patch.EDGE_ROUTE, lambda t: t.replace('u"wss://ru.pluma.chat/apiws"_q', 'u"ws://ru.pluma.chat/apiws"_q'),
                  "not PLUMA_EDGE_WS_URLS")
            stops(patch.EDGE_ROUTE, lambda t: t.replace('\t\t\tu"wss://ru.pluma.chat/apiws"_q,\n', ""),
                  "not PLUMA_EDGE_WS_URLS")
        with self.subTest(source="changed"):
            stops(patch.EDGE_SOCKET, lambda t: t.replace("45 * crl::time(1000)", "90 * crl::time(1000)"),
                  "not the edges")
            stops(patch.EDGE_ROUTE, lambda t: t.replace("kStickyMin = 60;", "kStickyMin = 1;"), "not the edges")
        for rel, s, _ in patch.EDGE_GUARDS:
            with self.subTest(guard=s):
                stops(rel, lambda t: t + "// " + s + "\n", "another place decides")
        with self.subTest(socket="elsewhere"):
            stops(S + "/mtproto/details/mtproto_tls_socket.cpp", lambda t: t + "// EdgeSocket\n", "outside the edges")
        # A build without the variable that has the edges.
        with self.assertRaisesRegex(patch.PatchError, "without PLUMA_EDGE_WS_URLS has the edges"):
            patch.verify_edges(tree, config(edge_ws_urls=""))
        patch.verify(tree, c)

    def test_edge_files_are_new(self):
        """The patch stops when upstream comes with a file of the new names."""
        self.written.add(patch.EDGE_SOCKET)
        (self.root / patch.EDGE_SOCKET).write_text("// upstream\n")
        with self.assertRaisesRegex(patch.PatchError, "mtproto_edge_socket.cpp.*upstream has a file"):
            self.run_patch()

    def test_paths(self):
        """The probes of the paths (task 113) with the edges."""
        tree, c = self.run_patch()
        for rel, name in patch.PATH_FILES:
            self.assertEqual(tree.read(rel), (patch.PATH_DIR / name).read_text(), rel)
        rules = tree.read(patch.PATH_RULES_H)
        # The contract of the probe and the defaults of pluma_probe.
        for line in patch.PATH_CONTRACT + ("\tint gateDown = 65536;\n", "\tint rankDown = 196608;\n",
                                           "\tint up = 20480;\n", "\tTime stall = 1500;\n",
                                           "\tTime deadline = 6000;\n", "\tTime suspect = 4000;\n",
                                           "\tdouble switchRatio = 0.7;\n", "\tdouble switchRatioNow = 0.25;\n",
                                           "\tTime raceStagger = 800;\n", "inline constexpr auto kMaxNetworks = 16;\n",
                                           "inline constexpr auto kScoreBytes = 256 * 1024;\n"):
            self.assertEqual(rules.count(line), 1, line)
        select = tree.read(patch.PATH_SELECT)
        self.assertIn('cWorkingDir() + u"tdata/pluma_edge_paths"_q', select)
        tcp = tree.read(patch.CONNECTION_TCP)
        self.assertIn("\tauto buffer = _pathProbe\n\t\t? prepareNotSecurePacket(\n\t\t\tMTPReq_pq_multi(_checkNonce),\n", tcp)
        # The reads are timed before the packets are parsed, and the
        # answer goes to the prober, not to the queue of the session.
        read = tcp[tcp.index("void TcpConnection::socketRead() {\n"):]
        self.assertLess(read.index("_pathProbe->read(int(readCount));"), read.index("socketPacket("))
        packet = tcp[tcp.index("void TcpConnection::socketPacket(bytes::const_span bytes) {\n"):]
        self.assertLess(packet.index("_status == Status::Ready && _pathProbe"), packet.index("_receivedQueue.push_back(data);"))
        session = tree.read(patch.SESSION_PRIVATE)
        chosen = session[session.index("void SessionPrivate::connectionChosen(const QString &edge) {\n"):]
        chosen = chosen[:chosen.index("\n}\n")]
        self.assertIn("if (_shiftedDcId == kEdgeDcId && !_edges.urls.empty()) {", chosen)
        self.assertIn("\t\t_pathProber->connected(throughEdge ? edge : PathDirect());\n", chosen)
        froze = session[session.index("bool SessionPrivate::directFroze() {\n"):]
        froze = froze[:froze.index("\n}\n")]
        self.assertIn("\tif (!PathFroze()) {\n\t\tEdgeTakeOver();\n\t}\n", froze)
        self.assertIn("\t\trestart(ShiftedDcId(details::kEdgeDcId));\n", tree.read(patch.INSTANCE))
        config = tree.read(patch.MAIN_APP_CONFIG)
        self.assertLess(config.index('_data.find(u"pluma_edge"_q)'), config.index('_data.find(u"pluma_probe"_q)'))
        self.assertIn("\tMTP::details::PathUserActive(); // pluma: task 113\n", tree.read(patch.APPLICATION))
        self.assertIn("    mtproto/details/mtproto_path_rules.h\n    mtproto/details/mtproto_path_select.cpp\n"
                      "    mtproto/details/mtproto_path_select.h\n", tree.read(patch.CMAKE_APP))
        self.assertIn("\tstd::vector<QString> order;\n", tree.read(patch.EDGE_ROUTE_H))
        self.assertIn("\t\tresult.order = PathOrder(result.urls, edgesFirst);\n", tree.read(patch.EDGE_ROUTE))

    def test_paths_are_verified(self):
        """verify() stops a tree where an edit of task 113 is undone, the
        new files are not path-selection/'s, the contract or the bands
        changed, the rules need more than the standard library, or another
        place probes a path."""
        tree, c = self.run_patch()
        patch.verify_paths(tree, c)

        def stops(rel, text, message):
            patched = tree.read(rel)
            self.written.add(rel)
            tree.write(rel, text(patched))
            try:
                with self.assertRaisesRegex(patch.PatchError, re.escape(pathlib.PurePath(rel).name) + ".*" + message):
                    patch.verify_paths(tree, c)
            finally:
                tree.write(rel, patched)

        for i, (rel, old, new) in enumerate(patch.PATH_EDITS):
            with self.subTest(edit=i):
                stops(rel, lambda t: t.replace(new, old), "task 113")
        with self.subTest(file="changed"):
            stops(patch.PATH_SELECT, lambda t: t.replace("kSuspectEvery = path::Time(60)", "kSuspectEvery = path::Time(6)"),
                  "not the probes")
        # The rules as path-selection/ would have them otherwise: the
        # contract of the probe, and the standard library alone.
        files = patch.path_files()
        for change, message in ((lambda t: t.replace("0x5C316D30U", "0x5C316D31U"), "contract"),
                                (lambda t: t.replace("#include <map>\n", "#include <map>\n#include <QtCore/QString>\n"),
                                 "standard library")):
            with self.subTest(rules=message):
                rules = change(files[patch.PATH_RULES_H])
                self.written.add(patch.PATH_RULES_H)
                tree.write(patch.PATH_RULES_H, rules)
                try:
                    with unittest.mock.patch.object(patch, "path_files", lambda: {**files, patch.PATH_RULES_H: rules}), \
                            self.assertRaisesRegex(patch.PatchError, "mtproto_path_rules.h.*" + message):
                        patch.verify_paths(tree, c)
                finally:
                    tree.write(patch.PATH_RULES_H, files[patch.PATH_RULES_H])
        with self.subTest(bands="narrower"):
            # The header is task 109's file: its own check stops first.
            stops(patch.EDGE_ROUTE_H, lambda t: t.replace("(count - rank) * 5 + upstream", "(count - rank) * 4 + upstream"),
                  "bands of the paths")
        for rel, s, _ in patch.PATH_GUARDS:
            with self.subTest(guard=s):
                stops(rel, lambda t: t + "// " + s + "\n", "another place decides")
        with self.subTest(probe="elsewhere"):
            stops(S + "/mtproto/session.cpp", lambda t: t + "// sendPathProbe(\n", "outside the probes")
        with self.assertRaisesRegex(patch.PatchError, "without PLUMA_EDGE_WS_URLS has the probes"):
            patch.verify_paths(tree, config(edge_ws_urls=""))
        patch.verify(tree, c)

    def test_path_files_are_new(self):
        """The patch stops when upstream comes with a file of the new names."""
        self.written.add(patch.PATH_SELECT)
        (self.root / patch.PATH_SELECT).write_text("// upstream\n")
        with self.assertRaisesRegex(patch.PatchError, "mtproto_path_select.cpp.*upstream has a file"):
            self.run_patch()

    def test_maplibre_picker(self):
        tree, _ = self.run_patch()
        for rel, data in patch.maplibre_files().items():
            self.assertEqual(tree.read_bytes(rel), data, rel)
        self.assertEqual(tree.read_bytes(patch.PICKER_JS), (patch.PICKER_DIR / "picker.js").read_bytes())
        self.assertEqual(tree.read_bytes(patch.PICKER_HTML + "/picker.css"),
                         self.files[patch.PICKER_HTML + "/picker.css"])
        source = tree.read(patch.LOCATION_PICKER)
        self.assertNotIn("api.mapbox.com", source)
        self.assertNotIn("mapbox-gl", source)
        # The page loads MapLibre from the resources, by names the data
        # handler serves (location_picker.cpp, ^[a-zA-Z\\.\\-_0-9]+$).
        for name in ("maplibre-gl.js", "maplibre-gl.css"):
            self.assertEqual(source.count(f'"/location/{name}"'), 1, name)
            self.assertRegex(name, r"^[a-zA-Z.\-_0-9]+\.(js|css)$")
        self.assertIn("\t\t&& !MapsBase(config.mapsToken).isEmpty(); // pluma: the server's maps\n", source)
        self.assertIn("\t\t\t.dataRequestRedirectHost = MapsBase(_config.mapsToken).host(\n\t\t\t\tQUrl::FullyEncoded),\n",
                      source)
        self.assertIn("\t\t&& result.port() == -1\n", source)
        self.assertIn("\tconst auto params = \"base: '\" + EscapeForScriptString(base) + \"'\"\n"
                      "\t\t+ \", style: '\" + EscapeForScriptString(style) + \"'\"\n"
                      "\t\t+ \", center: \" + center\n", source)
        # A map that cannot start closes the webview before the error shows,
        # and the button that would call into it goes first.
        error = source[source.index('} else if (event == u"error"_q) {'):]
        error = error[:error.index('} else if (event == u"move_start"_q) {')]
        self.assertLess(error.index("delete base::take(_mapButton);"), error.index("base::take(_webview);"))
        self.assertLess(error.index("base::take(_webview);"), error.index("showWebviewError();"))
        # Every place that opens the picker passes the server's styles.
        for rel in (patch.LOCATION_PICKER, patch.CREATE_POLL_BOX, patch.BUSINESS_LOCATION):
            self.assertEqual(tree.read(rel).count('u"pluma_maps_styles"_q'), 1, rel)
        self.assertIn("\tstd::vector<QString> mapsStyles;", tree.read(patch.LOCATION_PICKER_H))
        qrc = tree.read(patch.PICKER_QRC)
        for _, name, _ in patch.MAPLIBRE_FILES:
            self.assertEqual(qrc.count(f'<file alias="{name}">../../picker_html/{name}</file>'), 1, name)
        # The geocoder of Mapbox stays, behind the token the server does not send.
        self.assertEqual(tree.read(patch.GEO_LOCATION).count("api.mapbox.com"), 1)

    def test_maplibre_picker_is_verified(self):
        """verify() stops a tree where an edit of task 112 is undone, a file of
        the page differs, another place makes the picker's config or names
        api.mapbox.com, or the geocoder of Mapbox no longer waits for a token."""
        tree, c = self.run_patch()
        patch.verify_maplibre_picker(tree)

        def stops(rel, text, message):
            patched = tree.read_bytes(rel)
            self.written.add(rel)
            tree.write_bytes(rel, text(patched.decode("utf-8")).encode("utf-8"))
            try:
                with self.assertRaisesRegex(patch.PatchError, re.escape(pathlib.PurePath(rel).name) + ".*" + message):
                    patch.verify_maplibre_picker(tree)
            finally:
                tree.write_bytes(rel, patched)

        for i, (rel, old, new) in enumerate(patch.LOCATION_PICKER_EDITS):
            with self.subTest(edit=i):
                stops(rel, lambda t: t.replace(new, old), "task 112")
        for rel in patch.maplibre_files():
            with self.subTest(file=rel):
                stops(rel, lambda t: t + "\n", "not the page")
        with self.subTest(page="mapbox"):
            stops(patch.PICKER_HTML + "/picker.css", lambda t: t + "/* mapbox */\n", "names Mapbox")
        with self.subTest(place="another config"):
            stops(S + "/history/history_widget.cpp",
                  lambda t: t + '\t\t.mapsToken = map[u"maps"_q],\n', "config of the location picker")
        with self.subTest(place="another Mapbox"):
            stops(S + "/apiwrap.cpp", lambda t: t + '// https://api.mapbox.com/\n', "api.mapbox.com is named")
        with self.subTest(geocoder="no token"):
            rel, s = patch.MAPBOX_GEOCODER_GUARD
            stops(rel, lambda t: t.replace(s, s.replace("!result && !token.isEmpty()", "!result")), "geo token")
        patch.verify(tree, c)

    def test_maplibre_files_are_new(self):
        """The patch stops when upstream comes with a file of the page's names."""
        rel = patch.PICKER_HTML + "/maplibre-gl.js"
        self.written.add(rel)
        (self.root / rel).write_text("// upstream\n")
        with self.assertRaisesRegex(patch.PatchError, "maplibre-gl.js.*upstream has a file"):
            self.run_patch()

    def test_transcribe_button(self):
        """Voice and round messages have upstream's transcribe button again
        (task 080), which a view-once message does not show; no source is
        edited for it."""
        tree, c = self.run_patch()
        for rel, s in patch.TRANSCRIBE_TTL_CHECKS:
            with self.subTest(rel=rel):
                self.assertEqual(tree.read_bytes(rel), self.files[rel])
                self.assertEqual(tree.read(rel).count(s), 1)
        self.assertNotIn("transcription", "".join(new for _, _, new in patch.PREMIUM_FOR_EVERYONE_EDITS))
        # Hiding the button again, as task 071 did, stops the check.
        hidden = ((patch.TRANSCRIBE_TTL_CHECKS[0][0], "\t\tif ((media && media->ttlSeconds())\n",
                   "\t\tif (true // hidden\n\t\t\t|| (media && media->ttlSeconds())\n"),
                  (patch.TRANSCRIBE_TTL_CHECKS[1][0], "\tif (_data->isVideoMessage()\n\t\t&& (!media || !media->ttlSeconds())\n",
                   "\tif (false // hidden\n\t\t&& _data->isVideoMessage()\n\t\t&& (!media || !media->ttlSeconds())\n"))
        for rel, old, new in hidden:
            with self.subTest(hidden=rel):
                text = tree.read(rel)
                tree.write(rel, text.replace(old, new))
                with self.assertRaisesRegex(patch.PatchError, pathlib.PurePath(rel).name + ": not upstream's transcribe"):
                    patch.verify(tree, c)
                tree.write(rel, text)
        # Upstream making the button on another surface stops the check.
        other = S + "/history/view/media/history_view_photo.cpp"
        self.written.add(other)
        tree.write(other, tree.read(other) + "auto b = std::make_unique<TranscribeButton>(item, false);\n")
        with self.assertRaisesRegex(patch.PatchError, "history_view_photo.cpp: another transcribe button"):
            patch.verify(tree, c)

    def test_telegram_plane_in_a_new_icon(self):
        """The plane of the 7.4 notice is Pluma's mark; another file drawing
        Telegram's stops the patch."""
        tree, _ = self.run_patch()
        rel = patch.ICONS + "/chat/unsupported_plane.svg"
        self.assertNotIn(patch.TELEGRAM_PLANE, tree.read(rel))
        self.assertEqual(tree.read_bytes(rel), (patch.BRAND / "tree" / rel).read_bytes())
        self.assertIn(patch.TELEGRAM_PLANE, self.files[rel].decode("utf-8"))
        new = patch.ICONS + "/chat/another_plane.svg"
        tree.write_bytes(new, self.files[rel])
        with self.assertRaises(patch.PatchError) as e:
            patch.verify(tree, config())
        self.assertIn("another_plane.svg", str(e.exception))

    def test_changed_binary_files(self):
        """An icon or a zipped theme of another release stops the patch."""
        for rel in (patch.ASSETS[0][0], patch.NIGHT_THEME, *patch.TELEGRAM_THEMES):
            with self.subTest(rel=rel):
                self.tearDown()
                self.written.add(rel)
                (self.root / rel).write_bytes(self.files[rel] + b"\0")
                with self.assertRaises(patch.PatchError) as e:
                    self.run_patch()
                self.assertIn(rel, str(e.exception))

    def test_build_edits_stay_in_their_platform(self):
        """Each edit of prepare.py changes the commands of one platform only
        (filterByPlatform's scopes), so the stage keys of the other platform,
        and its cached libraries, stay as they are."""
        tree, _ = self.run_patch()
        pinned, patched = self.files[patch.PREPARE].decode("utf-8"), tree.read(patch.PREPARE)
        scopes = []
        for rel, old, new in patch.BUILD_EDITS:
            if rel == patch.PREPARE:
                old_scopes = prepare_scopes(pinned, old)
                self.assertEqual(len(old_scopes), 1, old[:60])
                if new:
                    self.assertEqual(prepare_scopes(patched, new), old_scopes, new[:60])
                scopes.append(old_scopes.pop())
        self.assertEqual(scopes, ["mac", "mac"])

    def test_dev_server(self):
        dev = patch.load_env(ROOT / "config/dev/server.env")
        tree, _ = self.run_patch(server_ipv4=dev["PLUMA_SERVER_IPV4"], server_port=dev["PLUMA_SERVER_PORT"], rsa_pem=DEV_KEY)
        dc = tree.read(DC)
        self.assertIn('\tapplyOneGuarded(1, Flag::f_static | 0, "127.0.0.1", 10443, {});\n', dc)
        self.assertNotIn("Flag::f_ipv6, \"", dc)

    def test_patched_tree_is_refused(self):
        self.run_patch()
        with self.assertRaises(patch.PatchError):
            self.run_patch()

    def test_ui_polish(self):
        """Pluma's colours and keys where task 118 found Telegram's colours or
        texts in English."""
        tree, _ = self.run_patch()
        entries = {m["key"]: m["value"] for m in patch.lang_entries(tree.read(patch.LANG))}
        for key, value in patch.UI_POLISH_STRINGS.items():
            self.assertEqual(entries[key], value, key)
            self.assertTrue(key.startswith("lng_pluma_"), key)
        # The English of every key is upstream's text, where there was one.
        sources = "".join(self.files[rel].decode("utf-8", "replace") for rel in self.files
                          if rel.startswith(patch.SOURCES + "/") and rel.endswith((".cpp", ".h")))
        for key, value in patch.UI_POLISH_STRINGS.items():
            if key not in ("lng_pluma_group_call_join_failed", "lng_pluma_group_call_create_failed",
                           "lng_pluma_call_failed", "lng_pluma_group_call_window_title"):
                text = value.replace("Pluma", "Telegram")
                self.assertIn(text, sources.replace('"\n\t\t"', "").replace('" "', " "), key)
        # Cocoon is out of the translation bar's menu.
        bar = tree.read(patch.HISTORY_TRANSLATE_BAR)
        self.assertNotIn("AboutCocoonBox)", bar)
        self.assertNotIn("lng_translate_cocoon_menu", bar)
        self.assertIn("\t\t&st::menuIconCancel);\n\t// pluma: no \"Translations are powered by Cocoon\"", bar)
        # The pin of the location picker in the accent of the theme.
        picker = tree.read(patch.LOCATION_PICKER)
        self.assertNotIn("3FB1CE", picker.upper())
        self.assertIn('\t\t{ "window-bg-active", &st::windowBgActive },\n', picker)
        self.assertEqual(picker.count("fill: var(--td-window-bg-active)"), 1)
        # The page is a raw string R"( ... )": nothing inside may read ')"'.
        self.assertNotIn('var(--td-window-bg-active)"', picker)
        # The volume of the video editor and a one-to-one call, as of a
        # group call member.
        self.assertIn("\t\tUi::ColorFromSerialized(0xB97A55),\n\t\tUi::ColorFromSerialized(0xA86B4C),\n"
                      "\t\tUi::ColorFromSerialized(0x7FA082),\n\t\tUi::ColorFromSerialized(0x9DBB9F),\n",
                      tree.read(patch.MENU_VOLUME_ITEM))
        # The default wallpaper: Web K's gradient, a saved Telegram one
        # taken over, the tile of Classic.
        paper = tree.read(patch.DATA_WALL_PAPER)
        for rgb in ((213, 221, 211), (143, 169, 146), (201, 212, 197), (163, 184, 164)):
            self.assertIn("\t\tQColor(%d, %d, %d),\n" % rgb, paper)
        self.assertNotIn("QColor(219, 221, 187)", paper)
        self.assertIn("\t\t\tsetPaper(Data::DefaultWallPaper().withParamsFrom(saved));\n",
                      tree.read(patch.WINDOW_THEME))
        self.assertIn('qColor("a3b8a4"), // pluma', tree.read(patch.EMBEDDED_THEMES))
        self.assertNotIn('qColor("9bd494")', tree.read(patch.EMBEDDED_THEMES))
        # The export and the page of a WEB proxy.
        for rel in (patch.EXPORT_CSS, patch.EXPORT_RICH_CSS):
            css = tree.read(rel).lower()
            for old, new, *_ in patch.EXPORT_COLORS:
                self.assertNotIn(old, css, rel)
            self.assertIn("#4f6e52", css)
            self.assertIn("#9dbb9f", css)
        self.assertIn("#state{color:#5b7a5e}", tree.read(patch.WEB_PROXY_TRANSPORT))
        self.assertNotIn("5288c1", tree.read(patch.WEB_PROXY_TRANSPORT))
        # pluma.chat in the texts that read t.me.
        self.assertEqual(entries["lng_group_about3"], "Public links such as pluma.chat/title")
        self.assertEqual(entries["lng_factcheck_links"], "Only **pluma.chat/** links are allowed.")
        self.assertEqual(entries["lng_premium_double_limits_about_links#other"],
                         "Reserve up to {count} pluma.chat/username links")
        # No raw error of a call reaches the user.
        group_call = tree.read(patch.GROUP_CALL)
        self.assertNotIn("Ui::Toast::Show(error.type());", group_call)
        self.assertNotIn('Ui::Toast::Show(u"', group_call)
        self.assertNotIn("\t\t: error);\n", group_call)
        self.assertNotIn("show->showToast(error);", tree.read(patch.GROUP_CALL_COMMON))
        self.assertNotIn("\t\t: error;\n", tree.read(patch.CALLS_CALL))
        self.assertIn("tr::lng_pluma_group_call_window_title(", tree.read(patch.CHOOSE_SOURCE))
        # Lang::Hard is keys alone.
        hard = tree.read(patch.LANG_HARDCODED)
        self.assertNotIn('"_q;', hard)
        for name, key, _ in patch.LANG_HARD:
            self.assertIn(f"inline QString {name}() {{\n\treturn tr::{key}(tr::now", hard)
            self.assertIn(key, patch.UI_POLISH_STRINGS)

    def test_ui_polish_is_verified(self):
        """verify() stops a tree where an edit of task 118 is undone, a text
        or colour it removed comes back elsewhere, Lang::Hard has a text, or a
        key of Pluma's is missing or unused."""
        tree, c = self.run_patch()
        patch.verify_ui_polish(tree)

        def stops(rel, text, message):
            patched = tree.read_bytes(rel)
            self.written.add(rel)
            tree.write_bytes(rel, text(patched.decode("utf-8")).encode("utf-8"))
            try:
                with self.assertRaisesRegex(patch.PatchError, re.escape(pathlib.PurePath(rel).name) + ".*" + message):
                    patch.verify_ui_polish(tree)
            finally:
                tree.write_bytes(rel, patched)

        for i, (rel, old, new) in enumerate(patch.UI_POLISH_EDITS):
            with self.subTest(edit=i):
                stops(rel, lambda t: t.replace(new, old), "task 118")
        for rel, text, message in (
                (S + "/history/view/history_view_summary_header.cpp", lambda t: t + "// Box(Ui::AboutCocoonBox)\n",
                 "the box about Cocoon"),
                (S + "/history/history_inner_widget.cpp", lambda t: t + 'auto x = u"Unknown error."_q;\n',
                 "Unknown error"),
                (S + "/media/view/media_view_overlay_widget.cpp", lambda t: t + "// 0x3BBCEC\n", "0x3BBCEC"),
                (patch.LANG_HARDCODED, lambda t: t.replace("tr::lng_pluma_server_error(tr::now)",
                                                            'u"Internal server error."_q'), "Lang::Hard"),
                (patch.EXPORT_RICH_CSS, lambda t: t + "a { color: #168ACD; }\n", "#168acd"),
                (patch.LANG, lambda t: t.replace('"lng_pluma_unknown_error" = "Unknown error.";\n', ""),
                 "lng_pluma_unknown_error"),
                (patch.LANG, lambda t: t + '"lng_pluma_nowhere" = "Nowhere";\n', "lng_pluma_nowhere is used by no"),
                (S + "/apiwrap.cpp", lambda t: t + "// tr::lng_pluma_missing(tr::now)\n", "lng_pluma_missing is not in")):
            with self.subTest(rel=rel, message=message):
                stops(rel, text, message)
        patch.verify(tree, c)

    def test_mention_all(self):
        """"@all" in groups (task 119): Pluma's flags of chatBannedRights, the
        mark in everything the app sends, the row first among the mentions,
        the right after pinning, the refusal's text, no peer behind "@all"."""
        tree, _ = self.run_patch()
        entries = {m["key"]: m["value"] for m in patch.lang_entries(tree.read(patch.LANG))}
        for key, value in patch.MENTION_ALL_STRINGS.items():
            self.assertEqual(entries[key], value, key)
        # The flags of the server's pluma.tl; "?true" flags are not hashed
        # (lib_tl generate_tl.py), so the id stays and old apps read it.
        line = next(line for line in tree.read(patch.API_TL).splitlines()
                    if line.startswith("chatBannedRights#"))
        self.assertIn(" manage_linked_peers:flags.28?true mention_all_known:flags.30?true "
                      "mention_all:flags.31?true until_date:int = ChatBannedRights;", line)
        m = re.match(r"([a-zA-Z0-9_]+)#([0-9a-f]+)([^=]*)= ([^;]+);", line)
        clean = re.sub(r" [a-zA-Z0-9_]+:flags2?\.[0-9]+\?true", "", m.group(1) + m.group(3) + "= " + m.group(4))
        self.assertEqual(clean, "chatBannedRights flags:# until_date:int = ChatBannedRights")
        self.assertEqual(f"{binascii.crc32(clean.encode()):x}", m.group(2))
        status_h = tree.read(patch.PARTICIPANT_STATUS_H)
        self.assertIn("\tManageLinkedPeers = (1 << 28),\n"
                      "\t// pluma: chatBannedRights.mention_all, \"@all\" in groups (task 119).\n"
                      "\tMentionAll = int(1U << 31),\n};\n", status_h)
        status = tree.read(patch.PARTICIPANT_STATUS)
        to_mtp = status[status.index("MTPChatBannedRights RestrictionsToMTP("):]
        to_mtp = to_mtp[:to_mtp.index("\n}\n")]
        self.assertIn("\t\t\t| ((flags & R::MentionAll) ? Flag::f_mention_all : Flag())\n"
                      "\t\t\t| Flag::f_mention_all_known),\n", to_mtp)
        self.assertIn("| (data.is_mention_all() ? Flag::MentionAll : Flag());", status)
        self.assertIn("\t\tRestrictionsToMTP(ChatRestrictionsInfo()) // pluma: the mark (task 119)\n",
                      tree.read(patch.API_CHAT_PARTICIPANTS))
        # Who may: as the server checks it.
        can = status[status.index("bool CanMentionAll("):]
        can = can[:can.index("\n}\n")]
        for s in ("!chat->amRestricted(ChatRestriction::MentionAll)", "channel->isMonoforum()",
                  "top->isDiscussionPost()", 'u"pluma_mention_all_max_members"_q',
                  "kMaxMembersDefault = 10000;", "!channel->amRestricted(ChatRestriction::MentionAll)"):
            self.assertIn(s, can)
        # The row: first, before the bots and the members, without a user.
        field = tree.read(patch.FIELD_AUTOCOMPLETE)
        mentions = field[field.index("\t} else if (_type == Type::Mentions) {\n"):]
        self.assertLess(mentions.index("Data::CanMentionAll("), mentions.index("const auto guestChatBots"))
        self.assertIn("\t\t\tfield->insertTag('@' + data.mention); // pluma: \"@all\" (task 119)\n", field)
        self.assertNotIn("not_null<UserData*> user;\n\tSource source", field)
        self.assertIn("\t\t.threadTop = [=] { return _topicRootId; }, // pluma: \"@all\" (task 119)\n",
                      tree.read(patch.COMPOSE_CONTROLS))
        # The right right after pinning, in the one list of both screens.
        box = tree.read(patch.PERMISSIONS_BOX)
        self.assertIn("\t\t{ Flag::PinMessages, tr::lng_rights_group_pin(tr::now) },\n"
                      "\t\t{ Flag::MentionAll, tr::lng_pluma_mention_all_right(tr::now) }, // pluma\n", box)
        self.assertIn("\t\t| Flag::MentionAll); // pluma: \"@all\" (task 119)\n}\n", box)
        # A click on "@all" returns before it resolves a username.
        types = tree.read(patch.CLICK_HANDLER_TYPES)
        click = types[types.index("void MentionClickHandler::onClick("):]
        self.assertLess(click.index('compare(u"all"_q, Qt::CaseInsensitive)'), click.index("showPeerByLink"))
        # The refusal has Pluma's text wherever an error of sending or of an
        # edit is shown.
        for rel in patch.MENTION_ALL_ERROR_PLACES:
            text = tree.read(rel)
            branch = text[text.index('u"CHAT_SEND_MENTION_ALL_FORBIDDEN"_q'):]
            self.assertIn("tr::lng_pluma_mention_all_forbidden(tr::now)", branch[:branch.index("} else if")], rel)

    def test_mention_all_is_verified(self):
        """verify() stops a tree where an edit of task 119 is undone, a
        chatBannedRights is made without the mark, the refusal is handled
        elsewhere, another restriction takes bit 31, or a key is missing."""
        tree, c = self.run_patch()
        patch.verify_mention_all(tree)

        def stops(rel, text, message):
            patched = tree.read_bytes(rel)
            self.written.add(rel)
            tree.write_bytes(rel, text(patched.decode("utf-8")).encode("utf-8"))
            try:
                with self.assertRaisesRegex(patch.PatchError, re.escape(pathlib.PurePath(rel).name) + ".*" + message):
                    patch.verify_mention_all(tree)
            finally:
                tree.write_bytes(rel, patched)

        for i, (rel, old, new) in enumerate(patch.MENTION_ALL_EDITS):
            with self.subTest(edit=i):
                stops(rel, lambda t: t.replace(new, old), "task 119")
        for rel, text, message in (
                (S + "/api/api_updates.cpp",
                 lambda t: t + "auto x = MTP_chatBannedRights(MTP_flags(0), MTP_int(0));\n", "the mark"),
                (S + "/history/history_item.cpp",
                 lambda t: t + 'auto y = u"CHAT_SEND_MENTION_ALL_FORBIDDEN"_q;\n', "refusals"),
                (patch.PARTICIPANT_STATUS_H,
                 lambda t: t.replace("\tManageLinkedPeers = (1 << 28),\n",
                                     "\tSomething = (1 << 31),\n\tManageLinkedPeers = (1 << 28),\n"), "bit 31"),
                (patch.API_TL, lambda t: t + "chatBannedRights#1 flags:# until_date:int = ChatBannedRights;\n",
                 "chatBannedRights"),
                (patch.LANG, lambda t: t.replace('"lng_pluma_mention_all" = "Mention everyone";\n', ""),
                 "lng_pluma_mention_all")):
            with self.subTest(rel=rel, message=message):
                stops(rel, text, message)


    def test_day_night_themes(self):
        """Day and Night take Pluma's palettes as the bases do (task 118):
        each key of the table the theme sets has the table's value, their own
        rows Classic's or Tinted's, no Telegram blue or Night's teal accent is
        left, their backgrounds and tiles are Pluma's, and the accent picker
        of Night keeps the text on the accent readable as Tinted's does."""
        tree, c = self.run_patch()
        day = patch.palette_values(tree.read(patch.PALETTE))
        night = {**day, **patch.palette_values(patch.night_colors(tree.read_bytes(patch.NIGHT_THEME)))}
        for rel, (table, own) in patch.DAY_NIGHT_TABLES.items():
            with self.subTest(rel=rel):
                before = patch.palette_values(patch.zipped_colors(self.files[rel], rel))
                after = patch.palette_values(patch.zipped_colors(tree.read_bytes(rel), rel))
                rows = {key: new for key, old, new in patch.load_table(patch.BRAND / table) + list(own)
                        if key in before or old == "-"}
                for key, value in rows.items():
                    self.assertEqual(after[key].split("|")[0].strip(), value.split("|")[0].strip(), key)
                values = {**day, **after}
                reference = night if rel == patch.NIGHT_GREEN_THEME else day
                for key in values:
                    color = patch.resolve(values, key)
                    if not patch.KEPT_BLUE.fullmatch(key):
                        self.assertFalse(patch.is_blue(color) or color[1:7].lower() in patch.TELEGRAM_BLUES,
                                         (key, color))
                # The accent and what it fills are Classic's or Tinted's.
                for key in ("windowBgActive", "activeButtonBg", "activeButtonFg", "windowActiveTextFg",
                            "msgOutBg", "dialogsBgActive"):
                    self.assertEqual(patch.resolve(values, key), patch.resolve(reference, key), key)
                with zipfile.ZipFile(io.BytesIO(tree.read_bytes(rel))) as z:
                    self.assertEqual(z.read(patch.NIGHT_BACKGROUND), patch.png_1x1(patch.DAY_NIGHT_BACKGROUNDS[rel]))
        # Night's teal text of the unread bar is the accent text.
        values = {**day, **patch.palette_values(patch.zipped_colors(tree.read_bytes(patch.NIGHT_GREEN_THEME), ""))}
        self.assertEqual(patch.resolve(values, "historyUnreadBarFg"), patch.resolve(night, "windowActiveTextFg"))
        embedded = tree.read(patch.EMBEDDED_THEMES)
        for old, new in (patch.EMBEDDED_DAY, patch.EMBEDDED_NIGHT_GREEN, patch.NIGHT_GREEN_CONTRAST):
            self.assertEqual(embedded.count(new), 1)
            self.assertNotIn(old, embedded)
        for color in ("7ec4ea", "d7f0ff", "485761", "6b808d", "75bfb5", "3fc1b0", "2da192", "282e33"):
            self.assertNotIn(f'"{color}"', embedded.split("std::vector<QColor> DefaultAccentColors")[0])
        # Day's tile shows its background, its picker starts from Classic's
        # accent; Night's from Tinted's.
        self.assertIn('qColor("8fa992"), // pluma', embedded)
        self.assertEqual(embedded.count('qColor("5b7a5e") // pluma: the accent of brand/palette-day.txt'), 2)
        self.assertEqual(embedded.count('qColor("9dbb9f") // pluma: the accent of brand/palette-night.txt'), 2)
        # A built-in theme saved by an older build is read from the build.
        self.assertIn("\tif (saved.object.pathAbsolute.startsWith(u\":/gui/\"_q)) {\n",
                      tree.read(patch.WINDOW_THEME))
        # verify() finds Telegram's background, tile or contrast back.
        rel = patch.DAY_BLUE_THEME
        patched = tree.read_bytes(rel)
        self.written.add(rel)
        tree.write_bytes(rel, patch.with_colors(patched, patch.zipped_colors(patched, rel),
                                                patch.png_1x1((0x74, 0xB4, 0xE0))))
        try:
            with self.assertRaisesRegex(patch.PatchError, "day-blue.*background is not Pluma's #8fa992"):
                patch.verify(tree, c)
        finally:
            tree.write_bytes(rel, patched)
        for old, new in (patch.EMBEDDED_DAY, patch.EMBEDDED_NIGHT_GREEN, patch.NIGHT_GREEN_CONTRAST,
                         patch.PREMIUM_IGNORED):
            with self.subTest(old=old[:40]):
                self.written.add(patch.EMBEDDED_THEMES)
                tree.write(patch.EMBEDDED_THEMES, embedded.replace(new, old))
                try:
                    with self.assertRaisesRegex(patch.PatchError, "window_themes_embedded.cpp.*task 118"):
                        patch.verify(tree, c)
                finally:
                    tree.write(patch.EMBEDDED_THEMES, embedded)
        rel = patch.SAVED_BUILT_IN_THEME[0]
        text = tree.read(rel)
        tree.write(rel, text.replace(patch.SAVED_BUILT_IN_THEME[2], patch.SAVED_BUILT_IN_THEME[1]))
        try:
            with self.assertRaisesRegex(patch.PatchError, "window_theme.cpp.*task 118"):
                patch.verify(tree, c)
        finally:
            tree.write(rel, text)
        patch.verify(tree, c)

    def test_premium_palette(self):
        """The Premium palette is Pluma's in every theme (task 118): the keys
        of brand/palette-day.txt, which no theme sets, nothing of Telegram's
        blue, violet, pink, orange, red or green left; the accent picker
        leaves the whole palette; the 3D star's light shade is sage."""
        tree, c = self.run_patch()
        rows = {key: new for key, _, new in patch.load_table(patch.BRAND / "palette-day.txt")
                if patch.PREMIUM_KEYS.fullmatch(key)}
        self.assertEqual(set(rows), {"premiumButtonBg1", "premiumButtonBg2", "premiumButtonBg3", "premiumIconBg1",
                                     "premiumIconBg2", "premiumIconBg3", "stickerPanPremium1",
                                     "stickerPanPremium2"})
        day = patch.palette_values(tree.read(patch.PALETTE))
        themes = [(patch.PALETTE, day),
                  (patch.NIGHT_THEME, {**day, **patch.palette_values(patch.night_colors(
                      tree.read_bytes(patch.NIGHT_THEME)))})]
        themes += [(rel, {**day, **patch.palette_values(patch.zipped_colors(tree.read_bytes(rel), rel))})
                   for rel in patch.TELEGRAM_THEMES]
        for rel, values in themes:
            with self.subTest(rel=rel):
                self.assertEqual({key: patch.resolve(values, key) for key in rows}, rows)
        # Every colour is one of Pluma's sages of the palette tables.
        sages = {new.lower() for key, _, new in patch.load_table(patch.BRAND / "palette-day.txt")
                 + patch.load_table(patch.BRAND / "palette-night.txt") if not patch.PREMIUM_KEYS.fullmatch(key)}
        self.assertLessEqual(set(rows.values()), sages)
        embedded = tree.read(patch.EMBEDDED_THEMES)
        ignored = embedded[embedded.index("kColorizeIgnoredKeys"):]
        ignored = ignored[:ignored.index("} };")]
        for key in rows:
            self.assertIn(f'qstr("{key}"),', ignored)
        star = tree.read(patch.PREMIUM_STAR[0])
        self.assertIn("QColor(0xE3, 0xEA, 0xE2)); // pluma", star)
        self.assertNotIn("0xE3, 0xEC, 0xFA", star)
        # verify() finds Telegram's Premium colour or star back.
        palette = tree.read(patch.PALETTE)
        self.written.add(patch.PALETTE)
        tree.write(patch.PALETTE, palette.replace("\npremiumButtonBg2: #5b7a5e;", "\npremiumButtonBg2: #a767ff;"))
        try:
            with self.assertRaisesRegex(patch.PatchError, "colors.palette: premiumButtonBg2 is Telegram's Premium"):
                patch.verify(tree, c)
        finally:
            tree.write(patch.PALETTE, palette)
        rel = patch.PREMIUM_STAR[0]
        self.written.add(rel)
        tree.write(rel, star.replace(patch.PREMIUM_STAR[2], patch.PREMIUM_STAR[1]))
        try:
            with self.assertRaisesRegex(patch.PatchError, "premium_top_bar.cpp"):
                patch.verify(tree, c)
        finally:
            tree.write(rel, star)
        patch.verify(tree, c)

    def test_error_texts(self):
        """No toast or box shows the code of an error of the server (task
        118): every place of ERROR_TEXT_CALLS and ERROR_TEXT_EDITS takes
        Lang::ErrorText, which maps each code of ERROR_TEXTS to its key, and
        no other call shows error.type() or "Error: " and a code."""
        tree, c = self.run_patch()
        entries = {m["key"]: m["value"] for m in patch.lang_entries(tree.read(patch.LANG))}
        for key, value in patch.ERROR_TEXT_STRINGS.items():
            self.assertEqual(entries[key], value, key)
            self.assertTrue(key.startswith("lng_pluma_error_"), key)
        # Every key exists, and each upstream key is Telegram's own, not one
        # of Pluma's.
        for key, codes in patch.ERROR_TEXTS:
            self.assertIn(key, entries, key)
        upstream = patch.lang_entries(self.files[patch.LANG].decode("utf-8"))
        upstream_keys = {m["key"] for m in upstream}
        self.assertLessEqual({key for key, _ in patch.ERROR_TEXTS if not key.startswith("lng_pluma_")},
                             upstream_keys)
        self.assertTrue(set(patch.ERROR_TEXT_STRINGS).isdisjoint(upstream_keys))
        # Every Pluma key is used by Lang::ErrorText.
        definition = tree.read(patch.LANG_INSTANCE)
        # Not in td_lang's lang_keys.cpp, which has neither LOG nor ranges.
        self.assertNotIn("ErrorText", tree.read(patch.LANG_KEYS))
        for key in patch.ERROR_TEXT_STRINGS:
            self.assertIn(f"tr::{key}", definition, key)
        known = re.findall(r'Known\{ "(\w+)", tr::(\w+) \}', definition)
        self.assertEqual(known, [(code, key) for key, codes in patch.ERROR_TEXTS for code in codes])
        self.assertIn("[[nodiscard]] QString ErrorText(const QString &error);\n", tree.read(patch.LANG_KEYS_H))
        # The places: the raw codes are gone, their texts wrapped.
        for rel, call, count in patch.ERROR_TEXT_CALLS:
            text = tree.read(rel)
            self.assertNotIn(call, text, rel)
            self.assertGreaterEqual(text.count(patch.error_text_wrap(call)), count, rel)
        self.assertNotIn('"Error: "', tree.read(patch.LOCAL_URL_HANDLERS))
        self.assertNotIn('"Error: "', tree.read(patch.SESSION_CONTROLLER))
        self.assertNotIn('"Error: " + id', tree.read(patch.CHECKOUT_PROCESS))
        # MTP::ShowErrorFallback, which the fails of requests call.
        self.assertIn("\t\tshow->showToast(Lang::ErrorText(error.type())); // pluma", tree.read(patch.MTP_RESPONSE_H))
        # The login code screen of task 076 too.
        self.assertIn("\t\tshowCodeError(rpl::single(Lang::ErrorText(type))); // pluma", tree.read(patch.INTRO_CODE))
        # verify() finds a place that shows a code again, a new one, or a key
        # gone.
        cases = [(rel, lambda t, call=call: t.replace(patch.error_text_wrap(call), call), "task 118")
                 for rel, call, _ in patch.ERROR_TEXT_CALLS[::7]]
        cases += [(rel, lambda t, old=old, new=new: t.replace(new, old), "task 118")
                  for rel, old, new, _ in patch.ERROR_TEXT_EDITS[::4]]
        cases += [
            (S + "/boxes/peers/edit_contact_box.cpp", lambda t: t + "void F() { show->showToast(error.type()); }\n",
             "show the code of an error: 1"),
            (S + "/history/history_widget.cpp", lambda t: t + 'void F() { showToast(u"Error: "_q + type); }\n',
             "show the code of an error: 1"),
            (patch.LANG, lambda t: t.replace('"lng_pluma_error_privacy" =', '"lng_pluma_error_privacies" ='),
             "lng_pluma_error_privacy"),
            (patch.LANG_INSTANCE, lambda t: t.replace('Known{ "PEER_ID_INVALID"', 'Known{ "PEER_ID_INVALIDATED"'),
             "Lang::ErrorText"),
        ]
        for rel, damaged, message in cases:
            with self.subTest(rel=rel, message=message):
                text = tree.read(rel)
                self.written.add(rel)
                tree.write(rel, damaged(text))
                try:
                    with self.assertRaisesRegex(patch.PatchError,
                                                re.escape(pathlib.PurePath(rel).name) + ".*" + message):
                        patch.verify_error_texts(tree)
                finally:
                    tree.write(rel, text)
        patch.verify(tree, c)

    def test_music(self):
        """The Music section on the pinned upstream (task 141): its folder,
        listed for CMake, its keys in lang.strings; verify() fails on a file
        that is not the catalog's and on an address in it."""
        tree, c = self.run_patch()
        files = patch.music_sources()
        for rel, text in files.items():
            self.assertEqual(tree.read(rel), text)
        cmake = tree.read(patch.CMAKE_APP)
        self.assertIn(patch.MUSIC_SOURCES_AFTER + "    pluma_music/pluma_music_actions.cpp\n"
                      "    pluma_music/pluma_music_actions.h\n    pluma_music/pluma_music_attach.cpp\n"
                      "    pluma_music/pluma_music_attach.h\n    pluma_music/pluma_music_bar.cpp\n", cmake)
        self.assertIn("    pluma_music/pluma_music_types.cpp\n    pluma_music/pluma_music_types.h\n\n    api/", cmake)
        self.assertIn("    statistics/statistics.style\n    pluma_music/pluma_music.style\n)\n\nset(dependent_style_files\n",
                      tree.read(patch.TD_UI_CMAKE))
        self.assertIn(f'\n{patch.music_entries(patch.music_strings())}\n// Keys finished\n', tree.read(patch.LANG))
        self.assertIn('"lng_pluma_music_title" = "Music";\n', tree.read(patch.LANG))
        # A file of the folder that is not the catalog's, a listing changed by hand, a key
        # changed, and a foreign address in a copied file fail.
        damaged = (
            (patch.MUSIC_TREE + "/pluma_music_extra.cpp", lambda t: "", "differ from the catalog"),
            (patch.CMAKE_APP, lambda t: t.replace("    pluma_music/pluma_music_section.h\n", ""), "not listed"),
            (patch.LANG, lambda t: t.replace('"lng_pluma_music_title" = "Music";', '"lng_pluma_music_title" = "Songs";'),
             "lng_pluma_music_title is not the text"),
            (patch.MUSIC_TREE + "/pluma_music_section.cpp",
             lambda t: t.replace("namespace PlumaMusic {\n", 'namespace PlumaMusic {\nconst auto kSource = "youtube.com";\n'),
             "not the catalog"),
        )
        for rel, damage, message in damaged:
            with self.subTest(rel=rel):
                before = tree.read(rel) if (tree.root / rel).exists() else None
                self.written.add(rel)
                tree.write(rel, damage(before or ""))
                try:
                    with self.assertRaisesRegex(patch.PatchError, message):
                        patch.verify(tree, c)
                finally:
                    if before is None:
                        (tree.root / rel).unlink()
                    else:
                        tree.write(rel, before)
        patch.verify(tree, c)

    def test_music_schema(self):
        """The Music section's schema on the pinned upstream (task 143): its
        lines in api.tl, its media where every media is matched, shown in a chat
        by the catalog's class, and the capability in initConnection, which this
        build does not declare."""
        tree, c = self.run_patch()
        api = tree.read(patch.API_TL)
        constructors, methods = (part.splitlines() for part in patch.music_schema_lines())
        self.assertEqual((len(constructors), len(methods)), (52, 34))
        written = api.splitlines()
        functions = written.index("---functions---")
        for line in constructors:
            self.assertEqual(written.count(line), 1, line)
            self.assertLess(written.index(line), functions)
        for line in methods:
            self.assertEqual(written.count(line), 1, line)
            self.assertGreater(written.index(line), functions)
        # The layer is Telegram's, and the last line, as the generator and the patch read it.
        self.assertTrue(api.endswith("\n\n// LAYER 237\n"), api[-40:])
        # Taken out, the section leaves api.tl as the other tasks made it.
        for block, before in zip(patch.music_schema_blocks(), (patch.MUSIC_FUNCTIONS, patch.MUSIC_LAYER)):
            api = api.replace(block + before, before)
        self.assertNotRegex(api, "(?i)pluma")
        for rel, one in ((patch.HISTORY_ITEM_HELPERS, "\t\treturn Result::Good;\n"),
                         (patch.HISTORY_ITEM, "\t\treturn PlumaMusic::MessageMedia::Create(item, data);\n"),
                         (patch.EXPORT_TYPES, "\t\tresult.content = UnsupportedMedia();\n")):
            for name in patch.MUSIC_MEDIA:
                self.assertRegex(tree.read(rel),
                                 rf"\(const MTPD{name} &(?:data)?\)(?: -> Result)? \{{ // pluma\n{re.escape(one)}")
        session = tree.read(patch.SESSION_PRIVATE)
        self.assertIn("\t\t\tMTP_jsonObject(PlumaMusic::WithCapability(prepareInitParams())), // pluma: the Music section\n", session)
        self.assertIn('MTP_string("pluma_cdn")', session)
        self.assertEqual(patch.music_capability(tree.read(patch.MUSIC_CAPABILITY_H)), 4)
        # tdesktop stores no messages (MUSIC_SCHEMA in ci/patch.py): none among its storage keys.
        account = tree.read(S + "/storage/storage_account.cpp")
        keys = re.findall(r"\blsk(\w+) = 0x", account[account.index("enum { // Local Storage Keys"):])
        self.assertGreater(len(keys), 30)
        self.assertEqual([k for k in keys if re.search("(?i)message|histor|dialog", k)], [])

    def test_music_section(self):
        """The Music section in the app on the pinned upstream (tasks 144-155): its
        icons, its queue in the app's player, its entries and its places in the
        chats and the settings; verify() fails on a place that lost it."""
        tree, c = self.run_patch()
        self.assertEqual(sorted(p.name for p in (tree.root / patch.MUSIC_ICONS_TREE).iterdir()),
                         sorted(p.name for p in patch.MUSIC_ICONS.iterdir()))
        style = tree.read(patch.MUSIC_TREE + "/pluma_music.style")
        for name in set(re.findall(r'"pluma_music/([a-z_]+)-\d+x\d+"', style)):
            self.assertTrue((tree.root / patch.MUSIC_ICONS_TREE / f"{name}.svg").is_file(), name)
        # The entry stands right before News, which the server keeps off.
        menu = tree.read(patch.MAIN_MENU)
        self.assertLess(menu.index("PlumaMusic::Show(controller);"), menu.index("const auto showNews"))
        self.assertLess(menu.index("tr::lng_wallet_menu()"), menu.index("tr::lng_pluma_music_title()"))
        # Its track asks the queue before the playlist of a chat, and is never saved as a file.
        player = tree.read(patch.MUSIC_PLAYER)
        move = player[player.index("bool Instance::moveInPlaylist("):]
        self.assertLess(move.index("return player->move(delta);"), move.index("moveInItem(data, delta, autonext)"))
        failed = player[player.index("void Instance::handleStreamingError("):]
        self.assertLess(failed.index("player->streamFailed(contextId);\n\t} else if (error"), failed.index("SaveAndTrack("))
        # In a chat a track is asked for its file before the media of the message is looked at,
        # and the music goes on from the one that is awaited.
        jump = move[move.index("const auto jumpByItem"):]
        self.assertLess(jump.index("PlumaMusic::Player::PlayMessage(item"), jump.index("item->media()"))
        self.assertIn("awaitedIndex.value_or(*data->playlistIndex)", move)
        # Under the paperclip it is second, after the photos, and in place of the app's own item.
        attach = tree.read(patch.MUSIC_ATTACH_MENU)
        attach = attach[attach.index("MakeAttachBotsMenu("):]
        self.assertLess(attach.index("tr::lng_attach_photo_or_video("), attach.index("PlumaMusic::AttachBox"))
        self.assertLess(attach.index("PlumaMusic::AttachBox"), attach.index("tr::lng_attach_document("))
        self.assertIn("if (!plumaMusic // pluma\n", attach)
        # Both windows that forward a message ask the one with the timecode first.
        self.assertEqual(tree.read(patch.MUSIC_SHARE_BOX).count("PlumaMusic::ShowForward("), 1)
        self.assertEqual(tree.read(patch.MUSIC_PEER_MENU).count("PlumaMusic::ShowForward("), 1)
        # What is listened to has a key of its own beside the music of the profile.
        privacy = tree.read(patch.MUSIC_USER_PRIVACY)
        self.assertIn("case Key::PlumaListening: return MTP_inputPrivacyKeyPlumaListening();", privacy)
        self.assertIn("case mtpc_inputPrivacyKeyPlumaListening: return Key::PlumaListening;", privacy)
        settings = tree.read(patch.MUSIC_PRIVACY_SETTINGS)
        self.assertLess(settings.index('u"privacy/saved_music"_q'), settings.index('u"privacy/listening"_q'))
        # The downloads are beside the cache, not in it, and go with the account.
        account = tree.read(patch.MUSIC_STORAGE_ACCOUNT)
        self.assertIn('return _databasePath + u"pluma_music/"_q;', account)
        reset = account[account.index("void Account::reset() {"):account.index("void Account::writeLocations() {")]
        self.assertIn("music = plumaMusicPath(), // pluma\n", reset)
        self.assertIn("QDir(music).removeRecursively(); // pluma\n", reset)
        # A page beside the section has a bar of its own: the player over the chats gives its place.
        main = tree.read(patch.MUSIC_MAIN_WIDGET)
        top = main[main.index("int MainWidget::getMainSectionTop() const {"):]
        self.assertIn("(plumaPlayerHidden() ? 0 : _playerHeight)", top[:top.index("\n}\n")])
        shown = main[main.index("void MainWidget::updateMainSectionShown() {"):]
        self.assertIn("PlumaMusic::MainSectionChanged(_controller);", shown[:shown.index("\n}\n")])
        # The app shows nothing of it until the build declares the capability.
        section = tree.read(patch.MUSIC_TREE + "/pluma_music_section.cpp")
        self.assertIn("if constexpr (kCapability > 0) {", section)
        for rel, _, new in patch.MUSIC_SECTION_EDITS:
            with self.subTest(rel=rel, new=new[:60]):
                before = tree.read(rel)
                self.written.add(rel)
                tree.write(rel, before.replace(new, ""))
                try:
                    with self.assertRaises(patch.PatchError):
                        patch.verify_music_section(tree)
                finally:
                    tree.write(rel, before)
        patch.verify(tree, c)

    def test_music_section_damage(self):
        """Every place of the app that reaches the Music section (tasks 144-155), damaged in the
        pinned upstream, stops the patch with the file's name before the section writes anything."""
        tree = patch.Tree(self.root)
        before = {rel: self.files[rel] for rel in patch.music_section_edited()}
        for rel, old, _ in patch.MUSIC_SECTION_EDITS:
            with self.subTest(rel=rel, old=old[:60]):
                text = before[rel].decode("utf-8")
                self.assertEqual(text.count(old), 1, "the edit does not apply to the pinned upstream")
                self.written.add(rel)
                damaged = text.replace(old, old[:-2] + "~" + old[-1])
                tree.write(rel, damaged)
                try:
                    with self.assertRaisesRegex(patch.PatchError, re.escape(pathlib.PurePath(rel).name)):
                        patch.music_section(tree)
                    self.assertEqual({r: tree.read_bytes(r) for r in before}, {**before, rel: damaged.encode("utf-8")})
                    self.assertEqual([*(tree.root / patch.MUSIC_ICONS_TREE).glob("*")], [])
                finally:
                    tree.write_bytes(rel, before[rel])

    def test_damage(self):
        for rel, old, new in DAMAGE:
            with self.subTest(rel=rel, old=old[:60]):
                self.tearDown()
                text = self.files[rel].decode("utf-8")
                self.assertIn(old, text, "the damage does not apply to the pinned upstream")
                self.written.add(rel)
                (self.root / rel).write_bytes(text.replace(old, new).encode("utf-8"))
                with self.assertRaises(patch.PatchError) as e:
                    self.run_patch()
                self.assertIn(pathlib.PurePath(rel).name, str(e.exception))


class PremiumForEveryoneTest(unittest.TestCase):
    # The upstream files, made of the texts the edits expect.
    def tree(self, root, edits=patch.PREMIUM_FOR_EVERYONE_EDITS):
        for rel in (patch.VERSION_H, patch.CMAKE_APP):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        files = {}
        for edit in edits:
            rel, old = edit[0], edit[1]
            count = edit[3] if len(edit) > 3 else 1
            files[rel] = files.get(rel, "") + (old + "x\n") * count
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return patch.Tree(root)

    def test_applies(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            with self.assertRaisesRegex(patch.PatchError, "the edit of task 071 is not there"):
                patch.verify_premium_for_everyone(tree)
            patch.premium_for_everyone(tree)
            patch.verify_premium_for_everyone(tree)
            # A second run is refused: nothing is left to edit.
            with self.assertRaises(patch.PatchError):
                patch.premium_for_everyone(tree)

    def test_upstream_changed(self):
        for i, edit in enumerate(patch.PREMIUM_FOR_EVERYONE_EDITS):
            changed = edit[1][:-2] + "~" + edit[1][-1]
            edits = [e if j != i else (edit[0], changed) + tuple(edit[2:]) for j, e in enumerate(patch.PREMIUM_FOR_EVERYONE_EDITS)]
            with self.subTest(edit=i), tempfile.TemporaryDirectory() as d:
                tree = self.tree(pathlib.Path(d), edits)
                with self.assertRaisesRegex(patch.PatchError, "occurrences"):
                    patch.premium_for_everyone(tree)

    def test_check(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            patch.premium_for_everyone(tree)
            for edit in patch.PREMIUM_FOR_EVERYONE_EDITS:
                rel, old, new = edit[0], edit[1], edit[2]
                patched = tree.read(rel)
                tree.write(rel, patched.replace(new, old))
                with self.subTest(file=rel), self.assertRaisesRegex(patch.PatchError, "the edit of task 071 is not there"):
                    patch.verify_premium_for_everyone(tree)
                tree.write(rel, patched)
            patch.verify_premium_for_everyone(tree)


class BusinessTest(unittest.TestCase):
    """The Business button shows without the purchase buttons; the ads switch
    of the Business section is not added (task 105)."""

    # The places as upstream writes them, shortened around the anchors.
    PLACES = {
        patch.SETTINGS_MAIN: ("void BuildPremiumSection(SectionBuilder &builder) {\n"
                              + patch.BUSINESS_KEPT[0][1] + "\n"
                              + patch.BUSINESS_EDITS[0][1] + "\t\t.onClick = [=] {},\n"
                              + patch.BUSINESS_EDITS[1][1] + patch.BUSINESS_KEPT[1][1] + "\t});\n}\n"),
        patch.SETTINGS_BUSINESS: (patch.BUSINESS_EDITS[2][1] + "\t\tstd::shared_ptr<BusinessState> state) {\n}\n\n"
                                  "void BuildBusinessSectionContent(\n\t\tSectionBuilder &builder) {\n\tif (controller) {\n"
                                  + patch.BUSINESS_EDITS[3][1]),
    }

    def tree(self, root, files=None):
        for rel in (patch.VERSION_H, patch.CMAKE_APP):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        for rel, text in (files or self.PLACES).items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return patch.Tree(root)

    def test_not_hidden_by_task_071(self):
        for _, old, new in patch.PREMIUM_FOR_EVERYONE_EDITS:
            self.assertNotIn("BuildPremiumSection", old + new)

    def test_patch_and_check(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            with self.assertRaisesRegex(patch.PatchError, "the Business edit of task 105 is not there"):
                patch.verify_business(tree)
            patch.business(tree)
            patch.verify_business(tree)
            main = tree.read(patch.SETTINGS_MAIN)
            # The purchase buttons are inside the condition, the Business button after it.
            opened = main.index("\tif (session->premiumCanBuy()) {\n")
            closed = main.index("\t} // pluma: the purchase buttons end here\n")
            self.assertLess(opened, main.index('u"main/premium"_q'))
            self.assertLess(main.index('u"main/premium"_q'), closed)
            self.assertLess(closed, main.index('u"main/business"_q'))
            self.assertEqual(main.count("{"), main.count("}"))
            business = tree.read(patch.SETTINGS_BUSINESS)
            self.assertNotIn("BuildSponsoredSection(builder", business)
            self.assertEqual(business.count("{"), business.count("}"))
            # A second run finds no upstream text.
            with self.assertRaises(patch.PatchError):
                patch.business(tree)

    def test_upstream_changed(self):
        for i, (rel, old, _) in enumerate(patch.BUSINESS_EDITS):
            files = dict(self.PLACES)
            files[rel] = files[rel].replace(old, old[:-2] + "~" + old[-1])
            with self.subTest(edit=i), tempfile.TemporaryDirectory() as d:
                tree = self.tree(pathlib.Path(d), files)
                with self.assertRaisesRegex(patch.PatchError, "0 occurrences"):
                    patch.business(tree)

    def test_check(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            patch.business(tree)
            # Each edit taken back.
            for rel, old, new in patch.BUSINESS_EDITS:
                patched = tree.read(rel)
                tree.write(rel, patched.replace(new, old))
                with self.subTest(edit=new[:40]), self.assertRaisesRegex(patch.PatchError, "is not there"):
                    patch.verify_business(tree)
                tree.write(rel, patched)
            # The section hidden whole again, as task 071 did, or the button moved.
            for rel, kept in patch.BUSINESS_KEPT:
                patched = tree.read(rel)
                tree.write(rel, patched.replace(kept, kept.replace("premiumPossible", "premiumCanBuy")
                                                .replace("BusinessId", "PremiumId")))
                with self.subTest(kept=kept[:40]), self.assertRaisesRegex(patch.PatchError, "not upstream's"):
                    patch.verify_business(tree)
                tree.write(rel, patched)
            # The switch added from somewhere else.
            patched = tree.read(patch.SETTINGS_BUSINESS)
            tree.write(patch.SETTINGS_BUSINESS, patched + "\tBuildSponsoredSection(builder, state);\n")
            with self.assertRaisesRegex(patch.PatchError, "the ads switch is still added"):
                patch.verify_business(tree)
            tree.write(patch.SETTINGS_BUSINESS, patched)
            patch.verify_business(tree)


class TranscriptionTest(unittest.TestCase):
    """The transcribe button (task 080) on files made of the texts the patch
    expects."""

    def tree(self, root, checks=patch.TRANSCRIBE_TTL_CHECKS, buttons=patch.TRANSCRIBE_BUTTONS):
        for rel in (patch.VERSION_H, patch.CMAKE_APP):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        files = {}
        for rel, s in checks:
            files[rel] = files.get(rel, "") + s + "x\n"
        for rel, s in buttons.items():
            files[rel] = files.get(rel, "") + s + "x\n"
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return patch.Tree(root)

    def test_applies(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            before = {rel: tree.read(rel) for rel, _ in patch.TRANSCRIBE_TTL_CHECKS}
            patch.transcription(tree)
            patch.verify_transcription(tree)
            self.assertEqual({rel: tree.read(rel) for rel, _ in patch.TRANSCRIBE_TTL_CHECKS}, before)

    def test_view_once_is_in_the_conditions(self):
        # Both places that make the button leave out a media with a ttl,
        # which a view-once message has.
        document, gif = (s for _, s in patch.TRANSCRIBE_TTL_CHECKS)
        self.assertIn("\t\tif ((media && media->ttlSeconds())\n", document)
        self.assertTrue(document.endswith("\t\t\tvoice->transcribe = nullptr;\n\t\t\tvoice->transcribeText = {};\n\t\t} else {\n"))
        self.assertIn("\tif (_data->isVideoMessage()\n\t\t&& (!media || !media->ttlSeconds())\n", gif)
        self.assertEqual([rel.rsplit("/", 1)[1] for rel, _ in patch.TRANSCRIBE_TTL_CHECKS],
                         ["history_view_document.cpp", "history_view_gif.cpp"])

    def test_upstream_changed(self):
        for i, (rel, s) in enumerate(patch.TRANSCRIBE_TTL_CHECKS):
            for changed in (s.replace("ttlSeconds", "ttl"), s + s):
                checks = [c if j != i else (rel, changed) for j, c in enumerate(patch.TRANSCRIBE_TTL_CHECKS)]
                with self.subTest(check=i, twice=changed == s + s), tempfile.TemporaryDirectory() as d:
                    tree = self.tree(pathlib.Path(d), checks)
                    with self.assertRaisesRegex(patch.PatchError, pathlib.PurePath(rel).name + ": [02] occurrences"):
                        patch.transcription(tree)
                    with self.assertRaisesRegex(patch.PatchError, pathlib.PurePath(rel).name + ": not upstream's"):
                        patch.verify_transcription(tree)
        for rel, s in patch.TRANSCRIBE_BUTTONS.items():
            for changed in (s.replace("_realParent", "item").replace("data()", "item"), s + s):
                buttons = dict(patch.TRANSCRIBE_BUTTONS, **{rel: changed})
                with self.subTest(button=rel, twice=changed == s + s), tempfile.TemporaryDirectory() as d:
                    tree = self.tree(pathlib.Path(d), buttons=buttons)
                    with self.assertRaisesRegex(patch.PatchError, pathlib.PurePath(rel).name + ": [02] occurrences"):
                        patch.transcription(tree)
                    with self.assertRaisesRegex(patch.PatchError, pathlib.PurePath(rel).name + ": another transcribe"):
                        patch.verify_transcription(tree)

    def test_another_button(self):
        # A button made anywhere else, or a second one in a known file, is a
        # surface the ttl conditions do not cover.
        for rel in (patch.SOURCES + "/history/view/media/history_view_photo.cpp",
                    patch.TRANSCRIBE_TTL_CHECKS[0][0]):
            with self.subTest(rel=rel), tempfile.TemporaryDirectory() as d:
                tree = self.tree(pathlib.Path(d))
                had = tree.read(rel) if (pathlib.Path(d) / rel).exists() else ""
                tree.write(rel, had + "\tauto b = std::make_unique<TranscribeButton>(item, false);\n")
                with self.assertRaisesRegex(patch.PatchError, pathlib.PurePath(rel).name + ": another transcribe button"):
                    patch.verify_transcription(tree)


class LoginCodeScreensTest(unittest.TestCase):
    """The edits of task 076 on files made of the texts they expect."""

    def tree(self, root, edits=patch.LOGIN_CODE_EDITS):
        for rel in (patch.VERSION_H, patch.CMAKE_APP):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        files = {patch.LANG: patch.LOGIN_CODE_STRINGS_AFTER}
        for rel, old, _ in edits:
            files[rel] = files.get(rel, "") + old + "x\n"
        for head, _, had in patch.LOGIN_CODE_BODIES:
            files[patch.INTRO_CODE] += head + "".join(f"\t{s}\n" for s in had) + "}\n"
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return patch.Tree(root)

    def test_applies(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            with self.assertRaisesRegex(patch.PatchError, "task 076"):
                patch.verify_login_code_screens(tree)
            patch.login_code_screens(tree)
            patch.verify_login_code_screens(tree)
            entries = {m["key"]: m["value"] for m in patch.lang_entries(tree.read(patch.LANG))}
            self.assertEqual({k: v for k, v in entries.items() if k.startswith("lng_pluma_code_")},
                             patch.LOGIN_CODE_STRINGS)
            # A second run is refused: nothing is left to edit.
            with self.assertRaises(patch.PatchError):
                patch.login_code_screens(tree)

    def test_texts(self):
        # The texts of the task, in tdesktop's placeholders and markup; each
        # names the real Telegram where the task's text does.
        s = patch.LOGIN_CODE_STRINGS
        self.assertEqual(len(s), 12)
        self.assertIn("**{phone_number}**", s["lng_pluma_code_telegram_about"])
        self.assertIn("**{phone_number}**", s["lng_pluma_code_failed_about"])
        self.assertTrue(s["lng_pluma_code_resend_in"].endswith(" {time}"))
        for key in ("lng_pluma_code_telegram_title", "lng_pluma_code_telegram_about", "lng_pluma_code_telegram_button",
                    "lng_pluma_code_failed_title", "lng_pluma_code_failed_about", "lng_pluma_code_failed_button"):
            self.assertIn("Telegram", s[key], key)
        for value in s.values():
            self.assertNotIn("SMS", value)
            self.assertIsNotNone(patch.LANG_ENTRY.fullmatch(f'"k" = "{value}";'), value)

    def test_upstream_changed(self):
        for i, (rel, old, new) in enumerate(patch.LOGIN_CODE_EDITS):
            changed = old[:-2] + "~" + old[-1]
            edits = [e if j != i else (rel, changed, new) for j, e in enumerate(patch.LOGIN_CODE_EDITS)]
            with self.subTest(edit=i), tempfile.TemporaryDirectory() as d:
                tree = self.tree(pathlib.Path(d), edits)
                with self.assertRaisesRegex(patch.PatchError, "occurrences"):
                    patch.login_code_screens(tree)

    def test_check(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            patch.login_code_screens(tree)
            for rel, old, new in patch.LOGIN_CODE_EDITS:
                patched = tree.read(rel)
                tree.write(rel, patched.replace(new, old))
                with self.subTest(rel=rel, new=new[:60]), self.assertRaisesRegex(patch.PatchError, "task 076"):
                    patch.verify_login_code_screens(tree)
                tree.write(rel, patched)
            code = tree.read(patch.INTRO_CODE)
            for head, body, _ in patch.LOGIN_CODE_BODIES:
                tree.write(patch.INTRO_CODE, code.replace(head + body, head + "\t_isFragment;"))
                with self.subTest(head=head), self.assertRaisesRegex(patch.PatchError, "task 076"):
                    patch.verify_login_code_screens(tree)
            tree.write(patch.INTRO_CODE, code + "\t_isFragment = false;\n")
            with self.assertRaisesRegex(patch.PatchError, "Fragment"):
                patch.verify_login_code_screens(tree)
            tree.write(patch.INTRO_CODE, code)
            lang = tree.read(patch.LANG)
            for key, value in patch.LOGIN_CODE_STRINGS.items():
                entry = f'"{key}" = "{value}";\n'
                for broken in (lang.replace(entry, ""), lang.replace(entry, entry.replace("Telegram", "Pluma")),
                               lang + entry):
                    if broken == lang:
                        continue
                    tree.write(patch.LANG, broken)
                    with self.subTest(key=key), self.assertRaisesRegex(patch.PatchError, key):
                        patch.verify_login_code_screens(tree)
            tree.write(patch.LANG, lang)
            patch.verify_login_code_screens(tree)


class NoAiEditorTest(unittest.TestCase):
    # The upstream files, made of the texts the edits expect and the ways to
    # the editor the guards count.
    def tree(self, root, edits=patch.NO_AI_EDITOR_EDITS):
        for rel in (patch.VERSION_H, patch.CMAKE_APP):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        files = {}
        for rel, s, count in patch.NO_AI_EDITOR_GUARDS:
            files[rel] = files.get(rel, "") + (s + "\n") * count
        for rel, old, _ in edits:
            files[rel] = files.get(rel, "") + old + "x\n"
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return patch.Tree(root)

    def test_applies(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            with self.assertRaisesRegex(patch.PatchError, "the AI editor is offered again"):
                patch.verify_no_ai_editor(tree)
            patch.no_ai_editor(tree)
            patch.verify_no_ai_editor(tree)
            with self.assertRaises(patch.PatchError):
                patch.no_ai_editor(tree)

    def test_buttons_never_show(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            patch.no_ai_editor(tree)
            self.assertIn("\tif (true // pluma:", tree.read(patch.AI_BUTTON_FACTORY))
            self.assertIn("\tif (false // pluma:", tree.read(patch.AI_IV_EDITOR))
            self.assertNotIn("ComposeAiApplyInPlace", tree.read(patch.AI_SHORTCUTS))

    def test_upstream_changed(self):
        for i, edit in enumerate(patch.NO_AI_EDITOR_EDITS):
            changed = edit[1][:-2] + "~" + edit[1][-1]
            edits = [e if j != i else (edit[0], changed) + tuple(edit[2:]) for j, e in enumerate(patch.NO_AI_EDITOR_EDITS)]
            with self.subTest(edit=i), tempfile.TemporaryDirectory() as d:
                tree = self.tree(pathlib.Path(d), edits)
                with self.assertRaisesRegex(patch.PatchError, "occurrences"):
                    patch.no_ai_editor(tree)

    def test_check(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            patch.no_ai_editor(tree)
            for i, (rel, old, new) in enumerate(patch.NO_AI_EDITOR_EDITS):
                patched = tree.read(rel)
                tree.write(rel, patched.replace(new, old))
                with self.subTest(edit=i), self.assertRaisesRegex(patch.PatchError, "the AI editor is offered again"):
                    patch.verify_no_ai_editor(tree)
                tree.write(rel, patched)
            patch.verify_no_ai_editor(tree)

    def test_another_way_in(self):
        for rel, s, _ in patch.NO_AI_EDITOR_GUARDS:
            with self.subTest(file=rel, text=s), tempfile.TemporaryDirectory() as d:
                tree = self.tree(pathlib.Path(d))
                patch.no_ai_editor(tree)
                tree.write(rel, tree.read(rel) + s + "\n")
                with self.assertRaisesRegex(patch.PatchError, "another way into the AI editor"):
                    patch.verify_no_ai_editor(tree)

    def test_lf_only_covers_the_edits(self):
        self.assertEqual(set(patch.no_ai_editor_edited()), {rel for rel, _, _ in patch.NO_AI_EDITOR_EDITS})


class CallParametersTest(unittest.TestCase):
    """The edits of task 077 on files made of the texts they expect, with
    as many of the guarded texts as the patched pinned upstream has."""

    def tree(self, root, edits=patch.CALL_PARAMETERS_EDITS):
        for rel in (patch.VERSION_H, patch.CMAKE_APP):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        files = {}
        for rel, old, _ in edits:
            files[rel] = files.get(rel, "") + old + "x\n"
        patched = dict(files)
        for rel, old, new in patch.CALL_PARAMETERS_EDITS:
            patched[rel] = patched[rel].replace(old, new)
        for rel, s, count in patch.CALL_PARAMETERS_GUARDS:
            missing = count - patched.get(rel, "").count(s)
            self.assertGreaterEqual(missing, 0, s)
            files[rel] = files.get(rel, "") + (s + "\n") * missing
            patched[rel] = patched.get(rel, "") + (s + "\n") * missing
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return patch.Tree(root)

    def test_applies(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            with self.assertRaisesRegex(patch.PatchError, "task 077"):
                patch.verify_call_parameters(tree)
            patch.call_parameters(tree)
            patch.verify_call_parameters(tree)
            # A second run is refused: nothing is left to edit.
            with self.assertRaises(patch.PatchError):
                patch.call_parameters(tree)

    def test_defaults_are_upstreams(self):
        # Without a key every value is the pinned tgcalls' own (A/B against
        # Telegram): Opus 60 ms at 32 * 1024 bit/s, a jitter floor of 50 ms,
        # the camera at 1000 * 1024 bit/s, no cap on the screen, no start
        # bitrate, no RNNoise, and upstream's field trials, extended only by
        # a range from the server.
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            patch.call_parameters(tree)
            v2 = tree.read(patch.TGCALLS_V2)
            for key, default in (("audio_ptime_ms", "60"), ("audio_max_bitrate_kbps", "32 * 1024"),
                                 ("audio_min_bitrate_kbps", "0"), ("audio_jitter_min_ms", "50"),
                                 ("video_max_bitrate_kbps", "1000 * 1024"), ("screen_max_bitrate_kbps", "0"),
                                 ("start_bitrate_kbps", "0"), ("video_fps", "0"), ("screen_fps", "0"),
                                 ("screen_max_size_px", "0")):
                self.assertRegex(v2, rf'_customParameters, "{key}", {re.escape(default)}, \d+, \d+\);\n', key)
            for member in ("int _audioPtimeMs = 60;", "int _audioMaxBitrateBps = 32 * 1024;",
                           "int _audioJitterBufferMinDelayMs = 50;", "bool _audioRnnoise = false;",
                           "int _videoMaxBitrateBps = 1000 * 1024;", "int _screencastMaxBitrateBps = 0;",
                           "int _startBitrateBps = 0;", "int _videoFps = 0;"):
                self.assertIn(f"    {member}", v2)
            # The camera keeps upstream's 30 unless the call sets a rate; the
            # screen keeps upstream's size and rate unless the call sets limits.
            self.assertIn("                if (_videoFps != 0) {\n", v2)
            self.assertIn("    int _adaptationFramerate = 0;", tree.read(patch.TGCALLS_CAPTURE_HEADER))
            self.assertEqual(tree.read(patch.TGCALLS_CAPTURE).count(
                ", _adaptationFramerate ? _adaptationFramerate : kMaxCaptureFramerate);\n"), 2)
            self.assertIn("SetCallScreenCaptureLimits(this, screenMaxSidePx, screenFps);\n", v2)
            helper = tree.read(patch.TGCALLS_SCREEN_HELPER)
            self.assertIn("std::atomic<int> CallScreenMaxSide{ 0 };\nstd::atomic<int> CallScreenFps{ 0 };\n", helper)
            self.assertIn("    if (const auto maxSide = followsCallLimits_ ? CallScreenMaxSide.load() : 0) {\n", helper)
            self.assertIn("(callFps > 0) ? (1000. / callFps) : _delayMs", helper)
            self.assertIn("\tbool followsCallLimits = false;\n", tree.read(patch.TGCALLS_SCREEN_SOURCE))
            self.assertIn("        if (_outgoingScreencastChannel && _screencastMaxBitrateBps != 0) {\n", v2)
            self.assertIn("            if (_startBitrateBps != 0) {\n", v2)
            self.assertIn("        if (audioMinBitrateBps != 0 && audioMinBitrateBps <= _audioMaxBitrateBps) {\n", v2)
            trials = re.search(r'std::string fieldTrials =\n((?:            "[^"]*";?\n)+)', v2)
            pinned_old = next(old for _, old, _ in patch.CALL_PARAMETERS_EDITS if "DeprecatedGlobalFieldTrials::Set(\n" in old)
            pinned = re.search(r'DeprecatedGlobalFieldTrials::Set\(\n((?:            "[^"]*"\n)+)        \);', pinned_old)
            self.assertIsNotNone(trials)
            self.assertIsNotNone(pinned)
            self.assertEqual(re.findall(r'"([^"]*)"', trials.group(1)), re.findall(r'"([^"]*)"', pinned.group(1)))

    def test_keys(self):
        # The keys the edits read are the server's (pkg/phonecalls/parameters.go
        # of the server repository), each listed in the comment of
        # CALL_PARAMETERS_EDITS with its range, which the reads use.
        keys = set()
        for _, _, new in patch.CALL_PARAMETERS_EDITS:
            keys |= set(re.findall(r'_customParameters, "([a-z0-9_]+)"', new))
        self.assertEqual(keys, set(patch.CALL_PARAMETER_KEYS))
        source = pathlib.Path(patch.__file__).read_text()
        reads = "".join(new for _, _, new in patch.CALL_PARAMETERS_EDITS)
        for key in keys:
            documented = re.search(rf"#   {key} +[^\n]*(?:\n#    +[^\n]*)*", source)
            self.assertIsNotNone(documented, key)
            limits = re.search(rf'_customParameters, "{key}", [^,]+, (\d+), (\d+)\);', reads)
            if key == "audio_ptime_ms":
                # The server's packet times, not every value of 10-120.
                self.assertIn("(10, 20, 40, 60 or 120)", documented.group(0))
                self.assertIn("if (_audioPtimeMs != 10 && _audioPtimeMs != 20 && _audioPtimeMs != 40 "
                              "&& _audioPtimeMs != 120) {\n            _audioPtimeMs = 60;", reads)
            elif limits:
                self.assertIn(f"({limits.group(1)}-{limits.group(2)})", documented.group(0), key)
            else:
                self.assertIn("(true/false)", documented.group(0), key)

    def test_screen_limits(self):
        # The screen capturers of calls, on Windows and Linux and on macOS,
        # follow the limits; nothing else sets the flag, so the previews of the
        # source chooser (desktop_capture_choose_source.cpp) keep their own.
        edited = [(rel, new) for rel, _, new in patch.CALL_PARAMETERS_EDITS if "followsCallLimits = */true" in new]
        self.assertEqual({rel for rel, _ in edited}, {patch.TGCALLS_SCREEN_WINDOWS_LINUX, patch.TGCALLS_SCREEN_MACOS})
        # A clear by a call that is no longer the owner keeps the limits of the
        # call that set them last; the engine sets them once and clears them in
        # its destructor.
        helper = next(new for rel, old, new in patch.CALL_PARAMETERS_EDITS
                      if rel == patch.TGCALLS_SCREEN_HELPER and "ShouldBeDesktopCapture" in old)
        self.assertIn("    if (CallScreenLimitsOwner == call) {\n", helper)
        self.assertIn("    std::lock_guard<std::mutex> lock(CallScreenLimitsMutex);\n", helper)
        destructor = next(new for rel, old, new in patch.CALL_PARAMETERS_EDITS if "~InstanceV2ImplInternal" in old)
        self.assertIn("ClearCallScreenCaptureLimits(this);", destructor)

    def test_upstream_changed(self):
        for i, (rel, old, new) in enumerate(patch.CALL_PARAMETERS_EDITS):
            changed = old[:-2] + "~" + old[-1]
            edits = [e if j != i else (rel, changed, new) for j, e in enumerate(patch.CALL_PARAMETERS_EDITS)]
            with self.subTest(edit=i), tempfile.TemporaryDirectory() as d:
                tree = self.tree(pathlib.Path(d), edits)
                with self.assertRaisesRegex(patch.PatchError, "occurrences"):
                    patch.call_parameters(tree)

    def test_check(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            patch.call_parameters(tree)
            for i, (rel, old, new) in enumerate(patch.CALL_PARAMETERS_EDITS):
                patched = tree.read(rel)
                tree.write(rel, patched.replace(new, old))
                with self.subTest(edit=i), self.assertRaisesRegex(patch.PatchError, "task 077"):
                    patch.verify_call_parameters(tree)
                tree.write(rel, patched)
            patch.verify_call_parameters(tree)

    def test_another_place(self):
        for rel, s, _ in patch.CALL_PARAMETERS_GUARDS:
            with self.subTest(file=rel, text=s), tempfile.TemporaryDirectory() as d:
                tree = self.tree(pathlib.Path(d))
                patch.call_parameters(tree)
                tree.write(rel, tree.read(rel) + s + "\n")
                with self.assertRaisesRegex(patch.PatchError, "another place sets"):
                    patch.verify_call_parameters(tree)

    def test_lf_only_covers_the_edits(self):
        self.assertEqual(set(patch.call_parameters_edited()), {rel for rel, _, _ in patch.CALL_PARAMETERS_EDITS})
        self.assertEqual({s for s, _ in patch.SUBMODULE_PATHS if s == patch.TGCALLS}, {patch.TGCALLS})
        # The files of tgcalls the patch reads are those the call parameters
        # (task 077) and end-to-end group calls (task 094) edit.
        self.assertEqual({patch.TGCALLS + "/" + p for s, p in patch.SUBMODULE_PATHS if s == patch.TGCALLS},
                         {rel for rel in patch.call_parameters_edited() + patch.group_calls_e2e_edited()
                          if rel.startswith(patch.TGCALLS + "/")})


class GroupCallsE2ETest(unittest.TestCase):
    """The edits of task 094 on files made of the texts they expect."""

    def tree(self, root, edits=patch.GROUP_CALLS_E2E_EDITS, spans=patch.GROUP_CALLS_E2E_SPANS):
        for rel in (patch.VERSION_H, patch.CMAKE_APP):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        files = {patch.LANG: patch.GROUP_CALLS_E2E_STRINGS_AFTER}
        for rel, old, _ in edits:
            files[rel] = files.get(rel, "") + old + "x\n"
        for rel, head, tail, _, had in spans:
            files[rel] = files.get(rel, "") + head + "".join(s + "\n" for s in had) + tail + "x\n"
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return patch.Tree(root)

    def test_applies(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            with self.assertRaisesRegex(patch.PatchError, "task 094"):
                patch.verify_group_calls_e2e(tree)
            patch.group_calls_e2e(tree)
            for rel, old, new in patch.GROUP_CALLS_E2E_EDITS:
                text = tree.read(rel)
                self.assertEqual(text.count(new), 1 if new else text.count(new))
                self.assertNotIn(old, text.replace(new, "") if new else text)
            for rel, head, _, block, had in patch.GROUP_CALLS_E2E_SPANS:
                text = tree.read(rel)
                self.assertNotIn(head, text)
                self.assertEqual(text.count(block), 1)
                for s in had:
                    self.assertNotIn(s, text)
            # A second run is refused: nothing is left to edit.
            with self.assertRaises(patch.PatchError):
                patch.group_calls_e2e(tree)

    def test_upstream_changed(self):
        for i, (rel, old, new) in enumerate(patch.GROUP_CALLS_E2E_EDITS):
            changed = old[:-2] + "~" + old[-1]
            edits = [e if j != i else (rel, changed, new) for j, e in enumerate(patch.GROUP_CALLS_E2E_EDITS)]
            with self.subTest(edit=i), tempfile.TemporaryDirectory() as d:
                tree = self.tree(pathlib.Path(d), edits)
                with self.assertRaisesRegex(patch.PatchError, "occurrences"):
                    patch.group_calls_e2e(tree)
        for i, (rel, head, tail, block, had) in enumerate(patch.GROUP_CALLS_E2E_SPANS):
            # A block without one of the texts it must hold is not upstream's.
            for s in had:
                spans = [e if j != i else (rel, head, tail, block, tuple(x for x in had if x != s))
                         for j, e in enumerate(patch.GROUP_CALLS_E2E_SPANS)]
                with self.subTest(span=i, text=s), tempfile.TemporaryDirectory() as d:
                    tree = self.tree(pathlib.Path(d), spans=spans)
                    with self.assertRaisesRegex(patch.PatchError, "has no"):
                        patch.group_calls_e2e(tree)

    def test_strings(self):
        # Pluma's own key, the one text the edits show, in the built-in
        # English; it names no Telegram.
        self.assertEqual(set(patch.GROUP_CALLS_E2E_STRINGS), {"lng_pluma_group_call_e2e_failed"})
        edits = "".join(new for _, _, new in patch.GROUP_CALLS_E2E_EDITS)
        for key, value in patch.GROUP_CALLS_E2E_STRINGS.items():
            self.assertTrue(key.startswith("lng_pluma_"))
            self.assertIn(f"tr::{key}(tr::now)", edits)
            self.assertNotIn("Telegram", value)
        # And the toast of a join block that could not be made, a key of task
        # 118's.
        self.assertEqual(re.findall(r"tr::(lng_pluma_\w+)", edits),
                         list(patch.GROUP_CALLS_E2E_STRINGS) + ["lng_pluma_group_call_join_failed"])
        self.assertIn("lng_pluma_group_call_join_failed", patch.UI_POLISH_STRINGS)

    def test_report_is_v1(self):
        # The fields are those of the example of PlumaE2EStatus v1 in ADR 0060
        # §5, all of them and no other.
        example = json.loads(
            '{"colibriClass":"PlumaE2EStatus","v":1,"seq":12,"height":41,"lastBlock":"9f3c0a1b2c3d4e5f",'
            '"offset0":42,"offset1":17,"error":0,"sendEpochs":["9f3c0a1b2c3d4e5f"],'
            '"decryptEpochs":["9f3c0a1b2c3d4e5f"],"unknownEpochs":[],"encrypted":250,"encryptFailed":0,'
            '"senders":[{"user":1000002,"ok":248,"unknownEpoch":0,"tooOld":0,"duplicate":1,"failed":0,'
            '"lastOkMs":40}]}')
        self.assertEqual(set(example), set(patch.E2E_STATUS_FIELDS))
        self.assertEqual(set(example["senders"][0]), set(patch.E2E_STATUS_SENDER_FIELDS))
        self.assertEqual(patch.E2E_STATUS_LIMITS, {
            "kStatusReportVersion": "1", "kStatusMaxEpochs": "15", "kStatusMaxUnknownEpochs": "8",
            "kStatusMaxSenders": "100", "kStatusMaxSize": "16 * 1024"})
        edits = "".join(new for _, _, new in patch.GROUP_CALLS_E2E_EDITS)
        for name, value in {**patch.E2E_STATUS_LIMITS, **patch.E2E_REJOIN_RULES}.items():
            self.assertEqual(len(re.findall(rf"\nconstexpr [\w:]+ {re.escape(name)} = {re.escape(value)};\n", edits)), 1,
                             name)

    def test_report_fields(self):
        # No field of the report could carry a key, a nonce, the emoji or a
        # frame: the list is closed, and every field is a count, a height,
        # an error code or a prefix of a public hash.
        self.assertEqual(len(set(patch.E2E_STATUS_FIELDS)), len(patch.E2E_STATUS_FIELDS))
        for field in patch.E2E_STATUS_FIELDS + patch.E2E_STATUS_SENDER_FIELDS:
            for word in ("key", "nonce", "emoji", "secret", "payload", "data"):
                self.assertNotIn(word, field.lower(), field)


class CallColorsTest(unittest.TestCase):
    """The table of Pluma's colours of calls (task 094)."""

    # The owner's gradients (2026-11-12) and the palette of task 017 of the
    # server repository, the dark one first.
    CONNECTING = ("#3a4a3c", "#4f6e52", "#2c3a2d", "#5b7a5e")
    CONNECTED = ("#5b7a5e", "#6f8f72", "#4f6e52", "#7fa082")
    WEAK = ("#8a5a44", "#a86b4c", "#7a4e3b", "#b97a55")
    SAGE = ("#131513", "#232623", "#2c3a2d", "#36473a", "#9dbb9f", "#7fa082", "#b2ceb4", "#5b7a5e", "#6f8f72",
            "#4f6e52", "#e3eae2")
    # The greys of Tinted for Telegram's greys with a blue cast (task 118):
    # windowSubTextFgOver, dialogsTextFg and windowSubTextFg of
    # brand/palette-night.txt.
    GREYS = {"callStatusFg": "windowSubTextFgOver", "groupCallMemberInactiveIcon": "dialogsTextFg",
             "groupCallMemberNotJoinedStatus": "windowSubTextFg"}

    def test_table(self):
        keys = [key for key, _, _ in patch.CALL_COLORS]
        self.assertEqual(len(keys), len(set(keys)))
        new = {key: value for key, telegram, value in patch.CALL_COLORS if telegram is None}
        gradients = {f"callBg{state}{i + 1}": colors[i] for state, colors in
                     (("Connecting", self.CONNECTING), ("Connected", self.CONNECTED), ("Weak", self.WEAK))
                     for i in range(4)}
        self.assertEqual(new, gradients)
        allowed = set(self.CONNECTING + self.CONNECTED + self.WEAK + self.SAGE)
        night = {key: new for key, _, new in patch.load_table(patch.BRAND / "palette-night.txt")}
        for key, grey in self.GREYS.items():
            self.assertIn((key, night[grey]), [(k, v) for k, _, v in patch.CALL_COLORS])
            self.assertTrue(patch.is_neutral(night[grey]), grey)
            allowed.add(night[grey])
        for key, telegram, value in patch.CALL_COLORS:
            with self.subTest(key=key):
                self.assertRegex(value, r"^#[0-9a-f]{6}([0-9a-f]{2})?$")
                self.assertTrue(patch.CALL_KEYS.fullmatch(key) and not patch.CALL_KEYS_OUTSIDE.fullmatch(key))
                if telegram == value:
                    # The answer, hang-up and leave buttons keep their colours.
                    self.assertRegex(key, r"callAnswer\w+|callHangup\w+|groupCallLeave\w+")
                else:
                    self.assertIn(value[:7], allowed)
                    self.assertFalse(patch.is_blue(value))
                    self.assertNotIn(value[1:7], patch.TELEGRAM_BLUES)
        # The gradients of Telegram's iOS app, as CallBackgroundLayer.swift
        # 108-124 has them, are among Telegram's colours of calls.
        for color in ("568FD6", "626ED5", "A667D5", "7664DA", "ACBD65", "459F8D", "53A4D1", "3E917A",
                      "C0508D", "F09536", "CE5081", "FC7C4C"):
            self.assertIn(color.lower(), patch.TELEGRAM_CALL_COLORS)

    def test_theme_call_colors(self):
        text = "windowBg: #ffffff;\ncallBg: #14191ff5; // popup\ngroupCallBg: groupCallMembersBg;\n"
        result = patch.theme_call_colors(text, "theme")
        self.assertEqual(result, "windowBg: #ffffff;\ncallBg: #2c3a2df2; // popup\ngroupCallBg: #2c3a2d;\n")
        # A key the theme leaves out stays to Classic.
        self.assertNotIn("callBgWeak1", result)
        with self.assertRaisesRegex(patch.PatchError, "theme: 2 occurrences of 'callBg:'"):
            patch.theme_call_colors(text + "callBg: #000000;\n", "theme")
        # A new key upstream added to Classic stops the patch.
        with self.assertRaisesRegex(patch.PatchError, "callBgWeak1 is there already"):
            patch.recolor("callBgWeak1: #000000;\n", [("callBgWeak1", "-", "#8a5a44")], "palette")

    def test_neutral(self):
        for value in ("#ffffff", "#000000", "#ffffff1f", "#222222", "#9aa29a", "#8c978c", "#a6aea6", "#8f8f8f"):
            self.assertTrue(patch.is_neutral(value), value)
        # Telegram's greys of calls lean to blue (task 118).
        for value in ("#61c0ff", "#8deb90", "#5b7a5e", "#b97a55", "windowBg", "#aaabac", "#84888f", "#91979e"):
            self.assertFalse(patch.is_neutral(value), value)


class UiPolishTest(unittest.TestCase):
    """The keys and colours of task 118 on files made of the texts the patch
    expects."""

    def tree(self, root, files):
        for rel in (patch.VERSION_H, patch.CMAKE_APP):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return patch.Tree(root)

    def test_strings(self):
        keys = list(patch.UI_POLISH_STRINGS)
        self.assertEqual(len(keys), len(set(keys)))
        for key, value in patch.UI_POLISH_STRINGS.items():
            with self.subTest(key=key):
                self.assertRegex(key, r"^lng_pluma_[a-z0-9_]+$")
                # One entry of lang.strings as the patch reads them back.
                entry = f'"{key}" = "{value}";\n'
                self.assertEqual([(m["key"], m["value"]) for m in patch.lang_entries(entry)], [(key, value)])
                self.assertNotIn("Telegram", value)
        # Lang::Hard: each function the key of one text, the incompatible
        # app's "{user}" kept for its callers.
        self.assertEqual(len({name for name, _, _ in patch.LANG_HARD}), len(patch.LANG_HARD))
        for _, key, _ in patch.LANG_HARD:
            self.assertIn(key, patch.UI_POLISH_STRINGS)
        body = patch.lang_hard_body()
        self.assertIn("inline QString CallErrorIncompatible() {\n"
                      "\treturn tr::lng_pluma_call_error_incompatible(tr::now, lt_user, u\"{user}\"_q);\n}\n", body)
        self.assertIn("{user}", patch.UI_POLISH_STRINGS["lng_pluma_call_error_incompatible"])
        self.assertIn("{index}", patch.UI_POLISH_STRINGS["lng_pluma_group_call_window_title"])

    def test_export_colors(self):
        style = "a { color: #168acd; }\n.x { background: #168ACD1f; }\n"
        rich = "a { color: #168acd; }\n"
        with tempfile.TemporaryDirectory() as d:
            table = (("#168acd", "#4f6e52", 2, 1),)
            with unittest.mock.patch.object(patch, "EXPORT_COLORS", table):
                tree = self.tree(pathlib.Path(d), {patch.EXPORT_CSS: style, patch.EXPORT_RICH_CSS: rich})
                patch.export_colors(tree)
                # The alpha of an eight-digit colour stays.
                self.assertEqual(tree.read(patch.EXPORT_CSS), "a { color: #4f6e52; }\n.x { background: #4f6e521f; }\n")
                self.assertEqual(tree.read(patch.EXPORT_RICH_CSS), "a { color: #4f6e52; }\n")
                # Another count stops the patch: upstream changed the colours.
                tree = self.tree(pathlib.Path(d), {patch.EXPORT_CSS: style + "b { color: #168acd; }\n",
                                                   patch.EXPORT_RICH_CSS: rich})
                with self.assertRaisesRegex(patch.PatchError, "style.css: 3 occurrences of #168acd, expected 2"):
                    patch.export_colors(tree)

    def test_export_colors_follow_the_tables(self):
        # The light colours are those of brand/palette-day.txt, the dark ones
        # those of CALL_COLORS, the counts of the pinned upstream's files.
        day = {key: new for key, _, new in patch.load_table(patch.BRAND / "palette-day.txt")}
        light = {"#168acd": day["windowActiveTextFg"], "#3892db": day["windowBgActive"],
                 "#40a6e2": day["windowBgActive"]}
        dark = {old: new for _, old, new in patch.CALL_COLORS if old}
        self.assertEqual({old: new for old, new, _, _ in patch.EXPORT_COLORS},
                         {**light, **{old: dark[old] for old, _, _, _ in patch.EXPORT_COLORS if old not in light}})


class ServiceAccountTest(unittest.TestCase):
    """The service account (task 080) on files made of the texts the patch
    expects."""

    def tree(self, root, lang=patch.SERVICE_ACCOUNT_OLD, uses=patch.SERVICE_ACCOUNT_USES):
        for rel in (patch.VERSION_H, patch.CMAKE_APP):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        files = {patch.LANG: '"lng_status_service_notifications" = "service notifications";\n' + lang,
                 patch.PEER_VALUES: "".join(s + "x\n" for s in uses)}
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return patch.Tree(root)

    def test_applies(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            with self.assertRaisesRegex(patch.PatchError, "task 080"):
                patch.verify_service_account(tree)
            values = tree.read(patch.PEER_VALUES)
            patch.service_account(tree)
            patch.verify_service_account(tree)
            entries = {m["key"]: m["value"] for m in patch.lang_entries(tree.read(patch.LANG))}
            self.assertEqual(entries, {"lng_status_service_notifications": "service notifications",
                                       "lng_status_support": "service account"})
            self.assertEqual(tree.read(patch.PEER_VALUES), values)
            # A second run is refused: nothing is left to edit.
            with self.assertRaises(patch.PatchError):
                patch.service_account(tree)

    def test_text(self):
        # In the lower case of tdesktop's status lines, and not the words of
        # the account of service notifications.
        self.assertEqual(patch.SERVICE_ACCOUNT_TEXT, "service account")
        self.assertEqual(patch.SERVICE_ACCOUNT_NEW, '"lng_status_support" = "service account";\n')
        self.assertIsNotNone(patch.LANG_ENTRY.fullmatch(patch.SERVICE_ACCOUNT_NEW.strip()))
        self.assertEqual([s.split("user->")[1].split("(")[0] for s in patch.SERVICE_ACCOUNT_USES],
                         ["isSupport", "isServiceUser"])

    def test_upstream_changed(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d), lang='"lng_status_support" = "help desk";\n')
            with self.assertRaisesRegex(patch.PatchError, "lang.strings: 0 occurrences"):
                patch.service_account(tree)
        for i, use in enumerate(patch.SERVICE_ACCOUNT_USES):
            for changed in (use.replace("user->is", "user->was"), use + use):
                uses = [u if j != i else changed for j, u in enumerate(patch.SERVICE_ACCOUNT_USES)]
                with self.subTest(use=i, changed=changed), tempfile.TemporaryDirectory() as d:
                    tree = self.tree(pathlib.Path(d), uses=uses)
                    with self.assertRaisesRegex(patch.PatchError, "data_peer_values.cpp: [02] occurrences"):
                        patch.service_account(tree)
                    # Nothing was written.
                    self.assertIn(patch.SERVICE_ACCOUNT_OLD, tree.read(patch.LANG))

    def test_check(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            patch.service_account(tree)
            lang = tree.read(patch.LANG)
            for broken in (lang.replace(patch.SERVICE_ACCOUNT_NEW, ""),
                           lang.replace(patch.SERVICE_ACCOUNT_NEW, patch.SERVICE_ACCOUNT_OLD),
                           lang.replace(patch.SERVICE_ACCOUNT_NEW, '"lng_status_support" = "Service account";\n'),
                           lang + patch.SERVICE_ACCOUNT_NEW, lang + patch.SERVICE_ACCOUNT_OLD):
                tree.write(patch.LANG, broken)
                with self.subTest(lang=broken), self.assertRaisesRegex(patch.PatchError, "lang.strings: lng_status_support"):
                    patch.verify_service_account(tree)
            tree.write(patch.LANG, lang)
            values = tree.read(patch.PEER_VALUES)
            for i, use in enumerate(patch.SERVICE_ACCOUNT_USES):
                tree.write(patch.PEER_VALUES, values.replace(use, use.replace("user->is", "user->was")))
                with self.subTest(use=i), self.assertRaisesRegex(patch.PatchError, "data_peer_values.cpp: "):
                    patch.verify_service_account(tree)
            tree.write(patch.PEER_VALUES, values)
            patch.verify_service_account(tree)

    def test_another_use(self):
        for rel in (patch.PEER_VALUES, patch.SOURCES + "/boxes/peer_list_box.cpp"):
            with self.subTest(rel=rel), tempfile.TemporaryDirectory() as d:
                tree = self.tree(pathlib.Path(d))
                patch.service_account(tree)
                had = tree.read(rel) if rel == patch.PEER_VALUES else ""
                tree.write(rel, had + "\tsetStatusText(tr::lng_status_support(tr::now));\n")
                with self.assertRaisesRegex(patch.PatchError, "another use of lng_status_support"):
                    patch.verify_service_account(tree)

    def test_lf_only_covers_the_edits(self):
        self.assertEqual(patch.service_account_edited(), (patch.LANG,))



class MapLibrePickerTest(unittest.TestCase):
    """The files of the page (location-picker/), without upstream."""

    def test_files_are_the_pinned_release(self):
        files = patch.maplibre_files()
        self.assertEqual(sorted(files), sorted([patch.PICKER_JS] + [patch.PICKER_HTML + "/" + name
                                                                    for _, name, _ in patch.MAPLIBRE_FILES]))
        js = files[patch.PICKER_HTML + "/maplibre-gl.js"].decode("utf-8")
        self.assertIn(f"/maplibre-gl-js/blob/v{patch.MAPLIBRE_VERSION}/LICENSE.txt", js[:300])
        # One file that carries its worker (MapLibre GL JS 5), not the
        # module of version 6 with a worker beside it.
        self.assertIn("maplibregl.setWorkerUrl(window.URL.createObjectURL(new Blob(", js)
        self.assertIn("Redistributions in binary form must reproduce the above copyright notice",
                      files[patch.PICKER_HTML + "/maplibre-gl-license.txt"].decode("utf-8"))
        self.assertIn(f"MapLibre GL JS {patch.MAPLIBRE_VERSION}", (patch.PICKER_DIR / "README.md").read_text())

    def test_changed_file(self):
        with tempfile.TemporaryDirectory() as d:
            copy = pathlib.Path(d)
            for source, _, _ in patch.MAPLIBRE_FILES:
                (copy / source).write_bytes((patch.PICKER_DIR / source).read_bytes())
            (copy / "picker.js").write_bytes((patch.PICKER_DIR / "picker.js").read_bytes())
            with open(copy / "maplibre-gl.css", "ab") as f:
                f.write(b"\n")
            with unittest.mock.patch.object(patch, "PICKER_DIR", copy), \
                    self.assertRaisesRegex(patch.PatchError, "maplibre-gl.css: not MapLibre GL JS 5.24.0"):
                patch.maplibre_files()

    def test_page(self):
        js = (patch.PICKER_DIR / "picker.js").read_text()
        self.assertNotIn("mapbox", js.lower())
        # The functions the app calls (location_picker.cpp) and the events it
        # takes, upstream's and the error of a map that cannot start.
        for s in ("\tinit: function (params) {\n", "\tupdateStyles: function (styles) {\n",
                  "\tnarrowTo: function (point) {\n", "\tsend: function () {\n",
                  "event: 'move_start'", "event: 'move_end'", "event: 'send'", "event: 'error'"):
            self.assertIn(s, js)
        self.assertIn("if (location.hostname != 'desktop-app-resource') {", js)
        self.assertIn("transformRequest: LocationPicker.request,", js)
        self.assertIn("attributionControl: { compact: false },", js)

    def test_upstream_paths(self):
        self.assertIn(patch.PICKER_HTML, patch.UPSTREAM_PATHS)
        self.assertIn(patch.PICKER_QRC, patch.UPSTREAM_PATHS)

    def test_lf_only_covers_the_edits(self):
        self.assertEqual(set(patch.maplibre_picker_edited()),
                         {patch.LOCATION_PICKER, patch.LOCATION_PICKER_H, patch.CREATE_POLL_BOX,
                          patch.BUSINESS_LOCATION, patch.PICKER_QRC})


class MusicTest(unittest.TestCase):
    """The catalog of the Music section (music/): its sources copied into the app and listed for
    CMake, its table of texts, no address but Pluma's and no name of the engine (task 141 of the
    server repository)."""

    # A name standing for the engine's in these tests: the check knows the real one by its hash.
    STAND_IN = "zephyr"

    @staticmethod
    def tree(root):
        files = {
            patch.VERSION_H: "",
            patch.CMAKE_APP: "target_precompile_headers(Telegram PRIVATE x)\n" + patch.MUSIC_SOURCES_AFTER
            + "    api/api_x.cpp\n)\n",
            patch.TD_UI_CMAKE: "set(style_files\n    ui/td_common.style\n" + patch.MUSIC_STYLES_BEFORE
            + "    x.style\n)\n",
            patch.LANG: '"lng_a" = "A";\n' + patch.MUSIC_STRINGS_BEFORE,
            patch.SOURCES + "/api/api_x.cpp": "void F() {}\n",
        }
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return patch.Tree(root)

    def catalog(self, root, files=None, strings=None):
        """A copy of music/ in root with files ({name under src: text}) added and the table
        replaced by strings; patch reads it while the context lasts."""
        copy = root / "music"
        copy.mkdir(parents=True)
        for p in sorted(patch.MUSIC.rglob("*")):
            if p.is_file():
                (copy / p.relative_to(patch.MUSIC)).parent.mkdir(parents=True, exist_ok=True)
                (copy / p.relative_to(patch.MUSIC)).write_bytes(p.read_bytes())
        for rel, text in (files or {}).items():
            (copy / "src" / rel).parent.mkdir(parents=True, exist_ok=True)
            (copy / "src" / rel).write_text(text, encoding="utf-8")
        if strings is not None:
            (copy / "strings.json").write_text(json.dumps(strings, ensure_ascii=False), encoding="utf-8")
        return unittest.mock.patch.multiple(patch, MUSIC=copy, MUSIC_SOURCES=copy / "src")

    @staticmethod
    def table(text, *more):
        """The table with the section's title in text, {language: text}, and more strings."""
        keys = {"android": "PlumaMusic", "ios": "Pluma.Music.Title", "macos": "Pluma.Music.Title",
                "tdesktop": "lng_pluma_music_title", "webk": "Pluma.Music.Title"}
        return {"strings": [{"keys": keys, "text": text}, *more]}

    def test_catalog(self):
        files = patch.music_sources()
        self.assertEqual(set(files), {f"{patch.SOURCES}/pluma_music/pluma_music{name}" for name in (
            ".style", "_capability.h", "_layout.h", "_order.h", "_palette.h", "_report.h",
            *(f"_{part}.{suffix}" for part in ("actions", "attach", "bar", "bubble", "chat", "cover", "downloads", "full", "glass",
                                               "home", "ink", "line", "listening", "lyrics", "media", "notice", "page", "place", "player",
                                               "privacy", "queue", "rows", "section", "session", "share", "shelf", "sidebar",
                                               "storage", "tracks", "transfer_view", "transfers", "types") for suffix in ("cpp", "h")))})
        strings = patch.music_strings()
        self.assertEqual(strings["lng_pluma_music_title"], "Music")
        # The charts are "CIS" and "World" (owner, 2026-12-21), not a country.
        self.assertEqual((strings["lng_pluma_music_home_chart_cis"], strings["lng_pluma_music_home_chart_world"]),
                         ("Top: CIS", "Top: World"))
        patch.check_music_sources(files, strings)
        self.assertEqual(patch.MUSIC_HOSTS_ALLOWED, frozenset({"oauth.sckra.dev"}))
        # The style the section includes is the one the catalog's .style generates.
        self.assertIn('#include "styles/style_pluma_music.h"\n', files[f"{patch.SOURCES}/pluma_music/pluma_music_section.cpp"])

    def test_applies(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            with self.assertRaises(patch.PatchError):
                patch.verify_music(tree)
            patch.music(tree)
            patch.verify_music(tree)
            self.assertEqual(tree.read(patch.LANG), '"lng_a" = "A";\n\n' + patch.music_entries(patch.music_strings())
                             + patch.MUSIC_STRINGS_BEFORE)
            self.assertIn("    pluma_music/pluma_music_types.h\n\n    api/api_x.cpp\n", tree.read(patch.CMAKE_APP))
            self.assertIn("    ui/td_common.style\n    pluma_music/pluma_music.style\n)\n",
                          tree.read(patch.TD_UI_CMAKE))
            # A second run finds the folder there and writes nothing.
            before = {p: p.read_bytes() for p in pathlib.Path(d).rglob("*") if p.is_file()}
            with self.assertRaisesRegex(patch.PatchError, "upstream has the folder"):
                patch.music(tree)
            self.assertEqual({p: p.read_bytes() for p in pathlib.Path(d).rglob("*") if p.is_file()}, before)

    def test_upstream_has_it(self):
        with tempfile.TemporaryDirectory() as d:
            tree = self.tree(pathlib.Path(d))
            tree.write(patch.LANG, '"lng_pluma_music_title" = "x";\n' + patch.MUSIC_STRINGS_BEFORE)
            with self.assertRaisesRegex(patch.PatchError, "upstream has the key lng_pluma_music_title"):
                patch.music(tree)

    def test_foreign_address(self):
        # Any host, IP address or URL in a literal of the catalog fails, wherever it goes.
        for literal in ("https://www.youtube.com/watch?v=x", "//i.ytimg.com/vi/x", "i.ytimg.com", "music.yandex.ru",
                        "rr1---sn.googlevideo.com", "10.0.0.1", "192.168.0.139:8443", "2001:db8::1", "[::1]",
                        "localhost", "file:///tmp/x", "https", "wss", "mailto:a@b.c", "user@example.com",
                        "WWW.YOUTUBE.COM"):
            with self.subTest(literal=literal), tempfile.TemporaryDirectory() as d:
                bad = f'namespace PlumaMusic {{\nconst auto kSource = u"{literal}"_q;\n}} // namespace PlumaMusic\n'
                with self.catalog(pathlib.Path(d), {"pluma_music_source.cpp": bad}):
                    with self.assertRaisesRegex(patch.PatchError, "talks to Pluma only"):
                        patch.check_music_sources(patch.music_sources(), patch.music_strings())
                    with self.assertRaisesRegex(patch.PatchError, "talks to Pluma only"):
                        patch.music(self.tree(pathlib.Path(d) / "tree"))
        # In a raw string, behind an escape, in a style, and in a text of the table too.
        for name, text in (("pluma_music_source.cpp", 'const auto k = R"(api.example.com)";\n'),
                           ("pluma_music_source.cpp", 'const auto k = "https\\x3a//x.example.org";\n'),
                           ("pluma_music_extra.style", 'plumaMusicIcon: icon{{ "cdn.example.net/icon", windowFg }};\n')):
            with self.subTest(text=text), tempfile.TemporaryDirectory() as d:
                with self.catalog(pathlib.Path(d), {name: text}):
                    with self.assertRaisesRegex(patch.PatchError, "talks to Pluma only"):
                        patch.check_music_sources(patch.music_sources(), patch.music_strings())
        with tempfile.TemporaryDirectory() as d:
            with self.catalog(pathlib.Path(d), strings=self.table({"en": "Music from youtube.com"})):
                with self.assertRaisesRegex(patch.PatchError, "'youtube.com' is not an address of Pluma"):
                    patch.music_strings()
        # What the code writes and is no address passes: dotted names of the code, files,
        # formats, a comment's link.
        for literal in ("Ui::Text", "tracks.db", "cover.jpg", "%1:%2", "pluma_music", "1.2.3", "a.b",
                        "styles/style_pluma_music.h", "menu/passcode_winhello"):
            with self.subTest(literal=literal):
                self.assertEqual(patch.addresses(literal), [])
        self.assertEqual(patch.code_literals('// https://example.com\n/* http://example.org */\nx(u"a"_q);'), ["a"])
        # The allow list lets Pluma's own hosts through, and nothing else.
        with unittest.mock.patch.object(patch, "MUSIC_HOSTS_ALLOWED", frozenset({"pluma.chat"})):
            self.assertEqual(patch.addresses("https://pluma.chat/dl"), [])
            self.assertEqual(patch.addresses("pluma.chat"), [])
            self.assertEqual(patch.addresses("https://web.pluma.chat"), ["https://web.pluma.chat"])

    def test_user_texts(self):
        # A text the user sees is a key of the table.
        for body in ('void F(not_null<Ui::FlatLabel*> l) { l->setText(u"Play"_q); }\n',
                     'void F(QWidget *w) { Ui::CreateChild<Ui::FlatLabel>(w, u"Музыка"_q, st::x); }\n',
                     'void F(QWidget *w) { object_ptr<Ui::FlatLabel>(w, rpl::single(u"Music"_q)); }\n',
                     'void F(std::shared_ptr<Ui::Show> s) { s->showToast(QString("Nothing found")); }\n',
                     'void F(QWidget *w) { Ui::CreateChild<Ui::RoundButton>(w, rpl::single(QString("Play")), st::x); }\n'):
            with self.subTest(body=body), tempfile.TemporaryDirectory() as d:
                with self.catalog(pathlib.Path(d), {"pluma_music_text.cpp": body}):
                    with self.assertRaisesRegex(patch.PatchError, "not a key of music/strings.json"):
                        patch.check_music_sources(patch.music_sources(), patch.music_strings())
        for body in ('void F(QWidget *w) { Ui::CreateChild<Ui::FlatLabel>(w, tr::lng_pluma_music_title(), st::x); }\n',
                     'void F() { const auto key = u"pluma_music"_q; }\n',
                     'void F(not_null<Ui::FlatLabel*> l) { l->setText(u" · "_q); }\n',
                     '// l->setText(u"Play"_q);\nvoid F() {}\n'):
            with self.subTest(body=body):
                self.assertEqual(patch.code_user_texts(body), [])
        # A key of the section the table lacks fails; a key of the table the app does not use is
        # another client's string.
        with tempfile.TemporaryDirectory() as d:
            missing = 'void F() { tr::lng_pluma_music_play(tr::now); }\n'
            with self.catalog(pathlib.Path(d), {"pluma_music_keys.cpp": missing}):
                with self.assertRaisesRegex(patch.PatchError, "lng_pluma_music_play is not in music/strings.json"):
                    patch.check_music_sources(patch.music_sources(), patch.music_strings())
        with tempfile.TemporaryDirectory() as d:
            menu = {"keys": {"android": "PlumaMusicMenu", "ios": "Pluma.Music.Menu", "macos": "Pluma.Music.Menu",
                             "tdesktop": "lng_pluma_music_menu", "webk": "Pluma.Music.Menu"}, "text": {"en": "Menu"}}
            table = json.loads((patch.MUSIC / "strings.json").read_text(encoding="utf-8"))
            with self.catalog(pathlib.Path(d), strings={"strings": [*table["strings"], menu]}):
                tree = self.tree(pathlib.Path(d) / "tree")
                patch.music(tree)
                patch.verify_music(tree)
                self.assertIn('"lng_pluma_music_menu" = "Menu";\n', tree.read(patch.LANG))

    def test_table(self):
        good = self.table({"en": "Music", "ru": "Музыка"})
        without_web = json.loads(json.dumps(good))
        del without_web["strings"][0]["keys"]["webk"]
        outside = json.loads(json.dumps(good))
        outside["strings"][0]["keys"]["tdesktop"] = "lng_music_title"
        for what, table, error in (
                ("the old form", {"lng_pluma_music_title": {"en": "Music"}}, "not {"),
                ("no English", self.table({"ru": "Музыка"}), "no English text"),
                ("a key outside the section", outside, "not of the form"),
                ("a client without a key", without_web, "expected one of each"),
                ("an empty text", self.table({"en": " "}), "empty text"),
                ("two lines", self.table({"en": "Music\nnow"}), "not one line"),
                ("Telegram", self.table({"en": "Telegram Music"}), "names Telegram")):
            with self.subTest(what=what), tempfile.TemporaryDirectory() as d:
                with self.catalog(pathlib.Path(d), strings=table):
                    with self.assertRaisesRegex(patch.PatchError, error):
                        patch.music_strings()
        # The other languages are the other clients' and the server's.
        with tempfile.TemporaryDirectory() as d:
            with self.catalog(pathlib.Path(d), strings=good):
                self.assertEqual(patch.music_strings(), {"lng_pluma_music_title": "Music"})
        # Quotes become the escapes of lang.strings.
        with tempfile.TemporaryDirectory() as d:
            with self.catalog(pathlib.Path(d), strings=self.table({"en": 'Say "hi"'})):
                self.assertEqual(patch.music_entries(patch.music_strings()), '"lng_pluma_music_title" = "Say \\"hi\\"";\n')

    def test_sources(self):
        for name, error in (("notes.txt", "alone, in one folder"), ("sub/pluma_music_x.cpp", "alone, in one folder"),
                            ("music_player.cpp", "start with pluma_music")):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as d:
                with self.catalog(pathlib.Path(d), {name: "void F() {}\n"}):
                    with self.assertRaisesRegex(patch.PatchError, error):
                        patch.music_sources()

    def test_engine_name(self):
        stand_in = hashlib.sha256(self.STAND_IN.encode()).hexdigest()
        with unittest.mock.patch.object(patch, "ENGINE_NAME_SHA256", stand_in):
            for text in ("Zephyr", "zephyr", "ZEPHYR", "ZephyrClient", "zephyr_url", "the zephyr-engine", "musicZephyr2"):
                with self.subTest(text=text):
                    self.assertTrue(patch.engine_name_found(text))
            for text in ("Zephyrs", "zephyrine", "Music", ""):
                with self.subTest(text=text):
                    self.assertFalse(patch.engine_name_found(text))
            with tempfile.TemporaryDirectory() as d:
                with self.catalog(pathlib.Path(d), {"pluma_music_zephyr.cpp": "void F() {}\n"}):
                    with self.assertRaisesRegex(patch.PatchError, "names the engine"):
                        patch.check_music_sources(patch.music_sources(), patch.music_strings())

    def test_repository_never_names_the_engine(self):
        # Every file of the repository, by name and by text, the checkout of upstream aside.
        skipped = {".git", "upstream", "out", "__pycache__"}
        checked = 0
        for p in sorted(ROOT.rglob("*")):
            parts = p.relative_to(ROOT).parts
            if parts[0] in skipped or "__pycache__" in parts or p.is_symlink() or not p.is_file():
                continue
            with self.subTest(file=p.relative_to(ROOT).as_posix()):
                self.assertFalse(patch.engine_name_found(p.relative_to(ROOT).as_posix()))
                try:
                    text = p.read_bytes().decode("utf-8")
                except UnicodeDecodeError:
                    continue
                self.assertFalse(patch.engine_name_found(text))
                checked += 1
        self.assertGreater(checked, 20)


class MusicIconsTest(unittest.TestCase):
    """The icons of the Music section (music/icons)."""

    def test_icons(self):
        icons = patch.music_icons()
        self.assertTrue(icons)
        good = next(iter(icons.values()))
        for name, text, message in (("extra.png", good, "svg icons alone"), ("Extra.svg", good, "svg icons alone"),
                                    ("extra.svg", good.replace("<svg ", '<svg href="https://i.ytimg.com/x" '), "ytimg"),
                                    ("extra.svg", "<html></html>", "not an icon")):
            with self.subTest(name=name, message=message), tempfile.TemporaryDirectory() as d:
                (pathlib.Path(d) / name).write_text(text, encoding="utf-8")
                with unittest.mock.patch.object(patch, "MUSIC_ICONS", pathlib.Path(d)):
                    with self.assertRaisesRegex(patch.PatchError, message):
                        patch.music_icons()


class MusicSchemaTest(unittest.TestCase):
    """The Music section's schema (task 143 of the server repository) without the upstream:
    music/pluma_own.tl by the rules of the generator that reads it, and the capability."""

    LINE = re.compile(r"([\w.]+)#([0-9a-f]{8})((?: \w+:[\w.<>?#]+)*) = ([\w.<>]+);")

    def test_ids(self):
        # Each id is the CRC32 of its line, as generate_tl.py of lib_tl counts it (and leaves out a
        # line whose id is another), and every line is under the capability "music".
        constructors, methods = patch.music_schema_lines()
        lines = constructors.splitlines() + methods.splitlines()
        self.assertEqual((len(constructors.splitlines()), len(methods.splitlines())), (52, 34))
        for line in lines:
            with self.subTest(line=line.partition(" ")[0]):
                m = self.LINE.fullmatch(line)
                self.assertIsNotNone(m, line)
                clean = re.sub(r" [a-zA-Z0-9_]+:flags2?\.[0-9]+\?true", "", f"{m.group(1)}{m.group(3)} = {m.group(4)}")
                clean = clean.replace("<", " ").replace(">", " ").replace("  ", " ").strip()
                self.assertEqual(m.group(2), f"{binascii.crc32(clean.encode()):08x}")
        names = [line.partition("#")[0] for line in lines]
        ids = [line.partition("#")[2][:8] for line in lines]
        self.assertEqual((len(set(names)), len(set(ids))), (86, 86))
        text = patch.MUSIC_SCHEMA.read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"(?m)^// capability: (.+)$", text), ["music 1", "music 2", "music 3", "music 4"])
        self.assertLess(text.index("// capability: music 1"), text.index(lines[0]))

    def test_capability_is_gated(self):
        # The build declares the section; 0 is a build that declares nothing.
        source = patch.music_sources()[patch.MUSIC_CAPABILITY_H]
        self.assertEqual(patch.music_capability(source), 4)
        self.assertIn("\tif constexpr (kCapability > 0) {\n\t\tauto list = params.v;\n", source)
        self.assertIn("\t} else {\n\t\treturn params;\n\t}\n", source)
        none = source.replace("kCapability = 4;", "kCapability = 0;")
        self.assertEqual(patch.music_capability(none), 0)
        with self.assertRaisesRegex(patch.PatchError, "kCapability 5, music/pluma_own.tl has"):
            patch.music_capability(source.replace("kCapability = 4;", "kCapability = 5;"))
        with self.assertRaisesRegex(patch.PatchError, "0 definitions"):
            patch.music_capability("")


if __name__ == "__main__":
    unittest.main()
