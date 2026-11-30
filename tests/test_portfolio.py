import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SKILL = Path(__file__).resolve().parents[1] / "skills/a-share-macro-sector"


class PortfolioTest(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((SKILL / "assets/tool-examples/portfolio.json").read_text())

    def run_portfolio(self, valid=True):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "portfolio.json"
            path.write_text(json.dumps(self.data), encoding="utf-8")
            run = subprocess.run([sys.executable, str(SKILL / "scripts/research_tools.py"),
                                  "portfolio", str(path)], text=True, capture_output=True)
        if valid:
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout)
        self.assertEqual(run.returncode, 2)
        self.assertNotIn("Traceback", run.stderr)
        self.assertFalse(run.stdout)

    def test_pairwise_similarity_security_weight_and_thesis_weight(self):
        out = self.run_portfolio()
        self.assertEqual(out["pairs"][0]["known_security_overlap_lower_bound_pct"], 10)
        self.assertEqual(out["pairs"][0]["security_ids"], ["x"])
        self.assertEqual({s["id"]: s["known_account_weight_pct"] for s in out["securities"]},
                         {"x": 13, "y": 5, "z": 9, "r": 12.5, "s": 3})
        self.assertEqual(out["account_bucket_pct"]["direct"], 27)
        self.assertEqual(out["unresolved_direction_pct"], 26.5)
        self.assertEqual(sum(out["account_bucket_pct"].values()), 100)
        self.assertEqual(out["account_cash_pct"], 20)
        self.assertEqual(out["known_fund_cash_pct"], 11)
        self.assertEqual(out["account_bucket_pct"]["cash"], 31)

    def test_unavailable_and_asynchronous_snapshots_keep_whole_weight(self):
        second = self.data["funds"][1]
        original = second["report"]
        for changes, status in ((None, "no_report"),
                                ({"holdings_on": "2024-12-31"}, "different_holdings_date"),
                                ({"published_on": "2025-05-06"}, "publication_time_unknown"),
                                ({"published_on": "2025-05-06",
                                  "published_at": "2025-05-06T15:01:00+08:00"}, "not_yet_public")):
            with self.subTest(status=status):
                second["report"] = None if changes is None else {**original, **changes}
                out = self.run_portfolio()
                self.assertEqual(out["funds"][1]["status"], status)
                self.assertEqual(out["account_bucket_pct"]["direct"], 15)
                self.assertEqual(out["account_bucket_pct"]["unavailable_funds"], 30)
                self.assertEqual(out["unresolved_direction_pct"], 47.5)
                self.assertIsNone(out["pairs"][0]["known_security_overlap_lower_bound_pct"])
                self.assertNotIn("z", {s["id"] for s in out["securities"]})
                if status in ("not_yet_public", "publication_time_unknown"):
                    self.assertNotIn(original["source"], str(out))

    def test_three_funds_aliases_and_conflicting_business_classification(self):
        first, second = self.data["funds"]
        third = copy.deepcopy(second)
        third.update(fund="示例ETF丙", weight_pct=10)
        third["report"]["positions"] = [third["report"]["positions"][0]]
        self.data["funds"].append(third)
        self.data["cash_pct"] = 10
        for f, key in zip((first, second, third), ("SH600001", "600001.SH", "sh.600001")):
            f["report"]["positions"][0]["id"] = key
        third["report"]["positions"][0]["bucket"] = "headwind"
        out = self.run_portfolio()
        self.assertEqual(len(out["pairs"]), 3)
        self.assertEqual([p["known_security_overlap_lower_bound_pct"] for p in out["pairs"]],
                         [10, 10, 10])
        self.assertEqual(out["conflicting_security_ids"], ["600001.sh"])
        common = next(s for s in out["securities"] if s["id"] == "600001.sh")
        self.assertEqual(common["known_account_weight_pct"], 14)
        self.assertEqual(out["account_bucket_pct"]["unknown"], 14)
        self.assertEqual(out["account_bucket_pct"]["direct"], 14)

    def test_missing_classification_preserves_observed_security_and_allocation(self):
        self.data["funds"][0]["report"]["positions"][0]["basis_known_on"] = "2025-05-10"
        self.data.update(cash_pct=5, other_pct=15)
        out = self.run_portfolio()
        self.assertEqual(out["pairs"][0]["known_security_overlap_lower_bound_pct"], 10)
        self.assertEqual(out["account_bucket_pct"]["unknown"], 10)
        self.assertEqual(out["account_bucket_pct"]["direct"], 17)
        self.assertEqual(out["account_bucket_pct"]["outside_unclassified"], 15)
        self.assertEqual(out["unresolved_direction_pct"], 51.5)
        self.assertEqual(out["funds"][0]["late_basis_ids"], ["X"])

    def test_exhaustive_allocations_and_research_clock(self):
        baseline = copy.deepcopy(self.data)
        for changes in ({"other_pct": 1}, {"cash_pct": 19.9}, {"cash_pct": False},
                        {"weights_at": "2025-05-06T15:01:00+08:00"}, {"holdings_on": "2025-05-07"}):
            with self.subTest(changes=changes):
                self.data = {**baseline, **changes}
                self.run_portfolio(valid=False)
        self.data = dict(baseline)
        del self.data["weights_at"]
        self.run_portfolio(valid=False)
        self.data = dict(baseline)
        self.data["funds"][1]["fund"] = self.data["funds"][0]["fund"]
        self.run_portfolio(valid=False)

    def test_empty_securities_do_not_become_cash(self):
        second = self.data["funds"][1]
        second["report"]["positions"] = []
        out = self.run_portfolio()
        self.assertEqual(out["account_bucket_pct"]["cash"], 25)
        self.assertEqual(out["funds"][1]["input_coverage_pct_of_fund"], 0)
        self.assertEqual(out["unresolved_direction_pct"], 47.5)
        self.assertEqual(out["pairs"][0]["known_security_overlap_lower_bound_pct"], 0)

    def test_only_public_same_date_report_contents_can_affect_portfolio(self):
        report = self.data["funds"][1]["report"]
        report["positions"].append(report["positions"][0])
        report.update(published_on="2025-05-06", published_at="2025-05-06T17:00:00+08:00",
                      holdings_on="2024-12-31")
        for cutoff, status in (("15:00", "not_yet_public"), ("17:00", "different_holdings_date")):
            with self.subTest(cutoff=cutoff):
                self.data["as_of_at"] = f"2025-05-06T{cutoff}:00+08:00"
                out = self.run_portfolio()
                self.assertEqual(out["funds"][1]["status"], status)
                self.assertEqual(out["account_bucket_pct"]["direct"], 15)
                self.assertEqual(out["account_bucket_pct"]["unavailable_funds"], 30)
                self.assertIsNone(out["pairs"][0]["known_security_overlap_lower_bound_pct"])
        report["holdings_on"] = self.data["holdings_on"]
        self.run_portfolio(valid=False)
