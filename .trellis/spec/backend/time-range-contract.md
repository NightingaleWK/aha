# 北京时间范围与用量统计

## 1. 范围与触发条件

修改时间筛选、查询统计、趋势或游标时阅读。所有链路复用 time_ranges.py 的北京时间半开区间，按照已解析边界筛选逐笔明细。

## 2. 签名

```python
Store.analyze_time_range(time_range, project_id="all")
Store.analyze(start_date, end_date, project_id="all")
time_ranges.resolve(intent, *, now, coverage=None) -> TimeRange
time_ranges.from_analysis(analysis) -> TimeRange
```

`POST /api/analysis` 接受 `time_range` 意图或旧 `start_date/end_date`，两者互斥。趋势及详情使用同一成功的分析身份。

## 3. 请求、响应与持久合同

请求意图示例：

```jsonl
{"kind":"preset","preset":"last_24h","follow_now":true}
{"kind":"preset","preset":"today","follow_now":false,"end_before":"2026-10-29T10:00:31+08:00"}
{"kind":"custom","start":"2026-10-28T10:00","end":"2026-10-29T10:00","follow_now":false}
```

- `preset` 取 `today/last_24h/last_7d/last_14d/last_30d/month/all`。24 小时为连续 86400 秒；7/14/30 天包含锚点所在自然日。`month` 从锚点当月1日开始。
- 跟随当前时刻时，每次新分析只捕获一次服务端 `now`，结束排他边界为当前秒加1；固定快捷范围须携带已固定的 `end_before`。`all` 不允许跟随，从本地覆盖取完整起止日。
- 自定义输入是 `YYYY-MM-DDTHH:MM`，解释为北京时间；固定结束包含整个结束分钟。相同起止分钟表示1分钟。跟随结束的 custom 不传 `end`。
- 响应 time_range 包含 version=1、timezone、start_at、end_before、precision、intent 和 resolved_at。两个端点为含 +08:00 的秒级 ISO 字符串，precision 为 day、minute 或 second。start_date 和 end_date 继续提供覆盖日期。
- `GET /api/status.now` 是服务端北京时间秒级 ISO。浏览器时区不能改变选择；旧 `intent.kind=legacy_dates` 是内部兼容元数据，不能直接当作新请求意图发回。
- 当前预览用 pending_count 和 summary_complete 表示未核对的用量。部分自然日按真实事件秒筛选。
- 完整月读月统计，完整日读日统计，首尾部分日从逐笔事实按秒过滤。分段最多两段边界，粒度视图、摘要和趋势使用同一选择。事件游标继续收紧标量时间范围。
- 查询 hash 和游标绑定规范化起止秒、分类和数据 revision。点日柱仅改变该分析内的每日视图。
- 旧报销 ZIP 保全其原始文件及时间元数据。 [完整备份合同](./recovery-and-device-contract.md)

## 4. 校验与错误矩阵

| 条件 | 结果 |
| --- | --- |
| 混合新旧时间字段、非布尔 follow_now、未知 preset/额外字段 | `invalid_time_range`，不登记分析 |
| 非法日期、倒置、year0000、规范化端点上溢/下溢 | `invalid_time_range`；组件预先阻止非法/不可表示端点和固定端点倒置；跟随范围以服务端本次 now 权威校验 |
| all 且本地无覆盖 | `invalid_time_range`，提示先同步 |
| 不同实际时间复用游标、数据或归属变化 | 原 `invalid_cursor` / 409 失效规则 |

旧日期入口对最大日期的历史摘要行为保留，超出 ISO 上限时只使用旧日期元数据。

## 5. 正常、基础与错误场景

- 10:00 至 10:00 包含该分钟的 :00 至 :59。跨日范围按实际事件时间聚合。
- 点日柱只缩小日表。摘要使用实际分析的完整范围。
- 旧游标或分析过时后，按当前意图重新查询该范围。

## 6. 必需测试

- `test_time_ranges` 覆盖一次取钟、快捷意图、跨日/月/闰日、同分钟、非法端点、空覆盖、完整日/月分段、游标隔离和深页工作量。
- `test_http` 验证新旧时间请求互斥、`status.now`、趋势及详情。
- 真实浏览器验证非北京时间环境、取消和确认、跟随与固定、日柱与分页。

## 7. 错误与正确做法

```python
# 错误：跟随当前时刻时重新取钟，为统计和明细选择了不同时间。
summary = store.analyze_time_range(intent)
page = store.analysis_details(store.analyze_time_range(intent))

# 正确：以同一个真实的分析身份查询明细。
preview = store.analyze_time_range(intent)
page = store.analysis_details(preview)
```

界面组件与陈旧响应保护见 [前端组件](../frontend/component-guidelines.md) 和 [状态规则](../frontend/state-management.md)。
