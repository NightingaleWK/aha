# 验收记录

## 排序与分页

Windows 原生 Python 全量 417 项测试通过，JavaScript 页面状态 92 项测试通过。Ruff、严格 mypy、Python 编译、JavaScript 语法及 `git diff --check` 通过。排序回归覆盖同秒排序、跨日分页、前后游标、旧升序游标失效、深页索引边界和报销活动版本排序。

以自动化方式使用 Windows Chrome 158.0.8127.88 核验目录版和桌面单文件版，视口为 1366×900，浏览器以无头模式运行。浏览器设置 UTC，程序按北京时间展示。合成台账包含两天的 70 条可用用量，最早一天有 64 条同秒记录，每条使用不同模型。逐笔、按日和历史资料归属均通过首行、无重复的连续页及返回原页检查。点选日柱、应用归属日期筛选、翻页后恢复勾选，以及模型顺序和趋势日期顺序均通过。两笔报销中编号较早的一笔生成较新的活动版本后排到首行，旧版本 ZIP 的 SHA256 一致。

## Windows 交付

源码基于 `15cc6464f68e05246e02b9900e96d7a20b2b3b9e`。构建输入逐文件核对 Git 工作区中的 47 个 `src/`、`scripts/` 和 `pyproject.toml` 文件。按路径名、空字节和各文件 SHA256 的原始字节串联计算，整体 SHA256 为 `9700421027d9321f236d170d1730b1794cf8cb9f3b25d7a3d87dbc829605c979`。构建使用原生 Windows x64 Python 3.12.16 与 SQLite 3.53.1，文件及产品版本为 0.8.0。

| 产物 | SHA256 |
| --- | --- |
| Directory | `f5f72726f389e5103ebc151a626d9083ad6eb093fc91b5b21bb63dd7b25afbe5` |
| OneFile 与桌面副本 | `70240645454fbe87ed1c9ec926597c52556140e90783677fc1f1ae90c5d5bd3d` |

每个产物单独运行既有 Windows 核验脚本并启用托盘，验证真实 HTTP 和内置资源、同资料目录重开、备份和还原、冻结材料重下、退出时关闭端口和清理运行描述符。Windows 系统桌面的 `C:\Users\djsyw\Desktop\aha.exe` 与 OneFile 逐字节一致，已从该路径使用隔离资料重新运行核验及浏览器检查。

已盘点仓库和 Windows 任务临时目录。确认任务进程退出后清理合成资料、构建中间物、源码测试副本、隔离环境及任务缓存，约释放 301 MiB。桌面成品的 SHA256 已在清理后复核。

## 发版评估

最近公开版本为 v0.8.0，远端 main 在该版之后仅含发布及任务记录。累计待发改动为本地的一键同步自动续批和进度展示，以及本次表格日期降序。前者属于功能新增，候选建议 v0.9.0。本次修复适合积累到下一版。[v0.8.0 正式发布](https://github.com/NightingaleWK/aha/releases/tag/v0.8.0)

- 一次同步自动读完本次日志，在首页显示各来源的读取和入账进度。
- 日期表格默认最新在上，可翻到下一页继续查看更早记录。

正式发版尚需候选构建与云端校验，并按发布门禁补齐托盘实点、Excel 与 A4 打印专项。本次已按公开版基线生成并验证中文更新说明。2026-11-30，用户确认将本次修复积累到下一版，与一键同步改动一起评估发版。

## 本地提交

修复提交为 `3bc39dae261bbefc762db287c5c43dbbc7422cb9`，提交消息为 `fix: 日期表格默认最新在上`。成品输入与提交内容一致。提交包括 `src/aha/queries.py`、`src/aha/associations.py`、`src/aha/batches.py`、`tests/test_analysis.py`、`tests/test_associations.py`、`tests/test_batches.py`、`tests/test_time_ranges.py`、`.trellis/spec/frontend/local-web-contract.md` 和 `.release/changes/default-date-sort.json`。
