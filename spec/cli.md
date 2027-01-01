# 本地命令、计划与错误

在可信的项目根以 CPython 3.11 运行 `python -B -m carrypage`。下文省略这个前缀。退出时没有常驻组件。所有包和策略都显式选择，路径须遵守[文件边界](files.md)。

| 命令 | 读取和结果 |
| --- | --- |
| `inspect 包目录` | 核验结构与确定性视图，返回工作说明、资源声明、排除范围和待核项。附件不打开，不解析逻辑键。 |
| `inspect 文件.md` | 只展示选定的 UTF-8 文本，标注未核验。不推断结构化状态。 |
| `verify 包目录 [--policy 策略]` | 读包内声明的副本。仅在独立授权有效时核验引用。 |
| `receive 包目录 --dry-run [--policy 策略]` | 执行允许的核验和任务分类，回执只返回给调用者。不能同时指定收件目录或投递 ID。 |
| `export 包目录 --mode copy或reference --out 新位置 [--allow-partial] [--policy 策略]` | 交互确认后导出全新的目录。父目录必须存在。 |
| `receive 包目录 --inbox 隔离目录 --delivery-id 投递ID [--policy 策略]` | 交互确认后在所选域隔离保存，返回本地回执。重试仍需确认。 |
| `cleanup 残留目录 [--dry-run]` | 只处理显式选中的一次中断。预览只读标记和元信息，清理前另行确认读取和删除。 |

每个命令可以追加 `--json`。请求结果或错误在标准输出中是单个 UTF-8 JSON 对象。错误不包含主机路径、引用键、凭证或外来正文。交互式预览和确认仅在标准输入与标准错误均连接到终端时进行，私有位置只在该本地确认界面展示。请不要把含工作材料的终端或 JSON 输出转存到公共日志。无交互批准时拒绝写入。没有 `--yes` 或以文件内文字授权的选项。

`verify` 和 `receive --dry-run` 支持 `--task 任务ID`。只有该任务 requires 中的资源会被核验。其他资源保持 unchecked，显式 missing 仍然缺失。回执继续列出全部任务，并在 scope 中给出 task、included 和 excluded。两个资源 ID 列表均按清单 resources 的声明顺序排列。示例 `verify examples/copy --task outline` 只打开清单与视图。不存在的 ID 或在写入命令上选择任务会报 INVALID_ARGUMENT。

## 读与写之间

1. 终端显示选定清单的工作状态、范围、明确版本、来源与目的。首次确认允许本次准备读取附件。清单或选择的授权表已变时，停止准备。若需要引用授权，见[本地授权表](grants.md)。未获准的引用只保留声明，不探测实际路径。
2. 流式读取每项必要资源，块上限 256 KiB。读取前检查长度，读取后复核文件长度、修改时间及 SHA-256。累计正文声明上限 1 GiB，每次完整核验最多读取声明总量，计划、提交、实际复制和落地复验各自会重复读取。没有附件缓存。
3. 保留相同模式时保留原清单字节。切换时更新每个非缺失项。转引用必须具有创建引用权限并核验目标，不放入正文。转副本必须另有复制权限，生成 `assets/r-<资源 ID 摘要前 32 位>.bin`。有未解释的非空扩展时拒绝自动转换。新父修订为原修订，使用保留原 revision 的变更后对象计算摘要，取前 32 位十六进制并加 `local-` 前缀作为新 revision。摘要输入为按键排序的紧凑 UTF-8 JSON，无 ASCII 转义或尾部换行。
4. 计划绑定本次操作、输入和目的路径、目录身份、清单和视图的原始摘要、模式、投递 ID、是否允许缺失、策略位置与摘要、实际检查状态、目标清单和单调时钟期限。有效期五分钟。终端展示版本、资源、作用范围和计划摘要前缀。第二次确认才允许写入，其他输入取消。摘要用于比对，不能凭摘要直接提交。
5. 再次核对原计划、来源、授权与目的。私有目录内独占创建文件并核验，提交前再检查计划和授权。所有副本必须通过实际校验。只有显式 missing 可以通过 `--allow-partial` 导出为部分材料。缺少或损坏的声明副本不能降级。提交遵守[原子写入](atomic.md)和[隔离收件](inbox.md)约定。
6. 导出返回 `delivery=exported`、方式、输出修订及清单摘要。`completeness=full` 仅指该方式下所有声明资源都已核验，无显式缺失。接收返回 `delivery=received` 及首次接收的历史证据，可能包括缺失或未授权的引用。重新读取仍需核验。两者均保留 `executed=false`。

程序入口为 `carrypage.core.examine(path, operation, resolver=...)`、`carrypage.local.plan_export`、`plan_receive` 和 `commit(plan, approve=...)`。库的调用者是可信宿主，调用 plan 本身就要求宿主已有准备读取的授权。approve 回调必须独立收集对该份计划的批准，并且只返回布尔值。不要将回调、文件策略或底层写入函数直接暴露给外来数据或模型。测试中的模拟审批只适用于合成资料。

## 退出码与恢复

| 退出码 | 机器码 | 最小处理 |
| --- | --- | --- |
| 0 | 无错误 | 检查已完成仍可返回 partial、blocked 或 unknown，见[依赖回执](receipt.md)。 |
| 2 | INVALID_ARGUMENT、INVALID_MANIFEST、UNSUPPORTED_FORMAT、LIMIT_EXCEEDED | 修正参数或结构，使用受支持格式并缩小输入。 |
| 3 | UNSAFE_PATH、ACCESS_DENIED、CONFIRMATION_REQUIRED、PLAN_CHANGED、CANCELLED | 核对范围与授权，移除链接，必要时重新预览并确认。取消后不继续。 |
| 4 | VIEW_CONFLICT、REVISION_CONFLICT、INTEGRITY_FAILED、DELIVERY_CONFLICT、OUTPUT_EXISTS、INCOMPLETE_PACKAGE | 人工比对视图、修订和字节。补齐材料，保留原版，为新操作选择新目标或新标识。 |
| 5 | IO_ERROR、UNAVAILABLE | 检查文件、存储空间、目录权限和平台支持。中断后先核对实际落地状态。 |

错误至少含 `code`、`message`、`next_action`。文本冲突的 details 提供首处差异的行列。实际摘要或长度不匹配返回 INTEGRITY_FAILED，可在 details 中查看受影响的任务。显式缺料、已授权目录下找不到附件或引用未获授权是可报告的依赖状态，检查本身可以成功。路径越界、输入结构或视图错误直接拒绝。
