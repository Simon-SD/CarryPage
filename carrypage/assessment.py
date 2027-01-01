"""Deterministic assessment of an already validated manifest and local evidence."""

from . import __version__


_RESOURCE_STATES = {"verified", "missing", "denied", "conflict", "unchecked"}
_REMEDIES = {
    "missing": "补充缺失资源的指定版本并重新核验。",
    "denied": "申请该资源指定版本的读取许可后重新核验。",
    "conflict": "核对版本、长度和摘要，取得匹配的材料后重新核验。",
    "unchecked": "获准后核验该资源的指定版本。",
    "decision_conflict": "请决定人复核互斥决定，明确当前要求后重新检查。",
    "decision_inactive": "请决定人确认适用的有效决定并更新任务依赖。",
    "capability_unchecked": "请在获准的宿主环境核实所需能力。",
}
# Localized display names only. Labels never participate in dependency checks.
_RESOURCE_LABELS = {("weekly-report", "weekly"): "门店汇总表"}


def effective_decisions(decisions: list[dict]) -> list[str]:
    """Confirmed replacements retire their targets, including in a chain."""
    retired = {d["supersedes"] for d in decisions
               if d["status"] == "confirmed" and "supersedes" in d}
    return [d["id"] for d in decisions
            if d["status"] == "confirmed" and d["id"] not in retired]


def decision_conflicts(decisions: list[dict], effective: list[str]) -> list[list[str]]:
    """An explicit incompatibility is symmetric, even if declared only once."""
    active = set(effective)
    pairs = set()
    for decision in decisions:
        left = decision["id"]
        if left in active:
            for right in decision.get("conflicts", ()):
                if right in active:
                    pairs.add((left, right) if left < right else (right, left))
    return [list(pair) for pair in sorted(pairs)]


def _continuation(ready: list, blocked: list, pending: list) -> str:
    if ready:
        return "partial" if blocked or pending else "ready"
    return "blocked" if blocked and not pending else "unknown"


def _next_request(work_id: str, issues: list[dict]) -> str:
    if not issues:
        return ""
    first = issues[0]
    reason = first["reason"]
    if reason == "missing":
        key = first["resource"]
        label = _RESOURCE_LABELS.get((work_id, key), f"资源 {key}")
        return f"请补充获准使用的 {first['version']} {label}。"
    return _REMEDIES[reason]


def assess(doc: dict, statuses: dict[str, str], *, operation: str,
           checked_at: str, manifest_sha256: str) -> dict:
    """Classify dependencies only. Evidence and time must come from the checker."""
    if operation not in ("inspect", "verify", "dry_run"):
        raise ValueError("unknown assessment operation")
    if not _RESOURCE_STATES.issuperset(statuses.values()):
        raise ValueError("unknown resource status")

    resources = {}
    for resource in doc["resources"]:
        key = resource["id"]
        status = statuses.get(key, "unchecked")
        if resource["mode"] == "missing":
            status = "missing"
        elif operation == "inspect" and status == "verified":
            status = "unchecked"
        resources[key] = {"id": key, "version": resource["version"], "status": status}

    state = doc["state"]
    effective = effective_decisions(state["decisions"])
    conflicts = decision_conflicts(state["decisions"], effective)
    active = set(effective)
    disputed = {key for pair in conflicts for key in pair}
    ready, blocked, pending = [], [], []
    for task in state["tasks"]:
        name = task["id"]
        blockers, uncertain = [], []
        for key in task["requires"]:
            item = resources[key]
            status = item["status"]
            if status != "verified":
                group = uncertain if status == "unchecked" else blockers
                group.append({"task": name, "resource": key, "reason": status,
                              "version": item["version"]})
        if "decisions" not in task and disputed:
            # All active decisions apply. Record the conflict set once per receipt.
            blockers.append({"task": name, "reason": "decision_conflict"})
        for key in task.get("decisions", ()):
            if key in disputed or key not in active:
                reason = "decision_conflict" if key in disputed else "decision_inactive"
                blockers.append({"task": name, "decision": key, "reason": reason})
        if blockers:
            blocked.extend(blockers)
            continue
        for key in task.get("capabilities", ()):
            uncertain.append({"task": name, "capability": key,
                              "reason": "capability_unchecked"})
        if uncertain:
            pending.extend(uncertain)
        else:
            ready.append(name)

    reasons = {issue["reason"] for group in (blocked, pending) for issue in group}
    return {
        "work_id": doc["work_id"],
        "revision": doc["revision"],
        "operation": operation,
        "checker_version": __version__,
        "checked_at": checked_at,
        "manifest_sha256": manifest_sha256,
        "checks": {"structure": "passed", "origin": "unchecked",
                   "semantics": "unchecked", "outcome": "unchecked"},
        "resources": list(resources.values()),
        "effective_decisions": effective,
        "decision_conflicts": conflicts,
        "continuation": _continuation(ready, blocked, pending),
        "ready": ready,
        "blocked": blocked,
        "pending": pending,
        "remedies": {k: v for k, v in _REMEDIES.items() if k in reasons},
        "next_request": _next_request(doc["work_id"], blocked or pending),
        "executed": False,
    }
