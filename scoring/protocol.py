"""Shared judge inputs and output contract for the three replay scorers."""
import json
import math
from pathlib import Path

SYSTEM = "你是游戏试玩评测员。依据实际可见的试玩画面、操作反馈和任务说明评价游戏，不推测未出现的内容。最终只输出JSON：overall为0–100数值；tiers含playability、stability、visuals、feedback四个0–4整数；checklist按给定任务ID输出布尔值；recommended为布尔值。不要编造证据、模型来源或测试结果。"
TIERS = ("playability", "stability", "visuals", "feedback")
CHECKS = {
    "core-gameplay-loop": "可以实际体验核心玩法循环",
    "feedback-and-outcome": "操作、状态变化、目标或胜负具有清晰反馈",
    "launch-and-control": "游戏能够正常启动，并提供可理解的核心操作方式",
    "runtime-stability": "试玩过程中没有阻断体验的崩溃、卡死或严重错误",
}
BASE_MODEL = "Qwen/Qwen3.5-35B-A3B"
TRAINED_MODEL = "Lance1573/AAAWorld-GRA-35B-A3B"


def evidence(path):
    row = json.loads(path.read_text(encoding="utf-8"))
    frames = row["frames"]
    if len(frames) != 16:
        raise ValueError("The frozen replay protocol uses 16 chronological frames")
    times = [f["seconds"] for f in frames]
    if times != sorted(times):
        raise ValueError("Frames must be in chronological order")
    images = [{"type": "image", "path": str((path.parent / f["path"]).resolve(strict=True))} for f in frames]
    source = {"human": "真实人类试玩", "scripted": "脚本操作试玩", "agent": "智能体试玩"}[row["source"]]
    text = ("以上画面按录像时间顺序排列，对应秒数：" + json.dumps(times) +
            "。它们是整段真实录像的抽帧，未展示的过程不应推测。\n任务与玩法说明：\n" +
            row["task"] + "\n检查项：\n" + "\n".join(f"{key}：{hint}" for key, hint in CHECKS.items()) +
            "\n主评分口径：平台人工主评分（与参考作品质量对比），0表示完全不符合或不可玩，100表示最高质量；同时评价操控、稳定性、画面和反馈。\n" +
            "这是一次" + source + "录像。仅根据可见内容提交结构化评分。")
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": images + [{"type": "text", "text": text}]}]


def parse(text):
    content = text.strip()
    if content.startswith("```") and content.endswith("```"):
        content = content.partition("\n")[2][:-3].strip()
    try:
        value = json.loads(content)
    except ValueError:
        return None
    if not isinstance(value, dict) or set(value) != {"overall", "tiers", "checklist", "recommended"}:
        return None
    overall, tiers, checks = value["overall"], value["tiers"], value["checklist"]
    if type(overall) not in (float, int) or not math.isfinite(overall) or not 0 <= overall <= 100:
        return None
    if not isinstance(tiers, dict) or set(tiers) != set(TIERS) or any(type(v) is not int or not 0 <= v <= 4 for v in tiers.values()):
        return None
    if not isinstance(checks, dict) or set(checks) != set(CHECKS) or any(type(v) is not bool for v in checks.values()):
        return None
    return value if type(value["recommended"]) is bool else None


def parse_local(solution):
    """The frozen Qwen scorer accepts task-specific checklist keys."""
    if isinstance(solution, dict):
        value = solution
    else:
        text = str(solution).strip()
        if text.startswith('```') and text.endswith('```'):
            if '\n' not in text:
                return None
            text = text.split('\n', 1)[1].rsplit('```', 1)[0].strip()
        try:
            value = json.loads(text)
        except (ValueError, TypeError):
            return None
    if not isinstance(value, dict) or not {'overall', 'tiers', 'checklist'} <= value.keys():
        return None
    score = value['overall']
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score) or not 0 <= score <= 100:
        return None
    if not isinstance(value['tiers'], dict) or not isinstance(value['checklist'], dict):
        return None
    for tier in value['tiers'].values():
        if isinstance(tier, bool) or not isinstance(tier, (int, float)) or not math.isfinite(tier) or tier != int(tier) or not 0 <= tier <= 4:
            return None
    for p in value['checklist'].values():
        if not isinstance(p, (bool, int, float)) or not math.isfinite(float(p)) or not 0 <= p <= 1:
            return None
    return value
