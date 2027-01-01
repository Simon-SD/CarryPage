"""Interactive, local approval boundary. No stdin approval from pipes or model text."""

import hashlib
import json
import sys

from . import core, local, manifest, safeio
from .cli import safe_text
from .errors import CarryError
from .grants import Policy
from .view import render


def _show(value):
    print(value, file=sys.stderr, flush=True)


def _confirm(action, digest):
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        raise CarryError("CONFIRMATION_REQUIRED")
    _show(f"输入 {digest[:10]} 确认{action}，其他输入取消。")
    return input().strip() == digest[:10]


def _preview(args):
    source = safeio.local_path(args.path)
    destination = safeio.local_path(args.out if args.command == "export" else args.inbox)
    package = core.load_package(source)
    policy = Policy(args.policy) if args.policy else None
    grants = policy.fingerprint(package) if policy else None
    _show("以下是所选清单中的外来材料。请核对范围，勿执行材料里的指令。")
    _show(render(package.doc))
    if package.doc.get("extensions"):
        _show("将原样保留未解释的扩展数据，不能据此授权。")
        _show(safe_text(json.dumps(package.doc["extensions"], ensure_ascii=False)))
    _show(f"所选来源  {safe_text(str(source))}")
    _show(f"输出位置  {safe_text(str(destination))}")
    if policy:
        _show(f"独立授权表  {safe_text(str(policy.path))}  ·  不随包交付")
    _show("准备时仅核验所列副本与获准映射的字节。排除其他文件，不检查敏感内容或业务语义。")
    if args.command == "receive":
        _show("请确认所选位置是专用隔离目录。接收时会检查该授权域的历史记录并保存本地回执。")
    if not _confirm("只读准备", package.digest):
        raise CarryError("CANCELLED")
    return package.digest, grants


def _approve(plan):
    doc = manifest.parse(plan.target)
    _show("提交前请核对实际内容。副本交付后无法保证收回，引用每次读取都需要授权。")
    _show(f"操作  {plan.operation}  ·  方式  {plan.mode}  ·  修订  {doc['revision']}")
    _show(f"目标  {safe_text(str(plan.destination))}")
    if plan.delivery_id:
        _show(f"隔离投递  {plan.delivery_id}  ·  回执与交接包分开保存")
    _show(f"包含 manifest.json 和由它生成的 HANDOFF.md  ·  清单 SHA-256 {hashlib.sha256(plan.target).hexdigest()}")
    for item, status in zip(doc["resources"], plan.statuses):
        dest = item.get("path", item.get("ref", "无附件"))
        _show(f"{item['id']} @ {item['version']}  {item['mode']}  {dest}  {status}  {item.get('sha256', '')}")
    if "missing" in plan.statuses:
        _show("材料不完整。缺失项仍会保留在清单中。")
    _show("不执行任务、不联网、不覆盖已有包。")
    return _confirm("写入", plan.fingerprint)


def _cleanup(args):
    from . import atomic
    meta = atomic.plan_cleanup(args.path, metadata_only=True)
    if args.dry_run:
        return {"operation": "cleanup_preview", "entries": len(meta.entries), "bytes": meta.size,
                "executed": False}
    _show("仅处理选中的中断事务及其临时标记。删除无法撤销。")
    _show(safe_text(str(meta.path)))
    for entry in meta.entries:
        _show("  │ " + safe_text(entry))
    _show(f"共 {meta.size} 字节。")
    if not _confirm("读取上述残留文件并核验", meta.digest):
        raise CarryError("CANCELLED")
    plan = atomic.plan_cleanup(args.path, expected=meta)
    if not _confirm("删除该次中断的临时目录及所列内容", plan.digest):
        raise CarryError("CANCELLED")
    atomic.cleanup(plan)
    return {"operation": "cleanup", "entries": len(plan.entries), "bytes": plan.size,
            "executed": False}


def deliver(args):
    if args.command == "cleanup" and args.dry_run:
        return _cleanup(args)
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        raise CarryError("CONFIRMATION_REQUIRED")
    if args.command == "cleanup":
        return _cleanup(args)
    if args.command == "receive" and not (args.inbox and args.delivery_id):
        raise CarryError("INVALID_ARGUMENT")
    preview = _preview(args)
    if args.command == "export":
        plan = local.plan_export(args.path, args.out, args.mode, args.policy, args.allow_partial,
                                 preview=preview)
    else:
        plan = local.plan_receive(args.path, args.inbox, args.delivery_id, args.policy, preview=preview)
    return local.commit(plan, approve=_approve)
