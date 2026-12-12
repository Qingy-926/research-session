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

8.1.0 计划加入可选的 `review-evidence-context/v1`。8.0.0 项目沿用现有输入、回执、授权和台账。使用过未发布的候选侧件时，把 `review-plan` 的风险和复算范围写进复核包，把 `adjudication` 与 `review-lineage` 所需证据迁到新契约。移除三个候选 CLI 参数与本轮清单中的候选文件，加入新侧件及引用原件，并按新材料签发用户授权。旧回执和原始侧件留存为历史。

回滚时使用 8.0.0 的入口和当时的材料清单。含新证据侧件的工作从已归档的原输入、包和回执回读。待收尾请求使用发起该请求的脚本和冻结输入处理。

| 7.x 路径 | 8.0.0 路径 |
|---|---|
| `skills/research-session/scripts/` | `scripts/`，文件名和 CLI 参数沿用。 |
| `skills/research-session/references/` | `references/`；复核材料、操作说明、版本说明及规则兼容清单在 `references/review/`。 |
| `skills/research-session/templates/`、`skills/research-session/styles/` | `references/templates/`、`references/styles/`。 |
| `skills/research-session/assets/` | `assets/research-session/`。 |
| `skills/research-session/tests/` | `tests/research_session/`；运行 `python -m pytest tests -q -ra`。 |
| `skills/paper-deep-reading/examples/`、`skills/task-perspectives/references/` | `references/examples/paper-deep-reading/`、`references/methods/task-perspectives/`。 |

升级前保存使用中的版本、完整安装载荷及文件 SHA-256。遇到发现或运行回归，用同一宿主的更新机制重装已经验证过的旧载荷，核对版本、哈希与入口回放。回退只替换插件和必要的活动引用，不改写研究项目的冻结产物、回执、总账或授权事件。参见[版本与发布流程](versioning-release.md#3-回滚)。
