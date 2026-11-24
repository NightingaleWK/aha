# CC Switch 4.0.40 兼容性与桌面验收

核验日期为 2026-11-24（北京时间）。

## 上游和来源

- 本机正在运行 CC Switch 4.0.40。官方标签指向 `f19a9d4f4f08bda03106a7be87c77cbcdf55b019`，结构常量为 27，新连接默认启用 WAL。本机数据库头读取到 WAL 标记，aha 同步任务实际报告 `source_schema_version=27`。[版本说明](https://github.com/farion1231/cc-switch/releases/tag/v4.0.40) · [结构常量](https://github.com/farion1231/cc-switch/blob/f19a9d4f4f08bda03106a7be87c77cbcdf55b019/src-tauri/src/database/mod.rs#L54-L56) · [WAL 配置](https://github.com/farion1231/cc-switch/blob/f19a9d4f4f08bda03106a7be87c77cbcdf55b019/src-tauri/src/database/mod.rs#L180-L189)
- 与结构 27 上一次验收的 4.0.35 基线比较，`proxy_request_logs`、`usage_daily_rollups`、`model_pricing` 的 `CREATE TABLE IF NOT EXISTS` 声明经空白归一后相同。SQL 导出仍以 `-- user_version: N` 声明版本，本轮对 SQL 的核验范围为上游源码。[4.0.35 建表源码](https://github.com/farion1231/cc-switch/blob/61c43c036ec7eb3a6950b292729d6a7094abe716/src-tauri/src/database/schema.rs) · [4.0.40 建表源码](https://github.com/farion1231/cc-switch/blob/f19a9d4f4f08bda03106a7be87c77cbcdf55b019/src-tauri/src/database/schema.rs) · [SQL 导出](https://github.com/farion1231/cc-switch/blob/f19a9d4f4f08bda03106a7be87c77cbcdf55b019/src-tauri/src/database/backup.rs#L945-L954)

## Windows 实测和交付

公开 v0.6.0 的源码标签为 `f8646631b30857827a80778aa8a5e0a10871933f`。正式 Windows x64 单文件 EXE 的大小为 12,853,578 字节，下载副本、实际桌面副本和 GitHub 发布资产的 SHA256 均为 `4a2d8fed5dfff0e6c02b8e7466a4f9fa7a32e62f851457675f01e12630362a3d`。 [aha v0.6.0 正式发布](https://github.com/NightingaleWK/aha/releases/tag/v0.6.0)

| 验收位置 | 启动同步 | 手动同步 | 退出 |
| --- | --- | --- | --- |
| 已校验的正式下载副本 | 完成，导入真实 Codex 用量，结构 27 | 完成，结构 27 | 进程退出码 0，运行描述符已删除 |
| Windows 系统桌面 `aha.exe` | 在独立台账完成，导入真实 Codex 用量，结构 27 | 本轮由正式下载副本覆盖 | 进程退出码 0，运行描述符已删除 |

Windows 通过 `DesktopDirectory` 定位实际桌面。该位置未找到 `aha.exe`，测试通过后用正式发布副本补齐。两次均使用独立临时 `--data-dir` 和 `--no-browser --no-tray`，通过本机 HTTP 审查产品版本和启动实例身份，提交同步请求，等待作业完成。CCS 原库由现有适配器以只读方式打开，验收台账与正式资料隔离。

既有发布回执记录了正式 v0.6.0 的结构 27 SQL 导入检查，构建运行时 SHA256 为 `2d64ab084e0aa6c3d8ffab874ef7a08fd35b4fbf452dc1353e89d06dc7ea8642`。[v0.6.0 发布回执](https://github.com/NightingaleWK/aha/blob/dc41d0d68b93f118839f82f8a02c1da6d339dc8d/.trellis/tasks/archive/2026-11/11-18-ccs-schema-27/research/release-v060-publication.json)

物理托盘、原生 Excel 与 A4 PDF 的历史回执来自 CCS 结构 27 适配阶段的本机 OneFile（版本号 0.5.1）。[OneFile 验收](https://github.com/NightingaleWK/aha/blob/dc41d0d68b93f118839f82f8a02c1da6d339dc8d/.trellis/tasks/archive/2026-11/11-18-ccs-schema-27/research/onefile.json) · [物理托盘](https://github.com/NightingaleWK/aha/blob/dc41d0d68b93f118839f82f8a02c1da6d339dc8d/.trellis/tasks/archive/2026-11/11-18-ccs-schema-27/research/tray.json) · [Excel 与 A4 PDF](https://github.com/NightingaleWK/aha/blob/dc41d0d68b93f118839f82f8a02c1da6d339dc8d/.trellis/tasks/archive/2026-11/11-18-ccs-schema-27/research/office-onefile.json)

## 清理

核对任务专有临时目录、归属标记、进程和重解析点后，删除两套验收台账、正式下载副本、验证脚本及对应临时解包目录，共 135,521,435 字节（129.24 MiB）。确认目录已不存在、验收进程已退出、桌面 EXE 的 SHA256 与发布资产一致。

## 发版评估

GitHub 最近公开版本为 v0.6.0。核验时 `origin/main` 为 `dc41d0d68b93f118839f82f8a02c1da6d339dc8d`，与发布标签相比只有 0.6.0 发布验收归档资料。建议继续使用 v0.6.0，本次无需单独发版，累计无待发产品改动，无需新增 What’s New。SQLite 兼容和桌面交付检查已经完成。[v0.6.0 发布验收记录](https://github.com/NightingaleWK/aha/blob/dc41d0d68b93f118839f82f8a02c1da6d339dc8d/.trellis/tasks/archive/2026-11/11-18-ccs-schema-27/research/release-v060-publication.json)
