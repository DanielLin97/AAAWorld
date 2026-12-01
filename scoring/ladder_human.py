"""Estimate a first-round OpenCode generator's human Overall Elo from screened playtest ratings."""
import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
from statistics import mean

from .ladder_report import write_csv

REFERENCE = Path(__file__).parent / "reference" / "gamegen-gra-v1"
DRAWS = 16384
SEED = 20261126
FIELDS = ["generator", "rank", "human_elo", "human_tasks", "opponents", "fit"]


def read_reference():
    import numpy as np

    tasks = defaultdict(dict)
    with (REFERENCE / "human_ra_reference.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            tasks[row["task_id"]][row["generator"]] = np.fromstring(row["ra_quantiles"], sep=" ")
    with (REFERENCE / "human_pair_means.csv").open(encoding="utf-8", newline="") as f:
        pairs = {(r["model_a"], r["model_b"]): float(r["win_credit_a"]) for r in csv.DictReader(f)}
    return tasks, pairs


def read_ratings(path, reference):
    ratings = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not {"task_id", "rater_id", "ra"}.issubset(reader.fieldnames or []):
            raise ValueError("The ratings CSV needs task_id, rater_id, ra columns. See scoring/human.md.")
        for row in reader:
            task, rater = row["task_id"].strip(), row["rater_id"].strip()
            if task not in reference:
                raise ValueError(f"Line {reader.line_num}: unknown task {task!r}. Use its ID from prompts/open-set.json.")
            status = (row.get("status") or "rated").strip()
            if status == "failed_gate":
                if task in ratings or rater or row["ra"].strip() != "0":
                    raise ValueError(f"{task}: record a failed gate once with an empty rater_id and ra=0.")
                ratings[task] = None
                continue
            if status != "rated" or not rater:
                raise ValueError(f"Line {reader.line_num}: use a rater_id for each rated build or set status=failed_gate.")
            value = float(row["ra"])
            if not 0 <= value <= 100 or value % 5:
                raise ValueError(f"Line {reader.line_num}: RA must be 0 to 100 in steps of 5.")
            build = ratings.setdefault(task, {})
            if build is None or rater in build:
                raise ValueError(f"{task}: supply one rating per player, or one failed-gate row.")
            build[rater] = value
    if not ratings:
        raise ValueError("Enter at least one task with human RA ratings or a recorded gate failure.")
    return ratings


def candidate_credits(ratings, reference):
    """Integrate candidate bootstrap RA against independent reference quantiles."""
    import numpy as np

    people = sorted({rater for build in ratings.values() if build for rater in build})
    index = {rater: i for i, rater in enumerate(people)}
    builds, draws = {}, {}
    for task, build in ratings.items():
        if not build or len(set(build.values())) == 1:
            draws[task] = np.array([next(iter(build.values())) if build else 0.0])
        else:
            builds[task] = ([index[r] for r in build], np.array(list(build.values())))
            draws[task] = np.empty(DRAWS)
    rng = np.random.default_rng(SEED + 1)
    for start in range(0, DRAWS if builds else 0, 512):
        weights = rng.exponential(size=(512, len(people)))
        for task, (indices, scores) in builds.items():
            w = weights[:, indices]
            draws[task][start:start + len(w)] = (w @ scores) / w.sum(axis=1)
    credits = defaultdict(list)
    for task, values in draws.items():
        values.sort()
        for model, quantiles in reference[task].items():
            lower = np.searchsorted(values, quantiles - 1e-10)
            upper = np.searchsorted(values, quantiles + 1e-10, side="right")
            credits[model].append(1 - (lower + upper).mean() / (2 * len(values)))
    return {model: mean(points) for model, points in credits.items()}


def fit_elo(models, pairs):
    """Unpenalized, equal-pair Bradley–Terry fit, centered at 1500."""
    import numpy as np

    design = np.zeros((len(pairs), len(models)))
    for i, (a, b) in enumerate(pairs):
        design[i, models.index(a)] = 1
        design[i, models.index(b)] = -1
    x = design[:, :-1]
    strengths = np.zeros(x.shape[1])
    observed = np.array(list(pairs.values()))
    for _ in range(100):
        p = 1 / (1 + np.exp(-(x @ strengths)))
        info = x.T @ ((p * (1 - p))[:, None] * x)
        step = np.linalg.solve(info, x.T @ (observed - p))
        strengths += step / max(1, abs(step).max() / 2)
        if abs(step).max() < 1e-9:
            strengths = np.append(strengths, 0.0)
            elo = 1500 + (400 / math.log(10)) * (strengths - strengths.mean())
            return dict(zip(models, elo))
    raise ValueError("The human Elo fit did not converge. Inspect the candidate's shared tasks and ratings.")


def compare(generator, ratings_path):
    reference, pairs = read_reference()
    tasks = Counter(model for builds in reference.values() for model in builds)
    if not generator.strip() or generator in tasks:
        raise ValueError("Give the candidate a distinct generator name that also matches its GRA manifest.")
    ratings = read_ratings(ratings_path, reference)
    credits = candidate_credits(ratings, reference)
    if min(credits.values()) == 1 or max(credits.values()) == 0:
        raise ValueError("All observed comparisons are wins or all are losses. The human fit has no finite Elo. "
                         "Collect more shared tasks or playtests and rerun.")
    pairs.update({(generator, opponent): credit for opponent, credit in credits.items()})
    tasks[generator] = len(ratings)
    elos = fit_elo(sorted(tasks), pairs)
    rows = []
    for model in sorted(elos, key=lambda name: -elos[name]):
        score = round(float(elos[model]), 8)
        rank = 1 + sum(round(float(v), 8) > score for v in elos.values())
        rows.append({"generator": model, "rank": rank, "human_elo": score, "human_tasks": tasks[model],
                     "opponents": sum(model in pair for pair in pairs), "fit": "local_estimate"})
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--generator", required=True, help="Candidate name used in its GRA manifest")
    p.add_argument("--ratings", required=True, type=Path, help="CSV of task_id,rater_id,ra from candidate playtests")
    p.add_argument("--output", required=True, type=Path, help="Write the expanded human Elo ladder here (CSV)")
    args = p.parse_args()
    try:
        rows = compare(args.generator, args.ratings)
    except ModuleNotFoundError as e:
        if e.name != "numpy":
            raise
        p.error("Install NumPy with python3 -m pip install numpy, then rerun.")
    except (ValueError, OSError) as e:
        p.error(str(e))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_csv(args.output.parent, args.output.name, FIELDS, rows)
    result = next(row for row in rows if row["generator"] == args.generator)
    print(json.dumps({**result, "output": str(args.output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
