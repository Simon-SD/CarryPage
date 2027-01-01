"""Command adapter. Stable machine output, localized human summary."""

import argparse
import json
import sys
import unicodedata

from . import __version__
from .core import examine
from .errors import CarryError


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise CarryError("INVALID_ARGUMENT")


def parser():
    root = Parser(prog="carrypage", description="续页 · 在本地检查交接材料", allow_abbrev=False)
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    for name, label in (("inspect", "只读预览"), ("verify", "核验资源"),
                        ("receive", "检查或隔离接收"), ("export", "导出新包"),
                        ("cleanup", "检查并清理选定的中断事务")):
        cmd = commands.add_parser(name, help=label, allow_abbrev=False)
        help_text = "选定的 .carrypage-….tmp 目录" if name == "cleanup" else "选定的包目录，inspect 也可指定 .md 文本"
        cmd.add_argument("path", help=help_text)
        cmd.add_argument("--json", action="store_true", help="输出单个 UTF-8 JSON 对象")
        if name in ("verify", "export", "receive"):
            cmd.add_argument("--policy", help="包外可信的本地 JSON 授权表")
        if name in ("verify", "receive"):
            cmd.add_argument("--task", help="只读检查时仅核验此任务所需的资源")
        if name in ("receive", "cleanup"):
            cmd.add_argument("--dry-run", action="store_true")
        if name == "receive":
            cmd.add_argument("--inbox", help="已有的专用隔离目录")
            cmd.add_argument("--delivery-id", help="本次投递的稳定标识")
        if name == "export":
            cmd.add_argument("--mode", choices=("copy", "reference"), required=True)
            cmd.add_argument("--out", required=True, help="新包位置，父目录必须已存在")
            cmd.add_argument("--allow-partial", action="store_true", help="允许保留显式缺失声明")
    return root


def run(args):
    if args.command == "receive" and args.dry_run and (args.inbox or args.delivery_id):
        raise CarryError("INVALID_ARGUMENT")
    if args.command == "receive" and not args.dry_run and args.task is not None:
        raise CarryError("INVALID_ARGUMENT")
    if args.command in ("export", "cleanup") or (args.command == "receive" and not args.dry_run):
        from .terminal import deliver
        return deliver(args)
    resolver = None
    if getattr(args, "policy", None):
        from .grants import Policy
        resolver = Policy(args.policy)
    return examine(args.path, "dry_run" if args.command == "receive" else args.command,
                   resolver=resolver, task=getattr(args, "task", None))


def safe_text(value):
    return "".join(ch if ch.isprintable() or unicodedata.category(ch) == "Zs"
                   else f"\\u{ord(ch):04x}" for ch in value)


def human(result):
    if "delivery" in result:
        yield f"{result['delivery']}  {result['work_id']} / {result['revision']}"
        if result["delivery"] == "received":
            yield "隔离目录内的位置  " + result["package_path"]
            yield "接收时的依赖状态  " + result["evidence"]["continuation"]
            for branch in result["branches"]:
                yield f"同父分支  {branch['revision']}  变更字段  {', '.join(branch['changes'])}"
        else:
            yield f"交付方式  {result['mode']}  ·  材料  {result['completeness']}  ·  未确认接收"
        yield "尚未执行工作。"
        return
    if result["operation"] in ("cleanup", "cleanup_preview"):
        label = "已清理" if result["operation"] == "cleanup" else "待确认清理"
        yield f"{label}  {result['entries']} 项，{result['bytes']} 字节。"
        return
    if result.get("mode") == "text":
        yield "仅展示外来文本。未核验内容、来源或附件，尚未执行任务。"
        for line in result["text"].splitlines():
            yield "  │ " + safe_text(line)
        return
    yield f"{result['work_id']} / {result['revision']}  ·  {result['continuation']}"
    if "task" in result.get("scope", {}):
        scope = result["scope"]
        yield f"只核验 {scope['task']} 所需材料  " + ("、".join(scope["included"]) or "无")
        yield "本次排除  " + ("、".join(scope["excluded"]) or "无")
    if "state" in result:
        state = result["state"]
        yield f"目标  {safe_text(state['goal'])}"
        for line in state["done"]:
            yield "声明进展  " + safe_text(line)
        active = set(result["effective_decisions"])
        for item in state["decisions"]:
            status = item["status"]
            if status == "confirmed" and item["id"] not in active:
                status = "superseded"
            yield f"决定 {item['id']}（{status}）  {safe_text(item['text'])}  ·  {safe_text(item['source'])}"
        for line in state["constraints"]:
            yield "限制  " + safe_text(line)
        for task in state["tasks"]:
            yield f"任务 {task['id']}  {safe_text(task['text'])}"
        yield "范围  所选包的 manifest.json 和 HANDOFF.md，仅输出到终端"
        yield "排除  附件正文、引用目标和其他文件。未检查敏感内容。"
    for row in result["resources"]:
        suffix = f"  {row['mode']}" if row.get("mode", row["status"]) != row["status"] else ""
        if "bytes" in row:
            suffix += f"  声明 {row['bytes']} 字节"
        yield f"材料  {row['id']} @ {row['version']}  {row['status']}{suffix}"
    for pair in result["decision_conflicts"]:
        yield "决定互斥  " + " / ".join(pair)
    yield "可继续  " + ("、".join(result["ready"]) or "无")
    for group, label in (("blocked", "受阻"), ("pending", "待核")):
        for item in result[group]:
            key = item.get("resource") or item.get("capability") or item.get("decision") or ""
            yield f"{label}  {item['task']}  {key} {item['reason']}  {result['remedies'][item['reason']]}"
    if result["next_request"] and result["next_request"] not in result["remedies"].values():
        yield result["next_request"]
    yield "未核验来源、语义和业务成果。尚未接收或执行任务。"


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    argv = sys.argv[1:] if argv is None else argv
    try:
        args = parser().parse_args(argv)
        result = run(args)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        else:
            print("\n".join(human(result)))
        return 0
    except CarryError as exc:
        issue = exc
    except (OSError, UnicodeError):
        issue = CarryError("IO_ERROR")
    except (KeyboardInterrupt, EOFError):
        issue = CarryError("CANCELLED")
    if "--json" in argv:
        print(json.dumps(issue.as_dict(), ensure_ascii=False, separators=(",", ":")))
    else:
        print(f"{issue.code}  {issue.message} {issue.next_action}", file=sys.stderr)
        if issue.code == "VIEW_CONFLICT" and issue.details:
            print(f"首处差异在第 {issue.details['line']} 行，第 {issue.details['column']} 列。", file=sys.stderr)
    return issue.exit_code
