# 隐藏和恢复未绑定目录实施计划

## 实施顺序

1. 复核任务规划已获批准后启动 Trellis 任务，按清单注入现有规范。确认当前分支、工作树和可用的隔离验证环境。
2. 实现项目目录视图、路径身份与隐藏资格判断，在 Store 事务中保存批量设置。接入认证 HTTP 路由，沿用既有错误消息和路径校验约定。
3. 在「工作目录与自动识别」增加批量隐藏和恢复动作。替换项目编辑器的已识别目录候选来源，保留已绑定目录、手动输入、归属预览和转移。连接目录刷新、选择、键盘、焦点和错误反馈。
4. 增加能捕捉新增行为的回归测试。具体检查包括等价路径、父子目录、旧设置、重复／过期／部分冲突请求、原子写入、重启、备份还原、过时页面响应，以及用量与费用的同范围比对。
5. 更新适用的归属与页面契约，随代码提供中文 `.release/changes/hide-unbound-directories.json`。核对产品改动、测试、发布说明与计划一致。
6. 先验证实际浏览器和原生 Directory 包，再构建并独立验证 OneFile。确认 Windows 实际桌面、同名文件归属与占用，交付并从桌面启动 `aha.exe`。用隔离资料执行隐藏、恢复、重开和退出，记录源码指纹、产物 SHA256 和已验证结果。
7. 盘点并清理已确认不再使用的任务临时资料。按流程保留验收记录并收尾，之后给出相对最近公开版本的累计待发内容、建议版本、What’s New 预览和实际验收缺口。

## 验证

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m ruff check src tests scripts
.venv/bin/python -m mypy src/aha
.venv/bin/python -m compileall -q src/aha
node --check src/aha/web/app.js
node --test tests/web_state.test.cjs
```

使用通过项目 SQLite 门禁的环境执行。通过现有 HTTP 测试夹具验证认证、CSRF、失败恢复及隐藏保存后原分析仍可读。完整备份测试用独立的还原目录，核对隐藏设置和已保存原包。用合成用量比较隐藏前后的用量条数、参考成本、归属与占用。

实际浏览器覆盖从勾选到恢复的完整流程、项目候选、刷新和重启、历史目录查询、空状态、窄屏长路径及键盘。验证一个页面提交时另一个页面更新同一目录或绑定项目，确认原子拒绝和刷新后重选。

Windows 构建使用 [现有构建入口](../../../scripts/build_windows.py) 和 [本机交付规范](../../spec/backend/delivery-and-cleanup.md)。产物与桌面副本 SHA 一致后，核对桌面副本的真实 HTTP 和界面、业务状态、清洁退出、端口与描述符。验收按 [质量规范](../../spec/backend/quality-guidelines.md) 与 [发布合同](../../spec/backend/release-contract.md) 记录。
