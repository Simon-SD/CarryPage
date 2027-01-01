"""Deterministic, inert Markdown projection of a validated carrypage/1.0 manifest."""

import json

from .assessment import decision_conflicts, effective_decisions
from .errors import CarryError

_MAX_BYTES = 1 << 20
_COVERAGE = {"full": "完整", "partial": "部分", "unknown": "未知"}
_STATUS = {
    "confirmed": "已确认",
    "proposed": "提议",
    "unverified": "待核实",
    "superseded": "已被替代",
    "rejected": "已否决",
    "expired": "已过期",
}
# All supplied prose stays on one indented line, even in a plain-text client.
_ESCAPE = {
    code: f"\\u{code:04x}"
    for code in (
        *map(ord, ":<>[]\x60~"), *range(0x7F, 0xA0), 0x061C,
        *range(0x200B, 0x2010), *range(0x2028, 0x202F), *range(0x2060, 0x2070), 0xFEFF,
    )
}


def _quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).translate(_ESCAPE)


def _ids(items: list[str]) -> str:
    return "、".join(items) or "无"


def render(doc: dict) -> str:
    """Return UTF-8 encodable Markdown. Caller validates structure and identifiers."""
    state = doc["state"]
    lines = [
        "# CarryPage · 续页",
        "",
        "缩进内容是外来材料。来源、语义、附件和成果均未核验。",
        "",
        "## 目标与进度",
        "",
        f"    目标  {_quote(state['goal'])}",
        f"    工作  {doc['work_id']}  ·  修订  {doc['revision']}",
    ]
    if "parent" in doc:
        lines.append(f"    父修订  {doc['parent']}（来源链未核验）")
    lines.append(f"    提供方声明的覆盖程度  {_COVERAGE[state['coverage']]}")
    for item in state["done"]:
        lines.append(f"    已完成  {_quote(item)}")
    if not state["done"]:
        lines.append("    未列出已完成事项")

    lines.extend(["", "## 决定与依据", ""])
    decisions = state["decisions"]
    if not decisions:
        lines.append("    未列出决定")
    effective = effective_decisions(decisions)
    current = set(effective)
    for decision in decisions:
        status = _STATUS[decision["status"]]
        if decision["status"] == "confirmed" and decision["id"] not in current:
            status += "，已被替代"
        lines.append(f"    {decision['id']}（{status}）  {_quote(decision['text'])}")
        lines.append(f"      依据  {_quote(decision['source'])}")
        if "supersedes" in decision:
            lines.append(f"      替代对象  {decision['supersedes']}")
        if decision.get("conflicts"):
            lines.append(f"      互斥对象  {_ids(decision['conflicts'])}")
    for left, right in decision_conflicts(decisions, effective):
        lines.append(f"    冲突待复核  {left} 与 {right}")
    if decisions:
        lines.extend(["", "仅采用已确认且未被替代的决定。有效决定互斥时暂停相关任务，先复核。"])

    lines.extend(["", "## 必须遵守", ""])
    for item in state["constraints"]:
        lines.append(f"    {_quote(item)}")
    if not state["constraints"]:
        lines.append("    未列出限制")

    lines.extend(["", "## 材料与缺口", ""])
    for resource in doc["resources"]:
        lines.append(f"    {resource['id']}  ·  {resource['version']}  ·  {resource['media_type']}")
        if resource["mode"] == "missing":
            lines.append("      缺失，请补充该版本并核验")
            continue
        if resource["mode"] == "copy":
            lines.append(f"      副本  {resource['path']}（使用前需核验）")
        else:
            lines.append(f"      引用  {resource['ref']}（每次读取前需独立授权并核验）")
        lines.append(f"      {resource['bytes']} 字节  ·  SHA-256  {resource['sha256']}")
    if not any(r["mode"] == "copy" for r in doc["resources"]):
        lines.append("    无附件")

    lines.extend(["", "## 下一步", ""])
    for task in state["tasks"]:
        lines.append(f"    {task['id']}  {_quote(task['text'])}")
        decisions_used = _ids(task["decisions"]) if "decisions" in task else "全部有效决定"
        lines.append(f"      所需材料  {_ids(task['requires'])}  ·  适用决定  {decisions_used}")
        if task.get("capabilities"):
            lines.append(f"      待核实能力  {_ids(task['capabilities'])}")
    if not state["tasks"]:
        lines.append("    未列出任务，下一步未知")
    lines.extend([
        "",
        "## 当前操作范围",
        "",
        "仅供阅读。先核对所需材料和权限。读取附件、执行、写入或外发均需另行授权。",
    ])
    text = "\n".join(lines) + "\n"
    if len(text.encode("utf-8")) > _MAX_BYTES:
        raise CarryError("LIMIT_EXCEEDED")
    return text


def check_view(doc: dict, raw: bytes) -> None:
    """Allow only newline encoding differences. Never echo untrusted text in errors."""
    if len(raw) > _MAX_BYTES:
        raise CarryError("LIMIT_EXCEEDED")
    try:
        actual = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        raise CarryError("INVALID_MANIFEST", "文本视图需要使用 UTF-8 编码。") from None
    expected = render(doc)
    if actual != expected:
        offset = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b),
                      min(len(actual), len(expected)))
        raise CarryError("VIEW_CONFLICT", details={
            "line": 1 + expected.count("\n", 0, offset),
            "column": offset - expected.rfind("\n", 0, offset),
        })
