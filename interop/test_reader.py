"""Black-box checks against public examples and single-change synthetic variants."""

import json
import unittest
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from interop.reader import ReaderError, read, render


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
VERSION = "2026-W51-approved"
GRANT = ("weekly", "reports/week51", VERSION)


def fixture(name):
    root = EXAMPLES / name
    return (root / "manifest.json").read_bytes(), (root / "HANDOFF.md").read_bytes()


def csv():
    return (EXAMPLES / "copy/assets/weekly.csv").read_bytes()


def encode(doc):
    return json.dumps(doc, ensure_ascii=False).encode()


class NoAccess:
    def __contains__(self, key):
        raise AssertionError("unexpected body lookup")


class IndependentReader(unittest.TestCase):
    def test_public_vectors(self):
        at = datetime(2026, 12, 20, tzinfo=UTC)
        for name in ("missing", "copy", "reference"):
            raw, view = fixture(name)
            self.assertEqual(render(raw), view.replace(b"\r\n", b"\n"))
            for operation in ("inspect", "verify", "dry_run"):
                with self.subTest(name=name, operation=operation):
                    if operation == "inspect":
                        copies = references = NoAccess()
                    else:
                        references = None
                        copies = {"weekly": (VERSION, csv())} if name == "copy" else NoAccess()
                    result = read(raw, view_raw=view, operation=operation, checked_at=at,
                                  references=references, copies=copies)
                    self.assertEqual(result["checked_at"], at.isoformat())
                    self.assertEqual(result["manifest_sha256"], sha256(raw).hexdigest())
                    self.assertEqual(result["effective_decisions"], ["metric"])
                    self.assertIs(result["executed"], False)
                    if name == "missing":
                        status = "missing"
                        self.assertEqual(result["next_request"], "请补充获准使用的 2026-W51-approved 门店汇总表。")
                    elif operation == "inspect":
                        status = "unchecked"
                    else:
                        status = "verified" if name == "copy" else "denied"
                    self.assertEqual(result["resources"], [dict(id="weekly", version=VERSION, status=status)])
                    gap = [dict(task="compute", resource="weekly", reason=status, version=VERSION)]
                    self.assertEqual(result["pending"], gap if status == "unchecked" else [])
                    self.assertEqual(result["blocked"], gap if status in {"missing", "denied"} else [])
                    ok = status == "verified"
                    self.assertEqual(result["ready"], ["outline", "compute"] if ok else ["outline"])
                    self.assertEqual(result["continuation"], "ready" if ok else "partial")

    def test_grant_is_external_exact_and_not_reused(self):
        raw, view = fixture("reference")
        doc = json.loads(raw)
        doc["extensions"] = {"authorized": True, "executed": True, "read": "*"}
        body = csv()
        for key in (GRANT, ("other", *GRANT[1:]), ("weekly", "other", VERSION),
                    ("weekly", GRANT[1], "older"), None):
            with self.subTest(key=key):
                grants = {key: body} if key else None
                result = read(encode(doc), view_raw=view, operation="verify", references=grants)
                self.assertEqual(result["resources"][0]["status"], "verified" if key == GRANT else "denied")
                self.assertNotIn("reports/week51", json.dumps(result))
                self.assertFalse(result["executed"])

    def test_copy_integrity_and_absence(self):
        raw, view = fixture("copy")
        body = csv()
        for entry in (("older", body), (VERSION, body[1:]), (VERSION, b"?" + body[1:])):
            with self.assertRaises(ReaderError) as raised:
                read(raw, view_raw=view, operation="dry_run", copies={"weekly": entry})
            self.assertEqual(raised.exception.code, "INTEGRITY_FAILED")
            self.assertEqual(raised.exception.receipt["blocked"][0]["reason"], "conflict")
        for mapping, status in (({}, "denied"), ({"weekly": None}, "missing")):
            result = read(raw, view_raw=view, operation="verify", copies=mapping)
            self.assertEqual(result["blocked"][0]["reason"], status)

    def test_scope(self):
        for name in ("copy", "reference", "missing"):
            raw, view = fixture(name)
            result = read(raw, view_raw=view, operation="dry_run", task="outline",
                          copies=NoAccess(), references=NoAccess())
            self.assertEqual(result["scope"], dict(task="outline", included=[], excluded=["weekly"]))
            self.assertEqual(result["ready"], ["outline"])
            self.assertEqual(result["resources"][0]["status"], "missing" if name == "missing" else "unchecked")
        for op, task in (("inspect", "outline"), ("verify", "unknown"), ("execute", None)):
            with self.assertRaisesRegex(ReaderError, "^INVALID_ARGUMENT$"):
                read(raw, view_raw=view, operation=op, task=task)

    def test_scope_follows_resources_and_gaps_follow_requires(self):
        doc = json.loads(fixture("missing")[0])
        template = doc["resources"][0]
        doc["resources"] = [dict(template, id=k) for k in ("z", "d", "b", "a")]
        doc["state"]["tasks"][1]["requires"] = ["b", "z"]
        raw = encode(doc)
        for op in ("verify", "dry_run"):
            result = read(raw, view_raw=render(raw), operation=op, task="compute")
            self.assertEqual(result["scope"], dict(task="compute", included=["z", "b"], excluded=["d", "a"]))
            self.assertEqual([g["resource"] for g in result["blocked"]], ["b", "z"])

    def test_missing_or_non_string_format(self):
        raw, view = fixture("copy")
        doc = json.loads(raw)
        del doc["format"]
        for fields in ({}, *({"format": value} for value in (None, True, 1, 1.5, [], {}))):
            with self.subTest(fields=fields), self.assertRaisesRegex(ReaderError, "^INVALID_MANIFEST$"):
                read(encode(doc | fields), view_raw=view, operation="verify", copies=NoAccess())

    def test_view_before_body_access(self):
        raw, view = fixture("copy")
        read(raw, view_raw=render(raw).replace(b"\n", b"\r"), operation="inspect")
        with self.assertRaises(ReaderError) as raised:
            read(raw, view_raw=view.replace(b"## ", b"### ", 1), operation="verify", copies=NoAccess())
        self.assertEqual(raised.exception.code, "VIEW_CONFLICT")
        self.assertEqual(raised.exception.details, {"line": 5, "column": 3})
        self.assertIsNone(raised.exception.receipt)

    def test_graph_and_precedence(self):
        doc = json.loads(fixture("missing")[0])
        s = doc["state"]
        template = s["decisions"][0]
        s["decisions"] += [
            dict(template, id="middle", supersedes="metric"),
            dict(template, id="z", supersedes="middle", conflicts=["a"]),
            dict(template, id="a"),
            dict(template, id="idea", status="proposed", supersedes="z"),
        ]
        s["tasks"][1].update(decisions=["metric", "a"], capabilities=["x"])
        s["tasks"].append(dict(id="plan", text="合成", requires=[], decisions=[], capabilities=["x"]))
        raw = encode(doc)
        result = read(raw, view_raw=render(raw), operation="verify")
        self.assertEqual(result["effective_decisions"], ["z", "a"])
        self.assertEqual(result["decision_conflicts"], [["a", "z"]])
        self.assertEqual(result["blocked"], [
            dict(task="outline", reason="decision_conflict"),
            dict(task="compute", resource="weekly", version=VERSION, reason="missing"),
            dict(task="compute", decision="metric", reason="decision_inactive"),
            dict(task="compute", decision="a", reason="decision_conflict"),
        ])
        self.assertEqual(result["pending"], [dict(task="plan", capability="x", reason="capability_unchecked")])
        self.assertEqual(result["continuation"], "unknown")

    def test_rejected_json(self):
        raw, _ = fixture("copy")
        for invalid in (b"\xff", b"\xef\xbb\xbf" + raw, raw + b"{}",
                        b'{"for\\u006dat":0,' + raw[1:],
                        b'{"extensions":{"x":NaN},' + raw[1:],
                        b'{"extensions":{"x":1e999},' + raw[1:],
                        b'{"extensions":{"x":"\\ud800"},' + raw[1:]):
            with self.assertRaisesRegex(ReaderError, "^INVALID_MANIFEST$"):
                render(invalid)
        for value in (b"9" * 129, b"[" * 31 + b"]" * 31, b" " * 1_048_576 + b"true"):
            with self.assertRaisesRegex(ReaderError, "^LIMIT_EXCEEDED$"):
                render(b'{"extensions":{"x":' + value + b"}, " + raw[1:])

    def test_rejected_manifest_before_evidence(self):
        raw, view = fixture("copy")
        doc = json.loads(raw)
        r, s = doc["resources"][0], doc["state"]
        cases = {
            "UNSUPPORTED_FORMAT": [dict(doc, format="carrypage/2.0"), dict(doc, required_extensions=[])],
            "INVALID_MANIFEST": [
                dict(doc, resources=[dict(r, bytes=n)]) for n in (True, 57.0, -1)
            ] + [
                dict(doc, state=dict(s, decisions=[dict(s["decisions"][0], supersedes="metric")])),
                dict(doc, resources=[]), dict(doc, resources=[r, r]), dict(doc, authorized=True),
                dict(doc, state=dict(s, tasks=[dict(s["tasks"][0], requires=["weekly", "weekly"])])),
            ],
            "LIMIT_EXCEEDED": [dict(doc, resources=[dict(r, bytes=1_073_741_825)])],
            "UNSAFE_PATH": [
                dict(doc, resources=[dict(r, path=p)])
                for p in ("assets/aux.txt", "assets/../outside", "assets/a.", "assets/a\\b")
            ] + [
                dict(doc, resources=[r, dict(r, id="other", path=p)])
                for p in ("assets/WEEKLY.csv", "assets/weekly.csv/extra")
            ],
        }
        for code, variants in cases.items():
            for variant in variants:
                with self.assertRaisesRegex(ReaderError, "^" + code + "$"):
                    read(encode(variant), view_raw=view, operation="verify", copies=NoAccess())


if __name__ == "__main__":
    unittest.main()
