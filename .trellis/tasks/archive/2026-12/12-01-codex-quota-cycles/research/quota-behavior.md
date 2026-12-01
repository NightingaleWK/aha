# Codex 周额度与重置证据

2026-12-01 核对公开说明、现行 aha 解析代码和本机 Windows、WSL 原生日志的字段形态。本文使用合成示例，保留可用证据的类型与限制。

## 公开资料

- Pro 100 在 Work 和 Codex 使用主周额度。套餐内的 Work 与 Codex 可以共用额度。账户已用比例与本机逐笔 Token 因此有不同的数据覆盖。 [OpenAI 用量说明](https://help.openai.com/en/articles/20001516-managing-usage-with-gpt-6-astra-in-work-and-codex)
- 自然到期按原计划刷新。OpenAI 发放的重置卡在账户内等待使用，真正恢复该周额度后才会产生周周期切换。OpenAI 直接重置作用于公告覆盖的额度。额度已满或未成功刷新该周额度时，仍需查看实际窗口。 [OpenAI 重置说明](https://help.openai.com/en/articles/20001498-how-resets-work-in-codex)
- 桌面端历史提供近 30 天的卡领取和使用活动。直接重置和付费重置在这份历史中无记录。临时预计时刻可能调整，单独看到时间或余额变化不足以确定原因。 [重置历史说明](https://help.openai.com/en/articles/20001498-how-resets-work-in-codex#view-your-banked-reset-history)
- 参考的公开 App Server 读接口返回当前快照，包括额度标识、已用比例、窗口分钟数、下次重置的 Unix 秒以及可用的重置卡。此响应提供的是可用卡与当前额度，无法从它追溯已使用事件。在付费场景，官方还区分购买生效和重置后的首次请求。 [Codex App Server](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt) · [OpenAI 付费重置说明](https://help.openai.com/en/articles/20001507-paid-weekly-work-and-codex-rate-limit-resets)

## 本机可观察信号

- Windows 与 WSL 的普通、压缩原生日志均见到主额度快照。外层是带时区时间戳的事件，负载为 event_msg 中的 token_count，字段包含 rate_limits.limit_id、primary/secondary、plan_type。现有 Pro 100 样本的额度标识为 codex，窗口为 primary 的 10080 分钟，plan_type 为 prolite。secondary 可为空。可用的窗口值包含 used_percent、window_minutes、resets_at。
- 取样见到同一窗口的 resets_at 在数十秒内波动，也见到未到原计划时刻、周额度回满且随后反复报告稳定新重置日期的切换。秒级变化适合作为数据容差的验证输入。精确切点仍取决于切换前后证据。
- 原生响应凭证与紧邻的 token_count 可按现有会话、turn 和计数配对规则对照。成功配对的本地样本覆盖提前重置的前后窗口。有些用量缺少可靠配对，仍需时间与来源的证据。
- 已核查的快照字段不含重置原因和可长期关联的账号标识。计划类型字段表明套餐信息。Windows、WSL 是否可共用周期需要用户确认两个来源同属自己的主周额度。
- aha 已有现行逐笔库及时间游标。当前源码的 token_count 分支读 info，配对代码只持久化使用凭证关联字段。额度快照需另行采集。 [解析分支](../../../../src/aha/codex_sessions.py#L511) · [配对](../../../../src/aha/codex_sessions.py#L780) · [持久化字段](../../../../src/aha/native_sync.py#L34)

## 合成样例

| 事件 | 周额度状态 | 可采集证据 |
| --- | --- | --- |
| 周一自然到期后开始 | 100% 剩余，新计划次周一 | 旧窗口截止和新窗口快照 |
| 周四晚直接重置前 | 40% 剩余，计划仍在次周一 | 最后一次旧窗口快照 |
| 周四晚直接重置后 | 恢复额度，计划改为次周四 | 首次新窗口快照及后续稳定值 |
| 周日收到重置卡 | 本周窗口继续 | 桌面历史显示已收到 |
| 下周一使用卡后 | 新窗口刷新，计划改为之后的周一 | 桌面历史显示已使用，下一窗口快照 |
| 两次观察之间的用量 | 可有同一会话的多个响应 | 优先逐笔配对。剩余歧义项显示为待核对 |

## 原型

[通过用户评审的交互原型](cycle-statistics-prototype.html)使用合成周期和逐笔数据。原文件指纹为 4c5356e82499529111c9f7c78a469823ec36a4b230f8bab2b31e1f6623e2a165。前期以 Chromium 验证筛选、跨周期查看、边界待核对、图表与明细联动、键盘、分页、北京时间与窄屏。正式产品验收需重新走实际接口、台账与 Windows 成品。
