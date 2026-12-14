## §6 独立模型异步复核（三个固定点）

从 [T1–T6](triggers.md) 选点，在项目权威 reviews 目录准备[送审包](codex-review-pack.md)与[绑定材料](review-evidence.md#正式送审材料)。点 3 的 `fragile` 处置读[双门核查](../paper-audit.md)。从[实际加载入口](../plugin-invocation.md#independent-review-entry-and-read-only-continuity-check)取得 `PLUGIN_ROOT`。

### 授权和累计整改

核实用户决定覆盖对象、复核点、本轮材料及接收方。主会话从用户决定原件、[当前材料清单](review-evidence.md#正式送审材料)和获批的派发配置签发：

```powershell
python -B "$PLUGIN_ROOT/scripts/review_task.py" issue --output "<项目根>/authorization-events/<新批准>.json" --approver "<用户决定原件>" --inputs "<inputs.json>" --project-id "<项目身份>" --task-id "<任务ID>" --point 1 --provider-config "<送审配置.json>"
python -B "$PLUGIN_ROOT/scripts/review_task.py" revoke --output "<项目根>/authorization-events/<撤销>.json" --approval "<原批准>" --approver "<独立撤销决定原件>"
python -B "$PLUGIN_ROOT/scripts/review_task.py" migrate --output "<项目根>/authorization-events/<迁移后批准>.json" --approval "<v1 批准>" --inputs "<含原批准、决定与材料的清单>"
```

送审沿用获批路由。把事件与决定纳入本轮 `files`。在用户批准范围内修改普通材料时更新清单即可。超出项目、对象、复核点或接收方范围时重新取得授权。自主计划仍绑定计划文件 SHA。替代旧批准时写 `supersedes`，撤销使用独立决定原件和新输出路径。

### 一条命令推进一个复核点

```bash
python "$PLUGIN_ROOT/scripts/review_point.py" --reviews-dir "<权威 reviews>" \
  --point 1 --review-id "<对象 ID>" --pack "<包>" --inputs "<输入清单>" \
  --task-approval "<批准>" --provider-config "<送审配置.json>" --dry-run
```

按实际复核点传 `--point`，接续带 `--previous`，有冻结协议时带 `--preregistration`。检查 `stage`、`next_action` 与 `requirements.authorization_state=active` 后移除 `--dry-run`。原件或插件有变、更早的回执仍需解释时，用[只读预检](continuity-version-review.md)。按 `work_order` 修复验证，将 `draft` 用于下一轮。判词看 `review_completed` 与 `gate_passed`。等待期间推进独立且已授权的工作。

`decision_point` 非空时用宿主原生提问卡呈现 `decision_reason` 和 `decision_choices`。代码区分科学口径变化、同一问题两次未过且无新证据、未完成发送和受控原件缺失。收到 `preregistration_drift` 时先比对科学含义；确认有变化才传 `--scientific-scope-changed`。普通预检错误按 `next_action` 本地修复。

### 将复核工单追加到项目待办

核实回执与预期 SHA，用同一入口加 `--previous <回执> --expected-receipt-sha256 <摘要> --write-tasks <现有待办文件>`。以 `appended` 查看新增条数。按[任务计划](../autonomous-start.md)登记验收与销项。

### 复核风险与证据上下文

在复核包列出风险、复算范围和原件位置。专家裁决、实质变化后的新对象及逐项整改证据按[证据上下文说明](../../contracts/README.md#复核证据上下文)绑定。普通修复沿用原 `review_id`。

### 正式送审流程

主会话固定当前主张、适用输入域、反例及验收条件。协议自洽、实现符合性与执行就绪分别判断。对已绑定的实现补丁，检查实际 diff、授权和目标范围后落盘，再跑反例与受影响回归；科学口径和冻结证据交各自流程。新请求需核对已获批的 Responses 路由。模型名与请求参数仅记录本次调用。

用 `audit_dispatch.py --show-contract --point <1|2|3>` 取当前必查项、字段与模板；用 `--validate-report <报告或回执>` 离线解析。`--lint-pack` 核材料与证据。送审、回执复用和未完成发送由 dispatcher 及台账判断。历史回填先 `--ledger-backfill <项目根> --dry-run`，核对 `would_append`，获准后按相同台账追加。

### 请求失败与本地收尾

技术失败只返回错误，不写业务台账、不消耗轮次。重跑同一复核包会先检查已保存的有效响应，能恢复时直接补写回执或台账。

每次需重新发送时，宿主用原生提问卡确认故障已解除，再沿用原轮次发送。并行请求仍可能重复送达及计费，同一轮只发布一份正式回执。

### 任务内连续整改

在包里按阻断 ID 写明实际改动和证据位置，清单绑定受控原件。原验收要求实验或测试时，引用实际结果。手工和任务授权整改共用此流程。沿用对象和复核点，用 `--previous` 绑定上轮。争议证据按[格式](review-evidence.md#状态与争议)同轮提交。

本轮证据须达到销项或裁决条件。其他问题有新材料时，宿主仍按阻断 ID 核对是否触发 T5。无可行补证路径时记未解决，继续其余授权内工作。T5 选择继续整改后，送审仍须满足证据条件。

T4 按[版本复核接口](continuity-version-review.md#version-submission)绑定上一版通过回执、新材料和 `version_changes`。历史 v1 任务的终态记录只作只读历史，不再参与新发送。

### 复核全面性与不得无据扩张

首轮一次列全已证实阻断，逐项给位置、实际与预期、影响、最小改法和验收。纯风格或未经证实的疑点列为 `advice`。整改轮只评旧阻断、实际变化与受影响依赖；新增阻断须说明新证据推翻了哪项原主张。涉及数据泄漏、协议矛盾、缺原始证据时，按当前科学硬门。候选首审和点 3 本地销项按[候选合同](codex-review-pack.md#候选首审合同)。
