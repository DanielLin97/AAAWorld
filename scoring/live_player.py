"""Fixed low-level player and the archived action-block grammar."""

import json
import os
from urllib.request import Request, urlopen

from .frontier import image_url

PLAYER_SYSTEM = '根据已经看到的游戏画面、记忆与当前输入状态，输出接下来500毫秒的 action_block JSON。坐标为录制游戏画面归一化坐标，时间为块内毫秒。只输出操作，不添加评分或解释。格式必须是对象：{"type":"action_block","duration_ms":500,"events":[],"coordinate_space":"recorded_game_surface_normalized"}。events每项包含at_ms（0到500且按时间排序）、type和data。type可为key.down/key.up（data.code为KeyW、Space、ArrowLeft等真实键码），pointer.move/pointer.down/pointer.up/pointer.click（data.x/y为0到1、button为0/1/2），pointer.relative（data.dx/dy为像素位移），wheel（data.deltaX/deltaY）。根据游戏画面和操作说明选择动作，空events表示等待。'


def parse_json(text):
    if isinstance(text, dict):
        return text
    text = str(text).strip()
    if text.startswith("```") and text.endswith("```") and "\n" in text:
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    try:
        result = json.loads(text)
    except ValueError:
        return None
    return result if isinstance(result, dict) else None


def action_block(value):
    value = parse_json(value)
    if not value or value.get("type") != "action_block" or not isinstance(value.get("events"), list):
        return None
    duration = value.get("duration_ms")
    if not isinstance(duration, (float, int)) or not 0 < duration <= 500:
        return None
    previous = 0.0
    for event in value["events"]:
        if not isinstance(event, dict):
            return None
        at, data, kind = event.get("at_ms"), event.get("data", {}), event.get("type")
        if not isinstance(at, (float, int)) or not previous <= at <= duration or not isinstance(data, dict):
            return None
        previous = at
        if kind in ("key.down", "key.up"):
            if not isinstance(data.get("code") or data.get("key"), str):
                return None
        elif kind in ("pointer.down", "pointer.up", "pointer.move", "pointer.click"):
            if not all(isinstance(data.get(k), (int, float)) and 0 <= data[k] <= 1 for k in ("x", "y")):
                return None
        elif kind == "pointer.relative":
            if not all(isinstance(data.get(k), (int, float)) for k in ("dx", "dy")):
                return None
        elif kind == "wheel":
            if not any(isinstance(data.get(k), (int, float)) for k in ("deltaX", "deltaY", "dx", "dy")):
                return None
        else:
            return None
    return value


class FixedPlayer:
    def __init__(self, reviewer, adapter, player_url, player_model):
        self.reviewer = reviewer
        self.adapter = adapter
        self.url = player_url
        self.name = player_model

    def respond(self, prompt):
        if self.url:
            blocks = prompt[-1]["content"]
            wire = [
                {"type": "image_url", "image_url": {"url": image_url(block)}}
                if block["type"] == "image"
                else block
                for block in blocks
            ]
            payload = {
                "model": self.name,
                "messages": [prompt[0], {"role": "user", "content": wire}],
                "temperature": 0,
                "top_p": 1,
                "top_k": -1,
                "max_tokens": 512,
                "chat_template_kwargs": {"enable_thinking": False},
                "mm_processor_kwargs": {"size": {"shortest_edge": 65536, "longest_edge": 262144}},
            }
            headers = {"Content-Type": "application/json"}
            if key := os.environ.get("AAAWORLD_PLAYER_KEY"):
                headers["Authorization"] = "Bearer " + key
            req = Request(self.url.rstrip("/") + "/chat/completions", json.dumps(payload).encode(), headers)
            with urlopen(req, timeout=300) as response:
                raw = json.load(response)
            return raw["choices"][0]["message"]["content"] or "", raw["usage"]["completion_tokens"]

        # The actor stays at the same base weights when comparing the two reviewers.
        from contextlib import nullcontext

        features, _ = self.reviewer.encode(prompt)
        with self.reviewer.model.disable_adapter() if self.adapter else nullcontext():
            return self.reviewer.generate(features, 512)
