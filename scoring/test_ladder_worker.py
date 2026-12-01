"""Regression tests for sharded scoring and restart behavior; no model downloads."""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from . import ladder_worker as worker
from .protocol import CHECKS, TIERS


class WorkerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manifest = self.root / "queue.jsonl"
        self.out = self.root / "results"
        self.score = {"overall": 80, "tiers": dict.fromkeys(TIERS, 3),
                      "checklist": dict.fromkeys(CHECKS, True), "recommended": True}
        self.args = worker.parser().parse_args([
            "--manifest", str(self.manifest), "--output", str(self.out), "--judge", "qwen"])

    def write_queue(self, size):
        with self.manifest.open("w", encoding="utf-8") as stream:
            for index in range(size):
                name = f"game-{index}"
                stream.write(json.dumps({"instance_id": name, "replay": f"{name}/replay.json"}) + "\n")

    def prepare(self, index):
        directory = self.root / f"game-{index}"
        directory.mkdir()
        (directory / "frame.png").touch()
        (directory / "replay.json").write_text(json.dumps({
            "instance_id": f"game-{index}", "capture_protocol": worker.CAPTURE_PROTOCOL,
            "task": "Example", "source": "scripted",
            "frames": [{"path": "frame.png", "seconds": n} for n in range(16)]}))

    def test_shard_and_resume(self):
        self.write_queue(5)
        for index in (1, 3):
            self.prepare(index)
        self.args.shard = (1, 2)
        reviewer = Mock()
        reviews = [{"prediction": self.score}, {"prediction": None}]
        with patch.dict("sys.modules", {"scoring.local_model": SimpleNamespace(Reviewer=reviewer)}), \
             patch.object(worker.replay, "review", side_effect=reviews) as review:
            worker.run(self.args)
            worker.run(self.args)
        self.assertEqual(reviewer.call_count, 1)
        self.assertEqual(review.call_count, 2)
        self.assertTrue(all(call.args[1] == "h2" and call.args[4] is True for call in review.call_args_list))
        saved = sorted((self.out / "qwen").glob("*.json"))
        self.assertEqual([file.stem for file in saved], ["game-1", "game-3"])
        valid, invalid = (json.loads(file.read_text()) for file in saved)
        self.assertEqual(valid["protocol_id"], worker.PROTOCOL_ID)
        self.assertEqual(valid["config"]["model"], worker.BASE_MODEL)
        self.assertEqual(valid["status"], "completed")
        self.assertEqual(invalid["status"], "invalid")
        self.args.base_model = "different-weights"
        with self.assertRaisesRegex(ValueError, "different configuration"):
            worker.run(self.args)

    def test_ready_replay_before_missing_and_resume(self):
        self.args.judge = "gemini"
        self.write_queue(2)
        self.prepare(1)
        self.args.base_url = "http://localhost:9999/v1"
        rate_limit = HTTPError(self.args.base_url, 429, "retry", {"Retry-After": "1"}, None)
        self.addCleanup(rate_limit.close)
        valid = {"completion": json.dumps(self.score)}
        with patch.object(worker.frontier, "review", side_effect=[rate_limit, dict(valid), dict(valid)]) as review, \
             patch.object(worker.time, "sleep") as sleep:
            with self.assertRaisesRegex(FileNotFoundError, "game-0"):
                worker.run(self.args)
            first = json.loads((self.out / "gemini" / "game-1.json").read_text())
            self.assertEqual(first["api_attempts"], 2)
            self.assertEqual(first["config"]["harness"], "h0")
            self.assertFalse((self.out / "gemini" / "game-0.json").exists())
            self.prepare(0)
            worker.run(self.args)
        sleep.assert_called_once_with(1)
        self.assertEqual(review.call_count, 3)

    def test_auth_failure_stops_without_scoring_the_remaining_queue(self):
        self.args.judge = "gemini"
        self.write_queue(2)
        for index in range(2):
            self.prepare(index)
        self.args.base_url = "http://localhost:9999/v1"
        error = HTTPError(self.args.base_url, 401, "unauthorized", {}, None)
        self.addCleanup(error.close)
        with patch.object(worker.frontier, "review", side_effect=error) as review, \
             self.assertRaises(HTTPError):
            worker.run(self.args)
        review.assert_called_once()
        self.assertFalse(list((self.out / "gemini").glob("*.json")))

    def test_reject_wrong_replay_before_loading_a_model(self):
        self.write_queue(1)
        self.prepare(0)
        path = self.root / "game-0" / "replay.json"
        record = json.loads(path.read_text())
        for field, value in [("instance_id", "other"), ("capture_protocol", "manual-video")]:
            path.write_text(json.dumps({**record, field: value}))
            with self.assertRaisesRegex(ValueError, "expected gamegen-scripted-30s-v1 replay for game-0"):
                worker.run(self.args)
        self.assertFalse(list((self.out / "qwen").glob("*.json")))


if __name__ == "__main__":
    unittest.main()
