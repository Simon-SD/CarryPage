"""M2 integration tests using synthetic files. The SDK approvals are simulated."""

import json
import os
from dataclasses import replace
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from carrypage import safeio
from carrypage.core import examine, load_package
from carrypage.errors import CarryError
from carrypage.local import commit, plan_export, plan_receive


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples"
ASSET = "assets/weekly.csv"
METADATA = ["HANDOFF.md", "manifest.json"]


def files(path):
    return sorted(p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file())


def simulated_commit(plan):
    return commit(plan, approve=lambda pending: plan == pending)


class LocalFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.inbox = self.base / "inbox"
        self.inbox.mkdir()
        self.source = shutil.copytree(FIXTURES / "copy", self.base / "copy")
        self.out = self.base / "snapshot"
        self.policy = self.base / "policy.json"

    def grant(self, **overrides):
        item = json.loads((FIXTURES / "reference/manifest.json").read_bytes())["resources"][0]
        entry = {k: item[k] for k in ("id", "version", "ref", "bytes", "sha256")}
        entry.update(work_id="weekly-report", path=str(self.source / ASSET),
                     actions=["read", "reference", "copy"],
                     expires_at="2099-01-01T00:00:00Z", revoked=False)
        entry.update(overrides)
        data = {"format": "carrypage/local-policy/1", "grants": [entry]}
        self.policy.write_bytes(json.dumps(data).encode())

    def run_child(self, *args, status=0):
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
        env.update({k: str(self.base) for k in ("TEMP", "TMP", "TMPDIR")})
        result = subprocess.run([sys.executable, "-B", "-S", *args], env=env, cwd=ROOT,
                                capture_output=True, timeout=20, input=b"yes\napprove\n")
        self.assertEqual(result.returncode, status, (result.stdout, result.stderr))
        self.assertNotIn(self.base.name.encode(), result.stdout + result.stderr)
        return json.loads(result.stdout.decode("utf-8"))

    def test_T09_copy_is_independent_and_refuses_existing_output(self):
        with tempfile.TemporaryDirectory(dir=self.base) as temp:
            source = shutil.copytree(self.source, Path(temp) / "input")
            (source / "assets/private-key.txt").write_bytes(b"SYNTHETIC-EXCLUDED")
            plan = plan_export(source, self.out, mode="copy")
            self.assertFalse(self.out.exists())
            result = simulated_commit(plan)
        self.assertFalse(source.exists())
        self.assertEqual(result["delivery"], "exported")
        self.assertEqual(result["completeness"], "full")
        self.assertIs(result["executed"], False)
        self.assertEqual(files(self.out), sorted(METADATA + [ASSET]))
        self.assertEqual(examine(self.out, "verify")["ready"], ["outline", "compute"])
        self.assertEqual((self.out / ASSET).read_bytes(), (FIXTURES / "copy" / ASSET).read_bytes())
        existing = self.out / "keep.txt"
        existing.write_bytes(b"untouched")
        with self.assertRaises(CarryError) as error:
            simulated_commit(plan_export(self.source, self.out, mode="copy"))
        self.assertEqual(error.exception.code, "OUTPUT_EXISTS")
        self.assertEqual(existing.read_bytes(), b"untouched")

    def test_T09_missing_requires_explicit_partial(self):
        with self.assertRaises(CarryError) as error:
            simulated_commit(plan_export(FIXTURES / "missing", self.out, mode="copy"))
        self.assertEqual(error.exception.code, "INCOMPLETE_PACKAGE")
        self.assertFalse(self.out.exists())
        result = simulated_commit(plan_export(FIXTURES / "missing", self.out,
                                              mode="copy", allow_partial=True))
        self.assertEqual(result["completeness"], "partial")
        self.assertEqual(files(self.out), METADATA)
        self.assertEqual(examine(self.out, "verify")["blocked"][0]["reason"], "missing")

    def test_T09_partial_cannot_hide_broken_or_absent_copy(self):
        asset = self.source / ASSET
        asset.write_bytes(b"X" * 57)
        for reason in ("INTEGRITY_FAILED", "INCOMPLETE_PACKAGE"):
            with self.subTest(reason=reason):
                if reason == "INCOMPLETE_PACKAGE":
                    asset.unlink()
                with self.assertRaises(CarryError) as error:
                    simulated_commit(plan_export(self.source, self.out, mode="copy",
                                                 allow_partial=True))
                self.assertEqual(error.exception.code, reason)
                self.assertFalse(self.out.exists())

    def test_T10_reference_round_trip_requires_separate_grant_to_copy(self):
        with self.assertRaises(CarryError) as error:
            simulated_commit(plan_export(self.source, self.out, mode="reference"))
        self.assertEqual(error.exception.code, "ACCESS_DENIED")
        self.assertFalse(self.out.exists())
        self.grant(actions=["read", "reference"])
        simulated_commit(plan_export(self.source, self.out, mode="reference", policy=self.policy))
        self.assertEqual(files(self.out), METADATA)
        package = load_package(self.out)
        self.assertEqual(package.doc["parent"], "with-data")
        self.assertNotEqual(package.doc["revision"], "with-data")
        self.assertEqual(package.doc["resources"][0]["ref"], "reports/week51")
        self.assertNotIn(self.base.name.encode(), package.raw + package.view)
        self.assertEqual(examine(self.out, "verify")["blocked"][0]["reason"], "denied")
        result = self.run_child("-m", "carrypage", "verify", self.out,
                                "--policy", self.policy, "--json")
        self.assertEqual(result["continuation"], "ready")
        received = simulated_commit(plan_receive(self.out, self.inbox, "ref-01", policy=self.policy))
        delivered = self.inbox / received["package_path"]
        self.assertTrue(delivered.resolve().is_relative_to(self.inbox.resolve()))
        self.assertEqual(files(delivered), METADATA)
        target = self.base / "converted"
        with self.assertRaises(CarryError) as error:
            simulated_commit(plan_export(delivered, target, mode="copy", policy=self.policy))
        self.assertEqual(error.exception.code, "ACCESS_DENIED")
        self.assertFalse(target.exists())
        self.grant()
        simulated_commit(plan_export(delivered, target, mode="copy", policy=self.policy))
        self.grant(revoked=True)
        self.assertEqual(examine(target, "verify")["continuation"], "ready")
        self.assertEqual(load_package(target).doc["parent"], package.doc["revision"])

    def test_T11_cancel_or_model_text_does_not_approve(self):
        receiving = plan_receive(self.source, self.inbox, "unapproved")
        with self.assertRaises(CarryError) as error:
            commit(receiving)
        self.assertEqual(error.exception.code, "CONFIRMATION_REQUIRED")
        self.assertEqual(list(self.inbox.iterdir()), [])
        for reply in (False, "yes", 1):
            with self.subTest(reply=reply):
                plan = plan_export(self.source, self.out, mode="copy")
                with self.assertRaises(CarryError) as error:
                    commit(plan, approve=lambda _: reply)
                self.assertEqual(error.exception.code, "CANCELLED")
                self.assertFalse(self.out.exists())

    def test_T11_stale_preview_stops_before_asset_access(self):
        preview = examine(self.source, "inspect")["manifest_sha256"], None
        manifest = self.source / "manifest.json"
        manifest.write_bytes(manifest.read_bytes() + b"\n")
        with patch.object(safeio, "open_file", wraps=safeio.open_file) as observed:
            with self.assertRaises(CarryError) as error:
                plan_receive(self.source, self.inbox, "stale", preview=preview)
        self.assertEqual(error.exception.code, "PLAN_CHANGED")
        self.assertEqual([call.args[1] for call in observed.call_args_list],
                         ["manifest.json", "HANDOFF.md"])
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_T11_change_during_confirmation(self):
        for relative in (ASSET, "manifest.json", "HANDOFF.md"):
            with self.subTest(relative=relative):
                path = self.source / relative
                original = path.read_bytes()
                changed = b"X" + original[1:] if relative == ASSET else original + b" "
                plan = plan_export(self.source, self.out, mode="copy")

                def approve(_):
                    path.write_bytes(changed)
                    return True

                with self.assertRaises(CarryError) as error:
                    commit(plan, approve=approve)
                self.assertEqual(error.exception.code, "PLAN_CHANGED")
                self.assertFalse(self.out.exists())
                path.write_bytes(original)

    def test_T11_output_parent_replaced(self):
        parent = self.base / "destination"
        parent.mkdir()
        plan = plan_export(self.source, parent / "snapshot", mode="copy")
        old = parent.rename(self.base / "old")
        parent.mkdir()
        with self.assertRaises(CarryError) as error:
            simulated_commit(plan)
        self.assertEqual(error.exception.code, "PLAN_CHANGED")
        self.assertEqual(list(old.iterdir()), [])
        self.assertEqual(list(parent.iterdir()), [])

    def test_T11_changed_fields_and_expiration_invalidate_approval(self):
        plan = plan_export(self.source, self.out, mode="copy")
        alternate = self.base / "different"
        for field in ({"destination": alternate}, {"mode": "reference"},
                      {"allow_partial": True}, {"operation": "receive"}):
            with self.subTest(change=list(field)):
                with self.assertRaises(CarryError) as error:
                    simulated_commit(replace(plan, **field))
                self.assertEqual(error.exception.code, "PLAN_CHANGED")
        with patch("carrypage.local.time.monotonic", return_value=plan.expires):
            with self.assertRaises(CarryError) as error:
                simulated_commit(plan)
            self.assertEqual(error.exception.code, "PLAN_CHANGED")
        self.assertFalse(self.out.exists())
        self.assertFalse(alternate.exists())

    def test_T11_grant_replaced_or_revoked(self):
        replacement = shutil.copyfile(self.source / ASSET, self.base / "same.csv")
        for updated in ({"revoked": True}, {"path": str(replacement)}):
            with self.subTest(change=list(updated)):
                self.grant()
                plan = plan_export(self.source, self.out, mode="reference", policy=self.policy)
                self.grant(**updated)
                with self.assertRaises(CarryError) as error:
                    simulated_commit(plan)
                self.assertEqual(error.exception.code, "PLAN_CHANGED")
                self.assertFalse(self.out.exists())

    def test_T11_noninteractive_cli_never_accepts_unbound_input(self):
        for operation in (["export", self.source, "--mode", "copy", "--out", self.out],
                          ["receive", self.source, "--inbox", self.inbox, "--delivery-id", "d1"]):
            with self.subTest(operation=operation[0]):
                result = self.run_child("-m", "carrypage", *operation, "--json", status=3)
                self.assertEqual(result["code"], "CONFIRMATION_REQUIRED")
                result = self.run_child("-m", "carrypage", *operation, "--yes", "--json", status=2)
                self.assertEqual(result["code"], "INVALID_ARGUMENT")
                self.assertFalse(self.out.exists())
                self.assertEqual(list(self.inbox.iterdir()), [])

    def test_T12_receive_idempotent_and_scoped(self):
        with self.assertRaises(CarryError):
            simulated_commit(plan_receive(self.source, self.source / "assets", "in-place"))
        self.assertEqual(files(self.source), sorted(METADATA + [ASSET]))
        first = simulated_commit(plan_receive(self.source, self.inbox, "demo-001"))
        stored = {p: p.stat().st_mtime_ns for p in self.inbox.rglob("*") if p.is_file()}
        again = simulated_commit(plan_receive(self.source, self.inbox, "demo-001"))
        self.assertEqual(first, again)
        self.assertEqual(first["delivery"], "received")
        self.assertIs(first["executed"], False)
        self.assertEqual(stored, {p: p.stat().st_mtime_ns
                                  for p in self.inbox.rglob("*") if p.is_file()})

    def test_T15_offline_export_receive_verify(self):
        result = self.run_child(ROOT / "tests/probe_local.py")
        self.assertEqual(result["attempts"], [])
        self.assertGreaterEqual(result["asset_opens"], 3)
        self.assertEqual(result["steps"], ["exported", "received", "ready"])
        self.assertEqual(result["executed"], [False, False, False])
        self.assertEqual(result["files"], sorted(METADATA + [ASSET]))

    def test_T15_deep_local_destination(self):
        # The selected directories are ordinary length. The private transaction
        # and published attachment paths grow past Windows' legacy 260 limit.
        # The stdlib cleanup must also be able to address the deep tree.
        deep = tempfile.TemporaryDirectory(dir=safeio.native(self.base))
        self.addCleanup(deep.cleanup)
        root = self.base / Path(deep.name).name
        while len(str(root)) < 188:
            root /= "abcdefghijklmnop"
        root.mkdir(parents=True, mode=0o700)
        inbox = root / "inbox"
        inbox.mkdir(mode=0o700)
        out = root / "snapshot"
        simulated_commit(plan_export(self.source, out, mode="copy"))
        received = simulated_commit(plan_receive(out, inbox, "deep"))
        package = inbox / received["package_path"]
        self.assertGreater(len(str(package / ASSET)), 260)
        self.assertEqual(examine(package, "verify")["continuation"], "ready")
        self.assertIs(received["executed"], False)
        self.assertEqual(simulated_commit(plan_receive(out, inbox, "deep")), received)


if __name__ == "__main__":
    unittest.main()
