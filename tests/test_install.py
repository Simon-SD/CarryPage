"""T18. Build, install, exercise and uninstall in disposable local directories."""

import base64
import csv
import ensurepip
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from carrypage import __version__
from tools import build_wheel


ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "tools/build_wheel.py"
WHEEL = f"carrypage-{__version__}-py3-none-any.whl"
INFO = f"carrypage-{__version__}.dist-info"
SOURCES = [f"carrypage/{module}.py" for module in build_wheel.MODULES] + ["LICENSE"]


class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="cp18 ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.assertNotIn(ROOT, self.base.parents)
        self.work = self.base / "work"
        self.work.mkdir()
        self.env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
        for key in ("TMP", "TEMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
            self.env[key] = str(self.base)
        self.env.update(PIP_CONFIG_FILE=os.devnull, PYTHONDONTWRITEBYTECODE="1",
                        PYTHONNOUSERSITE="1")

    def invoke(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.work, env=self.env, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=90)
        self.assertEqual(proc.returncode, status, (proc.stdout, proc.stderr))
        return proc.stdout

    def build(self, out, status=0):
        result = self.invoke(sys.executable, "-I", "-B", "-S", BUILDER, "--out", out,
                             status=status)
        if status == 0:
            data = (out / WHEEL).read_bytes()
            self.assertEqual(result.decode().strip(), f"{hashlib.sha256(data).hexdigest()}  {WHEEL}")
            return data
        self.assertEqual(result, b"")

    def source_tree(self):
        root = self.base / "src"
        (root / "carrypage").mkdir(parents=True)
        for name in SOURCES:
            shutil.copyfile(ROOT / name, root / name)
        return root

    def test_T18_reproducible_allowlist_and_record(self):
        first = self.build(self.base)
        root = self.source_tree()
        for name in (".env", "HANDOFF.md", "carrypage/private.py", "carrypage/local.json"):
            (root / name).write_bytes(b"synthetic-private-canary")
        reads = []
        original = Path.open

        def checked(path, *args, **kwargs):
            reads.append(path.relative_to(root).as_posix())
            self.assertIn(reads[-1], SOURCES)
            return original(path, *args, **kwargs)

        with (patch.object(Path, "open", checked),
              patch("os.scandir", side_effect=AssertionError("unexpected scan")),
              patch("os.listdir", side_effect=AssertionError("unexpected listing"))):
            name, digest = build_wheel.build(root, self.work)
        self.assertCountEqual(reads, SOURCES)
        self.assertEqual(name, WHEEL)
        self.assertEqual(digest, hashlib.sha256(first).hexdigest())
        self.assertEqual(first, (self.work / WHEEL).read_bytes())
        self.assertNotIn(b"synthetic-private-canary", first)
        with zipfile.ZipFile(io.BytesIO(first)) as wheel:
            members = [f"{INFO}/LICENSE" if n == "LICENSE" else n for n in SOURCES]
            members += [f"{INFO}/{n}" for n in ("METADATA", "WHEEL", "entry_points.txt", "RECORD")]
            self.assertEqual(len(members), 19)
            self.assertCountEqual(wheel.namelist(), members)
            self.assertEqual(wheel.read(f"{INFO}/LICENSE"), (ROOT / "LICENSE").read_bytes())
            rows = list(csv.reader(io.StringIO(wheel.read(f"{INFO}/RECORD").decode("ascii"))))
            self.assertCountEqual([row[0] for row in rows], members)
            self.assertEqual(rows[-1], [f"{INFO}/RECORD", "", ""])
            for member, checksum, length in rows[:-1]:
                data = wheel.read(member)
                sha = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
                self.assertEqual((checksum, length), ("sha256=" + sha, str(len(data))))

    def test_T18_reject_overwrite_and_bad_sources(self):
        target = self.work / WHEEL
        target.write_bytes(b"keep-existing")
        self.build(self.work, status=1)
        self.assertEqual(target.read_bytes(), b"keep-existing")
        self.assertEqual(list(self.work.iterdir()), [target])
        root = self.source_tree()
        # An unexpected version must not be executed, or become an archive path.
        (root / "carrypage/__init__.py").write_bytes(b'__version__ = "../wrong"\nraise SystemExit\n')
        with self.assertRaises(ValueError):
            build_wheel.build(root, self.work)
        self.assertEqual(list(self.work.iterdir()), [target])
        shutil.copyfile(ROOT / "carrypage/__init__.py", root / "carrypage/__init__.py")
        (root / "LICENSE").unlink()
        with self.assertRaises(FileNotFoundError):
            build_wheel.build(root, self.work)
        self.assertEqual(list(self.work.iterdir()), [target])

    def test_T18_linked_source_excluded(self):
        root = self.source_tree()
        try:
            (self.base / "neighbor").hardlink_to(root / "LICENSE")
        except PermissionError as exc:
            self.skipTest(f"hard link creation unavailable ({exc.errno})")
        with self.assertRaises(ValueError):
            build_wheel.build(root, self.work)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_T18_disposable_venv(self):
        venv = self.base / "env"
        # pip 24's Windows launcher fails if its interpreter path contains "#!".
        # Only move the disposable venv. The working directory stays outside ROOT.
        if os.name == "nt" and "#!" in str(venv):
            short = tempfile.TemporaryDirectory(prefix=".cp18 ", dir=ROOT)
            self.addCleanup(short.cleanup)
            venv = Path(short.name) / "env"
        scripts = venv / ("Scripts" if os.name == "nt" else "bin")
        python = scripts / ("python.exe" if os.name == "nt" else "python")
        command = scripts / ("carrypage.exe" if os.name == "nt" else "carrypage")
        self.env["PATH"] = str(scripts)
        self.build(self.base)
        # Execute the interpreter's bundled pip in place. This leaves site-packages
        # empty and avoids unpacking setuptools into long Windows temporary paths.
        self.invoke(sys.executable, "-I", "-B", "-m", "venv", "--without-pip", venv)
        isolated = [python, "-I", "-B"]
        bundle = Path(ensurepip.__file__).parent / "_bundled" / f"pip-{ensurepip.version()}-py3-none-any.whl"
        self.assertTrue(bundle.is_file(), "T18 needs CPython's bundled pip wheel")
        pip = isolated + [bundle / "pip", "--isolated", "--require-virtualenv", "--no-cache-dir",
                          "--disable-pip-version-check", "--no-input"]

        def absent():
            self.assertFalse(command.exists())
            self.assertIsNone(shutil.which("carrypage", path=str(scripts)))
            self.invoke(*isolated, "-c", """
import importlib.metadata, importlib.util, sys
assert sys.prefix != sys.base_prefix
assert importlib.util.find_spec("carrypage") is None
assert not list(importlib.metadata.distributions())
""")

        absent()
        self.invoke(*pip, "install", "--no-index", "--no-deps", "--no-compile", self.base / WHEEL)
        self.invoke(*isolated, "-c", """
from pathlib import Path
import carrypage, importlib.metadata, sys
assert Path(carrypage.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert carrypage.__version__ == importlib.metadata.version("carrypage") == sys.argv[1]
assert [d.name for d in importlib.metadata.distributions()] == ["carrypage"]
""", __version__)
        # Never depend on the source checkout, PATH lookup or the current directory.
        (self.work / "carrypage.py").write_text("raise SystemExit(71)\n", encoding="utf-8")
        files = ["carrypage.py"]
        for sample in ("missing", "copy", "reference"):
            files.extend([f"{sample}/manifest.json", f"{sample}/HANDOFF.md"])
        files.append("copy/assets/weekly.csv")
        for name in files[1:]:
            (self.work / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / "examples" / name, self.work / name)
        before = {n: (self.work / n).read_bytes() for n in files}
        self.assertEqual(self.invoke(command, "--version").decode().strip(), __version__)
        self.assertEqual(self.invoke(*isolated, "-m", "carrypage", "--version").decode().strip(),
                         __version__)
        for args, expected, resource in (
                (("inspect", "copy"), "partial", "unchecked"),
                (("receive", "missing", "--dry-run"), "partial", "missing"),
                (("verify", "copy"), "ready", "verified"),
                (("verify", "reference"), "partial", "denied")):
            receipt = json.loads(self.invoke(command, *args, "--json"))
            self.assertEqual(receipt["continuation"], expected)
            self.assertEqual(receipt["resources"][0]["status"], resource)
            self.assertIs(receipt["executed"], False)

        self.check_cleanup(isolated, command)
        self.invoke(*pip, "uninstall", "-y", "carrypage")
        absent()
        self.assertEqual({p.relative_to(self.work).as_posix(): p.read_bytes()
                          for p in self.work.rglob("*") if p.is_file()}, before)

    def check_cleanup(self, isolated, command):
        # Leave just one synthetic, interrupted transaction in the private fixture.
        self.invoke(*isolated, "-c", """
import os
from pathlib import Path
from carrypage.atomic import stage
with stage(Path("unfinished")) as temp:
    (temp / "demo").write_bytes(b"discard")
    os._exit(42)
""", status=42)
        orphan, = self.work.glob(".carrypage-*.tmp")
        preview = json.loads(self.invoke(command, "cleanup", orphan, "--dry-run", "--json"))
        self.assertEqual(preview["bytes"], 7)
        self.assertIs(preview["executed"], False)
        denied = json.loads(self.invoke(command, "cleanup", orphan, "--json", status=3))
        self.assertEqual(denied["code"], "CONFIRMATION_REQUIRED")
        self.assertEqual((orphan / "payload/demo").read_bytes(), b"discard")
        # Trusted test code approves only the synthetic fixture through the installed library.
        self.invoke(*isolated, "-c", """
from pathlib import Path
import sys
from carrypage import atomic
path = Path(sys.argv[1])
meta = atomic.plan_cleanup(path, metadata_only=True)
assert meta.entries == ("payload", "payload/demo") and meta.size == 7
plan = atomic.plan_cleanup(path, expected=meta)
atomic.cleanup(plan)
""", orphan)
        self.assertFalse(orphan.exists())
