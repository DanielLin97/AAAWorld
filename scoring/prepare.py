"""Sample a gameplay video into a portable GRA evidence manifest."""
import argparse
from itertools import chain
import json
from pathlib import Path


def sample(video, output):
    import av

    # Use presentation timestamps, including for recordings with a variable frame rate.
    with av.open(str(video)) as source:
        stream = source.streams.video[0]
        final = max(float(p.pts * p.time_base) for p in source.demux(stream) if p.pts is not None)
    with av.open(str(video)) as source:
        stream = source.streams.video[0]
        frames = (f for f in source.decode(stream) if f.pts is not None)
        first = next(frames)
        start = float(first.pts * first.time_base)
        targets = [start + (final - start) * i / 15 for i in range(16)]
        selected = []
        previous = first

        def store(frame):
            name = f"frame-{len(selected):02d}.png"
            image = frame.to_image()
            image.thumbnail((640, 640))
            image.save(output / name)
            selected.append({"path": name, "seconds": round(float(frame.pts * frame.time_base) - start, 3)})

        for current in chain([first], frames):
            timestamp = float(current.pts * current.time_base)
            while len(selected) < 16 and targets[len(selected)] < timestamp - 1e-9:
                store(previous)
            previous = current
        while len(selected) < 16:
            store(previous)
    return selected


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--video", type=Path, required=True)
    task_source = p.add_mutually_exclusive_group(required=True)
    task_source.add_argument("--task-id", help="Use the reference title and original prompt from the open set")
    task_source.add_argument("--task-file", type=Path, help="UTF-8 task description and reference title")
    p.add_argument("--output", type=Path, required=True, help="New evidence directory")
    p.add_argument("--source", choices=["human", "scripted", "agent"], default="human")
    args = p.parse_args()
    if args.task_id:
        catalog = Path(__file__).resolve().parents[1] / "prompts" / "open-set.json"
        games = json.loads(catalog.read_text(encoding="utf-8"))["games"]
        game = next((g for g in games if g["id"] == args.task_id), None)
        if game is None:
            p.error(f"Unknown open-set task: {args.task_id}")
        task = game["title"] + "\n" + game["rounds"][0]["prompt"]
    else:
        task = args.task_file.read_text(encoding="utf-8").strip()
    if not task:
        p.error("Task description is empty")
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = {"task": task, "source": args.source, "frames": sample(args.video, args.output)}
    (args.output / "replay.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(args.output / "replay.json")


if __name__ == "__main__":
    main()
