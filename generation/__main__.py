import argparse
import fcntl
import json
import sys
from pathlib import Path

from .feedback import read
from .provider import write_json
from .runner import MODES, advance, start, tasks


def main():
    parser = argparse.ArgumentParser(description="Generate an offline Three.js game from an AAAWorld task.")
    cmds = parser.add_subparsers(dest="command", required=True)
    ls = cmds.add_parser("list", help="List open-set tasks")
    ls.add_argument("--tier", choices=("Easy", "Medium", "Hard", "Challenge"))
    run = cmds.add_parser("run", help="Start a new run")
    run.add_argument("--task", required=True)
    run.add_argument("--model", required=True)
    run.add_argument("--mode", choices=MODES, default="single")
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--from-run", type=Path, help="Branch from this run's first round")
    resume = cmds.add_parser("resume", help="Resume the next unfinished round")
    resume.add_argument("--out", type=Path, required=True)
    resume.add_argument("--feedback-file", type=Path, help="UTF-8 JSON feedback on the preceding round")
    args = parser.parse_args()
    if args.command == "list":
        for task in tasks().values():
            if not args.tier or args.tier == task["tier"]:
                print(f"{task['id']}\t{task['tier']}\t{task['title']}")
        return 0
    out = args.out.resolve()
    if args.command == "run":
        out.mkdir(parents=True, exist_ok=True)
    state = None
    with (out / ".run.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another process is generating this run.") from None
        if args.command == "run":
            state = start(out, args.task, args.model, args.mode, args.from_run)
            feedback = None
        else:
            state = read(out / "run.json")
            feedback = read(args.feedback_file) if args.feedback_file else None
            if state["status"] == "completed":
                if feedback is not None:
                    raise ValueError("This run has already completed.")
                print(json.dumps({"status": "completed", "run": str(out)}, ensure_ascii=False))
                return 0
        try:
            advance(out, state, feedback)
        except Exception as exc:
            if state["status"] == "running":
                state.update(status="failed", error=str(exc))
                write_json(out / "run.json", state)
            raise
    print(json.dumps({"status": state["status"], "run": str(out), "next_round": state["next_round"]}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
