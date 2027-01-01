"""T10. Synthetic package, private policy and target live in distinct locations."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from carrypage import core, safeio
from carrypage.errors import CarryError
from carrypage.grants import MAX_POLICY, Policy


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class LocalGrants(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.package = core.load_package(shutil.copytree(EXAMPLES / "reference", self.base / "C"))
        self.item = self.package.doc["resources"][0]
        self.target = self.base / "data" / "门店.csv"
        self.target.parent.mkdir()
        shutil.copyfile(EXAMPLES / "copy" / "assets" / "weekly.csv", self.target)
        self.path = self.base / "policy.json"
        self.row = {
            "work_id": "weekly-report", "id": "weekly", "version": "2026-W51-approved",
            "ref": "reports/week51", "path": str(self.target), "bytes": 57,
            "sha256": self.item["sha256"], "actions": ["read"],
            "expires_at": "2031-01-01T00:00:00Z", "revoked": False,
        }
        self.now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.policy = Policy(self.path, clock=lambda: self.now)
        self.write()

    def write(self, *rows, **changes):
        data = {"format": "carrypage/local-policy/1",
                "grants": rows or [dict(self.row, **changes)]}
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def verify(self):
        return core.examine(self.package.root, "verify", resolver=self.policy)

    def assert_denied_without_probe(self):
        def observe_stat(original):
            def wrapped(path, *args, **kwargs):
                if isinstance(path, (str, bytes, os.PathLike)):
                    self.assertNotIn(self.target.name, os.fsdecode(path))
                return original(path, *args, **kwargs)
            return wrapped

        events = []
        with patch.object(safeio.sys, "audit", lambda *args: events.append(args)), \
                patch.object(os, "stat", observe_stat(os.stat)), \
                patch.object(os, "lstat", observe_stat(os.lstat)), \
                patch.object(os, "access", observe_stat(os.access)):
            result = self.verify()
        self.assertEqual(result["resources"][0]["status"], "denied")
        self.assertEqual(result["ready"], ["outline"])
        self.assertEqual(result["blocked"][0]["reason"], "denied")
        self.assertFalse(result["executed"])
        self.assertNotIn(str(self.base), str(result))
        self.assertNotIn(self.row["ref"], str(result))
        self.assertNotIn(("carrypage.open", str(self.target)), events)

    def test_T10_read_revoke_expire_and_replace(self):
        self.assertEqual(self.verify()["ready"], ["outline", "compute"])
        # Retain the same Policy instance to test that prior success cannot grant access.
        self.write(revoked=True)
        self.assert_denied_without_probe()
        self.write(expires_at="2030-01-01T00:00:00Z")
        self.assert_denied_without_probe()
        self.write()
        self.assertEqual(self.verify()["continuation"], "ready")
        with self.target.open("r+b") as handle:
            handle.write(b"X")
        with self.assertRaises(CarryError) as err:
            self.verify()
        self.assertEqual(err.exception.code, "INTEGRITY_FAILED")
        self.assertEqual(err.exception.details["blocked"][0]["reason"], "conflict")
        self.target.unlink()
        self.assertEqual(self.verify()["resources"][0]["status"], "missing")
        self.assertEqual({p.name for p in self.package.root.iterdir()}, {"HANDOFF.md", "manifest.json"})

    def test_untrusted_or_missing_policy(self):
        embedded = self.package.root / "assets" / "policy.json"
        embedded.parent.mkdir()
        shutil.copyfile(self.path, embedded)
        self.policy = Policy(embedded)
        with patch.object(safeio, "open_file", side_effect=AssertionError("embedded policy read")):
            with self.assertRaises(CarryError) as err:
                self.policy.fingerprint(self.package)
        self.assertEqual(err.exception.code, "ACCESS_DENIED")
        self.policy = Policy(self.path)
        self.path.unlink()
        self.assert_denied_without_probe()

    def test_duplicate_or_bad_grants(self):
        for change in ({"id": "other"}, {"version": "wrong"}, {"work_id": "different"},
                       {"ref": "reports/week52"}, {"bytes": 58}, {"sha256": "0" * 64},
                       {"actions": ["copy"]}, {"actions": ["read", "upload"]},
                       {"actions": [["read"]]}, {"actions": ["read", "read"]},
                       {"revoked": 0}, {"expires_at": "2031-02-29T00:00:00Z"},
                       {"expires_at": "2099-01-01"}, {"bytes": True}, {"sha256": []},
                       {"path": "../data"}, {"path": "https://example.invalid/a"},
                       {"path": str(self.base / ".." / self.target.name)}, {"extra": "action"}):
            with self.subTest(change=change):
                self.write(**change)
                self.assert_denied_without_probe()
        self.write(self.row, self.row)
        self.assert_denied_without_probe()
        self.write(self.row, dict(self.row, id="alias"))
        self.assert_denied_without_probe()
        self.path.write_bytes(b'{"grants":[],"grants":[]}')
        self.assert_denied_without_probe()
        self.path.write_bytes(b" " * (1024 * 1024 + 1))
        self.assert_denied_without_probe()

    def test_distinct_reference_and_copy_actions(self):
        copy = core.load_package(EXAMPLES / "copy")
        source = copy.doc["resources"][0]
        with self.assertRaises(CarryError) as err:
            self.policy.export_ref(copy, source)
        self.assertEqual(err.exception.code, "ACCESS_DENIED")
        self.write(actions=["read", "reference"])
        self.assertEqual(self.policy.export_ref(copy, source), self.row["ref"])
        self.assertEqual(self.policy.export_ref(self.package, self.item), self.row["ref"])
        with self.assertRaises(CarryError) as err:
            with self.policy.copy(self.package, self.item):
                self.fail("reference permission expanded to copy")
        self.assertEqual(err.exception.code, "ACCESS_DENIED")
        self.write(actions=["read", "copy"])
        with self.policy.copy(self.package, self.item) as stream:
            core.stream_checked(stream, self.item)
        with self.assertRaises(CarryError):
            self.policy.export_ref(self.package, self.item)

    def test_expiry_and_concurrent_revocation_stop_read(self):
        with self.assertRaises(CarryError) as err:
            with self.policy(self.package, self.item) as stream:
                self.assertEqual(stream.read(1), b"s")
                self.write(revoked=True)
                stream.read(1)
                self.fail("read after revocation")
        self.assertEqual(err.exception.code, "ACCESS_DENIED")
        self.write()
        with self.assertRaises(CarryError) as err:
            with self.policy(self.package, self.item) as stream:
                core.stream_checked(stream, self.item)
                self.now = self.now.replace(year=2031)
        self.assertEqual(err.exception.code, "ACCESS_DENIED")

    def test_fingerprint_binds_original_policy_bytes(self):
        old = self.policy.fingerprint(self.package)
        self.assertEqual(old, hashlib.sha256(self.path.read_bytes()).hexdigest())
        with self.path.open("ab") as handle:
            handle.write(b"\n")
        self.assertNotEqual(old, self.policy.fingerprint(self.package))
        self.policy = Policy(self.path, expected=old, clock=lambda: self.now)
        self.assert_denied_without_probe()

    def test_recheck_never_opens_target(self):
        self.target.unlink()
        self.policy.authorize(self.package, self.item, "read")
        for action in ("copy", "reference", "upload"):
            with self.assertRaises(CarryError) as err:
                self.policy.authorize(self.package, self.item, action)
            self.assertEqual(err.exception.code, "ACCESS_DENIED")
        self.write(revoked=True)
        with self.assertRaises(CarryError):
            self.policy.authorize(self.package, self.item, "read")

    def test_policy_size_boundary(self):
        self.path.write_bytes(self.path.read_bytes().ljust(MAX_POLICY))
        self.assertEqual(self.verify()["continuation"], "ready")
        with self.path.open("ab") as f:
            f.write(b" ")
        self.assert_denied_without_probe()

    def test_inspect_skips_policy(self):
        with patch.object(self.policy, "_raw", side_effect=AssertionError("policy read")):
            result = core.examine(self.package.root, "inspect", resolver=self.policy)
        self.assertEqual(result["resources"][0]["status"], "unchecked")
