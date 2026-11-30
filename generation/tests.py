"""Regression checks for shared R1 artifacts, human feedback and self-assessment."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from generation.feedback import DIMENSIONS, read
from generation.runner import advance, start, tasks


class TrajectoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.model = "test-model"
        self.task = "game-0071"
        counter = iter(range(20))

        def generate(model, system, content):
            self.assertEqual(model, self.model)
            version = next(counter)
            return f"<html><body>{version}</body></html>", {"id": f"call-{version}", "model": model}

        self.generator = self.enter_patch("generation.runner.complete", side_effect=generate)
        self.first = self.root / "first"
        advance(self.first, start(self.first, self.task, self.model, "single"))

    def enter_patch(self, name, **kwargs):
        mock = patch(name, **kwargs)
        self.addCleanup(mock.stop)
        return mock.start()

    def test_open_set(self):
        games = tasks()
        self.assertEqual(len(games), 135)
        for tier, count in {"Easy": 30, "Medium": 40, "Hard": 50, "Challenge": 15}.items():
            self.assertEqual(sum(g["tier"] == tier for g in games.values()), count)
        self.assertTrue(all(len(g["rounds"]) == 4 for g in games.values()))

    def test_human_resume(self):
        out = self.root / "human"
        state = start(out, self.task, self.model, "hitl-player", self.first)
        advance(out, state)
        self.assertEqual((out / "index.html").read_bytes(), (self.first / "index.html").read_bytes())
        for n in range(2, 5):
            self.assertEqual((state["status"], state["next_round"]), ("awaiting_feedback", n))
            feedback = {"overall": 30 + n, **dict.fromkeys(DIMENSIONS, 2)}
            advance(out, state, feedback)
            self.assertEqual(read(out / f"rounds/r{n}/human-feedback.json")["overall"], 30 + n)
        self.assertEqual(state["status"], "completed")
        self.assertEqual(self.generator.call_count, 4)

    def test_same_generator_reviews_each_version(self):
        self.enter_patch("generation.feedback.visual_feedback", return_value=("play trace", []))
        review = {"overall": 36, **dict.fromkeys(DIMENSIONS, 2), "feedback": "Improve input feedback"}
        reviewer = self.enter_patch("generation.feedback.complete", return_value=(json.dumps(review), {"id": "review"}))
        out = self.root / "self"
        state = start(out, self.task, self.model, "sub-rsi", self.first)
        advance(out, state)
        self.assertEqual([call.args[0] for call in reviewer.call_args_list], [self.model] * 4)
        for n in range(1, 5):
            self.assertEqual(read(out / f"rounds/r{n}/self-review.json")["review"], review)
        self.assertTrue(all("Improve input feedback" in r["prompt"] for r in state["rounds"][1:]))
        self.assertEqual(state["status"], "completed")


if __name__ == "__main__":
    unittest.main()
