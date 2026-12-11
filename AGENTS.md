# aha 开发入口

开发流程使用仓库内 OpenSpec。新会话阅读本文件、[工作流](docs/development/workflow.md)、[工程与验收](docs/development/engineering.md) 和相关[正式规范](openspec/specs/)。查旧任务、会话与附件见[历史索引及恢复方法](docs/development/migration.md)。

- 询问现状先查正式规范、实现和测试。新需求使用 `openspec-propose`；已给出 change ID 时先运行 `openspec status --change <id>`、读原 proposal、design、tasks 和验证记录，再按原 ID 续办。看全部在办项用 `openspec list`。
- Codex 与 Antigravity 共用 `.agents/skills/` 下的 OpenSpec 入口。需求、适用场景及批准范围以 change 文件和用户指示为准。研究建议、已生成的提案或存在的 tasks 文件都不构成实施授权。
- 使用 `openspec-apply-change` 实施，用 `openspec validate --all --strict --no-interactive` 及实际项目检查验收。完成后使用 `openspec-archive-change`，复读正式规范检查变化，并校验归档的任务。仅查阅的历史回执须与本次实测分开。

## 项目交付与收尾约定

以下是用户确认的项目长期要求。新会话开始及宣布工作完成前，阅读 [交付与临时文件清理规范](docs/development/guides/delivery-and-cleanup.md)。

- aha 的 Windows 功能实施默认交付可直接使用、与最终源码一致的单文件 EXE，放到用户实际桌面并验证；提交代码、归档任务后仍须完成已授权的成品交付。用户明确限定为设计、评审或仅源码时遵守其范围。
- 保持项目根目录整洁。测试、调试和构建产生的临时文件优先集中到任务自有目录。每项任务结束前盘点项目根目录及任务临时目录，逐项核实归属和占用，及时清理已确认不再需要的合成测试资料、任务专用虚拟环境、构建中间物和可重建缓存。保留真实资料、源码、主开发环境、必要验收记录和最终成品。
- WSL 中的交互 HTML 使用本机 HTTP 服务和应用内浏览器呈现，提供当次验证过的可点击 URL。不要继续使用已失败的内联可视化路径；打开请求返回 queued 时只说明已排队。
- 时间、统计、保存与材料共用 [时间合同](openspec/specs/usage-analysis/spec.md)；表单动态值、键盘/焦点及迟到请求遵循 [工作台规范](openspec/specs/local-web-workbench/spec.md) 和 [页面维护约定](docs/development/engineering.md#页面维护)，不能只验外观或成功路径。
- 版本与 GitHub 发布遵循 [版本发布合同](docs/development/guides/release-contract.md)。每项用户可感知的功能/修复随代码提供中文 What’s New 片段，由开发代理按实际改动编写；版本由发布 PR 统一递增，不手工在多处改数字。首次全面本机验收，以后每版自动检查，涉及托盘、Excel、打印或构建环境变化时追加相应专项；没有实际执行的检查不能写成通过。
- 每项工作收尾时主动给出发版评估：本次是否值得单独发布、相对最近公开版本的累计待发内容、建议版本与原因、What’s New预览及验收缺口。先完成已授权的实施、检查和本机交付，再集中引导用户选择“现在发版”“积累到下一版”或“本次无需单独发版”；存在缺口时把第一项改为“先补齐发版条件”。明确推荐项并记录选择，未回复不等于同意；已有明确覆盖本次发布的授权不重复询问。具体流程与示例见发布合同和 [维护说明](docs/RELEASING.md)。
- 复用用户已明确给出的授权，不重复确认同一事项。需要确认的流程节点集中提出，执行结果按实际证据说明；新的用户指令优先于本地默认约定。
