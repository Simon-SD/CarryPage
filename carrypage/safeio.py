"""Open one selected local file without resolving links or walking siblings."""

from contextlib import ExitStack, contextmanager
import errno
import os
from pathlib import Path
import re
import stat
import sys
from threading import local

from .errors import CarryError


_DEVICE = re.compile(r"CON(IN\$|OUT\$)?|AUX|PRN|NUL|CLOCK\$|(?:COM|LPT)[0-9¹²³]", re.I)
_FORBIDDEN = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*\ud800-\udfff]')


def _check_name(name):
    if (not name or name.endswith((" ", ".")) or _FORBIDDEN.search(name)
            or _DEVICE.fullmatch(name.split(".", 1)[0].rstrip())):
        raise CarryError("UNSAFE_PATH")


def local_path(path: Path) -> Path:
    """Lexical checks only, including before computing an absolute path."""
    path = Path(path)
    if path.anchor and not path.is_absolute():
        raise CarryError("UNSAFE_PATH")
    absolute = path if path.is_absolute() else Path.cwd() / path
    if os.name == "nt":
        if not re.fullmatch(r"[A-Za-z]:\\", absolute.anchor):
            raise CarryError("UNSAFE_PATH")
    elif absolute.anchor != "/":
        raise CarryError("UNSAFE_PATH")
    for part in absolute.parts[1:]:
        _check_name(part)
    return absolute


def native(path: Path) -> Path:
    """Format a checked local path for one OS call. Does not authorize access."""
    path = local_path(path)
    return Path("\\\\?\\" + str(path)) if os.name == "nt" else path


if os.name == "nt":
    import ctypes as ct
    from ctypes import wintypes as wt
    import msvcrt

    class _Info(ct.Structure):
        _fields_ = [("attrs", wt.DWORD), ("created", wt.FILETIME),
                    ("accessed", wt.FILETIME), ("written", wt.FILETIME),
                    ("volume", wt.DWORD), ("size_hi", wt.DWORD), ("size_lo", wt.DWORD),
                    ("links", wt.DWORD), ("index_hi", wt.DWORD), ("index_lo", wt.DWORD)]

    _kernel = ct.WinDLL("kernel32", use_last_error=True)

    def _bind(name, result, *args):
        fn = getattr(_kernel, name)
        fn.argtypes, fn.restype = args, result
        return fn

    _create = _bind("CreateFileW", wt.HANDLE, wt.LPCWSTR, wt.DWORD, wt.DWORD,
                    wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE)
    _info = _bind("GetFileInformationByHandle", wt.BOOL, wt.HANDLE, ct.POINTER(_Info))
    _close = _bind("CloseHandle", wt.BOOL, wt.HANDLE)
    _kind = _bind("GetFileType", wt.DWORD, wt.HANDLE)
    _drive = _bind("GetDriveTypeW", wt.UINT, wt.LPCWSTR)
    _final = _bind("GetFinalPathNameByHandleW", wt.DWORD, wt.HANDLE, wt.LPWSTR,
                   wt.DWORD, wt.DWORD)
    _FLAGS = 0x02000000 | 0x00200000 | 0x00100000  # BACKUP_SEMANTICS, OPEN_REPARSE_POINT, OPEN_NO_RECALL
    _UNSAFE_ATTRS = 0x40 | 0x400 | 0x1000 | 0x40000 | 0x400000  # device, reparse, offline, recall

    def _handle(path, *, directory, output=False):
        # FILE_TRAVERSE | FILE_READ_ATTRIBUTES for directories; GENERIC_READ for files.
        access = 0x20 | 0x80 if directory else 0x80000000
        # Publishing a child by rename needs SHARE_WRITE on the destination parent.
        # Never share DELETE. Input files and untrusted directories stay SHARE_READ.
        sharing = 3 if directory and output else 1
        handle = _create(str(path), access, sharing, None, 3, _FLAGS, None)  # OPEN_EXISTING
        if handle == wt.HANDLE(-1).value:
            error = ct.get_last_error()
            if error in (2, 3):
                raise FileNotFoundError
            if error in (5, 32, 33):
                raise CarryError("ACCESS_DENIED")
            if error in (123, 161, 206, 267):
                raise CarryError("UNSAFE_PATH")
            raise CarryError("IO_ERROR")
        try:
            info = _Info()
            if (_kind(handle) != 1 or not _info(handle, ct.byref(info))
                    or info.attrs & _UNSAFE_ATTRS or bool(info.attrs & 0x10) != directory
                    or (not directory and info.links != 1)):
                raise CarryError("UNSAFE_PATH")
            return handle
        except BaseException:
            _close(handle)
            raise

    def _pin_volume(path, stack, output):
        if _drive(path.anchor) not in (2, 3, 6):  # removable, local disk, RAM disk
            raise CarryError("UNSAFE_PATH")
        root = _handle(path.anchor, directory=True, output=output and not path.name)
        stack.callback(_close, root)
        # Bind all descendant opens to this volume. Reject redirected drive roots.
        name = ct.create_unicode_buffer(64)
        if (not 0 < _final(root, name, len(name), 1) < len(name)
                or not re.fullmatch(r"\\\\\?\\Volume\{[a-fA-F0-9-]{36}\}\\", name.value)):
            raise CarryError("UNSAFE_PATH")
        return _descend(Path(name.value), path.parts[1:], stack, output)

    def _descend(current, parts, stack, output=False):
        for index, part in enumerate(parts):
            current /= part
            writable = output and index == len(parts) - 1
            stack.callback(_close, _handle(current, directory=True, output=writable))
        return current

    def _read_fd(parent, name):
        handle = _handle(parent / name, directory=False)
        try:
            return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            _close(handle)
            raise

else:
    def _pin_volume(path, stack, output):
        if (os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW")
                or not hasattr(os, "O_DIRECTORY")):
            raise CarryError("UNAVAILABLE")
        return _descend(None, path.parts, stack)

    def _descend(fd, parts, stack, output=False):
        flags = os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_PATH", os.O_RDONLY)
        for part in parts:
            fd = os.open(part, flags, dir_fd=fd)
            stack.callback(os.close, fd)
        return fd

    def _read_fd(parent, name):
        entry = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
            raise CarryError("UNSAFE_PATH")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_NOCTTY", 0)
        fd = os.open(name, flags, dir_fd=parent)
        try:
            opened = os.fstat(fd)
            if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                    or not os.path.samestat(entry, opened)):
                raise CarryError("UNSAFE_PATH")
            return fd
        except BaseException:
            os.close(fd)
            raise


def _checked(fn, *args):
    """Translate errors at open time only. Never relabel a caller's failure."""
    try:
        return fn(*args)
    except FileNotFoundError:
        raise FileNotFoundError from None
    except PermissionError:
        raise CarryError("ACCESS_DENIED") from None
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENAMETOOLONG):
            raise CarryError("UNSAFE_PATH") from None
        raise CarryError("IO_ERROR") from None


_guards = local()


def _pin(path, stack, output):
    # Reuse the nearest active ancestor, so a nested read cannot inadvertently
    # reacquire a stricter lock on a trusted output parent at publish time.
    if _guards.roots:
        for ancestor in path.parents:
            bound = _guards.roots.get(str(ancestor))
            if bound is not None:
                return _descend(bound[0], path.parts[len(ancestor.parts):], stack, output)
    return _pin_volume(path, stack, output)


@contextmanager
def guard_dir(path: Path, *, output=False):
    """Pin a root for nested reads. Mark only trusted publish parents as output."""
    path = local_path(path)
    key = str(path)  # Don't use WindowsPath's case-folded equality.
    if not hasattr(_guards, "roots"):
        _guards.roots = {}
    with ExitStack() as stack:
        if key not in _guards.roots:
            _guards.roots[key] = (_checked(_pin, path, stack, output), output)
            stack.callback(_guards.roots.pop, key)
        elif output and not _guards.roots[key][1]:
            raise CarryError("ACCESS_DENIED")
        yield path


@contextmanager
def open_file(root: Path, relative: str):
    """The caller authorizes a file and enforces read limits. No implicit prefetch."""
    if not isinstance(relative, str):
        raise CarryError("UNSAFE_PATH")
    parts = relative.split("/")
    for part in parts:
        _check_name(part)
    with guard_dir(root) as root, ExitStack() as stack:
        bound, _ = _guards.roots[str(root)]
        parent = _checked(_descend, bound, parts[:-1], stack)
        sys.audit("carrypage.open", str(root.joinpath(*parts)))
        fd = _checked(_read_fd, parent, parts[-1])
        stack.callback(os.close, fd)
        with os.fdopen(fd, "rb", buffering=0, closefd=False) as stream:
            yield stream
