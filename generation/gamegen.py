"""Prepare the public dataset and asset skill for the original Game-Gen agent scheduler."""
import argparse
import io
import json
import shutil
import tempfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

from .provider import write_json
from .runner import ROOT, tasks

CARDINAL_URL = "https://www.cardinal-agi.com/api/aigc/v1/skill/releases/latest/download?target=codex"
SKILL_FILES = ("SKILL.md", "runtime.json", "skill-version.json", "scripts/cardinal_aigc.py",
               "agents/openai.yaml", "references/api-contract.md")


def install_skill(dest, local_dir):
    if local_dir:
        for name in SKILL_FILES:
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local_dir / name, target)
    else:
        with urlopen(CARDINAL_URL, timeout=30) as response:
            package = response.read()
        with ZipFile(io.BytesIO(package)) as z:
            for name in SKILL_FILES:
                target = dest / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(".agents/skills/cardinal-aigc/" + name))
    return json.loads((dest / "skill-version.json").read_text(encoding="utf-8"))["version"]


def prepare(out, args):
    (out / "tasks").mkdir()
    template = out / "template"
    template.mkdir()
    shutil.copyfile(ROOT / "generation/vendor/three.min.js", template / "three.min.js")
    shutil.copyfile(ROOT / "generation/vendor/THREE-LICENSE.txt", template / "THREE-LICENSE.txt")
    skill_version = None
    if args.download_cardinal or args.cardinal_skill:
        skill_version = install_skill(template / ".agents/skills/cardinal-aigc", args.cardinal_skill)
    collection = []
    for game in tasks().values():
        if args.task and game["id"] not in args.task:
            continue
        entry = {"id": game["id"], "title": game["title"], "metadata": {"tier": game["tier"]},
                 "rounds": game["rounds"][:1] if args.mode == "single" else game["rounds"]}
        collection.append(entry)
    write_json(out / "tasks/open-set.json", {"dataset": "AAAWorld Open Set", "count": len(collection),
                                            "games": collection})
    config = {"version": 1, "name": f"AAAWorld {args.mode} ({args.harness})",
              "dataset": {"dir": "./tasks"}, "models": [{"id": "candidate", "model": args.model}],
              "runtime": {"harness": args.harness, "workspaceTemplate": "./template", "stageMode": "all",
                          "globalConcurrency": 1, "outputDir": "./runs", "dataDir": "./state"}}
    if args.harness == "codex":
        shutil.copy2(ROOT / "generation/gamegen-codex", out / "gamegen-codex")
        config["codex"] = {"binary": "./gamegen-codex", "config": {}}
    if skill_version:
        config["systemPrompt"] = (
            "The Cardinal asset skill is installed in .agents/skills/cardinal-aigc/SKILL.md. "
            "When a round calls for Cardinal assets, read the skill, use its helper and save the resulting assets locally."
        )
    write_json(out / "benchmark.json", config)
    return len(collection), skill_version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", required=True, help="Configured provider/model identifier")
    parser.add_argument("--harness", choices=("opencode", "codex"), default="opencode")
    parser.add_argument("--mode", choices=("single", "fixed"), default="fixed")
    parser.add_argument("--task", choices=tasks(), action="append", help="Repeat to select a subset (default: all)")
    skill = parser.add_mutually_exclusive_group()
    skill.add_argument("--download-cardinal", action="store_true", help="Install Cardinal's official release")
    skill.add_argument("--cardinal-skill", type=Path, help="Install a previously downloaded version of the skill")
    args = parser.parse_args()
    provider, sep, model = args.model.partition("/")
    if not (provider and sep and model):
        parser.error("--model requires provider/model")
    out = args.out.resolve()
    if out.exists():
        parser.error("--out requires a new directory")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as scratch:
        package = Path(scratch) / "batch"
        package.mkdir()
        count, version = prepare(package, args)
        package.rename(out)
    print(json.dumps({"config": str(out / "benchmark.json"), "tasks": count,
                      "harness": args.harness, "cardinal_skill": version}))


if __name__ == "__main__":
    main()
