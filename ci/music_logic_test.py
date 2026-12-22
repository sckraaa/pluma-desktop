#!/usr/bin/env python3
"""The logic of the Music section that needs no app (tasks 144 and 146 of the
server repository): the order of a queue, when the server is told of what plays,
the colours of the cards and how they share the width. The headers are of the standard library alone, so
music/tests is compiled by itself and run here; the rest of the section is
compiled with the app.

Run: python3 -I -m unittest discover -s ci -p '*_test.py'"""

import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

TEST = pathlib.Path(__file__).resolve().parent.parent / "music" / "tests" / "pluma_music_logic_test.cpp"
COMPILER = next((path for path in map(shutil.which, ("c++", "clang++", "g++")) if path), None)


@unittest.skipIf(not os.environ.get("CI") and COMPILER is None, "no C++ compiler")
class MusicLogicTest(unittest.TestCase):
    def test_logic(self):
        with tempfile.TemporaryDirectory() as d:
            binary = str(pathlib.Path(d) / "logic")
            built = subprocess.run([COMPILER, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-o", binary, str(TEST)],
                                   capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            run = subprocess.run([binary], capture_output=True, text=True, timeout=60)
            self.assertEqual((run.returncode, run.stdout), (0, "ok\n"), run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
