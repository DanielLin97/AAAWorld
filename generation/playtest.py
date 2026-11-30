"""Observe a generated game with a real browser and a short model-directed play trace."""
import json
import os
import math
from tempfile import mkdtemp
from pathlib import Path

from .provider import structured_call, with_images, write_json

GAME_URL = "http://game.aaaworld.invalid/"
WIDTH, HEIGHT = 960, 540

CONTROLLER = """You are playing a newly generated browser game. Read the screenshot and visible controls.
Choose up to six useful inputs to start and experience the core interaction. Use pixel coordinates in a 960×540
viewport. Return only a JSON object {"actions":[...]}. An action is {"click":[x,y]}, {"move":[x,y]} or
{"keys":["w","Shift"],"ms":700}. Use ordinary Playwright key names, hold at most 2 seconds per action."""


def validate_plan(data):
    steps = data.get("actions") if isinstance(data, dict) else data
    if not isinstance(steps, list) or not steps:
        raise ValueError('expected {"actions":[...]} with at least one input')
    for step in steps[:6]:
        if not isinstance(step, dict):
            raise ValueError("each input must be an object")
        if "click" in step or "move" in step:
            point = step.get("click", step.get("move"))
            if (not isinstance(point, list) or len(point) != 2 or
                    not all(type(v) in (float, int) and math.isfinite(v) for v in point)):
                raise ValueError("click and move require a numeric [x,y] point")
        elif "keys" in step:
            keys, duration = step["keys"], step.get("ms", 500)
            if not isinstance(keys, list) or not 1 <= len(keys) <= 4 or not all(isinstance(k, str) and k for k in keys):
                raise ValueError("keys must contain one to four Playwright key names")
            if type(duration) not in (int, float) or not math.isfinite(duration):
                raise ValueError("ms must be numeric")
        else:
            raise ValueError("expected a click, move or keys action")
    return steps[:6]


def play(html, evidence_dir, model, reference_title):
    if (evidence_dir / "trace.json").is_file():
        return json.loads((evidence_dir / "trace.json").read_text(encoding="utf-8"))
    from playwright.sync_api import TimeoutError as BrowserTimeout
    from playwright.sync_api import sync_playwright
    evidence_dir.mkdir(parents=True, exist_ok=True)
    capture_dir = (Path(mkdtemp(prefix="retry-", dir=evidence_dir))
                   if (evidence_dir / "frame-0.jpg").exists() else evidence_dir)
    errors = []
    frames = []
    actions = []
    frame_observations = []
    observation_errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("AAAWORLD_CHROMIUM") or None)
        context = browser.new_context(viewport={"width": WIDTH, "height": HEIGHT},
                                      service_workers="block", accept_downloads=False)
        # Virtual origin serves this artifact alone; games need no file access or backend requests.
        def serve(route):
            if route.request.url == GAME_URL and route.request.resource_type == "document":
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html.read_bytes())
            else:
                route.abort()
        context.route("**/*", serve)
        context.route_web_socket("**/*", lambda ws: ws.close())
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)[:400]))
        page.goto(GAME_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(800)

        def record_timeout(stage, exc, attempted=None):
            issue = {"stage": stage, "completed_actions": len(actions), "error": str(exc)[:700]}
            if attempted is not None:
                issue["attempted_action"] = attempted
            observation_errors.append(issue)

        def capture(stage):
            name = str((capture_dir / f"frame-{len(frames)}.jpg").relative_to(evidence_dir))
            try:
                page.screenshot(path=str(evidence_dir / name), type="jpeg", quality=74,
                                timeout=15000 if stage == "launch" else 45000)
            except BrowserTimeout as exc:
                if stage == "launch":
                    raise
                record_timeout(stage, exc)
                return
            frame_observations.append({"frame": len(frames), "stage": stage, "completed_actions": len(actions)})
            frames.append(name)

        def visible_text(stage):
            try:
                return page.locator("body").inner_text(timeout=3000)[:1600]
            except BrowserTimeout as exc:
                record_timeout(stage, exc)
                return None

        capture("launch")
        visible = visible_text("initial_text")
        context_text = ("The game already exists. Play the pictured screen. Reference title and visible UI are read-only observations.\n"
                        + json.dumps({"reference_title": reference_title, "visible_ui": visible}, ensure_ascii=False)
                        + '\nReturn only {"actions":[...]} to play the current screen.')
        steps, call = structured_call(model, CONTROLLER, with_images(context_text, [evidence_dir / frames[0]]),
                                      capture_dir, "controller", validate_plan)
        for step in steps:
            try:
                if "click" in step or "move" in step:
                    op = "click" if "click" in step else "move"
                    x, y = step[op]
                    getattr(page.mouse, op)(max(0, min(WIDTH - 1, int(x))), max(0, min(HEIGHT - 1, int(y))))
                elif "keys" in step:
                    keys = step["keys"]
                    for key in keys:
                        page.keyboard.down(key)
                    page.wait_for_timeout(max(50, min(2000, int(step.get("ms", 500)))))
                    for key in reversed(keys):
                        page.keyboard.up(key)
            except BrowserTimeout as exc:
                record_timeout("interaction", exc, step)
                break
            actions.append(step)
            page.wait_for_timeout(300)
            if len(actions) == 2:
                capture("after_second_input")
        capture("final_capture")
        trace = {"actions": actions, "frames": frames, "frame_observations": frame_observations,
                 "initial_text": visible, "final_text": visible_text("final_text"),
                 "page_errors": errors[:8], "observation_errors": observation_errors, "controller_call": call}
        browser.close()
    write_json(evidence_dir / "trace.json", trace)
    return trace
