"""Local pre-release checks for documentation and synthetic example paths."""

import re
import stat
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ReleaseTests(unittest.TestCase):
    def test_release_links(self):
        document = (ROOT / "RELEASE.md").read_text(encoding="utf-8")
        targets = re.findall(r"\]\(([^)]+)\)", document)
        self.assertTrue(targets)
        for target in targets:
            with self.subTest(target=target):
                path = (ROOT / target).resolve()
                self.assertTrue(path.is_relative_to(ROOT) and path.is_file())

    examples = {
        "text/HANDOFF.md",
        "relay/a.md",
        "relay/b.md",
        "missing/HANDOFF.md",
        "missing/manifest.json",
        "reference/HANDOFF.md",
        "reference/manifest.json",
        "copy/HANDOFF.md",
        "copy/manifest.json",
        "copy/assets/weekly.csv",
    }

    def check_inventory(self, root):
        pending = [root]
        files = set()
        while pending:
            item = pending.pop()
            info = item.lstat()
            attributes = getattr(info, "st_file_attributes", 0)
            self.assertFalse(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT, item)
            if stat.S_ISDIR(info.st_mode):
                pending.extend(item.iterdir())
            else:
                self.assertTrue(stat.S_ISREG(info.st_mode), item)
                self.assertEqual(info.st_nlink, 1, item)
                files.add(item.relative_to(root).as_posix())
        self.assertEqual(files, self.examples)

    def test_example_inventory(self):
        self.check_inventory(ROOT / "examples")

    def test_unlisted_policy_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in self.examples:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).touch()
            self.check_inventory(root)
            (root / "copy/policy.json").touch()
            with self.assertRaisesRegex(AssertionError, "policy.json"):
                self.check_inventory(root)
