"""Observe a generated game with a real browser and a short model-directed play trace."""
import json
import os

from .provider import complete, unbox, with_images, write_json

GAME_URL = "http://game.aaaworld.invalid/"
WIDTH, HEIGHT = 960, 540

CONTROLLER = """You are playing a newly generated browser game. Read the screenshot and visible controls.
Choose up to six useful inputs to start and experience the core interaction. Use pixel coordinates in a 960×540
viewport. Return only a JSON array. An action is {"click":[x,y]}, {"move":[x,y]} or
{"keys":["w","Shift"],"ms":700}. Use ordinary Playwright key names, hold at most 2 seconds per action."""


def play(html, evidence_dir, model, task):
    if (evidence_dir / "trace.json").is_file():
        return json.loads((evidence_dir / "trace.json").read_text(encoding="utf-8"))
    from playwright.sync_api import sync_playwright
    evidence_dir.mkdir(parents=True, exist_ok=True)
    errors = []
    frames = []
    actions = []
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

        def capture():
            name = f"frame-{len(frames)}.jpg"
            page.screenshot(path=str(evidence_dir / name), type="jpeg", quality=74, timeout=15000)
            frames.append(name)

        capture()
        visible = page.locator("body").inner_text(timeout=3000)[:1600]
        plan, call = complete(model, CONTROLLER, with_images(task + "\nVisible text:\n" + visible,
                                                             [evidence_dir / frames[0]]))
        steps = json.loads(unbox(plan))
        if not isinstance(steps, list) or not steps:
            raise ValueError("Playtest controller returned an empty action plan.")
        for step in steps[:6]:
            if "click" in step or "move" in step:
                op = "click" if "click" in step else "move"
                x, y = step[op]
                getattr(page.mouse, op)(max(0, min(WIDTH - 1, int(x))), max(0, min(HEIGHT - 1, int(y))))
            elif "keys" in step:
                keys = step["keys"]
                if not isinstance(keys, list) or not keys or len(keys) > 4:
                    raise ValueError("Expected one to four keys in a playtest action.")
                for key in keys:
                    page.keyboard.down(key)
                page.wait_for_timeout(max(50, min(2000, int(step.get("ms", 500)))))
                for key in reversed(keys):
                    page.keyboard.up(key)
            else:
                raise ValueError("Unrecognized playtest action.")
            actions.append(step)
            page.wait_for_timeout(300)
            if len(actions) == 2:
                capture()
        capture()
        trace = {"actions": actions, "frames": frames, "initial_text": visible,
                 "final_text": page.locator("body").inner_text(timeout=3000)[:1600],
                 "page_errors": errors[:8], "controller_call": call}
        browser.close()
    write_json(evidence_dir / "trace.json", trace)
    return trace
