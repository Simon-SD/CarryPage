"""Strict, side-effect-free parser for carrypage/1.0 (see spec/manifest.md)."""

import json
import math
import re

from .errors import CarryError

MAX_MANIFEST = 1 << 20
MAX_BODY = 1 << 30
MAX_ITEMS = 1024
MAX_DEPTH = 32
MAX_LINKS = 4096

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}")
_TOKEN = r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}"
_MEDIA = re.compile(f"{_TOKEN}/{_TOKEN}")
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_DEVICE = re.compile(r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9]", re.ASCII | re.IGNORECASE)
_DIGEST = re.compile(r"[a-f0-9]{64}")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_STATUS = ("confirmed", "proposed", "unverified", "superseded", "rejected", "expired")


def _require(condition, message):
    if not condition:
        raise CarryError("INVALID_MANIFEST", message)


def _object(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "JSON 对象含重复键。")
        result[key] = value
    return result


def _integer(token):
    if len(token.lstrip("-")) > 128:
        raise CarryError("LIMIT_EXCEEDED", "JSON 整数超过 128 位。")
    return int(token)


def _tree(value, depth=0):
    """Count object/array layers only. Reject lone escaped UTF-16 surrogates too."""
    if type(value) in (list, dict):
        if depth >= MAX_DEPTH:
            raise CarryError("LIMIT_EXCEEDED", "JSON 嵌套超过 32 层。")
        if type(value) is dict:
            for key in value:
                _require(type(key) is str, "JSON 键必须是字符串。")
                key.encode("utf-8")
            value = value.values()
        for child in value:
            _tree(child, depth + 1)
    elif type(value) is str:
        value.encode("utf-8")
    elif type(value) is float:
        _require(math.isfinite(value), "JSON 数字必须有限。")
    elif type(value) is int:
        if abs(value) >= 10**128:
            raise CarryError("LIMIT_EXCEEDED", "JSON 整数超过 128 位。")
    else:
        _require(value is None or type(value) is bool, "包含非 JSON 数据。")


def loads(raw: bytes) -> dict:
    """Decode an untrusted JSON object without interpreting its fields as policy."""
    _require(type(raw) is bytes, "需要 UTF-8 字节。")
    if len(raw) > MAX_MANIFEST:
        raise CarryError("LIMIT_EXCEEDED", "JSON 输入超过 1 MiB。")
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_int=_integer)
        _require(type(doc) is dict, "JSON 根节点必须是对象。")
        _tree(doc)
        return doc
    except RecursionError:
        raise CarryError("LIMIT_EXCEEDED", "JSON 嵌套超过 32 层。") from None
    except (UnicodeError, json.JSONDecodeError):
        raise CarryError("INVALID_MANIFEST", "需要有效的 UTF-8 JSON。") from None


def check_id(value) -> None:
    _require(type(value) is str and _ID.fullmatch(value) and not _DEVICE.fullmatch(value),
             "标识符不合规或使用了保留名称。")


def check_version(value) -> None:
    _require(type(value) is str and _VERSION.fullmatch(value), "资源版本不合规。")


def check_ref(ref: str) -> None:
    """Validate syntax only. A logical key must never be opened as a path."""
    if type(ref) is not str or len(ref) > 240:
        raise CarryError("UNSAFE_PATH")
    for part in ref.split("/"):
        if (not _SEGMENT.fullmatch(part) or part.endswith(".")
                or _DEVICE.fullmatch(part.partition(".")[0])):
            raise CarryError("UNSAFE_PATH")


def check_path(path: str) -> None:
    check_ref(path)
    if not path.startswith("assets/"):
        raise CarryError("UNSAFE_PATH")


def _fields(obj, required, optional=()):
    _require(type(obj) is dict and obj.keys() >= required and obj.keys() <= required.union(optional),
             "缺少必填字段、含未知字段或对象类型有误。")


def _items(items):
    _require(type(items) is list, "需要数组。")
    if len(items) > MAX_ITEMS:
        raise CarryError("LIMIT_EXCEEDED", "清单列表超过 1024 项。")
    return items


def _text(value):
    _require(type(value) is str and value.strip() and not _CONTROL.search(value),
             "文本必须非空且不含受限控制符。")


def _ids(records):
    ids = set()
    for record in _items(records):
        _require(type(record) is dict, "数组元素必须是对象。")
        key = record.get("id")
        check_id(key)
        _require(key not in ids, "同一集合内的 ID 重复。")
        ids.add(key)
    return ids


def _links(values, targets=None):
    seen = set()
    for key in _items(values):
        check_id(key)
        _require(key not in seen, "同一列表内的依赖重复。")
        _require(targets is None or key in targets, "引用了未声明的 ID。")
        seen.add(key)


def _decisions(records):
    ids = _ids(records)
    edges = {}
    for decision in records:
        _fields(decision, {"id", "text", "source", "status"}, {"supersedes", "conflicts"})
        _text(decision["text"])
        _text(decision["source"])
        _require(decision["status"] in _STATUS, "决定状态不受支持。")
        key = decision["id"]
        conflicts = decision.get("conflicts", [])
        _links(conflicts, ids)
        _require(key not in conflicts, "决定不能与自身互斥。")
        if "supersedes" in decision:
            target = decision["supersedes"]
            check_id(target)
            _require(target in ids, "替代关系指向未声明的决定。")
            edges[key] = target

    # Out-degree <= 1. Mark completed chains to keep long histories linear.
    done = set()
    for key in edges:
        chain = set()
        while key in edges and key not in done:
            _require(key not in chain, "决定替代关系存在循环。")
            chain.add(key)
            key = edges[key]
        done.update(chain)
    return ids


def _resources(records):
    ids = _ids(records)
    files, directories = set(), {}
    total = 0
    for item in records:
        required = {"id", "version", "media_type", "mode"}
        mode = item.get("mode")
        _require(mode in ("copy", "reference", "missing"), "资源模式不受支持。")
        if mode != "missing":
            required.update({"bytes", "sha256", "path" if mode == "copy" else "ref"})
        _fields(item, required)
        check_version(item["version"])
        media = item["media_type"]
        _require(type(media) is str and _MEDIA.fullmatch(media), "媒体类型不合规。")
        if mode == "missing":
            continue
        size, digest = item["bytes"], item["sha256"]
        _require(type(size) is int and size >= 0, "字节数必须是非负整数。")
        _require(type(digest) is str and _DIGEST.fullmatch(digest), "摘要应为 64 位小写十六进制。")
        total += size
        if total > MAX_BODY:
            raise CarryError("LIMIT_EXCEEDED", "声明的正文总量超过 1 GiB。")
        if mode == "reference":
            check_ref(item["ref"])
            continue
        path = item["path"]
        check_path(path)
        # Detect aliases and file/directory collisions on both case-sensitive and
        # case-insensitive filesystems, regardless of declaration order.
        name = path.lower()
        if name in files or name in directories:
            raise CarryError("UNSAFE_PATH", "附件目标重复或与目录冲突。")
        files.add(name)
        for index, char in enumerate(path):
            if char == "/":
                parent = name[:index]
                if parent in files or directories.setdefault(parent, path[:index]) != path[:index]:
                    raise CarryError("UNSAFE_PATH", "附件目录名称冲突。")
    return ids


def _validate(doc):
    _require(type(doc) is dict, "清单根节点必须是对象。")
    _require(type(doc.get("format")) is str, "缺少格式标识或类型错误。")
    if doc["format"] != "carrypage/1.0" or "required_extensions" in doc:
        raise CarryError("UNSUPPORTED_FORMAT")
    _fields(doc, {"format", "work_id", "revision", "state", "resources"}, {"parent", "extensions"})
    _require(type(doc.get("extensions", {})) is dict, "扩展必须是对象。")
    check_id(doc["work_id"])
    check_id(doc["revision"])
    if "parent" in doc:
        check_id(doc["parent"])
        _require(doc["parent"] != doc["revision"], "修订不能指向自身。")
    state = doc["state"]
    _fields(state, {"goal", "done", "decisions", "constraints", "tasks", "coverage"})
    _text(state["goal"])
    _require(state["coverage"] in ("full", "partial", "unknown"), "覆盖声明不受支持。")
    for field in ("done", "constraints"):
        for value in _items(state[field]):
            _text(value)
    resources = _resources(doc["resources"])
    decisions = _decisions(state["decisions"])
    links = sum(len(d.get("conflicts", [])) + ("supersedes" in d) for d in state["decisions"])
    _ids(state["tasks"])
    for task in state["tasks"]:
        _fields(task, {"id", "text", "requires"}, {"decisions", "capabilities"})
        _text(task["text"])
        _links(task["requires"], resources)
        _links(task.get("decisions", []), decisions)
        _links(task.get("capabilities", []))
        links += sum(len(task.get(field, [])) for field in ("requires", "decisions", "capabilities"))
    if links > MAX_LINKS:
        raise CarryError("LIMIT_EXCEEDED", "清单显式依赖与关系超过 4096 条。")


def parse(raw: bytes) -> dict:
    doc = loads(raw)
    _validate(doc)
    return doc


def validate(doc: dict) -> None:
    """Check an in-memory draft, including its compact UTF-8 size."""
    try:
        _tree(doc)
        _validate(doc)
        if len(json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()) > MAX_MANIFEST:
            raise CarryError("LIMIT_EXCEEDED")
    except UnicodeError:
        raise CarryError("INVALID_MANIFEST", "清单含非法 Unicode。") from None
