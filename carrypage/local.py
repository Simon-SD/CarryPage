"""Two-phase local delivery. Callers own the independent approval surface."""

from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from . import core, manifest, safeio
from .errors import CarryError
from .grants import Policy
from .view import render


def _wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True)
class Plan:
    operation: str
    source: Path
    destination: Path
    mode: str
    delivery_id: str | None
    policy: Path | None
    allow_partial: bool
    directories: tuple
    manifest_sha256: str
    view_sha256: str
    policy_sha256: str | None
    statuses: tuple
    target: bytes = field(repr=False)
    expires: float
    fingerprint: str = ""

    @property
    def parent(self):
        return self.destination if self.operation == "receive" else self.destination.parent

    def digest(self):
        data = {**vars(self), "source": str(self.source), "destination": str(self.destination),
                "policy": str(self.policy) if self.policy else None,
                "target": sha256(self.target).hexdigest()}
        del data["fingerprint"]
        return sha256(_wire(data)).hexdigest()


def _identity(path):
    entry = os.stat(safeio.native(path), follow_symlinks=False)
    if not entry.st_ino:
        raise CarryError("UNAVAILABLE")
    return entry.st_dev, entry.st_ino


def _directories(source, destination, receiving):
    parent = destination if receiving else destination.parent
    src, dest = _identity(source), _identity(parent)
    # Also reject short-name aliases. All parents have already been link-checked.
    if src in {_identity(p) for p in (parent, *parent.parents)}:
        raise CarryError("UNSAFE_PATH")
    if receiving:
        if dest in {_identity(p) for p in source.parents} or parent == Path.cwd():
            raise CarryError("UNSAFE_PATH")
    elif os.path.lexists(safeio.native(destination)):
        raise CarryError("OUTPUT_EXISTS")
    return src, dest


def _target(package, mode, policy):
    """Changing mode changes content and thus creates a child revision."""
    if mode == "preserve":
        return package.raw
    items = []
    for item in package.doc["resources"]:
        new = dict(item)
        if item["mode"] != "missing":
            if mode == "reference":
                if not policy:
                    raise CarryError("ACCESS_DENIED")
                new["ref"] = policy.export_ref(package, item)
                new.pop("path", None)
            elif item["mode"] == "reference":
                if not policy:
                    raise CarryError("ACCESS_DENIED")
                policy.authorize(package, item, "copy")
                new.pop("ref")
                name = sha256(item["id"].encode()).hexdigest()[:32]
                new["path"] = f"assets/r-{name}.bin"
            new["mode"] = mode
        items.append(new)
    if items == package.doc["resources"]:
        return package.raw
    if package.doc.get("extensions"):
        # Don't rewrite unknown fields (including non-integral numbers) with a new meaning.
        raise CarryError("UNSUPPORTED_FORMAT", "含未解释扩展，不能自动转换模式。")
    doc = dict(package.doc, resources=items, parent=package.doc["revision"])
    doc["revision"] = "local-" + sha256(_wire(doc)).hexdigest()[:32]
    raw = _wire(doc)
    render(manifest.parse(raw))
    return raw


def _evaluate(package, mode, policy, allow_partial):
    raw = _target(package, mode, policy)
    target = manifest.parse(raw)
    resolver = policy.copy if policy and mode == "copy" else policy
    evidence = core.check(package, "dry_run", resolver=resolver)
    statuses = []
    for item, row in zip(target["resources"], evidence["resources"]):
        status = row["status"]
        if mode == "reference" and item["mode"] == "reference" and status == "verified":
            status = core.verify_resource(package, item, policy)
        if status == "conflict":
            raise CarryError("INTEGRITY_FAILED")
        if status != "verified" and item["mode"] != "missing":
            if mode != "preserve" or item["mode"] == "copy":
                raise CarryError("ACCESS_DENIED" if status == "denied" else "INCOMPLETE_PACKAGE")
        if item["mode"] == "missing" and mode != "preserve" and not allow_partial:
            raise CarryError("INCOMPLETE_PACKAGE")
        statuses.append(status)
    return raw, tuple(statuses), evidence


def _prepare(source, destination, mode, policy, allow_partial, delivery_id, preview):
    receiving = mode == "preserve"
    source, destination = safeio.local_path(source), safeio.local_path(destination)
    parent = destination if receiving else destination.parent
    policy = Policy(policy) if policy is not None else None
    with safeio.guard_dir(parent, output=True), safeio.guard_dir(source):
        directories = _directories(source, destination, receiving)
        package = core.load_package(source)
        grants = policy.fingerprint(package) if policy else None
        if preview is not None and preview != (package.digest, grants):
            raise CarryError("PLAN_CHANGED")
        if policy:
            policy = Policy(policy.path, expected=grants)
        target, statuses, _ = _evaluate(package, mode, policy, allow_partial)
        plan = Plan("receive" if receiving else "export", source, destination, mode,
                    delivery_id, policy.path if policy else None, allow_partial, directories,
                    package.digest, sha256(package.view).hexdigest(), grants, statuses,
                    target, time.monotonic() + 300)
        return replace(plan, fingerprint=plan.digest())


def plan_export(source, out, mode="copy", policy=None, allow_partial=False, *, preview=None):
    if mode not in ("copy", "reference") or type(allow_partial) is not bool:
        raise CarryError("INVALID_ARGUMENT")
    return _prepare(source, out, mode, policy, allow_partial, None, preview)


def plan_receive(source, inbox, delivery_id, policy=None, *, preview=None):
    manifest.check_id(delivery_id)
    return _prepare(source, inbox, "preserve", policy, False, delivery_id, preview)


def _unchanged(plan, policy):
    if time.monotonic() >= plan.expires or plan.directories != _directories(
            plan.source, plan.destination, plan.operation == "receive"):
        raise CarryError("PLAN_CHANGED")
    package = core.load_package(plan.source)
    if (package.digest != plan.manifest_sha256
            or sha256(package.view).hexdigest() != plan.view_sha256
            or (policy and policy.fingerprint(package) != plan.policy_sha256)):
        raise CarryError("PLAN_CHANGED")
    return package


def _save(path, data):
    with safeio.native(path).open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _populate(root, plan, package, policy):
    doc = manifest.parse(plan.target)
    _save(root / "manifest.json", plan.target)
    _save(root / "HANDOFF.md", render(doc).encode("utf-8"))
    for item, new in zip(package.doc["resources"], doc["resources"]):
        if new["mode"] != "copy":
            continue
        dest = safeio.native(root / new["path"])
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle = (safeio.open_file(package.root, item["path"]) if item["mode"] == "copy"
                  else policy.copy(package, item))
        with handle as source, dest.open("xb") as output:
            core.stream_checked(source, item, output)
            output.flush()
            os.fsync(output.fileno())
    saved = core.load_package(root)
    if saved.raw != plan.target:
        raise CarryError("INTEGRITY_FAILED")
    for item in saved.doc["resources"]:
        if item["mode"] == "copy" and core.verify_resource(saved, item) != "verified":
            raise CarryError("INTEGRITY_FAILED")


def _recheck(plan, package, policy):
    _unchanged(plan, policy)
    for old, status in zip(package.doc["resources"], plan.statuses):
        if status != "verified":
            continue
        if plan.mode == "reference":
            policy.authorize(package, old, "reference")
        elif old["mode"] == "reference":
            policy.authorize(package, old, "copy" if plan.mode == "copy" else "read")


def _apply(plan, package, evidence, policy):
    if plan.operation == "receive":
        from .inbox import receive

        def populate(root):
            safeio.native(root).mkdir(mode=0o700)
            _populate(root, plan, package, policy)

        return receive(plan.destination, plan.delivery_id, package, evidence, populate,
                       recheck=lambda: _recheck(plan, package, policy))

    from .atomic import stage
    with stage(plan.destination) as temp:
        _populate(temp, plan, package, policy)
        _recheck(plan, package, policy)
    doc = manifest.parse(plan.target)
    return {"delivery": "exported", "work_id": doc["work_id"], "revision": doc["revision"],
            "mode": plan.mode, "manifest_sha256": sha256(plan.target).hexdigest(),
            "completeness": "partial" if "missing" in plan.statuses else "full",
            "executed": False}


def commit(plan: Plan, *, approve=None):
    """Require fresh approval in a trusted host. A plan digest alone is never consent."""
    if not callable(approve):
        raise CarryError("CONFIRMATION_REQUIRED")
    bound = plan.fingerprint
    if plan.digest() != bound or time.monotonic() >= plan.expires:
        raise CarryError("PLAN_CHANGED")
    if approve(plan) is not True:
        raise CarryError("CANCELLED")
    if plan.digest() != bound or plan.fingerprint != bound:
        raise CarryError("PLAN_CHANGED")
    with ExitStack() as stack:
        try:
            stack.enter_context(safeio.guard_dir(plan.parent, output=True))
            stack.enter_context(safeio.guard_dir(plan.source))
            policy = Policy(plan.policy, expected=plan.policy_sha256) if plan.policy else None
            package = _unchanged(plan, policy)
            raw, statuses, evidence = _evaluate(package, plan.mode, policy, plan.allow_partial)
            if raw != plan.target or statuses != plan.statuses:
                raise CarryError("PLAN_CHANGED")
        except (OSError, CarryError):
            raise CarryError("PLAN_CHANGED") from None
        return _apply(plan, package, evidence, policy)
