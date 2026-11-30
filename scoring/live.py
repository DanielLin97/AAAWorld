"""Review a game by directing a player in a fresh browser episode."""

import argparse
import json
import sys
import tempfile
from pathlib import Path

from .live_browser import SeededEnvironment
from .live_player import PLAYER_SYSTEM, FixedPlayer, action_block, parse_json
from .protocol import BASE_MODEL, CHECKS, SYSTEM, TRAINED_MODEL, parse_local
from .replay import BUDGET, tool_frames

LIVE_TOOLS = """你是实时游戏的高层评审员。低层玩家会按你的目的试玩；先观察已经真实运行的片段。
每次只输出一个JSON：
{"tool":"play","seconds":10,"goal":"需要复测的具体机制"} 继续试玩，最多30秒；
{"tool":"reset"} 重置当前游戏；
{"tool":"look","frames":[0,12]} 回看历史截图；
{"tool":"compare","frames":[0,12]} 比较两个已见状态；
{"tool":"crop","frame":12,"box":[0.1,0.1,0.9,0.9]} 放大截图局部；
{"tool":"memory","text":"简短证据与尚未验证的问题"} 更新记忆。
足够时直接提交原格式评分JSON（overall、tiers、checklist、recommended）。
评分只依据实际见到的内容。最多90秒试玩、8次高层调用，工具调用和评分共384个生成token、4096个图像token。"""

LIMITS = dict(
    BUDGET,
    game_seconds=90,
    player_actions=180,
    initial_play_seconds=10,
    segment_seconds_max=30,
    player_output_tokens_per_action=512,
)


def blocks(images, text):
    return [{"type": "image", "path": str(p)} for p in images] + [{"type": "text", "text": text}]


def log(path, row):
    with path.open("a", encoding="utf-8") as f:
        print(json.dumps(row, ensure_ascii=False), file=f)


class Episode:
    def __init__(self, env, entry, description, directory, player):
        self.env, self.entry, self.description = env, entry, description
        self.directory, self.player = directory, player
        self.history, self.frames, self.times, self.images = [], [], [], []
        self.memory, self.tools = "", {}
        self.usage = {
            "calls": 0,
            "image_tokens": 0,
            "prompt_tokens": 0,
            "generated_tokens": 0,
            "game_time_ms": 0,
            "player_calls": 0,
            "player_generated_tokens": 0,
        }
        self.clocks = []
        self.reset()

    def observe(self, obs):
        self.obs = obs
        self.frames.append(obs["screenshot"])
        self.times.append(self.usage["game_time_ms"])

    def reset(self):
        self.env.output_dir = self.directory / f"frames-{len(self.clocks)}"
        self.env.output_dir.mkdir(exist_ok=True)
        self.observe(self.env.reset(self.entry.parent, self.entry.name))
        self.clocks.append(self.obs["clock"])
        self.images = self.frames[-1:]
        return {"tool": "reset", "frame": len(self.frames) - 1}

    def play(self, seconds, goal=""):
        from playwright.sync_api import Error as PlaywrightError

        count = min(
            LIMITS["player_actions"] - self.usage["player_calls"],
            max(1, int(min(LIMITS["segment_seconds_max"], max(0.5, seconds)) * 2)),
        )
        start = self.frames[-1]
        for _ in range(count):
            state = {
                "task": self.description,
                "memory": {"reviewer_request": goal} if goal else {},
                "input_state": self.obs["input_state"],
                "runtime_events": self.obs["observation"]["runtime_events"][-12:],
                "next_action_duration_ms": 500,
                "coordinate_space": "recorded_game_surface_normalized",
            }
            seen = self.frames[-2:]
            text, tokens = self.player.respond(
                [
                    {"role": "system", "content": PLAYER_SYSTEM},
                    {"role": "user", "content": blocks(seen, json.dumps(state, ensure_ascii=False))},
                ]
            )
            action = action_block(text)
            error = None
            before = self.env.advanced_ms
            if action is not None:
                action["duration_ms"] = 500
                try:
                    obs = self.env.step(action)
                except (KeyError, TypeError, ValueError, PlaywrightError) as exc:
                    error = str(exc)
            else:
                error = "invalid_action_block"
            gap = max(0, 500 - (self.env.advanced_ms - before))
            if gap:
                obs = self.env.step({"type": "wait", "duration_ms": gap})
            elif error:
                obs = self.env.observe()
            self.usage["player_calls"] += 1
            self.usage["player_generated_tokens"] += tokens
            self.usage["game_time_ms"] += self.env.advanced_ms - before
            self.observe(obs)
            log(
                self.directory / "player.jsonl",
                {
                    "at_ms": self.times[-1],
                    "completion": text,
                    "action": action,
                    "error": error,
                    "input_state": obs["input_state"],
                    "goal": goal,
                    "observed_frames": [str(Path(p).relative_to(self.directory)) for p in seen],
                    "frame": str(Path(self.frames[-1]).relative_to(self.directory)),
                },
            )
        self.images = [start, self.frames[-1]]
        return {
            "tool": "play",
            "executed_actions": count,
            "game_time_ms": self.times[-1],
            "frames": [len(self.frames) - 1],
            "last_input_state": self.obs["input_state"],
        }

    def prompt(self, force_score):
        remaining = LIMITS["game_seconds"] - self.times[-1] / 1000
        instruction = "现在结束取证，直接提交原格式评分JSON。" if force_score else LIVE_TOOLS
        instruction += "\n历史截图索引: " + ", ".join(f"{i}:{at / 1000:g}s" for i, at in enumerate(self.times))
        instruction += "\n工作记忆: " + self.memory + "\n剩余试玩秒数: " + str(max(0, remaining))
        images = self.images[: max(0, (LIMITS["image_tokens"] - self.usage["image_tokens"]) // 256)]
        return [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": self.description},
            *self.history[-12:],
            {"role": "user", "content": blocks(images, instruction)},
        ]

    def execute(self, name, action):
        self.images = []
        if name == "play":
            try:
                seconds = float(action.get("seconds", 10))
            except (ValueError, TypeError):
                return {"error": "invalid_tool_arguments", "argument": "seconds"}
            return self.play(seconds, str(action.get("goal", ""))[:500])
        if name == "reset":
            return self.reset()
        if name in ("look", "compare"):
            ids = tool_frames(action.get("frames", []), 2)
            if ids is None:
                return {"error": "invalid_tool_arguments", "argument": "frames"}
            ids = [i for i in ids if type(i) is int and 0 <= i < len(self.frames)]
            self.images = [self.frames[i] for i in ids]
            return {"tool": name, "frames": ids}
        if name == "memory":
            self.memory = str(action.get("text", ""))[:1200]
            return {"tool": name, "saved": True}
        if name == "crop":
            from PIL import Image

            idx, box = action.get("frame"), action.get("box")
            if (
                type(idx) is not int
                or not 0 <= idx < len(self.frames)
                or not isinstance(box, list)
                or len(box) != 4
            ):
                return {"error": "invalid_crop"}
            try:
                coords = [max(0, min(1, float(v))) for v in box]
            except (TypeError, ValueError):
                return {"error": "invalid_crop"}
            with Image.open(self.frames[idx]) as im:
                l, t, r, b = [int(v * side) for v, side in zip(coords, (im.width, im.height) * 2)]
                if l >= r or t >= b:
                    return {"error": "empty_crop"}
                dest = self.directory / f"crop-{self.usage['calls']}.jpg"
                im.crop((l, t, r, b)).save(dest)
            self.images = [str(dest)]
            return {"tool": name, "frame": idx, "box": coords}
        return {"error": "invalid_tool"}


def review(entry, description, directory, reviewer, player, seed):
    with SeededEnvironment(directory, seed) as env:
        match = Episode(env, entry, description, directory, player)
        match.play(LIMITS["initial_play_seconds"])
        used = match.usage
        prediction, completion, stop = None, "", "call_budget"
        for index in range(LIMITS["calls"]):
            left = LIMITS["generated_tokens"] - used["generated_tokens"]
            if left <= 0:
                stop = "generated_token_budget"
                break
            prompt = match.prompt(index == LIMITS["calls"] - 1 or left < 160)
            features, costs = reviewer.encode(prompt)
            if used["image_tokens"] + costs["image_tokens"] > LIMITS["image_tokens"]:
                stop = "image_token_budget"
                break
            if used["prompt_tokens"] + costs["prompt_tokens"] > LIMITS["prompt_tokens"]:
                stop = "prompt_token_budget"
                break
            if costs["prompt_tokens"] + left > 8192:
                raise ValueError("Live model context exceeds 8192 tokens.")
            completion, tokens = reviewer.generate(features, left)
            used["calls"] += 1
            used["generated_tokens"] += tokens
            for field in ("image_tokens", "prompt_tokens"):
                used[field] += costs[field]
            prediction = parse_local(completion)
            last = prompt[-1]["content"]
            turn = {
                "call": index + 1,
                "at_ms": used["game_time_ms"],
                "completion": completion,
                "prompt_tokens": costs["prompt_tokens"],
                "image_tokens": costs["image_tokens"],
                "generated_tokens": tokens,
                "instruction": last[-1]["text"],
                "frames": [str(Path(b["path"]).relative_to(directory)) for b in last[:-1]],
            }
            if prediction is not None:
                log(directory / "reviewer.jsonl", turn)
                stop = "submitted_score"
                break
            action = parse_json(completion[completion.find("{") : completion.rfind("}") + 1]) or {}
            name = action.get("tool")
            result = match.execute(name, action)
            if result.get("tool"):
                match.tools[name] = match.tools.get(name, 0) + 1
            match.history.extend(
                [
                    {"role": "assistant", "content": completion},
                    {"role": "user", "content": json.dumps(result, ensure_ascii=False)},
                ]
            )
            log(directory / "reviewer.jsonl", turn | {"result": result})
        return {
            "prediction": prediction,
            "completion": completion,
            "termination": stop,
            "tool_counts": match.tools,
            "budget": LIMITS,
            "usage": used,
            "clocks": match.clocks,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=("qwen", "trained"))
    parser.add_argument("--game", required=True, type=Path)
    tasks = parser.add_mutually_exclusive_group(required=True)
    tasks.add_argument("--task-id", help="Open-set game ID")
    tasks.add_argument("--task-file", type=Path, help="Exact player-visible task description and checklist")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--base-model", default=BASE_MODEL)
    parser.add_argument("--adapter", default=TRAINED_MODEL)
    parser.add_argument("--device", default="auto")
    parser.add_argument("--seed", type=int, default=20261115)
    parser.add_argument("--player-url", help="Fixed player's vLLM base URL ending in /v1")
    parser.add_argument("--player-model", help="Fixed player's served model ID")
    args = parser.parse_args()
    if bool(args.player_url) != bool(args.player_model):
        parser.error("Supply --player-url and --player-model together.")
    entry = args.game / "index.html" if args.game.is_dir() else args.game
    entry = entry.resolve(strict=True)
    if args.output.exists():
        parser.error("Choose a new output path for this episode.")
    if args.task_file:
        description = args.task_file.read_text(encoding="utf-8")
    else:
        catalog = Path(__file__).resolve().parents[1] / "prompts/open-set.json"
        task = next((g for g in json.loads(catalog.read_text())["games"] if g["id"] == args.task_id), None)
        if not task:
            parser.error("Unknown open-set game ID.")
        description = (
            "任务与玩法说明：\n"
            + task["rounds"][0]["prompt"]
            + "\n参考作品："
            + task["title"]
            + "\n检查项：\n"
            + "\n".join(f"{k}：{v}" for k, v in CHECKS.items())
            + "\n主评分口径：与参考作品质量对比，overall 为 0–100。"
        )
    import torch

    from .local_model import Reviewer

    torch.manual_seed(args.seed)
    adapter = args.adapter if args.backend == "trained" else None
    model = Reviewer(args.base_model, adapter, args.device)
    player_name = args.player_model or args.base_model
    player = FixedPlayer(model, adapter, args.player_url, player_name)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(dir=args.output.parent, prefix="live-evidence-")).resolve()
    result = review(entry, description, work, model, player, args.seed)
    result.update(
        backend=args.backend,
        model=adapter or args.base_model,
        base_model=args.base_model,
        harness="live/" + player_name,
        player_model=player_name,
        player_backend="vllm" if args.player_url else "unadapted_base",
        seed=args.seed,
        task_id=args.task_id,
        task=description,
        trace_directory=work.name,
        status="completed" if result["prediction"] is not None else "invalid",
    )
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(json.dumps({"status": result["status"], "prediction": result["prediction"]}, ensure_ascii=False))
    if result["prediction"] is None:
        sys.exit(1)


if __name__ == "__main__":
    main()
