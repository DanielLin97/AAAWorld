"""Score a shard of the GameGen ladder with a persistent GRA reviewer."""
import argparse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import IncompleteRead
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError

from . import frontier, replay
from .protocol import BASE_MODEL, TRAINED_MODEL, evidence, parse

PROTOCOL_ID = "gamegen-gra-v1"
CAPTURE_PROTOCOL = "gamegen-scripted-30s-v1"
GEMINI = "google/gemini-4-neon"
GEMINI_IDS = (GEMINI, "gemini-4-neon")


def shard_arg(text):
    try:
        index, count = map(int, text.split("/"))
    except ValueError:
        raise argparse.ArgumentTypeError("Use zero-based I/N, e.g. 0/4.")
    if not 0 <= index < count:
        raise argparse.ArgumentTypeError("Shard index must satisfy 0 <= I < N.")
    return index, count


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", type=Path, required=True, help="JSONL with instance_id and replay")
    p.add_argument("--output", type=Path, required=True, help="Parent directory of all three judges")
    p.add_argument("--judge", choices=["gemini", "qwen", "trained"], required=True)
    p.add_argument("--shard", type=shard_arg, default=(0, 1), metavar="I/N")
    p.add_argument("--base-model", default=BASE_MODEL, help="Local Qwen model directory or Hugging Face ID")
    p.add_argument("--adapter", default=TRAINED_MODEL, help="GRA adapter directory or Hugging Face ID")
    p.add_argument("--device", default="auto", help="Transformers device_map for a local worker")
    p.add_argument("--model", default=GEMINI, choices=GEMINI_IDS, help="Gemini 4 Neon provider ID")
    p.add_argument("--base-url", default=os.getenv("GRA_BASE_URL") or "https://openrouter.ai/api/v1")
    p.add_argument("--wait-for-replays", type=float, default=0, metavar="SECONDS",
                   help="Process ready evidence first and wait up to this idle time for the rest")
    return p


def config_for(args):
    if args.judge == "gemini":
        return {"backend": "frontier", "model": args.model, "harness": "h0", "terminal": False,
                "wire": "chat", "base_url": args.base_url.rstrip("/"), "reasoning": "high",
                "max_output_tokens": 16384, "temperature": "provider_default"}
    adapter = args.adapter if args.judge == "trained" else None
    return {"backend": args.judge, "model": adapter or args.base_model, "base_model": args.base_model,
            "adapter": adapter, "harness": "h2", "terminal": True, "do_sample": False,
            "initial_budget": replay.BUDGET, "terminal_max_output_tokens": 384}


def assignments(manifest, shard):
    index, count = shard
    seen = set()
    jobs = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        name = row["instance_id"]
        if not isinstance(name, str) or Path(name).name != name or name in {"", ".", ".."}:
            raise ValueError(f"instance_id must be a single filename component: {name!r}")
        if name in seen:
            raise ValueError(f"Duplicate instance_id: {name}")
        if len(seen) % count == index:
            jobs.append((name, manifest.parent / row["replay"], row["replay"]))
        seen.add(name)
    if not seen:
        raise ValueError("Empty ladder manifest")
    return jobs


def ready_jobs(jobs, timeout):
    pending = list(jobs)
    deadline = time.monotonic() + timeout
    while pending:
        waiting = []
        for item in pending:
            if item[1].is_file():
                yield item
            else:
                waiting.append(item)
        if not waiting:
            break
        if len(waiting) < len(pending):
            deadline = time.monotonic() + timeout
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FileNotFoundError(f"{len(waiting)} replay manifests pending; first: {waiting[0][1]}")
        time.sleep(min(5, remaining))
        pending = waiting


def retry_delay(error, attempt):
    header = error.headers.get("Retry-After") if isinstance(error, HTTPError) and error.headers else None
    if header:
        try:
            return max(0, float(header))
        except ValueError:
            try:
                return max(0, (parsedate_to_datetime(header) - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError):
                pass
    return 2 ** attempt


def gemini_review(messages, config, api_key):
    for attempt in range(1, 6):
        try:
            result = frontier.review(messages, config["model"], config["base_url"], api_key,
                                     config["wire"], config["reasoning"], config["max_output_tokens"])
            result.update(prediction=parse(result["completion"]), api_attempts=attempt)
            return result
        except (HTTPError, URLError, TimeoutError, ConnectionError, IncompleteRead) as error:
            if isinstance(error, HTTPError) and error.code not in {408, 429, 500, 502, 503, 504}:
                raise
            if attempt == 5:
                raise
            delay = retry_delay(error, attempt)
            print(f"Gemini request failed ({error}); retrying in {delay:g}s", file=sys.stderr, flush=True)
            time.sleep(delay)


def write_result(path, result):
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        json.dump(result, stream, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
    Path(stream.name).replace(path)


def api_key_for(config):
    key = os.getenv("GRA_API_KEY") or os.getenv("OPENROUTER_API_KEY")
    if config["backend"] == "frontier" and config["base_url"] == "https://openrouter.ai/api/v1" and not key:
        raise ValueError("Set OPENROUTER_API_KEY or GRA_API_KEY for Gemini.")
    return key


def run(args):
    config = config_for(args)
    directory = args.output / args.judge
    directory.mkdir(parents=True, exist_ok=True)
    jobs = []
    for name, path, ref in assignments(args.manifest, args.shard):
        destination = directory / (name + ".json")
        if destination.exists():
            previous = json.loads(destination.read_text(encoding="utf-8"))
            if (previous.get("protocol_id"), previous.get("config"), previous.get("replay"),
                previous.get("instance_id")) != (PROTOCOL_ID, config, ref, name):
                raise ValueError(f"Existing result uses a different configuration or replay: {destination}")
            if previous["status"] in {"completed", "invalid"}:
                continue
        jobs.append((name, path, ref))
    reviewer = None
    api_key = api_key_for(config) if jobs else None
    for name, path, ref in ready_jobs(jobs, args.wait_for_replays):
        recorded = json.loads(path.read_text(encoding="utf-8"))
        if recorded.get("capture_protocol") != CAPTURE_PROTOCOL or recorded.get("instance_id") != name:
            raise ValueError(f"{path}: expected {CAPTURE_PROTOCOL} replay for {name}")
        messages = evidence(path)
        if args.judge != "gemini" and reviewer is None:
            from .local_model import Reviewer
            reviewer = Reviewer(config["base_model"], config["adapter"], args.device)
        started = time.monotonic()
        if args.judge == "gemini":
            result = gemini_review(messages, config, api_key)
        else:
            work = directory / "traces" / name
            result = replay.review(messages, config["harness"], reviewer, work, config["terminal"])
            result.update(trace_directory=f"traces/{name}", device=args.device)
        result.update({key: config[key] for key in ("backend", "model", "harness", "terminal")})
        result.update(instance_id=name, replay=ref, judge=args.judge, protocol_id=PROTOCOL_ID, config=config,
                      capture_protocol=CAPTURE_PROTOCOL,
                      status="completed" if result["prediction"] is not None else "invalid",
                      elapsed_seconds=round(time.monotonic() - started, 3),
                      finished_at=datetime.now(timezone.utc).isoformat())
        write_result(directory / (name + ".json"), result)
        print(json.dumps({key: result[key] for key in ("judge", "instance_id", "status", "elapsed_seconds")}),
              flush=True)


def main():
    args = parser().parse_args()
    try:
        run(args)
    except (ValueError, OSError, IncompleteRead) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
