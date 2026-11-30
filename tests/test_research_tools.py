import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "a-share-macro-sector"
SCRIPT = SKILL / "scripts" / "research_tools.py"
EXAMPLES = SKILL / "assets" / "tool-examples"


def example(mode):
    return json.loads((EXAMPLES / (mode + ".json")).read_text(encoding="utf-8"))


class ResearchToolsTest(unittest.TestCase):
    def result(self, mode, data=None, *, raw=None, success=True):
        with tempfile.TemporaryDirectory() as work:
            file = Path(work) / "input.json"
            file.write_text(json.dumps(data, ensure_ascii=False) if raw is None else raw,
                            encoding="utf-8")
            process = subprocess.run([sys.executable, str(SCRIPT), mode, str(file)], cwd=work,
                                     capture_output=True, text=True)
        if success:
            self.assertEqual(process.returncode, 0, process.stderr)
            return json.loads(process.stdout)
        self.assertEqual(process.returncode, 2, process.stderr)
        self.assertEqual(process.stdout, "")
        self.assertNotIn("Traceback", process.stderr)
        self.assertTrue(process.stderr.strip())

    def test_latest_public_vintage_not_latest_known_today(self):
        data = example("evidence")
        data["items"].reverse()  # 原始顺序不影响版本取舍。
        result = self.result("evidence", data)
        eligible = {row["id"]: row for row in result["eligible"]}
        self.assertEqual(set(eligible), {"E02", "E04", "E05"})
        self.assertEqual(result["superseded_ids"], ["E01"])
        self.assertEqual(result["not_yet_public_ids"], ["E03"])
        self.assertEqual(eligible["E02"]["value"], "+2.5%（修订值）")
        self.assertEqual(eligible["E05"]["kind"], "forecast")
        self.assertEqual(eligible["E04"]["effective_date_relation"], "after_as_of")
        self.assertNotIn("模拟统计公报·7月勘误", str(result))

    def test_as_of_boundaries_change_only_available_facts(self):
        data = example("evidence")
        for cutoff, ids, later in [
            ("2025-06-09", set(), 5), ("2025-06-10", {"E01"}, 4),
            ("2025-07-15", {"E03", "E04", "E05"}, 0),
        ]:
            with self.subTest(cutoff=cutoff):
                data["as_of"] = cutoff
                result = self.result("evidence", data)
                self.assertEqual({r["id"] for r in result["eligible"]}, ids)
                self.assertEqual(len(result["not_yet_public_ids"]), later)
        data["as_of"] = "2025-08-01"
        announcement = next(row for row in self.result("evidence", data)["eligible"]
                            if row["kind"] == "announcement")
        self.assertEqual(announcement["effective_date_relation"], "on_or_before_as_of")

    def test_impossible_observation_and_ambiguous_vintage(self):
        data = example("evidence")
        item = data["items"][0]
        cases = [{"reference_on": "2025-07-01"}, {"kind": "unknown"},
                 {"published_on": "2025-02-29"}, {"published_on": "20250610"},
                 {"source": " "}, {"effective_on": "2025-07-01"}]
        for changes in cases:
            with self.subTest(changes=changes):
                self.result("evidence", {**data, "items": [{**item, **changes}]}, success=False)
        for other in ({**item, "id": "E99"}, {**item, "published_on": "2025-06-12"}):
            self.result("evidence", {**data, "items": [item, other]}, success=False)

    def test_ambiguous_future_revisions_do_not_block_historical_replay(self):
        data = example("evidence")
        first = data["items"][0]
        later = {**first, "id": "R1", "published_on": "2025-07-15", "value": "后续勘误甲"}
        last = {**later, "id": "R2", "value": "后续勘误乙"}
        data["items"] = [last, first, later]
        result = self.result("evidence", data)
        self.assertEqual(result["eligible"], [first])
        self.assertEqual(result["not_yet_public_ids"], ["R1", "R2"])
        self.assertNotIn("后续勘误", str(result))
        # 跨过两个修订的公开日后，判断哪一个最新才需要确定同日先后。
        self.result("evidence", {**data, "as_of": "2025-07-16"}, success=False)

    def test_dated_classifications_and_summary_conservation(self):
        result = self.result("exposure", example("exposure"))
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["disclosed_input_pct"], 55)
        self.assertEqual(result["unreported_to_input_pct"], 45)
        self.assertEqual(result["unresolved_direction_pct"], 60.5)
        self.assertEqual(result["late_basis_ids"], ["E"])
        audited = {row["id"]: row for row in result["positions"]}
        self.assertEqual(audited["A"]["bucket"], "direct")
        self.assertEqual(audited["E"]["bucket"], "unknown")
        self.assertNotIn("7月才首次公布", str(result))
        self.assertEqual(result["bucket_pct"], {
            "direct": 18.5, "headwind": 7, "indirect": 9, "mixed": 12, "cash": 5,
            "other": 0, "unknown": 3.5})
        self.assertEqual(sum(result["bucket_pct"].values()) + result["unreported_to_input_pct"], 100)
        # 根据同一持仓快照，后来获得的业务分类信息只改变分类，权重总额仍相同。
        later = self.result("exposure", {**example("exposure"), "as_of": "2025-07-15"})
        self.assertEqual(later["bucket_pct"]["direct"], 22)
        self.assertEqual(later["disclosed_input_pct"], result["disclosed_input_pct"])

    def test_unpublished_holdings_are_not_shown(self):
        data = example("exposure")
        result = self.result("exposure", {**data, "as_of": "2025-04-20"})
        self.assertEqual(result["status"], "not_yet_public")
        for field in ("bucket_pct", "positions", "unresolved_direction_pct", "source"):
            self.assertNotIn(field, result)
        self.assertEqual(self.result("exposure", {**data, "as_of": "2025-04-21"})["status"],
                         "available")

    def test_unavailable_report_contents_cannot_block_a_historical_cutoff(self):
        data = example("exposure")
        data["positions"].append(data["positions"][0])
        data.update(as_of=data["published_on"], as_of_at="2025-04-21T15:00:00+08:00")
        self.assertEqual(self.result("exposure", data)["status"], "publication_time_unknown")
        data["published_at"] = "2025-04-21T15:01:00+08:00"
        result = self.result("exposure", data)
        self.assertEqual(result["status"], "not_yet_public")
        self.assertNotIn("positions", result)
        self.assertNotIn("source", result)
        data["as_of_at"] = data["published_at"]
        self.result("exposure", data, success=False)

    def test_zero_coverage_and_precision(self):
        data = example("exposure")
        empty = self.result("exposure", {**data, "positions": []})
        self.assertEqual(empty["unresolved_direction_pct"], 100)
        base = {"bucket": "unknown", "basis": "未获取业务分类资料"}
        positions = [{**base, "id": "A", "weight_pct": 99.9999},
                     {**base, "id": "B", "weight_pct": 0.0001}]
        full = self.result("exposure", {**data, "positions": positions})
        self.assertEqual(full["bucket_pct"]["unknown"], 100)
        self.assertEqual(full["unreported_to_input_pct"], 0)
        positions[1]["weight_pct"] = 0.0002
        self.result("exposure", {**data, "positions": positions}, success=False)

    def test_weight_schema_and_disclosure_validation(self):
        data = example("exposure")
        for changes in ({"denominator": "equity"}, {"holdings_on": "2025-05-01"},
                        {"positions": {}}, {"raw_weight": 12}):
            self.result("exposure", {**data, **changes}, success=False)
        base = data["positions"][0]
        for changes in ({"weight_pct": "10"}, {"weight_pct": True}, {"weight_pct": -1},
                        {"weight_pct": 10.12345}, {"weight_pct": 0}, {"bucket": "bullish"},
                        {"id": " A "}, {"basis_known_on": "2025-04-31"}):
            self.result("exposure", {**data, "positions": [{**base, **changes}]}, success=False)
        self.result("exposure", {**data, "positions": [base, {**base, "id": "a"}]}, success=False)
        del data["positions"][0]["basis_known_on"]
        self.result("exposure", data, success=False)

    def test_security_aliases_and_market_boundaries(self):
        data = example("exposure")
        row = {"weight_pct": 10, "bucket": "unknown", "basis": "模拟报告"}
        def snapshot(*ids):
            return {**data, "positions": [{**row, "id": value} for value in ids]}

        for code, market in [("600519", "sh"), ("300502", "sz"), ("920001", "bj")]:
            canonical = f"{code}.{market.upper()}"
            for alias in (market + code, market + "." + code, code + market):
                with self.subTest(canonical=canonical, alias=alias):
                    self.result("exposure", snapshot(canonical, alias), success=False)

        distinct = ["SH600000", "600000.SZ", "600000.BJ", "600000", "600000.HK", "600000.US"]
        result = self.result("exposure", snapshot(*distinct))
        self.assertEqual(result["disclosed_input_pct"], 60)
        self.assertEqual([position["id"] for position in result["positions"]], distinct)

    def test_reject_ambiguous_or_invalid_json(self):
        for raw in ('{"as_of":"2025-06-01","as_of":"2025-06-30","items":[]}',
                    '{"as_of":"2025-06-01","items":NaN}', '[]', '{'):
            self.result("evidence", raw=raw, success=False)

    def test_missing_fields(self):
        data = example("exposure")
        for key in data:
            with self.subTest(key=key):
                partial = copy.copy(data)
                del partial[key]
                self.result("exposure", partial, success=False)

    def test_close_cross_timezone_and_unknown_are_distinct(self):
        data = example("evidence-close")
        result = self.result("evidence", data)
        self.assertEqual({r["id"] for r in result["eligible"]}, {"T01", "T04"})
        self.assertEqual(result["not_yet_public_ids"], ["T02"])
        self.assertEqual(result["time_unknown_ids"], ["T03"])
        self.assertNotIn("虚构·采购平台", str(result))
        self.assertNotIn("虚构·预案", str(result))
        del data["as_of_at"]
        end_day = self.result("evidence", data)
        self.assertEqual(len(end_day["eligible"]), 4)
        self.assertNotIn("time_unknown_ids", end_day)

    def test_intraday_revision_and_last_confirmed_vintage(self):
        data = example("evidence-close")
        template = data["items"][0]
        data["items"] = [
            {**template, "id": "a", "published_at": "2025-07-01T08:59:59.999999+08:00"},
            {**template, "id": "b", "published_at": "2025-06-30T21:00:00-04:00"},
            {**template, "id": "c", "published_at": "2025-07-01T15:00:00.000001+08:00"},
            {key: val for key, val in {**template, "id": "d"}.items() if key != "published_at"},
        ]
        data["items"].reverse()
        result = self.result("evidence", data)
        self.assertEqual([r["id"] for r in result["eligible"]], ["b"])
        self.assertEqual(result["superseded_ids"], ["a"])
        self.assertEqual(result["not_yet_public_ids"], ["c"])
        self.assertEqual(result["time_unknown_ids"], ["d"])
        data["items"].append({**template, "id": "same", "published_at": "2025-07-01T01:00Z"})
        self.result("evidence", data, success=False)

    def test_etf_same_day_release_times(self):
        data = {**example("exposure"), "as_of_at": "2025-06-30T15:00:00+08:00",
                "published_on": "2025-06-30"}
        for stamp, status in [(None, "publication_time_unknown"),
                              ("2025-06-30T07:00:01Z", "not_yet_public"),
                              ("2025-06-29T21:00:00-04:00", "available")]:
            with self.subTest(stamp=stamp):
                report = dict(data)
                if stamp:
                    report["published_at"] = stamp
                result = self.result("exposure", report)
                self.assertEqual(result["status"], status)
                if status != "available":
                    self.assertNotIn("positions", result)
                    self.assertNotIn("bucket_pct", result)
                    self.assertNotIn("source", result)

    def test_etf_classification_times_hide_labels_and_text(self):
        data = {**example("exposure"), "as_of_at": "2025-06-30T07:00Z"}
        for i in range(3):
            data["positions"][i]["basis_known_on"] = data["as_of"]
        data["positions"][1]["basis_known_at"] = "2025-06-30T15:00:01+08:00"
        data["positions"][2]["basis_known_at"] = "2025-06-29T21:00-04:00"
        result = self.result("exposure", data)
        self.assertEqual(result["basis_time_unknown_ids"], ["A"])
        self.assertEqual(result["late_basis_ids"], ["B", "E"])
        self.assertEqual(result["bucket_pct"]["unknown"], 29)
        self.assertEqual(result["bucket_pct"]["mixed"], 12)
        self.assertEqual(result["disclosed_input_pct"], 55)
        for i in (0, 1, 4):
            self.assertNotIn(data["positions"][i]["basis"], str(result))

    def test_reject_unzoned_mismatched_or_malformed_timestamps(self):
        data = example("evidence-close")
        for stamp in ("2025-07-01T15:00", "2025-07-01T15:00-00:00",
                      "2025-07-01T15:00+08:75", "2025-07-01T24:00+08:00",
                      "2025-07-01T15:00:00.0000001+08:00", "2025-06-30T01:00Z"):
            with self.subTest(stamp=stamp):
                self.result("evidence", {**data, "as_of_at": stamp}, success=False)
        data["items"][0]["published_on"] = "2025-06-30"  # 当地日，错填为北京日期
        self.result("evidence", data, success=False)
        data = example("exposure")
        data["positions"][0].update(bucket="unknown", basis_known_at="2025-06-30T04:00Z")
        del data["positions"][0]["basis_known_on"]
        self.result("exposure", data, success=False)


if __name__ == "__main__":
    unittest.main()
