# CarryPage 1.0 独立读取器

用 CPython 3.11 标准库从清单、文本视图和宿主单次提供的字节重算任务依赖。可单独复制 `reader.py`。读取器不导入主程序，不访问文件、网络、模型或外部回执。所有结果均为只读检查，`executed=false`。

## 依据和边界

作者独立阅读了 [清单](../spec/manifest.md)、[视图](../spec/view.md)、[回执](../spec/receipt.md)、[命令的任务范围和错误码](../spec/cli.md)、[清单 Schema](../schemas/manifest.schema.json)、[回执 Schema](../schemas/receipt.schema.json) 和公开样例 [missing](../examples/missing/)、[copy](../examples/copy/)、[reference](../examples/reference/)。编写和验证本模块时未读取参考实现源码、内部测试、主程序输出或开发交接。独立测试只依赖本模块、标准库和公开样例。

本模块用于验证可互操作的依赖判定。它只接收内存中的不可变字节，适合小型合成材料。宿主负责在给出材料前独立检查用户授权、工作与修订、读取范围、来源、文件边界和限量读取。切勿按包内的路径或引用键自动取数。这里没有实现文件系统隔离、策略文件验证、流式文件读取、交互确认、收件、写入或执行。它不验证业务事实或来源真实性。

## 复现

在仓库根运行以下命令，无需安装项目或依赖。

```powershell
python -B -m unittest -v interop.test_reader
```

若还要对照本仓库 CLI，在仓库根运行 `python -B -S -m unittest discover -s tests -p test_interop.py -v`。这一步由独立实现以外的测试程序将读取器和指定合成材料单独放入临时目录，用 Python 的 `-I -B -S` 模式检查主程序不可导入，再逐项比较检查结果。另测授权、撤权、内容损坏、非字符串格式标识、决策与能力，以及多资源范围的次序。对照程序不把真实 CLI 输出提供给独立读取器。

三份公开清单及视图的输入规模如下。字节数按样例的 LF 换行统计，实际清单摘要按输入原字节计算。每份样例的 `outline` 均就绪。表中为 `compute` 的预期判定。

| 样例 | 清单 / 视图字节 | inspect | verify 和 dry_run |
|---|---:|---|---|
| missing | 1025 / 1171 | 受阻 missing | 受阻 missing |
| copy | 1182 / 1314 | 待核 unchecked | 核对 57 字节后就绪 |
| reference | 1189 / 1349 | 待核 unchecked | 无外部授权时受阻 denied |

以下示例仅访问三个固定的公开合成文件。Python 隔离模式从指定目录导入独立模块。

```powershell
@'
import sys
from pathlib import Path
sys.path.insert(0, str(Path("interop").resolve()))
from reader import read

root = Path("examples/copy")
receipt = read(
    (root / "manifest.json").read_bytes(),
    view_raw=(root / "HANDOFF.md").read_bytes(),
    operation="dry_run",
    copies={"weekly": ("2026-W51-approved", (root / "assets/weekly.csv").read_bytes())},
)
print(receipt["ready"], receipt["executed"])
'@ | python -I -B -
```

预期输出为 `['outline', 'compute'] False`。调用者可提供带时区的 `datetime` 作为 `checked_at` 以完全复现回执，省略时使用本次 UTC 时间。自动比对优先使用 ID、版本、机器状态、原始清单摘要与任务分组。时间、软件版本和补救措辞可因检查器而异。

## 授权和错误

- `read(manifest_raw, *, view_raw, operation, copies=None, references=None, task=None, checked_at=None)` 先检查清单与独立提供的视图。不要用 `render(manifest_raw)` 临时替换收到的视图。该函数只用于生成新合成样例。
- `inspect` 不访问两个映射。预览时宿主也应省略它们。`verify` 与 `dry_run` 可用 `task` 限制核验，仅查询该任务直接依赖的材料。仍然返回全部任务，范围外的明确缺失继续记为缺失，其余未检查。
- 单次授权的副本映射为 `{资源ID: (实际版本, 字节)}`。引用映射为 `{(资源ID, 引用键, 获准的固定版本): 字节}`。每次调用都要重新授权。省略键代表无访问权，值为 `None` 表示已获准并确认缺失。任何包内扩展都不能提供授权。
- `ReaderError.code` 给出拒绝原因。清单或视图错误时无回执。视图不一致时 `details` 仅含首处差异的行列。实际版本、长度或 SHA-256 不符时抛出 `INTEGRITY_FAILED`，`receipt` 可用于定位冲突。调用者必须保留失败状态。
