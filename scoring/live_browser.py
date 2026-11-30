"""Minimal local Playwright game environment, without LLMs or training.

Default uses real time. Optional clock_mode='virtual' uses Playwright Clock;
this only controls browser timers, not all WebAudio/network/worker time. Return
metadata explicitly records mode, fallback, and timer probe results.

Primary API references:
https://playwright.dev/python/docs/api/class-clock
https://playwright.dev/python/docs/api/class-keyboard
https://playwright.dev/python/docs/api/class-mouse
"""

import functools
import os
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlsplit

from PIL import Image

_INSTRUMENT = r"""(() => {
  const state = {raf_count:0, first_raf:null, last_raf:null, events:[], inputs:[]};
  Object.defineProperty(window, '__judgeObservation', {value:state});
  const append=(list,value)=>{list.push(value);if(list.length>100)list.shift();};
  for (const type of ['keydown','keyup','pointerdown','pointerup','pointermove','click','wheel'])
    addEventListener(type,e=>append(state.inputs,{type,at_ms:performance.now(),key:e.code||null,
      x:e.clientX??null,y:e.clientY??null,dx:e.movementX??null,dy:e.movementY??null,
      wheel_y:e.deltaY??null,trusted:e.isTrusted}),true);
  for (const type of ['gameplay.started','game.completed'])
    addEventListener(type,e=>append(state.events,{type,at_ms:performance.now(),detail:e.detail??null}));
  addEventListener('message',e=>{
    if(e.data && typeof e.data==='object' &&
       ['gameplay.started','game.completed'].includes(e.data.type))
      append(state.events,{type:e.data.type,at_ms:performance.now(),source:'postMessage'});
  });
  const frame=t=>{state.raf_count++;state.first_raf??=t;state.last_raf=t;requestAnimationFrame(frame);};
  requestAnimationFrame(frame);
})();"""


class _QuietHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, runtime_overlay=None, **kwargs):
        self.runtime_overlay = Path(runtime_overlay).resolve() if runtime_overlay else None
        super().__init__(*args, **kwargs)

    def translate_path(self, path):
        original = Path(super().translate_path(path))
        if self.runtime_overlay:
            candidate = self.runtime_overlay / original.relative_to(Path(self.directory))
            if candidate.exists():
                return str(candidate)
        return str(original)

    def log_message(self, format, *args):
        pass


class BrowserEnv:
    def __init__(
        self, output_dir, viewport=(1280, 720), headless=True, clock_mode="realtime", executable_path=None
    ):
        if clock_mode not in ("realtime", "virtual"):
            raise ValueError("clock_mode must be realtime or virtual")
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.viewport = {"width": int(viewport[0]), "height": int(viewport[1])}
        self.headless = headless
        self.executable_path = executable_path or os.environ.get("AAAWORLD_CHROMIUM")
        self.requested_clock_mode = clock_mode
        self.playwright = self.browser = self.context = self.page = self.server = None
        self.step_number = 0
        self.pointer = (0.0, 0.0)
        self.action_coordinate_space = "viewport_normalized"
        self.last_coordinate_mapping = None
        self.errors = []
        self.failed_requests = []
        self.actions = []
        self.clock_mode = "realtime"
        self.clock_fallback = None
        self.clock_probe = None
        self.advanced_ms = 0
        self.keys_held = set()
        self.buttons_held = set()

    def _open_page(self, virtual):
        self.context = self.browser.new_context(
            viewport=self.viewport, device_scale_factor=1, service_workers="block"
        )
        origin = self.server.server_address

        def local_only(route):
            url = urlsplit(route.request.url)
            if url.hostname == origin[0] and url.port == origin[1]:
                route.continue_()
            else:
                route.abort()

        self.context.route("**/*", local_only)
        self.context.route_web_socket("**/*", lambda ws: ws.close())
        self.page = self.context.new_page()
        if virtual:
            self.page.clock.install()
        self.page.add_init_script(_INSTRUMENT)
        self.page.on("pageerror", lambda e: self.errors.append({"type": "pageerror", "message": str(e)}))
        self.page.on(
            "console",
            lambda m: (
                self.errors.append({"type": "console.error", "message": m.text}) if m.type == "error" else None
            ),
        )
        self.page.on(
            "requestfailed", lambda r: self.failed_requests.append({"url": r.url, "failure": r.failure})
        )

    def reset(self, source_dir, index="index.html", runtime_overlay=None):
        from playwright.sync_api import sync_playwright

        self.close()
        source_dir = Path(source_dir).resolve()
        if not (source_dir / index).is_file() and not (
            runtime_overlay and (Path(runtime_overlay) / index).is_file()
        ):
            raise FileNotFoundError(source_dir / index)
        self.step_number = 0
        self.pointer = (0.0, 0.0)
        self.action_coordinate_space = "viewport_normalized"
        self.last_coordinate_mapping = None
        self.errors, self.failed_requests, self.actions = [], [], []
        self.advanced_ms = 0
        self.keys_held = set()
        self.buttons_held = set()
        self.clock_fallback = None
        self.clock_probe = None
        handler = functools.partial(_QuietHandler, directory=str(source_dir), runtime_overlay=runtime_overlay)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch(
            headless=self.headless,
            executable_path=self.executable_path,
            args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
        )
        url = f"http://127.0.0.1:{self.server.server_port}/" + quote(index, safe="/")
        virtual = self.requested_clock_mode == "virtual"
        try:
            self._open_page(virtual)
            response = self.page.goto(url, wait_until="load", timeout=30000)
            self.page.wait_for_timeout(300)
            if virtual:
                now = self.page.evaluate("Date.now()")
                self.page.clock.pause_at((now + 30) / 1000.0)
                before = self.page.evaluate("performance.now()")
                time.sleep(0.05)
                paused = self.page.evaluate("performance.now()")
                self.page.clock.run_for(100)
                after = self.page.evaluate("performance.now()")
                self.clock_probe = {
                    "paused_wall_probe_ms": 50,
                    "observed_paused_advance_ms": paused - before,
                    "requested_step_ms": 100,
                    "observed_step_ms": after - paused,
                }
                if abs(paused - before) > 5 or abs((after - paused) - 100) > 5:
                    raise RuntimeError("Virtual clock timer probe did not match requested advancement")
                self.advanced_ms += 100
            self.clock_mode = "virtual" if virtual else "realtime"
        except Exception as e:
            if not virtual:
                raise
            self.clock_fallback = str(e)
            if self.context:
                self.context.close()
            self.errors, self.failed_requests = [], []
            self._open_page(False)
            response = self.page.goto(url, wait_until="load", timeout=30000)
            self.page.wait_for_timeout(300)
            self.clock_mode = "realtime"
        self.start_wall = time.monotonic()
        self.http_status = response.status if response else None
        return self.observe()

    def _advance(self, milliseconds):
        milliseconds = int(milliseconds)
        if not 0 <= milliseconds <= 10000:
            raise ValueError("One action duration must be between 0 and 10000 ms")
        if self.clock_mode == "virtual":
            self.page.clock.run_for(milliseconds)
        else:
            self.page.wait_for_timeout(milliseconds)
        self.advanced_ms += milliseconds

    def _xy(self, action, x="x", y="y"):
        # Normalized viewport coordinates; relative_pointer uses CSS-pixel deltas.
        xx, yy = float(action[x]), float(action[y])
        if not 0 <= xx <= 1 or not 0 <= yy <= 1:
            raise ValueError("Absolute pointer coordinates must be normalized to [0,1]")
        if self.action_coordinate_space == "recorded_game_surface_normalized":
            rect = self.page.evaluate(
                """() => { const c=[...document.querySelectorAll('canvas')].map(c=>c.getBoundingClientRect()).filter(r=>r.width>0&&r.height>0).sort((a,b)=>b.width*b.height-a.width*a.height)[0];return c?{x:c.left,y:c.top,width:c.width,height:c.height}:null;}"""
            )
            if rect:
                self.last_coordinate_mapping = {"source": "largest_visible_canvas", "rect": rect}
                return rect["x"] + xx * rect["width"], rect["y"] + yy * rect["height"]
            self.last_coordinate_mapping = {
                "source": "viewport_no_visible_canvas",
                "note": "No canvas exists in this runtime; full-page surface fallback is explicit.",
            }
        return xx * (self.viewport["width"] - 1), yy * (self.viewport["height"] - 1)

    @staticmethod
    def _button(value):
        return {0: "left", 1: "middle", 2: "right"}.get(value, value) if value is not None else "left"

    def _action_block(self, action):
        duration = int(action.get("duration_ms", 500))
        events = sorted(action.get("events", []), key=lambda e: float(e.get("at_ms", 0)))
        initial_keys = action.get("initial_state", {}).get("keys_held", action.get("keys_held"))
        if initial_keys is not None:
            desired = set(initial_keys)
            for key in sorted(self.keys_held - desired):
                self.page.keyboard.up(key)
            for key in sorted(desired - self.keys_held):
                self.page.keyboard.down(key)
            self.keys_held = desired
        has_pointer_edges = any(e.get("type") in ("pointer.down", "pointer.up") for e in events)
        elapsed = 0
        for event in events:
            at = int(event.get("at_ms", 0))
            if not elapsed <= at <= duration:
                raise ValueError("Block event time must be within its duration")
            self._advance(at - elapsed)
            elapsed = at
            kind, data = event["type"], event.get("data", {})
            if kind in ("key.down", "key.up"):
                key = data.get("code") or data["key"]
                if kind == "key.down":
                    self.page.keyboard.down(key)
                    self.keys_held.add(key)
                else:
                    self.page.keyboard.up(key)
                    self.keys_held.discard(key)
            elif kind in ("pointer.move", "pointer.down", "pointer.up", "pointer.click"):
                if "x" in data and "y" in data:
                    self.pointer = self._xy(data)
                    self.page.mouse.move(*self.pointer)
                button = self._button(data.get("button"))
                if kind == "pointer.down":
                    self.page.mouse.down(button=button)
                    self.buttons_held.add(button)
                elif kind == "pointer.up":
                    self.page.mouse.up(button=button)
                    self.buttons_held.discard(button)
                elif kind == "pointer.click" and not has_pointer_edges:
                    self.page.mouse.click(
                        *self.pointer, button=button, click_count=int(data.get("click_count", 1))
                    )
            elif kind == "wheel":
                self.page.mouse.wheel(
                    float(data.get("deltaX", data.get("dx", 0))), float(data.get("deltaY", data.get("dy", 0)))
                )
            elif kind == "pointer.relative":
                self.pointer = (
                    self.pointer[0] + float(data.get("dx", 0)),
                    self.pointer[1] + float(data.get("dy", 0)),
                )
                self.page.mouse.move(*self.pointer)
            else:
                raise ValueError("Unsupported block event type: " + str(kind))
        self._advance(duration - elapsed)

    def step(self, action):
        kind = action.get("type", action.get("action"))
        self.action_coordinate_space = action.get("coordinate_space", "viewport_normalized")
        duration = int(action.get("hold_ms", action.get("duration_ms", 500 if kind == "action_block" else 300)))
        if kind == "action_block":
            self._action_block(action)
        elif kind == "wait":
            self._advance(duration)
        else:
            raise ValueError("Unsupported action type: " + str(kind))
        self.step_number += 1
        self.actions.append(
            {"step": self.step_number, "action": dict(action), "requested_advance_ms": duration}
        )
        result = self.observe()
        result["last_action"] = self.actions[-1]
        return result

    def observe(self):
        screenshot = self.output_dir / f"step-{self.step_number:04d}.png"
        self.page.screenshot(path=str(screenshot))
        observed = self.page.evaluate("""() => { const s=window.__judgeObservation;
          return {title:document.title,text:document.body?.innerText.slice(0,6000)||'',
          pointer_locked:!!document.pointerLockElement,document_time_ms:performance.now(),
          canvas_count:document.querySelectorAll('canvas').length,
          raf_count:s?.raf_count??0,first_raf:s?.first_raf??null,last_raf:s?.last_raf??null,
          runtime_events:s?.events??[],recent_inputs:(s?.inputs??[]).slice(-20)}; }""")
        elapsed = (observed["last_raf"] or 0) - (observed["first_raf"] or 0)
        observed["browser_raf_fps"] = (observed["raf_count"] - 1) * 1000 / elapsed if elapsed > 0 else None
        return {
            "step": self.step_number,
            "screenshot": str(screenshot),
            "url": self.page.url,
            "http_status": self.http_status,
            "observation": observed,
            "errors": list(self.errors),
            "failed_requests": list(self.failed_requests),
            "clock": {
                "requested": self.requested_clock_mode,
                "active": self.clock_mode,
                "fallback_reason": self.clock_fallback,
                "timer_probe": self.clock_probe,
                "requested_advance_total_ms": self.advanced_ms,
                "wall_elapsed_seconds": time.monotonic() - self.start_wall,
                "limitation": "Virtual mode controls Playwright-supported page timers only; browser_raf_fps is observation callback cadence, not measured game rendering throughput.",
            },
            "coordinate_space": self.action_coordinate_space,
            "coordinate_mapping": self.last_coordinate_mapping,
            "input_state": {"keys_held": sorted(self.keys_held), "buttons_held": sorted(self.buttons_held)},
        }

    def close(self):
        if self.context:
            self.context.close()
        if self.browser:
            self.browser.close()
        if self.playwright:
            self.playwright.stop()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        self.context = self.page = self.browser = self.playwright = self.server = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class ObservationError(RuntimeError):
    """A fresh browser frame was unavailable."""


class SeededEnvironment(BrowserEnv):
    def __init__(self, output_dir, seed):
        self.episode_seed = int(seed)
        super().__init__(output_dir, clock_mode="virtual")

    def _open_page(self, virtual):
        super()._open_page(virtual)
        self.screenshot_timeout_ms = 90000 if virtual else 30000
        if virtual:
            # A heavy SwiftShader frame can finish after the default30s.
            # Waiting for capture does not advance the paused game clock.
            self.page.screenshot = functools.partial(self.page.screenshot, timeout=90000)
            # Freeze the blank page before loading game scripts. The base
            # reset later pauses at now+30ms; a running clock can overtake
            # that target between RPCs under software-rendering load.
            now = self.page.evaluate("Date.now()")
            self.page.clock.pause_at((now + 60000) / 1000.0)
        # This affects Math.random before game scripts. It does not promise
        # deterministic WebGL, network responses, or crypto randomness.
        self.page.add_init_script(
            "(() => {let state="
            + str(self.episode_seed % 4294967296)
            + "; Math.random=()=>{state=(Math.imul(1664525,state)+1013904223)>>>0;return state/4294967296;};})();"
        )

    def reset(self, source_dir, index="index.html", runtime_overlay=None):
        self.callback_errors = []
        self.clock_origin_ms = None
        observation = super().reset(source_dir, index, runtime_overlay)
        if self.clock_mode == "virtual":
            # Replace the base reset's 300ms wall wait with an explicit
            # startup advance now that navigation starts paused.
            self._advance(300)
            observation = self.observe()
        return observation

    def _advance(self, milliseconds):
        before = self.advanced_ms
        try:
            return super()._advance(milliseconds)
        except Exception as exc:
            message = str(exc)
            if (
                self.clock_mode != "virtual"
                or "Clock.run_for:" not in message
                or "ClockController._callFirstTimer" not in message
            ):
                raise
            # Playwright runs all due timers and advances to the requested
            # time before rethrowing the first game callback exception.
            # Confirm that observed progress before accounting for it.
            actual = self.page.evaluate("performance.now()") - self.clock_origin_ms
            expected = before + int(milliseconds)
            if abs(actual - expected) > 1:
                raise
            self.advanced_ms = actual
            record = {
                "type": "game_runtime_error",
                "message": message,
                "requested_advance_ms": int(milliseconds),
                "observed_advance_ms": actual - before,
                "advanced_total_ms": actual,
            }
            self.callback_errors.append(record)
            self.errors.append(record)

    def observe(self):
        try:
            observation = super().observe()
        except Exception as exc:
            raise ObservationError(str(exc)) from exc
        if self.clock_mode == "virtual" and self.clock_origin_ms is None:
            self.clock_origin_ms = observation["observation"]["document_time_ms"] - self.advanced_ms
        observation["clock"]["startup_protocol"] = "paused-before-navigation-v1"
        observation["capture"] = {"screenshot_timeout_ms": self.screenshot_timeout_ms}
        png = Path(observation["screenshot"])
        jpeg = png.with_suffix(".jpg")
        with Image.open(png) as image:
            image.thumbnail((640, 480))
            image.convert("RGB").save(jpeg, quality=82)
        png.unlink()
        observation["screenshot"] = str(jpeg.resolve())
        return observation
