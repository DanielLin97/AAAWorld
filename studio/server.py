"""Generation desk on the benchmark origin. Run with python -m studio.server."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import threading
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
STATIC = Path(__file__).with_name("static")
PREFIX = "/aaaworld/studio/"
MODES = {"single", "fixed", "self-corr", "hitl-dev", "hitl-player", "sub-rsi"}
PROVIDERS = {"OpenRouter": "https://openrouter.ai/api/v1", "OpenAI": "https://api.openai.com/v1"}
ALLOWED_PROVIDERS = [name for name in os.getenv("AAAWORLD_STUDIO_PROVIDERS", "OpenRouter,OpenAI").split(",") if name in PROVIDERS]
AUTO_MODELS = {"OpenRouter": "qwen/qwen4-max", "OpenAI": "gpt-5.4"}
TASKS = json.loads((ROOT / "prompts/open-set.json").read_text())["games"]
TASK_IDS = {task["id"] for task in TASKS}


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def required_text(data, name, maximum):
    value = data.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise Problem(400, f"请检查 {name}。")
    return value.strip()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Desk:
    def __init__(self, root, session_url):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.session_url = session_url
        self.slots = threading.BoundedSemaphore(2)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs(
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, task TEXT NOT NULL,
                    mode TEXT NOT NULL, model TEXT NOT NULL, provider TEXT NOT NULL,
                    status TEXT NOT NULL, created TEXT NOT NULL, detail TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS applications(
                    id TEXT PRIMARY KEY, run_id TEXT UNIQUE REFERENCES runs(id),
                    requester TEXT NOT NULL, accounts TEXT NOT NULL,
                    extra INTEGER NOT NULL, annotations INTEGER NOT NULL, created TEXT NOT NULL
                );
            """)
            for row in db.execute("SELECT id FROM runs WHERE status='running'").fetchall():
                rid = row["id"]
                if os.getenv("AAAWORLD_WORKER_IMAGE"):
                    subprocess.run(["docker", "rm", "-f", "aaaworld-job-" + rid], capture_output=True)
                status, detail = "interrupted", "服务重启，可继续生成。"
                manifest = self.root / rid / "run.json"
                if manifest.is_file():
                    saved = json.loads(manifest.read_text()).get("status")
                    if saved in {"awaiting_feedback", "completed"}:
                        status, detail = saved, ""
                db.execute("UPDATE runs SET status=?,detail=? WHERE id=?", (status, detail, rid))

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.root / "desk.sqlite3", timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def user(self, cookie):
        if not cookie:
            raise Problem(401, "请先登录试玩局，再返回此页。")
        req = Request(self.session_url, headers={"Cookie": cookie})
        try:
            with urlopen(req, timeout=8) as response:
                user = json.load(response).get("user")
        except (OSError, ValueError, URLError):
            raise Problem(503, "暂时无法验证试玩局账号。")
        if not user or not user.get("id"):
            raise Problem(401, "登录已过期，请重新登录试玩局。")
        return str(user["id"]), user["username"]

    def run_row(self, conn, rid, owner):
        row = conn.execute("SELECT * FROM runs WHERE id=? AND owner=?", (rid, owner)).fetchone()
        if row is None:
            raise Problem(404, "找不到这次生成。")
        return row

    def state(self, rid, owner):
        with self.db() as db:
            row = dict(self.run_row(db, rid, owner))
            row.pop("owner")
            receipt = db.execute("SELECT id, created FROM applications WHERE run_id=?", (rid,)).fetchone()
        folder = self.root / rid
        row["application"] = dict(receipt) if receipt else None
        row["has_preview"] = (folder / "index.html").is_file()
        manifest = folder / "run.json"
        if manifest.exists():
            try:
                data = json.loads(manifest.read_text())
                row["round_count"] = len(data["rounds"])
                row["next_round"] = data.get("next_round")
            except (ValueError, KeyError):
                pass
        return row

    def launch(self, owner, data, rid=None):
        key = required_text(data, "key", 4096)
        resume = rid is not None
        if not self.slots.acquire(blocking=False):
            raise Problem(429, "两个生成席位都在使用中，请稍后重试。")
        try:
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                if resume:
                    row = self.run_row(db, rid, owner)
                    if row["status"] not in {"awaiting_feedback", "failed", "interrupted"}:
                        raise Problem(409, "本次生成目前无法继续。")
                    provider = row["provider"]
                    args = ["resume", "--out", str(self.root / rid)]
                    if row["status"] == "awaiting_feedback":
                        feedback = data.get("feedback")
                        if not isinstance(feedback, dict):
                            raise Problem(400, "请填写本轮反馈。")
                        from generation.feedback import human_input
                        try:
                            feedback = human_input(row["mode"], feedback)
                        except ValueError as exc:
                            raise Problem(400, str(exc))
                        path = self.root / rid / "studio-feedback.json"
                        path.write_text(json.dumps(feedback, ensure_ascii=False))
                        args += ["--feedback-file", str(path)]
                    elif not (self.root / rid / "run.json").exists():
                        args = self.new_command(row)
                    db.execute("UPDATE runs SET status='running',detail='' WHERE id=?", (rid,))
                else:
                    if data.get("task") not in TASK_IDS or data.get("mode") not in MODES:
                        raise Problem(400, "请选择公开题目和生成模式。")
                    provider = required_text(data, "provider", 100)
                    if provider not in ALLOWED_PROVIDERS:
                        raise Problem(400, "请选择可用的模型服务。")
                    model = required_text(data, "model", 200)
                    if model.startswith("-"):
                        raise Problem(400, "请填写有效模型 ID。")
                    rid = uuid4().hex
                    db.execute("INSERT INTO runs(id,owner,task,mode,model,provider,status,created) VALUES (?,?,?,?,?,?,?,?)",
                               (rid, owner, data["task"], data["mode"], model, provider, "running", now()))
                    args = self.new_command(self.run_row(db, rid, owner))
            threading.Thread(target=self.work, args=(rid, args, provider, key), daemon=True).start()
        except Exception:
            self.slots.release()
            raise
        return self.state(rid, owner)

    def new_command(self, row):
        return ["run", "--task", row["task"], "--mode", row["mode"], "--model", row["model"],
                "--out", str(self.root / row["id"])]

    def work(self, rid, args, provider, key):
        status, detail = "failed", "生成未完成。请检查模型 ID、额度和 API 密钥后重试。"
        folder = self.root / rid
        try:
            env = dict(os.environ, OPENAI_BASE_URL=PROVIDERS[provider], OPENAI_API_KEY=key)
            if provider == "OpenRouter":
                env.update(AAAWORLD_AUTO_PROVIDER="openrouter", AAAWORLD_AUTO_MODEL=AUTO_MODELS[provider],
                           OPENROUTER_API_KEY=key)
            else:
                env.update(CODEX_API_KEY=key, AAAWORLD_AUTO_MODEL=AUTO_MODELS[provider])
            image = os.getenv("AAAWORLD_WORKER_IMAGE")
            command = [sys.executable, "-m", "generation", *args]
            if image:
                folder.mkdir(exist_ok=True)
                # The worker sees only its own artifact directory and temporary scratch space.
                run_args = [a.replace(str(folder), "/work/game") if a.startswith(str(folder)) else a for a in args]
                command = ["docker", "run", "--rm", "--name", "aaaworld-job-" + rid, "--init",
                           "--user", f"{os.getuid()}:{os.getgid()}", "--cap-drop", "ALL",
                           "--security-opt", "no-new-privileges", "--memory", "2g", "--cpus", "1.5",
                           "--pids-limit", "400", "--shm-size", "256m", "--read-only",
                           "--tmpfs", "/tmp:rw,nosuid,size=512m",
                           "-v", f"{folder}:/work/game"]
                for name in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "AAAWORLD_AUTO_PROVIDER",
                             "AAAWORLD_AUTO_MODEL", "OPENROUTER_API_KEY", "CODEX_API_KEY"):
                    if name in env:
                        command.extend(["-e", name])
                command += [image, *run_args]
            result = subprocess.run(command, cwd=ROOT, env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=5400)
            if (folder / "run.json").exists():
                manifest = json.loads((folder / "run.json").read_text())
                state = manifest.get("status")
                upstream = re.search(r"Model API returned HTTP (\d{3})", manifest.get("error", ""))
                if upstream:
                    code = upstream[1]
                    reasons = {"401": "请核对 API 密钥。", "402": "请检查可用额度。",
                               "403": "请查看服务商对该模型的访问权限和可用地区。", "429": "请稍后重试。"}
                    detail = f"模型服务返回 HTTP {code}。{reasons.get(code, '请核对模型 ID 后重试。')}"
                if result.returncode == 0 and state in {"awaiting_feedback", "completed"}:
                    status, detail = state, ""
                elif state == "awaiting_feedback" and "--feedback-file" in args:
                    status, detail = state, "请检查本轮评分及反馈后重试。"
        except subprocess.TimeoutExpired:
            if os.getenv("AAAWORLD_WORKER_IMAGE"):
                subprocess.run(["docker", "rm", "-f", "aaaworld-job-" + rid], capture_output=True)
            detail = "本次生成超时，可重试并从已保存的轮次继续。"
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        finally:
            with self.db() as db:
                db.execute("UPDATE runs SET status=?,detail=? WHERE id=?", (status, detail, rid))
            self.slots.release()

    def apply(self, rid, user, data):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.run_row(db, rid, user[0])
            receipt = db.execute("SELECT id, created FROM applications WHERE run_id=?", (rid,)).fetchone()
            if receipt:
                return dict(receipt)
            if row["status"] != "completed" or not (self.root / rid / "index.html").is_file():
                raise Problem(409, "生成完成后即可申请。")
            if set(data) != {"accounts", "extra", "annotations"}:
                raise Problem(400, "申请只接受账号和标注计划。")
            accounts = data["accounts"]
            extra, total = data["extra"], data["annotations"]
            if not isinstance(accounts, list) or not all(isinstance(a, str) and 0 < len(a.strip()) <= 160 for a in accounts):
                raise Problem(400, "请检查默认标注账号。")
            accounts = list(dict.fromkeys(a.strip() for a in accounts))
            if type(extra) is not int or type(total) is not int or extra < 0 or not (1 <= len(accounts) + extra <= total <= 10000):
                raise Problem(400, "至少需要一个标注账号，总标注次数须覆盖所有账号（最多 10000 次）。")
            aid, stamp = "AAA-" + uuid4().hex[:16].upper(), now()
            db.execute("INSERT INTO applications VALUES (?,?,?,?,?,?,?)",
                       (aid, rid, user[1], json.dumps(accounts, ensure_ascii=False), extra, total, stamp))
        return {"id": aid, "created": stamp}


class Handler(BaseHTTPRequestHandler):
    def send_body(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self):
        path = self.path.partition("?")[0]
        if not path.startswith(PREFIX):
            raise Problem(404, "页面不存在。")
        path = path[len(PREFIX):]
        get = self.command == "GET"
        assets = {"": ("index.html", "text/html; charset=utf-8"), "style.css": ("style.css", "text/css"), "app.js": ("app.js", "text/javascript")}
        if get and path in assets:
            filename, mime = assets[path]
            self.send_body(200, mime, (STATIC / filename).read_bytes())
            return
        if get and path == "api/tasks":
            return {"games": [{"id": t["id"], "title": t["title"], "tier": t["tier"], "prompt": t["rounds"][0]["prompt"]} for t in TASKS],
                    "providers": ALLOWED_PROVIDERS, "auto_models": AUTO_MODELS}
        desk = self.server.desk
        user = desk.user(self.headers.get("Cookie", ""))
        if not get:
            if self.headers.get_content_type() != "application/json":
                raise Problem(415, "请使用 JSON。")
            if not 0 < int(self.headers.get("Content-Length", 0)) <= 32768:
                raise Problem(413, "请求内容过长或为空。")
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if not isinstance(data, dict):
                raise Problem(400, "请使用 JSON 对象。")
        if path == "api/runs":
            if get:
                with desk.db() as db:
                    rows = db.execute("SELECT id, task, mode, model, status, created FROM runs WHERE owner=? ORDER BY created DESC,rowid DESC", (user[0],))
                    return {"username": user[1], "runs": [dict(r) for r in rows]}
            return desk.launch(user[0], data)
        match = re.fullmatch(r"api/runs/([0-9a-f]{32})(?:/(resume|preview|apply))?", path)
        if match:
            rid, action = match.groups()
            if get and action is None:
                return desk.state(rid, user[0])
            if get and action == "preview":
                with desk.db() as db:
                    desk.run_row(db, rid, user[0])
                game = desk.root / rid / "index.html"
                if not game.is_file():
                    raise Problem(404, "尚无可试玩版本。")
                return {"html": game.read_text()}
            if not get and action == "resume":
                return desk.launch(user[0], data, rid)
            if not get and action == "apply":
                return desk.apply(rid, user, data)
        raise Problem(404, "接口不存在。")

    def serve(self):
        try:
            payload = self.dispatch()
            if payload is None:
                return
            status = 200
        except Problem as exc:
            status, payload = exc.status, {"error": str(exc)}
        except (ValueError, TypeError):
            status, payload = 400, {"error": "请求字段格式有误。"}
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_body(status, "application/json; charset=utf-8", body)

    do_GET = serve
    do_POST = serve


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=Path(".studio"))
    parser.add_argument("--port", type=int, default=8856)
    parser.add_argument("--session-url", default="https://bench.cardinal-agi.com/api/auth/session")
    parser.add_argument("--applications", action="store_true", help="Export pending applications as JSON lines")
    args = parser.parse_args()
    if args.applications:
        # Read-only access also lets staff inspect the queue while the server is running.
        db = sqlite3.connect(f"file:{args.state.resolve()}/desk.sqlite3?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        for row in db.execute("SELECT a.*,r.task,r.model,r.mode,r.provider FROM applications a JOIN runs r ON a.run_id=r.id ORDER BY a.created"):
            item = dict(row)
            item["accounts"] = json.loads(item["accounts"])
            item["game"] = str(args.state.resolve() / item["run_id"] / "index.html")
            print(json.dumps(item, ensure_ascii=False))
        return
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.desk = Desk(args.state, args.session_url)
    server.serve_forever()


if __name__ == "__main__":
    main()
