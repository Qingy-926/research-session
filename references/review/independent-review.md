## §6 独立模型异步复核（三个固定点）

从 [T1–T6](triggers.md) 选点，在项目权威 reviews 目录准备[送审包](codex-review-pack.md)与[绑定材料](review-evidence.md#正式送审材料)。点 3 的 `fragile` 处置读[双门核查](../paper-audit.md)。从[实际加载入口](../plugin-invocation.md#independent-review-entry-and-read-only-continuity-check)取得 `PLUGIN_ROOT`。

### 授权和累计整改

核实用户决定覆盖对象、复核点、本轮材料及接收方。主会话从用户决定原件、[当前材料清单](review-evidence.md#正式送审材料)和获批的派发配置签发：

```powershell
python -B "$PLUGIN_ROOT/scripts/review_task.py" issue --output "<项目根>/authorization-events/<新批准>.json" --approver "<用户决定原件>" --inputs "<inputs.json>" --project-id "<项目身份>" --task-id "<任务ID>" --point 1 --provider-config "<送审配置.json>"
python -B "$PLUGIN_ROOT/scripts/review_task.py" revoke --output "<项目根>/authorization-events/<撤销>.json" --approval "<原批准>" --approver "<独立撤销决定原件>"
python -B "$PLUGIN_ROOT/scripts/review_task.py" migrate --output "<项目根>/authorization-events/<迁移后批准>.json" --approval "<v1 批准>" --inputs "<含原批准、决定与材料的清单>"
```

送审沿用获批路由。主会话把事件、决定和前序批准链纳入最终清单的 `files`。材料或范围变化时，按新的用户决定签发事件并加 `--supersedes <上一批准>`。撤销使用独立决定原件和新输出路径。迁移后保留原批准和历史回执。

### 一条命令推进一个复核点

```bash
python "$PLUGIN_ROOT/scripts/review_point.py" --reviews-dir "<权威 reviews>" \
  --point 1 --review-id "<对象 ID>" --pack "<包>" --inputs "<输入清单>" \
  --task-approval "<批准>" --provider-config "<送审配置.json>" --dry-run
```

按实际复核点传 `--point`，接续带 `--previous`，有冻结协议时带 `--preregistration`。检查 `stage`、`next_action` 与 `requirements.authorization_state=active` 后移除 `--dry-run`。原件或插件有变、更早的回执仍需解释时，用[只读预检](continuity-version-review.md)。按 `work_order` 修复验证，将 `draft` 用于下一轮。判词看 `review_completed` 与 `gate_passed`。等待期间推进独立且已授权的工作。

`decision_point` 非空时用宿主原生提问卡呈现 `decision_reason` 和 `decision_choices`。代码区分科学口径变化、同一问题两次未过且无新证据、故障解除确认、受控原件缺失。收到 `preregistration_drift` 时先比对科学含义；确认有变化才传 `--scientific-scope-changed`。普通预检错误按 `next_action` 本地修复。

### 将复核工单追加到项目待办

核实回执与预期 SHA，用同一入口加 `--previous <回执> --expected-receipt-sha256 <摘要> --write-tasks <现有待办文件>`。以 `appended` 查看新增条数。按[任务计划](../autonomous-start.md)登记验收与销项。

### 风险计划、裁决与谱系侧件

风险层只决定同一触发点下的复核深度，不替代 T1–T6。需要时把版本化侧件绑定到 `--inputs`，再用 `--review-plan`、`--adjudication`、`--lineage` 传入。

- `review-plan`：`risk_tier`、`review_depth`、`risk_basis`、`claim_refs`、`recompute_scope`、`independence`、`authorization_ref`；须与 `--review-id` 一致并按 SHA-256 绑定。
- `adjudication`：人类领域裁决；R3/R4、意见冲突、缺关键专长、T5 或用户指定时使用；不覆盖回执、不签发授权、不写总账。
- `lineage`：后继对象谱系；只在研究对象、确认性主张或设计实质变化时使用，继承旧阻断并绑定旧回执、diff 和用户决定；普通修复、改名继续原 `review_id`。

侧件缺失按原流程；存在但未绑定、摘要不符或 `review_id`/`point` 不匹配时，入口在 `sidecar_invalid` 停下。

### 正式送审流程

主会话固定当前主张、适用输入域、反例及验收条件。协议自洽、实现符合性与执行就绪分别判断。对已绑定的实现补丁，检查实际 diff、授权和目标范围后落盘，再跑反例与受影响回归；科学口径和冻结证据交各自流程。新请求需核对已获批的 Responses 路由。模型名与请求参数仅记录本次调用。

用 `audit_dispatch.py --show-contract --point <1|2|3>` 取当前必查项、字段与模板；用 `--validate-report <报告或回执>` 离线解析。`--lint-pack` 核材料与证据。送审、回执复用和规则兼容由 dispatcher 及台账判断。历史回填先 `--ledger-backfill <项目根> --dry-run`，核对 `would_append` 与覆盖状态，获准后按相同台账追加。

### 统一复核恢复入口（仅台账维护）

用阻断结果的 `entry_id` 执行 `audit_dispatch.py --review-recovery <entry_id>`，按 `recovery_options` 选类型。使用原台账。依次取 `--recovery-action template`、绑定外部核查原件并 `apply --dry-run`、核准后 `apply --confirm-recovery-review`。证据字段与撤销参数用命令 `--help`。解除 `deadlock` 时先找回 SHA 与台账一致的回执；原判词继续作为历史。

### 已核实的测试夹具误登记（仅台账维护）

只有独立审核者核实夹具来源、测试输入、完整生成字节和运行记录后，才可走 `--recovery-type fixture`。由宿主核实职责分离。原生夹具使用模板要求的留存 provenance；官方 reviews 中的回执按原复核链处理。

### 发送中断后的查验与恢复

先读只读预检的 `send_state`。原进程退出，且 `local_closeout_available` 与 `current_inputs_match` 均为真时，用原参数 `--finish-review` 收尾。否则按包和请求身份查本地证据及可访问的受管服务记录，记下所查范围、结果和限制。远端终态以逐请求原件为依据；本地进程退出或接收记录不足以判断远端终态。需要维护锁或登记回执时走[恢复入口](#统一复核恢复入口仅台账维护)，按模板绑定证据。

`fault_confirmation` 返回 `confirmation_template`。先核对锁身份，再请用户选择“已解除，重发 / 还没解除”。获确认后填写 `decision=fault_cleared` 与带时区的 `confirmed_at`。v2 另按该次决定签发 `issue --replace-unknown <原 intent entry ID> --supersedes <上一批准>`，把事件及决定纳入清单。以当前批准加 `--resend-confirmed --confirmation <该文件>` 发送一次。再失败时，新确认和授权绑定本次失败的 intent。历史 v1 补充授权由该入口生成。

直接维护台账时，根据核查结果选 `recover_failed_send`、`reconcile_receipted_send` 或 `reserve_one_replacement`。恢复模板给请求身份，`review_ledger.py` 的 `_read_recovery_evidence()` 与 `apply --dry-run` 核对证明字段。结果仍未知且用户批准承担可能重复送达和计费时，留存原始决定及查验记录。预留返回 `replacement_of`；直接派发用 `--replace-unknown <该值>`，绑定该请求的授权及原包字节。优先用上面的单命令入口生成核查记录。

### 首审报告的受控格式纠正

保存原始报告，先做离线校验；另需格式纠正请求时，核对外发授权并走[纠正命令](codex-review-pack.md#受控格式纠正旁证)。获得 `corrected_previous` 后，把原失败回执、旁证及其请求、返回、台账证据纳入清单，以 `--previous <原回执> --corrected-previous <旁证>` 接续。

### 任务内连续整改

当前阻断逐项绑定实质改动或新证据。制备增量包时提交实际 diff、原始证据与本轮成功验证；在 `remediation_progress` 填 `finding_id/path/verification`。沿用对象与复核点，以 `--previous` 绑定上一轮；需要复算争议时按[证据格式](review-evidence.md#状态与争议)在同轮提交。

T4 按[版本复核接口](continuity-version-review.md#authorization)绑定上一版通过回执、新材料和消费证据。历史 v1 任务的终态登记和恢复见[跨任务接续](continuity-version-review.md#resuming-an-explicitly-stopped-task)。

### 复核全面性与不得无据扩张

首轮一次列全已证实阻断，逐项给位置、实际与预期、影响、最小改法和验收。纯风格或未经证实的疑点列为 `advice`。整改轮只评旧阻断、实际变化与受影响依赖；新增阻断须说明新证据推翻了哪项原主张。涉及数据泄漏、协议矛盾、缺原始证据时，按当前科学硬门。候选首审和点 3 本地销项按[候选合同](codex-review-pack.md#候选首审合同)。
