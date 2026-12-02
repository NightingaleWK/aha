# 实施与验证清单

## 实施顺序

1. 用合成资料在当前源码建立可比基线。准备含占用、待核对、未归属、缺价、历史数据和额度周期的旧库。以可信旧版源码或其独立测试夹具支持含历史、作废版本的原包。抓取旧版「全部用量」的精确合计和明细键，记录原包 SHA256。
2. 固定 schema 3 至 7 的严格验证定义，提取旧报销表 DDL 和升级兼容所需的 SQL。落地 schema 8 的一次性重判及日/月统计刷新。校验活动用量字段、历史报销表、冻结版本、源证据和原包。恢复仍在隔离暂存目录完成，演练强制失败后的回滚与恢复。
3. 统一查询、趋势、明细、项目和周期统计的活动用量口径。剥离报销占用对同步及核对的判定，保留用量身份和重检合同。下线旧路由、生成材料代码和报销状态。同步调整实际调用者、样例、规模脚本和验证脚本。
4. 整理页面导航、主筛选、金额说明、核对反馈、项目归属及备份文案。复核活动请求的分析 ID、数据和归属 revision、过滤条件、排序、分页、焦点及迟到响应。用真实浏览器从启动到统计、核对及还原入口进行操作。
5. 更新 README、受影响的 Trellis 合同及仓库验证说明。新增一条中文 What’s New 片段，说明功能退役、当前统计口径、旧资料与回退包。使用现有发布 PR 规则处理候选版本。
6. 使用原生 Windows x64 隔离环境及合规 SQLite，完成 Directory 验收后构建并验收 OneFile。通过 Windows KnownFolder 确认实际桌面，核对现有同名文件的归属和占用，保留可恢复的旧版。复制最终 `aha.exe`，校验 SHA256 并从该位置用隔离资料运行。
7. 留存实际执行的浏览器、Windows、升级、备份和失败检查、小型回执及产物指纹。逐项盘点并清理本任务的临时库、构建和环境，核对源码状态和成品。按交付流程记录本次及累计待发影响、建议版本、中文 What’s New 预览和证据缺口。

## 自动检查入口

- Python 全套单元测试，重点更新 `test_migrations`、`test_backup`、`test_http_backup`、`test_analysis`、`test_time_ranges`、`test_native_sync`、`test_quota_cycles`、`test_reconciliation_batch`、`test_associations`、`test_directory_bindings` 和 `test_http`。下线专用报销写入测试后，将仍适用的冻结、旧原包、升级、历史兼容及数据核对回归迁入对应测试。
- Node 页面状态测试。浏览器验收授权的测试实例，覆盖旧页面入口和旧 API 的退役、重新查询、项目与时间筛选、趋势/逐笔、待核对和缺价、项目归属、周期详情及备份。测试跨天、分钟截止、同秒记录和前后分页。
- 规模回归选用有代表性的合成记录，比较近 14 天、跨月和全部历史响应及索引计划。迁移中按受影响记录或可复用的批量 SQL 重建，记录升级时间及额外磁盘占用。
- 每个目标平台使用隔离环境的解释器。WSL 或 Linux 上的检查示例如下。发布输入校验读取包含实际改动的候选提交。

```text
python -m unittest discover -s tests -v
python -m ruff check src tests scripts
python -m mypy src/aha scripts/release.py scripts/build_windows.py scripts/verify_windows_artifact.py
python -m compileall -q src/aha
node --check src/aha/web/app.js
node --test tests/web_state.test.cjs
git diff --check
python scripts/release.py validate --base v0.10.0
```

原生 Windows 成品步骤使用任务自己的 `<build-root>`、`<data-root>` 和报告路径。Directory、OneFile 和桌面副本分别使用独立数据。Windows 现有备份验收包含旧档、原包、来源重新确认和重复同步。

```text
python scripts/build_windows.py --build-root <build-root> --stage Directory
python scripts/verify_windows_artifact.py --exe <directory-exe> --source-root . --data-root <directory-data> --report <directory-report>
python scripts/build_windows.py --build-root <build-root> --stage OneFile --directory-verified
python scripts/verify_windows_artifact.py --exe <onefile-exe> --source-root . --data-root <onefile-data> --report <onefile-report>
python scripts/verify_windows_artifact.py --exe <desktop-exe> --source-root . --data-root <desktop-data> --report <desktop-report>
```

## 关键回归矩阵

| 场景 | 验证证据 |
| --- | --- |
| 旧报销占用、语义冲突、旧日汇总覆盖及配对跨日 | 同库逐笔对照和精确聚合差异，核对结果可处理，历史抑制记录保持 |
| 旧版历史及新版恢复 | schema 3 至 7 测试资料、原包和冻结版本校验、升级中断与重复重启、新版往返、旧物理游标按还原合同重置 |
| 无可统计记录、缺价、未归属与迟到请求 | 浏览器状态和可使用的恢复操作，已确认查询结果有一致时间边界 |
| 路由退役和日常使用 | 旧 GET、HEAD、POST 权限内直接请求的实际响应，融合主页面的统计和核对检查 |
| 桌面和专项 | 实际路径、源码和产物指纹、分阶段验收及退出清理，适用的浏览器、托盘、归档 CSV 打开和打印专项按实际证据登记 |
