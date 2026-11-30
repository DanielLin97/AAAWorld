"""Score replay evidence through a multimodal Chat Completions or Responses endpoint."""
from base64 import b64encode
import json
from mimetypes import guess_type
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def image_url(block):
    path = Path(block["path"])
    mime = guess_type(path.name)[0] or "image/png"
    return "data:" + mime + ";base64," + b64encode(path.read_bytes()).decode("ascii")


def review(messages, model, base_url, api_key, wire, reasoning, output_tokens):
    blocks = messages[-1]["content"]
    if wire == "responses":
        inputs = [({"type": "input_text", "text": b["text"]} if b["type"] == "text" else
                   {"type": "input_image", "image_url": image_url(b)}) for b in blocks]
        payload = {"model": model, "instructions": messages[0]["content"],
                   "input": [{"role": "user", "content": inputs}], "max_output_tokens": output_tokens}
        if reasoning:
            payload["reasoning"] = {"effort": reasoning}
        route = "responses"
    else:
        inputs = [({"type": "text", "text": b["text"]} if b["type"] == "text" else
                   {"type": "image_url", "image_url": {"url": image_url(b)}}) for b in blocks]
        openrouter = urlsplit(base_url).hostname == "openrouter.ai"
        payload = {"model": model, "messages": [messages[0], {"role": "user", "content": inputs}]}
        payload["max_tokens" if openrouter else "max_completion_tokens"] = output_tokens
        if reasoning:
            if openrouter:
                payload["reasoning"] = {"effort": reasoning}
            else:
                payload["reasoning_effort"] = reasoning
        route = "chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    request = Request(base_url.rstrip("/") + "/" + route, data=json.dumps(payload).encode(), headers=headers)
    with urlopen(request, timeout=600) as response:
        result = json.load(response)
    if wire == "responses":
        text = "".join(part["text"] for item in result.get("output", []) if item["type"] == "message"
                       for part in item["content"] if part["type"] == "output_text")
    else:
        text = result["choices"][0]["message"]["content"]
    return {"completion": text or "", "usage": result.get("usage"), "response_model": result.get("model")}
