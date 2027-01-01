# 离线构建、安装与卸载

只读交接文本无需安装。需要命令行时，可从受信任的本地源码构建 wheel，装进专用虚拟环境。工作材料、授权表、隔离收件和备份都应单独保存，避免删除环境时误删资料。不要运行交接包内提供的安装程序。

## 构建两次并校对

以下 PowerShell 命令从可信项目根执行。示例使用 Windows、CPython 3.11.15 和内置的 pip 24.0。请选择本人控制的本地临时路径，避免共享、链接、网络挂载、同步目录和含 `#!` 的路径。每次运行都使用新目录。

```powershell
$repo = (Get-Location).Path
$demo = Join-Path ([IO.Path]::GetTempPath()) ("cp-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $demo -ErrorAction Stop
New-Item -ItemType Directory -Path "$demo/a", "$demo/b" -ErrorAction Stop
python -I -B -S tools/build_wheel.py --out "$demo/a"
if ($LASTEXITCODE) { throw "首次构建失败" }
python -I -B -S tools/build_wheel.py --out "$demo/b"
if ($LASTEXITCODE) { throw "第二次构建失败" }
$name = "carrypage-0.3.0.dev0-py3-none-any.whl"
$wheel = Join-Path "$demo/a" $name
$hash = (Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash
if ($hash -ne (Get-FileHash -LiteralPath "$demo/b/$name" -Algorithm SHA256).Hash) { throw "构建结果不同" }
$hash
```

[构建脚本](../tools/build_wheel.py)要求指定已有目录。它逐个读取 `carrypage/` 下列模块的 `.py` 文件和根目录 [LICENSE](../LICENSE)，每项上限 1 MiB。版本来自 `__init__.py` 的字面量，构建时不导入项目。禁止使用链接或硬链接充当源码。没有目录扫描，也不收录样例、开发交接、授权表、测试、缓存或隐藏配置。白名单内的源码内容仍需人工审查。

```text
__init__  __main__  assessment  atomic  cli  core  errors
grants    inbox     local       manifest safeio terminal view
```

归档固定顺序、时间戳、文件属性和平台标识，按原始字节存储。另生成 `METADATA`、`WHEEL`、`entry_points.txt` 和带逐项 SHA-256 的 `RECORD`，共 19 项。相同构建脚本、解释器和输入字节可复现，换行符变化也会影响结果。构建先写同目录临时文件，以无覆盖方式发布。重用同名目标退出 1。摘要只支持比对字节，无法证明来源。这里没有签名、上传或发布操作。

## 在专用环境安装并演示

继续使用上面的变量。用虚拟环境内解释器的绝对路径，无需激活环境或修改 PATH。`-I` 隔离当前目录、用户站点和 Python 环境变量。安装后要加载虚拟环境中的包，请保留站点初始化。下面暂时禁止 pip 加载外部配置，退出后还原。

```powershell
$venv = Join-Path $demo "env"
python -I -B -m venv $venv
if ($LASTEXITCODE) { throw "创建环境失败，请检查 ensurepip 和临时路径长度" }
$py = Join-Path $venv "Scripts/python.exe"
$cli = Join-Path $venv "Scripts/carrypage.exe"
$oldConfig = $env:PIP_CONFIG_FILE
try {
    $env:PIP_CONFIG_FILE = "nul"
    & $py -I -B -m pip --isolated --require-virtualenv --disable-pip-version-check --no-cache-dir install --no-index --no-deps --no-compile $wheel
    if ($LASTEXITCODE) { throw "离线安装失败" }
} finally {
    $env:PIP_CONFIG_FILE = $oldConfig
}
Push-Location -LiteralPath $demo
try {
    & $cli --version
    & $py -I -B -m carrypage inspect "$repo/examples/copy"
    & $py -I -B -m carrypage receive "$repo/examples/missing" --dry-run --json
    & $py -I -B -m carrypage verify "$repo/examples/copy" --json
    & $py -I -B -m carrypage verify "$repo/examples/reference" --json
} finally {
    Pop-Location
}
```

预期版本为 `0.3.0.dev0`。预览副本时表格仍为 `unchecked`。随后依次为缺表 `partial`、完整副本 `ready`、未授权引用 `partial` 且 `denied`。只有副本核验读取 57 字节 CSV。四次检查均应退出 0，工作始终未执行。样例留在仓库，用户可另行选择自己的输入。

直接运行 `carrypage.exe` 依赖可信解释器、环境变量和脚本路径。若宿主设置过 `PYTHONPATH` 或当前目录含不可信代码，请使用上面的 `& $py -I -B -m carrypage`。实测 pip 24.0 生成的 Windows 启动器在解释器路径含 `#!` 时退出 1，隔离模块入口仍可用。另有过长的 Windows 临时路径触发 `ensurepip` 解包 setuptools 时的 WinError 206。请为虚拟环境选择较短的普通本地路径。

## 用户决定保留与清理

如有中断事务，卸载前可按[清理说明](atomic.md)对指定目录预览，再分别批准读取和删除。普通交接包、已接收目录和无效标记不属于自动清理范围。确定卸载此专用环境中的 CarryPage 后，在同一 PowerShell 会话运行以下命令。

```powershell
$oldConfig = $env:PIP_CONFIG_FILE
try {
    $env:PIP_CONFIG_FILE = "nul"
    & $py -I -B -m pip --isolated --require-virtualenv --disable-pip-version-check --no-cache-dir uninstall -y carrypage
    if ($LASTEXITCODE) { throw "卸载失败" }
} finally {
    $env:PIP_CONFIG_FILE = $oldConfig
}
Test-Path -LiteralPath $cli
& $py -I -B -c "import importlib.util; print(importlib.util.find_spec('carrypage'))"
```

应分别看到 `False` 和 `None`。卸载保留独立存放的材料、回执和两份 wheel。查看 `$demo` 后，可在文件管理器仅删除自己确认不再需要的构建目录和专用环境。环境中可能有 pip、setuptools 和 Python 字节码缓存。无需修改系统 Python。卸载不会撤销外部副本或删除系统备份。

## T18 复验边界

```powershell
python -B -S -m unittest discover -s tests -p test_install.py -v
```

- [自动测试](../tests/test_install.py)用两份相同源码核对构建字节、逐项摘要、白名单和同名拒绝。合成相邻文件不得读取或打包。系统禁止创建硬链接时，该项明确跳过。
- 安装测试用 `venv --without-pip`，直接从 CPython 的 `ensurepip/_bundled` 运行 pip wheel 中的 `pip`。测试前后均核对环境内没有第三方发行包，安装期间只有 CarryPage。子进程从空白环境变量清单开始，使用专用临时目录和绝对路径，禁用 pip 索引、依赖下载、版本检查及缓存。Windows 临时路径含 `#!` 时，仅将虚拟环境移到仓库下新建的独立临时目录，测试结束随即删除。
- 仓库外工作目录放入同名伪模块和三组合成样例。实跑控制台命令，检查模块来源。真实中断测试进程后，先验证清理预览和非交互拒绝，再由测试程序通过已安装库模拟批准，仅清除所选 7 字节临时材料。卸载后检查入口、可导入包和发行元数据均已移除，逐字节比对保留材料。
- 构建和运行只用 Python 标准库。项目许可为 Apache-2.0，CPython 随附 PSF License Version 2 等许可。本机内置的 pip 24.0 wheel 为 2,110,226 字节，负责安装和卸载。常规 venv 在此解释器上还会展开 1,256,281 字节的 setuptools 79.0.1 wheel。两项工具主许可均为 MIT，随附组件保留各自许可。两项都未打入 CarryPage。安装后运行无额外第三方包要求、模型调用或常驻进程。
- 本机验证仅覆盖 Windows 上的干净虚拟环境，复用受信任的主机解释器与操作系统。未验证全新系统、其他平台、不同打包工具、同权限恶意进程、断电恢复或系统级断网。发行版若缺少 `venv` 或 CPython 内置 pip wheel，T18 需要另备有这些组件的可信本地 Python。文本路径不受影响。
