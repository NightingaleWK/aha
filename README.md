# aha · 用量与费用

aha 是 Windows 本机 Codex 用量、参考费用和额度分析工具。它长期记录逐笔用量，支持按项目、时间和模型查看参考费用、Token 与请求数。双击 `aha.exe` 后在浏览器使用，运行环境和 SQLite 均内置；消费和项目关系长期保存在 aha 自己的数据库。

## 下载与版本

正式版本统一在 [GitHub Releases](https://github.com/NightingaleWK/aha/releases) 提供 Windows x64 单文件 EXE、中文版 What’s New 和 SHA256 校验信息。当前运行版本显示在程序页面右上角；下载后可改名为 `aha.exe` 使用。程序仍在本机离线运行，本轮没有增加联网检查更新或自动安装。

开发采用发布 PR：功能合入 main 后自动汇总下一版的版本号和说明，维护者合并发布 PR 后由 GitHub Windows 环境构建验证，再公开 Release。构建或验收未完成时只保留候选/草稿，首次启用是否已完成以真实 Releases 和 Actions 运行结果为准。维护步骤见 [发版说明](docs/RELEASING.md)。

## 使用

1. 首次使用时打开“数据来源”，确认 Windows 的 Codex 目录和要接入的 WSL 发行版。路径留空时从所选环境发现当前 Codex 目录。WSL 内需要可用的 Python 3。绑定后每次启动自动同步一次，平时也可点“立即同步”。
2. Windows 和 WSL 各自显示读取状态、已核对的范围和上次成功时间。一端不可用时仍可接续另一端，已有台账也可继续查询。换机及还原后在新台账中重新确认来源。
3. 在“项目管理”新建项目并选择一个或多个工作目录，点击“查看关联影响”，核对各目录记录数、参考费用和原项目→目标项目变化，再“确认保存并关联”。一次确认将这些目录内有明确依据的已有记录整体归入项目，旧人工分到其他项目的记录也统一迁入；以后新会话、旧会话新增及稍后才识别目录的用量随同步自动关联，无需逐条选择或勾选整个会话。已有项目点击“确认目录关联”采用同一流程，升级不会自动重算旧项目；同一目录转移时同时调整原项目的目录和费用。
4. “用量与费用”默认查看近 14 天。切换项目后自动查询。时间可选快捷范围，也可精确到分钟。确认时间后更新，取消保留原结果。点费用趋势中的日柱可查看当天汇总，完整范围仍显示在筛选栏。
5. 合计使用已核实的逐笔明细，包括以前用于报销的有效用量。可按日、按模型或逐条查看。在逐条记录中可以看到待核对状态，并从用量页面进入数据核对。新用量按内置模型参考价估算，旧用量沿用已保存金额，缺价会单独提示。
6. 误关网页后再次双击 `aha.exe` 可找回页面。同一资料目录只运行一个服务。Windows 托盘支持双击打开，右键有“打开 aha”和“退出程序”。页面也提供“退出程序”。

时间范围采用北京时间和明细实际发生的时刻，手动结束时间包含该分钟。选择跟随当前时刻时，每次更新才推进查询结束时刻。

目录绑定以整组目录为单位。目录缺失或有冲突的明细可在高级资料处理中核对。不同项目的父子目录重叠时，先调整目录范围。换机时可将新目录追加到原项目。停用目录会停止未来识别，已有归属继续使用原依据。目录归属有误时可调整目录所属项目。

同期间待归属的明细单独提示。按项目查询时，费用和用量依据已确认的项目归属统计。

首次换用支持单实例的新版前，请先正常退出旧版；旧 EXE 不具备新版的互斥机制。不同资料目录仍可独立运行，退出只影响对应实例。

### 周期统计

在左侧打开「周期统计」，首次通过「额度来源」确认属于同一个 Codex 主周额度账号的来源，再点击「同步资料」。可按开启方式切换和对比历史周期，查看实际时间、最近一次账户额度快照、项目分布和逐笔明细。提前重置会保留原周期。已在桌面端核实的开启方式可在「查看重置依据」补记。采样缺失或边界不清时，可以查看覆盖范围和待核对记录。

## 历史保留与核对

同步只读 Codex 会话和压缩归档。已读文件从已确认进度继续，日志复制到另一端或归档后会按事件证据去重。正在写入的尾行待完整后继续处理，来源不可达或记录形态存在疑问时显示覆盖提示。清理源日志不会删除 aha 已保存的事实。

较早账本中的 CC Switch 日汇总已退出活动统计。旧逐笔明细、参考金额和项目归属可继续查询。补采与已入账明细可能重复时，可在数据核对中查看依据。内部用量投影版本仍为 `23`。

## 换电脑与完整备份还原

“备份与还原”生成完整 `.aha-backup`，包含台账、项目与目录依据、核对记录，以及资料内的旧报销记录和全部原包。完整备份包含个人资料，请存放在自己可控制的位置。换机、还原或重要资料调整前先保存一份完整备份，平时定期另存到不同存储；仅留在同一块磁盘不能防磁盘损坏。

还原后重新确认本机 Codex 来源，已确认事件可以去重接续。旧日志缺失时，已保存的目录依据和历史仍可查。编辑原项目追加新目录，预览影响并确认后继续自动关联。

旧版本已经使会话目录失效时，在“项目管理 → 检查历史关联恢复”预览 aha 留存的历史依据。唯一有效目录可恢复并按当前项目规则重建关联；仅能找回目录或存在冲突的部分继续进入待归属清单，供批量确认，无需找回旧电脑日志。

schema 3 至 7 的台账升级前会在资料目录的 `backups` 中生成完整回退备份，然后迁移到 schema 8。旧版完整备份可还原到独立目录并升级。需要回退时，用与旧库配套的 EXE 还原升级前备份并打开还原目录。

还原先校验数据库、索引、文件和原包 SHA，再生成**新的资料目录**。完成后点“打开还原台账”。默认双击 EXE 打开默认资料目录。恢复台账确认本机来源后可继续同步。

离线操作也可使用同一个EXE（目标备份文件和还原目录都必须尚不存在）：

```text
aha.exe --data-dir EXISTING_DATA --backup NEW.aha-backup
aha.exe --restore-backup SAVED.aha-backup --restore-dir NEW_DATA_DIRECTORY
aha.exe --data-dir NEW_DATA_DIRECTORY
```

运行中的资料请使用完整备份，确保一并保全 WAL 已提交数据和历史原包。完整恢复用于在独立目录重建一份账本。

## 旧报销资料

报销页面、材料生成、CSV 和打印说明随报销流程退役。已有原 ZIP 按原始字节保存在资料目录的 `packages` 和完整备份中。需要按编号查看已保存的历史时，可用配套旧版还原升级前的完整备份到独立目录，然后打开该目录。

## 从试用版本重建

v0.3.0 起的正式台账使用 schema 3，当前支持 schema 3 至 7 台账升级到 schema 8。schema 1 和 2 属于旧试用资料，需用旧版和完整恢复副本单独保全。

本项目当前重建授权仅针对尚未正式使用的试用资料。工具 [rebuild_trial_data.py](scripts/rebuild_trial_data.py) 默认只盘点；依次执行 inspect、extract、apply、import-history。inspect 记录逐文件指纹及保护路径，extract 校验并独立保全aha 旧留存中的用量投影；apply 在退出旧程序、指纹和文件集未变化、历史已保全且备份校验成功时，才删除清单中的旧aha试用文件；import-history 将保全用量导入新台账。具体参数见各子命令 `--help`。

未知文件、CCS原件/sidecar/历史库/SQL、未保全用量、符号链接及嵌套输出都会阻断清理。不要递归删除父目录或按扩展名扫库。失败保留输入和恢复副本；回退先退出所有版本，再隔离新资料并恢复配套旧目录，不能混用数据库与材料。

## 本机资料与隐私

Windows默认 `%LOCALAPPDATA%\aha`，Linux默认 `${XDG_DATA_HOME:-~/.local/share}/aha`。`aha.sqlite3` 保存行式事实、修订/核对、归属、精确统计和旧报销历史。`packages` 保存已登记的原 ZIP。历史来源和重建恢复副本独立保管，程序不自动清理长期事实。

程序在本机读取会话的用量与必要元数据。完整备份含有本地台账和来源关系，请按私有资料保管。

服务仅监听127.0.0.1，校验Host/Origin/CSRF，资源内置。本次随机启动地址换取按端口隔离的Cookie；`runtime.json` 含临时地址与实例身份，退出删除，不应分享、提交Git或放进材料。资料目录中的 `.instance.lock` 是持久的运行锁文件，退出后保留；不要通过删除它解除运行占用。

## 开发与检查

项目使用 OpenSpec 管理开发变更。新需求和跨客户端续办从[开发工作流](docs/development/workflow.md)开始。修改前阅读相关[正式规范](openspec/specs/)和[工程与验收约定](docs/development/engineering.md)。Python3.12+；SQLite须通过运行时门禁。使用任务隔离环境，避免修改系统或工具bundled依赖：

```bash
python -m venv .venv
.venv/bin/python -m pip install -e . -r requirements-dev.txt
.venv/bin/python -m aha --data-dir .aha-data/dev --port 0 --no-browser --no-tray
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m ruff check src tests scripts
.venv/bin/python -m mypy src/aha
.venv/bin/python -m compileall -q src/aha
node --check src/aha/web/app.js
node --check src/aha/web/form-controls.js
node --check src/aha/web/time-range-picker.js
node --check src/aha/web/quota-cycles.js
node --test tests/web_state.test.cjs
```

Windows使用 `.venv\Scripts\python.exe`。开发/测试必须指定隔离data-dir。`--port 0` 自动选择新服务端口，复用已有实例时沿用原端口；不加 `--no-browser` 自动开浏览器。`--no-tray` 用于无桌面的命令行运行，`--no-browser` 本身不会关闭 Windows 托盘。控制台输出 `AHA_URL=...`，无控制台时从私有runtime.json取本次地址。Windows Node读取WSL UNC路径失败时可从stdin检查同一脚本，见前端质量规范。

## 可复现规模验证

[benchmark_ledger.py](scripts/benchmark_ledger.py) 仅生成合成样例，固定seed、项目/模型分布、历史跨度、待核对分布和修订；实际Store小样本链路及完整projection抽样对账独立校验。需要可容纳数据库的本机物理磁盘，使用独立合成资料。

```bash
.venv/bin/python scripts/benchmark_ledger.py --rows 1000000 --seed 20261028 --data-dir .aha-data/bench/1m --output .aha-data/bench/1m-seed.json --fast-seed --skip-queries
.venv/bin/python scripts/benchmark_ledger.py --rows 1000000 --seed 20261028 --data-dir .aha-data/bench/1m --output .aha-data/bench/1m.json --query-only --sync-samples 100 --sync-added 10000 --sync-revised 1000
```

千万条将 rows 改为 10000000，并使用另一新目录。fast-seed只加速夹具准备，之后恢复生产索引/参数；query-only从新进程按正常配置测量。默认预热10次/采样100次，含首/中/深游标、月/年统计、固定10000条来源窗口、内存与EXPLAIN。进程冷启动保留操作系统磁盘缓存，不做全机缓存清理；结果必须注明存储和运行时，不能用tmpfs或小样本代替目标Windows实测。既有规模实验的报告和数据可从[历史任务索引](docs/development/migration.md)取回。

## Windows 原生构建

在 Windows x64 的任务自有目录创建隔离环境；使用实际 Windows Python 3.12+，不能把 Linux 产物改名为 EXE。SQLite须为已修复WAL并发问题的版本（3.51.3+，或受支持的3.50.7/3.44.6维护分支）。推荐直接运行纯 Python 构建入口，无需执行 PowerShell 脚本或调整本机执行策略。打包依赖固定在 `scripts/requirements-build.txt`，开发检查依赖固定在 `requirements-dev.txt`。以下路径是构建示例，应换成实际隔离目录：

```powershell
$BuildRoot = Join-Path $env:LOCALAPPDATA 'aha-build\my-build'
python -m venv (Join-Path $BuildRoot 'venv')
$BuildPython = Join-Path $BuildRoot 'venv\Scripts\python.exe'
& $BuildPython .\scripts\build_windows.py --build-root $BuildRoot --stage Directory
```

先原生运行 `release\directory\aha\aha.exe`，使用隔离资料目录核对原生会话增量、压缩归档、项目归属、本地重开、同步失败、统计、旧接口退役、备份与还原和退出；验证后再构建单文件：

```powershell
& $BuildPython .\scripts\build_windows.py --build-root $BuildRoot --stage OneFile --directory-verified
```

`--python-exe` 可显式指定隔离环境解释器，缺省使用当前解释器；`--source-root` 可指定源码根目录，缺省为构建脚本所在项目。入口会检查所选解释器为 64 位 Windows 隔离环境和修复版SQLite，并写runtime-versions.json，再安装固定构建依赖并采集许可证。已有的 `scripts/build_windows.ps1` 保留为兼容入口；无需为使用它改变执行策略。

便携成品在 `release\portable\aha.exe`。脚本输出 EXE 路径与 SHA-256；构建成功本身不代表通过业务验收。每版独立验证 Directory/OneFile 的原生程序、HTTP、资源、统计、备份和退出。首次发布完成本机全面验收，后续涉及历史材料兼容时检查旧包原字节及适用的 Excel 和打印专项，涉及托盘/启动退出时补相关交互，运行时和构建环境变化时重新全面验收，具体见 [发布合同](docs/development/guides/release-contract.md)。构建脚本采集实际 CPython、zstandard、zstd 和 PyInstaller 的许可证原文及指纹并内置在成品中，启动后通过页面底部“开源说明”查看。

## 数据解释依据

Codex 会话事件语义与参考价的依据见 [Codex 会话实现](https://github.com/openai/codex/tree/main/codex-rs/core/src/session) 和 [OpenAI API 官方定价](https://developers.openai.com/api/docs/pricing)。不同版本产生的事件先核对语义，再归一输入、缓存和输出 Token。

旧台账保留 CC Switch 逐笔明细的历史参考成本。 [历史投影参考和许可](https://github.com/farion1231/cc-switch/tree/d0da1349f9403da228dc12a8f0f812e14f624d10)
