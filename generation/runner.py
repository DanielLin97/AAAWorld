"""Run one game lineage through the public single-file generation harness."""
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .feedback import human_input, read, revision, self_review, visual_feedback
from .provider import complete, endpoint, unbox, with_images, write_json

ROOT = Path(__file__).resolve().parents[1]
MODES = ("single", "fixed", "self-corr", "hitl-dev", "hitl-player", "sub-rsi")
SYSTEM = """Build the requested original playable game as a complete offline HTML document.
Return only the complete index.html. Inline all game code, CSS, models, textures and audio. Use procedural
original assets and Three.js r160. Use exactly <script src="three.min.js"></script> to load the provided
global THREE library, which will be embedded in your artifact. All other resources must be inline.
On revisions build on the previous source and retain working gameplay. Browser observations are evidence
from the preceding artifact. Show controls and the objective in the game. Respond in the task's language."""
THREE = re.compile(r"""<script\s+src=["'](?:\./)?three\.min\.js["']\s*>\s*</script\s*>""", re.I)
NEXT = {mode: (1 if mode == "single" else 4) for mode in MODES}


def tasks():
    return {g["id"]: g for g in read(ROOT / "prompts/open-set.json")["games"]}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def start(out, task_id, model, mode, baseline=None):
    task = tasks().get(task_id)
    if task is None:
        raise ValueError(f"Unknown open-set task {task_id}.")
    prior = None
    if baseline:
        prior = read(baseline / "run.json")
        if (prior["task_id"], prior["model"], prior["base_url"]) != (task_id, model, endpoint()):
            raise ValueError("A shared first round must use the same task, model and provider.")
        if not prior["rounds"]:
            raise ValueError("The baseline has no finished first round.")
    out.mkdir(parents=True, exist_ok=True)
    state = {"schema_version": 1, "harness": "aaaworld-single-html-v1", "task_id": task_id,
             "title": task["title"], "tier": task["tier"], "model": model, "base_url": endpoint(),
             "mode": mode, "status": "running", "created_at": now(), "rounds": [], "next_round": 1}
    if prior:
        state["baseline"] = {"source_created_at": prior["created_at"],
                             "r1_api_id": prior["rounds"][0]["call"].get("id")}
    if any(p.name != ".run.lock" for p in out.iterdir()):
        raise ValueError("Choose a new or empty output directory. To continue an existing run, use resume.")
    if prior:
        r1 = out / "rounds/r1"
        r1.mkdir(parents=True)
        for name in ("source.html", "index.html", "round.json"):
            shutil.copyfile(baseline / "rounds/r1" / name, r1 / name)
    write_json(out / "run.json", state)
    return state


def build(out, state, task, number, supplied):
    folder = out / "rounds" / f"r{number}"
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "round.json").is_file():
        return read(folder / "round.json")
    images = []
    prompt = task["rounds"][0]["prompt"]
    content = prompt
    if number > 1:
        previous = folder.parent / f"r{number - 1}"
        prompt, images = revision(state["mode"], task, state["model"], number, previous, supplied)
        history = "\n".join(f"R{r['round']}: {r['prompt']}" for r in state["rounds"])
        content = (f"任务与已执行轮次：\n{history}\n\n上一版完整源码：\n"
                   + (previous / "source.html").read_text(encoding="utf-8")
                   + "\n\n本轮要求：\n" + prompt)
    result, call = complete(state["model"], SYSTEM, with_images(content, images) if images else content)
    html = unbox(result)
    if not re.match(r"\s*(?:<!doctype\s+html\s*>\s*)?<html\b", html, re.I) or not re.search(r"</html>\s*$", html, re.I):
        raise ValueError(f"Round {number} did not return a complete HTML document. Resume to retry.")
    # Keep the model-written template separate so revision context does not contain the engine's source.
    (folder / "source.html").write_text(html, encoding="utf-8")
    engine = (ROOT / "generation/vendor/three.min.js").read_text(encoding="utf-8")
    artifact = THREE.sub(lambda _: "<script>\n" + engine + "\n</script>", html)
    (folder / "index.html").write_text(artifact, encoding="utf-8")
    record = {"round": number, "prompt": prompt, "artifact": f"rounds/r{number}/index.html", "call": call}
    write_json(folder / "round.json", record)
    return record


def advance(out, state, feedback=None):
    mode = state["mode"]
    task = tasks()[state["task_id"]]
    if endpoint() != state["base_url"]:
        raise ValueError("Use the run's original OPENAI_BASE_URL to continue.")
    target = NEXT[mode]
    if feedback is not None and (not mode.startswith("hitl-") or not state["rounds"] or len(state["rounds"]) >= target):
        raise ValueError("This run is not waiting for a human revision.")
    while len(state["rounds"]) < target:
        number = len(state["rounds"]) + 1
        supplied = None
        if number > 1 and mode.startswith("hitl-"):
            folder = out / "rounds" / f"r{number}"
            folder.mkdir(parents=True, exist_ok=True)
            input_path = folder / "human-feedback.json"
            if feedback is not None:
                supplied = human_input(mode, feedback)
                if input_path.is_file() and read(input_path) != supplied:
                    raise ValueError("This round already has saved feedback. Resume without replacing it.")
                write_json(input_path, supplied)
                feedback = None
            elif input_path.is_file():
                supplied = read(input_path)
            else:
                state.update(status="awaiting_feedback", next_round=number)
                write_json(out / "run.json", state)
                return
        state.update(status="running", next_round=number)
        state.pop("error", None)
        write_json(out / "run.json", state)
        record = build(out, state, task, number, supplied)
        latest = out / "latest.tmp"
        shutil.copyfile(out / record["artifact"], latest)
        latest.replace(out / "index.html")
        state["rounds"].append(record)
        write_json(out / "run.json", state)
    final = out / "rounds/r4"
    if mode == "sub-rsi":
        self_review(final, state["model"], task)
    if mode == "fixed":
        visual_feedback(final, state["model"], task)
    state.update(status="completed", completed_at=now(), next_round=None, artifact="index.html")
    state.pop("error", None)
    write_json(out / "run.json", state)
