import csv
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .ladder_average import average_ladder
from .ladder_report import JUDGES, PROTOCOL_ID


class AverageTests(unittest.TestCase):
    def test_complete_primary_ratings_and_full_precision_ties(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            human = root / "human.csv"
            human.write_text("generator,human_elo\nA,1500.004\nB,1500.004\nC,1500.003\n", encoding="utf-8")
            for judge in JUDGES:
                with (root / f"leaderboard_{judge}.csv").open("w", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(("scope", "protocol_id", "judge", "status", "generator", "rank", "elo"))
                    for model in "ABCD":
                        writer.writerow(("primary", PROTOCOL_ID, judge, "final", model, 1, "1500"))
                    writer.writerow(("secondary", PROTOCOL_ID, judge, "final", "C", 1, "1800"))
            rows, omitted = average_ladder(root, human)
        self.assertEqual(omitted, ["D"])
        self.assertEqual([(r["generator"], r["rank"]) for r in rows], [("A", 1), ("B", 1), ("C", 3)])
        self.assertEqual(rows[0]["average_elo"], Decimal("1500.001"))
        self.assertEqual(rows[2]["average_elo"], Decimal("1500.00075"))
