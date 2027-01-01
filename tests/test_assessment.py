"""Pure receipt tests. Resource verification and time are supplied as evidence."""

import copy
import hashlib
import json
from pathlib import Path
import unittest

from carrypage import __version__
from carrypage.assessment import assess
from carrypage.manifest import validate


ROOT = Path(__file__).resolve().parents[1]
STAMP = "2026-12-22T00:00:00Z"


def example(name):
    return json.loads((ROOT / "examples" / name / "manifest.json").read_bytes())


def check(doc, statuses=None, operation="dry_run"):
    validate(doc)
    raw = json.dumps(doc, ensure_ascii=False).encode()
    return assess(doc, statuses or {}, operation=operation, checked_at=STAMP,
                  manifest_sha256=hashlib.sha256(raw).hexdigest())


def task(name, *needs, **opts):
    return {"id": name, "text": "待办", "requires": list(needs), **opts}


def decision(name, status="confirmed", **opts):
    return {"id": name, "status": status, "source": "合成", "text": "口径", **opts}


class AssessmentTests(unittest.TestCase):
    def test_t02_missing_stable_fields_and_evidence(self):
        doc = example("missing")
        before = copy.deepcopy(doc)
        receipt = check(doc, {"weekly": "verified"})
        stable = {
            "work_id": "weekly-report", "revision": "draft", "operation": "dry_run",
            "checks": {"structure": "passed", "origin": "unchecked",
                       "semantics": "unchecked", "outcome": "unchecked"},
            "continuation": "partial", "ready": ["outline"], "pending": [],
            "blocked": [{"task": "compute", "resource": "weekly",
                         "reason": "missing", "version": "2026-W51-approved"}],
            "next_request": "请补充获准使用的 2026-W51-approved 门店汇总表。",
            "executed": False,
        }
        self.assertEqual({key: receipt[key] for key in stable}, stable)
        self.assertEqual(receipt["checker_version"], __version__)
        self.assertEqual(receipt["checked_at"], STAMP)
        self.assertEqual(receipt["resources"][0]["status"], "missing")
        self.assertEqual(check(doc), receipt)
        self.assertEqual(before, doc)

    def test_t03_t04_resource_states(self):
        doc = example("copy")
        complete = check(doc, {"weekly": "verified"}, "verify")
        self.assertEqual(complete["ready"], ["outline", "compute"])
        self.assertEqual(complete["next_request"], "")
        self.assertFalse(complete["executed"])
        preview = check(doc, {"weekly": "verified"}, "inspect")
        self.assertEqual(preview["pending"][0]["reason"], "unchecked")
        reference = example("reference")
        denied = check(reference, {"weekly": "denied"})
        self.assertEqual(denied["ready"], ["outline"])
        self.assertEqual(denied["blocked"][0]["reason"], "denied")
        self.assertNotIn(reference["resources"][0]["ref"], json.dumps(denied))

    def test_t05_all_group_combinations(self):
        doc = example("copy")
        tasks = {"R": task("r"), "B": task("b", "weekly"),
                 "P": task("p", capabilities=["unavailable"])}
        for kinds, expected in {"": "unknown", "B": "blocked", "P": "unknown",
                                "RP": "partial", "R": "ready", "RB": "partial",
                                "BP": "unknown", "RBP": "partial"}.items():
            with self.subTest(kinds=kinds):
                doc["state"]["tasks"] = [tasks[kind] for kind in kinds]
                receipt = check(doc, {"weekly": "conflict"})
                self.assertEqual(receipt["continuation"], expected)
                self.assertEqual(receipt["ready"], ["r"] if "R" in kinds else [])
                self.assertEqual([x["task"] for x in receipt["blocked"]],
                                 ["b"] if "B" in kinds else [])
                self.assertEqual([x["task"] for x in receipt["pending"]],
                                 ["p"] if "P" in kinds else [])

    def test_multiple_gaps_block_even_with_pending_dependencies(self):
        doc = example("copy")
        for key in ("first", "second"):
            doc["resources"].append({"id": key, "version": "v1",
                                     "mode": "missing", "media_type": "text/plain"})
        doc["state"]["tasks"] = [task("t", "weekly", "first", "second",
                                       capabilities=["unknown"])]
        receipt = check(doc)
        self.assertEqual([x["resource"] for x in receipt["blocked"]], ["first", "second"])
        self.assertEqual(receipt["continuation"], "blocked")
        self.assertEqual(receipt["pending"], [])
        self.assertIn("missing", receipt["remedies"])
        self.assertIn("first", receipt["next_request"])

    def test_conflicts_symmetric_and_scoped(self):
        doc = example("copy")
        doc["state"]["decisions"] = [decision("a", conflicts=["b", "c"]),
                                     decision("b", conflicts=["a"]), decision("c")]
        doc["state"]["tasks"] = [task("all"), task("none", decisions=[]),
                                  task("related", decisions=["c"])]
        receipt = check(doc)
        self.assertEqual(receipt["decision_conflicts"], [["a", "b"], ["a", "c"]])
        self.assertEqual(receipt["ready"], ["none"])
        self.assertEqual(receipt["blocked"], [
            {"task": "all", "reason": "decision_conflict"},
            {"task": "related", "decision": "c", "reason": "decision_conflict"},
        ])

    def test_supersession_retains_history_without_reactivating_old_decisions(self):
        doc = example("copy")
        doc["state"]["decisions"] = [decision("a", conflicts=["c"]),
                                     decision("b", supersedes="a"),
                                     decision("c", supersedes="b"),
                                     decision("d", "proposed", supersedes="c")]
        doc["state"]["tasks"] = [task("all"), task("old", decisions=["a"]),
                                  task("new", decisions=["c"]), task("idea", decisions=["d"])]
        receipt = check(doc)
        self.assertEqual(receipt["effective_decisions"], ["c"])
        self.assertEqual(receipt["decision_conflicts"], [])
        self.assertEqual(receipt["ready"], ["all", "new"])
        self.assertEqual([item["decision"] for item in receipt["blocked"]], ["a", "d"])

    def test_implicit_conflicts_do_not_multiply_by_task_count(self):
        doc = example("copy")
        doc["state"]["decisions"] = [decision("a", conflicts=[f"d{i}" for i in range(1023)])]
        doc["state"]["decisions"].extend(decision(f"d{i}") for i in range(1023))
        doc["state"]["tasks"] = [task(f"t{i}") for i in range(1024)]
        receipt = check(doc)
        self.assertEqual(len(receipt["blocked"]), 1024)
        self.assertEqual(len(receipt["decision_conflicts"]), 1023)
        self.assertLess(len(json.dumps(receipt)), 128 * 1024)

    def test_unrecognized_evidence_never_yields_ready(self):
        with self.assertRaises(ValueError):
            check(example("copy"), {"weekly": "exists"})
        with self.assertRaises(ValueError):
            check(example("copy"), operation="run")

    def test_schema_and_receipt_required_fields_stay_in_sync(self):
        schema = json.loads((ROOT / "schemas" / "receipt.schema.json").read_bytes())
        receipt = check(example("reference"))
        self.assertEqual(set(schema["required"]), set(receipt))
        self.assertEqual(set(schema["properties"]), set(receipt))
        self.assertIs(schema["properties"]["executed"]["const"], False)


if __name__ == "__main__":
    unittest.main()
