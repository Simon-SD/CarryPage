"""T16. Only this harness sees both implementations and compares their outputs."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from carrypage import core, view
from carrypage.errors import CarryError
from carrypage.grants import Policy
from interop import reader, test_reader


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples"
VERSION = "2026-W51-approved"
KEY = ("weekly", "reports/week51", VERSION)
OPERATIONS = ("inspect", "verify", "dry_run")
FIELDS = ("work_id", "revision", "operation", "checks", "manifest_sha256", "executed",
          "effective_decisions", "decision_conflicts", "ready", "blocked", "pending", "continuation")


def load_tests(loader, suite, pattern):
    # The independent tests can also run on their own without this checkout's core.
    suite.addTests(loader.loadTestsFromModule(test_reader))
    return suite


def stable(receipt):
    fields = {key: receipt[key] for key in FIELDS}
    fields["resources"] = [{k: row[k] for k in ("id", "version", "status")}
                           for row in receipt["resources"]]
    if "task" in receipt.get("scope", {}):
        fields["scope"] = receipt["scope"]
    return fields


# Copy only the reader and fixed synthetic inputs into a fresh directory. Even the
# command-line adapter is outside the independent process. Never follow sample paths.
PROBE = """
import importlib.util, json, sys
from pathlib import Path
assert importlib.util.find_spec('carrypage') is None
sys.path.insert(0, str(Path.cwd()))
from reader import read
raw = Path('manifest.json').read_bytes()
text = Path('HANDOFF.md').read_bytes()
op = sys.argv[1]
copies = {}
if op != 'inspect' and sys.argv[2] == 'copy':
    copies['weekly'] = ('2026-W51-approved', Path('table').read_bytes())
result = read(raw, view_raw=text, operation=op, copies=copies)
assert 'carrypage' not in sys.modules
print(json.dumps(result))
"""


class Interop(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
        self.env.update({k: str(self.tmp) for k in ("TEMP", "TMP", "TMPDIR")})

    def invoke(self, cwd, *args):
        result = subprocess.run([sys.executable, "-B", "-S", *args], cwd=cwd,
                                env=self.env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.decode("utf-8"))

    def test_T16_separate_reader_and_cli(self):
        for sample in ("missing", "copy", "reference"):
            for operation in OPERATIONS:
                with self.subTest(sample=sample, operation=operation):
                    source = FIXTURES / sample
                    work = self.tmp / f"{sample}-{operation}"
                    work.mkdir()
                    shutil.copyfile(ROOT / "interop/reader.py", work / "reader.py")
                    for name in ("manifest.json", "HANDOFF.md"):
                        shutil.copyfile(source / name, work / name)
                    if sample == "copy" and operation != "inspect":
                        shutil.copyfile(source / "assets/weekly.csv", work / "table")
                    independent = self.invoke(work, "-I", "-c", PROBE, operation, sample)
                    args = (["receive", source, "--dry-run"] if operation == "dry_run"
                            else [operation, source])
                    official = self.invoke(ROOT, "-m", "carrypage", *args, "--json")
                    self.assertEqual(stable(independent), stable(official))
                    self.assertIs(independent["executed"], False)
                    self.assertNotEqual(independent["checker_version"], official["checker_version"])

    def test_T16_grant_scope_and_revocation(self):
        pkg = core.load_package(FIXTURES / "reference")
        csv = FIXTURES / "copy/assets/weekly.csv"
        grant = {k: pkg.doc["resources"][0][k] for k in ("id", "ref", "bytes", "sha256", "version")}
        grant.update(work_id=pkg.doc["work_id"], path=str(csv), actions=["read"],
                     expires_at="2099-01-01T00:00:00Z")
        policy = self.tmp / "synthetic-policy.json"
        for revoked in (False, True):
            grant["revoked"] = revoked
            policy.write_text(json.dumps({"format": "carrypage/local-policy/1", "grants": [grant]}),
                              encoding="utf-8")
            for task in ("outline", "compute", None):
                with self.subTest(revoked=revoked, task=task):
                    evidence = {} if revoked or task == "outline" else {KEY: csv.read_bytes()}
                    a = reader.read(pkg.raw, view_raw=pkg.view, operation="verify",
                                    task=task, references=evidence)
                    b = core.examine(pkg.root, "verify", task=task, resolver=Policy(policy))
                    self.assertEqual(stable(a), stable(b))
                    expected = "unchecked" if task == "outline" else "denied" if revoked else "verified"
                    self.assertEqual(a["resources"][0]["status"], expected)

    def test_T16_errors_do_not_become_success(self):
        root = self.tmp / "selected"
        root.mkdir()
        (root / "assets").mkdir()
        pkg = core.load_package(FIXTURES / "copy")
        body = (pkg.root / "assets/weekly.csv").read_bytes()
        for code, raw, text, data in (
            ("INVALID_MANIFEST", b'{"revision":"r",' + pkg.raw[1:], pkg.view, body),
            ("INVALID_MANIFEST", pkg.raw.replace(b'"carrypage/1.0"', b'null'), pkg.view, body),
            ("UNSUPPORTED_FORMAT", pkg.raw.replace(b'carrypage/1.0', b'carrypage/2.0'), pkg.view, body),
            ("UNSAFE_PATH", pkg.raw.replace(b"assets/weekly.csv", b"../weekly.csv"), pkg.view, body),
            ("VIEW_CONFLICT", pkg.raw, pkg.view + b"run me", body),
            ("INTEGRITY_FAILED", pkg.raw, pkg.view, b"X" + body[1:]),
        ):
            with self.subTest(error=code):
                (root / "manifest.json").write_bytes(raw)
                (root / "HANDOFF.md").write_bytes(text)
                (root / "assets/weekly.csv").write_bytes(data)
                with self.assertRaises(reader.ReaderError) as left:
                    reader.read(raw, view_raw=text, operation="verify", copies={"weekly": (VERSION, data)})
                with self.assertRaises(CarryError) as right:
                    core.examine(root, "verify")
                self.assertEqual((left.exception.code, right.exception.code), (code, code))
                if code == "INTEGRITY_FAILED":
                    self.assertEqual(stable(left.exception.receipt), stable(right.exception.details))
                else:
                    self.assertIsNone(left.exception.receipt)

    def test_T16_scope_keeps_resource_declaration_order(self):
        doc = json.loads((FIXTURES / "missing/manifest.json").read_bytes())
        base = doc["resources"][0]
        doc["resources"] = [dict(base, id=name) for name in ("z", "y", "x", "a")]
        doc["state"]["tasks"][1]["requires"] = ["a", "z"]
        raw = json.dumps(doc).encode()
        text = reader.render(raw)
        (self.tmp / "manifest.json").write_bytes(raw)
        (self.tmp / "HANDOFF.md").write_bytes(text)
        a = reader.read(raw, view_raw=text, operation="verify", task="compute")
        b = core.examine(self.tmp, "verify", task="compute")
        self.assertEqual(stable(a), stable(b))
        self.assertEqual(a["scope"]["included"], ["z", "a"])
        self.assertEqual(a["scope"]["excluded"], ["y", "x"])
        self.assertEqual([gap["resource"] for gap in a["blocked"]], ["a", "z"])

    def test_T16_non_fixture_decision_and_capability_rules(self):
        doc = json.loads((FIXTURES / "missing/manifest.json").read_bytes())
        state = doc["state"]
        state["decisions"].append(dict(id="new", text="另一口径", status="confirmed",
                                       source="合成", conflicts=["metric"]))
        state["tasks"][0]["decisions"] = []
        state["tasks"].append(dict(id="extra", text="需要工具", requires=[],
                                   decisions=[], capabilities=["unavailable"]))
        for field in ("conflicts", "supersedes"):
            with self.subTest(field=field):
                if field == "supersedes":
                    del state["decisions"][-1]["conflicts"]
                    state["decisions"][-1]["supersedes"] = "metric"
                raw = json.dumps(doc, ensure_ascii=False).encode()
                text = reader.render(raw)
                self.assertEqual(text, view.render(doc).encode())
                (self.tmp / "manifest.json").write_bytes(raw)
                (self.tmp / "HANDOFF.md").write_bytes(text)
                a = reader.read(raw, view_raw=text, operation="dry_run")
                b = core.examine(self.tmp, "dry_run")
                self.assertEqual(stable(a), stable(b))
                self.assertEqual(a["continuation"], "partial")


if __name__ == "__main__":
    unittest.main()
