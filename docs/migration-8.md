# 8.0.0 迁移与回退

保留 21 个旧调用名，另加选题定案 `idea-to-prereg`、执行登记 `run-to-ledger`、复现审计 `repro-audit`。不要只复制 `skills/`；保留[完整安装树](install.md)。

| 旧入口 | 正文位置 |
|---|---|
| `research-session` | [入口路由](../references/entry/research-session.md) |
| `research-copilot` | [主控](../roles/lead/ROLE.md) |
| `research-reviewer` | [审稿](../roles/reviewer/ROLE.md) |
| `research-scout` | [选题定案](../workflows/idea-to-prereg/WORKFLOW.md) |
| `research-run` | [执行登记](../workflows/run-to-ledger/WORKFLOW.md) |
| 其他 16 个旧技能 | `references/methods/<旧技能名>.md`，读同名 `SKILL.md` 的链接。 |

原入口的复核触发表移到 [T1–T6](../references/review/triggers.md)。按本次安装路径更新活动引用；历史回执保留原路径和哈希。

本轮新增的可选侧件 `review-plan.v1`、`adjudication.v1` 和 `review-lineage.v1`。它们必须作为受控材料绑定到 `--inputs`，不改变旧回执、旧授权或旧台账的读取。旧记录没有这些字段时按“历史未记录”处理，不要求补写；只有新任务需要风险分级、人类裁决或后继对象谱系时才提供。

| 7.x 路径 | 8.0.0 路径 |
|---|---|
| `skills/research-session/scripts/` | `scripts/`，文件名和 CLI 参数沿用。 |
| `skills/research-session/references/` | `references/`；复核材料、操作说明、版本说明及规则兼容清单在 `references/review/`。 |
| `skills/research-session/templates/`、`skills/research-session/styles/` | `references/templates/`、`references/styles/`。 |
| `skills/research-session/assets/` | `assets/research-session/`。 |
| `skills/research-session/tests/` | `tests/research_session/`；运行 `python -m pytest tests -q -ra`。 |
| `skills/paper-deep-reading/examples/`、`skills/task-perspectives/references/` | `references/examples/paper-deep-reading/`、`references/methods/task-perspectives/`。 |

升级前保存使用中的版本、完整安装载荷及文件 SHA-256。遇到发现或运行回归，用同一宿主的更新机制重装已经验证过的旧载荷，核对版本、哈希与入口回放。回退只替换插件和必要的活动引用，不改写研究项目的冻结产物、回执、总账或授权事件。参见[版本与发布流程](versioning-release.md#3-回滚)。
