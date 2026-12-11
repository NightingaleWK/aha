# aha 工程与验收

aha 是使用 Python 3.12+、SQLite 和原生 HTML/CSS/JavaScript 的本机 Codex 用量工具。用户操作见 [使用说明](../../README.md)。修改前读取同一 change 的目标、设计及未完成项，从 [正式能力规范](../../openspec/specs/) 确定可观察结果。需求、实现说明及产品文案用简体中文，命令、协议字段和错误码保留原文。

## 代码所有者

| 变化 | 首先检查的入口 |
| --- | --- |
| 版本、资料目录、重复启动、托盘、退出 | `src/aha/__init__.py`、`__main__.py`、`instance.py`、`runtime.py`、`tray_windows.py` |
| 字段、身份、十进制与大整数 | `domain.py`、`decimal_sql.py` |
| Windows/WSL 来源绑定、有界会话读取、元数据 | `source_bindings.py`、`codex_source_io.py`、`codex_sessions.py`、`session_meta.py` |
| 用量采集、台账发布、核对与重算 | `sync.py`、`native_sync.py`、`ledger.py`、`reconciliation.py` |
| 数据连接与历史 schema、完整恢复 | `storage.py`、`migrations.py`、`backup.py` |
| 项目、目录规则、显示设置、历史关系 | `projects.py`、`directory_bindings.py`、`project_directories.py`、`project_links.py`、`associations.py` |
| 日月与明细查询、模型和趋势、北京时间 | `queries.py`、`analysis.py`、`time_ranges.py` |
| 主额度来源、独立采集、周期统计 | `quota_scope.py`、`quota_capture.py`、`quota_cycles.py` |
| HTTP 路由、页面、资源、会话、作业 | `server.py`、`web/index.html`、`web/app.js`、`web/quota-cycles.js` |
| 动态选择、时间面板、样式、图标 | `web/form-controls.js`、`web/time-range-picker.js`、`web/style.css`、`web/mark.svg`、`web/mark.ico` |
| 重建、规模实验、原生构建、验收与发布 | [scripts](../../scripts/)、[Windows CI](../../.github/workflows/windows-build.yml)、[发版维护](../RELEASING.md) |

表内简写模块均在 [src/aha](../../src/aha/)。对外走 Store 门面，领域操作复用既有连接。HTTP 校验请求形状，事务内重查业务资格和幂等，前端呈现服务端的精确合计。涉及字段变更先检索生产者和消费者，沿来源、暂存、身份、统计、API、页面及备份检查。把验证结果与请求范围、数据修订和失败后的真实持久状态对应起来。[持久化、重建与性能](guides/persistence.md)

## 页面维护

- HTML 保持语义结构，动态内容用现有的 `node`、`table`、`render*` 和 `replaceChildren` 更新。在 `textContent` 或 DOM 文本节点放入用户文字。用 `money` 等展示函数及服务端十进制字符串；保留零、未知、缺价、未归属的区别。
- 图表、日表和过滤请求使用服务端签发的分析、修订和游标。使用稳定记录键、会话 ID 和原生 select 的真实 value。公开输入的格式验证和写事务中的资格重查分别保留。
- `AhaForms.mount(root)` 增强原生 select。替换 options 或回填后调用 `AhaForms.sync(root)`，移除动态卡片时销毁代理及观察器。按当前索引找到当前 option，保留 disabled、真实值、无结果、键盘导航及焦点归还。
- `AhaTimeRange.create` 分开持有已应用意图、服务端实际范围和弹层草稿。弹窗状态、进行中的读写、后台同步及额度使用各自身份。用 `api`、`run`、`invalidate` 管理当前请求，旧成功、旧异常及旧 finally 都须核验所有者。已提交而刷新失败只重试读；失连的幂等写沿用原请求与 key。
- 页面资源通过 `server.ASSETS` 明确列出，检查 `pyproject.toml` 的 package-data 和 Windows 构建实际收集内容。`index.html` 依次加载 form-controls、time-range-picker、quota-cycles、app。样式复用系统字体与 CSS 变量，检查 label、aria 状态、弹窗错误、焦点、长内容和减少动效。业务数据与凭证放在私有资料目录。 [本机工作台规范](../../openspec/specs/local-web-workbench/spec.md)

## 验收与测试

使用隔离的 Python 3.12+、已修复 WAL 问题的 SQLite、开发依赖及独立合成 `--data-dir`。Windows 使用 venv 的 `Scripts/python.exe`。生产库、会话、旧原包、Cookie 和本机地址的 token 均属于私有资料。日志和验收报告写可观察结果、校验值和必要的安全错误码。应用不会记录原始 HTTP 访问与 traceback；凭证只在适当的本机启动通道出现。

在已安装本项目和开发依赖的隔离环境运行。Linux/Windows 并行时分别指定 mypy 缓存目录。

```bash
python -m unittest discover -s tests -v
python -m ruff check src tests scripts
python -m mypy src/aha scripts/release.py scripts/build_windows.py scripts/verify_windows_artifact.py
python -m compileall -q src/aha scripts
node --check src/aha/web/app.js
node --check src/aha/web/form-controls.js
node --check src/aha/web/time-range-picker.js
node --check src/aha/web/quota-cycles.js
node --test tests/web_state.test.cjs
git diff --check
```

Ruff 使用 E/F/I/UP 与 100 字符行宽，mypy 使用 strict。平台 API 以可收窄类型的 `sys.platform` 分支处理。读取 WSL UNC 路径的 Windows Node 若遇 package config 错误，在 Windows 文件系统工作目录用标准输入将同一脚本送入 `node --input-type=commonjs --check`。

| 涉及范围 | 在合成数据上观察 |
| --- | --- |
| 来源、同步、超时、重启 | `test_codex_sessions`、`test_native_sync`、`test_sync_timeout`、`test_storage`、`test_session_meta`。检查轮次、候选及失败后的旧事实、已提交进度和上次成功时间。 |
| 归属、时间和核算 | `test_associations`、`test_directory_bindings`、`test_project_directories`、`test_reconciliation_batch`、`test_time_ranges`、`test_analysis`、`test_quota_*`。核对精确金额、部分日、缺价、跨页、修订、待核对与并发提交。 |
| 旧库、备份与文件 | `test_migrations`、`test_backup*`、`test_http_backup`、`test_rebuild_trial_data`。重开、独立还原、多版冻结成员、原 ZIP SHA-256、故障回滚和保护路径。Windows 对短名输入仍实际发起请求，返回目录与 `target.resolve(strict=True)` 对照。 |
| 实例和协议 | `test_instance`、`test_http*`、`test_tray_windows`。用独立进程/连接观察数据目录锁、认证、请求/作业收尾、托盘和端口。 |
| 异步状态和真实浏览器 | Node 状态测试覆盖受控时序。变更页面、请求、下载或生命周期时，从实际界面操作，核查 dynamic select 替换、忙状态、当前/过时 409、断线重试、焦点及退出。布局复验 1440、1366、1280、430 和 375px，含长名、金额、币种、窄屏滚动，非北京时间浏览器检查日期边界。 |
| 发布或构建 | `test_build_windows`、`test_windows_artifact*`、`test_release`，并按实际变化复验原生 Directory/OneFile、适用的 Windows 专项及真实资产。 |

失败测试同时检查未损坏的事实、最近成功时间与磁盘文件。游标深页、百万/千万数据和并发争用使用实际可重复的工作量证据。分别记录源码、真实浏览器、原生 Windows 程序、物理托盘、Excel/A4 和云端结果。文档或开发流程调整可按实际范围验收，历史验证记录只证明当时被测对象。

## 交付、清理和发布

新会话开始以及宣布完成前阅读交付与清理约定。用户可感知的产品变化随代码提交中文 What’s New 片段。本机桌面交付和 GitHub 发布分别依既有授权办理，给出累计待发评估、推荐项、候选说明及验收缺口，把用户选择记入对应 change。 [桌面交付、预览与清理](guides/delivery-and-cleanup.md) · [维护者发布合同](guides/release-contract.md) · [成品验收](../../openspec/specs/windows-delivery/spec.md)
