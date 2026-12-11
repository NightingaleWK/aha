# 采集、设备和备份的迁移核对

核对基线为 `4d36b0b647d9a3e21ef0fc12fea5ef81137ecbf9`。表中的旧文件名均位于该提交的 `.trellis/spec/backend/`。归档任务名对应 `.trellis/tasks/archive/YYYY-MM/<任务名>/`。用 `git show <提交>:<原路径>` 可直接读正文、当时的验收和授权范围。

| 旧正文及原约定 | 当前实现与验收依据 | 正式规范或处理结果 |
| --- | --- | --- |
| `ccs-source-compatibility.md` 记录外部 CCS 23–27、内部投影 23、旧实时 SQLite/SQL 三表投影。 | `11-24-ccs-4-0-40-compatibility` 验证的是 v0.6.0。提交 `1c86767` 和任务 `11-24-codex-history-backup-cutover` 随后退役对外 SQLite/SQL 入口。当前 `test_http.test_native_sources_run_independently_and_old_entry_points_are_retired` 中的旧路由预期 404，历史投影缺源版本时保持未知。 | 外部版本矩阵、上游迁移和 SQL 解析方法归历史。受控投影兼容、旧入口结果见 [原生采集](../../openspec/specs/codex-usage-ingestion/spec.md)。 |
| `codex-native-source-contract.md`、`usage-evidence-contract.md` 与 `database-guidelines.md` 区分文件游标、事件身份、事实版本和来源证据。 | `codex_sessions.py` 验证分支继承、同轮显式/累计配对、快照复位与上下文估算。测试覆盖超长压缩行拆分、旧游标只补扫受影响文件、同秒两个响应及迟到跨日快照。长期去重由 `native_sync.py`、`sync.py` 和存储层负责。 | [原生采集](../../openspec/specs/codex-usage-ingestion/spec.md) 收录超长行的两个上限、补扫、只读边界和不确定事件。人工核对遵循其独立能力规范。 |
| `codex-native-source-contract.md` 要求已核实原生事实使用有依据的版本化参考价。 | `codex_sessions._rate_rows` 和 `test_codex_sessions` 明确严格大于 272,000 的适用模型长上下文倍率、reasoning 的输出口径，以及模型未知或无缓存写入价格依据时的缺价状态。 | [原生采集](../../openspec/specs/codex-usage-ingestion/spec.md) 补全适用条件。只描述产品内保存的计价版本，不将外部即时报价作为当前事实。 |
| `codex-native-source-contract.md` 与 `database-guidelines.md` 要求游标和事实一起提交、失败不污染既有数据。 | `11-30-sync-progress`、`510c329` 将每端一次有界读取改为一次启动或点击在初始清单内跨批续读。`test_http`、`test_codex_sessions`、`test_sync_timeout` 区分读入与提交、清点失败、停止、过期租约及独立保留上次成功时间。 | [原生采集](../../openspec/specs/codex-usage-ingestion/spec.md) 的“一次同步分端分批入账”。 |
| `recovery-and-device-contract.md` 要求新设备确认来源，旧目录例子仍使用已退役的 CCS 方法。 | `source_bindings.py` 和 `test_device_continuity` 以安装 UUID、还原标识、端、根、发行版和起日划定绑定边界。仅有路径或旧配置不能授权。当前 `sync.py` 可重发目录候选 generation。 | [设备接续](../../openspec/specs/device-continuity/spec.md) 采用当前原生来源入口，保留设备、修订和目录分别确认的要求。 |
| `usage-evidence-contract.md`、`database-guidelines.md` 和 `recovery-and-device-contract.md` 保全各版原材料。早期任务要求整日用量参与统计并可下载报销包。 | `11-25-retire-legacy-rollups` 退役活动汇总。`12-01-retire-reimbursement` 进一步移除报销入口、解除旧占用的统计排除，保留有事实依据的疑似重复核对。schema 8 升级保全冻结版本和登记原包 SHA。 | [备份和恢复](../../openspec/specs/full-backup-restore/spec.md) 界定历史取回和失败回退。新材料生成、直接重下及报销占用策略只在基线历史内查阅。 |
| `recovery-and-device-contract.md` 的完整备份含 WAL、登记原包和 objects。“恢复清理旧物理游标”。 | `backup.py`、`test_backup`、`test_http_backup`、`test_quota_cycles` 对照表明格式 1 允许 stored/deflate，恢复中用量和额度的物理游标均重置，持久事件与额度证据保留。 | [备份和恢复](../../openspec/specs/full-backup-restore/spec.md) 限定兼容格式、边界和原子发布。 |
| `database-guidelines.md` 约定试用结构 1/2 的清理仅限已识别并保全的对象。 | `scripts/rebuild_trial_data.py` 与 `test_rebuild_trial_data` 检查路径规范化、保护集合、完整指纹和旧进程状态。 | [备份和恢复](../../openspec/specs/full-backup-restore/spec.md) 保留权限及失败回滚条件，操作顺序和脚本入口在 [README](../../README.md)。 |

## 已确认的备份范围

旧恢复合同写“未知资料文件明确阻断，不静默丢弃”。当前 `backup._inventory` 检查资料根中的未知项，`objects/` 递归保全，`packages/` 只打包数据库 `revisions` 登记的原件。迁移时在隔离的 Windows 合成台账中放入 `packages/unregistered.zip` 并执行正常备份（Python 3.12.16、SQLite 3.53.1）。结果为备份成功，未登记文件保留原字节，归档不含该文件。已有测试 `test_unknown_persistent_root_file_and_object_symlink_require_inspection` 覆盖根级未知项及对象链接。

2026-12-11，用户明确选择“仅保证已登记原包，维持现行行为”。[备份和恢复](../../openspec/specs/full-backup-restore/spec.md) 的专门场景据此区分根级阻断与 `packages/` 中未登记文件留在原处、排除在备份之外。本项已裁决。

上述代码与历史任务为源码核查，既往的 Windows 成品、Office、真实用量验收仍以当时记录为准。
