import json
import math
import subprocess
import sys
import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "skills/a-share-macro-sector"
SCRIPT = ROOT / "scripts/compare_paths.py"
EXAMPLE = ROOT / "assets/tool-examples/performance.json"
spec = spec_from_file_location("compare_paths", SCRIPT)
module = module_from_spec(spec)
spec.loader.exec_module(module)


class ComparePathsTest(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    def test_real_cli_and_known_values(self):
        result = subprocess.run([sys.executable, str(SCRIPT), str(EXAMPLE)],
                                check=True, capture_output=True, text=True)
        metrics = json.loads(result.stdout)["series"]
        subject = metrics["模拟行业组合"]
        self.assertAlmostEqual(subject["total_return_pct"], 11)
        self.assertAlmostEqual(subject["excess_vs_benchmark_pp"], 6)
        self.assertAlmostEqual(subject["max_drawdown_loss_pct"], 10)
        self.assertEqual(subject["peak_at"], "2024-06-28")
        self.assertEqual(subject["regained_peak_at"], "2025-01-02")
        self.assertIsNone(metrics["宽基全收益"]["regained_peak_at"])

    def test_short_span_and_flat_path(self):
        self.data["observations"] = self.data["observations"][:2]
        self.data["observations"][1]["values"] = dict(self.data["observations"][0]["values"])
        metrics = module.compare(self.data)["series"]["模拟行业组合"]
        self.assertEqual(metrics["max_drawdown_loss_pct"], 0)
        self.assertIsNone(metrics["peak_at"])
        self.assertIsNone(metrics["cagr_pct"])
        self.assertEqual(metrics["current_drawdown_loss_pct"], 0)
        self.assertEqual(metrics["days_since_high"], 0)

    def test_recovered_worst_drawdown_and_later_open_drawdown(self):
        for row, value in zip(self.data["observations"], [100, 70, 110, 99]):
            row["values"]["模拟行业组合"] = value
        subject = module.compare(self.data)["series"]["模拟行业组合"]
        self.assertAlmostEqual(subject["max_drawdown_loss_pct"], 30)
        self.assertEqual(subject["regained_peak_at"], "2024-09-30")
        self.assertAlmostEqual(subject["current_drawdown_loss_pct"], 10)
        self.assertEqual(subject["days_since_high"], 94)

    def test_rejects_misalignment_and_bad_values(self):
        for bad in (None, -0.2, 0, True, math.nan, math.inf):
            with self.subTest(value=bad):
                self.data["observations"][1]["values"]["模拟行业组合"] = bad
                with self.assertRaises(ValueError):
                    module.compare(self.data)
        del self.data["observations"][1]["values"]["模拟行业组合"]
        with self.assertRaises(ValueError):
            module.compare(self.data)

    def test_duplicate_date_and_unknown_basis(self):
        data = deepcopy(self.data)
        data["observations"][1]["date"] = data["observations"][0]["date"]
        with self.assertRaises(ValueError):
            module.compare(data)
        self.data["series"]["模拟行业组合"] = "broker_cash_balance"
        with self.assertRaises(ValueError):
            module.compare(self.data)

    def test_factorial_controls_have_interaction(self):
        contrasts = module.compare(self.data)["design_contrasts_pp"]
        for key, value in (("sector_at_dynamic_weight", 7), ("timing_in_sector_basket", 4),
                           ("sector_at_fixed_weight", 4), ("timing_in_broad_basket", 1),
                           ("interaction", 3), ("combined_vs_fixed_broad", 8)):
            self.assertAlmostEqual(contrasts[key], value)

    def test_optional_design_and_invalid_roles(self):
        invalid = deepcopy(self.data)
        invalid["design"]["dynamic_sector"] = invalid["design"]["fixed_sector"]
        with self.assertRaises(ValueError):
            module.compare(invalid)
        del self.data["design"]
        self.assertNotIn("design_contrasts_pp", module.compare(self.data))
