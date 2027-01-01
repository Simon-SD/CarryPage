"""Same-volume, no-overwrite publication and explicitly scoped crash recovery."""

import ctypes as ct
from contextlib import contextmanager
from dataclasses import dataclass, replace
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import sys

from . import safeio
from .errors import CarryError

_NAME = re.compile(r"\.carrypage-[0-9a-f]{32}\.tmp")
_MARK = ".pending"
_DATA = "payload"
_MAX_ENTRIES = 128 * 1024  # Up to 1024 resource paths, each with at most 120 segments.
_MAX_BYTES = (1 << 30) + (8 << 20)  # Body plus manifest, view and local receipt.


if os.name == "nt":
    import msvcrt
    from ctypes import wintypes as wt

    class _Attributes(ct.Structure):
        _fields_ = [("length", wt.DWORD), ("descriptor", wt.LPVOID), ("inherit", wt.BOOL)]

    _kernel = ct.WinDLL("kernel32", use_last_error=True)
    _security = ct.WinDLL("advapi32", use_last_error=True)

    def _call(fn, types, *args):
        fn.argtypes = types
        fn.restype = wt.BOOL
        if not fn(*args):
            raise ct.WinError(ct.get_last_error())

    def _private(path):
        flags = wt.DWORD()
        _call(_kernel.GetVolumeInformationW,
              [wt.LPCWSTR, wt.LPWSTR, wt.DWORD, wt.LPVOID, wt.LPVOID, wt.LPVOID, wt.LPWSTR, wt.DWORD],
              path.anchor, None, 0, None, None, ct.byref(flags), None, 0)
        if not flags.value & 8:  # FILE_PERSISTENT_ACLS
            raise CarryError("UNAVAILABLE")
        # Protected DACL supplied to CreateDirectory itself. No permissive interval.
        descriptor = wt.LPVOID()
        _call(_security.ConvertStringSecurityDescriptorToSecurityDescriptorW,
              [wt.LPCWSTR, wt.DWORD, wt.LPVOID, wt.LPVOID],
              "D:P(A;OICI;FA;;;OW)", 1, ct.byref(descriptor), None)
        try:
            attrs = _Attributes(ct.sizeof(_Attributes), descriptor, False)
            _call(_kernel.CreateDirectoryW, [wt.LPCWSTR, ct.POINTER(_Attributes)],
                  str(safeio.native(path)), ct.byref(attrs))
        finally:
            _kernel.LocalFree.argtypes = [wt.LPVOID]
            _kernel.LocalFree(descriptor)

    def _publish(source, destination):
        # Windows os.rename does not replace existing destinations. A sharing
        # conflict must return to the caller for a fresh authorization check.
        os.rename(safeio.native(source), safeio.native(destination))

    def try_lock(file):
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)

else:
    import fcntl

    def _private(path):
        path.mkdir(mode=0o700)

    def _publish(source, destination):
        # Never fall back to check-then-rename on systems without RENAME_NOREPLACE.
        libc = ct.CDLL(None, use_errno=True)
        if not sys.platform.startswith("linux") or not hasattr(libc, "renameat2"):
            raise CarryError("UNAVAILABLE")
        if libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(destination), 1):
            err = ct.get_errno()
            raise OSError(err, os.strerror(err))

    def try_lock(file):
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _trusted_parent(parent):
    if os.name == "nt":
        return  # The caller selects a trusted local parent. guard_dir holds ancestors.
    for part in (parent, *parent.parents):
        info = part.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)):
            raise CarryError("UNSAFE_PATH")
    if parent.lstat().st_uid != os.geteuid() or parent.lstat().st_mode & 0o022:
        raise CarryError("UNSAFE_PATH")


def _identity(path):
    info = safeio.native(path).lstat()
    if (not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or not info.st_ino):
        raise CarryError("UNSAFE_PATH")
    return f"{info.st_dev}.{info.st_ino}"


def _marker(path):
    return f"carrypage/temporary/1\n{path.name}\n{_identity(path.parent)}\n{_identity(path)}\n".encode()


def _exists(path):
    try:
        safeio.native(path).lstat()
    except FileNotFoundError:
        return False
    return True


@dataclass(frozen=True)
class CleanupPlan:
    path: Path
    entries: tuple[str, ...]
    size: int
    digest: str
    metadata_digest: str
    metadata_only: bool


def _stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns)


def _names(path, limit):
    entries = []
    with os.scandir(safeio.native(path)) as items:
        for item in items:
            if len(entries) >= limit:
                raise CarryError("LIMIT_EXCEEDED")
            entries.append(item.name)
    return sorted(entries)


def _inventory(path, marker):
    """Bind a cleanup request to exact names and file identities, never follow links."""
    if set(_names(path, 2)) - {_MARK, _DATA}:
        raise CarryError("UNSAFE_PATH")
    digest = hashlib.sha256(marker + str(path).encode())
    entries = []
    files = {}
    size = 0
    volume = safeio.native(path).lstat().st_dev

    def collect(item):
        nonlocal size
        rel = item.relative_to(path).as_posix()
        if len(entries) >= _MAX_ENTRIES or len(item.relative_to(path).parts) > 128:
            raise CarryError("LIMIT_EXCEEDED")
        info = safeio.native(item).lstat()
        if (getattr(info, "st_file_attributes", 0) & 0x400 or not info.st_ino
                or info.st_dev != volume):
            raise CarryError("UNSAFE_PATH")
        entries.append(rel)
        digest.update(repr((rel, _stamp(info))).encode("utf-8"))
        if stat.S_ISDIR(info.st_mode):
            with safeio.guard_dir(item):
                for name in _names(item, _MAX_ENTRIES - len(entries)):
                    collect(safeio.local_path(item / name))
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            size += info.st_size
            files[rel] = info
        else:
            raise CarryError("UNSAFE_PATH")

    if _exists(path / _DATA):
        collect(path / _DATA)
    tag = digest.hexdigest()
    return CleanupPlan(path, tuple(entries), size, tag, tag, True), files


def _bind_contents(meta, files):
    if meta.size > _MAX_BYTES:
        raise CarryError("LIMIT_EXCEEDED")
    digest = hashlib.sha256(meta.digest.encode())
    for name, expected in files.items():
        with safeio.open_file(meta.path, name) as stream:
            if _stamp(os.fstat(stream.fileno())) != _stamp(expected):
                raise CarryError("PLAN_CHANGED")
            remaining = expected.st_size
            while remaining:
                chunk = stream.read(min(remaining, 256 * 1024))
                if not chunk:
                    raise CarryError("PLAN_CHANGED")
                remaining -= len(chunk)
                digest.update(chunk)
            if _stamp(os.fstat(stream.fileno())) != _stamp(expected):
                raise CarryError("PLAN_CHANGED")
    if _inventory(meta.path, _marker(meta.path))[0] != meta:
        raise CarryError("PLAN_CHANGED")
    return replace(meta, digest=digest.hexdigest(), metadata_only=False)


@contextmanager
def _orphan(path):
    path = safeio.local_path(path)
    if not _NAME.fullmatch(path.name):
        raise CarryError("UNSAFE_PATH")
    with safeio.guard_dir(path):
        _trusted_parent(path.parent)
        with safeio.open_file(path, _MARK) as marker:
            try:
                try_lock(marker)
            except OSError:
                raise CarryError("ACCESS_DENIED") from None
            expected = _marker(path)
            if marker.read(len(expected)) != expected:
                raise CarryError("UNSAFE_PATH")
            payload_id = marker.read(96)
            if (not re.fullmatch(rb"[0-9]{1,20}\.[0-9]{1,39}", payload_id)
                    or _exists(path / _DATA) and payload_id != _identity(path / _DATA).encode()):
                raise CarryError("UNSAFE_PATH")
            yield _inventory(path, expected)


def plan_cleanup(path: Path, *, metadata_only=False, expected=None) -> CleanupPlan:
    """Preview metadata only, or hash the exact authorized set for approval."""
    if expected is not None and safeio.local_path(path) != expected.path:
        raise CarryError("PLAN_CHANGED")
    with _orphan(path) as (meta, files):
        if expected is not None and expected != meta:
            raise CarryError("PLAN_CHANGED")
        if meta.size > _MAX_BYTES:
            raise CarryError("LIMIT_EXCEEDED")
        return meta if metadata_only else _bind_contents(meta, files)


def _remove_payload(plan):
    for name in reversed(plan.entries):
        item = plan.path / name
        with safeio.guard_dir(item.parent):
            native = safeio.native(item)
            info = native.lstat()
            if getattr(info, "st_file_attributes", 0) & 0x400:
                raise CarryError("UNSAFE_PATH")
            if stat.S_ISDIR(info.st_mode):
                native.rmdir()
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                native.unlink()
            else:
                raise CarryError("UNSAFE_PATH")


def cleanup(plan: CleanupPlan) -> None:
    """Caller must obtain independent user approval for this exact CleanupPlan."""
    if plan.metadata_only:
        raise CarryError("CONFIRMATION_REQUIRED")
    with safeio.guard_dir(plan.path.parent):
        with safeio.guard_dir(plan.path):
            with _orphan(plan.path) as (meta, files):
                if meta.digest != plan.metadata_digest or _bind_contents(meta, files) != plan:
                    raise CarryError("PLAN_CHANGED")
                _remove_payload(meta)
            safeio.native(plan.path / _MARK).unlink()
        safeio.native(plan.path).rmdir()


@contextmanager
def stage(destination: Path):
    """Yield one private, empty directory. Publish only on normal context exit."""
    destination = safeio.local_path(destination)
    if _NAME.fullmatch(destination.name.lower()):
        raise CarryError("UNSAFE_PATH")
    with safeio.guard_dir(destination.parent, output=True):
        _trusted_parent(destination.parent)
        if _exists(destination):
            raise CarryError("OUTPUT_EXISTS")
        path = destination.parent / f".carrypage-{secrets.token_hex(16)}.tmp"
        payload = path / _DATA
        _private(path)
        ident = _identity(path)
        stamp = _marker(path)
        root_id = None
        try:
            with safeio.guard_dir(path):
                with safeio.native(path / _MARK).open("xb") as marker:
                    try_lock(marker)
                    _private(payload)
                    root_id = _identity(payload)
                    marker.write(stamp + root_id.encode())
                    marker.flush()
                    os.fsync(marker.fileno())
                    with safeio.guard_dir(payload):
                        yield payload
                    if _identity(payload) != root_id:
                        raise CarryError("PLAN_CHANGED")
                    try:
                        _publish(payload, destination)
                    except OSError:
                        if _exists(destination):
                            raise CarryError("OUTPUT_EXISTS") from None
                        raise
        finally:
            if _identity(path) == ident:
                with safeio.guard_dir(path):
                    if _exists(payload) and _identity(payload) != root_id:
                        raise CarryError("PLAN_CHANGED")
                    _remove_payload(_inventory(path, stamp)[0])
                    safeio.native(path / _MARK).unlink(missing_ok=True)
                safeio.native(path).rmdir()
