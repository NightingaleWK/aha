# 在 aha 使用 OpenSpec

在 Codex Desktop 或 Antigravity 打开 aha 项目，直接说「为……建立 OpenSpec 提案」，或者「继续 `<change-id>`，先告诉我还差哪些验收」。仓库使用 OpenSpec 2.3.0 的 `spec-driven` 和 `core`。两端读取同一个仓库的同一份 change；切换电脑或检出时需先同步对应分支上的变更文件。已有未提交内容只在原工作副本内可见。

| 要办的事 | 项目入口 | 可独立复核的结果 |
| --- | --- | --- |
| 找当前规则或在办项 | 读 [AGENTS.md](../../AGENTS.md)，运行 `openspec list --specs`、`openspec list` | 用 `openspec show <capability> --type spec` 阅读完整场景 |
| 提新需求 | Codex 调用 `$openspec-propose`，Antigravity 调用 `/openspec-propose`，也可用自然语言。尚需研究时用 `openspec-explore` | `openspec/changes/<id>/` 下的 proposal、specs 差异、设计和任务写明范围、限制和待决项 |
| 续接或修订 | 给出原 ID。用 `openspec status --change <id>` 和 `openspec instructions apply --change <id> --json` 查文件和下一项 | 两端核对同一目录、待办勾选、已批准范围、证据和阻塞。修订使用 `openspec-update-change` |
| 实施和验证 | `openspec-apply-change` 按已授权任务实施。在 `tasks.md` 勾选做完的项，必要时另存 `verification.md` | 运行下方严格校验，并按[工程验收表](engineering.md#验收与测试)核对实际业务。记录环境、结果和缺口 |
| 同步并归档 | 完成后用 `openspec-archive-change`，依其指引比较 delta 和正式规范；需要提前同步时用 `openspec-sync-specs` | 从活动清单消失；在 `openspec/changes/archive/` 可查原 change；用 `openspec show` 复核新增、修改或删除的条款 |

```bash
openspec validate <id> --type change --strict --no-interactive
openspec validate --all --strict --no-interactive
openspec validate --archived --strict --no-interactive
```

新增能力时在 delta 的 `## Purpose` 写清使用者、目的及可观察结果。2.3.0 的 CLI 归档可接收缺少 Purpose 的 delta，但生成的占位正文会使正式规范严格校验失败；过短的 Purpose（少于 50 个字符）也会被严格校验报出。归档后须再次校验主规范。

产品事实位于 [openspec/specs](../../openspec/specs/)。实施、桌面交付、清理和发布分别按[工程约定](engineering.md)、[交付约定](guides/delivery-and-cleanup.md)和[发布合同](guides/release-contract.md)执行。维护者的批准、拒绝、待定和后续建议放在相应 change，未决业务规则以用户决定为准。纯流程、重构或说明且确实没有规范变化的 change 可以在自身 `.openspec.yaml` 声明 `skip_specs: true`。

## 维护客户端入口

在仓库根目录使用 `openspec --version`、`openspec schemas --json`、`openspec doctor --json` 核对版本、schema 和 repo-local 根目录。2.3.0 的项目级 core 安装会生成一个路由技能和六个工作流技能，`.agents/skills/.openspec-target` 记录 `codex` 和 `antigravity`。Codex Desktop 可在 Skills 选择技能。客户端已打开时重新打开项目或新建会话以刷新技能列表。

新检出使用仓库已提交的入口即可。重新生成或升级前先看 Git 状态，核对已有自定义内容，使用下列项目级配置，检查更新差异后再严格校验。项目约定放在 AGENTS.md、openspec/config.yaml 和本目录。核心 profile 的续接用 status、update 或 apply；验证用 validate 及项目测试。

```bash
openspec init . --tools codex,antigravity --profile core --scope project --language 简体中文 --no-animation
openspec update --dry-run --json
openspec update
```

两个客户端的项目技能位置可查[上游工具说明](https://github.com/Fission-AI/OpenSpec/blob/v2.3.0/docs-lab/reference/supported-tools.md)。本次安装、更新和交接的实测结果见[迁移记录](migration.md)。
