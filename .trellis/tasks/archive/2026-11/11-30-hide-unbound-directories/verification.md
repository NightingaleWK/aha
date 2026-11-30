# 验收记录

## 本地功能与回归

最终 Windows 原生 Python 测试通过 422 项，JavaScript 页面状态测试通过 97 项。Ruff、严格 mypy、Python 编译、JavaScript 语法、发布片段校验和 `git diff --check` 通过。

使用 Windows Chrome 158.0.8127.88 以无头模式分别验收目录版、单文件版和实际桌面副本。合成台账从 7 条用量开始，同步时补入 1 条。每个产物均通过以下检查。

- 批量隐藏、部分恢复、新建及编辑项目候选、Windows 等价路径、父子独立、窄窗口长路径和键盘焦点。
- 刷新、重启、增量同步和完整备份还原均保留设置。隐藏操作前后，同范围用量、精确费用、历史归属、原分析和冻结 ZIP 保持一致。
- 第二客户端绑定项目造成冲突时整批保留原状态。已隐藏路径后来绑定时继续显示，旧隐藏重试被明确拒绝，已有设置仍可清除。
- 内置页面与资源、实际 HTTP、同资料目录重开、原包和完整备份、进程退出、端口关闭及运行描述符清理。

桌面副本另通过浏览器控制的断线场景。保存成功后的目录请求失败时保留已保存提示和刷新入口。提交响应丢失时重新核对服务端设置，并能继续操作。浏览器在 1440、1366、1280、430 和 375 像素宽视口验证了长路径。原生自动验收启用了托盘。

## Windows 成品

使用 Windows x64 原生 Python 3.12.16、SQLite 3.53.1 和仓库固定的构建依赖。产品与 PE 版本为 0.8.0。基准提交为 `bd7cb92e42bb84d17c4beff7c4fab9d3482f410b`，构建输入为最终工作区中 48 个 `src/`、`scripts/` 和 `pyproject.toml` 文件。按路径 UTF-8 字节、空字节和文件 SHA256 原始字节串联计算，整体 SHA256 是 `ec8fee5c9f97e2e8b8076eba146dbac111401124d3d2bff687caac1181f6f11f`。

| 产物 | SHA256 |
| --- | --- |
| Directory | `e48e915d226959b44a729b54945eee1abe07e61041598bdc874d6d9caa2c0cca` |
| OneFile 和 Windows 桌面副本 | `c98663d6039ff889034e520313b8174605504153365378251fa209c4c8d0e93d` |

通过 Windows KnownFolder 确认桌面。已从实际桌面的 `aha.exe` 用独立合成资料重新启动并验收。

## 临时资料清理

已确认合成实例退出并盘点工作区。已清理 Windows 任务自有的合成台账、备份、隔离 Python 环境和构建中间物，约 434 MiB。WSL 实施检查临时环境另清理约 135 MiB。清理后复核桌面副本 SHA256 一致。

## 发版评估

发版前最近的公开版本为 v0.8.0。远端 main 在该版之后的变更为发布验收和任务记录。当前分支累计包含本次目录隐藏、一次同步自动分批和进度展示、日期表格默认倒序。[v0.8.0 正式发布](https://github.com/NightingaleWK/aha/releases/tag/v0.8.0)

2026-11-30，用户确认将目录隐藏、一键同步及进度、默认日期倒序合并发布一版，目标为 v0.9.0。[What’s New 预览](./whats-new-preview.md)

本次正式候选需通过 GitHub 构建、托盘实点、Excel 与 A4 打印等适用验收。[本地提交计划](./commit-plan.md)

功能 PR 的 Windows CI 通过，三项近期改动于 `dcf55491da3dbdb997d42ceef3747fa09b9778fd` 合入 main。[功能 PR #20](https://github.com/NightingaleWK/aha/pull/20) · [Windows CI](https://github.com/NightingaleWK/aha/actions/runs/46382659775)

发布 PR 的最终 HEAD Windows CI 通过，发布候选源码固定为 `5da1fa70fdb1970fa21315a18460902822a6cd41`。[发布 PR #21](https://github.com/NightingaleWK/aha/pull/21) · [发布 PR Windows CI](https://github.com/NightingaleWK/aha/actions/runs/46385353120)

## v0.9.0 候选验收

GitHub 已完成确切候选源码的目录版和单文件版构建与自动验证。下载的 EXE SHA256 为 `2fdbe6ff34c637a01ebfb8739f7eb49e8ebffff5783757db64e563be7a007c4f`，与发布草稿一致。构建运行时为 Windows x64 Python 3.15.2 与 SQLite 3.53.4。[候选构建](https://github.com/NightingaleWK/aha/actions/runs/46386399646)

同一份云端 EXE 通过本机原生运行、Chrome、Excel 和 A4 PDF 验收。浏览器一次同步分两批入账 15,003 条合成用量，核对默认日期顺序和批量隐藏／部分恢复。Excel 逐格核对逐笔和按日 CSV，A4 PDF 显示参考成本 0.0003915 USD。维护者实点托盘双击、右键打开与退出均通过，已复核运行描述符和端口清理。

六项正式候选验收回执已合入可信 main，提交为 `05bf501345c4f8d215aad0b50cffe76023ee055a`。原候选 SHA 与资产保持相同。[验收回执 PR #22](https://github.com/NightingaleWK/aha/pull/22) · [发布工作流](https://github.com/NightingaleWK/aha/actions/runs/46389939924)

## 正式发布结果

v0.9.0 于 2026-11-30T17:30:07+08:00 公开。Git 标签指向候选源码 `5da1fa70fdb1970fa21315a18460902822a6cd41`。发布流程复用草稿中的已验收资产，公开下载的 EXE、构建信息和校验文件均逐字节核对。EXE 的 SHA256 为 `2fdbe6ff34c637a01ebfb8739f7eb49e8ebffff5783757db64e563be7a007c4f`。[GitHub Release v0.9.0](https://github.com/NightingaleWK/aha/releases/tag/v0.9.0) · [发布工作流](https://github.com/NightingaleWK/aha/actions/runs/46389939924)

正式版 `aha-0.9.0-windows-x64.exe` 已放到实际 Windows 桌面，从该位置使用合成资料重新验证运行与退出。已清理本次发布剩余的合成资料、候选副本和隔离验收环境，约 200 MiB。清理后桌面副本 SHA256 与公开下载一致。
