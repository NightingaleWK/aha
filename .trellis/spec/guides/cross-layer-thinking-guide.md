# 跨层修改思考指南

## 实际链路

```text
Windows/WSL Codex 会话只读 → staging → 身份/版本/覆盖核对 → 本地SQLite事实与精确日聚合
页面筛选 → HTTP → 本地分析、趋势与游标
事实、配置及历史原包 → 完整备份 → 独立目录校验与恢复
```

入口是 codex_sessions/codex_source_io、native_sync/sync/ledger、queries/storage、migrations/backup、server 和 web/app.js。业务查询仅访问本地台账。

## 检查边界

- 字段、默认值、空值、错误码及所有者在 [后端](../backend/usage-evidence-contract.md) 和 [页面](../frontend/local-web-contract.md) 对齐。
- 逐笔身份与版本内容分别处理。核对十进制金额和北京时间实际区间。 [范围合同](../backend/time-range-contract.md)
- 变更是否影响数据与归属修订、分页、别名或历史兼容？当前分析怎样按真实改动失效？
- 读取失败/取消/源缩水待核对后，旧事实、聚合和成功时间是否保留？新epoch是否经过明确核对？
- 写事务内重检当前版本、候选范围、generation 与幂等。
- 新库拒绝schema1/2；一次性清理只能删除已核实试用allowlist，先保全历史CCS输入与完整恢复副本。
- 凭证、源路径、完整目录、会话正文仅在本机合适的受控入口使用。

## 穿过边界验证

实际HTTP看输入输出，双连接/进程看竞争，真实浏览器看job终态、DOM失效和下载。核对同一范围的预览、趋势、聚合和明细。旧资料按原 ZIP 和校验值验证。百万/千万和Windows/Excel/打印写实际版本、介质与时间，不用历史证据替代当前验证。

复用入口见 [复用指南](./code-reuse-thinking-guide.md)，质量门禁见 [后端](../backend/quality-guidelines.md) 与 [前端](../frontend/quality-guidelines.md)。
