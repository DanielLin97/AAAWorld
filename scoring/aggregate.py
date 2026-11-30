"""Combine valid GRA replay predictions into equal-weight game-version scores."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import mean

from .protocol import parse, parse_local


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True, help="JSONL: instance_id, result")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    groups = defaultdict(list)
    condition = None
    seen = set()
    for line in args.manifest.read_text().splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        path = (args.manifest.parent / record["result"]).resolve(strict=True)
        if path in seen:
            parser.error(f"Repeated result: {path}")
        seen.add(path)
        run = json.loads(path.read_text())
        key = (run["backend"], run["model"], run["harness"], run.get("terminal", False))
        if condition and condition != key:
            parser.error("Aggregate one model and harness condition at a time")
        condition = key
        instance = groups[record["instance_id"]]
        score = run.get("prediction")
        parser_for_model = parse if run["backend"] == "frontier" else parse_local
        valid = run["status"] == "completed" and parser_for_model(json.dumps(score)) is not None
        instance.append(score["overall"] if valid else None)
    if not groups:
        parser.error("Manifest contains no results")
    instances = []
    for instance_id, scores in groups.items():
        valid = [s for s in scores if s is not None]
        instances.append({"instance_id": instance_id, "replays": len(scores), "valid": len(valid),
                          "overall": mean(valid) if valid else None})
    valid = [i["overall"] for i in instances if i["overall"] is not None]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"instances": instances, "valid_instances": len(valid),
        "total_instances": len(instances), "mean_overall": mean(valid) if valid else None},
        ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
