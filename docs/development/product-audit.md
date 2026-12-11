# 项目、用量及周期的迁移核对

本表使用基线 `4d36b0b647d9a3e21ef0fc12fea5ef81137ecbf9`。旧文件名均相对于该提交；例如 `git show 4d36b0b:.trellis/spec/backend/time-range-contract.md`。下表区分现行规则、已被新决定替代的表述和仍待决定的建议。列出的测试是可复核的断言位置；历史原生检查的执行日期见相应任务的 verification.md。

| 原约定与位置 | 当前实现及证据 | 正式去向与差异处理 |
| --- | --- | --- |
| `.trellis/spec/backend/project-association-contract.md` §1–7，旧项目按逐笔、会话、目录分配 | [项目优先级](../../src/aha/project_links.py)、[完整筛选与恢复](../../src/aha/associations.py)、[旧模式/归属守恒/预览回滚](../../tests/test_associations.py) | [项目归属](../../openspec/specs/project-assignment/spec.md)。保留项目 UUID、指纹例外、空基线、唯一历史、已否决、幂等。10 万是展开后记录上限，单次显式 keys 另有 1 万上限。 |
| 同文 §8–9 与 `.trellis/tasks/archive/2026-11/11-30-hide-unbound-directories` | [目录确认事务](../../src/aha/directory_bindings.py)、[显示设置](../../src/aha/project_directories.py)、[目录转移及冲突](../../tests/test_directory_bindings.py)、[并发、恢复和账本不变](../../tests/test_project_directories.py) | 同一归属规范。明确确认后覆盖目录内旧跨项目例外；隐藏只作用于显示，恢复与整笔归属拥有不同修订边界。 |
| `.trellis/spec/backend/time-range-contract.md`、`usage-evidence-contract.md` §3、11-30-default-date-sort 的时间表降序 | [区间解析](../../src/aha/time_ranges.py)、[摘要、覆盖和游标](../../src/aha/queries.py)、[时间断言](../../tests/test_time_ranges.py)、[精确统计与深分页](../../tests/test_analysis.py) | [用量分析](../../openspec/specs/usage-analysis/spec.md)。近 24 小时与近 N 个自然日不同；待核对按本次筛选，未归属覆盖按整个同期。默认降序只在现行的逐笔、每日及归属清单生效。 |
| `.trellis/spec/backend/database-guidelines.md` 退役两节、11-25-retire-legacy-rollups；部分旧文仍写有报销列表排序、材料生成、导出完整范围或占用状态 | `896536d` 退役活动日汇总，`8e69a89` 退役报销功能。核对 [升级实现](../../src/aha/migrations.py)、[回滚及疑似重叠](../../tests/test_migrations.py)、[退役路由断言](../../tests/test_http.py)、[旧版本与原包](../../tests/test_backup.py) 及 `.trellis/tasks/archive/2026-12/12-01-retire-reimbursement` | 用量分析的「退役业务的统计与原件保全」。旧报销生成、修订、下载及导出要求随原任务保存；独立统计文件导出在原需求中列于范围外。 |
| `.trellis/spec/backend/usage-evidence-contract.md`「分页核对」与 11-24-reconciliation-batch-performance 早期计划要求按报销占用限制异价采用，草稿提到 claim revision | [事务与签名](../../src/aha/reconciliation.py)、[两项现行修订](../../src/aha/storage.py)、[原包和异价采用断言](../../tests/test_reconciliation_batch.py)、[复读](../../tests/test_usage_adoption_replay.py) | [消费核对](../../openspec/specs/reconciliation/spec.md)。schema 8 的历史冻结包保留原金额及字节；过往占用本身已不限制异价采用。签名现绑 data_revision、classification_revision、实际候选版本及配对证据。 |
| `.trellis/spec/backend/codex-quota-cycles-contract.md`，12-01-codex-quota-cycles 的范围、切点与 R4 人工原因 | [范围](../../src/aha/quota_scope.py)、[采集](../../src/aha/quota_capture.py)、[成员与对比](../../src/aha/quota_cycles.py)、[采集断言](../../tests/test_quota_capture.py)、[周期及恢复断言](../../tests/test_quota_cycles.py) | [周期规范](../../openspec/specs/quota-cycles/spec.md)。来源截止秒排他，确定合计与账户比例分别按逐笔和快照产生；补记原因只变更显示和筛选依据。 |
| 周期旧正文未列 v0.11.1 图表的新阈值及间距 | `b17e531`、[实测点交互](../../src/aha/web/quota-cycles.js)、[间距](../../src/aha/web/style.css)、`.trellis/tasks/archive/2026-12/12-02-quota-cycle-chart-spacing/verification.md` 有恰好四小时、超过阈值、键盘与多宽度的浏览器实测记录 | 补入周期规范的「图表表达实测覆盖」。这些浏览器和 Windows 数据属于既有验收，迁移本身不产生新的原生验收结论。 |

## 已裁决的差异

旧 `.trellis/spec/backend/usage-evidence-contract.md` §3 写明缓存扣减会得到负数时保留原 input 并标记。当前 [fresh_input](../../src/aha/domain.py) 返回原 input，[事实投影](../../src/aha/ledger.py) 和 [逐笔返回](../../src/aha/queries.py) 保留计算依据，但没有独立的异常标记。[测试](../../tests/test_analysis.py) 覆盖三个正常语义分支。本轮 Windows Python 3.12.16 / SQLite 3.53.1 隔离 Store 实测，semantics=1、input=3、cache_read=6、cache_creation=1，得到 fresh_input_tokens=3、pending_count=0、usage_state=available、usage_reason 为空；响应保留原计数。维护者在本次迁移中确认维持现版，保留原值和计数即可。正式规范采用这一决定。

## 待决定的业务建议

12-02 任务在 PRD 的「实施确认」中仅批准图表与间距；研究文件 `.trellis/tasks/archive/2026-12/12-02-quota-cycle-chart-spacing/research/manual-period-assignment.md` 讨论了手动指定某笔消费的额度周期。当前运行版本会把证据不足的成员列为候选，用户能补记周期的重置原因。是否另增逐笔人工指定、如何撤销以及对账如何生效，需另行决策；迁移后保持原审批状态。
