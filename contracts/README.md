# 双端契约

Codex 与 Claude 共用本目录的版本化契约。运行时验证使用 Python 标准库。

- `provider-adapter.v1.json`：provider 配置允许的键只有 `url`、`model`、`provider`、`api_key_env`，与 `audit_dispatch.py` 的 `_provider_config` 严格一致。`api_key_env` 只写环境变量名，任何密钥值都不得写入配置、日志或回执。解析后的路由把 `wire_model` 视为 `model` 后仍应符合该 schema。
- `run-manifest.v1.json`：CLI 运行的脱敏 JSON 清单。只有 `status=gate_passed` 表示复核门通过。设置 `RESEARCH_SESSION_RUN_MANIFEST_DIR` 后，`audit_dispatch.py` 的适用命令写入新的 `<run_id>.json`。只读预检与 `--dry-run` 不写清单。
- `recovery.v1.json`：暂停/恢复与错误语义的稳定字符串，逐项对应脚本真实输出；新增状态必须先改脚本再加枚举。
- `task-approval.v2.json`：用户授权事件。
- `authorization-revocation.v1.json`：追加式撤销记录，按路径与 SHA 绑定原批准和独立撤销决定（`approver`）。
- `plan.v2.json`：按依赖排序的自主链动作计划。
- [review-evidence-context.v1.json](review-evidence-context.v1.json) 记录专家裁决和后继谱系。绑定入口为 `inputs.review_evidence_context`，正式判词沿回执合同读取。
- [workflow-stages.v1.json](workflow-stages.v1.json) 记录命名流程阶段及接续卡字段。阶段的必备输入和产物以各 `WORKFLOW.md` 为准。

## 回执读取

正式读取入口是 [research_session.review.reader](../research_session/review/reader.py) 的 `inspect_receipt(path, checklist_count=None, *, raw=None)`，只依赖 Python 标准库。新项目配置将整个 `research_session` 包归档在项目内（不能只固定兼容脚本），记录归档路径和 SHA-256，并在加载前核对摘要。固定后的读取器随项目交付，可跨宿主插件更新或缓存清理继续使用。只有项目需要读取新格式时才另存经过原件回放验证的快照，并由新配置绑定。

传入回执路径，或传入用于诊断的 `path` 和回执原字节 `raw`。结果含 `receipt`、`context` 和 `diagnostics`。新回执按原绑定的检查项数量解释。旧回执使用对应复核点的历史值，调用方也可传入该轮实际数量。当前授权、材料、发送与登记由预检和派发入口核对。

三点 `audit_dispatch.py --show-contract --point <1|2|3>` 输出当前合同。`rules_sha256` 覆盖实际提示词、必查项和双门判据。变更时核对 `tests/test_rule_binding_coverage.py` 的合同快照和离线回放。软件来源由发行 ZIP 的逐文件清单记录。

## 复核证据上下文

将 `*.review-evidence-context.json` 的 `{path, sha256}` 写入 `inputs.review_evidence_context`，将侧件及所引原件纳入 `files`。复核包附上所需原文或受控摘录。

- `adjudication` 引用本轮基线或谱系前身的正式回执、对应 finding、专家裁决与证据。独立复核核实意见并在正式回执给出判词。用户批准通过授权事件记录。
- `lineage` 用于新对象首审，引用台账中前身的唯一最新正式回执，写明设计差异与每条开放阻断的处置依据。用 `review_subject` 绑定前身和后继各自的受控原件。后继使用覆盖新对象的 v2 用户授权。

## 授权事件

按[授权签发流程](../references/review/independent-review.md#授权和累计整改)使用 `issue`、`revoke` 或 `migrate` 在项目根的 `authorization-events` 追加记录。需要替代旧批准时才填 `supersedes`。版本复核将上一版通过回执纳入当前材料。自主计划仍须在 `scope.materials` 绑定计划原字节。

当前操作先校验事件目录，再按 `revoked`、`superseded`、`active` 的顺序判定。发送复核和领取计划动作需要 `active`。`historical` 用于只读解释，沿用原批准、决定、回执与台账。

## 版本策略

2026-12-14，10.0.0 候选。普通复核的 `task-approval.v2.json` 允许省略 `scope.materials`，以每次的 `inputs.files` 核对材料。`recovery.v1.json` 补列隔离候选的 `candidate_passed`，该状态不开放正式门。旧回执和旧台账只读。

9.0.0 起：新回执写 `research-session/review` + `format: 1`。普通回执与版本链回执共用一套字段，`lineage.parent` 可选；v1/v2 只读适配。`format` 仅在破坏性变更时递增，不再为每种情况新增 `vN`。

8.1.0（计划）：新增 `review-evidence-context.v1.json`。8.0.0 输入、回执、授权和台账沿原契约读取。候选侧件的迁移见[迁移说明](../docs/migration-8.md)。

2026-12-10，7.13.0：新增授权事件、撤销记录和计划 v2。v1 批准的迁移见上文，历史回执与台账沿原契约读取。

2026-11-29，7.0.0：`recovery.v1.json` 增加本地收尾及格式纠正阶段。升级后沿原权威台账登记。收尾结果仅确认本地登记，复用前仍需核对当前输入。

2026-11-28，6.9.4：`recovery.v1.json` 新增错误阶段 `response_evidence`，表示完整响应已收到、终态凭据未能保存。本次发送保持锁定，后续沿原对账流程处理。

2026-11-24，6.7.0：新增 `review-context.v1.json`，区分复核范围/阶段、报告合同及材料 revision。普通流程保留 `research-session/review/v1`；显式版本链使用 `research-session/review/v2`，包含 `revision >= 2`、`context`、`version_parent{path,sha256,revision,cycle}`，并绑定 `binding.version`。新客户端仍读 v1，历史缺省 revision=1，不修改原件；旧客户端不得把 v2 当 v1。输入差异、追加授权与消费记录见[接口说明](../docs/continuity-version-review.md)。

2026-11-22，6.1.0：`recovery.v1.json`新增可选出口`task_revise`，用于已批准任务内连续整改；受控模式已有状态保持原义。新任务绑定和CLI用法见[独立复核](../references/review/independent-review.md#任务内连续整改)。

文件名与 schema 标识记录契约主版本。删除字段、改变字段或枚举的含义时另建下一主版本，旧契约至少保留一个发布周期。变更与弃用在本节登记版本、原因和迁移方式。历史记录按其原契约读取。
