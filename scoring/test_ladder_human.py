import csv
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .ladder_human import REFERENCE, candidate_credits, compare, fit_elo, read_ratings, read_reference


@unittest.skipUnless(importlib.util.find_spec("numpy"), "Human Elo needs NumPy")
class HumanLadderTest(unittest.TestCase):
    def test_reference_reproduces_published_fit(self):
        tasks, pairs = read_reference()
        with (REFERENCE / "human_elo.csv").open() as stream:
            expected = {row["generator"]: float(row["human_elo"]) for row in csv.DictReader(stream)}
        self.assertEqual((len(tasks), sum(map(len, tasks.values())), len(pairs)), (135, 575, 37))
        actual = fit_elo(sorted(expected), pairs)
        for model in expected:
            self.assertEqual(round(actual[model], 8), expected[model])

    def test_win_credit_and_gate_failure(self):
        import numpy as np
        ref = {"T": {"Opponent": np.array([25, 50, 75])}, "U": {"Opponent": np.array([0])}}
        with TemporaryDirectory() as out:
            data = Path(out) / "ratings.csv"
            data.write_text("task_id,rater_id,ra,status\nT,P01,50,\nU,,0,failed_gate\n", encoding="utf-8")
            self.assertEqual(candidate_credits(read_ratings(data, ref), ref)["Opponent"], 0.5)
            with data.open("a") as stream:
                stream.write("T,P01,75,\n")
            with self.assertRaisesRegex(ValueError, "one rating per player"):
                read_ratings(data, ref)

    def test_all_wins_or_losses_have_no_finite_elo(self):
        with TemporaryDirectory() as out:
            data = Path(out) / "ratings.csv"
            for score in (0, 100):
                with self.subTest(score=score):
                    data.write_text(f"task_id,rater_id,ra\ngame-0016,P01,{score}\n", encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "no finite Elo"):
                        compare("New Generator", data)

    def test_candidate_only_example(self):
        demo = Path(__file__).parent / "examples/human_ratings.csv"
        rows = compare("Example Generator", demo)
        own = next(r for r in rows if r["generator"] == "Example Generator")
        self.assertEqual((len(rows), own["human_tasks"], own["opponents"], own["fit"]),
                         (12, 2, 8, "local_estimate"))
        self.assertAlmostEqual(sum(row["human_elo"] for row in rows) / len(rows), 1500)
        self.assertTrue(1 <= own["rank"] <= len(rows))


if __name__ == "__main__":
    unittest.main()
