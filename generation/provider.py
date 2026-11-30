"""OpenAI-compatible chat completions for the release harness."""
import base64
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def endpoint():
    return os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")


def complete(model, system, content):
    payload = {"model": model, "messages": [{"role": "system", "content": system},
                                          {"role": "user", "content": content}]}
    if os.environ.get("AAAWORLD_MAX_COMPLETION_TOKENS"):
        payload["max_completion_tokens"] = int(os.environ["AAAWORLD_MAX_COMPLETION_TOKENS"])
    headers = {"Content-Type": "application/json"}
    key = os.environ.get("OPENAI_API_KEY")
    if key:
        headers["Authorization"] = "Bearer " + key
    request = Request(endpoint() + "/chat/completions", json.dumps(payload).encode(), headers)
    try:
        with urlopen(request, timeout=900) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Model API returned HTTP {exc.code}: {exc.reason}") from exc
    choice = result["choices"][0]
    if choice.get("finish_reason") == "length":
        raise ValueError("Model output reached the token limit. Increase the output budget and resume.")
    body = choice["message"]["content"]
    if not isinstance(body, str) or not body.strip():
        raise ValueError("The model returned no text.")
    record = {"model": result.get("model", model), "id": result.get("id"), "usage": result.get("usage")}
    return body.strip(), record


def unbox(text):
    match = re.fullmatch(r"`{3}(?:html|json)?\s*\n(.*?)\n?`{3}", text.strip(), re.I | re.S)
    return match[1].strip() if match else text.strip()


def with_images(text, images):
    parts = [{"type": "text", "text": text}]
    for path in images:
        encoded = base64.b64encode(Path(path).read_bytes()).decode()
        parts.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + encoded}})
    return parts


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)
