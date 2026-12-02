# 发版评估

GitHub Releases 的最新公开版本为 [v0.10.0](https://github.com/NightingaleWK/aha/releases/tag/v0.10.0)。公开之后的远端 main 只有发布记录和任务归档。本次待发的用户变化在本地分支，包括报销下线、统一统计和旧账本／备份兼容。

建议单独发布 v0.11.0。用户可见入口及报销材料导出发生退役，旧账本也会升级。0.x 的兼容性变化按 minor 处理，版本随发布 PR 更新。

## What’s New 预览

**移除报销，统一用量统计**。按项目和时间统计已核实用量，过去用于报销的有效明细也计入参考费用、Token 和请求数。旧报销记录和原 ZIP 随本地资料、完整备份保全。升级前自动生成完整回退包。

本机单文件和历史资料验收已完成。功能提交 `8e69a89` 的发布输入已通过校验。公开候选需对应的功能 PR、发布 PR、CI 和固定运行时成品验收。托盘物理交互需实际验证。

2026 年 12 月 2 日，维护者选择「先补齐发版条件」。按此准备功能评审、CI 和候选验收。正式发布按候选及验收结果另行确认。

## 2026 年 12 月 2 日发版预检

- [功能 PR #25](https://github.com/NightingaleWK/aha/pull/25) 的源码 `5f27c829e68e2f4b8ce51a7657ba793e628a7896` 已通过 [Windows CI](https://github.com/NightingaleWK/aha/actions/runs/46778142094)。
- [GitHub Windows 预检](https://github.com/NightingaleWK/aha/actions/runs/46778362657) 检出同一源码，使用 Python 3.15.2、SQLite 3.53.4 及固定依赖，目录版和单文件版均通过。归档传输核对 GitHub 摘要 `sha256:65a02dedb36a2a4c5e1db7c8a2af462472344d6cbf5e5fb79b730ebbf78cac51`。
- 本机用下载的成品复验。单文件 SHA256 为 `bdf897ce73b18370f6c5ca17a54508469674af5ece88bbef3576ec1863cbb99a`，PE 版本为功能分支的 0.10.0。原生恢复、浏览器、Excel 与 A4 PDF 通过。维护者确认托盘三项均正常，退出后验收实例已清理运行描述符。 [托盘确认](research/tray-owner-confirmation.json)
- 回执绑定本次真实预检源码、成品及构建运行时。正式 v0.11.0 版本由后续 Release Please 发布 PR 生成，并以该 PR 合并后的版本和产物执行正式构建验证。

## 正式发布

维护者确认现在发布 v0.11.0，授权合入功能 PR #25 和 Release Please 发布 PR。两个 PR 的最终提交均通过 Windows CI。2026 年 12 月 2 日，正式 v0.11.0 在 GitHub 公开，发布工作流确认状态为 `published`，公开的最新版本入口已指向 v0.11.0。 [功能 PR #25](https://github.com/NightingaleWK/aha/pull/25) · [发布 PR #26](https://github.com/NightingaleWK/aha/pull/26) · [正式发布页](https://github.com/NightingaleWK/aha/releases/tag/v0.11.0)
