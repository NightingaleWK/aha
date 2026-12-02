# 目录与模块职责

## 范围

项目为 src 布局，包入口 aha。新增模块前按真实职责复用，业务不变量见 [主契约](./usage-evidence-contract.md)。

| 路径（Python文件均在 src/aha） | 职责 |
| --- | --- |
| __init__.py / __main__.py | 版本、CLI、资料目录、实例复用分流、浏览器和安全启动错误 |
| instance.py / runtime.py / tray_windows.py | 资料运行锁、私有描述符/身份核验、统一退出和 Windows 托盘；Store 不负责生产启动互斥 |
| domain.py / decimal_sql.py | 允许字段、身份、归一、AppError、精确十进制/大整数聚合 |
| codex_sessions.py / codex_source_io.py | 有界会话读取、原生用量解析、身份与参考价 |
| quota_scope.py / quota_capture.py / quota_cycles.py | 主额度范围、独立采集和周期聚合 |
| source_bindings.py / backup.py | 本机 Codex 来源绑定、一致完整备份及独立目录还原 |
| session_meta.py | 普通/zstd会话头目录线索，不读取正文 |
| storage.py / migrations.py | Store 门面、连接、事务、文件、schema 3 至 7 升级至 8 与 SQLite 运行时门禁 |
| sync.py / native_sync.py | 作业、暂存发布、来源证据、历史核对与文件进度原子提交 |
| ledger.py / projects.py | 当前事实、覆盖/核对、派生可用性/日统计、目录规则与人工归属 |
| directory_bindings.py | 目录整体保存预览、配置/历史原子确认、同目录整体转移和已确认目录模式 |
| project_directories.py | 项目目录显示视图、可逆的隐藏设置及事务内资格重检 |
| project_links.py / associations.py | 持久逐笔关系/会话默认、待归属清单、批量影响预览/审核、历史依据恢复及显式追溯 |
| queries.py / analysis.py | SQL 筛选、摘要、趋势及游标；analysis仅再导出新查询入口 |
| time_ranges.py | 北京时间意图解析、半开秒边界、完整和部分日分段及历史意图兼容 |
| backup.py | 完整备份、精确格式校验、旧报销资料保全和隔离还原 |
| server.py / web/ | 本机HTTP边界、有限同步worker、原生HTML/JS/CSS |
| tests/ | 合成来源、隔离存储/请求/进程与重建安全回归 |
| scripts/ | 构建/许可证/启动，受控试用重建与独立规模基准 |

旧 archive.py 和旧业务迁移夹具已退役；查询不再解压单份 capture。历史对象的一次性提取放在重建工具，不为此保留旧报销协议或第二套运行期账本。

## 扩展纪律

外部调用经 Store，领域函数接受 Store 或既有连接；HTTP 通过同一查询和合计生成结果。来源使用只读连接。页面使用服务端精确汇总。

业务数据、输入、截图和包位于指定 data-dir/任务证据目录，不进入源码或 Trellis 管理目录。修改职责后检查所有生产者/消费者、导入依赖与 [质量要求](./quality-guidelines.md)。
