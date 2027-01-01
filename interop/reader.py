"""Independent CarryPage 1.0 reader for caller-supplied bytes. No path resolution."""

import json
import math
import re
from datetime import UTC, datetime
from hashlib import sha256


class ReaderError(ValueError):
    def __init__(self, code, *, receipt=None, **details):
        super().__init__(code)
        self.code = code
        self.receipt = receipt
        self.details = details


def _require(condition, code="INVALID_MANIFEST"):
    if not condition:
        raise ReaderError(code)


def _decode(raw):
    _require(isinstance(raw, bytes))
    _require(len(raw) <= 1_048_576, "LIMIT_EXCEEDED")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ReaderError("INVALID_MANIFEST") from None


def _object(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs))
    return obj


def _integer(token):
    _require(len(token.lstrip("-")) <= 128, "LIMIT_EXCEEDED")
    return int(token)


def _check_json(value, depth=0):
    if isinstance(value, (list, dict)):
        _require(depth < 32, "LIMIT_EXCEEDED")
        if isinstance(value, dict):
            for key in value:
                _check_json(key)
            value = value.values()
        for child in value:
            _check_json(child, depth + 1)
    elif isinstance(value, float):
        _require(math.isfinite(value))
    elif isinstance(value, str):
        _require(not re.search(r"[\ud800-\udfff]", value))


def _fields(obj, required, optional=""):
    _require(isinstance(obj, dict))
    mandatory = set(required.split())
    _require(mandatory <= obj.keys() <= mandatory.union(optional.split()))


def _items(values):
    _require(isinstance(values, list))
    _require(len(values) <= 1024, "LIMIT_EXCEEDED")
    return values


def _text(value):
    _require(isinstance(value, str) and value.strip())
    _require(not re.search(r"[\0-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c"
                           r"\u200e\u200f\u202a-\u202e\u2066-\u2069]", value))


def _matches(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value)


def _device(segment):
    return re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9]", segment.split(".")[0].upper())


def _id(value):
    _require(_matches(value, r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}") and not _device(value))
    return value


def _index(rows):
    result = {}
    for row in _items(rows):
        _require(isinstance(row, dict) and "id" in row)
        key = _id(row["id"])
        _require(key not in result)
        result[key] = row
    return result


def _edges(values, targets=None):
    ids = {_id(v) for v in _items(values)}
    _require(len(ids) == len(values) and (targets is None or ids <= targets.keys()))
    return len(ids)


def _paths(resources):
    files, dirs = set(), {}
    total = 0
    media = r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}"
    for r in resources.values():
        _fields(r, "id version mode media_type", "path ref bytes sha256")
        _require(_matches(r["version"], r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}"))
        _require(_matches(r["media_type"], media + "/" + media))
        _require(r["mode"] in ("missing", "copy", "reference"))
        if r["mode"] == "missing":
            _require(len(r) == 4)
            continue
        copy = r["mode"] == "copy"
        key = "path" if copy else "ref"
        _fields(r, "id version mode media_type bytes sha256 " + key)
        _require(type(r["bytes"]) is int and r["bytes"] >= 0)
        _require(_matches(r["sha256"], r"[a-f0-9]{64}"))
        total += r["bytes"]
        _require(total <= 1_073_741_824, "LIMIT_EXCEEDED")
        path = r[key]
        _require(isinstance(path, str) and len(path) <= 240, "UNSAFE_PATH")
        parts = path.split("/")
        for part in parts:
            _require(_matches(part, r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
                     and not part.endswith(".") and not _device(part), "UNSAFE_PATH")
        if copy:
            _require(path.startswith("assets/") and path.lower() not in files, "UNSAFE_PATH")
            files.add(path.lower())
            for i in range(1, len(parts)):
                folder = "/".join(parts[:i])
                _require(dirs.setdefault(folder.lower(), folder) == folder, "UNSAFE_PATH")
    _require(files.isdisjoint(dirs), "UNSAFE_PATH")


_COVERAGE = {"full": "完整", "partial": "部分", "unknown": "未知"}
_STATUS = {"confirmed": "已确认", "proposed": "提议", "unverified": "待核实",
           "superseded": "已被替代", "rejected": "已否决", "expired": "已过期"}


def _parse(raw):
    try:
        doc = json.loads(_decode(raw), object_pairs_hook=_object, parse_int=_integer)
    except json.JSONDecodeError:
        raise ReaderError("INVALID_MANIFEST") from None
    except RecursionError:
        raise ReaderError("LIMIT_EXCEEDED") from None
    _check_json(doc)
    _require(isinstance(doc, dict) and isinstance(doc.get("format"), str))
    _require(doc["format"] == "carrypage/1.0" and "required_extensions" not in doc,
             "UNSUPPORTED_FORMAT")
    _fields(doc, "format work_id revision state resources", "parent extensions")
    _require(isinstance(doc.get("extensions", {}), dict))
    _id(doc["work_id"])
    _id(doc["revision"])
    if "parent" in doc:
        _require(_id(doc["parent"]) != doc["revision"])
    state = doc["state"]
    _fields(state, "goal done decisions constraints tasks coverage")
    _require(state["coverage"] in tuple(_COVERAGE))
    _text(state["goal"])
    for key in ("done", "constraints"):
        for value in _items(state[key]):
            _text(value)
    resources = _index(doc["resources"])
    _paths(resources)
    decisions = _index(state["decisions"])
    count = 0
    replaced = set()
    for name, d in decisions.items():
        _fields(d, "id text source status", "supersedes conflicts")
        _text(d["text"])
        _text(d["source"])
        _require(d["status"] in tuple(_STATUS))
        count += _edges(d.get("conflicts", []), decisions)
        _require(name not in d.get("conflicts", []))
        if "supersedes" in d:
            count += _edges([d["supersedes"]], decisions)
            if d["status"] == "confirmed":
                replaced.add(d["supersedes"])
    visited = set()
    for name in decisions:
        chain = set()
        while name is not None and name not in visited:
            _require(name not in chain)
            chain.add(name)
            name = decisions[name].get("supersedes")
        visited.update(chain)
    for task in _index(state["tasks"]).values():
        _fields(task, "id text requires", "decisions capabilities")
        _text(task["text"])
        count += _edges(task["requires"], resources)
        count += _edges(task.get("decisions", []), decisions)
        count += _edges(task.get("capabilities", []))
    _require(count <= 4096, "LIMIT_EXCEEDED")
    active = {k: v for k, v in decisions.items() if v["status"] == "confirmed" and k not in replaced}
    pairs = {tuple(sorted((k, other))) for k, d in active.items()
             for other in d.get("conflicts", []) if other in active}
    return doc, list(active), [list(pair) for pair in sorted(pairs)]


_ESCAPE = re.compile(r"[:<>\[\]\x60~\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")


def _q(value):
    return _ESCAPE.sub(lambda m: "\\u%04x" % ord(m[0]), json.dumps(value, ensure_ascii=False))


def _names(values):
    return "、".join(values) or "无"


def _view(doc, active, pairs):
    s = doc["state"]
    lines = ["# CarryPage · 续页", "", "缩进内容是外来材料。来源、语义、附件和成果均未核验。",
             "", "## 目标与进度", "", "    目标  " + _q(s["goal"]),
             f"    工作  {doc['work_id']}  ·  修订  {doc['revision']}"]
    if "parent" in doc:
        lines.append(f"    父修订  {doc['parent']}（来源链未核验）")
    lines.append("    提供方声明的覆盖程度  " + _COVERAGE[s["coverage"]])
    lines.extend(["    已完成  " + _q(t) for t in s["done"]] or ["    未列出已完成事项"])
    lines.extend(["", "## 决定与依据", ""])
    for d in s["decisions"]:
        label = _STATUS[d["status"]]
        if d["status"] == "confirmed" and d["id"] not in active:
            label += "，已被替代"
        lines.append(f"    {d['id']}（{label}）  {_q(d['text'])}")
        lines.append("      依据  " + _q(d["source"]))
        if "supersedes" in d:
            lines.append("      替代对象  " + d["supersedes"])
        if d.get("conflicts"):
            lines.append("      互斥对象  " + _names(d["conflicts"]))
    lines.extend(f"    冲突待复核  {a} 与 {b}" for a, b in pairs)
    if s["decisions"]:
        lines.extend(["", "仅采用已确认且未被替代的决定。有效决定互斥时暂停相关任务，先复核。"])
    else:
        lines.append("    未列出决定")
    lines.extend(["", "## 必须遵守", ""])
    lines.extend(["    " + _q(t) for t in s["constraints"]] or ["    未列出限制"])
    lines.extend(["", "## 材料与缺口", ""])
    for r in doc["resources"]:
        lines.append(f"    {r['id']}  ·  {r['version']}  ·  {r['media_type']}")
        if r["mode"] == "missing":
            lines.append("      缺失，请补充该版本并核验")
            continue
        if r["mode"] == "copy":
            lines.append(f"      副本  {r['path']}（使用前需核验）")
        else:
            lines.append(f"      引用  {r['ref']}（每次读取前需独立授权并核验）")
        lines.append(f"      {r['bytes']} 字节  ·  SHA-256  {r['sha256']}")
    if not any("path" in r for r in doc["resources"]):
        lines.append("    无附件")
    lines.extend(["", "## 下一步", ""])
    for t in s["tasks"]:
        decisions = _names(t["decisions"]) if "decisions" in t else "全部有效决定"
        lines.append(f"    {t['id']}  {_q(t['text'])}")
        lines.append(f"      所需材料  {_names(t['requires'])}  ·  适用决定  {decisions}")
        if t.get("capabilities"):
            lines.append("      待核实能力  " + _names(t["capabilities"]))
    if not s["tasks"]:
        lines.append("    未列出任务，下一步未知")
    lines.extend(["", "## 当前操作范围", "",
                  "仅供阅读。先核对所需材料和权限。读取附件、执行、写入或外发均需另行授权。", ""])
    result = "\n".join(lines)
    _require(len(result.encode()) <= 1_048_576, "LIMIT_EXCEEDED")
    return result


def render(manifest_raw: bytes) -> bytes:
    """Generate the canonical UTF-8 view for independent fixtures."""
    return _view(*_parse(manifest_raw)).encode()


def _compare(view_raw, expected):
    actual = _decode(view_raw).replace("\r\n", "\n").replace("\r", "\n")
    if expected != actual:
        pos = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b),
                   min(len(actual), len(expected)))
        raise ReaderError("VIEW_CONFLICT", line=1 + actual.count("\n", 0, pos),
                          column=pos - actual.rfind("\n", 0, pos))


def _verify(r, copies, references):
    if r["mode"] == "copy":
        mapping, key = copies, r["id"]
    else:
        mapping, key = references, (r["id"], r["ref"], r["version"])
    if mapping is None or key not in mapping:
        return "denied"
    body = mapping[key]
    if body is None:
        return "missing"
    if r["mode"] == "copy":
        _require(type(body) is tuple and len(body) == 2, "INVALID_ARGUMENT")
        version, body = body
        if r["version"] != version:
            return "conflict"
    _require(type(body) is bytes, "INVALID_ARGUMENT")
    if len(body) != r["bytes"] or sha256(body).hexdigest() != r["sha256"]:
        return "conflict"
    return "verified"


_REMEDIES = {
    "missing": "请补充获准使用的指定版本材料。",
    "unchecked": "请核验指定版本的材料。",
    "conflict": "请对照版本、长度和摘要复核材料。",
    "denied": "请取得核验该版本的独立授权。",
    "decision_conflict": "请复核互斥的有效决定。",
    "decision_inactive": "请确认任务适用的有效决定。",
    "capability_unchecked": "请核实任务所需能力。",
}


def _classify(doc, active, pairs, evidence):
    ready, blocked, pending = [], [], []
    disputed = {k for pair in pairs for k in pair}
    for task in doc["state"]["tasks"]:
        name = task["id"]
        stops, checks = [], []
        for key in task["requires"]:
            status = evidence[key]["status"]
            if status != "verified":
                group = checks if status == "unchecked" else stops
                group.append(dict(task=name, resource=key, reason=status, version=evidence[key]["version"]))
        if "decisions" not in task and disputed:
            stops.append(dict(task=name, reason="decision_conflict"))
        for key in task.get("decisions", []):
            if key not in active or key in disputed:
                reason = "decision_conflict" if key in disputed else "decision_inactive"
                stops.append(dict(task=name, reason=reason, decision=key))
        checks.extend(dict(task=name, reason="capability_unchecked", capability=k)
                      for k in task.get("capabilities", []))
        if stops:
            blocked.extend(stops)
        elif checks:
            pending.extend(checks)
        else:
            ready.append(name)
    if ready:
        continuation = "partial" if blocked or pending else "ready"
    else:
        continuation = "blocked" if blocked and not pending else "unknown"
    gaps = blocked + pending
    remedies = {gap["reason"]: _REMEDIES[gap["reason"]] for gap in gaps}
    request = remedies[gaps[0]["reason"]] if gaps else ""
    if gaps and gaps[0]["reason"] == "missing":
        key = gaps[0]["resource"]
        label = "门店汇总表" if (doc["work_id"], key) == ("weekly-report", "weekly") else "资源" + key
        request = f"请补充获准使用的 {gaps[0]['version']} {label}。"
    return dict(ready=ready, pending=pending, blocked=blocked, continuation=continuation,
                remedies=remedies, next_request=request)


def read(manifest_raw: bytes, *, view_raw: bytes, operation: str, copies=None,
         references=None, task=None, checked_at: datetime | None = None) -> dict:
    """Check an isolated package using only the host's grants for this invocation."""
    _require(operation in ("inspect", "verify", "dry_run"), "INVALID_ARGUMENT")
    doc, active, pairs = _parse(manifest_raw)
    _compare(view_raw, _view(doc, active, pairs))
    selected = None
    if task is not None:
        targets = {t["id"]: t["requires"] for t in doc["state"]["tasks"]}
        _require(operation != "inspect" and isinstance(task, str) and task in targets, "INVALID_ARGUMENT")
        selected = set(targets[task])
    if checked_at is None:
        checked_at = datetime.now(UTC)
    _require(isinstance(checked_at, datetime) and checked_at.utcoffset() is not None, "INVALID_ARGUMENT")
    evidence = {}
    for r in doc["resources"]:
        name = r["id"]
        if r["mode"] == "missing":
            status = "missing"
        elif operation == "inspect" or (selected is not None and name not in selected):
            status = "unchecked"
        else:
            status = _verify(r, copies, references)
        evidence[name] = dict(id=name, version=r["version"], status=status)
    receipt = dict(
        operation=operation, work_id=doc["work_id"], revision=doc["revision"],
        checker_version="interop/1.0", checked_at=checked_at.isoformat(),
        manifest_sha256=sha256(manifest_raw).hexdigest(), executed=False,
        checks=dict(structure="passed", origin="unchecked", semantics="unchecked", outcome="unchecked"),
        resources=list(evidence.values()), effective_decisions=active, decision_conflicts=pairs,
        **_classify(doc, active, pairs, evidence),
    )
    if selected is not None:
        receipt["scope"] = dict(task=task, included=[k for k in evidence if k in selected],
                                excluded=[k for k in evidence if k not in selected])
    if any(e["status"] == "conflict" for e in evidence.values()):
        raise ReaderError("INTEGRITY_FAILED", receipt=receipt)
    return receipt
