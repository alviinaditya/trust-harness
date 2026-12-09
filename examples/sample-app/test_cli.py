import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from notes import cli


def run(path: Path, *args: str) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        cli.main(["--file", str(path), *args])
    return out.getvalue()


class CliTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "notes.json"

    def test_add_then_list_numbers_notes(self):
        self.assertEqual(run(self.path, "add", "milk"), "added note 1\n")
        run(self.path, "add", "eggs")
        self.assertEqual(run(self.path, "list"), "1. milk\n2. eggs\n")

    def test_find_prints_matches_only(self):
        run(self.path, "add", "milk")
        run(self.path, "add", "eggs")
        self.assertEqual(run(self.path, "find", "egg"), "eggs\n")

    def test_find_ignores_case(self):
        run(self.path, "add", "Buy Milk")
        self.assertEqual(run(self.path, "find", "milk"), "Buy Milk\n")

    def test_find_prints_nothing_without_match(self):
        run(self.path, "add", "milk")
        self.assertEqual(run(self.path, "find", "zzz"), "")
