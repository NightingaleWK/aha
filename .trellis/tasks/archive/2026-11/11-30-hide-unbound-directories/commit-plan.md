# 本地提交计划

在 `codex/hide-unbound-directories` 提交一个完整的功能改动。

`feat: 支持批量隐藏和恢复未绑定目录`

- `src/aha/project_directories.py`、`src/aha/queries.py`、`src/aha/storage.py`、`src/aha/server.py`
- `src/aha/web/app.js`、`src/aha/web/index.html`、`src/aha/web/style.css`
- `tests/test_project_directories.py`、`tests/test_http.py`、`tests/web_state.test.cjs`
- `.trellis/spec/backend/directory-structure.md`、`.trellis/spec/backend/project-association-contract.md`
- `.trellis/spec/frontend/local-web-contract.md`、`.trellis/spec/frontend/state-management.md`
- `.release/changes/hide-unbound-directories.json`

用户确认后先提交上述功能文件，再按 Trellis 流程归档任务和记录验收。
