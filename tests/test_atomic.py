"""T09, T13 and T15. Only synthetic, private temporary trees are used."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import errno
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from carrypage import atomic
from carrypage.errors import CarryError


class Publication(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.out = self.base / "snapshot"
        self.canary = self.base / "keep"
        self.canary.write_bytes(b"synthetic-neighbor")

    def tearDown(self):
        self.assertEqual(self.canary.read_bytes(), b"synthetic-neighbor")

    def _crash(self):
        # Exit without normal cleanup. The child's kernel handles must go away.
        code = """
from pathlib import Path
import os, sys
from carrypage.atomic import stage
with stage(Path(sys.argv[1])) as temp:
    (temp / 'assets').mkdir()
    (temp / 'assets' / 'weekly.csv').write_bytes(b'synthetic')
    os._exit(42)
"""
        proc = subprocess.run([sys.executable, "-B", "-S", "-c", code, str(self.out)],
                              capture_output=True, cwd=Path(__file__).resolve().parents[1],
                              timeout=20)
        self.assertEqual(proc.returncode, 42, proc.stderr)
        self.assertFalse(self.out.exists())
        paths = list(self.base.glob(".carrypage-*.tmp"))
        self.assertEqual(len(paths), 1)
        return paths[0]

    def test_T09_complete_and_no_overwrite(self):
        with atomic.stage(self.out) as temp:
            self.assertFalse(self.out.exists())
            if os.name != "nt":
                self.assertEqual(temp.stat().st_mode & 0o777, 0o700)
            (temp / "HANDOFF.md").write_bytes(b"synthetic")
            with self.assertRaises(CarryError) as error:
                atomic.plan_cleanup(temp.parent)
            self.assertEqual(error.exception.code, "ACCESS_DENIED")
        self.assertEqual((self.out / "HANDOFF.md").read_bytes(), b"synthetic")
        for dest in (self.out, self.canary):
            with self.assertRaises(CarryError) as error:
                with atomic.stage(dest):
                    self.fail("an occupied target was admitted")
            self.assertEqual(error.exception.code, "OUTPUT_EXISTS")
        self.assertEqual(set(self.base.iterdir()), {self.out, self.canary})

    @unittest.skipUnless(os.name == "nt", "Windows protected DACL")
    def test_windows_private_directory_and_inherited_file(self):
        import ctypes as ct
        from ctypes import wintypes as wt

        security = ct.WinDLL("advapi32", use_last_error=True)
        query = security.GetNamedSecurityInfoW
        query.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD] + [wt.LPVOID] * 5
        convert = security.ConvertSecurityDescriptorToStringSecurityDescriptorW
        convert.argtypes = [wt.LPVOID, wt.DWORD, wt.DWORD, wt.LPVOID, wt.LPVOID]

        def dacl(path):
            sd = wt.LPVOID()
            text = wt.LPVOID()
            try:
                self.assertEqual(query(str(path), 1, 4, None, None, None, None, ct.byref(sd)), 0)
                self.assertTrue(convert(sd, 1, 4, ct.byref(text), None))
                return ct.wstring_at(text.value)
            finally:
                ct.windll.kernel32.LocalFree(sd)
                ct.windll.kernel32.LocalFree(text)

        with atomic.stage(self.out) as temp:
            (temp / "data").write_bytes(b"synthetic")
            self.assertEqual(dacl(temp.parent), "D:P(A;OICI;FA;;;OW)")
            self.assertEqual(dacl(temp), "D:P(A;OICI;FA;;;OW)")
        self.assertEqual(dacl(self.out), "D:P(A;OICI;FA;;;OW)")
        self.assertEqual(dacl(self.out / "data"), "D:(A;ID;FA;;;OW)")

    def test_T09_race_with_empty_target(self):
        # POSIX rename() can replace even an existing directory when empty.
        with self.assertRaises(CarryError) as error:
            with atomic.stage(self.out) as temp:
                (temp / "new").write_bytes(b"synthetic")
                self.out.mkdir()
                ident = self.out.stat().st_ino
        self.assertEqual(error.exception.code, "OUTPUT_EXISTS")
        self.assertEqual(self.out.stat().st_ino, ident)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(set(self.base.iterdir()), {self.out, self.canary})

    def test_T09_concurrent_only_one_publication(self):
        barrier = threading.Barrier(4, timeout=10)

        def write(index):
            try:
                with atomic.stage(self.out) as temp:
                    (temp / "data").write_bytes(bytes([index]))
                    barrier.wait()
                return index
            except CarryError as exc:
                self.assertEqual(exc.code, "OUTPUT_EXISTS")
                return None

        with ThreadPoolExecutor(4) as pool:
            winners = [i for i in pool.map(write, range(4)) if i is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual((self.out / "data").read_bytes(), bytes(winners))
        self.assertEqual(set(self.base.iterdir()), {self.out, self.canary})

    def test_T13_interruption_and_simulated_disk_full(self):
        for failure in (KeyboardInterrupt(), OSError(errno.ENOSPC, "synthetic")):
            with self.assertRaises(type(failure)):
                with atomic.stage(self.out) as temp:
                    (temp / "assets").mkdir()
                    (temp / "assets" / "data").write_bytes(b"partial")
                    raise failure
            self.assertEqual(list(self.base.iterdir()), [self.canary])
        with patch.object(atomic, "_publish", side_effect=OSError(errno.ENOSPC, "synthetic")):
            with self.assertRaises(OSError):
                with atomic.stage(self.out) as temp:
                    (temp / "data").write_bytes(b"partial")
        self.assertEqual(list(self.base.iterdir()), [self.canary])

    def test_T13_real_process_exit_then_explicit_recovery(self):
        path = self._crash()
        plan = atomic.plan_cleanup(path)
        self.assertEqual(plan.size, 9)
        self.assertIn("payload/assets/weekly.csv", plan.entries)
        with atomic.stage(self.out) as temp:
            (temp / "data").write_bytes(b"replacement")
        self.assertTrue(path.is_dir())
        atomic.cleanup(plan)
        self.assertEqual((self.out / "data").read_bytes(), b"replacement")
        self.assertEqual(set(self.base.iterdir()), {self.out, self.canary})

    def test_T15_changed_or_forged_cleanup(self):
        path = self._crash()
        plan = atomic.plan_cleanup(path)
        for forged in (replace(plan, path=self.base), replace(plan, entries=("../keep",))):
            with self.assertRaises(CarryError):
                atomic.cleanup(forged)
        target = path / "payload/assets/weekly.csv"
        target.write_bytes(b"modified")
        with self.assertRaises(CarryError) as error:
            atomic.cleanup(plan)
        self.assertEqual(error.exception.code, "PLAN_CHANGED")
        self.assertEqual(target.read_bytes(), b"modified")
        other = self.base / (".carrypage-" + "a" * 32 + ".tmp")
        other.mkdir()
        (other / ".pending").write_bytes((path / ".pending").read_bytes())
        with self.assertRaises(CarryError) as error:
            atomic.plan_cleanup(other)
        self.assertEqual(error.exception.code, "UNSAFE_PATH")
        self.assertTrue(other.exists())

    def test_T15_preview_only_and_change_between_permissions(self):
        path = self._crash()
        with patch.object(atomic, "_bind_contents", side_effect=AssertionError("body read")):
            meta = atomic.plan_cleanup(path, metadata_only=True)
            with self.assertRaises(CarryError) as error:
                atomic.cleanup(meta)
            self.assertEqual(error.exception.code, "CONFIRMATION_REQUIRED")
            new = path / "payload" / "added"
            new.write_bytes(b"synthetic")
            with self.assertRaises(CarryError) as error:
                atomic.plan_cleanup(path, expected=meta)
            self.assertEqual(error.exception.code, "PLAN_CHANGED")
        self.assertEqual(new.read_bytes(), b"synthetic")
        meta = atomic.plan_cleanup(path, metadata_only=True)
        plan = atomic.plan_cleanup(path, expected=meta)
        self.assertNotEqual(meta.digest, plan.digest)
        old = new.stat()
        new.write_bytes(b"Synthetic")
        os.utime(new, ns=(old.st_atime_ns, old.st_mtime_ns))
        with self.assertRaises(CarryError) as error:
            atomic.cleanup(plan)
        self.assertEqual(error.exception.code, "PLAN_CHANGED")
        self.assertEqual(new.read_bytes(), b"Synthetic")

    def test_T15_oversized_cleanup_rejected_before_hash(self):
        path = self._crash()
        with patch.object(atomic, "_MAX_BYTES", 8):
            with self.assertRaises(CarryError) as error:
                atomic.plan_cleanup(path, metadata_only=True)
        self.assertEqual(error.exception.code, "LIMIT_EXCEEDED")
        self.assertTrue(path.exists())

    def test_T15_replaced_temporary_payload_rejected(self):
        path = self._crash()
        payload = path / "payload"
        payload.rename(self.base / "original")
        payload.mkdir()
        (payload / "unrelated").write_bytes(b"unrelated")
        with self.assertRaises(CarryError) as error:
            atomic.plan_cleanup(path)
        self.assertEqual(error.exception.code, "UNSAFE_PATH")
        self.assertEqual((payload / "unrelated").read_bytes(), b"unrelated")

    def test_T15_links_are_not_cleanup_candidates(self):
        path = self._crash()
        plan = atomic.plan_cleanup(path)
        leaf = path / "payload" / "link"
        try:
            leaf.symlink_to(self.canary)
        except OSError as exc:
            self.skipTest(f"symlink unavailable ({exc.errno})")
        with self.assertRaises(CarryError) as error:
            atomic.cleanup(plan)
        self.assertEqual(error.exception.code, "UNSAFE_PATH")
        self.assertTrue(leaf.is_symlink())
        self.assertTrue((path / "payload/assets/weekly.csv").exists())


if __name__ == "__main__":
    unittest.main()
