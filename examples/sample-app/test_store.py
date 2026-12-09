import tempfile
import unittest
from pathlib import Path

from notes import store


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "notes.json"

    def test_missing_file_is_empty(self):
        self.assertEqual(store.load(self.path), [])

    def test_add_appends_and_counts(self):
        self.assertEqual(store.add(self.path, "milk"), 1)
        self.assertEqual(store.add(self.path, "eggs"), 2)
        self.assertEqual(store.load(self.path), ["milk", "eggs"])

    def test_find_ignores_case(self):
        store.add(self.path, "Buy Milk")
        store.add(self.path, "call Ada")
        self.assertEqual(store.find(self.path, "milk"), ["Buy Milk"])
        self.assertEqual(store.find(self.path, "zzz"), [])
