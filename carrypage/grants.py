"""Explicit, local policy for one host. No grant is taken from an incoming package."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re

from . import manifest, safeio
from .core import Package
from .errors import CarryError


_FIELDS = {"work_id", "id", "version", "ref", "path", "bytes", "sha256",
           "actions", "expires_at", "revoked"}
_ACTIONS = ("read", "reference", "copy")
# A full policy check accompanies each 256 KiB block. Bound the amplification.
MAX_POLICY = 64 * 1024


def _require(ok):
    if not ok:
        raise CarryError("ACCESS_DENIED")


def _parse(raw: bytes) -> dict:
    table = manifest.loads(raw)
    _require(table.keys() == {"format", "grants"} and table["format"] == "carrypage/local-policy/1")
    rows = table["grants"]
    _require(type(rows) is list and len(rows) <= manifest.MAX_ITEMS)
    grants, refs = {}, set()
    for row in rows:
        _require(type(row) is dict and row.keys() == _FIELDS)
        manifest.check_id(row["work_id"])
        manifest.check_id(row["id"])
        manifest.check_version(row["version"])
        manifest.check_ref(row["ref"])
        key = row["work_id"], row["id"], row["version"]
        ref = row["ref"], row["version"]
        _require(key not in grants and ref not in refs)
        _require(type(row["bytes"]) is int and 0 <= row["bytes"] <= manifest.MAX_BODY)
        _require(type(row["sha256"]) is str and re.fullmatch("[a-f0-9]{64}", row["sha256"]))
        actions = row["actions"]
        _require(type(actions) is list and all(a in _ACTIONS for a in actions)
                 and len(actions) == len(set(actions)) and "read" in actions)
        _require(type(row["revoked"]) is bool)
        expires = row["expires_at"]
        _require(type(expires) is str and re.fullmatch(
            "[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", expires))
        row["expires_at"] = datetime.fromisoformat(expires)
        # Lexical validation only. Never probe a path to make an authorization decision.
        _require(type(row["path"]) is str and Path(row["path"]).is_absolute())
        row["path"] = safeio.local_path(row["path"])
        grants[key] = row
        refs.add(ref)
    return grants


class _Reader:
    """Stream interface for core.stream_checked, with a fresh check per block."""

    def __init__(self, stream, recheck):
        self._stream = stream
        self._recheck = recheck

    def fileno(self):
        return self._stream.fileno()

    def read(self, size):
        self._recheck()
        return self._stream.read(size)


class Policy:
    """The caller must select a trusted policy file outside the untrusted input."""

    def __init__(self, path, *, expected=None, clock=None):
        self.path = safeio.local_path(path)
        self.expected = expected
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def _raw(self, package: Package, target=None) -> bytes:
        try:
            with safeio.guard_dir(package.root) as root, safeio.guard_dir(self.path.parent):
                _require(not self.path.is_relative_to(root))
                # Reject aliases, including short directory names on Windows.
                origin = os.stat(safeio.native(root), follow_symlinks=False)
                _require(origin.st_ino)
                for directory in self.path.parents:
                    _require(not os.path.samestat(origin, os.stat(safeio.native(directory), follow_symlinks=False)))
                with safeio.open_file(self.path.parent, self.path.name) as source:
                    before = os.fstat(source.fileno())
                    _require(before.st_size <= MAX_POLICY)
                    if target is not None:
                        _require(not os.path.samestat(before, os.fstat(target.fileno())))
                    raw = source.read(MAX_POLICY + 1)
                    after = os.fstat(source.fileno())
                    _require(len(raw) == before.st_size == after.st_size
                             and before.st_mtime_ns == after.st_mtime_ns)
                    return raw
        except (CarryError, OSError, ValueError):
            raise CarryError("ACCESS_DENIED") from None

    def _snapshot(self, package):
        raw = self._raw(package)
        if self.expected is not None:
            _require(hashlib.sha256(raw).hexdigest() == self.expected)
        try:
            return raw, _parse(raw)
        except (CarryError, ValueError):
            raise CarryError("ACCESS_DENIED") from None

    def fingerprint(self, package: Package) -> str:
        raw, _ = self._snapshot(package)
        return hashlib.sha256(raw).hexdigest()

    def _select(self, package, item, action):
        _require(action in _ACTIONS)
        raw, grants = self._snapshot(package)
        entry = grants.get((package.doc["work_id"], item["id"], item["version"]))
        _require(entry and not entry["revoked"] and action in entry["actions"])
        _require((item["mode"] == "reference" and item["ref"] == entry["ref"])
                 or (action == "reference" and item["mode"] == "copy"))
        _require(item["bytes"] == entry["bytes"] and item["sha256"] == entry["sha256"])
        _require(entry["path"] != self.path and self.clock() < entry["expires_at"])
        return raw, entry

    def authorize(self, package: Package, item: dict, action: str) -> None:
        """Recheck a single action at commit time without opening the mapped file."""
        self._select(package, item, action)

    def export_ref(self, package: Package, item: dict) -> str:
        """Resolve an allowed mapping. The caller must verify the mapped bytes separately."""
        _, entry = self._select(package, item, "reference")
        return entry["ref"]

    @contextmanager
    def _open(self, package, item, action):
        raw, entry = self._select(package, item, action)

        def recheck():
            _require(self._raw(package, stream) == raw and self.clock() < entry["expires_at"])

        target = entry["path"]
        with safeio.open_file(target.parent, target.name) as stream:
            yield _Reader(stream, recheck)
            recheck()

    def __call__(self, package: Package, item: dict):
        return self._open(package, item, "read")

    def copy(self, package: Package, item: dict):
        return self._open(package, item, "copy")
