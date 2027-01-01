"""Build one local wheel from an explicit source list, without importing the app."""

import argparse
import base64
import hashlib
import io
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import zipfile


ROOT = Path(__file__).absolute().parents[1]
MODULES = (
    "__init__", "__main__", "assessment", "atomic", "cli", "core", "errors",
    "grants", "inbox", "local", "manifest", "safeio", "terminal", "view",
)
MAX_SOURCE_BYTES = 1024 * 1024


def check_directory(path):
    if path.anchor and not path.is_absolute() or ".." in path.parts:
        raise ValueError("invalid path")
    path = path.absolute()
    if path.drive.startswith("\\"):
        raise ValueError("network path")
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("linked directory")
    return path


def source(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & 0x400):
        raise ValueError("linked or special file")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("source changed")
        data = stream.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise ValueError("oversized source")
    return data


def wheel(root):
    check_directory(root / "carrypage")
    files = {f"carrypage/{name}.py": source(root / "carrypage" / f"{name}.py")
             for name in MODULES}
    versions = re.findall(rb'^__version__ = "([0-9]+\.[0-9]+\.[0-9]+(?:\.dev[0-9]+)?)"\r?$',
                          files["carrypage/__init__.py"], re.MULTILINE)
    if len(versions) != 1:
        raise ValueError("expected a single literal development or release version")
    version = versions[0].decode("ascii")
    stem = f"carrypage-{version}"
    info = f"{stem}.dist-info"
    files[f"{info}/LICENSE"] = source(root / "LICENSE")
    files[f"{info}/METADATA"] = (
        "Metadata-Version: 2.1\nName: carrypage\n"
        f"Version: {version}\n"
        "Summary: Local CarryPage handoff tools\n"
        "License: Apache-2.0\nRequires-Python: >=3.11\n\n"
    ).encode("ascii")
    files[f"{info}/WHEEL"] = (
        b"Wheel-Version: 1.0\nGenerator: carrypage-build\n"
        b"Root-Is-Purelib: true\nTag: py3-none-any\n"
    )
    files[f"{info}/entry_points.txt"] = b"[console_scripts]\ncarrypage = carrypage.cli:main\n"

    # All member names are fixed ASCII paths without commas or quotes.
    records = []
    for name, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=")
        records.append(f"{name},sha256={digest.decode('ascii')},{len(data)}\n")
    record = f"{info}/RECORD"
    files[record] = ("".join(records) + f"{record},,\n").encode("ascii")

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, data in files.items():
            member = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            archive.writestr(member, data)
    return f"{stem}-py3-none-any.whl", output.getvalue()


def build(root, out):
    out = check_directory(out)
    name, data = wheel(root)
    target = out / name
    # A partial write must never appear under the installable name. Neither
    # Windows rename nor POSIX link can replace a concurrent build's output.
    tmp = tempfile.NamedTemporaryFile(dir=out, prefix=".carrypage-", suffix=".tmp", delete=False)
    try:
        with tmp:
            tmp.write(data)
        if os.name == "nt":
            os.rename(tmp.name, target)
        else:
            os.link(tmp.name, target)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return name, hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out", type=Path, required=True, help="existing trusted local directory")
    args = parser.parse_args()
    try:
        name, digest = build(ROOT, args.out)
    except FileExistsError:
        parser.exit(1, "Output already exists. Choose a new directory.\n")
    except (ValueError, OSError):
        parser.exit(1, "Build failed. Check trusted local sources, version and output directory.\n")
    print(f"{digest}  {name}")


if __name__ == "__main__":
    sys.exit(main())
