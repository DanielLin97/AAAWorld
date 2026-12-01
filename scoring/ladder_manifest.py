"""Make a first-round GameGen manifest from builds/<task-id>/index.html."""
import argparse
import json
import os
from pathlib import Path
import re
import tempfile


CATALOG = Path(__file__).resolve().parents[1] / "prompts" / "open-set.json"


def make_manifest(builds, output, generator, harness, strategy):
    tasks = {row["id"]: row["tier"] for row in json.loads(CATALOG.read_text())["games"]}
    directories = sorted(path for path in builds.glob("game-*") if path.is_dir())
    if not directories:
        raise ValueError(f"No game directories found in {builds}. Use {builds}/game-0034/index.html, for example.")
    prefix = "-".join(re.sub(r"[^\w.-]+", "-", s.strip()).strip("-") for s in (generator, harness, strategy))
    rows = []
    for directory in directories:
        task = directory.name
        if task not in tasks:
            raise ValueError(f"{task} is not in prompts/open-set.json. Use the published task ID.")
        entry = directory / "index.html"
        if not entry.is_file():
            raise ValueError(f"Missing {entry}. Put the playable HTML entry and its assets in {directory}.")
        build = f"{prefix}-r1-{task}"
        rows.append({
            "instance_id": build, "task_id": task, "tier": tasks[task], "generator": generator,
            "round": 1, "harness": harness, "strategy": strategy, "primary": harness == "OpenCode",
            "local_entry": os.path.relpath(entry, output.parent), "replay": f"replays/{build}/replay.json",
        })
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builds", type=Path, required=True, help="Directory containing one game-XXXX folder per task")
    parser.add_argument("--generator", required=True, help="Generator name as it should appear in the rankings")
    parser.add_argument("--harness", required=True, help="Actual generation harness; OpenCode enters the primary first-round track")
    parser.add_argument("--strategy", default="Single-shot", help="First-round generation strategy (default: Single-shot)")
    parser.add_argument("--output", required=True, type=Path, help="Destination manifest.jsonl in the run directory")
    args = parser.parse_args()
    try:
        rows = make_manifest(args.builds, args.output, args.generator, args.harness, args.strategy)
    except ValueError as error:
        parser.error(str(error))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=args.output.parent, delete=False) as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    Path(stream.name).replace(args.output)
    print(f"Wrote {len(rows)} first-round {args.harness} builds to {args.output}")


if __name__ == "__main__":
    main()
