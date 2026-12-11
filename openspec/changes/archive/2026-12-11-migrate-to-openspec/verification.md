# 本地迁移验收 · 2026-12-11

基线 `archive/trellis-20261211`（`4d36b0b647d9a3e21ef0fc12fea5ef81137ecbf9`）。产品 v0.11.1。迁移只改变开发流程和文档。以下工作在本机完成。

| 检查 | 实测结果 |
| --- | --- |
| 历史档案与恢复 | 基线有 26 份规范，30 份任务记录均为 completed，归档内 769 个已跟踪文件。由离线 bundle 在隔离目录检出原提交，解开 133 个私存文件；逐个 SHA-256、未暂存补丁、空暂存区、Git 状态和完整忽略清单均与基线一致。 |
| 原始验收证据 | 从旧提交取回 11-13-ccs-schema-26 的 `research/ui-desktop.json`。SHA-256 为 `4b952b52d4547e67e6876882960663ee02d6791a21b8a198452d3af73b54a3ef`，与当时 local-acceptance.json 登记值一致。按其 screenshot 字段从私存包取回 `ui-desktop.png`，与原磁盘 PNG 字节一致，迁移时 SHA-256 为 `eb94ba3d88038eec04e73bff7fae30228e5f633011bf84055c3f971d5b25d045`。原报告记录的是 EXE 指纹，没有给截图单列当年的 SHA。 |
| 规范及生效配置 | OpenSpec 2.3.0、spec-driven、core，doctor 的 nearest 根目录为 aha，healthy=true。10 项正式能力共 40 条 Requirement、96 个 Scenario，现行正文及 Purpose 与本 change 的 10 份 delta 逐项一致。严格校验共 11 项通过。原项目 Codex TOML 解析后的全部生效值保留。 |
| 生成器 | 在真实仓库连续两次 `openspec update --force .`，两次均实际更新 Antigravity、Codex。对技能、入口、配置、规范和文档的当时 62 个文件分别计算 SHA-256；更新前、第一轮后、第二轮后路径和字节完全一致。随后 dry-run 报告 changes、notes、failures 均为空。 |
| 隔离全流程 | Codex 提案 `show-check-status`，第二份独立 Git 检出从相同 ID 和未完成的 tasks 续接，实施单行程序，实际检查 stdout 为 `ready\n`、成功退出。原提案方快进接收，归档前目标正式规范不存在；归档创建规范，活动清单清空，复读 Purpose、Requirement 和 Scenario 与 delta 相符。正式规范及归档任务严格校验分别通过。 |
| 归档反例 | 缺少 Purpose 的新能力可以通过 change 校验，但归档后的占位正文会被严格校验拒绝；过短正文也会失败。已将要求写入项目配置与开发指引，使用完整 Purpose 的全流程复验通过。 |
| 项目回归 | 使用基线导出的相同产品/测试源码，在隔离 Windows 环境执行 unittest discovery。Python 3.12.16、SQLite 3.53.1、zstandard 0.25.0；402 项全过。Node 24.22.2 状态测试 103 项全过、零跳过。四份页面脚本的语法、Ruff 0.17.3、strict mypy 2.4.0（33 个源文件）、compileall 均通过。 |
| 两项业务差异 | Windows 合成 Store 复现已登记原包及未登记文件的备份边界，以及缓存扣减为负时的返回值。用户已裁决两项均依现行行为，详见仓库 docs/development/{usage,product}-audit.md。 |

## 客户端续接验收

Codex Desktop 的本轮会话已在本机创建、读取和验证 change。Antigravity 的本机项目登记指向相同 WSL 仓库，安装的原生 App/WSL server 版本为 2.39.0。生成器为两端安装同一套 7 项项目技能；新检出可通过 `openspec status` 和 `instructions apply` 从相同 ID 恢复待办。这部分已实际验证。

早先在合成资料目录尝试使用 Antigravity CLI 1.5.29（已校验官方 SHA-512）读回同一 ID。未认证的 headless 调用超时，ACP 的 session/new 返回 -32000 Authentication required。[Antigravity 的 headless 认证条件](https://antigravity.google/docs/cli/headless/)

2026-12-11，用户转交已登录 Antigravity 会话的只读回执。该会话从 `migrate-to-openspec` 读到四项规划材料齐全、七项任务中仅 2.4 待办，且正确报出回退标签与完整提交号。Codex 在勾选前核对了 OpenSpec 状态、任务清单和 Git 标签，均与回执一致。Antigravity 引用的 Windows unittest 402 项通过、Node 103 项通过且零跳过，与上表「项目回归」记录一致。本轮核验复核了该记录，未重跑这两组测试。

## 归档复核

- 归档前，`openspec instructions apply` 返回 `all_done`（7/7）。变更单独严格校验通过，`openspec validate --all --strict --no-interactive` 共 11 项通过。
- 归档后，同一全量严格校验通过 10 项正式规范；`openspec validate --archived --strict --no-interactive` 通过 1 个归档变更。`openspec list --json` 的活动清单为空。
- 逐份比对归档中的十份 delta 与正式规范，目的、40 条要求和 96 个场景的正文完全一致。迁移索引已指向此归档。

## 仅查阅及发布边界

查阅了旧 PRD、验证资料、发布回执、产品代码和测试。近期 Windows 成品、真实浏览器、物理托盘、Excel/打印、千万条规模及 GitHub 发布数据仅代表当时的验收。此次执行的是源码回归及流程验收；产品源码、构建配方、版本、桌面 EXE 和既有回执沿用原状态。本地公开版本记录为 v0.11.1，累计没有新增产品或构建变化。用户于 2026-12-11 确认迁移与归档一并提交到当前分支，本次无需单独发版，也无需新增面向使用者的 What’s New 条目。

完整恢复命令、按原路径查档的办法见仓库 docs/development/migration.md。私有原件和清单在本机用户目录，未进入本次提交。
