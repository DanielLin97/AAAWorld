"""Evaluate game builds with one GRA and compare their generator with the published GameGen field."""
import argparse
from contextlib import redirect_stdout
from importlib.util import find_spec
import json
from pathlib import Path
import subprocess
import sys

from . import ladder_report, ladder_worker

REFERENCE = Path(__file__).parent / "reference" / "gamegen-gra-v1" / "task_scores.csv"
CATALOG = Path(__file__).resolve().parents[1] / "prompts" / "open-set.json"


def parser():
    p = argparse.ArgumentParser(
        description=__doc__,
        epilog="Example: python3 -m scoring.evaluate --judge gemini --manifest runs/my-generator/manifest.jsonl",
    )
    p.add_argument("--judge", required=True, choices=ladder_report.JUDGES,
                   help="gemini: Gemini 4 Neon API; qwen: base Qwen; trained: AAAWorld GRA adapter")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--manifest", type=Path, help="Build manifest JSONL; output is saved beside it")
    source.add_argument("--demo", action="store_true",
                        help="Reproduce the published primary ladder with Python alone; no files are written")
    p.add_argument("--report-only", action="store_true",
                   help="Refit from saved scores; uses neither a browser, a GPU nor an API key")
    p.add_argument("--workers", default=2, type=int, help="Parallel browser captures (default: 2)")
    p.add_argument("--chromium", type=Path, help="Chromium executable for capture (default: Playwright Chromium or AAAWORLD_CHROMIUM)")
    p.add_argument("--device", default="auto", help="Transformers device map for Qwen or AAAWorld GRA, e.g. cuda:0")
    return p


def read_builds(manifest):
    catalog = {g["id"]: g["tier"] for g in json.loads(CATALOG.read_text(encoding="utf-8"))["games"]}
    builds = []
    for line_no, line in enumerate(manifest.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            build = json.loads(line)
            tier = catalog.get(build["task_id"])
            if tier is None or tier != build["tier"]:
                raise ValueError("use a matching task_id and tier from prompts/open-set.json")
            if build["primary"] and (build["round"] != 1 or build["harness"] != "OpenCode"):
                raise ValueError("the primary ladder uses OpenCode round 1; put other builds on a secondary track")
            builds.append(build)
        except (ValueError, KeyError) as error:
            raise ValueError(f"{manifest}, line {line_no}: {error}") from error
    if not builds:
        raise ValueError(f"{manifest} contains no builds")
    return builds


def published_demo(judge):
    _, ratings, *_ = ladder_report.collect(None, None, REFERENCE, (judge,))
    rankings = [{k: row[k] for k in ("generator", "rank", "elo", "common_tasks", "opponents")}
                for row in ratings if row["scope"] == "primary"]
    return {"mode": "published_reference_demo", "judge": judge, "rankings": rankings}


def evaluate(args):
    if args.demo:
        return published_demo(args.judge)
    manifest = args.manifest
    builds = read_builds(manifest)
    root = manifest.parent
    scores = root / "scores"
    report = root / "comparison" / args.judge
    if not args.report_only:
        if args.workers < 1:
            raise ValueError("--workers must be at least 1")
        worker = ladder_worker.parser().parse_args([
            "--manifest", str(manifest), "--output", str(scores), "--judge", args.judge, "--device", args.device])
        if any(not (scores / args.judge / (b["instance_id"] + ".json")).is_file() for b in builds):
            if args.judge == "gemini":
                ladder_worker.api_key_for(ladder_worker.config_for(worker))
            elif find_spec("transformers") is None or find_spec("torch") is None:
                raise ValueError("Install the local reviewer: python3 -m pip install -r scoring/requirements-local.txt")
        if any(not (root / b["replay"]).is_file() for b in builds):
            if find_spec("playwright") is None or find_spec("PIL") is None:
                raise ValueError("Install capture tools: python3 -m pip install -r scoring/requirements.txt "
                                 "and python3 -m playwright install chromium")
            print("Capturing missing 30-second playthroughs…", file=sys.stderr, flush=True)
            command = [sys.executable, "-m", "scoring.ladder_capture", "--manifest", str(manifest),
                       "--workers", str(args.workers)]
            if args.chromium:
                command.extend(["--chromium", str(args.chromium)])
            subprocess.run(command, check=True, stdout=sys.stderr)
        print(f"Scoring with {args.judge} (reuses completed results)…", file=sys.stderr, flush=True)
        with redirect_stdout(sys.stderr):
            ladder_worker.run(worker)

    summary, ratings, coverage, tasks, pairs = ladder_report.collect(manifest, scores, REFERENCE, (args.judge,))
    tracks = {("primary" if b["primary"] else "secondary", b["round"], b["harness"],
               "R1" if b["primary"] else b["strategy"], b["generator"]) for b in builds}
    track_fields = [*ladder_report.SCOPE_FIELDS, "generator"]
    candidates = [{k: r[k] for k in (*track_fields, "rank", "elo", "common_tasks", "opponents")}
                  for r in ratings if tuple(r[k] for k in track_fields) in tracks]
    summary["candidates"] = candidates
    ladder_report.write_report(report, summary, ratings, coverage, tasks, pairs)
    return {"judge": args.judge, "status": summary["status"], "pending": summary["pending_judgments"],
            "invalid": summary["invalid_judgments"], "candidates": candidates,
            "leaderboard": str(report / f"leaderboard_{args.judge}.csv"), "summary": str(report / "summary.json")}


def main():
    args = parser().parse_args()
    try:
        result = evaluate(args)
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
