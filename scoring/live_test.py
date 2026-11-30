"""Exercise the live protocol against Chromium with deterministic model responses."""

import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from .live import review
from .live_player import FixedPlayer
from .protocol import CHECKS, TIERS


class ScriptedPlayer:
    def __init__(self):
        self.states = []

    def respond(self, prompt):
        self.states.append(json.loads(prompt[-1]["content"][-1]["text"]))
        return json.dumps(
            {
                "type": "action_block",
                "duration_ms": 500,
                "events": [
                    {"at_ms": 0, "type": "key.down", "data": {"code": "KeyW"}},
                    {"at_ms": 200, "type": "key.up", "data": {"code": "KeyW"}},
                ],
            }
        ), 12


class ScriptedReviewer:
    def __init__(self, responses, generated=10):
        self.responses = iter(responses)
        self.generated = generated

    def encode(self, prompt):
        return prompt, {"prompt_tokens": 80, "image_tokens": 64}

    def generate(self, _, limit):
        return json.dumps(next(self.responses)), min(self.generated, limit)


class LiveTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.game = self.root / "game/index.html"
        self.game.parent.mkdir()
        self.game.write_text("""<html><body>Move W<script>
        onkeydown=()=>{document.body.style.background='tan';
          dispatchEvent(new Event('gameplay.started'));};</script></body></html>""")
        self.work = self.root / "episode"
        self.work.mkdir()

    def test_actual_play_and_review_tools(self):
        score = {
            "overall": 54,
            "tiers": dict.fromkeys(TIERS, 2),
            "checklist": dict.fromkeys(CHECKS, True),
            "recommended": True,
        }
        commands = [
            {"tool": "look", "frames": [0, 2]},
            {"tool": "compare", "frames": [1, 3]},
            {"tool": "crop", "frame": 2, "box": [0.1, 0.2, 0.8, 0.9]},
            {"tool": "memory", "text": "Movement tested."},
            {"tool": "reset"},
            {"tool": "play", "seconds": 0.5, "goal": "Test W again"},
            score,
        ]
        player = ScriptedPlayer()
        result = review(self.game, "Test movement", self.work, ScriptedReviewer(commands), player, 42)
        self.assertEqual(result["prediction"], score)
        self.assertEqual(result["usage"]["game_time_ms"], 10500)
        self.assertEqual(result["usage"]["player_calls"], 21)
        self.assertEqual(result["usage"]["calls"], 7)
        self.assertEqual(
            result["tool_counts"], dict.fromkeys(("play", "look", "compare", "crop", "memory", "reset"), 1)
        )
        self.assertTrue(all(c["active"] == "virtual" for c in result["clocks"]))
        self.assertTrue(player.states[1]["runtime_events"])
        self.assertEqual(player.states[-1]["memory"], {"reviewer_request": "Test W again"})
        rows = [json.loads(l) for l in (self.work / "reviewer.jsonl").read_text().splitlines()]
        self.assertTrue(all((self.work / name).is_file() for r in rows for name in r["frames"]))

    def test_fixed_base_player_restores_reviewer_adapter(self):
        class Adapter:
            active = True

            @contextmanager
            def disable_adapter(self):
                self.active = False
                try:
                    yield
                finally:
                    self.active = True

        class Reviewer:
            def __init__(self):
                self.model = Adapter()

            def encode(self, prompt):
                return prompt, {}

            def generate(self, features, limit):
                self.training_adapter_visible = self.model.active
                return "action", limit

        high = Reviewer()
        fixed = FixedPlayer(high, True, None, "base")
        self.assertEqual(fixed.respond([]), ("action", 512))
        self.assertFalse(high.training_adapter_visible)
        self.assertTrue(high.model.active)

    def test_served_player_request(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from threading import Thread

        from PIL import Image

        calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.path, payload))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    b'{"choices":[{"message":{"content":"action"}}],"usage":{"completion_tokens":3}}'
                )

        image = self.root / "frame.jpg"
        Image.new("RGB", (16, 9)).save(image)
        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.handle_request, daemon=True)
            worker.start()
            actor = FixedPlayer(None, None, f"http://127.0.0.1:{server.server_port}/v1", "fixed-player")
            result = actor.respond(
                [
                    {"role": "system", "content": "Play"},
                    {
                        "role": "user",
                        "content": [{"type": "image", "path": str(image)}, {"type": "text", "text": "Control"}],
                    },
                ]
            )
            worker.join(timeout=1)
        self.assertEqual(result, ("action", 3))
        path, request = calls[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual((request["model"], request["max_tokens"]), ("fixed-player", 512))
        self.assertTrue(request["messages"][1]["content"][0]["image_url"]["url"].startswith("data:image/jpeg;"))

    def test_budget_preserves_invalid_result(self):
        result = review(
            self.game,
            "Test",
            self.work,
            ScriptedReviewer([{"tool": "memory", "text": "uncertain"}], generated=384),
            ScriptedPlayer(),
            42,
        )
        self.assertIsNone(result["prediction"])
        self.assertEqual(result["termination"], "generated_token_budget")
        self.assertEqual(result["usage"]["calls"], 1)


if __name__ == "__main__":
    unittest.main()
