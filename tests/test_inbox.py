"""T12 and T14. Real processes, isolated inboxes and synthetic sources."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from carrypage import atomic, core, inbox, safeio
from carrypage.errors import CarryError
from carrypage.view import render

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def deliver(folder, source, key, domain="local", mode="normal", recheck=None):
    package = core.load_package(source)
    evidence = core.check(package, "dry_run")

    def populate(target):
        if mode == "replay":
            raise AssertionError("a retry tried to write another package")
        target = safeio.native(target)
        target.mkdir()
        (target / "manifest.json").write_bytes(package.raw)
        (target / "HANDOFF.md").write_bytes(render(package.doc).encode())
        for item in package.doc["resources"]:
            if item["mode"] == "copy":
                path = target / item["path"]
                path.parent.mkdir(exist_ok=True)
                shutil.copyfile(package.root / item["path"], path)
        if mode == "race":
            print("populate", flush=True)
            time.sleep(0.1)
        if mode == "interrupt":
            os._exit(21)

    return inbox.receive(folder, key, package, evidence, populate, domain=domain, recheck=recheck)


def worker():
    folder, source, mode = sys.argv[1:]
    if mode == "race":
        sys.stdin.read(1)
    receipt = deliver(Path(folder), Path(source), "demo", mode=mode)
    if mode == "lost":
        os._exit(22)
    print(json.dumps(receipt, sort_keys=True))


class InboxTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "isolated"
        self.folder.mkdir()
        self.source = shutil.copytree(EXAMPLES / "copy", self.root / "selected")

    def receive(self, key="demo", **kwargs):
        return deliver(self.folder, self.source, key, **kwargs)

    def worker_args(self, mode):
        return [sys.executable, "-B", "-c",
                "import sys;sys.path.insert(0,'tests');from test_inbox import worker;worker()",
                self.folder, self.source, mode]

    def change(self, **fields):
        path = self.source / "manifest.json"
        doc = json.loads(path.read_bytes())
        doc.update(fields)
        path.write_bytes(json.dumps(doc, ensure_ascii=False).encode())
        (self.source / "HANDOFF.md").write_bytes(render(doc).encode())

    def test_t12_atomic_repeat_boundaries_and_id_conflict(self):
        (self.source / "receipt.json").write_bytes(b"spoofed")
        first = self.receive()
        self.assertEqual(first["delivery"], "received")
        self.assertFalse(first["executed"])
        stored = self.folder / first["package_path"]
        self.assertFalse((stored / "receipt.json").exists())
        self.assertEqual(first, json.loads((stored.parent / "receipt.json").read_bytes()))
        self.assertNotIn(str(self.root), json.dumps(first))
        before = {p: p.stat().st_mtime_ns for p in self.folder.rglob("*")}
        self.assertEqual(self.receive(mode="replay"), first)
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.folder.rglob("*")})
        self.change(revision="alternative")
        with self.assertRaises(CarryError) as failure:
            self.receive()
        self.assertEqual(failure.exception.code, "DELIVERY_CONFLICT")
        self.assertNotEqual(self.receive(domain="another")["package_path"], first["package_path"])
        self.assertNotEqual(self.receive(key="DEMO")["package_path"], first["package_path"])

    def test_t12_process_race(self):
        processes = [subprocess.Popen(self.worker_args("race"), cwd=ROOT, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for _ in range(4)]
        try:
            for proc in processes:
                proc.stdin.write(b"x")
                proc.stdin.flush()
            runs = [proc.communicate(timeout=20) for proc in processes]
        finally:
            for proc in processes:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
        self.assertEqual([p.returncode for p in processes], [0] * 4, runs)
        lines = [out.splitlines() for out, err in runs]
        self.assertEqual(sum(b"populate" in result for result in lines), 1)
        self.assertEqual(len({result[-1] for result in lines}), 1)
        self.assertEqual(len(list(self.folder.rglob("receipt.json"))), 1)

    def test_t12_t13_crash_before_publication_and_lost_response(self):
        first = subprocess.run(self.worker_args("interrupt"), cwd=ROOT, timeout=20)
        self.assertEqual(first.returncode, 21)
        self.assertEqual(list(self.folder.glob("cp-*/d-*/receipt.json")), [])
        stale, = self.folder.glob("cp-*/.carrypage-*.tmp")
        second = subprocess.run(self.worker_args("lost"), cwd=ROOT, timeout=20)
        self.assertEqual(second.returncode, 22)
        saved = self.receive(mode="replay")
        atomic.cleanup(atomic.plan_cleanup(stale))
        self.assertEqual(self.receive(mode="replay"), saved)
        self.assertEqual(len(list(self.folder.rglob("receipt.json"))), 1)

    def test_t12_corruption_never_acknowledged(self):
        for name in ("commit.json", "receipt.json", "package/assets/weekly.csv",
                     "package/manifest.json", "package/HANDOFF.md"):
            with self.subTest(name=name):
                stored = self.folder / self.receive()["package_path"]
                path = stored.parent / name
                original = path.read_bytes()
                path.write_bytes(b"{}")
                with self.assertRaises(CarryError):
                    self.receive(mode="replay")
                path.write_bytes(original)

    def test_t11_t12_revocation_prevents_publication_and_replay(self):
        def revoked():
            raise CarryError("PLAN_CHANGED")

        with self.assertRaises(CarryError) as failure:
            self.receive(recheck=revoked)
        self.assertEqual(failure.exception.code, "PLAN_CHANGED")
        self.assertEqual(list(self.folder.rglob("receipt.json")), [])
        original = self.receive()
        with self.assertRaises(CarryError) as failure:
            self.receive(recheck=revoked, mode="replay")
        self.assertEqual(failure.exception.code, "PLAN_CHANGED")
        self.assertEqual(self.receive(mode="replay"), original)

    def test_t12_unsafe_or_missing_lock_never_replaced(self):
        stored = self.folder / self.receive()["package_path"]
        lock = stored.parent.parent / "lock"
        lock.write_bytes(b"unrelated")
        with self.assertRaises(CarryError):
            self.receive()
        self.assertEqual(lock.read_bytes(), b"unrelated")
        lock.unlink()
        with self.assertRaises(CarryError):
            self.receive("second")
        self.assertFalse(lock.exists())

    def test_t12_many_dependencies_replay_a_large_receipt(self):
        resources = [{"id": "w" * 63 + str(i), "version": "v" * 128,
                      "mode": "missing", "media_type": "text/csv"} for i in range(4)]
        state = core.load_package(self.source).doc["state"]
        state["tasks"] = [{"id": "t" * 60 + str(i), "text": "count",
                           "requires": [r["id"] for r in resources]} for i in range(1024)]
        self.change(state=state, resources=resources)
        saved = self.receive()
        path = self.folder / saved["package_path"]
        self.assertGreater((path.parent / "receipt.json").stat().st_size, 1 << 20)
        self.assertEqual(len(saved["evidence"]["blocked"]), 4096)
        self.assertEqual(self.receive(mode="replay"), saved)

    def test_t14_revision_conflict_and_branches(self):
        left = self.receive()
        self.assertEqual(left["parent_status"], "unchecked")
        self.change(extensions={"note": "synthetic"})
        with self.assertRaises(CarryError) as failure:
            self.receive("diverged")
        self.assertEqual(failure.exception.code, "REVISION_CONFLICT")
        self.assertEqual(failure.exception.details["changes"], ["extensions"])
        base = deliver(self.folder, EXAMPLES / "missing", "draft")
        self.assertEqual(base["parent_status"], "none")
        right = deliver(self.folder, EXAMPLES / "reference", "other")
        self.assertEqual(right["parent_status"], "present")
        self.assertEqual(right["branches"], [{
            "revision": left["revision"], "manifest_sha256": left["manifest_sha256"],
            "changes": ["state.coverage", "resources"],
        }])
        self.assertEqual(right["evidence"]["resources"][0]["status"], "denied")
        for receipt in (left, right, base):
            stored = self.folder / receipt["package_path"]
            self.assertEqual(core.load_package(stored).digest, receipt["manifest_sha256"])

    def test_t14_parent_cycle(self):
        self.receive()
        self.change(revision="draft", parent="with-data")
        with self.assertRaises(CarryError) as failure:
            self.receive("loop")
        self.assertEqual(failure.exception.code, "REVISION_CONFLICT")

    def test_ids_and_overlapping_roots_rejected_before_write(self):
        for value in ("../other", "D:drive", "aux", "1/2", ""):
            with self.assertRaises(CarryError):
                self.receive(value)
            with self.assertRaises(CarryError):
                self.receive(domain=value)
        for folder in (self.root, self.source, self.source / "assets"):
            with self.assertRaises(CarryError):
                deliver(folder, self.source, "item")
        self.assertEqual(list(self.root.rglob("cp-*")), [])


if __name__ == "__main__":
    unittest.main()
