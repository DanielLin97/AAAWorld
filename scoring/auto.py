"""Evaluate a playable HTML entry with the Auto browser protocol."""
import argparse
import os
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", required=True, type=Path)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model", default=os.getenv("AAAWORLD_AUTO_MODEL"), help="Codex reviewer model, defaults to the CLI's default model")
    args = parser.parse_args()
    entry = args.game / "index.html" if args.game.is_dir() else args.game
    command = ["node", str(Path(__file__).parent / "auto_engine" / "run.mjs"),
               str(entry.resolve(strict=True)), args.task_id, str(args.output.resolve())]
    if args.model:
        command.append(args.model)
    subprocess.run(command, check=True)


if __name__ == "__main__":
    main()
