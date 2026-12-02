# 页面状态与请求

## 状态所有权

[app.js](../../../src/aha/web/app.js) 的 state 管本次页面，持久台账事实由 Store 管。

| 状态 | 用途 |
| --- | --- |
| csrf/today/now | 本次启动凭证、北京时间日期与服务端秒级时刻 |
| ledger/sync/syncBusy | 本地统计、最近同步任务、同步控件 |
| reconciliationView | 当前核对弹窗、已应用筛选、游标、选择意图及预览和提交身份 |
| syncGeneration/syncPreviewPending | 同步请求代际身份、忙操作结束后补更新同步引起的失效预览 |
| ledgerRequest/projectsRequest/reconciliationsRequest | 三类资料刷新各自的请求序号，拒绝旧成功与旧异常覆盖较新刷新 |
| config | 项目与分类 revision |
| analysis/tab/page/rows/total/cursor/nextCursor/cursors/dailyDate/selected | 分析、游标导航、日表局部日期和旧无目录记录的分配选择。page 仅为本地显示计数 |
| busy/noticeTimer/stopped | 普通串行操作、成功提示与退出状态 |
| filterGeneration/analysisRequest/previewRequest/trendRequest | 首页分析、明细和趋势的请求身份，阻止迟到响应改变新状态 |
| sources/sourceSettings/sourceSave/syncCancelling/dataDirectory | 逐端来源、当前设置弹窗、保存请求、取消等待和本机资料位置 |
| backupBusy/backupGeneration/backupJob/backupUpload/backupController | 备份或还原任务、分块上传、取消与迟到响应保护 |
| pendingBackupUploads | 状态恢复得到的遗留上传及显式清理入口 |
| associations/associationGeneration/associationSummaryRequest/associationRecordsRequest | 项目费用/待归属摘要、筛选代际及独立读请求身份 |
| associationSelected/associationAllFiltered/associationRows/associationCursor/associationCursors | 跨页逐条选择、全筛选意图及修订绑定分页；不保存全部筛选成员 |
| associationPreview/associationPreviewRequest | 预览身份、请求/重试签名、已应用但待刷新状态与关闭/迟到保护 |

## 请求与同步

api 统一凭证和安全错误。run 在 busy 时不重复执行并在 finally 恢复普通控件。同步使用独立 syncBusy，旧本地查询仍可用。只有 running job 继续轮询，completed/failed/needs_review/cancelled 均终止。刷新从 status 恢复最近 job。逐端失败或待核对保留该端先前成功时间。

来源卡优先级为同步中、失败、需要核对、历史成功、尚无成功。HTTP job.status与持久ledger.last_attempt.state须统一识别；last_sync仅为最近成功，不能用于推断最近尝试成功。初始化先恢复最新job再首次渲染，缺少job时采用last_attempt。失败时说明“当前显示已保存的本地数据”并独立保留上次成功时间；needs_review可能已保存新增事实，不能说当前资料就是上次成功快照。无成功时说明当前统计不代表实际用量，错误原因持续可见。重试立即隐藏旧失败，成功/待核对后更新真实终态；失败不禁用旧资料查询。

已知同步终态与后续页面刷新结果分开：刷新断线不得覆盖来源失败原因、把已完成/待核对改为同步失败，或让旧任务finally清掉新任务busy。同步代际保护覆盖所有迟到成功/错误/finally。初始化普通请求失败时running watcher仍可结束；旧初始化不得重跑startup同步或覆盖用户的新任务/新分析。

ledger/projects/reconciliations刷新同时校验各自请求序号和调用方同步代际，过时成功与异常均不提交状态。completed/needs_review一到达即使旧预览失效，页面刷新断线也仍需清理旧分析身份；failed保留可用的旧预览。同步完成与忙操作交错时，待更新标记由run结束后消费，重新查询当前筛选，不能补发来源同步。

多批同步由同一个 job 轮询。来源新增的已发布 `data_revision` 可在 running、取消或受阻结果中出现，按现有同步代际失效分析和归属预览。清点阶段用不定进度，等范围可用再计算读取百分比。读取、入账、完成和受阻各有可读文案，数值变化无需重复播报。

页面回归须覆盖有/无历史失败、持久state字段、HTTP status字段、刷新、重试中、失败恢复成功和needs_review；真实浏览器检查提示可读，不能只断言JS字符串。同步失败后的零条统计不能被说明成来源已更新或真实零消耗。

## 失效与查询

筛选、分类或数据修订改变后，invalidate 清分析、表格和分配选择。同一逐笔分析翻页可保留分配选择。total=null 的聚合页显示本页数量及可用游标。

取消时间草稿保留当前预览。确认或改变有效筛选时重新查询。跟随当前时刻的新分析由服务端一次取钟。

详情请求的成功、409 和断连均检查当前身份。`api(path,body,isCurrent)` 在全局失效前检查谓词，renderPreview 的成功和 catch 同样检查。当前请求的权威失效清理当前分析，在对应视图提示刷新。

首页趋势独立加载，检查趋势请求序号、分析、筛选代际和停止状态。连接失败可在图表区域重试。点日柱设置 `dailyDate` 并重置该表游标。换筛选、标签或清除日期后回到完整表。

## 换机确认、完整备份与历史入口

来源设置以当前弹窗对象及正在保存的请求校验发现、保存、成功和异常。关闭或替换弹窗时旧响应不得重开页面、覆盖新草稿或移动焦点。保存成功仅更新已确认来源。起日草稿使用当前来源和发行版的实际值，选择全部历史时显式发送空字符串。恢复与来源协议见 [恢复合同](../backend/recovery-and-device-contract.md)。

备份/上传/还原的backupGeneration独立于普通busy和同步代际。取消会推进代际并中断fetch；若旧创建请求稍后返回job/upload id，应立即取消对应后端资源，不能留下隐形上传或让旧finally清新任务busy。刷新后从status恢复transfer和未完成上传，提供清理入口；关闭弹窗不等于退出程序，任务仍可继续查看。

空范围提示与台账全局日期分别呈现，“查看全部历史”切到全部项目和全部历史。来源失败时展示已保全的用量及来源状态。

## 数据核对弹窗

- 入口显示独立待办总数，打开弹窗读取当前筛选的简要页，展开单项才加载完整依据。跨页保留显式勾选，或者提交全筛选选择意图。筛选变化与明确过期清选择和预览。弹窗、列表、单项和预览按各自请求身份校验成功和错误，Escape 关闭并恢复触发焦点。
- 批量和单笔提交均使旧分析及受影响的归属预览失效。请求内容相同且响应丢失时沿用幂等 key。确认成功先反馈提交结果并更新当前筛选；按当前时间意图更新首页预览。首页刷新与核对弹窗的操作状态独立，过时响应保持新筛选和焦点。
- 批量预览直接呈现服务端决定，显示采用原生候选的事项数和这部分参考成本的前后金额。按精确文本格式化金额。用户看到完整采用信息后才能确认。金额等同的事项展示为沿用历史依据。
- 验收超过一页的全选、逐项查看、筛选改变、409 和断线重试、成功后继续核对，以及键盘焦点和窄屏操作。

## 归属工作清单与批量提交

打开项目页加载费用/归属摘要和记录清单。筛选变化清旧选择/预览并推进associationGeneration；同筛选翻页可保留逐条选择，全筛选只保存选择意图，由服务端有界处理全部成员。动态项目选项保留真实value并AhaForms.sync，不闭包捕获旧option。

预览成功、失败、409和断连都检查请求身份；关闭弹窗或更换目标让旧响应失效。绑定/批量成功先失效分析，再刷新config/ledger/归属摘要和当前筛选；同步成功也应使旧归属预览失效。只因刷新失败不能误报提交失败；operation.applied保留已提交身份，按钮改“刷新已保存结果”，重试不重复写入。响应丢失沿同preview/reason的原幂等key重试，明确过期则重新预览。

不能以busy结束的旧finally清新状态；对话框错误留在当前弹窗，Escape关闭并还原触发焦点。真实浏览器覆盖超过一页的筛选全选、从一条展开整会话、未来继承及逐条例外，不能仅通过payload字符串断言宣称成功。

新建/编辑项目API成功后立即保存服务端返回project.id，并使旧分析及归属预览失效，再做依赖刷新。刷新失败明确“项目已保存”，保留已保存ID，重试不能再次创建同名新项目；项目/关联摘要两种刷新失败都要回归。metadata_scan_truncated与仅分组数超过1000分别说明：部分会话未检查时不显示伪造缺失分组，可缩小到具体会话继续，不能暗示待归属总量也被丢弃。

## 项目目录整体编辑

projectEditor/projectGeneration持有项目草稿、请求序号、服务端预览、稳定幂等key及applied/submitting状态。使用POST /api/projects/preview和/apply；预览不写配置，确认一次原子保存目录及历史，不能在取消时留下半绑定。目录清单包含其他项目已绑定路径并说明选中后整体转移；影响页面显示全量目录、原项目→目标项目、费用、待核对和未确定范围，金额不在前端求和。

更换草稿、目标、关闭或同步成功使旧预览失效；成功、409、断连及finally都检查当前编辑身份，旧响应不能覆盖新草稿。提交后的refreshProjects/refreshLedger/refreshAssociations都必须接收并继续传递调用方身份；调用方已过时时，不清新选择，也不再启动归属查询。提交未知结果使用原preview_id与幂等key重试；已提交但刷新失败改为“刷新已保存结果”，仅重查项目/ledger/归属结果，禁止再次创建同名项目。

项目表按 `directory_managed` 展示管理目录及适用的确认目录关联动作。无目录旧资料进入高级流程，已确认目录仍按原关联合同处理。旧项目元信息保存不自动采用整体模式，明确关联确认才改变历史。键盘、Escape、关闭焦点、禁用状态和 AhaForms.sync 按组件合同验证。

## 工作目录的显示状态

工作目录面板和项目编辑候选由 `GET /api/projects/directories` 的同一份可见目录驱动。已配置路径通过规范键补入项目编辑候选，保留已有选择和表单草稿。隐藏与恢复的勾选分别按规范键保存，刷新时保留仍合资格的选择。目录行移除后将焦点交给面板内可操作控件。

目录读取受独立请求身份和最小已确认显示修订保护。写入成功立即保留确认提示，后续刷新替换或断线仍可显示已保存结果。连接中断且提交结果未知时重新查询已保存状态。独立显示修订用于目录界面，当前用量和归属预览继续沿用各自的业务修订。接口与权威资格见 [目录显示设置](../backend/project-association-contract.md#9-目录显示设置)。
