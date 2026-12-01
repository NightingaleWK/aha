# 周期统计发版评估

## 发版前评估

- 最近公开版本核实为 v0.9.0。远端 main 为 `57d999e72f4e53744add3b078be05ea7c45b9bf6`，相对 v0.9.0 没有已合入的待发用户变更片段。本次分支新增一个「周期统计」功能片段。
- 此专题新增 Codex 周额度周期筛选、跨周期对比、项目及模型下钻和逐笔核对。本次筛选提速计入同一个待发功能，仍建议作为次版本 v0.10.0 发布。优化版桌面 EXE 的版本资源为 0.9.0，正式版本在发布 PR 统一递增。
- 发布门禁识别到新后端模块，需要六项验收。最终优化构建通过本机 Directory、OneFile、Chrome 浏览器、Excel 和 A4 PDF，用户在同一桌面 EXE 上确认托盘双击重开、右键打开和退出三项均正常。 [本机验收](../verification.md) · [托盘实点确认](tray-owner-confirmation.json)
- 用户确认筛选体验并要求准备 v0.10.0 发版。按正常流程核对功能 PR 与发布 PR 的 Windows CI，再由发布 PR 进入公开阶段。 [中文 What’s New 预览](whats-new-preview.md)

## 发布结论

维护者确认发布并授权合并 #24。v0.10.0 已于 2026 年 12 月 1 日 13:54:31（北京时间）正式公开。Windows x64 单文件下载、校验和原生运行均已验证。 [发布与下载验收记录](../verification.md) · [正式发布页](https://github.com/NightingaleWK/aha/releases/tag/v0.10.0)
