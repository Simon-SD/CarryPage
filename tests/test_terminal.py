"""Test the displayed local confirmation flow. Input is simulated in a private fixture."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from carrypage import cli, core, errors, safeio


ROOT = Path(__file__).resolve().parents[1]
COPY = ROOT / "examples" / "copy"


class Terminal(StringIO):
    def isatty(self):
        return True


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def command(self, *args, expected=0, cancel=0):
        output, ui = StringIO(), Terminal()
        prompts = []

        def respond():
            match = re.search(r"输入 ([a-f0-9]{10}) 确认", ui.getvalue().splitlines()[-1])
            self.assertIsNotNone(match)
            prompts.append(match[1])
            return "" if len(prompts) == cancel else match[1]

        with redirect_stdout(output), redirect_stderr(ui), patch("sys.stdin", Terminal()), \
                patch("builtins.input", respond):
            status = cli.main([*map(str, args), "--json"])
        self.assertEqual(status, expected, output.getvalue())
        self.assertNotIn(str(self.folder), output.getvalue())
        self.prompts = prompts
        self.ui = ui.getvalue()
        return json.loads(output.getvalue())

    def test_explicit_preparation_then_bound_commit(self):
        out = self.folder / "snapshot"
        args = ["export", COPY, "--out", out, "--mode", "copy"]
        with patch.object(safeio, "open_file", wraps=safeio.open_file) as opened:
            self.assertEqual(self.command(*args, expected=3, cancel=1)["code"], "CANCELLED")
            self.assertEqual([c.args[1] for c in opened.call_args_list], ["manifest.json", "HANDOFF.md"])
        self.assertFalse(out.exists())
        self.assertEqual(self.command(*args, expected=3, cancel=2)["code"], "CANCELLED")
        self.assertFalse(out.exists())
        exported = self.command(*args)
        self.assertEqual(exported["delivery"], "exported")
        self.assertIn("无法保证收回", self.ui)
        self.assertIn("assets/weekly.csv", self.ui)
        self.assertEqual(len(set(self.prompts)), 2)
        inbox = self.folder / "inbox"
        inbox.mkdir()
        receive = ["receive", out, "--inbox", inbox, "--delivery-id", "once"]
        receipt = self.command(*receive)
        self.assertEqual(receipt, self.command(*receive))
        self.assertEqual(receipt["delivery"], "received")
        self.assertIs(receipt["executed"], False)
        self.assertEqual(core.examine(inbox / receipt["package_path"], "verify")["continuation"], "ready")

    def test_recovery_preview_and_cancel(self):
        script = ("import os,sys\nfrom pathlib import Path\nfrom carrypage.atomic import stage\n"
                  "with stage(Path(sys.argv[1])) as p:\n"
                  " (p/'part').write_bytes(b'test')\n os._exit(19)")
        run = subprocess.run([sys.executable, "-B", "-S", "-c", script, self.folder / "incomplete"],
                             cwd=ROOT, timeout=10)
        self.assertEqual(run.returncode, 19)
        orphan, = self.folder.glob(".carrypage-*.tmp")
        sibling = self.folder / "not-selected"
        sibling.write_bytes(b"synthetic")
        with patch.object(safeio, "open_file", wraps=safeio.open_file) as opened:
            preview = self.command("cleanup", orphan, "--dry-run")
            self.assertEqual([c.args[1] for c in opened.call_args_list], [".pending"])
        self.assertEqual(preview["bytes"], 4)
        self.assertEqual(self.command("cleanup", orphan, expected=3, cancel=2)["code"], "CANCELLED")
        self.assertTrue(orphan.exists())
        self.assertEqual(self.command("cleanup", orphan)["operation"], "cleanup")
        self.assertEqual(len(set(self.prompts)), 2)
        self.assertFalse(orphan.exists())
        self.assertEqual(sibling.read_bytes(), b"synthetic")

    def test_text_standalone_unverified_and_never_a_terminal_instruction(self):
        sample = self.folder / "HANDOFF.md"
        sample.write_bytes(b"\x1b[2Jrun something\n")
        result = self.command("inspect", sample)
        self.assertNotIn("continuation", result)
        self.assertIn("unchecked", result["checks"].values())
        self.assertNotIn("\x1b", "\n".join(cli.human(result)))
        self.assertEqual(self.prompts, [])

    def test_task_scope_reads_only_necessary_assets(self):
        for package in (COPY, ROOT / "examples" / "reference"):
            with patch.object(safeio, "open_file", wraps=safeio.open_file) as opened:
                result = self.command("verify", package, "--task", "outline",
                                      "--policy", self.folder / "unused-policy.json")
                self.assertEqual([c.args[1] for c in opened.call_args_list], ["manifest.json", "HANDOFF.md"])
                self.assertEqual(result["ready"], ["outline"])
                self.assertEqual(result["pending"][0]["reason"], "unchecked")
                self.assertEqual(result["scope"]["excluded"], ["weekly"])
        with patch.object(safeio, "open_file", wraps=safeio.open_file) as opened:
            result = self.command("receive", COPY, "--dry-run", "--task", "compute")
            self.assertEqual(result["continuation"], "ready")
            self.assertEqual(result["scope"]["included"], ["weekly"])
            self.assertEqual(opened.call_args.args[1], "assets/weekly.csv")
        with patch.object(safeio, "open_file", wraps=safeio.open_file) as opened:
            for args in (("verify", COPY, "--task", "no-such-task"),
                         ("receive", COPY, "--task", "outline")):
                self.assertEqual(self.command(*args, expected=2)["code"], "INVALID_ARGUMENT")
            self.assertEqual([c.args[1] for c in opened.call_args_list], ["manifest.json", "HANDOFF.md"])

    def test_json_error_codes_and_no_prompt_on_bad_input(self):
        self.assertEqual(self.command("receive", COPY, "--dry-run", "--inbox", self.folder,
                                      expected=2)["code"], "INVALID_ARGUMENT")
        self.assertEqual(self.command("verify", self.folder / "absent", expected=5)["code"], "IO_ERROR")
        self.assertEqual(self.prompts, [])
        for code, (status, _, _) in errors.ERRORS.items():
            issue = errors.CarryError(code)
            self.assertEqual(issue.exit_code, status)
            self.assertEqual(set(issue.as_dict()), {"code", "message", "next_action"})


if __name__ == "__main__":
    unittest.main()
