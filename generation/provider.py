"""OpenAI-compatible chat completions for the release harness."""
import base64
import json
import os
import re
from time import time_ns
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def endpoint():
    return os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")


class ProviderResponseError(RuntimeError):
    def __init__(self, message, raw="", retry=None):
        super().__init__(message)
        self.raw, self.retry = raw, retry


def complete(model, system, content, *, json_mode=False, follow_up=()):
    messages = [{"role": "system", "content": system}, {"role": "user", "content": content}, *follow_up]
    payload = {"model": model, "messages": messages}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if os.environ.get("AAAWORLD_MAX_COMPLETION_TOKENS"):
        payload["max_completion_tokens"] = int(os.environ["AAAWORLD_MAX_COMPLETION_TOKENS"])
    headers = {"Content-Type": "application/json"}
    key = os.environ.get("OPENAI_API_KEY")
    if key:
        headers["Authorization"] = "Bearer " + key
    request = Request(endpoint() + "/chat/completions", json.dumps(payload).encode(), headers)
    try:
        with urlopen(request, timeout=900) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        raw = exc.read(32768).decode("utf-8", errors="replace")
        unsupported = (json_mode and exc.code in (400, 404, 422) and
                       re.search(r"response.format|json mode|structured output", raw, re.I))
        raise ProviderResponseError(f"Model API returned HTTP {exc.code}: {exc.reason}", raw,
                                    "without_format" if unsupported else None) from exc
    try:
        result = json.loads(raw)
    except ValueError as exc:
        raise ProviderResponseError("Provider returned an invalid JSON response envelope.",
                                    raw[:32768], "repeat") from exc
    choices = result.get("choices") if isinstance(result, dict) else None
    if not (isinstance(choices, list) and choices and isinstance(choices[0], dict)
            and isinstance(choices[0].get("message"), dict)):
        err = result.get("error") if isinstance(result, dict) else None
        detail = err.get("code") if isinstance(err, dict) else None
        raise ProviderResponseError(f"Provider returned no completion choices (code {detail}).",
                                    json.dumps(err, ensure_ascii=False)[:32768] if err else "")
    choice = choices[0]
    record = {"model": result.get("model", model), "id": result.get("id"), "usage": result.get("usage")}
    body = choice.get("message", {}).get("content")
    if choice.get("finish_reason") == "length":
        raise ProviderResponseError("Model output reached the token limit. Increase the output budget and resume.",
                                    body if isinstance(body, str) else "")
    if not isinstance(body, str) or not body.strip():
        raise ProviderResponseError("Provider returned an empty completion.", retry="repeat")
    return body.strip(), record


def validated_json(text, validate):
    """Find one complete valid JSON document in a model's reply, including a fenced reply."""
    opening = re.search(r"<!doctype\s+html\b|<html\b", text, re.I)
    first_json = re.search(r"[{\[]", text)
    if opening and (not first_json or opening.start() < first_json.start()):
        raise ValueError("the reply is an HTML game, not the requested JSON")
    decoder = json.JSONDecoder()
    pos = 0
    values = []
    reason = "no JSON object or array found"
    while candidate := re.search(r"[{\[]", text[pos:]):
        start = pos + candidate.start()
        try:
            data, pos = decoder.raw_decode(text, start)
        except ValueError:
            pos = start + 1
            continue
        try:
            values.append(validate(data))
        except ValueError as exc:
            reason = str(exc)
    if len(values) != 1:
        raise ValueError("multiple valid JSON answers" if values else reason)
    return values[0]


def record_failure(directory, stage, layer, raw, error, call):
    # Persist only the failure text and response metadata; omit request headers and images.
    artifact = directory / f"{stage}-failure-{time_ns()}.json"
    for name in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "CODEX_API_KEY"):
        if secret := os.getenv(name):
            raw = raw.replace(secret, "[redacted]")
    raw = re.sub(r"(?i)Bearer\s+[A-Za-z0-9_.~+/=-]+|\bsk-(?:or-)?[A-Za-z0-9_-]{12,}", "[redacted]", raw)
    write_json(artifact, {"stage": stage, "layer": layer, "error": error, "response": raw, "call": call})
    return artifact.name


def structured_call(model, system, content, directory, stage, validate):
    json_mode, follow_up = True, []
    for attempt in range(2):
        try:
            raw, call = complete(model, system, content, json_mode=json_mode, follow_up=follow_up)
        except ProviderResponseError as exc:
            artifact = record_failure(directory, stage, "provider", exc.raw, str(exc), {"model": model})
            if attempt or not exc.retry:
                raise RuntimeError(f"{stage}: {exc} See {artifact}.") from exc
            if exc.retry == "without_format":
                json_mode = False
            continue
        try:
            return validated_json(raw, validate), call
        except ValueError as exc:
            artifact = record_failure(directory, stage, "model", raw, str(exc), call)
            if attempt:
                raise ValueError(f"{stage}: invalid model JSON ({exc}). See {artifact}.") from exc
            follow_up = [{"role": "assistant", "content": raw[:1500]}, {"role": "user", "content":
                f"Your response failed JSON validation ({exc}). Return exactly the requested JSON object. "
                "Keep your intended actions or assessment and use the same evidence. No HTML or prose."}]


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
