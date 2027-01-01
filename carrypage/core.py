"""Bounded package I/O. Decisions depend only on the manifest and observed evidence."""

import hashlib
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import manifest, safeio
from .assessment import assess
from .errors import CarryError
from .view import check_view


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_small(root: Path, name: str) -> bytes:
    with safeio.open_file(root, name) as stream:
        raw = stream.read(manifest.MAX_MANIFEST + 1)
    if len(raw) > manifest.MAX_MANIFEST:
        raise CarryError("LIMIT_EXCEEDED")
    return raw


@dataclass(frozen=True)
class Package:
    root: Path
    doc: dict
    raw: bytes
    view: bytes

    @property
    def digest(self):
        return hashlib.sha256(self.raw).hexdigest()


def load_package(root: Path) -> Package:
    with safeio.guard_dir(root) as selected:
        raw = read_small(selected, "manifest.json")
        doc = manifest.parse(raw)
        view = read_small(selected, "HANDOFF.md")
        check_view(doc, view)
        return Package(selected, doc, raw, view)


def stream_checked(stream, resource: dict, output=None) -> None:
    """Transfer at most the declared length, including for a growing input."""
    length = resource["bytes"]
    before = os.fstat(stream.fileno())
    if before.st_size != length:
        raise CarryError("INTEGRITY_FAILED")
    remaining = length
    digest = hashlib.sha256()
    while remaining:
        chunk = stream.read(min(256 * 1024, remaining))
        if not chunk:
            raise CarryError("INTEGRITY_FAILED")
        remaining -= len(chunk)
        digest.update(chunk)
        if output is not None and output.write(chunk) != len(chunk):
            raise CarryError("IO_ERROR")
    after = os.fstat(stream.fileno())
    if (after.st_size != length or before.st_mtime_ns != after.st_mtime_ns
            or digest.hexdigest() != resource["sha256"]):
        raise CarryError("INTEGRITY_FAILED")


def verify_resource(package: Package, item: dict, resolver=None) -> str:
    if item["mode"] == "missing":
        return "missing"
    if item["mode"] == "reference" and resolver is None:
        return "denied"
    try:
        if item["mode"] == "copy":
            handle = safeio.open_file(package.root, item["path"])
        else:
            handle = resolver(package, item)
        with handle as stream:
            stream_checked(stream, item)
    except FileNotFoundError:
        return "missing"
    except CarryError as exc:
        if exc.code == "INTEGRITY_FAILED":
            return "conflict"
        if exc.code == "ACCESS_DENIED":
            return "denied"
        raise
    return "verified"


def check(package: Package, operation: str, *, resolver=None, clock=now, task=None) -> dict:
    if operation not in ("inspect", "verify", "dry_run"):
        raise CarryError("INVALID_ARGUMENT")
    doc = package.doc
    statuses = {}
    selected = None
    if task is not None:
        match = next((t for t in doc["state"]["tasks"] if t["id"] == task), None)
        if match is None or operation == "inspect":
            raise CarryError("INVALID_ARGUMENT", "请指定已声明的单个核验任务。")
        selected = set(match["requires"])
    if operation != "inspect":
        for item in doc["resources"]:
            if selected is not None and item["id"] not in selected:
                continue
            statuses[item["id"]] = verify_resource(package, item, resolver)
    result = assess(doc, statuses, operation=operation, checked_at=clock(),
                    manifest_sha256=package.digest)
    if selected is not None:
        ids = [r["id"] for r in doc["resources"]]
        result["scope"] = {"task": task, "included": [key for key in ids if key in selected],
                           "excluded": [key for key in ids if key not in selected]}
    if "conflict" in statuses.values():
        raise CarryError("INTEGRITY_FAILED", details=result)
    return result


def _text(path: Path) -> dict:
    try:
        content = read_small(path.parent, path.name).decode("utf-8")
    except UnicodeDecodeError:
        raise CarryError("INVALID_MANIFEST", "纯文本需要使用 UTF-8 编码。") from None
    return {"operation": "inspect", "mode": "text", "text": content,
            "checks": {"structure": "unchecked", "origin": "unchecked",
                       "semantics": "unchecked", "outcome": "unchecked"},
            "executed": False}


def examine(path, operation: str, *, resolver=None, task=None) -> dict:
    """Inspect an explicitly selected text, or open a package under its directory guard."""
    root = safeio.local_path(path)
    if operation == "inspect" and root.suffix.lower() == ".md":
        return _text(root)
    with safeio.guard_dir(root):
        package = load_package(root)
        result = check(package, operation, resolver=resolver, task=task)
        if operation == "inspect":
            result["state"] = package.doc["state"]
            result["scope"] = {
                "included": ["manifest.json", "HANDOFF.md"],
                "excluded": ["附件正文", "引用目标", "其他文件"],
                "unchecked": ["来源", "语义", "任务成果", "敏感内容"],
                "output": "stdout",
            }
            for row, item in zip(result["resources"], package.doc["resources"]):
                row.update({k: item[k] for k in ("mode", "bytes", "media_type") if k in item})
        return result
