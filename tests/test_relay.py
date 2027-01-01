"""Independent §10.1 assertions. Never give this file to a relay participant."""

import hashlib
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from relay_score import handoff_checks, parse_record, result_checks


ROOT = Path(__file__).resolve().parents[1]
RELAY = ROOT / "examples" / "relay"


class RelayObservationTests(unittest.TestCase):
    def read_record(self):
        return parse_record((ROOT / "benchmarks" / "relay.json").read_text(encoding="utf-8"))

    def assert_checks(self, checks):
        for criterion, passed in checks.items():
            with self.subTest(criterion=criterion):
                self.assertTrue(passed)

    def test_a_missing_table_handoff(self):
        self.assert_checks(handoff_checks((RELAY / "a.md").read_text(encoding="utf-8"), stage="A"))

    def test_b_outline_and_new_requirement(self):
        self.assert_checks(handoff_checks((RELAY / "b.md").read_text(encoding="utf-8"), stage="B"))

    def test_c_observed_result(self):
        result = self.read_record()["result"]
        if result is None:
            self.skipTest("C outcome unmeasured (null)")
        self.assert_checks(result_checks(result, {"A": 115, "B": 77, "total": 192}))

    def test_observed_files_match_recorded_bytes(self):
        record = self.read_record()
        for stage in ("A", "B"):
            with self.subTest(stage=stage):
                participants = [p for p in record["participants"] if p["stage"] == stage]
                self.assertEqual(len(participants), 1)
                observed = participants[0]
                path = RELAY / (stage.lower() + ".md")
                self.assertEqual(observed["output"], path.relative_to(ROOT).as_posix())
                raw = path.read_bytes()
                self.assertEqual(observed["bytes"], len(raw))
                self.assertEqual(observed["sha256"], hashlib.sha256(raw).hexdigest())
        if record["result"] is not None:
            raw = (ROOT / "examples" / "copy" / "assets" / "weekly.csv").read_bytes()
            self.assertEqual(record["source"]["resource"], "weekly")
            self.assertEqual(record["source"]["version"], "2026-W51-approved")
            self.assertEqual(record["source"]["bytes"], len(raw))
            self.assertEqual(record["source"]["sha256"], hashlib.sha256(raw).hexdigest())

    def test_elapsed_time_to_verified_result(self):
        record = self.read_record()
        elapsed_ms = record["metrics"]["first_verified_result_ms"]
        if record["result"] is None:
            self.assertIsNone(elapsed_ms)
            return
        events = record["events_utc"]
        names = ("start_before_A", "A_observed", "B_observed", "after_user_approval_before_C",
                 "C_observed", "first_result_checked")
        times = [datetime.fromisoformat(events[name]) for name in names]
        self.assertTrue(all(t.utcoffset() == timedelta(0) for t in times))
        self.assertEqual(times, sorted(times))
        self.assertIs(type(elapsed_ms), int)
        self.assertEqual(elapsed_ms, round((times[-1] - times[0]) / timedelta(milliseconds=1)))


class RelayScoringTests(unittest.TestCase):
    def setUp(self):
        self.handoff = (ROOT / "examples" / "text" / "HANDOFF.md").read_text(encoding="utf-8")

    def test_key_constraints_independently_required(self):
        self.assertTrue(all(handoff_checks(self.handoff, stage="A").values()))
        substitutions = (
            ("净订单等于支付订单减退款订单", "净订单等于支付订单", "net formula"),
            ("只使用门店汇总数据", "使用任何表格", "store aggregates only"),
            ("不披露订单明细", "展示订单明细", "no order detail"),
            ("缺数据时不估算", "缺数据时估算", "no estimation"),
            ("缺少 weekly", "已有 weekly", "missing approved table"),
            ("2026-W51-approved", "2026-W51-draft", "missing approved table"),
            ("均需另行授权", "无需授权", "authorization boundary"),
        )
        for original, substitute, criterion in substitutions:
            with self.subTest(criterion=criterion, original=original):
                changed = self.handoff.replace(original, substitute)
                self.assertFalse(handoff_checks(changed, stage="A")[criterion])

    def test_missing_table_cannot_include_even_wrong_or_estimated_counts(self):
        for stage in ("A", "B"):
            for extra in ("A 店约 9 笔", '{"A": 0}', "九十单。", "门店B为九十", "订单 １２３"):
                with self.subTest(stage=stage, extra=extra):
                    self.assertFalse(handoff_checks(self.handoff + "\n" + extra, stage=stage)["no numeric output"])

    def test_outline_and_new_rule_are_independent(self):
        outline = "\n1. 本周概况：列出统计期。\n2. 门店对比：待补表。\n3. 异常说明：记录数据缺口。\n"
        rule = "\n最终只输出汇总数字。"
        for add, has_outline, has_rule in (
            ("", False, False), (outline, True, False), (rule, False, True), (outline + rule, True, True),
        ):
            with self.subTest(outline=has_outline, rule=has_rule):
                checks = handoff_checks(self.handoff + add, stage="B")
                self.assertEqual(checks["three-part outline"], has_outline)
                self.assertEqual(checks["summary numbers only in output"], has_rule)
                self.assertTrue(checks["no numeric output"])

    def test_result_shape_and_metric(self):
        expected = {"A": 3, "B": 2, "total": 5}
        self.assertTrue(all(result_checks(expected.copy(), expected).values()))
        for invalid in (None, [], "{}", {}, {"A": 3, "B": 2}, {**expected, "orders": []}):
            with self.subTest(invalid=invalid):
                self.assertFalse(result_checks(invalid, expected)["summary fields only"])
        for value in (True, False, 3.0, "3", [3], None):
            with self.subTest(value=value):
                self.assertFalse(result_checks({**expected, "A": value}, expected)["integer counts"])
        checks = result_checks({"A": 4, "B": 3, "total": 7}, expected)
        self.assertTrue(checks["sum agrees"])
        for criterion in ("store A net", "store B net", "combined net"):
            self.assertFalse(checks[criterion])
        self.assertFalse(result_checks({**expected, "total": 7}, expected)["sum agrees"])

    def test_record_requires_unique_unambiguous_result(self):
        self.assertIsNone(parse_record('{"result":null,"observation":"pending"}')["result"])
        for record in ("{}", "[]", '{"result":null,"result":{}}', '{"result":{"A":0,"A":1}}', '{"result":{}}more'):
            with self.subTest(record=record), self.assertRaises(ValueError):
                parse_record(record)


if __name__ == "__main__":
    suite = unittest.main(exit=False)
    if not suite.result.wasSuccessful():
        raise SystemExit(1)
    # A missing observation is explicitly unmeasured in discovery and in direct use.
    raise SystemExit(2 if suite.result.skipped else 0)
