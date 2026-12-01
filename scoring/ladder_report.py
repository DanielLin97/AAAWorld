"""Report three GameGen rankings on the builds scored by all three reviewers."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from itertools import chain, combinations
import json
import math
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile

from .ladder_worker import GEMINI_IDS, PROTOCOL_ID
from .protocol import parse, parse_local

JUDGES = ("gemini", "qwen", "trained")
PRIOR_SD = 2.5
ELO_SCALE = 400 / math.log(10)
SCOPE_FIELDS = ["scope", "round", "harness", "strategy"]
RATING_FIELDS = ["protocol_id"] + SCOPE_FIELDS + ["status", "judge", "generator", "rank", "component", "component_rank",
                                "elo", "mean_overall", "common_tasks", "opponents"]
TASK_IDENTIFIERS = ["protocol_id", "run_status"] + SCOPE_FIELDS + ["build_strategy", "tier", "task_id", "generator", "instance_id", "common"]
COVERAGE_IDENTIFIERS = SCOPE_FIELDS + ["generator", "planned_builds", "planned_tasks", "common_builds", "common_tasks"]
PAIR_FIELDS = SCOPE_FIELDS + ["judge", "model_a", "model_b", "shared_tasks", "wins_a", "ties", "credit_a"]


def task_fields(judges):
    return TASK_IDENTIFIERS + [f"{judge}_{field}" for judge in judges for field in ("status", "overall")]


def coverage_fields(judges):
    return COVERAGE_IDENTIFIERS + [f"{judge}_{status}" for judge in judges for status in ("valid", "invalid", "pending")]


TASK_FIELDS = task_fields(JUDGES)
COVERAGE_FIELDS = coverage_fields(JUDGES)


def result_for(root, build, judge):
    path = root / judge / (build["instance_id"] + ".json")
    if not path.is_file():
        return "pending", None
    result = json.loads(path.read_text(encoding="utf-8"))
    for key, expected in (("protocol_id", PROTOCOL_ID), ("instance_id", build["instance_id"]),
                          ("replay", build["replay"]), ("judge", judge)):
        if result.get(key) != expected:
            raise ValueError(f"{path}: {key} does not match the manifest or ladder protocol")
    if judge == "gemini" and result.get("model") not in GEMINI_IDS:
        raise ValueError(f"{path}: the Gemini ladder requires Gemini 4 Neon")
    if result["status"] == "invalid":
        return "invalid", None
    if result["status"] != "completed":
        raise ValueError(f"{path}: unexpected worker status {result['status']!r}")
    score = result["prediction"]
    score = parse(json.dumps(score)) if judge == "gemini" else parse_local(score)
    if score is None:
        raise ValueError(f"{path}: completed result has no valid prediction")
    return "valid", score["overall"]


def components(models, edges):
    adjacent = {model: set() for model in models}
    for a, b in edges:
        adjacent[a].add(b)
        adjacent[b].add(a)
    unseen = set(models)
    groups = []
    while unseen:
        group = set()
        todo = [min(unseen)]
        while todo:
            model = todo.pop()
            if model not in group:
                group.add(model)
                todo.extend(adjacent[model] - group)
        groups.append(sorted(group))
        unseen -= group
    return groups


def elo_fit(models, credits):
    """Pair-balanced Bradley–Terry MAP with independent zero-mean normal priors."""
    strength = dict.fromkeys(models, 0.0)
    precision = 1 / PRIOR_SD ** 2
    degree = Counter(model for pair in credits for model in pair)
    # Upper bound on the Hessian spectral norm: lambda_max(L)/4 <= max_degree/2.
    step = 1 / (max(degree.values()) / 2 + precision)
    for _ in range(2000):
        gradient = {m: -precision * v for m, v in strength.items()}
        for (a, b), credit in credits.items():
            predicted = 1 / (1 + math.exp(strength[b] - strength[a]))
            residual = credit - predicted
            gradient[a] += residual
            gradient[b] -= residual
        if max(map(abs, gradient.values())) < 1e-10:
            break
        for model in models:
            strength[model] += step * gradient[model]
    else:
        raise RuntimeError("Bradley–Terry fit did not converge")
    center = mean(strength.values())
    return {m: round(1500 + ELO_SCALE * (v - center), 8) for m, v in strength.items()}


def rank_judge(judge, models, cells, scope, status):
    scores = {model: {task: result[judge] for task, result in cells[model].items()}
              for model in models}
    pairs, credits = [], {}
    for a, b in combinations(models, 2):
        shared = scores[a].keys() & scores[b].keys()
        if shared:
            wins = sum(scores[a][t] > scores[b][t] for t in shared)
            ties = sum(scores[a][t] == scores[b][t] for t in shared)
            credit = (wins + 0.5 * ties) / len(shared)
            pairs.append({**scope, "judge": judge, "model_a": a, "model_b": b, "shared_tasks": len(shared),
                          "wins_a": wins, "ties": ties, "credit_a": credit})
            credits[a, b] = credit
    groups = components(models, credits)
    ratings = []
    for index, group in enumerate(groups, start=1):
        edges = {pair: value for pair, value in credits.items() if pair[0] in group}
        elo = elo_fit(group, edges) if edges else {}
        for model in sorted(group, key=lambda m: (-elo.get(m, 0), m)):
            rank = 1 + sum(value > elo[model] for value in elo.values()) if edges else None
            ratings.append({**scope, "status": status, "judge": judge, "generator": model,
                            "rank": rank if len(groups) == 1 else None, "component": index,
                            "component_rank": rank, "elo": elo.get(model),
                            "mean_overall": mean(scores[model].values()) if scores[model] else None,
                            "common_tasks": len(scores[model]), "opponents": sum(model in pair for pair in edges)})
    return ratings, pairs, groups


def status_for(planned, common, pending):
    if planned == common:
        return "final"
    if pending:
        return "in_progress"
    return "finished_with_invalid"


def local_rows(manifest, root, judges=JUDGES):
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        build = json.loads(line)
        row = {k: build[k] for k in ("round", "harness", "tier", "task_id", "generator", "instance_id")}
        row.update(protocol_id=PROTOCOL_ID, scope="primary" if build["primary"] else "secondary",
                   build_strategy=build["strategy"], strategy="R1" if build["primary"] else build["strategy"])
        for judge in judges:
            row[f"{judge}_status"], row[f"{judge}_overall"] = result_for(root, build, judge)
        row["common"] = all(row[f"{judge}_status"] == "valid" for judge in judges)
        yield row


def reference_rows(path, judges=JUDGES):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if not set(TASK_FIELDS) <= set(reader.fieldnames or []):
            raise ValueError(f"{path}: expected a ladder task_scores.csv")
        for row in reader:
            if row["protocol_id"] != PROTOCOL_ID or row["run_status"] not in ("final", "finished_with_invalid"):
                raise ValueError(f"{path}: reference must use the same protocol and have finished scoring")
            common = all(row[f"{judge}_status"] == "valid" for judge in JUDGES)
            if row["common"] != str(common) or row["run_status"] == "final" and not common:
                raise ValueError(f"{path}: inconsistent common-support status")
            row["common"] = all(row[f"{judge}_status"] == "valid" for judge in judges)
            row["round"] = int(row["round"])
            for judge in JUDGES:
                status = row[f"{judge}_status"]
                if status == "invalid" and row[f"{judge}_overall"] == "":
                    row[f"{judge}_overall"] = None
                    continue
                if status != "valid":
                    raise ValueError(f"{path}: finished references require valid scores or recorded invalids")
                score = float(row[f"{judge}_overall"])
                if not 0 <= score <= 100:
                    raise ValueError(f"{path}: out-of-range reference score")
                row[f"{judge}_overall"] = score
            yield {key: row[key] for key in TASK_FIELDS}


def collect(manifest, root, reference=None, judges=JUDGES):
    scopes, seen, cells_seen = defaultdict(list), set(), set()
    rows = local_rows(manifest, root, judges) if manifest is not None else ()
    if reference:
        rows = chain(reference_rows(reference, judges), rows)
    for row in rows:
        key = tuple(row[k] for k in SCOPE_FIELDS)
        name = row["instance_id"]
        if name in seen:
            raise ValueError(f"Duplicate instance_id: {name}")
        seen.add(name)
        cell = (*key, row["task_id"], row["generator"])
        if cell in cells_seen:
            raise ValueError(f"Repeated generator on the same track and task: {cell}")
        cells_seen.add(cell)
        scopes[key].append(row)
    if not seen:
        raise ValueError("Empty ladder manifest")
    if len([key for key in scopes if key[0] == "primary"]) > 1:
        raise ValueError("Primary builds must use a single round and harness")
    ratings, coverage, tasks, pairs, summaries = [], [], [], [], []
    total_common = total_pending = 0
    for scope_key, builds in sorted(scopes.items()):
        scope = dict(zip(SCOPE_FIELDS, scope_key))
        models = sorted({row["generator"] for row in builds})
        cells = {m: {} for m in models}
        counts = defaultdict(Counter)
        planned_tasks = defaultdict(set)
        for detail in builds:
            model = detail["generator"]
            task = (detail["tier"], detail["task_id"])
            planned_tasks[model].add(task)
            counts[model]["planned_builds"] += 1
            for judge in judges:
                status = detail[f"{judge}_status"]
                counts[model][f"{judge}_{status}"] += 1
            if detail["common"]:
                cells[model][task] = {judge: detail[f"{judge}_overall"] for judge in judges}
                counts[model]["common_builds"] += 1
            tasks.append(detail)
        common = sum(c["common_builds"] for c in counts.values())
        pending = sum(c[f"{judge}_pending"] for c in counts.values() for judge in judges)
        status = status_for(len(builds), common, pending)
        for model in models:
            counts[model].update(planned_tasks=len(planned_tasks[model]), common_tasks=len(cells[model]))
            coverage.append({**scope, "generator": model,
                             **{field: counts[model][field] for field in coverage_fields(judges) if
                                field not in (*SCOPE_FIELDS, "generator")}})
        for judge in judges:
            table, pair_rows, groups = rank_judge(judge, models, cells, scope, status)
            ratings.extend(table)
            pairs.extend(pair_rows)
        summaries.append({**scope, "status": status, "planned_builds": len(builds), "common_builds": common,
                          "models": len(models), "components": groups})
        total_common += common
        total_pending += pending
    summary = {"protocol_id": PROTOCOL_ID, "generated_at": datetime.now(timezone.utc).isoformat(),
               "status": status_for(len(seen), total_common, total_pending), "planned_builds": len(seen),
               "common_builds": total_common, "pending_judgments": total_pending,
               "invalid_judgments": sum(row[f"{judge}_invalid"] for row in coverage for judge in judges),
               "reference_file": reference.name if reference else None,
               "judges": list(judges), "scopes": summaries,
               "method": {"support": ("Builds with valid predictions from all three judges." if judges == JUDGES
                                      else f"Builds with a valid prediction from {judges[0]}."),
                          "pair_credit": "Average win credit over shared tasks; ties count 0.5. Each observed pair has weight one.",
                          "model": "Bradley-Terry with zero-mean Gaussian log-strength prior.",
                          "log_strength_prior_sd": PRIOR_SD, "elo_center": 1500, "elo_scale": ELO_SCALE,
                          "disconnected": "Only component ranks are comparable; isolated models have no Elo."}}
    for row in ratings:
        row["protocol_id"] = PROTOCOL_ID
    for row in tasks:
        row["run_status"] = summary["status"]
    return summary, ratings, coverage, tasks, pairs


def write_csv(directory, name, fields, rows):
    with NamedTemporaryFile("w", encoding="utf-8", newline="", dir=directory, delete=False) as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    Path(stream.name).replace(directory / name)


def write_report(directory, summary, ratings, coverage, tasks, pairs):
    judges = summary["judges"]
    directory.mkdir(parents=True, exist_ok=True)
    for judge in judges:
        write_csv(directory, f"leaderboard_{judge}.csv", RATING_FIELDS, (r for r in ratings if r["judge"] == judge))
    write_csv(directory, "coverage.csv", coverage_fields(judges), coverage)
    fields = task_fields(judges)
    write_csv(directory, "task_scores.csv", fields, ({k: r[k] for k in fields} for r in tasks))
    write_csv(directory, "pair_means.csv", PAIR_FIELDS, pairs)
    with NamedTemporaryFile("w", encoding="utf-8", dir=directory, delete=False) as stream:
        json.dump(summary, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    Path(stream.name).replace(directory / "summary.json")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True, help="Worker result root")
    p.add_argument("--report", type=Path, required=True, help="Directory for rankings and coverage")
    p.add_argument("--reference", type=Path, help="Completed task_scores.csv to refit together with new builds")
    args = p.parse_args()
    summary, ratings, coverage, tasks, pairs = collect(args.manifest, args.output, args.reference)
    write_report(args.report, summary, ratings, coverage, tasks, pairs)
    print(json.dumps({k: summary[k] for k in ("status", "planned_builds", "common_builds", "pending_judgments", "invalid_judgments")}))


if __name__ == "__main__":
    main()
