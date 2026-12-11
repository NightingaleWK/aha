## Context

基线 4d36b0b 已有 30 个 completed 任务，活动任务为零。盘点发现本机有已修改的模板清单、未跟踪的 Antigravity 入口以及被忽略的验收附件。用户选择直接使用 OpenSpec 办理。

## Decisions

1. 固定迁移前提交并离线打包 Git 历史；未提交、忽略及本机文件单独在私有目录保全。校验旧回执和恢复出的原件后退役原入口。
2. 长期可观察的承诺写进 OpenSpec。工程、历史导航、差异依据放在 docs/development。已完成和未获准的历史内容保留原状态。
3. 采用已安装 2.3.0 的 spec-driven/core、项目级 Codex 与 Antigravity 技能。用户专属配置、业务源码及发版链路继续沿用。新入口使用共享 change ID、任务及验证材料接力。
4. 用户 2026-12-11 确认完整备份只保证已登记原包；未登记文件留在 packages 原处，资料根目录的未知项仍阻断备份。
5. 用户 2026-12-11 确认输入 Token 扣除缓存会为负时沿用原输入、保留原始计数，维持现有呈现。

## Validation and rollback

在隔离的合成变更实际创建程序、验证标准输出并归档，读取正式规范检查合并。分别验证两轮生成器、原生 Python、页面状态、迁移前文件的权限和恢复。具体复原命令、差异与结果见 docs/development/migration.md 与本 change 的 verification.md。
