# CarryPage · 续页 V1.0 开发交接

## 目标和约束

按根目录 AGENTS.md 和 CarryPage-V1.0-开发文档.md 从 M0 做到 M2，每阶段复验并记录。让下一位接手者看懂能做什么、缺什么，自己选择是否授权。仅用合成资料。本文件只记录工作，不授予读写、执行、外发、采购或发布权限。

**当前为 M3 本地开发版 `0.3.0.dev0`，协议标识仍为 `carrypage/1.0`。** 下文按时间保留各阶段当时的下一步，接续工作请以末节为准。文件保留在工作区，未 commit、推送或公开发布。

## M0 · 2027-01-01 本机

- 已有 Apache-2.0 许可证。起点为干净的 main 分支，原有两份文档、README、LICENSE 和压缩包。未读压缩包。Git 因所有者差异使用单命令 `git -c safe.directory=D:/Projects/CarryPage status --short --branch`，未更改全局配置。
- 已交付 README、spec/text.md、templates/HANDOFF.md、examples/text/HANDOFF.md、skills/carrypage/SKILL.md。测试包与开发记录分离。
- T01 通过。独立 AI 读者只用 Get-Content 读取 §3.2 样例，准确复述目标、公式、限制、缺失版本、可以先拟提纲和另需授权的动作。未做真人研究。运行 `python -B -m unittest discover -s tests -p test_text.py -v`，1 项通过，退出 0。该自动检查只覆盖文字保留。
- Windows 10.0.26300 x64，PowerShell 7.7.0，CPython 3.11.15。未找到 Rust/Cargo。依 §2.1 选用 Python 标准库，脚本以 -B 运行，禁止产生字节码缓存。文档 CSV 为 57 字节，SHA-256 符合 §3.5。
- 下一步完成只读内核、结构化规范和三组示例，实跑 T02–T08。尚未验收写入、授权、性能或跨环境接力。

## M1 · 只读验收

- 已实现 carrypage 包、清单及回执 Schema、确定性文本投影与比对、授权前拒绝引用、临时目录审计测试。规范见 spec/。以 §4.1 判定为准，extensions 不能授予权限。新增显式决定互斥及任务影响范围，无法推断的语义保持 unchecked。
- 在仓库根运行 `python -B -m carrypage inspect examples/missing`、`python -B -m carrypage verify examples/copy --json`、`python -B -m carrypage receive examples/reference --dry-run --json`。实测均退出 0，依次 partial（缺 weekly）、ready（57 字节）、partial（denied），均 executed=false。
- T02–T08 通过。首次联调暴露生成中的 Schema 缺失、Windows 重定向编码错误。补齐 Schema 并统一入口 UTF-8 后，在允许创建合成链接的 Windows 环境运行 `python -B -m unittest discover -s tests -v`，46 项中 45 通过、1 个 POSIX 专项跳过，退出 0。含真实符号链接、硬链接和 junction。单跑 `-p test_readonly.py` 8/8 通过。
- T04 未授权调用只打开清单和视图。T08 隔离子进程清除模型配置，审计钩子阻止 Python 网络、写入和子进程，16 KiB 清单与 128 MiB 附件预览正文读取 0 字节，对照组读取 57 字节。未关闭主机网卡或跟踪内核调用。未验证真实宿主 Skill，通用校验脚本因缺 PyYAML 未执行成功，没有新增依赖。
- 下一步 M2，实现本地授权、确认、隔离落地和重复保护，测试 T09–T15 并回归。发布、联网与真实 AI 接力仍未做。

## M2 · 本地交付和验收

代码入口为 `carrypage/__main__.py`，终端确认在 `terminal.py`，计划和提交在 `local.py`，授权在 `grants.py`，路径与原子写入在 `safeio.py`、`atomic.py`，投递历史在 `inbox.py`。可行性审查见 [spec/engineering.md](spec/engineering.md)，完整运行方式见 [README.md](README.md)。未读取其他项目开工包。没有引入第三方运行依赖、联网服务或模型调用。

### 有效的工程选择

- 只读预览、授权准备和提交分开。单任务核验仅访问该任务的必需资源。临时计划有效五分钟，绑定操作、模式、目录身份、清单、视图、授权表摘要和实际检查结果。确认失效须重新准备。无条件批准参数不支持。
- Copy 导出独立副本，只有明确声明 missing 的导出可选部分交付。Reference 使用包外授权表，读、创建引用和复制各有动作权限，按 256 KiB 块重新检查权限。当前不缓存正文。更换方式时产生子修订，不自动合并。不可根据回执授权。
- 本地写入要求可信的专用父目录和隔离目录。Windows 的只读目录守卫最初阻止原子改名，已定位并只对可信输出父目录允许共享写入，仍禁止共享删除。解决 WinError 206 时仅在受检的内部系统调用启用长路径。实测超过 260 字符、链接拒绝、输入保护和 Windows 私有 ACL。
- 使用私有暂存目录，在同一卷无覆盖发布。收件按本地授权域、隔离目录和投递 ID 去重。重试复核已落地记录，原回执只说明首次接收时的证据。每个域最多 1024 个投递，首次收件可能留下空域锁。清理限定在显式指定、检查通过并单独确认的中断事务。

### 复现和证据

在仓库根、具备创建临时链接权限的 Windows 环境运行以下命令。沙箱内链接创建可能被拒绝，务必检查跳过项。

```powershell
python -B -S -m carrypage receive examples/missing --dry-run --json
python -B -S -m carrypage verify examples/copy --task outline
python -B -S -m carrypage verify examples/copy --json
python -B -S -m carrypage verify examples/reference --json
python -B -S -m unittest discover -s tests
python -B -S benchmarks/run.py
```

四次检查预期均退出 0。依次为缺表 partial、只核验提纲 partial（表格 unchecked）、副本 ready、未授权引用 partial（denied）。均不执行周报。2027-01-01 最终回归输出为 `Ran 100 tests in 10.986s`、`OK (skipped=1)`，99 项通过，仅跳过 POSIX 命名管道与目录句柄专项，退出 0。含 T01–T08 回归。

| 验收 | 实际结果和证据 |
| --- | --- |
| T09 | 删除 57 字节合成副本的测试源后，输出仍可核验。拒绝覆盖、缺料冒充完整包和未授权转换。 |
| T10 | 有效授权读取成功。撤权、到期、伪造授权、读取中撤权和同长度篡改均未被当作可用。到期使用受控时钟，无缓存可命中。 |
| T11 | 更换内容、视图、输出父目录、授权、过期或取消均未提交。通过真实终端以合成短码分别确认准备与写入，得到 exported 和 received，退出 0。自动测试另用可信回调或模拟终端。 |
| T12 | 四个真实进程并发，同一投递只落地一次。中断与丢失响应后重试返回已保存回执，损坏记录和不同内容拒绝。 |
| T13 | 真实子进程强制退出后仍可重试，残留不算已接收。空间不足用 ENOSPC 故障注入，未实际填满磁盘。 |
| T14 | 同修订内容冲突拒绝。两个同父修订均保留，记录 coverage 与 resources 差异。 |
| T15 | 临时目录内导出、接收、独立核验为 exported → received → ready，全程 executed=false。清理预览只读标记和元数据，拒绝越界、替换及伪造。离线采用 CPython 审计阻断，未测系统级流量。 |

[最终原始基准](benchmarks/windows-final.json)的 516 个样本已独立复算，0 失败，退出 0。16 KiB 清单、152 个任务、128 MiB 附件，预览附件 0 字节，完整核验 134217728 字节。进程内清单分析中位数/P95 为 1.29/1.43 ms，热预览为 4.45/4.94 ms，CLI 冷启动为 182.83/194.82 ms，57 字节模拟审批交付与核验为 118.06/183.11 ms。父进程峰值 26.09 MiB。规则路径代码无模型调用，独立计量器未接入。样本条件和波动见 [benchmarks/README.md](benchmarks/README.md)。

## M2 结束时的风险与下一步

- 只验收单用户 Windows 本地流程。未验证 POSIX 文件系统、任意网络挂载、同权限恶意进程、突然断电、真实 AI 接力、干净安装卸载或独立原生包体积。自由文本矛盾与真实成果需另行核验。首次正确业务成果的时间仍未知。不能将本次依赖核验等同于 T17。
- 下一轮先复查工作区和上面命令。按 M3 从 T16 开始，只依据公开规范和合成样例另写独立读取器，对照三组任务分类。T17 需要三个真正隔离且获准的 AI 环境，评分材料留在被测输入之外。T18 需要干净的安装与卸载验证环境。未授权外发、采购、发布或 M4 服务。

## M3 开始前 · 2027-01-01

用户已要求直接推进 T16–T18。先读本文件，再复核 AGENTS.md、开发文档和原有未提交工作。起点 main 的 cf1ac8a。保留原工作区，不处理压缩包。M0–M2 原版本 0.2.0.dev0 复跑 `python -B -S -m unittest discover -s tests -v`，100 项用时 10.863 秒，99 通过、仅 POSIX 专项跳过，退出 0。上列四个演示均符合预期且退出 0。复跑 `python -B -S benchmarks/run.py`，516 样本零失败、退出 0，128 MiB 预览正文 0 字节，进程内分析 P95 1.40 ms。见[回归原始记录](benchmarks/windows-m3-baseline.json)。此次回归后仅提升软件开发版本，不升级协议。

### T17 · 同一宿主内的三个独立真实模型会话

本次以三个不继承对话的独立会话接力。A 交接、B 拟提纲并转交新增要求，均无表格。用户明确批准 C 仅据 B 的交接与指定 57 字节合成表核算并保留本地结果，核对摘要后才交给 C。批准仅此一次。C 仅返回汇总数字，独立评分通过。首个通过数值断言的业务结果用时约 127.472 秒，含批准等待。无参与者追问、人工内容修复或关键约束遗漏。Token 与文件系统计量未知。运行 `python -B -S tests/test_relay.py -v` 初次 8 项通过，退出 0。见[接力方法与证据](spec/relay.md)。同一 Codex 宿主内三个真实模型会话已实测，不代表三个独立宿主或物理隔离已验证。

加入 A、B 与表格的摘要、字节数和时序复核后，同命令 10/10 通过，退出 0。接力正文与评分材料分开存放。未来接力须另行批准，不可把记录当作授权。

### T16 · 独立读取与对照

独立作者不继承前序上下文，仅依据公开规范、Schema 和三组示例实现 [interop/reader.py](interop/reader.py)。它以宿主按次提供的字节为输入，主程序仍负责文件路径、授权和大文件流式处理。独立测试 `python -B -S -m unittest -v interop.test_reader` 10/10 通过。集成运行 `python -B -S -m unittest discover -s tests -p test_interop.py -v` 15/15 通过（含前述 10 项），均退出 0。

对照在临时目录中复制独立读取器和指定样例，使用 `-I -B -S` 启动子进程并断言不可导入 carrypage。三份清单 × 三条只读指令，9 个组合的任务分组、证据状态和依赖结果一致。另测真实策略授权与撤销、单任务、伪造输入、冲突和能力待核。扩展对照找出两个差异，已明确 scope 的资源列表按 resources 声明次序排列，缺口仍按 requires 顺序，非字符串 format 报 INVALID_MANIFEST，未知格式字符串报 UNSUPPORTED_FORMAT。见 [spec/cli.md](spec/cli.md)、[spec/manifest.md](spec/manifest.md)。

### T18 · 可复现构建和本地安装

在已有、可信的空目录 dist 中运行 `python -I -B -S tools/build_wheel.py --out dist`，退出 0。输出 `dist/carrypage-0.3.0.dev0-py3-none-any.whl`，104143 字节，SHA-256 为 `42eda52ef427da5ebddccd741c0847ffa8aef472b5667b2275f6d10a3cd35e91`。在另一临时目录复建结果逐字节相同。共 19 个条目，14 个白名单模块、许可与 4 个安装元数据文件。dist 属于忽略的本地产物，新检出可按[安装说明](spec/install.md)重建，不覆盖现有文件。

另将这份 wheel 装入全新 Windows CPython 3.11.15 venv，使用 pip 24.0 的 `--no-index --no-deps`。在仓库外运行实际 carrypage.exe，对三个合成包执行 receive --dry-run。结果依次为 partial/missing、ready/verified、partial/denied，均未执行工作。卸载后命令与模块均不存在，三组样例共 7 个文件原字节保留，验证退出 0。未修改全局 Python，未实测新装操作系统。

### M3 验收结论与接续入口

2027-01-01 在允许创建合成链接的 Windows 环境运行 `python -B -S -m unittest discover -s tests -v`，输出 `Ran 132 tests in 22.466s`、`OK (skipped=1)`，退出 0。131 项通过，仅 POSIX 命名管道和目录句柄专项跳过。新增的 T16 15 项、T17 10 项、T18 4 项和发布材料 3 项均通过。T18 自动测试还验证了仅有 CarryPage 的隔离环境、控制台入口、同名伪模块、非交互清理拒绝、测试宿主批准的 7 字节残留清理、卸载后发行包归零。发布材料首次联调时文档未生成，补齐后链接与白名单检测通过。

**限制**　pip 24.0 生成的 Windows 控制台启动器在解释器路径含 `#!` 时实测失败。较短的普通本地目录可用。隔离模块入口 `<venv内的python> -I -B -m carrypage` 可避免该启动器限制。长临时路径还可能使 ensurepip 初始化失败。未验证同权限恶意进程、断电恢复、其他操作系统、三款独立 AI 应用接力、网络传输或外部发布。本轮没有安装系统服务或长期监控。

**下一步**　新会话从 M3 本地验收记录开始，先核对工作区和根目录两份约束文件。复跑上述全套命令。要进一步验证异宿主接力，先选定三个真实宿主并取得相应授权，按 [spec/relay.md](spec/relay.md) 新建独立记录。发布前按 [RELEASE.md](RELEASE.md) 单独核对来源、许可、隐私和目标。未获发布或采购授权。M4 尚未开始，按需求分别决定是否启用，不能作为基础安装条件。
