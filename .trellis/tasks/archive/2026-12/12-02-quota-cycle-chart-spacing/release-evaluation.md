# 发版评估

2026 年 12 月 2 日通过 GitHub Release API 核对，最近公开版本为 v0.11.0。远端 main 相对该标签只有一次发布记录提交。当前分支的待发产品内容为周额度走势图和待核对提示间距两项。[v0.11.0 正式发布](https://github.com/NightingaleWK/aha/releases/tag/v0.11.0)

建议积累到下一版。这两项改善周期统计的可读性。若单独发布，仅需补丁版本 v0.11.1，版本由发布 PR 生成。Windows 桌面交付按当前源码版本 0.11.0 构建。

## What’s New 预览

- 优化周期统计走势与提示间距。周额度采用与 Token、请求数一致的阶梯样式，增加日期刻度并留出采样空档。待核对提示和用量明细表头之间增加留白。

## 发布状态

用户选择「先补齐发版条件」。按已列方案进行本地提交和归档，核对 GitHub 功能 PR、发布候选及云端 Windows 检查。发布 PR 合并为后续正式发布的确认点。

## 正式发布结果

用户确认发布 v0.11.1。2026 年 12 月 02 日 16:52:38（北京时间）GitHub 正式公开。
标签、发布 PR 合并提交和 build-info 的源码均为 `ce8aec3708b58f9fa8b2ce7fdcb5b8604f9e0eac`。云端目录版和单文件版各通过 20 项自动验收。 [发布 PR](https://github.com/NightingaleWK/aha/pull/28) [发布工作流](https://github.com/NightingaleWK/aha/actions/runs/46842896360)

从公开链接独立下载单文件 EXE。大小为 12,970,929 字节，SHA256 为 `035e390ceda2d4d40302902fad13d53dcb6a129723b3e5de9a5583be7057823d`。GitHub 资产摘要、校验清单、构建信息和实际文件字节一致。PE 文件版本和产品版本均为 0.11.1。 [正式发布](https://github.com/NightingaleWK/aha/releases/tag/v0.11.1) [SHA256 校验清单](https://github.com/NightingaleWK/aha/releases/download/v0.11.1/SHA256SUMS.txt) [构建信息](https://github.com/NightingaleWK/aha/releases/download/v0.11.1/build-info.json)

正式单文件已交付到实际 Windows 桌面 `aha.exe`，SHA256 与公开资产一致。从桌面文件运行隔离合成台账，核对周期页的脚本和样式、逐笔统计、完整备份恢复、重复打开、重启后读取和退出清理。已清理本次下载验证材料和合成台账，共 14,596,392 字节。清理后重新核对桌面文件摘要。
