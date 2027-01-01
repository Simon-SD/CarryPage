"""Synthetic local inputs only. Reparse creation can need a different token."""

from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from carrypage import safeio
from carrypage.errors import CarryError


class LocalFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.package = self.tmp / "输入"
        self.assets = self.package / "assets"
        self.assets.mkdir(parents=True)
        self.data = self.assets / "周报.csv"
        self.data.write_bytes(b"a,b\n1,2\n")
        self.outside = self.tmp / "excluded"
        self.outside.mkdir()
        self.private = self.outside / "data"
        self.private.write_bytes(b"excluded synthetic fixture")

    def refused(self, root, relative, code="UNSAFE_PATH"):
        with self.assertRaises(CarryError) as failure:
            with safeio.open_file(root, relative):
                self.fail("Rejected paths must not yield a stream")
        self.assertEqual(failure.exception.code, code)
        self.assertNotIn(str(self.tmp), str(failure.exception.as_dict()))

    def test_selection_and_unbuffered_reads(self):
        events = []
        with patch.object(safeio.sys, "audit", lambda *args: events.append(args)):
            with safeio.guard_dir(self.package) as root:
                self.assertEqual(root, self.package)
                with safeio.open_file(root, "assets/周报.csv") as f:
                    self.assertEqual(f.read(1), b"a")
                    self.assertEqual(os.lseek(f.fileno(), 0, os.SEEK_CUR), 1)
                    self.assertFalse(f.writable())
                    self.assertEqual(f.read(7), b",b\n1,2\n")
                self.assertTrue(f.closed)
        self.assertEqual([e for e in events if e[0] == "carrypage.open"],
                         [("carrypage.open", str(self.data))])

    def test_no_dangerous_names_even_before_directory_access(self):
        cases = ("", "a/", "./a", "../excluded/data", "a/../b", "assets//a", "/a", "\\a",
                 "C:x", "A:\\x", "C:/x", "//server/share/path", r"\\.\COM1", r"a\b",
                 "x:y", "x::$DATA", "assets/name ", "x.", "a../b", "x *", "a?", "a|z",
                 "a\x00", "x\n", "NUL", "aux.txt", "COM¹", "con .txt", "Lpt9", "CONOUT$",
                 "PRN.csv", "bad\ud800", 7)
        with patch.object(safeio, "_pin", side_effect=AssertionError("filesystem accessed")):
            for value in cases:
                with self.subTest(relative=repr(value)):
                    self.refused(self.package, value)
            for root in (Path(".."), self.package / "..", Path("//server/share"),
                         Path("C:relative"), Path(r"\\?\C:\windows"), Path("NUL")):
                with self.subTest(root=str(root)):
                    self.refused(root, "x")

    def test_file_missing_is_not_an_unsafe_path(self):
        for name in ("unknown/data", "assets/missing"):
            with self.assertRaises(FileNotFoundError) as error:
                with safeio.open_file(self.package, name):
                    self.fail("Returned nonexistent file")
            self.assertFalse(error.exception.filename)

    def test_wrong_type_is_not_missing(self):
        self.refused(self.package, "assets")
        self.refused(self.package, "assets/周报.csv/child")

    def test_cleanup_after_caller_failure(self):
        with self.assertRaisesRegex(PermissionError, "downstream"):
            with safeio.open_file(self.assets, self.data.name):
                raise PermissionError("downstream")
        self.data.rename(self.data.with_name("unlocked"))
        self.assets.rename(self.package / "released")

    def test_guard_reuses_only_active_exact_root(self):
        with patch.object(safeio, "_pin", wraps=safeio._pin) as pin:
            with safeio.guard_dir(self.package):
                for _ in range(2):
                    with safeio.open_file(self.package, "assets/周报.csv") as f:
                        self.assertEqual(f.read(1), b"a")
                self.assertEqual(pin.call_count, 1)
                with safeio.guard_dir(self.assets):
                    self.assertEqual(pin.call_count, 2)
            with safeio.guard_dir(self.package):
                self.assertEqual(pin.call_count, 3)

    def test_read_guard_cannot_be_upgraded_implicitly(self):
        with safeio.guard_dir(self.package):
            with self.assertRaises(CarryError) as failure:
                with safeio.guard_dir(self.package, output=True):
                    self.fail("changed an active read guard")
            self.assertEqual(failure.exception.code, "ACCESS_DENIED")

    def test_native_path_validates_before_formatting(self):
        for path in (Path(".."), Path(r"\\?\C:\x"), Path(r"\\host\share"), Path("x:data")):
            with self.assertRaises(CarryError):
                safeio.native(path)
        if os.name != "nt":
            self.assertEqual(safeio.native(self.tmp), self.tmp)

    @unittest.skipUnless(os.name == "nt", "Windows extended-length path")
    def test_long_local_path(self):
        parent = self.tmp / ("a" * 145) / ("b" * 145)
        target = safeio.native(parent / "data")
        self.assertGreater(len(str(parent)), 260)
        self.assertTrue(str(target).startswith("\\\\?\\"))
        with safeio.guard_dir(self.tmp, output=True):
            target.parent.mkdir(parents=True)
            try:
                target.write_bytes(b"synthetic")
                with safeio.open_file(parent, "data") as f:
                    self.assertEqual(f.read(9), b"synthetic")
            finally:
                target.unlink(missing_ok=True)
                target.parent.rmdir()
                target.parent.parent.rmdir()

    @unittest.skipUnless(os.name == "nt", "Windows sharing")
    def test_publish_under_trusted_parent_with_nested_input(self):
        stage = self.tmp / "staging"
        stage.mkdir()
        payload = stage / "payload"
        payload.mkdir()
        target = self.tmp / "published"
        with patch.object(safeio, "_create", wraps=safeio._create) as create:
            with safeio.guard_dir(self.tmp, output=True):
                with safeio.guard_dir(self.package), safeio.guard_dir(stage):
                    with safeio.open_file(self.assets, self.data.name) as f:
                        with self.assertRaises(PermissionError):
                            self.tmp.rename(self.tmp.with_name(self.tmp.name + "-moved"))
                        with self.assertRaises(PermissionError):
                            self.data.write_bytes(b"replacement")
                        payload.rename(target)
                        self.assertEqual(f.read(8), b"a,b\n1,2\n")
        writes = [Path(call.args[0]).name for call in create.call_args_list if call.args[2] != 1]
        self.assertEqual(writes, [self.tmp.name])
        self.assertTrue(target.is_dir())

    def test_hard_link_to_excluded_file(self):
        try:
            os.link(self.private, self.assets / "linked")
        except OSError as e:
            self.skipTest(f"hard link unavailable ({e.errno})")
        self.refused(self.package, "assets/linked")

    def test_symlink_in_leaf_and_ancestor(self):
        try:
            (self.assets / "link").symlink_to(self.private)
            (self.package / "alias").symlink_to(self.outside, target_is_directory=True)
        except OSError as e:
            self.skipTest(f"symlink unavailable ({e.errno})")
        self.refused(self.package, "assets/link")
        self.refused(self.package, "alias/data")
        self.refused(self.package / "alias", "data")
        with self.assertRaises(CarryError) as error:
            with safeio.guard_dir(self.package / "alias"):
                self.fail("directory link must never be authorized")
        self.assertEqual(error.exception.code, "UNSAFE_PATH")

    @unittest.skipUnless(os.name == "nt", "Windows junction")
    def test_windows_junction(self):
        import _winapi
        try:
            _winapi.CreateJunction(str(self.outside), str(self.package / "alias"))
        except OSError as e:
            self.skipTest(f"junction unavailable ({e.errno})")
        self.refused(self.package, "alias/data")
        self.refused(self.package / "alias", "data")

    @unittest.skipUnless(os.name == "nt", "Windows drive API")
    def test_remote_drive_rejected_before_open(self):
        with patch.object(safeio, "_drive", return_value=4), \
                patch.object(safeio, "_create", side_effect=AssertionError("remote access")):
            self.refused(self.package, "data")

    @unittest.skipUnless(os.name == "nt", "Windows sharing")
    def test_pinned_directories_and_read_only_handle(self):
        with safeio.guard_dir(self.assets):
            with self.assertRaises(PermissionError):
                self.assets.rename(self.package / "moved")
        with safeio.open_file(self.package, "assets/周报.csv") as f:
            for path in (self.package, self.assets, self.data):
                with self.assertRaises(PermissionError):
                    path.rename(path.with_name("moved"))
            with self.assertRaises(PermissionError):
                self.data.write_bytes(b"replacement")
            self.assertEqual(f.read(8), b"a,b\n1,2\n")
        with self.data.open("ab"):
            self.refused(self.package, "assets/周报.csv", "ACCESS_DENIED")

    @unittest.skipUnless(os.name == "posix", "POSIX FIFO and bound directory")
    def test_fifo_and_parent_rename(self):
        os.mkfifo(self.assets / "fifo")
        self.refused(self.package, "assets/fifo")
        read_fd = safeio._read_fd

        def swap(parent, name):
            self.assets.rename(self.package / "detached")
            self.assets.symlink_to(self.outside, target_is_directory=True)
            return read_fd(parent, name)

        with patch.object(safeio, "_read_fd", swap):
            with safeio.open_file(self.package, "assets/周报.csv") as f:
                self.assertEqual(f.read(8), b"a,b\n1,2\n")
