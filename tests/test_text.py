"""T01 content checks. A separate blind reading checks comprehension."""

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TextHandoffTests(unittest.TestCase):
    def test_t01_standalone_handoff(self):
        text = (ROOT / "examples/text/HANDOFF.md").read_text(encoding="utf-8")
        essentials = {
            "goal": ("两店经营周报", "2026-W51", "尚未核算数字"),
            "decision": ("用户确认净订单等于支付订单减退款订单",),
            "constraints": ("只使用门店汇总数据", "不披露订单明细", "缺数据时不估算"),
            "gap": ("无附件", "缺少 weekly 资源的 2026-W51-approved 版本"),
            "next": ("可以先拟提纲", "取得指定汇总表并核对后，再计算净订单"),
            "scope": ("仅检查材料", "执行、写入或外发均需另行授权"),
        }
        for topic, claims in essentials.items():
            with self.subTest(topic=topic):
                for claim in claims:
                    self.assertIn(claim, text)


if __name__ == "__main__":
    unittest.main()
