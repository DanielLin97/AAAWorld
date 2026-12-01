import tempfile
import unittest
from pathlib import Path

from .ladder_manifest import make_manifest


class FirstRoundManifestTest(unittest.TestCase):
    def test_catalog_paths_and_actual_harness(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry = root / "builds" / "game-0034" / "index.html"
            entry.parent.mkdir(parents=True)
            entry.touch()
            output = root / "results" / "manifest.jsonl"
            for harness, strategy in [("OpenCode", "Single-shot"), ("Codex", "Shared-R1")]:
                with self.subTest(harness=harness):
                    row, = make_manifest(root / "builds", output, "New Model", harness, strategy)
                    self.assertEqual(row["tier"], "Easy")
                    self.assertEqual(row["task_id"], "game-0034")
                    self.assertEqual((output.parent / row["local_entry"]).resolve(), entry.resolve())
                    self.assertEqual(row["primary"], harness == "OpenCode")
                    self.assertEqual((row["harness"], row["strategy"]), (harness, strategy))

    def test_incomplete_directory_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "game-0034").mkdir()
            with self.assertRaisesRegex(ValueError, "index.html"):
                make_manifest(root, root / "manifest.jsonl", "New Model", "OpenCode", "Single-shot")
