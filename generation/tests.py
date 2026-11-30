"""Regression checks for shared R1 artifacts, human feedback and self-assessment."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from generation.feedback import DIMENSIONS, read
from generation.runner import advance, start, tasks
from generation.provider import ProviderResponseError, complete, structured_call, validated_json
from generation.playtest import validate_plan
from io import BytesIO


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
        self.enter_patch("generation.feedback.visual_feedback", return_value=('{"actions":[]}', []))
        review = {"overall": 36, **dict.fromkeys(DIMENSIONS, 2), "feedback": "Improve input feedback"}
        reviewer = self.enter_patch("generation.provider.complete", return_value=(json.dumps(review), {"id": "review"}))
        out = self.root / "self"
        state = start(out, self.task, self.model, "sub-rsi", self.first)
        advance(out, state)
        self.assertEqual([call.args[0] for call in reviewer.call_args_list], [self.model] * 4)
        for n in range(1, 5):
            self.assertEqual(read(out / f"rounds/r{n}/self-review.json")["review"], review)
        self.assertTrue(all("Improve input feedback" in r["prompt"] for r in state["rounds"][1:]))
        self.assertEqual(state["status"], "completed")


class StructuredCalls(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_accepts_fenced_plan_and_legacy_array(self):
        actions = [{"click": [40, 50]}]
        for content in (json.dumps(actions), "Here is my plan:\n```json\n" +
                        json.dumps({"actions": actions}) + "\n```\nStart at the menu."):
            self.assertEqual(validated_json(content, validate_plan), actions)

    def test_html_is_not_interpreted_as_game_actions(self):
        with self.assertRaises(ValueError):
            validated_json('<!doctype html><script>let plan={"actions":[{"click":[1,2]}]}</script>', validate_plan)

    def test_model_correction_logs_first_response_and_preserves_evidence(self):
        responses = [("<html>Build again secret-for-test</html>", {"id":"1","model":"vision"}),
                     ('{"actions":[{"keys":["w"]}]}', {"id":"2","model":"vision"})]
        with patch.dict("os.environ", OPENAI_API_KEY="secret-for-test"), patch(
                "generation.provider.complete", side_effect=responses) as chat:
            steps, call = structured_call("vision", "Play the game", ["same image"], self.root, "controller", validate_plan)
        self.assertEqual(steps, [{"keys":["w"]}])
        self.assertEqual(call["id"], "2")
        self.assertEqual([c.args[:3] for c in chat.call_args_list], [("vision","Play the game",["same image"])] * 2)
        self.assertTrue(chat.call_args_list[0].kwargs["json_mode"])
        self.assertTrue(chat.call_args_list[1].kwargs["follow_up"])
        failure = read(next(self.root.glob("*failure*")))
        self.assertEqual(failure["layer"], "model")
        self.assertNotIn("secret-for-test", failure["response"])
        self.assertIn("<html>", failure["response"])

    def test_invalid_provider_envelope_is_distinct(self):
        with patch("generation.provider.urlopen", return_value=BytesIO(b"<html>gateway timeout</html>")):
            with self.assertRaisesRegex(ProviderResponseError, "response envelope"):
                complete("vision", "Review", "test")
        with patch("generation.provider.complete", side_effect=ProviderResponseError("Bad envelope.", "raw", "repeat")) as chat:
            with self.assertRaisesRegex(RuntimeError, "self-review: Bad envelope"):
                structured_call("vision", "Review", [], self.root, "self-review", validate_plan)
        self.assertEqual(chat.call_count, 2)
        self.assertEqual([read(f)["layer"] for f in self.root.glob("*failure*")], ["provider", "provider"])


if __name__ == "__main__":
    unittest.main()
