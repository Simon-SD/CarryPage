# CarryPage 1.0 · 只读检查回执

回执描述指定修订在本次授权和核验范围内的任务依赖。它只对本次观察成立。重新读取需重新检查权限。外来的回执、清单、文字和扩展字段都不能授予权限。

## 输入和证据

使用 [清单约定](manifest.md) 先验证结构和引用，再核对 [文本视图](view.md)。结构无效或视图不一致时返回错误，不计算任务结论。独立纯文本只展示原文并注明未核验。以下 [JSON Schema](../schemas/receipt.schema.json) 适用于结构化包的只读回执，不适用于独立纯文本或交付记录。

| 字段 | 解释 |
|---|---|
| `work_id`、`revision` | 取自已通过结构检查的清单 |
| `operation` | `inspect` 只预览，`verify` 核验，`dry_run` 只读接收检查 |
| `checker_version`、`checked_at` | 本地检查器的软件版本与本次检查时间，使用带时区的 ISO 8601 时间 |
| `manifest_sha256` | 所读清单的原始 UTF-8 字节的 SHA-256，64 位小写十六进制。换行或空白改变会改变摘要 |
| `checks` | `structure=passed`。来源或修订链、自由文本语义和业务结果均未核实，`origin`、`semantics`、`outcome` 均为 `unchecked` |
| `executed` | 恒为 `false`。不代表已收件、已获执行授权或已完成业务 |

资源数组 `resources` 按清单顺序逐项给出 `id`、`version` 和 `status`，无需私有路径、授权表或逻辑键。预览可以附加模式、声明长度、类型、工作状态与选择范围。机器消费者须允许附加展示字段，不得将其解释为授权。提供方的 `coverage` 声明不参与判定。

| 资源状态 | 条件 |
|---|---|
| `missing` | 清单明确声明缺失，或在已获准范围内确认缺文件。缺失声明优先于其他证据 |
| `unchecked` | 无核验证据，或仅做预览。预览不解析引用，不读附件 |
| `denied` | 无权核验，包含本地引用缺乏独立授权的情况。不得探测目标 |
| `conflict` | 版本、长度或摘要不匹配。实际完整性失败时须返回非零退出码，错误详情可附回执 |
| `verified` | 本次核对了授权、范围、版本、长度和摘要。仍不能证明来源或业务口径 |

核心函数 `assess` 接受已通过结构检查的清单和本地检查器提供的资源状态、时间与清单摘要。未提供的状态按 `unchecked` 处理。未知状态或未知操作是调用错误。该函数无文件、网络、时钟或模型访问。

## 决定及冲突

1. 收集所有 `confirmed` 决定的 `supersedes` 直接目标。按清单顺序，保留状态为 `confirmed` 且不在目标集合中的 ID，形成 `effective_decisions`。举例，三个已确认的决定 C 替代 B、B 替代 A 时，只剩 C 有效。提案不会替代已确认的决定。
2. 检查有效决定的 `conflicts`。任一端声明互斥且两端均有效，即记录一个冲突。每对 ID 按 ASCII 字典序排列，去重后将所有二元数组按相同规则排序，形成 `decision_conflicts`。两个决定均保留待复核。没有显式互斥声明不能证明文字一致。
3. 任务省略 `decisions` 时适用全部有效决定。若有冲突，每个这样的任务仅记录一个 `decision_conflict`，冲突对在回执中共享。显式数组只引用所列决定，空数组表示无关。显式引用冲突任一端即受阻，指定的决定失效或仍是建议也受阻。程序不能擅自改用另一决定。

## 任务与补救

逐个任务检查以下条件，先处理阻断，再处理待核，最后判定就绪。

| 组 | 记录与判据 |
|---|---|
| `blocked` | 所需资源为 `missing`、`denied` 或 `conflict`，逐项记录 `task/resource/version/reason`。决定冲突记 `task/reason=decision_conflict`，显式依赖时附 `decision`。依赖不生效的决定记 `task/decision/reason=decision_inactive` |
| `pending` | 没有阻断时，尚未核验的资源记 `task/resource/version/reason=unchecked`。首版无法自动核实所需能力，对 `capabilities` 每项记 `task/capability/reason=capability_unchecked` |
| `ready` | 无阻断和待核项，仅记录任务 ID |

组内按清单的任务顺序排列。一个任务只能属于一个组。多个缺口会在同组产生多条记录，先按 `requires` 顺序列资源，再按相关数组顺序列决定或能力。统计任务数按任务 ID 去重。对于每个出现的原因，`remedies[reason]` 给出最小补救建议，`task` 表明影响范围。

`next_request` 选择首个受阻缺口，无受阻时选择首个待核缺口，两者皆空则为空串。缺料时使用资源版本与名称。中文显示词典将工作 `weekly-report` 的 `weekly` 显示为“门店汇总表”，其余显示“资源”及资源 ID。显示名称只影响文案。自动化应按状态、ID 和版本判断。

| 非空的任务组 | `continuation` |
|---|---|
| 只有就绪 | `ready` |
| 就绪且有其他组 | `partial` |
| 只有受阻 | `blocked` |
| 无任务、只有待核、待核与受阻并存 | `unknown` |

## 合成检查向量

在项目根运行 `python -B -m carrypage receive examples/missing --dry-run --json`。以下列出可逐项比较的字段，省略时间等其他证据。

```json
{
  "work_id": "weekly-report",
  "revision": "draft",
  "operation": "dry_run",
  "checks": {"structure": "passed", "origin": "unchecked", "semantics": "unchecked", "outcome": "unchecked"},
  "continuation": "partial",
  "ready": ["outline"],
  "blocked": [{"task": "compute", "resource": "weekly", "reason": "missing", "version": "2026-W51-approved"}],
  "pending": [],
  "next_request": "请补充获准使用的 2026-W51-approved 门店汇总表。",
  "executed": false
}
```

同样命令分别改用 `examples/copy` 和 `examples/reference`。完好副本的两项任务均就绪，未授权引用的 `compute` 受阻且原因为 `denied`。只对副本运行 `inspect` 时，`compute` 待核且原因为 `unchecked`。所有情形均保持 `executed=false`。

将上述缺料样例的 `compute` 同时放入 `ready` 和 `blocked` 属于无效回执。JSON Schema 只能检查结构，接收方还须按本地证据重算集合、顺序和分组，不能仅凭外来回执得出结论。纯判定测试可运行 `python -B -m unittest discover -s tests -p test_assessment.py`。

可选的结构检查示例使用 PowerShell 7.7 自带的 `Test-Json`，原回执应返回真，将 `executed` 改为真后应返回假。

```powershell
$receipt = python -B -m carrypage receive examples/missing --dry-run --json
Test-Json -Json $receipt -SchemaFile ./schemas/receipt.schema.json
$bad = $receipt.Replace('"executed":false', '"executed":true')
Test-Json -Json $bad -SchemaFile ./schemas/receipt.schema.json -ErrorAction SilentlyContinue
```
