"""Private local inbox. Only committed directories count as deliveries."""

import hashlib
import json
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
import re
import time
from typing import Callable

from . import atomic, core, manifest, safeio
from .errors import CarryError


_MAX_RECORDS = 1024
_MAX_RECEIPT = 4 << 20
_FIELDS = ("state.goal", "state.done", "state.constraints", "state.decisions",
           "state.tasks", "state.coverage", "resources", "extensions")
_DIGEST = re.compile("[0-9a-f]{64}")


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _require(ok):
    if not ok:
        raise CarryError("INTEGRITY_FAILED", "隔离收件记录或已接收材料不完整，请核对原件。")


@contextmanager
def _locked(root, domain_hash):
    folder = root / ("cp-" + domain_hash[:32])
    with ExitStack() as stack:
        try:
            stack.enter_context(safeio.guard_dir(folder, output=True))
        except FileNotFoundError:
            try:
                with atomic.stage(folder) as temp:
                    safeio.native(temp / "lock").open("xb").close()
            except CarryError as exc:
                if exc.code != "OUTPUT_EXISTS":
                    raise
            stack.enter_context(safeio.guard_dir(folder, output=True))
        try:
            lock = stack.enter_context(safeio.open_file(folder, "lock"))
        except FileNotFoundError:
            raise CarryError("INTEGRITY_FAILED", "收件授权域缺少锁文件。") from None
        _require(os.fstat(lock.fileno()).st_size == 0)
        deadline = time.monotonic() + 30
        while True:
            try:
                atomic.try_lock(lock)
                break
            except (BlockingIOError, PermissionError):
                if time.monotonic() >= deadline:
                    raise CarryError("UNAVAILABLE", "隔离目录正忙，请稍后重试。") from None
                time.sleep(0.025)
        yield folder


def _slot(delivery_id):
    return "d-" + _hash(delivery_id.encode())[:32]


def _summary(package, domain_hash, delivery_id):
    doc = package.doc
    fields = {"state." + key: value for key, value in doc["state"].items()}
    fields.update(resources=doc["resources"], extensions=doc.get("extensions"))
    return {
        "domain_sha256": domain_hash, "delivery_id": delivery_id,
        "work_id": doc["work_id"], "revision": doc["revision"], "parent": doc.get("parent"),
        "manifest_sha256": package.digest,
        "fields": {key: _hash(_encode(fields[key])) for key in _FIELDS},
    }


def _read(path, name, limit):
    try:
        with safeio.open_file(path, name) as stream:
            raw = stream.read(limit + 1)
    except FileNotFoundError:
        raise CarryError("INTEGRITY_FAILED", "收件记录缺失，请核对原件。") from None
    _require(0 < len(raw) <= limit)
    return raw


def _record(path, domain_hash):
    """Read only the bounded commit descriptor when comparing history."""
    try:
        row = manifest.loads(_read(path, "commit.json", 4096))
        _require(row.pop("checksum") == _hash(_encode(row)))
        _require(row["domain_sha256"] == domain_hash)
        for key in ("delivery_id", "work_id", "revision"):
            manifest.check_id(row[key])
        if row["parent"] is not None:
            manifest.check_id(row["parent"])
        _require(_slot(row["delivery_id"]) == path.name)
        _require(set(row["fields"]) == set(_FIELDS))
        for digest in [row["manifest_sha256"], row["receipt_sha256"], *row["fields"].values()]:
            _require(_DIGEST.fullmatch(digest))
        return row
    except (KeyError, AttributeError, TypeError):
        raise CarryError("INTEGRITY_FAILED") from None


def _history(folder, new):
    parent, revision = new["parent"], new["revision"]
    branches, parents = {}, {}
    count = 0
    with os.scandir(safeio.native(folder)) as entries:
        for entry in entries:
            if not re.fullmatch("d-[0-9a-f]{32}", entry.name):
                continue
            count += 1
            if count >= _MAX_RECORDS:
                raise CarryError("LIMIT_EXCEEDED", "当前收件域已满，请另选隔离目录。")
            old = _record(folder / entry.name, new["domain_sha256"])
            if old["work_id"] != new["work_id"]:
                continue
            other = old["revision"]
            parents[other] = old["parent"]
            changes = [key for key in _FIELDS if old["fields"][key] != new["fields"][key]]
            if other == revision:
                if old["manifest_sha256"] != new["manifest_sha256"]:
                    raise CarryError("REVISION_CONFLICT", details={
                        "changes": changes or ["manifest"], "prior_sha256": old["manifest_sha256"],
                        "incoming_sha256": new["manifest_sha256"],
                    })
            elif parent is not None and parent == old["parent"]:
                branches[other] = {"revision": other, "manifest_sha256": old["manifest_sha256"],
                                   "changes": changes}
    seen = {revision}
    ancestor = parent
    while ancestor is not None:
        if ancestor in seen:
            raise CarryError("REVISION_CONFLICT", "修订来源链形成循环。")
        seen.add(ancestor)
        ancestor = parents.get(ancestor)
    status = "none" if parent is None else ("present" if parent in parents else "unchecked")
    return status, [branches[key] for key in sorted(branches)]


def _replay(path, row, new):
    if row["delivery_id"] != new["delivery_id"] or row["manifest_sha256"] != new["manifest_sha256"]:
        raise CarryError("DELIVERY_CONFLICT")
    raw = _read(path, "receipt.json", _MAX_RECEIPT)
    _require(_hash(raw) == row["receipt_sha256"])
    try:
        saved = json.loads(raw.decode("utf-8"))
        _require(saved["delivery"] == "received" and saved["executed"] is False)
        _require(saved["package_path"] == f"{path.parent.name}/{path.name}/package")
        for key in ("delivery_id", "work_id", "revision", "manifest_sha256"):
            _require(saved[key] == new[key])
        stored = core.load_package(path / "package")
        _require(stored.digest == new["manifest_sha256"])
        for item in stored.doc["resources"]:
            if item["mode"] == "copy":
                _require(core.verify_resource(stored, item) == "verified")
    except (FileNotFoundError, KeyError, ValueError, TypeError, RecursionError):
        raise CarryError("INTEGRITY_FAILED") from None
    return saved


def _write(path, data):
    with safeio.native(path).open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def receive(inbox: Path, delivery_id: str, package: core.Package, evidence: dict,
            populate: Callable[[Path], None], *, domain: str = "local",
            recheck: Callable[[], None] | None = None) -> dict:
    """Called by the trusted commit step after confirmation and fresh source checks."""
    manifest.check_id(delivery_id)
    manifest.check_id(domain)
    domain_hash = _hash(domain.encode())
    new = _summary(package, domain_hash, delivery_id)
    _require(evidence["manifest_sha256"] == package.digest and evidence["operation"] == "dry_run"
             and evidence["executed"] is False)
    verified = {r["id"] for r in evidence["resources"] if r["status"] == "verified"}
    _require(all(r["id"] in verified for r in package.doc["resources"] if r["mode"] == "copy"))
    root = safeio.local_path(inbox)
    if package.root.is_relative_to(root) or root.is_relative_to(package.root):
        raise CarryError("UNSAFE_PATH", "请将隔离目录与输入包分开。")
    with safeio.guard_dir(root, output=True), _locked(root, domain_hash) as folder:
        dest = folder / _slot(delivery_id)
        try:
            safeio.native(dest).lstat()
        except FileNotFoundError:
            pass
        else:
            saved = _replay(dest, _record(dest, domain_hash), new)
            if recheck is not None:
                recheck()
            return saved
        status, branches = _history(folder, new)
        result = {
            "delivery": "received", "delivery_id": delivery_id, "executed": False,
            "work_id": new["work_id"], "revision": new["revision"],
            "parent": new["parent"], "parent_status": status, "branches": branches,
            "manifest_sha256": new["manifest_sha256"], "evidence": evidence,
            "package_path": f"{folder.name}/{dest.name}/package",
        }
        raw = _encode(result)
        if len(raw) > _MAX_RECEIPT:
            raise CarryError("LIMIT_EXCEEDED")
        new["receipt_sha256"] = _hash(raw)
        new["checksum"] = _hash(_encode(new))
        with atomic.stage(dest) as temp:
            populate(temp / "package")
            _require(core.load_package(temp / "package").digest == package.digest)
            _write(temp / "receipt.json", raw)
            _write(temp / "commit.json", _encode(new))
            if recheck is not None:
                recheck()
        return result
