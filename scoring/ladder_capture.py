"""Capture the GameGen ladder's fixed 30-second scripted replay for each build."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import re
from threading import Thread
import time
from urllib.parse import quote

from PIL import Image
from playwright.sync_api import Error as PlaywrightError, sync_playwright

CATALOG = Path(__file__).resolve().parents[1] / "prompts" / "open-set.json"
START = re.compile(r"开始|进入游戏|开始冒险|出击|启[动航]|出发|start|play now|^play$|new game", re.I)
# Keys remain down until the next step. One step follows each of the first 15 observations.
STEPS = [
    ("start", ()), ("advance", ("w",)), ("jump", ("w", "Space")),
    ("look_left", ("a",)), ("fire", ("w",)), ("interact", ("e",)),
    ("turn", ("ArrowRight",)), ("advance", ("ArrowUp",)), ("fire", ()),
    ("strafe", ("d",)), ("jump", ("Space",)), ("advance", ("w", "Shift")),
    ("turn", ("ArrowLeft",)), ("interact", ("e",)), ("fire", ("w",)),
]


class AssetHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


@contextmanager
def entry_url(row, root):
    local = row.get("local_entry")
    if local and (root / local).is_file():
        entry = (root / local).resolve()
        with ThreadingHTTPServer(("127.0.0.1", 0), partial(AssetHandler, directory=str(entry.parent))) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                yield f"http://127.0.0.1:{server.server_port}/{quote(entry.name)}"
            finally:
                server.shutdown()
    elif row.get("play_url"):
        yield row["play_url"]
    else:
        raise FileNotFoundError(f"No build entry available for {row['instance_id']}")


def apply_step(page, name, keys, previous):
    for key in previous:
        page.keyboard.up(key)
    if name == "start":
        buttons = page.locator('button:visible, [role=button]:visible, a:visible, input[type=button]:visible').filter(has_text=START)
        target = buttons.first
        if buttons.count() and target.bounding_box():
            try:
                target.click(timeout=1500, force=True, no_wait_after=True)
                return "start_button"
            except PlaywrightError as error:
                if "outside of the viewport" not in str(error):
                    raise
        page.mouse.click(480, 270)
        page.keyboard.press("Enter")
        return "center_and_enter"
    elif name == "fire":
        page.mouse.click(480, 270)
    elif name == "look_left":
        page.mouse.move(410, 275, steps=5)
    elif name == "turn":
        page.mouse.move(545, 265, steps=5)
    for key in keys:
        page.keyboard.down(key)


def capture(row, root, task, chromium):
    out = root / row["replay"]
    if out.is_file():
        return "existing"
    out.parent.mkdir(parents=True, exist_ok=True)
    errors, failed_assets, frames = [], [], []
    with entry_url(row, root) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium,
            args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
                  "--disable-dev-shm-usage", "--autoplay-policy=no-user-gesture-required"])
        try:
            ctx = browser.new_context(viewport={"width": 960, "height": 540}, device_scale_factor=1,
                                      locale="en-US", timezone_id="UTC", accept_downloads=False,
                                      service_workers="block")
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)[:350]))
            page.on("requestfailed", lambda req: failed_assets.append([req.resource_type, req.url[:250], req.failure]))
            response = page.goto(url, wait_until="load", timeout=90000)
            if not response or not response.ok:
                raise RuntimeError(f"Build returned {response.status if response else 'no response'}")
            page.wait_for_timeout(1400)
            # A failed renderer is a capture error, not evidence that a game is unplayable.
            if not page.evaluate("() => !!document.createElement('canvas').getContext('webgl2')"):
                raise RuntimeError("Browser lacks WebGL2")
            started = time.monotonic()
            previous = ()
            for i in range(16):
                time.sleep(max(0, started + 2*i - time.monotonic()))
                stamp = time.monotonic() - started
                raw = page.screenshot(type="jpeg", quality=90, timeout=20000)
                with Image.open(BytesIO(raw)) as im:
                    im.thumbnail((640, 640), Image.Resampling.LANCZOS)
                    name = f"frame-{i:02}.jpg"
                    im.save(out.parent / name, quality=88)
                frames.append({"seconds": round(stamp, 3), "path": name})
                if i < len(STEPS):
                    action, keys = STEPS[i]
                    applied = apply_step(page, action, keys, previous)
                    if action == "start":
                        start_input = applied
                    previous = keys
            bad_assets = [r for r in failed_assets if r[0] in ("script","stylesheet","wasm") and
                          r[2] != "net::ERR_ABORTED"]
            if bad_assets:
                raise RuntimeError(f"Network failure loading game resources: {bad_assets[:3]}")
            record = {"capture_protocol": "gamegen-scripted-30s-v1", "capture_browser": browser.version,
                      "instance_id": row["instance_id"], "task_id": row["task_id"],
                      "task": task, "source": "scripted", "frames": frames, "steps": STEPS,
                      "start_input": start_input, "page_errors": errors[:12], "failed_requests": failed_assets[:12]}
        finally:
            browser.close()
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False) + "\n")
    tmp.replace(out)
    return "captured"


def job(row, root, task, chromium):
    started = time.monotonic()
    for attempt in range(2):
        try:
            status = capture(row, root, task, chromium)
            return {"instance_id": row["instance_id"], "status": status, "elapsed": round(time.monotonic()-started, 2)}
        except Exception as exc:
            error = str(exc)
    return {"instance_id": row["instance_id"], "status": "capture_error", "error": error,
            "elapsed": round(time.monotonic()-started, 2)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", required=True, type=Path, help="JSONL with instance_id, task_id, replay, play_url or local_entry")
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--shard", default="0/1")
    p.add_argument("--chromium", default=os.getenv("AAAWORLD_CHROMIUM"))
    a = p.parse_args()
    shard, count = map(int, a.shard.split("/"))
    if not 0 <= shard < count:
        p.error("Use a zero-based shard I/N")
    tasks = {g["id"]: g["title"]+"\n"+g["rounds"][0]["prompt"] for g in json.loads(CATALOG.read_text())["games"]}
    root = a.manifest.resolve().parent
    rows = [json.loads(s) for s in a.manifest.read_text().splitlines() if s.strip()]
    selected = [r for r in rows[shard::count] if not (root / r["replay"]).is_file() and not r.get("unavailable")]
    errors = 0
    with ProcessPoolExecutor(a.workers) as pool:
        jobs = [pool.submit(job, r, root, tasks[r["task_id"]], a.chromium) for r in selected]
        for future in as_completed(jobs):
            result = future.result()
            print(json.dumps(result, ensure_ascii=False), flush=True)
            errors += result["status"] == "capture_error"
    raise SystemExit(bool(errors))


if __name__ == "__main__":
    main()
