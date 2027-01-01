"""Isolated CPython probe for test_readonly, never imported into the test runner.

Counts CarryPage stream reads and rejects observable Python side effects. It
does not modify the host's network settings or trace native system calls.
"""

import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path
import runpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from carrypage import safeio

reads = {}
violations = []
open_file = safeio.open_file
package = os.path.abspath(sys.argv[2])
canaries = {"reports", "week51", "outside.dat", "private-key.txt"}
if sys.argv[1] == "inspect":
    canaries.add("weekly.csv")


def reject(event):
    violations.append(event)
    raise PermissionError("read-only probe")


def check_target(event, path):
    if isinstance(path, (str, bytes, os.PathLike)):
        name = os.fsdecode(path).replace("\\", "/").rstrip("/").split("/")[-1]
        if name.lower() in canaries:
            reject(event)


def audit(event, args):
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn")) or event in {
        "os.system", "os.startfile", "os.fork", "os.posix_spawn", "os.putenv",
        "os.remove", "os.rmdir", "os.mkdir", "os.rename", "os.truncate", "os.link",
        "os.symlink", "os.chmod", "os.utime", "tempfile.mkstemp", "tempfile.mkdtemp",
    }:
        reject(event)
    if event == "carrypage.open":
        check_target(event, args[0])
    if event in {"open", "os.listdir", "os.scandir"}:
        check_target(event, args[0])
        if event == "open":
            if args[2] & (os.O_RDWR | os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                reject("write")
        elif isinstance(args[0], (str, bytes, os.PathLike)):
            if os.path.abspath(os.fsdecode(args[0])).startswith(package):
                reject(event)


def monitor_stat(function):
    def checked(path, *args, **kwargs):
        check_target(function.__name__, path)
        return function(path, *args, **kwargs)
    return checked


@contextmanager
def counted(root, relative):
    name = str(relative).replace("\\", "/")
    reads.setdefault(name, 0)
    check_target("open_file", Path(root) / relative)
    with open_file(root, relative) as stream:
        class Meter:
            def read(self, *args):
                data = stream.read(*args)
                reads[name] += len(data)
                return data

            def __getattr__(self, key):
                return getattr(stream, key)

        yield Meter()


if __name__ == "__main__":
    for attr in ("stat", "lstat", "access", "readlink"):
        setattr(os, attr, monitor_stat(getattr(os, attr)))
    safeio.open_file = counted
    sys.addaudithook(audit)
    try:
        runpy.run_module("carrypage", run_name="__main__")
    finally:
        print("PROBE=" + json.dumps({"reads": reads, "violations": violations}), file=sys.stderr)
