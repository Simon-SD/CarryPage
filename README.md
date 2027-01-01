# CarryPage
CarryPage 是一个开放的 AI 工作交接协议和轻量参考实现。它把目标、进展、决定、约束、材料及下一步组织为可携带的工作状态。在新的对话、应用或设备上，用户先看到可以继续的部分，再决定是否获取更多材料或开展工作。

## 用一份文字开始

1. 在普通编辑器打开[两店周报](examples/text/HANDOFF.md)。已确认净订单的算法。缺表时可以先拟提纲，不能估算订单量。
2. 将[中文模板](templates/HANDOFF.md)填好，保留不确定项、来源和范围，保存为 UTF-8 的 `HANDOFF.md`。
3. 核对将交出的具体内容，再自行决定是否把文字复制给接手人。纯文本无法证明来源或授予执行权限，已交出的副本无法保证收回。

这条路径无需安装程序。另见[文本约定](spec/text.md)与[供宿主使用的 Skill](skills/carrypage/SKILL.md)。项目采用 [Apache-2.0](LICENSE)。工作材料由用户控制。

## 在本机验证两店周报

当前为软件开发版 `0.3.0.dev0`，协议为 `carrypage/1.0`。以下命令从可信的仓库根目录运行，已在 Windows 上用 CPython 3.11.15 验证。仅用标准库，`-B` 禁止生成字节码缓存，`-S` 跳过第三方站点包。无需账户、服务、模型或联网。

```powershell
python -B -S -m carrypage inspect examples/missing
python -B -S -m carrypage receive examples/missing --dry-run --json
python -B -S -m carrypage verify examples/copy --task outline
python -B -S -m carrypage verify examples/copy --json
python -B -S -m carrypage verify examples/reference --json
```

| 检查 | 提纲 outline | 核算 compute | 整体 |
| --- | --- | --- | --- |
| [缺少汇总表](examples/missing/HANDOFF.md) | 就绪 | 缺 weekly 的 2026-W51-approved 版本 | partial |
| 只核验提纲需要的资源 | 就绪 | 未读取表格，待核 | partial |
| [补齐并核验副本](examples/copy/HANDOFF.md) | 就绪 | 就绪 | ready |
| [引用未获授权](examples/reference/HANDOFF.md) | 就绪 | denied，不探测目标 | partial |

检查都返回 `executed=false`。退出码 0 仅表示请求成功。验证通过仍需单独核实来源、业务口径和工作成果。若想比较篡改后的行为，在临时副本中改动 CSV 的任一字节，核验应返回 `INTEGRITY_FAILED` 和退出码 4。自动测试已经覆盖该用例。

## 本地导出和隔离接收

以下 PowerShell 演示会在个人临时目录下创建全新的演示目录。请在前一步成功后继续。可随时在提示处按回车取消。首次输入界面给出的短码允许准备读取，第二次核对本次计划后才提交。命令不会自行执行工作。

```powershell
$demo = Join-Path ([IO.Path]::GetTempPath()) ("carrypage-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $demo
New-Item -ItemType Directory -Path "$demo/inbox"
python -B -S -m carrypage export examples/copy --mode copy --out "$demo/snapshot"
python -B -S -m carrypage verify "$demo/snapshot" --json
python -B -S -m carrypage receive "$demo/snapshot" --inbox "$demo/inbox" --delivery-id demo-001
```

- Copy 形成独立副本。导出仅返回 `exported`，发出的副本无法保证收回。输出位置已存在会拒绝。显式缺失的材料需要另加 `--allow-partial`。
- 接收选择专用、可信的本地隔离目录。成功后显示 `received`、相对包位置与首次接收时的状态。重复相同投递会核对实际记录，返回原回执。演示产物保留在 `$demo`，由你控制。仅在确认不再需要后自行处理。
- Reference 需要单独的[本地授权表](spec/grants.md)。按示例创建你控制的授权文件，核验只需 `read`，要从副本导出引用还须 `reference`。将 `$policy` 指向该文件后可运行下列命令。不要把授权表放进包内。

```powershell
python -B -S -m carrypage verify examples/reference --policy "$policy" --json
python -B -S -m carrypage export examples/copy --mode reference --policy "$policy" --out "$demo/reference"
```

非交互写入返回 `CONFIRMATION_REQUIRED`。清理仅面向明确选定的[中断事务](spec/atomic.md)，不会自动清空收件、源文件或其他交接包。更多细节见[命令和错误](spec/cli.md)、[隔离收件](spec/inbox.md)及[安全边界](SECURITY.md)。

## 离线交付与互操作

本地构建不下载依赖。以下命令在仓库根下新建一个输出目录并打印安装包的 SHA-256。目标同名文件已存在时构建会停止。

```powershell
$output = New-Item -ItemType Directory -Path ("dist-" + [guid]::NewGuid().ToString("N"))
python -I -B -S tools/build_wheel.py --out $output.FullName
```

从[离线安装与卸载](spec/install.md)了解如何在专用虚拟环境使用 `carrypage` 命令。wheel 只包含程序、许可与安装元数据。卸载不清理用户交接资料。此开发版没有公开发布。

| 复验目标 | 入口 | 已验证范围 |
| --- | --- | --- |
| T16 协议互操作 | [独立读取器](interop/README.md) | 依据公开规范另行实现，在不含主程序的进程中核对 3 个样例、3 种只读操作 |
| T17 AI 接力 | [过程与评分](spec/relay.md) | 同一 Codex 宿主内三个独立模型上下文。缺表时只拟提纲，获准补表后只交付汇总数字。跨宿主未测 |
| T18 本地交付 | [预发布检查](RELEASE.md) | Windows 全新虚拟环境中离线安装、仓库外运行、卸载与数据保留。其他操作系统尚未验收 |

## 复验与开发

```powershell
python -B -S -m unittest discover -s tests -v
python -B -S benchmarks/run.py
```

测试使用临时合成资料。T18 使用 CPython 自带的 venv 与 pip。T17 只复核已保存的观察记录，运行测试不会再次调用模型。若没有创建链接的权限，相关用例会明确跳过。基准包含 128 MiB 附件及复制、压缩对照，建议有 350 MiB 可用临时空间。参阅[基准与原始样本](benchmarks/README.md)和[开发交接](HANDOFF.md)。网络传输和基站未交付。

实现自有读取器时，先读[清单](spec/manifest.md)、[文本投影](spec/view.md)、[依赖与回执](spec/receipt.md)。再用[清单 Schema](schemas/manifest.schema.json)和[回执 Schema](schemas/receipt.schema.json)核对结构。重复键、关联和文件权限仍须独立检查。[工程选择](spec/engineering.md)与[贡献方式](CONTRIBUTING.md)说明开发边界。
