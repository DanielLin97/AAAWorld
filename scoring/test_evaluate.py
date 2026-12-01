"""Candidate comparisons run against the published field using only the selected reviewer."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import evaluate, ladder_worker
from .protocol import CHECKS, TIERS


class EvaluateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.run_dir = Path(temp.name)
        self.manifest = self.run_dir / "manifest.jsonl"
        self.build = {"instance_id": "new-game-0034", "generator": "New Generator", "task_id": "game-0034",
                      "tier": "Easy", "primary": True, "harness": "OpenCode", "round": 1,
                      "strategy": "Single-shot", "replay": "replays/new-game-0034/replay.json"}
        self.manifest.write_text(json.dumps(self.build) + "\n")
        self.replay = self.run_dir / self.build["replay"]
        self.replay.parent.mkdir(parents=True)
        (self.replay.parent / "frame.jpg").touch()
        self.replay.write_text(json.dumps({"capture_protocol": ladder_worker.CAPTURE_PROTOCOL,
                                           "instance_id": self.build["instance_id"], "source": "scripted",
                                           "task": "Example game", "frames": [
                                               {"seconds": 2*i, "path": "frame.jpg"} for i in range(16)]}))
        self.prediction = {"overall": 96, "tiers": dict.fromkeys(TIERS, 3), "checklist": dict.fromkeys(CHECKS, True),
                           "recommended": True}

    def args(self, judge, *extra):
        return evaluate.parser().parse_args(["--manifest", str(self.manifest), "--judge", judge, *extra])

    def test_missing_key_is_reported_before_recording_games(self):
        self.replay.unlink()
        with patch.dict("os.environ", {}, clear=True), patch("subprocess.run") as capture:
            with self.assertRaisesRegex(ValueError, "OPENROUTER_API_KEY"):
                evaluate.evaluate(self.args("gemini"))
            capture.assert_not_called()

    def test_one_judge_scores_and_refits_without_other_judgments(self):
        with patch.dict("os.environ", {"GRA_API_KEY": "test", "GRA_BASE_URL": "http://localhost"}), \
                patch.object(ladder_worker.frontier, "review",
                             return_value={"completion": json.dumps(self.prediction)}) as review:
            result = evaluate.evaluate(self.args("gemini"))
            self.assertEqual(evaluate.evaluate(self.args("gemini")), result)
            self.assertEqual(review.call_count, 1)
            self.assertEqual(review.call_args.args[-2:], ("high", 16384))
        candidate, = result["candidates"]
        self.assertEqual((result["status"], result["pending"], candidate["common_tasks"]), ("final", 0, 1))
        self.assertGreater(candidate["opponents"], 0)
        self.assertTrue(1 <= candidate["rank"] <= 12 and candidate["elo"] > 1500)
        self.assertEqual(evaluate.evaluate(self.args("gemini", "--report-only")), result)
        folder = Path(result["leaderboard"]).parent
        self.assertEqual([p.name for p in folder.glob("leaderboard_*.csv")], ["leaderboard_gemini.csv"])
        with (folder / "task_scores.csv").open() as file:
            reader = csv.DictReader(file)
            self.assertNotIn("qwen_status", reader.fieldnames)
            self.assertEqual(sum(1 for _ in reader), 1054)
        self.assertEqual(json.loads((folder / "summary.json").read_text())["candidates"], [candidate])

    def test_demo_reproduces_each_published_primary_ladder(self):
        for judge in ("gemini", "qwen", "trained"):
            args = evaluate.parser().parse_args(["--judge", judge, "--demo"])
            with patch.object(ladder_worker, "run", side_effect=AssertionError("demo scored a build")), \
                    patch.object(evaluate.ladder_report, "write_report", side_effect=AssertionError("demo wrote a report")):
                result = evaluate.evaluate(args)
            with (evaluate.REFERENCE.parent / f"leaderboard_{judge}.csv").open() as f:
                expected = [(r["generator"], int(r["rank"]), float(r["elo"])) for r in csv.DictReader(f)
                            if r["scope"] == "primary"]
            self.assertEqual(len(expected), 11)
            self.assertEqual(result["mode"], "published_reference_demo")
            self.assertEqual([(r["generator"], r["rank"], r["elo"]) for r in result["rankings"]], expected)

    def test_report_only_pending_invalid_and_independent_judge_outputs(self):
        for judge in ("qwen", "trained"):
            pending = evaluate.evaluate(self.args(judge, "--report-only"))
            self.assertEqual((pending["status"], pending["pending"], pending["candidates"][0]["rank"]),
                             ("in_progress", 1, None))
            out = self.run_dir / "scores" / judge
            out.mkdir(parents=True)
            (out / (self.build["instance_id"] + ".json")).write_text(json.dumps({
                **self.build, "protocol_id": ladder_worker.PROTOCOL_ID, "judge": judge, "status": "invalid"}))
            invalid = evaluate.evaluate(self.args(judge, "--report-only"))
            self.assertEqual((invalid["status"], invalid["invalid"], invalid["candidates"][0]["elo"]),
                             ("finished_with_invalid", 1, None))
        self.assertEqual({p.parent.name for p in self.run_dir.glob("comparison/*/summary.json")}, {"qwen", "trained"})


if __name__ == "__main__":
    unittest.main()
