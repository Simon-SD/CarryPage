"""T15 process-level offline probe for synthetic fixtures. No OS settings change."""

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def main(base):
    # CPython audit events cover the application, not arbitrary native system calls.
    attempts = []
    reads = []

    def audit(event, args):
        blocked = event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn"))
        blocked |= event in {"os.system", "os.startfile", "os.fork", "os.posix_spawn"}
        if event in {"carrypage.open", "open", "os.scandir", "os.listdir"}:
            if isinstance(args[0], (str, bytes, os.PathLike)):
                path = Path(os.fsdecode(args[0]))
                blocked |= path.name.lower() == "private-key.txt"
                if event == "carrypage.open":
                    reads.append(path.name)
        if blocked:
            attempts.append(event)
            raise PermissionError(event)

    sys.addaudithook(audit)
    from carrypage.core import examine
    from carrypage.local import commit, plan_export, plan_receive

    # This host simulates two explicit approvals in the temporary test domain.
    snapshot = base / "snapshot"
    inbox = base / "inbox"
    exporting = plan_export(base / "source", snapshot, mode="copy")
    exported = commit(exporting, approve=lambda p: p == exporting)
    receiving = plan_receive(snapshot, inbox, "offline-001")
    received = commit(receiving, approve=lambda p: p == receiving)
    package = inbox / received["package_path"]
    if not package.resolve().is_relative_to(inbox.resolve()):
        raise AssertionError("delivery escaped inbox")
    checked = examine(package, "verify")
    print(json.dumps({
        "attempts": attempts, "asset_opens": reads.count("weekly.csv"),
        "steps": [exported["delivery"], received["delivery"], checked["continuation"]],
        "executed": [exported["executed"], received["executed"], checked["executed"]],
        "files": sorted(p.relative_to(package).as_posix()
                        for p in package.rglob("*") if p.is_file()),
    }))


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        source = shutil.copytree(ROOT / "examples/copy", base / "source")
        for directory in (base, source, source / "assets"):
            (directory / "private-key.txt").write_bytes(b"SYNTHETIC-EXCLUDED")
        (base / "inbox").mkdir()
        main(base)
