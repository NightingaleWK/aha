# 周期统计的查询、HTTP 与页面接入

- 调研问题：周期、账户快照和本机逐笔记录如何联动，并复用台账查询与 aha 页面。
- 范围：内部源码、现有契约和已评审原型。接口名称与周期查询口径是设计建议。
- 日期：2026-12-01。

## 事实来源与记录口径

| 文件和位置 | 已核实行为 |
| --- | --- |
| [migrations.py](../../../../src/aha/migrations.py#L53-L85)、[ledger.record_projection](../../../../src/aha/ledger.py#L28-L64) | 当前逐笔事实的主键是逻辑消费 record_key。version_id 指向当前内容，event_time 是 created_at 的 Unix 秒，day 是其北京时间日期。项目 ID 用空字符串表示未归属，session_id/cwd 可空。Token 和请求数投影为整数字符串。 |
| [domain.record_key](../../../../src/aha/domain.py#L172-L191)、[ledger.canonical_record_key / set_current](../../../../src/aha/ledger.py#L101-L149) | 原始逐笔身份由 app_type、data_source、request_id 组合派生。只有已核实的别名沿关系解析为逻辑键。采用原生版本时，原生的 version_id、有效 event_time 与 payload 可以投影到旧历史逻辑键上。 |
| [ledger._confirm_same_identity](../../../../src/aha/ledger.py#L483-L575) | 身份确认后候选行被抑制，保留历史键。强证据采用可以更换权威版本，普通同一消费确认可保留旧历史版本。 |
| [sync._record_observation](../../../../src/aha/sync.py#L375-L392)、[native_sync.publish](../../../../src/aha/native_sync.py#L266-L293)、[证据表 DDL](../../../../src/aha/migrations.py#L137-L144) | usage_versions.source_id 是版本首次入库来源。record_evidence 按版本和来源记证据，同一版本可有两端。codex_event_evidence 同一版本同一来源可有多条依据，且可能涉及未采纳版本和待核对依据。 |
| [source_bindings._codex_binding](../../../../src/aha/source_bindings.py#L117-L145)、[native_sync.sync_codex](../../../../src/aha/native_sync.py#L363-L384) | 来源绑定标识包含设备或还原上下文、平台、发行版、位置和起始日。来源 kind 区分 codex_windows/codex_wsl。位置身份不能证明账号相同。 |
| [旧导入投影](../../../../src/aha/domain.py#L254-L285)、[原生日志投影](../../../../src/aha/codex_sessions.py#L327-L359) | 历史明细使用 codex_session，原生使用 codex_native。原生 payload 也未保存账户标识。模型取当前事实的 model，request_model 为可选原请求模型。 |
| [ledger.refresh_availability](../../../../src/aha/ledger.py#L279-L316)、[queries._analyze](../../../../src/aha/queries.py#L514-L548) | 台账状态 available、claimed、pending 表示现有占用和核对口径。已有的已核实总量纳入 available/claimed。用量首页明细的 all 仍可能可见 pending，行数与确定合计有口径差。 |

建议以 canonical record_key 和 current version 生成唯一的成员集合。对于同账号范围内有已验证额度配对或确定时间区间的事实，按有效周期归属。判断一条消费是否有合格来源证据时用 EXISTS 或先按逻辑键归并，避免两端、别名或多个证据哈希增加笔数。来源显示可列出 Windows、WSL 或两端，使用已确认的证据类型。若确认同一消费仍采用旧事实版本，可使用已确认的原生别名作为周期依据，逐笔展示、项目和 Token 继续取现行事实。新旧时刻与窗口证据冲突时进入周期核对。只剩旧台账时间、账号或额度范围未确认时展示覆盖缺口。检查主额度配对时留意原生证据的 pending_reason 及当前版本。[跨格式消费核对](../../../../src/aha/native_sync.py#L212-L264)

周期专题的「归属」表示周期成员，项目列可同时显示「未归属」。切换项可用「已归入周期」和「边界待核对」消歧义。已有报销占用的已核实事实属于历史用量。建议首版沿用现行已核实事实口径，独立提示台账仍待核对的笔数。临界候选可在相关周期看到同一逻辑身份，周期图表与合计排除这些记录。周期证据写入与台账可用性、报销成员、项目归属及原 ZIP 使用各自既有业务路径。

## 时间、聚合与分页

- 已确认边界复用北京时间半开区间。查询以 Unix 秒限定范围并按北京时间输出，服务端为一次浏览捕获同一个统计截止时间。原生证据还保留精确 timestamp，若边界不足一秒且只有整秒事实，把临界同秒记录留待核对。带具体时刻的周期区间直接使用解析后的参数，自定义日期控件的「结束分钟全含」不适用于周期。[时间范围](../../../../src/aha/time_ranges.py#L17-L87)、[原生证据白名单](../../../../src/aha/native_sync.py#L34-L37)、[记录查询过滤](../../../../src/aha/queries.py#L60-L97)
- 周期统计各输出共用同一个成员谓词和一致读事务。`Store.read_connection()` 已开启只读 WAL 快照及精确聚合。查询先按相关时间和项目索引收窄，再连接当前版本、项目或周期证据。按日/月缓存缺额度范围、确认来源和边界核对维度，不能直接统计周期成员。[Store.read_connection](../../../../src/aha/storage.py#L164-L193)、[日期缓存结构](../../../../src/aha/migrations.py#L105-L111)、[既有缓存选择](../../../../src/aha/queries.py#L119-L131)
- 明细采用 `(event_time, record_key)` 降序和前后向 keyset，使用已有时间/项目索引。含项目时使用 ID，映射 unassigned 到空字符串。复用游标推进及收紧标量时间边界的方法。游标绑定周期/已解析边界及截止、project_id、model、已归入/待核对视图、相关资料修订和排序。当前周期后续页继续使用首次解析的 as_of，避免时钟推进导致分页频繁过期。额度修订、数据或项目归属变更时重建查询。[时间索引](../../../../src/aha/migrations.py#L67-L79)、[游标结构](../../../../src/aha/queries.py#L667-L692)、[逐笔键集查询](../../../../src/aha/queries.py#L714-L791)、[修订读取](../../../../src/aha/storage.py#L195-L208)
- 聚合复用 integer_sum，分别返回行数和请求数。按实际时刻分有限桶及累计，同条件下走势图末端和确定合计一致。项目分布覆盖本周期各项目、可随模型缩小，点击条形后把项目应用至逐笔和本地走势。账户额度点和余额按同一周期的账户快照查询，项目/模型不会改变它们。缺失数据用空值和覆盖说明，真实 0% 单独保留。Token 精确值由后端返回，图上可缩略显示，详情仍使用精确值。[精确汇总](../../../../src/aha/decimal_sql.py#L59-L69)、[现有逐笔汇总](../../../../src/aha/queries.py#L319-L335)、[现有趋势点上限](../../../../src/aha/queries.py#L29-L36)
- 周期对比按类型和实际起止分页，只汇总本页周期的确定成员。区分「未采集」「部分覆盖」「当前筛选无记录」。进行中周期按同一截止展示实际经过时长，原预计时间继续作为预计值。现有 _enrich_row 解开整个 payload 并可能逐笔查询价格或报销所有者。专题可借用公共字段映射模式，只返回必要列并批量聚合本页来源。[明细字段映射](../../../../src/aha/queries.py#L583-L637)

## HTTP 最小接口

| 建议接口 | 返回和校验 |
| --- | --- |
| `GET /api/quota-cycles?kind&cursor&size` | 类型筛选、周期摘要或对比、默认周期、边界和最新覆盖。类型和分页参数单值、枚举和限长。 |
| `GET /api/quota-cycles/{id}?project_id&model&view&cursor&size` | 同一读事务返回快照/曲线、分布、确定总量、候选条数及当页行。翻页若已有同版汇总，可沿用键集模式只加载当页数据。单笔抽屉可从已返回的安全字段展示，需额外证据时再验证周期和逻辑键后读取。 |
| 已确认需要保存来源范围或重置原因时使用独立 POST | 后端验证范围或周期身份、原因和依据枚举以及预期修订。保存影响周期证据或设置。并发修改返回周期专用 409，重复提交相同确认需安全。 |

`POST /api/analysis` 会注册容量 24 的分析缓存且其 ID 被报销保存和修订消费。它要求传入项目、时间意图与可用/全部，缺少周期所属证据、边界核对及模型维度。可复用低层函数。新增路由置于现有 Application.get/post 和 Store 门面，保持本机连接、严格 Host/Origin、Cookie 鉴权和 no-store。POST 还受同源 Origin、X-AHA-CSRF、JSON 长度、重复键与常量验证。路径 ID 复用 SAFE_ID，允许的查询字段及其单值校验参照项目关联读取。新增资源通过 ASSETS 注册并跟随打包，应用 CSP 禁止原型使用的内联脚本和 CSS。[分析注册](../../../../src/aha/server.py#L782-L820)、[报销读取分析](../../../../src/aha/server.py#L749-L780)、[查询参数](../../../../src/aha/server.py#L856-L916)、[静态资源](../../../../src/aha/server.py#L31-L45)、[响应 CSP](../../../../src/aha/server.py#L1166-L1183)、[请求边界](../../../../src/aha/server.py#L1221-L1271)、[JSON 解析](../../../../src/aha/server.py#L1282-L1308)、[GET/POST 鉴权与分派](../../../../src/aha/server.py#L1312-L1407)

## 页面接入和验收风险

- 保留原型评审通过的左侧入口、当前及历史周期、开启方式筛选、周期对比、实际和预计时间、额度/Token/请求数切换、项目下钻和项目/模型筛选、逐笔及待核对，以及查看重置依据与单笔抽屉。接入 index.html 的 data-page 和隐藏 section，沿 page(name) 更新标题、aria-current 和请求归属。窄屏导航是三列，新入口需要检查 620/360 断点、短标签和横向滚动。表格可横向滚动。复用 table 的列渲染及 dateTime 北京时间格式化。[导航](../../../../src/aha/web/index.html#L15-L21)、[页面切换](../../../../src/aha/web/app.js#L190-L207)、[表格](../../../../src/aha/web/app.js#L1593-L1638)、[窄屏导航](../../../../src/aha/web/style.css#L567-L571)、[短标签](../../../../src/aha/web/style.css#L620-L623)
- 周期状态持有独立的周期/类型、项目/模型、视图、游标、序号和弹窗目标。选项变化先清对应游标，上一轮成功、HTTP 错误、断网和 finally 都检查当前页与筛选身份。读取采用局部加载与重试，可用 refreshRequest/currentResult 模式。run() 暂时禁用全局表单，包住每次筛选会影响连续切换。api() 针对 analysis_expired 等错误会清首页及打开的报销预览，周期过时需要周期专用处理。同步按已发布周期修订变化刷新当前选择，覆盖仅采得额度快照、台账 data_revision 不变的批次。[请求错误处理](../../../../src/aha/web/app.js#L89-L137)、[刷新序号](../../../../src/aha/web/app.js#L265-L272)、[同步发布失效](../../../../src/aha/web/app.js#L571-L616)、[逐笔迟到保护](../../../../src/aha/web/app.js#L1699-L1736)
- 下拉真实 value/options/disabled 由原生 select 持有，选项重载后同步 AhaForms。关闭抽屉后回到可见触发器或内容标题。图表点提供键盘等价的时间和数值查看，未知部分留空。报错用可访问状态区，各空态保留其业务含义。[组件规范](../../../spec/frontend/component-guidelines.md)、[弹窗关闭范式](../../../../src/aha/web/app.js#L2997-L3009)、[页面状态规范](../../../spec/frontend/state-management.md)
- 验收覆盖同一会话跨自然或提前边界、未走满原计划的旧周期余额、双端及已核对历史别名去重、已报销记录仍计入、台账待核对与周期边界待核对各自可辨、边界候选两边可见且合计排除。验证项目空值、模型筛选、本地合计和曲线末端一致，账户额度保持同一快照。此外覆盖时区切换、同秒及深页 keyset、HTTP 鉴权和非法参数、迟到成功/失败/409、加载重试、键盘与焦点、真实 Windows 页面 1440/1366/1280/430/375 布局及历史 ZIP 原字节。[范围和深页](../../../../tests/test_time_ranges.py#L480-L558)、[HTTP 鉴权](../../../../tests/test_http.py#L300-L326)、[前端过时明细](../../../../tests/web_state.test.cjs#L578-L617)

## 已知边界

现行查询和页面没有周期或账户额度的业务身份。原型已展示交互，产品页面还需要持久证据、覆盖状态和周期修订。真实历史回填能力取决于可用原始日志及能确认的同账号来源。外部重置政策由本任务的额度行为研究另行核实。相关契约见 [台账事实](../../../spec/backend/usage-evidence-contract.md)、[时间范围](../../../spec/backend/time-range-contract.md)、[本机 HTTP](../../../spec/frontend/local-web-contract.md)、[页面载荷与精度](../../../spec/frontend/type-safety.md) 和 [验收规范](../../../spec/frontend/quality-guidelines.md)。
