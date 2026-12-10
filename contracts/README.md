# 双端契约

Codex 与 Claude 共用本目录的版本化契约。运行时验证使用 Python 标准库。

- `provider-adapter.v1.json`：provider 配置允许的键只有 `url`、`model`、`provider`、`api_key_env`，与 `audit_dispatch.py` 的 `_provider_config` 严格一致。`api_key_env` 只写环境变量名，任何密钥值都不得写入配置、日志或回执。解析后的路由把 `wire_model` 视为 `model` 后仍应符合该 schema。
- `run-manifest.v1.json`：CLI 运行的脱敏 JSON 清单。只有 `status=gate_passed` 表示复核门通过。设置 `RESEARCH_SESSION_RUN_MANIFEST_DIR` 后，`audit_dispatch.py` 的适用命令写入新的 `<run_id>.json`。只读预检与 `--dry-run` 不写清单。
- `recovery.v1.json`：暂停/恢复与错误语义的稳定字符串，逐项对应脚本真实输出；新增状态必须先改脚本再加枚举。
- `task-approval.v2.json`：用户授权事件，字段为 `approver`、`scope`、`revoked`、`supersedes`、`replacement_of`；未知字段按无效处理。
- `authorization-revocation.v1.json`：追加式撤销记录，按 SHA 绑定被撤销的批准；不改写原批准字节。
- `plan.v2.json`：按依赖排序的自主链动作计划。

## 回执读取

正式读取入口是 [review_receipt.py](../skills/research-session/scripts/review_receipt.py) 的 `inspect_receipt(path, checklist_count=None, *, raw=None)`，只依赖 Python 标准库。新项目配置将读取器的原字节归档在项目内，记录归档路径和 SHA-256，并在加载前核对摘要。固定后的读取器随项目交付，可跨宿主插件更新或缓存清理继续使用。只有项目需要读取新格式时才另存经过原件回放验证的快照，并由新配置绑定。

传入回执路径，或传入用于诊断的 `path` 和回执原字节 `raw`。结果含 `receipt`、`context` 和 `diagnostics`。新回执按原绑定的检查项数量解释。旧回执使用对应复核点的历史值，调用方也可传入该轮实际数量。当前授权、材料、发送与登记由预检和派发入口核对。

三点 `audit_dispatch.py --show-contract --point <1|2|3>` 输出当前合同。发行 ZIP 的逐文件清单记录软件来源。普通版本号、制图或非合同文档调整无需兼容登记。变更正式判据、报告解释、授权或防重语义时，对照 `tests/test_rule_binding_coverage.py` 中的合同快照和离线回放，再逐项登记已验证的迁移动作。

## 授权事件

用 [授权签发流程](../skills/research-session/references/independent-review.md#授权和累计整改)绑定用户决定与材料。复核发送和自主计划领取检查当前事件状态。撤销在项目根 `authorization-events` 追加记录。新批准用 `supersedes` 绑定旧批准；补发还用 `replacement_of` 绑定未知请求。版本复核把上一版通过回执纳入当前材料。自主计划把计划原字节纳入授权范围，再按动作依赖推进。

迁移时从已绑定的 v1 批准及清单调用 `review_task.migrate_v1_approval(path, files)`，将结果另存为 v2 事件。保留原批准、决定来源、历史回执与台账用于回放。

## 版本策略

2026-12-10，7.13.0：新增 `task-approval.v2.json`、`authorization-revocation.v1.json` 与 `plan.v2.json`。v2 授权按 `approver` 与 `scope` 执行；v1 回执与台账仍按原语义解释。v1 批准可一次性迁移为 v2，保留 `approver` 与 `scope`，用 `supersedes` 指向原 v1 批准。

2026-11-29，7.0.0：`recovery.v1.json` 增加本地收尾及格式纠正阶段。升级后沿原权威台账登记。收尾结果仅确认本地登记，复用前仍需核对当前输入。

2026-11-28，6.9.4：`recovery.v1.json` 新增错误阶段 `response_evidence`，表示完整响应已收到、终态凭据未能保存。本次发送保持锁定，后续沿原对账流程处理。

2026-11-24，6.7.0：新增 `review-context.v1.json`，区分复核范围/阶段、报告合同及材料 revision。普通流程保留 `research-session/review/v1`；显式版本链使用 `research-session/review/v2`，包含 `revision >= 2`、`context`、`version_parent{path,sha256,revision,cycle}`，并绑定 `binding.version`。新客户端仍读 v1，历史缺省 revision=1，不修改原件；旧客户端不得把 v2 当 v1。输入差异、追加授权与消费记录见[接口说明](../docs/continuity-version-review.md)。

2026-11-22，6.1.0：`recovery.v1.json`新增可选出口`task_revise`，用于已批准任务内连续整改；受控模式已有状态保持原义。新任务绑定和CLI用法见[独立复核](../skills/research-session/references/independent-review.md#任务内连续整改)。

契约版本固定为 `v1`，文件名带主版本号。稳定接口是上述三个文件的字段名、枚举值与必填集；新增可选字段不升主版本，删除或改义字段、改变枚举语义必须新建 `*.v2.json` 并保留 v1 至少一个发布周期。变更与弃用在本文件登记一行：日期、版本、字段、原因、迁移方式；已弃用字段在下一主版本移除，旧清单只读保留，不就地改写。
