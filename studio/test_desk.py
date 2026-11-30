"""End-to-end application test with a local provider and two benchmark sessions."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from studio.server import Desk, Handler, PREFIX, PROVIDERS, TASKS


class Services(BaseHTTPRequestHandler):
    def reply(self, value):
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

    def do_GET(self):
        name = self.headers.get("cookie", "")
        self.reply({"user": {"id": name, "username": name}} if name else {})

    def do_POST(self):
        self.rfile.read(int(self.headers["content-length"]))
        self.reply({"choices": [{"finish_reason": "stop", "message": {
            "content": "<html><body><canvas></canvas><script src=\"three.min.js\"></script></body></html>"}}]})

    def log_message(self, *_):
        pass


class DeskFlow(unittest.TestCase):
    def server(self, handler):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv

    def test_generated_build_applies_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            services = self.server(Services)
            local = f"http://127.0.0.1:{services.server_port}"
            desk = self.server(Handler)
            desk.desk = Desk(Path(tmp), local + "/auth")
            def request(path, body=None, who="alice"):
                req = Request(f"http://127.0.0.1:{desk.server_port}{PREFIX}api/{path}",
                              None if body is None else json.dumps(body).encode(),
                              {"Content-Type": "application/json", "Cookie": who})
                with urlopen(req) as response:
                    return json.load(response)
            with patch.dict(PROVIDERS, OpenRouter=local), patch.dict("os.environ", AAAWORLD_WORKER_IMAGE=""):
                self.assertEqual(len(request("tasks", who="")["games"]), 135)
                with self.assertRaises(HTTPError) as denied:
                    request("runs", who="")
                self.assertEqual(denied.exception.code, 401)
                denied.exception.close()
                task = TASKS[0]["id"]
                result = request("runs", dict(task=task, model="fixture", provider="OpenRouter", key="fixture", mode="hitl-dev"))
                rid = result["id"]
                path = "runs/" + rid
                def wait_status(status):
                    for _ in range(150):
                        state = request(path)
                        if state["status"] != "running":
                            self.assertEqual(state["status"], status)
                            return
                        time.sleep(.05)
                    self.fail("Worker did not finish")
                for _ in range(3):
                    wait_status("awaiting_feedback")
                    request(path + "/resume", {"key":"fixture", "feedback":{"comment":"Add a visible goal."}})
                wait_status("completed")
                html = request(path + "/preview")["html"]
                self.assertEqual(html, (Path(tmp) / rid / "rounds/r4/index.html").read_text())
                with self.assertRaises(HTTPError) as denied:
                    request(path + "/preview", who="bob")
                self.assertEqual(denied.exception.code, 404)
                denied.exception.close()
                body = {"accounts":["alice"], "extra":2, "annotations":6}
                with self.assertRaises(HTTPError) as denied:
                    request(path + "/apply", dict(body, html="replacement"))
                self.assertEqual(denied.exception.code, 400)
                denied.exception.close()
                with ThreadPoolExecutor(2) as workers:
                    receipts = list(workers.map(lambda _: request(path + "/apply", body), range(2)))
                self.assertEqual(receipts[0], receipts[1])
                self.assertEqual(request(path)["application"], receipts[0])
                with desk.desk.db() as db:
                    row = db.execute("SELECT run_id, accounts,extra,annotations FROM applications").fetchone()
                    self.assertEqual(tuple(row), (rid,'["alice"]',2,6))


if __name__ == "__main__":
    unittest.main()
