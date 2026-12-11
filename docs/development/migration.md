# 从 Trellis 查找资料和恢复现场

本次迁移的起点是本地标签 `archive/trellis-20261211`，提交为 `4d36b0b647d9a3e21ef0fc12fea5ef81137ecbf9`，当时的产品版本为 v0.11.1。完整提交号也可在其他保有原 Git 历史的检出中使用。盘点了检出目录、所有本机分支及 reflog 可达历史中的 OpenSpec 路径、入口和提交说明，没有找到早先的 OpenSpec 基线。实现按 Trellis 最新正文、后续任务、源码及测试重新核对。

**迁移时的任务状态**　旧上下文、任务目录和逐一读取的 30 份 task.json 一致：全部 completed，活动任务为 0。审批以对应 PRD 和验收的范围为准。12-02 的逐笔手动指定额度周期仍停留在研究；其他历史缺口、未实测项和后续建议留在原任务。

Codex 与已登录的 Antigravity 已用同一 ID 完成续接核验，迁移变更 `migrate-to-openspec` 于 2026-12-11 归档。此后用 `openspec list` 查在办项，在两个客户端用同一 ID 续办。[迁移验收记录](../../openspec/changes/archive/2026-12-11-migrate-to-openspec/verification.md) · [新工作流](workflow.md)

## 旧路径映射

下表文件名相对于 `.trellis/spec/`。每份旧正文都可以用固定提交和原路径取回；更新规范前可查看三份文件中的「原约定、现行实现、处理结果」及其测试依据。[采集与恢复](usage-audit.md) · [项目、用量与周期](product-audit.md) · [界面、实例与交付](interface-audit.md)

| 旧路径 | 新位置或处理 |
| --- | --- |
| `backend/index.md`、`frontend/index.md`、`guides/index.md` | [工作流](workflow.md)与[工程索引](engineering.md)；正式能力可用 `openspec list --specs` 查询 |
| `backend/ccs-source-compatibility.md`、`backend/codex-native-source-contract.md` | [原生采集](../../openspec/specs/codex-usage-ingestion/spec.md)；退出活动路径的 CCS 外部版本矩阵与读取方法归历史 |
| `backend/usage-evidence-contract.md` | [采集](../../openspec/specs/codex-usage-ingestion/spec.md)、[消费核对](../../openspec/specs/reconciliation/spec.md)、[核算](../../openspec/specs/usage-analysis/spec.md)；HTTP、实例及交付转入各自能力 |
| `backend/time-range-contract.md` | [北京时间与用量](../../openspec/specs/usage-analysis/spec.md)，时间面板另见工作台 |
| `backend/codex-quota-cycles-contract.md` | [额度周期](../../openspec/specs/quota-cycles/spec.md)；并入后续图表验收 |
| `backend/project-association-contract.md` | [项目归属与目录](../../openspec/specs/project-assignment/spec.md) |
| `backend/recovery-and-device-contract.md` | [设备接续](../../openspec/specs/device-continuity/spec.md)及[备份恢复](../../openspec/specs/full-backup-restore/spec.md) |
| `backend/runtime-lifecycle-contract.md` | [本机实例与托盘](../../openspec/specs/local-runtime/spec.md) |
| `backend/database-guidelines.md` | [持久化操作](guides/persistence.md)及采集、备份、分析正式能力 |
| `backend/directory-structure.md`、`frontend/directory-structure.md` | [工程指南的模块表、资源和构建入口](engineering.md) |
| `backend/error-handling.md`、`backend/logging-guidelines.md` | [工程验收与持久化](engineering.md)、[本机请求权限与错误](../../openspec/specs/local-web-workbench/spec.md)、[运行身份](../../openspec/specs/local-runtime/spec.md) |
| `frontend/local-web-contract.md`、`frontend/component-guidelines.md`、`frontend/state-management.md`、`frontend/type-safety.md` | [本机工作台](../../openspec/specs/local-web-workbench/spec.md)及[页面维护](engineering.md#页面维护) |
| `backend/quality-guidelines.md`、`frontend/quality-guidelines.md` | [工程验收表](engineering.md#验收与测试)与[成品验收](../../openspec/specs/windows-delivery/spec.md) |
| `backend/delivery-and-cleanup.md`、`backend/release-contract.md` | [交付清理](guides/delivery-and-cleanup.md)、[发布合同](guides/release-contract.md)、[维护说明](../RELEASING.md) |
| `guides/code-reuse-thinking-guide.md`、`guides/cross-layer-thinking-guide.md` | [工程指南](engineering.md)与[持久化、试用重建和性能](guides/persistence.md) |

| 旧入口或资料 | 去向 |
| --- | --- |
| `AGENTS.md`、README 开发章节、发版维护说明 | 保留项目自有约定与实际脚本，指向新的[开发入口](../../AGENTS.md) |
| `.trellis/workflow.md`、`config.yaml`、`scripts/`、`agents/`、`.version`、`.template-hashes.json` | 固定提交保留旧流程和工具；新流程以 `openspec/config.yaml`、项目技能和 change 文件驱动。已修改的模板清单另有私存原件 |
| `.agents/skills/trellis-*`、`.codex/agents/trellis-*`、`.codex/hooks{,.json}` | Trellis 专用技能、代理与注入钩子退役；新技能在 `.agents/skills/openspec*`。保留原 `.codex/config.toml` 生效值和 `.gitattributes` 换行设置 |
| 未跟踪的 `.agent/skills/trellis-*` 和 `.agent/workflows/{start,continue,finish-work}.md` | 使用 2.3.0 为 Antigravity 和 Codex 生成的共享技能；原件仅存本机私有包 |
| `.trellis/workspace/NightingaleWK/{index,journal-1}.md`、`.trellis/workspace/index.md` | 固定提交保留会话目录和正文。原始客户端对话仍在原用户的 Codex/Antigravity 会话存储及权限内，可按旧日志中的日期和任务查找 |
| `.trellis/.developer`、`.trellis/.runtime/`、`.trellis/.gitignore` | 旧标识和本机运行标记见私存包；原忽略规则在固定提交。新流程按 change ID 续接 |
| `.trellis/tasks/archive/YYYY-MM/<任务>/` | 下表列出每个目录。task.json、PRD、设计、执行、上下文、研究与验收文件按原路径查；被忽略的附件见私存包 |
| `.aha-data/device-continuity/`、`.release/acceptance/`、`.release/candidates/` | 本机资料原位保留并私存副本；已入库回执和候选记录仍在原位置 |

## 历史任务及附件

目录的共同前缀为 `.trellis/tasks/archive/`。列出文件或取回原字节：

```bash
base=4d36b0b647d9a3e21ef0fc12fea5ef81137ecbf9
git ls-tree -r --name-only "$base" -- .trellis/tasks/archive/2026-11/11-13-ccs-schema-26
git show "$base:.trellis/tasks/archive/2026-11/11-13-ccs-schema-26/research/ui-desktop.json"
git show "$base:.trellis/workspace/NightingaleWK/index.md"
```

| 原归档目录 | 原任务 | 入库文件数 |
| --- | --- | ---: |
| `2026-10/00-bootstrap-guidelines` | 项目开发规范初始化 | 3 |
| `2026-10/10-27-codex-usage-evidence` | Codex 用量导出与报销证据工具 | 14 |
| `2026-10/10-27-spec-current-state-alignment` | 按工具现状校准规范与未归档工作 | 10 |
| `2026-10/10-27-usage-exclusive-claims` | 用量独占与防重复报销 | 13 |
| `2026-10/10-28-codex-local-usage-ledger` | Codex 本地用量台账与高效查询 | 40 |
| `2026-10/10-28-single-instance-tray` | 单实例重开与 Windows 托盘退出 | 18 |
| `2026-10/10-29-form-time-filter` | 清爽表单与便捷时间筛选 | 13 |
| `2026-11/11-02-ccs-schema-compatibility` | 修复 CCS 更新后 aha 同步失败 | 10 |
| `2026-11/11-02-versioning-github-releases` | 版本管理与 GitHub 自动发版 | 11 |
| `2026-11/11-05-sync-timeout-status` | 修复同步超时与失败状态提示 | 15 |
| `2026-11/11-12-ccs25-device-recovery` | 新电脑历史接续与 CCS25 同步恢复 | 7 |
| `2026-11/11-12-device-data-continuity` | 换机数据衔接、备份还原与 CCS 25 兼容 | 67 |
| `2026-11/11-12-full-backup-restore` | 完整 aha 备份与独立目录还原 | 8 |
| `2026-11/11-12-project-record-continuity` | 换机后的记录与项目关联连续性 | 151 |
| `2026-11/11-13-ccs-schema-26` | 适配 CC Switch 结构版本 26 | 116 |
| `2026-11/11-13-project-link-onboarding` | 简化项目目录绑定与历史记录关联 | 124 |
| `2026-11/11-18-ccs-schema-27` | 兼容 CC Switch 结构 27 | 21 |
| `2026-11/11-24-ccs-4-0-40-compatibility` | 核验 CC Switch 4.0.40 用量同步兼容性 | 5 |
| `2026-11/11-24-codex-dual-source-usage` | aha 双端 Codex 用量采集 | 14 |
| `2026-11/11-24-codex-history-backup-cutover` | 历史台账迁移与备份还原 | 6 |
| `2026-11/11-24-codex-native-usage` | 双端原生 Codex 用量采集 | 6 |
| `2026-11/11-24-reconciliation-batch-performance` | 数据核对批量确认与提速 | 17 |
| `2026-11/11-25-retire-legacy-rollups` | 移除旧日汇总并修复同步误报 | 11 |
| `2026-11/11-25-workbench-ui-refresh` | aha 工作台界面改版 | 11 |
| `2026-11/11-30-default-date-sort` | 表格默认按日期降序 | 7 |
| `2026-11/11-30-hide-unbound-directories` | 隐藏和恢复未绑定目录 | 9 |
| `2026-11/11-30-sync-progress` | 一键同步全部日志与进度提示 | 7 |
| `2026-12/12-01-codex-quota-cycles` | 周期统计 | 17 |
| `2026-12/12-01-retire-reimbursement` | 移除报销功能并统一用量统计 | 10 |
| `2026-12/12-02-quota-cycle-chart-spacing` | 优化周期统计走势与提示间距 | 8 |

## 私有原件与回退

本机保全位置为 `~/.local/state/aha-migration/20261211-4d36b0b/`，目录权限 0700，文件 0600。私有文件清单、SHA-256 和包内容均留在本机。包内保留旧相对路径和文件权限。

- `baseline.bundle` 含固定标签可达的完整 Git 历史。历史附件、任务与 journal 可在离线恢复目录查询。
- `local-originals.tar.gz` 保存 133 个文件：46 个未跟踪入口、已修改模板清单、5 张历史 PNG、22 个原位保留的本机验收文件、开发者标识、17 个运行标记、41 个当时已有的缓存文件。未知用途的本机材料按原字节保全。逐文件散列在私有 `sha256.json`。
- `status.before`、`worktree.patch`、`index.patch`、`ignored.z`、`untracked.z` 可核对原来的工作状态。当时暂存区为空。私存包已含修改后的模板原件。
- 真实 Windows 台账、桌面程序、客户端用户配置及对话仍使用原用户目录。历史任务里提及的临时构建路径、已清理样例或外部链接沿用其原记录；本次核验覆盖 Git 原件与盘点到的本机项目文件。

**安全复原**　在 WSL 中选择一个新的私有目录，下列命令会恢复迁移前工作副本，保留当前迁移分支及后续工作。开发工具可直接打开恢复目录。

```bash
vault="$HOME/.local/state/aha-migration/20261211-4d36b0b"
restored=$(mktemp -d "$HOME/aha-trellis-restore.XXXXXXXX")
git clone --branch archive/trellis-20261211 "$vault/baseline.bundle" "$restored"
tar -xpf "$vault/local-originals.tar.gz" -C "$restored"
git -C "$restored" status --porcelain=v1 -uall | cmp - "$vault/status.before"
git -C "$restored" diff --binary | cmp - "$vault/worktree.patch"
git -C "$restored" diff --cached --binary | cmp - "$vault/index.patch"
git -C "$restored" switch -c recovered-trellis
```

只需一个被忽略的附件时，在新建的私有目录用 `tar -xpf "$vault/local-originals.tar.gz" -C "$restored" <包内原路径>`。例如 11-13 任务中 `research/ui-desktop.json` 的 screenshot 字段所指的 PNG，就在同一历史相对路径。本次已依据原回执查验报告 SHA-256，再从私存包取回对应截图与磁盘原件比对；还从 bundle 和私存包还原过完整现场。
