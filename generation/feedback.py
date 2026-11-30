"""Feedback for revisions always comes from the immediately preceding playable version."""
import json
import subprocess
import sys
from pathlib import Path

from .playtest import play
from .provider import structured_call, with_images, write_json

DIMENSIONS = ("playability", "stability", "visual_quality", "interaction_feedback")
SELF_REVIEW = """Review your generated game as a player. Rate overall reference attainment from 0 to 100.
Rate playability, stability, visual quality and interaction/visual feedback from 0 to 4.
Use the supplied actual playtest screenshots, controls and errors. Identify one or two concrete changes.
Return only a JSON object with numeric overall, playability, stability, visual_quality, interaction_feedback,
and a specific feedback string. Use frame_observations to match each image to its point in play. When a capture times out,
describe the missing observation accurately and judge only the evidence available."""


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def validate_scores(data):
    for key in ("overall", *DIMENSIONS):
        value = data.get(key)
        limit = 100 if key == "overall" else 4
        if type(value) not in (int, float) or not 0 <= value <= limit:
            raise ValueError(f"{key} must be a number from 0 to {limit}.")


def human_input(mode, data):
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object for this round's feedback.")
    comment = data.get("comment", "")
    if not isinstance(comment, str):
        raise ValueError("comment must be text.")
    if mode == "hitl-dev":
        if not comment.strip():
            raise ValueError("Enter a developer comment after playing the preceding round.")
        return {"comment": comment.strip()}
    validate_scores(data)
    return {key: data[key] for key in ("overall", *DIMENSIONS)} | {"comment": comment.strip()}


def visual_feedback(previous, model, task):
    folder = previous / "playtest"
    trace = play(previous / "index.html", folder, model, task["title"])
    # The controller's model metadata is kept on disk. Only observations go to the reviewer.
    observations = {k: trace[k] for k in ("actions", "initial_text", "final_text", "page_errors")}
    for key in ("frame_observations", "observation_errors"):
        if key in trace:
            observations[key] = trace[key]
    images = [folder / name for name in trace["frames"]]
    return json.dumps(observations, ensure_ascii=False), images


def validate_review(review):
    if not isinstance(review, dict):
        raise ValueError("the review must be a JSON object")
    validate_scores(review)
    if not isinstance(review.get("feedback"), str) or not review["feedback"].strip():
        raise ValueError("the review needs written feedback")
    return {key: review[key] for key in ("overall", *DIMENSIONS, "feedback")}


def self_review(previous, model, task):
    path = previous / "self-review.json"
    if path.is_file():
        return read(path)
    observations, images = visual_feedback(previous, model, task)
    context = ("Review the game in the screenshots. Read-only task and playtest observations follow.\n"
               + json.dumps({"task": task["rounds"][0]["prompt"], "playtest": json.loads(observations)}, ensure_ascii=False)
               + "\nReturn only the score and feedback JSON for this version.")
    review, call = structured_call(model, SELF_REVIEW, with_images(context, images),
                                   previous, "self-review", validate_review)
    write_json(path, {"review": review, "call": call})
    return read(path)


def revision(mode, task, model, number, previous, supplied):
    if mode == "fixed":
        prompt = task["rounds"][number - 1]["prompt"]
        if number >= 3:
            observations, images = visual_feedback(previous, model, task)
            return prompt + "\n上一版实际试玩的输入和观察：\n" + observations, images
        return prompt, []
    if mode == "self-corr":
        report = previous / "auto.json"
        if not report.is_file():
            subprocess.run([sys.executable, "-m", "scoring.auto", "--game", str(previous / "index.html"),
                            "--task-id", task["id"], "--output", str(report)],
                           cwd=Path(__file__).resolve().parents[1], check=True)
        result = read(report)
        if result["status"] not in {"completed", "gate_failed"} or not result.get("feedback"):
            raise ValueError("Auto must return a completed report or a documented gate failure.")
        findings = [
            f"{item_id} {item['name']} ({item['status']}, {item['score']}/{item['max_score']}): {item['observed']}"
            for item_id, item in result["items"].items()
            if item["status"] in {"failed", "partial", "not_observable"}
        ]
        prompt = (f"依据上一版的 Auto 客观评测，在同一作品基础上改进一轮。\n"
                  f"上轮客观评分：{result['total_score']}/100，状态：{result['status']}。\n"
                  + result["feedback"])
        if findings:
            prompt += "\n逐项观察（未观测到的项目请先试玩核实）：\n" + "\n".join(findings)
        return prompt, []
    if mode == "sub-rsi":
        review = self_review(previous, model, task)["review"]
        return "请依据你自己对上一版试玩后的主观评分与改进建议，改进同一作品：\n" + json.dumps(review, ensure_ascii=False), []
    if mode == "hitl-dev":
        return supplied["comment"], []
    scores = [supplied[k] for k in DIMENSIONS]
    overall = supplied["overall"]
    return (f"玩家对上一版整体质量评分为 {overall}/100，四维评分（0–4）为可玩性 {scores[0]}、"
            f"稳定性 {scores[1]}、视觉质量 {scores[2]}、交互与视觉反馈 {scores[3]}。"
            f"请据此改进上一版游戏。\n" + supplied["comment"]).strip(), []
