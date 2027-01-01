# CarryPage 1.0 结构化交接包

本地目录的入口为 `manifest.json`。按[视图约定](view.md)从它生成同目录的 `HANDOFF.md`。附件仅可放在 `assets/` 下，未声明的文件不参与读取或转交。授权表、私有路径、回执和密钥留在包外。纯文本交接另见[文本约定](text.md)。

本页给出首版可互操作的字段、边界和拒绝条件。[JSON Schema 2020-12](../schemas/manifest.schema.json)供编辑器和结构检查器使用。独立读取器还需执行下文中的字节、词法、路径及图检查。例如，通用 Schema 验证器在解析后可能已丢弃重复键，也可能把 `57.0` 当作整数。清单校验成功不授予附件读取或执行权限。

## 读取和限额

1. 对清单做限量读取，实际输入不超过 1,048,576 字节，含空白。文本视图独立应用同一上限。清单用严格 UTF-8，无 BOM，恰好一个 JSON 对象。拒绝独立代理码位、非有限数和任意层级内解码后相同的对象键。对象和数组分别计一层，根计第一层，最多 32 层。整数最多 128 位十进制数字，不计负号。带小数或指数的数应可读作有限的双精度浮点数。
2. 校验字段、类型、枚举和 ID。必需字段不得省略，未列出的字段一律拒绝。根 `extensions` 允许普通 JSON 对象，内容不参与判断或授权。必需扩展字段 `required_extensions` 在首版一律拒绝。不得将未知动作转交执行。
3. 每个规范字段中的数组最多 1024 项。累加所有决定的 `supersedes`、`conflicts` 和所有任务的 `requires`、`decisions`、`capabilities` 所列 ID，最多 4096 条显式关系。普通扩展内部只受 JSON 通用限额约束。
4. 检查资源、路径和关系。副本和引用的声明字节数相加最多 1,073,741,824。读取正文时还要独立限制流式实读量。清单中任一错误均终止检查，不推导任务状态。

## 通用类型

- **ID** 区分大小写，完整匹配 `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`。禁止使用下文的设备名。工作、修订、决定、任务、资源和能力标识均使用此类型。工作 ID 与修订 ID 的作用域不同。禁止直接将大小写有别的 ID 映射到可能重名的文件系统目标。
- **ID 数组** 不得重复。决定、资源和任务在各自集合内也不得重用 ID。声明顺序决定展示顺序，对象成员顺序无关。
- **文本** 是含非空白内容的字符串。禁用 C0、DEL、C1 控制字符（允许 TAB、LF、CR），也禁用 U+061C、U+200E–200F、U+202A–202E、U+2066–2069。文字中的命令、地址或授权声明仅作材料保存。

## 根与工作状态

| 位置 | 必需字段 | 可选字段 |
| --- | --- | --- |
| 根 | `format` 固定为 `carrypage/1.0`，`work_id` 和 `revision` 为 ID，`state` 为对象，`resources` 为资源数组 | 父修订 ID `parent` 不得等于当前修订，普通扩展 `extensions` |
| `state` | 文本 `goal`，文本数组 `done` 和 `constraints`，决定数组 `decisions`，任务数组 `tasks`，覆盖声明 `coverage` | 无 |
| 决定 | `id`、文本 `text` 和 `source`、状态 `status` | 单个决定 ID `supersedes`、决定 ID 数组 `conflicts` |
| 任务 | `id`、文本 `text`、资源 ID 数组 `requires` | 决定 ID 数组 `decisions`、能力 ID 数组 `capabilities` |

覆盖声明仅取 `full`、`partial` 或 `unknown`，不影响接收方的依赖检查。修改内容应换用新修订。没有可信父修订副本时注明来源链未核验。禁止覆盖同工作同修订的不同内容。并行分支分别保留，禁止自动合并。

决定状态可取 `confirmed`、`proposed`、`unverified`、`superseded`、`rejected`、`expired`。替代边指向旧决定。校验所有状态的边，拒绝悬空或循环。仅已确认的替代声明使目标退出有效集合，先收集全部已确认决定声明的替代目标，再从已确认决定中排除这些目标。单方声明互斥即为双向关系。禁止与自身互斥。两端均有效的互斥关系会阻断相关任务。自由文本之间的矛盾须另行核实。

任务引用的资源、决定以及互斥对象都必须声明。缺材料也要声明对应的 `missing` 资源。省略任务的 `decisions` 表示采用全部有效决定，空数组表示无关。显式依赖失效决定时暂停该任务。首版未核验任何能力，列出的能力使无其他阻断的任务保持待核。

## 资源与路径

所有资源必填 `id`、`version`、`media_type`、`mode`。固定版本完整匹配 `[A-Za-z0-9][A-Za-z0-9._+-]{0,127}`。媒体类型按一个斜线分隔，两段分别完整匹配 `[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}`。不接收参数。

| mode | 额外必填字段 | 处理 |
| --- | --- | --- |
| `missing` | 无 | 直接记录缺口 |
| `copy` | `bytes`、`sha256`、`path` | 获准后只在所选目录内打开所列普通文件 |
| `reference` | `bytes`、`sha256`、`ref` | 依据独立授权在本地映射逻辑键和版本。未授权时不得探测目标 |

`bytes` 使用非负 JSON 整数字面量，拒绝布尔值、小数或指数形式。`sha256` 是原始字节的 SHA-256，64 位小写十六进制。核对版本、长度及摘要只能验证材料一致性。来源、业务语义和成果需另行检查。

逻辑键与副本路径均限定 1–240 个 ASCII 字符。用正斜线分段，每段完整匹配 `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`，禁止以点结尾。每段首个点之前的部分忽略大小写后不得是 `CON`、`PRN`、`AUX`、`NUL`、`COM0`–`COM9`、`LPT0`–`LPT9`。禁止将逻辑键直接拼成路径或 URL。

副本路径必须以 `assets/` 开头。将 ASCII 字母转成小写再比对，任何两个文件不可同名，文件不可占用目录名，同一目录须保持大小写一致。通过词法检查后，实际打开时还需拒绝符号链接、重解析点、设备以及越界目标。

## 一致性向量

正例见 [missing](../examples/missing/manifest.json)、[copy](../examples/copy/manifest.json) 和 [reference](../examples/reference/manifest.json)。以示例为起点，每次只应用一项更改。下表列出重新生成视图或访问附件之前的预期结果。

| 更改 | 错误 | 退出码 |
| --- | --- | --- |
| 再次写入同名 `format` 键，或将首个决定的 `supersedes` 设为 `metric` | `INVALID_MANIFEST` | 2 |
| 删除 `format` 或将其设为非字符串，例如 `null` | `INVALID_MANIFEST` | 2 |
| 将 `format` 改成 `carrypage/2.0` 或添加根字段 `required_extensions` | `UNSUPPORTED_FORMAT` | 2 |
| 将 copy 中声明的 `bytes` 改为 1073741825 | `LIMIT_EXCEEDED` | 2 |
| 将 copy 的 `path` 改为 `assets/../outside` 或 `assets/aux.txt` | `UNSAFE_PATH` | 3 |

在项目根执行 `python -B -m unittest discover -s tests -p test_manifest.py -v` 复验字段、边界和关系。路径的实际打开与附件完整性由独立测试覆盖。

如已有 PowerShell 7.7，可在项目根用另一实现离线检查三组样例的结构。预期三次均返回 `True`。

```powershell
foreach ($name in 'missing', 'copy', 'reference') {
    Test-Json -LiteralPath "examples/$name/manifest.json" -SchemaFile schemas/manifest.schema.json
}
```
