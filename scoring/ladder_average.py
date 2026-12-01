"""Average the human Overall Elo and three GRA primary Elo ratings for each generator."""
import argparse
import csv
from decimal import Decimal
from pathlib import Path

from .ladder_report import JUDGES, PROTOCOL_ID, write_csv

FIELDS = ["generator", "rank", "average_elo", "human_elo", *(f"{judge}_elo" for judge in JUDGES)]


def read_ratings(path, judge):
    ratings = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if judge == "human":
                value = row["human_elo"]
            else:
                if row["scope"] != "primary":
                    continue
                if row["judge"] != judge or row["protocol_id"] != PROTOCOL_ID:
                    raise ValueError(f"{path}: expected {judge} ratings for {PROTOCOL_ID}")
                if row["status"] not in {"final", "finished_with_invalid"}:
                    raise ValueError(f"{path}: the primary ladder is still running")
                value = row["elo"] if row["rank"] else ""
            name = row["generator"]
            if name in ratings:
                raise ValueError(f"{path}: duplicate generator {name!r}")
            ratings[name] = Decimal(value) if value else None
    return ratings


def average_ladder(report, human):
    columns = {"human": read_ratings(human, "human")}
    for judge in JUDGES:
        columns[judge] = read_ratings(report / f"leaderboard_{judge}.csv", judge)
    rows, omitted = [], []
    for name in sorted(set().union(*columns.values())):
        scores = {f"{judge}_elo": ratings.get(name) for judge, ratings in columns.items()}
        if None in scores.values():
            omitted.append(name)
            continue
        rows.append({"generator": name, "average_elo": sum(scores.values()) / 4, **scores})
    if not rows:
        raise ValueError("No generator has comparable Elo ratings on all four ladders")
    rows.sort(key=lambda row: -row["average_elo"])
    for place, row in enumerate(rows, start=1):
        if place == 1 or row["average_elo"] != rows[place - 2]["average_elo"]:
            rank = place
        row["rank"] = rank
    return rows, omitted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path, help="Directory of the three GRA leaderboard CSVs")
    parser.add_argument("--human", required=True, type=Path, help="Human Overall CSV with generator and human_elo")
    parser.add_argument("--output", required=True, type=Path, help="Destination Average leaderboard CSV")
    args = parser.parse_args()
    rows, omitted = average_ladder(args.report, args.human)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_csv(args.output.parent, args.output.name, FIELDS, rows)
    print(f"Ranked {len(rows)} generators in {args.output}")
    if omitted:
        print("Missing a four-way rating: " + ", ".join(omitted))


if __name__ == "__main__":
    main()
