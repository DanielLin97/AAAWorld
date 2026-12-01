"""Regression tests for common support, pair weighting and portable references."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import ladder_report as report
from .protocol import CHECKS, TIERS


class ReportTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.manifest = self.root / "jobs.jsonl"

    def add(self, model, task, scores, *, primary=True, strategy="Single-shot", round_id=1, name=None):
        name = name or f"{model}-{task}-{strategy}-{round_id}"
        row = {"instance_id": name, "task_id": task, "generator": model, "tier": "Hard", "round": round_id,
               "harness": "OpenCode", "strategy": strategy, "primary": primary, "replay": f"{name}/replay.json"}
        with self.manifest.open("a") as stream:
            stream.write(json.dumps(row) + "\n")
        for judge, score in zip(report.JUDGES, scores):
            if score is None:
                continue
            pred = {"overall": score, "tiers": dict.fromkeys(TIERS, 1),
                    "checklist": dict.fromkeys(CHECKS, True), "recommended": True}
            run = {"protocol_id": report.PROTOCOL_ID, "judge": judge, "instance_id": name,
                   "model": report.GEMINI_IDS[0] if judge == "gemini" else judge,
                   "replay": row["replay"], "status": "invalid" if score == "invalid" else "completed",
                   "prediction": None if score == "invalid" else pred}
            path = self.root / judge / f"{name}.json"
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(run))

    def test_common_panel_and_disconnected_ranks(self):
        self.add("A", "one", [80, 20, 50])
        self.add("B", "one", [30, 80, 50], strategy="Shared-R1")
        self.add("C", "two", [100, 100, 100])
        self.add("A", "two", [100, "invalid", None])
        self.add("A", "two", [1, 1, 1], primary=False, strategy="Fixed", round_id=2)
        summary, ratings, coverage, tasks, pairs = report.collect(self.manifest, self.root)
        self.assertEqual((summary["status"], summary["common_builds"], summary["planned_builds"]),
                         ("in_progress", 4, 5))
        self.assertEqual((summary["pending_judgments"], summary["invalid_judgments"]), (1, 1))
        primary = [r for r in ratings if r["scope"] == "primary"]
        self.assertTrue(all(r["rank"] is None for r in primary))
        self.assertEqual([r["component_rank"] for r in primary if r["generator"] == "A"], [1, 2, 1])
        self.assertTrue(all(r["elo"] is None for r in primary if r["generator"] == "C"))
        self.assertEqual(len(pairs), 3)
        self.assertEqual([p["credit_a"] for p in pairs], [1, 0, .5])
        row = next(r for r in coverage if r["scope"] == "primary" and r["generator"] == "A")
        self.assertEqual((row["common_builds"], row["gemini_valid"], row["qwen_invalid"], row["trained_pending"]),
                         (1, 2, 1, 1))
        details = next(r for r in tasks if r["scope"] == "primary" and r["task_id"] == "two" and r["generator"] == "A")
        self.assertFalse(details["common"])
        self.assertEqual(details["gemini_overall"], 100)

    def test_pair_balancing_and_perfect_separation(self):
        for task, models in [("ab1", "AB"), ("bc1", "BC"), ("ac1", "CA")]:
            self.add(models[0], task, [60] * 3)
            self.add(models[1], task, [40] * 3)
        self.add("A", "ab2", [90] * 3)
        self.add("B", "ab2", [40] * 3)
        summary, ratings, *_ = report.collect(self.manifest, self.root)
        self.assertEqual(summary["status"], "final")
        self.assertTrue(all(r["elo"] == 1500 and r["rank"] == 1 for r in ratings))
        elo = report.elo_fit(["A", "B"], {("A", "B"): 1.0})
        self.assertTrue(1500 < elo["A"] < 2000)
        self.assertAlmostEqual(elo["A"] + elo["B"], 3000)

    def test_reference_refit_on_new_model_and_reject_overlap(self):
        self.add("A", "one", [90] * 3)
        self.add("B", "one", [20] * 3)
        old = report.collect(self.manifest, self.root)
        report.write_csv(self.root, "prior.csv", report.TASK_FIELDS, old[3])
        ref = self.root / "prior.csv"
        self.manifest = self.root / "new.jsonl"
        self.add("C", "one", [45] * 3)
        summary, ratings, *_ = report.collect(self.manifest, self.root, ref)
        self.assertEqual(summary["planned_builds"], 3)
        self.assertEqual([r["generator"] for r in ratings if r["judge"] == "qwen"], ["A", "C", "B"])
        self.add("A", "one", [12] * 3, name="another-build")
        with self.assertRaisesRegex(ValueError, "same track and task"):
            report.collect(self.manifest, self.root, ref)
        self.manifest = self.root / "jobs.jsonl"
        with self.assertRaisesRegex(ValueError, "Duplicate instance_id"):
            report.collect(self.manifest, self.root, ref)
        for key, value in [("protocol_id", "other"), ("run_status", "in_progress")]:
            with ref.open() as stream:
                rows = list(csv.DictReader(stream))
            rows[0][key] = value
            report.write_csv(self.root, "bad.csv", report.TASK_FIELDS, rows)
            with self.assertRaisesRegex(ValueError, "same protocol and have finished scoring"):
                report.collect(self.manifest, self.root, self.root / "bad.csv")

    def test_empty_scores_and_invalid_completion(self):
        self.add("A", "one", [None] * 3)
        summary, ratings, *_ = report.collect(self.manifest, self.root)
        self.assertEqual(summary["status"], "in_progress")
        self.assertTrue(all(r["rank"] is None and r["elo"] is None for r in ratings))
        self.manifest = self.root / "end.jsonl"
        self.add("B", "one", [50, 50, "invalid"])
        summary, *_ = report.collect(self.manifest, self.root)
        self.assertEqual(summary["status"], "finished_with_invalid")

    def test_refit_preserves_finished_invalids(self):
        self.add("A", "one", [75, "invalid", 60])
        self.add("B", "one", [50, 50, 50])
        summary, _, _, details, _ = report.collect(self.manifest, self.root)
        self.assertEqual(summary["pending_judgments"], 0)
        report.write_csv(self.root, "completed.csv", report.TASK_FIELDS, details)
        self.manifest = self.root / "new.jsonl"
        self.add("C", "one", [15, 20, 10])
        summary, _, coverage, _, pairs = report.collect(self.manifest, self.root, self.root / "completed.csv")
        self.assertEqual(summary["status"], "finished_with_invalid")
        self.assertEqual((summary["planned_builds"], summary["common_builds"], summary["invalid_judgments"]), (3, 2, 1))
        self.assertEqual({(p["model_a"], p["model_b"]) for p in pairs}, {("B", "C")})
        self.assertEqual(next(r for r in coverage if r["generator"] == "A")["qwen_invalid"], 1)

    def test_other_gemini_model_cannot_enter_official_report(self):
        self.add("A", "one", [35] * 3)
        path = next((self.root / "gemini").glob("*.json"))
        result = json.loads(path.read_text())
        result["model"] = "another-model"
        path.write_text(json.dumps(result))
        with self.assertRaisesRegex(ValueError, "requires Gemini 4 Neon"):
            report.collect(self.manifest, self.root)


if __name__ == "__main__":
    unittest.main()
