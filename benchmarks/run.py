"""Local synthetic benchmark. Run from the repository root with python -B -S."""

import argparse
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import random
import shutil
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from carrypage import __version__, core, manifest, safeio, view

BODY = "assets/sample.bin"
SIZE = 128 << 20
TASKS = 152
FILES = ("manifest.json", "HANDOFF.md", BODY)


def fixture(root):
    """Deterministic, dense binary payload and two equal groups of tasks."""
    (root / "assets").mkdir(parents=True)
    digest = hashlib.sha256()
    rng = random.Random(1729)
    with (root / BODY).open("xb") as output:
        for _ in range(SIZE >> 20):
            block = rng.randbytes(1 << 20)
            output.write(block)
            digest.update(block)
    doc = {
        "format": "carrypage/1.0", "work_id": "benchmark", "revision": "r1",
        "state": {"goal": "核对合成材料", "done": [], "decisions": [],
                  "coverage": "full", "constraints": ["仅使用合成数据"],
                  "tasks": [{"id": f"t{i:03}", "requires": ["data"] if i % 2 else [],
                             "text": f"第{i:03}组，按序核对合成材料并记录检查结果。"}
                            for i in range(TASKS)]},
        "resources": [{"id": "data", "version": "sample1", "mode": "copy",
                       "media_type": "application/octet-stream", "path": BODY,
                       "bytes": SIZE, "sha256": digest.hexdigest()}],
    }
    wire = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()
    raw = wire.ljust(16 << 10)
    if len(raw) != 16 << 10:
        raise ValueError("manifest too large")
    text = view.render(doc).encode()
    (root / FILES[0]).write_bytes(raw)
    (root / FILES[1]).write_bytes(text)
    return raw, text, len(raw) - len(wire)


def measure(operation, count, validate, warmup=0):
    samples, failures = [], Counter()
    for index in range(-warmup, count):
        try:
            start = perf_counter_ns()
            result = operation()
            elapsed = perf_counter_ns() - start
            if not validate(result):
                raise ValueError("incorrect result")
            if index >= 0:
                samples.append(elapsed)
        except Exception as exc:
            failures[getattr(exc, "code", type(exc).__name__)] += 1
            if index < 0:
                break
    ordered = sorted(samples)
    return {"requested": count, "warmup": warmup, "failures": sum(failures.values()),
            "errors": dict(failures), "samples_ns": samples,
            "median_ms": statistics.median(samples) / 1e6 if samples else None,
            "p95_ms": ordered[math.ceil(.95 * len(samples)) - 1] / 1e6 if samples else None}


def receipt(result, ready):
    return (result["executed"] is False and len(result["ready"]) == ready
            and len(result["pending"]) == TASKS - ready and not result["blocked"]
            and result["resources"][0]["status"] == ("verified" if ready == TASKS else "unchecked"))


def read_probe(root, operation):
    """Separate positive and negative controls, outside the timed runs."""
    original = safeio.open_file
    counts = Counter({key: 0 for key in FILES})
    opens = Counter({key: 0 for key in FILES})

    @contextmanager
    def counted(folder, name):
        if folder != root or name not in FILES:
            raise PermissionError
        opens[name] += 1
        with original(folder, name) as stream:
            class Reader:
                def read(self, size):
                    data = stream.read(size)
                    counts[name] += len(data)
                    return data

                def fileno(self):
                    return stream.fileno()

            yield Reader()

    safeio.open_file = counted
    try:
        result = core.examine(root, operation)
        verified = operation == "verify"
        if (not receipt(result, TASKS if verified else TASKS // 2)
                or opens[BODY] != int(verified) or counts[BODY] != (SIZE if verified else 0)
                or any(counts[name] != (root / name).stat().st_size for name in FILES[:2])):
            raise ValueError("invalid byte count")
    finally:
        safeio.open_file = original
    return {"opens": dict(opens), "read_bytes": dict(counts)}


def peak_bytes():
    if os.name == "nt":
        import ctypes as ct

        class Counters(ct.Structure):
            _fields_ = [("size", ct.c_ulong), ("faults", ct.c_ulong),
                        ("peak", ct.c_size_t), ("other", ct.c_size_t * 7)]

        stats = Counters()
        stats.size = ct.sizeof(stats)
        fn = ct.WinDLL("psapi").GetProcessMemoryInfo
        fn.argtypes = [ct.c_void_p, ct.POINTER(Counters), ct.c_ulong]
        return stats.peak if fn(ct.c_void_p(-1), ct.byref(stats), stats.size) else None
    if sys.platform in ("linux", "darwin"):
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1024 if sys.platform == "linux" else 1)
    return None


def run(folder, args):
    root = folder / "input"
    raw, text, padding = fixture(root)
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    env.update({k: str(folder) for k in ("TMP", "TEMP", "TMPDIR")})
    metrics = {}
    n = args.samples

    def preview(result):
        return receipt(result, TASKS // 2)

    def cold():
        return subprocess.run([sys.executable, "-B", "-S", "-m", "carrypage", "inspect",
                               root, "--json"], cwd=ROOT, env=env, capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=30, check=True)

    def analyze():
        package = core.Package(root, manifest.parse(raw), raw, text)
        view.check_view(package.doc, text)
        return core.check(package, "inspect")

    metrics["first_inspect"] = measure(lambda: core.examine(root, "inspect"), 1, preview)
    metrics["cold_cli"] = measure(cold, n, lambda p: preview(json.loads(p.stdout)), 1)
    metrics["in_memory"] = measure(analyze, n, preview, 10)
    metrics["hot_inspect"] = measure(lambda: core.examine(root, "inspect"), n, preview, 10)
    metrics["plain_text"] = measure(lambda: (root / "HANDOFF.md").read_text("utf-8"),
                                    n, lambda s: s == text.decode(), 10)
    metrics["verify"] = measure(lambda: core.examine(root, "verify"), args.large,
                                lambda r: receipt(r, TASKS))
    probes = {op: read_probe(root, op) for op in ("inspect", "verify")}
    peak_core = peak_bytes()

    def duplicate():
        for key in FILES:
            shutil.copyfile(root / key, folder / key)

    def pack():
        with ZipFile(folder / "packed.zip", "x", ZIP_DEFLATED, compresslevel=1) as z:
            for key in FILES:
                z.write(root / key, key)

    def copied(_):
        for key in FILES:
            destination = folder / key
            if destination.stat().st_size != (root / key).stat().st_size:
                return False
            destination.unlink()
        return True

    def packed(_):
        path = folder / "packed.zip"
        with ZipFile(path) as z:
            if z.namelist() != list(FILES) or any(z.getinfo(k).file_size != (root / k).stat().st_size
                                                 for k in FILES):
                return False
        path.unlink()
        return True

    (folder / "assets").mkdir()
    metrics["direct_copy"] = measure(duplicate, args.large, copied)
    metrics["instant_zip"] = measure(pack, args.large, packed)

    if not args.skip_loop:
        from carrypage.local import commit, plan_export, plan_receive
        source = folder / "small"
        (source / "assets").mkdir(parents=True)
        for key in ("manifest.json", "HANDOFF.md", "assets/weekly.csv"):
            (source / key).write_bytes(core.read_small(ROOT / "examples" / "copy", key))
        example = core.load_package(source)
        if (source / "assets/weekly.csv").stat().st_size != 57:
            raise ValueError("unexpected fixture")
        cases = [folder / f"case{i}" for i in range(n + 2)]
        for case in cases:
            (case / "inbox").mkdir(parents=True)
        remaining = iter(cases)

        def roundtrip():
            case = next(remaining)
            out, inbox = case / "snapshot", case / "inbox"

            def approve(plan):
                return (plan.manifest_sha256 == example.digest and plan.policy is None
                        and (plan.operation, plan.source, plan.destination, plan.mode,
                             plan.delivery_id) in (("export", source, out, "copy", None),
                                                   ("receive", out, inbox, "preserve", "bench")))

            export = commit(plan_export(source, out, mode="copy"), approve=approve)
            incoming = commit(plan_receive(out, inbox, "bench"), approve=approve)
            checked = core.examine(inbox / incoming["package_path"], "verify")
            return (export["delivery"], incoming["delivery"], incoming["executed"],
                    checked["ready"], checked["executed"])

        metrics["local_copy_57B"] = measure(
            roundtrip, n, lambda r: r == ("exported", "received", False, ["outline", "compute"], False), 2)

    if os.name == "nt":
        build = ".".join(map(str, sys.getwindowsversion()[:3]))
        system = ["Windows", build, os.getenv("PROCESSOR_ARCHITECTURE")]
    else:
        system = [sys.platform, os.uname().release, os.uname().machine]
    return {"started_utc": args.started, "version": __version__,
            "system": system,
            "cpu": os.getenv("PROCESSOR_IDENTIFIER") if os.name == "nt" else system[2],
            "python": sys.version, "build_flags": {"no_site": sys.flags.no_site,
                "no_bytecode": sys.flags.dont_write_bytecode, "optimize": sys.flags.optimize},
            "fixture": {"manifest_bytes": len(raw), "whitespace_bytes": padding,
                        "manifest_sha256": hashlib.sha256(raw).hexdigest(), "tasks": TASKS,
                        "view_bytes": len(text), "asset_bytes": SIZE, "prng_seed": 1729},
            "probes": probes, "metrics": metrics, "parent_peak_after_core_bytes": peak_core,
            "parent_peak_final_bytes": peak_bytes(), "model_calls_instrumented": None,
            "first_correct_business_result_ms": None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=100)
    parser.add_argument("--large", type=int, default=5)
    parser.add_argument("--skip-loop", action="store_true", help="exclude local Copy roundtrip")
    args = parser.parse_args()
    if min(args.samples, args.large) <= 0:
        parser.error("positive sample sizes required")
    args.started = core.now()
    events = Counter()

    def offline(event, _):
        if event.startswith("socket."):
            events[event] += 1
            raise PermissionError("offline")

    sys.addaudithook(offline)
    try:
        with TemporaryDirectory(prefix="carrypage-bench-") as folder:
            result = run(Path(folder), args)
    except Exception as exc:
        print(json.dumps({"error": getattr(exc, "code", type(exc).__name__)}))
        return 1
    result["blocked_parent_socket_events"] = dict(events)
    print(json.dumps(result, indent=2))
    return int(bool(events) or any(m["failures"] for m in result["metrics"].values()))


if __name__ == "__main__":
    sys.exit(main())
