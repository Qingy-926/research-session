## §6 独立模型异步复核（三个固定点）

进入本流程的条件见 [SKILL.md §6](../SKILL.md#6-复核触发条件)。

```mermaid
flowchart LR
  D["准备材料并核对已有授权"] -->|"代理预检并送审"| S["发送意图已登记"]
  S -->|"合同通过并登记"| V["已有回执"]
  S -->|"已存响应、输入匹配、原进程退出：--finish-review"| V
  S -->|"送达未明：只读预检"| U["暂停有依赖的发送"]
  S -->|"格式失败：有原始响应"| F["离线校验与受控纠正"]
  U -->|"找回匹配响应：--finish-review"| V
  U -->|"有台账阻断：--review-recovery"| R["按类别核对证据和授权"]
  R -->|"恢复后重新预检"| U
  V -->|"需独立判断的整改、同 ID、沿用有效授权：--previous"| D
  V -->|"当前绑定通过"| C["结束当前轮次并复用回执"]
```

### 授权和累计整改

先核对用户原文。已有授权覆盖对象、复核点、材料范围、接收方及费用条件时，首次送审和后续整改复用同一份 `--task-approval`；缺少覆盖当前动作的授权时，集中一次确认。逐次授权按原范围使用。协议、判据或外发范围发生实质变化时，暂停受影响的动作并请用户裁决。

代理完成预检、材料与 SHA 核验、可机械复算的指标、验证留证和回执登记。合同允许本地销项时，附机器证据关闭该项；仍需独立判断时，凭实质整改或新证据，沿同一 `review_id` 和复核点增量送审。当前绑定通过即结束该轮复核。重复失败按入口 §6 的 T5 处理。

`rules_sha256` 标识正式复核合同，由三点必查项、响应合同、裁决指令和执行语义计算。发行构建清单另行记录文件摘要。升级后先按原始绑定解释历史回执，再按本次动作校验材料、合同与授权。只有真实改变复核语义时，才按已回放的动作更新兼容登记。

等待期间请求方保持静默：不重复催问、不重复送审、不空转输出；可推进不依赖该门的已授权工作，但不得把未复核结果写成已通过。旧双会话固定分工退役，主模型可按收益使用授权内子任务；下列三个复核点仍须完成，不由一般委派替代。

### 一条命令推进一个复核点

`review_point.py` 把一个复核点的预检、送审、格式纠正、已存响应收尾、整改骨架和补发串成同一条命令。宿主 AI 按返回的 `work_order` 整改后，用同一命令重跑，直到通过或遇到下面四个停点。脚本不改科研原件，也不自行重发。

```bash
python "$RS_SKILL_ROOT/scripts/review_point.py" --reviews-dir "<权威 01-资料/reviews>" \
  --point <1|2|3> --review-id "<对象 ID>" --pack "<包>" --inputs "<输入清单>" \
  --task-approval "<任务批准绑定.json>" [--previous "<上一回执>"] [--preregistration "<预注册原件>"]
```

stdout 是一行 JSON。exit `0` 表示通过、已收尾或骨架已生成；`3` 表示待整改（看 `work_order` 与 `draft`）或连续未过停点；`2` 表示未完成或停点（看 `decision_point`）。`decision_point` 只取四个值，宿主用原生提问卡问用户，选项照抄 `decision_choices`：

| 停点 | 触发 | 用户决定后 |
|---|---|---|
| `scientific_scope_change` | 主会话对照预注册确认科学口径变化，并传入 `--scientific-scope-changed` | 用户裁决保留原口径或批准新口径并重新预注册 |
| `repeated_failure` | [T5](../SKILL.md#6-复核触发条件) | 继续整改、换设计或停止 |
| `fault_confirmation` | 技术性失败：截断、空响应、传输中断、429、408/409/499、5xx、送达未知 | 用户确认故障已解除后，宿主填确认记录并重发一次；不设次数上限，每次都问 |
| `missing_controlled_original` | 清单绑定的受控原件找不到或读不出 | 找回原件后重跑，或由用户确认该材料本就不在范围内 |

预注册只有字节变化时先返回 `preregistration_drift`，主会话比较实际科学含义，口径未变可更新清单后继续。其他预检失败（普通材料漂移、包格式）由宿主修好后重跑。已有授权覆盖的动作直接继续，授权缺口按本节开头集中裁决。数字或措辞更正按实际影响补验，当前材料仍须匹配回执绑定。

**故障解除确认记录。** `fault_confirmation` 停点会在 reviews 目录写一份未填的确认模板，路径见 `confirmation_template`：

```json
{"schema": "research-session/fault-confirmation/v1", "decision": "", "review_id": "<对象 ID>",
 "point": 1, "confirmed_at": "", "lock_entry_id": "<当前失败请求的发送锁>"}
```

模板缺少发送锁时先核查台账，补齐当前失败请求的锁身份。只有用户在提问卡上选了“已解除”，宿主才可把 `decision` 填为 `fault_cleared`、`confirmed_at` 填为带时区的当前时间，再用原参数加 `--resend-confirmed --confirmation <该文件>` 重跑。脚本据此写出只绑定这一次失败请求的补充授权，生成补发核查记录，走[确需补做一次](#发送中断后的查验与恢复)的同一条台账路径，把原包原字节复制为 `<原名>.resend-<摘要>.md` 后送一次。确认记录与补充授权一一对应，用过即不能再授权下一次。补发再失败时，脚本写新的模板并停在 `fault_confirmation`，继续使用“已解除，重发 / 还没解除”两项。之后对补发包重复同一流程，台账逐次登记 `replaces_unknown_intent`。

格式纠正返回 `corrected_previous` 后，宿主将原失败回执、纠正侧件及其请求、原始返回、共享认领证据纳入新清单，用 `--previous <原失败回执> --corrected-previous <侧件>` 接续。整改完成后生成新的增量包、清单与验证记录，更新参数重跑。重复读取同一待整改回执会保留已填写草稿。

本地已存响应且输入未变时，脚本直接零 HTTP 收尾，不问用户。确认记录和补充授权文件留在 reviews 目录，作为材料链的一部分保留。

### 将复核工单追加到项目待办

宿主确认当前整改所用的回执和预期 SHA-256 后，指定项目的既有待办文件。命令只读该回执及其绑定证据，按 finding ID、改法和验收内容去重。空工单不写入。输出 `appended` 为本次新写入的条数，exit `0` 表示离线处理完成，exit `2` 表示核对或写入失败。按[任务计划](autonomous-start.md)记录本地验收与正式销项。

```bash
python "$RS_SKILL_ROOT/scripts/review_point.py" --reviews-dir "<权威 reviews 目录>" \
  --point <1|2|3> --review-id "<对象 ID>" --previous "<回执>" \
  --expected-receipt-sha256 "<完整 SHA-256>" --write-tasks "<项目 tasks.md 或 checklist.md>"
```

### 正式送审流程

按 [SKILL.md §6](../SKILL.md#6-复核触发条件) 选点，从 [送审包合同](codex-review-pack.md) 取逐项检查模板、JSON 合同和增量包模板。点 3 的 `fragile` 处置依据见 [双门核查](paper-audit.md)。

1. **固定审查对象与关闭条件**。协议是否自洽、实现是否符合协议、运行是否就绪分栏说明。实现主张须审前固定适用输入域、可信边界、正/负/边界验收用例与测试入口（模板 `acceptance_cases.json`）。科学和来源主张固定所需原件、字段与核对方式。主会话先完成本地可机械核验的检查，再制作当前复核点的[最小证据包与输入清单](review-evidence.md#正式送审材料)。复核包从项目权威 `01-资料/reviews` 送审。发送前在台账锁内重核历史并登记发送意图。同一项目、`review_id`、复核点只允许一个进程发送。历史项目用 `--ledger-backfill <项目根>` 回填登记并保留历史原件。
2. **先本地预检，再首次送审**：按[单命令入口](#一条命令推进一个复核点)增加 `--dry-run` 可单独查看预检结果。直接调用 `audit_dispatch.py` 时使用下方命令。调用前按[入口与只读核对](plugin-invocation.md#independent-review-entry-and-read-only-continuity-check)设置 `RS_SKILL_ROOT`，使用当前加载的技能脚本。当前动作依赖既有回执且插件或绑定已变化时，从 README 定位回执、原件和输入清单，用 `review_preflight.py` 核脚本路径、规则摘要和兼容性。`audit_dispatch.py --show-contract --point <1|2|3>` 输出生产和消费共用的字段与模板，`--validate-report <原报告或回执> --point ...` 离线解析已收到的意见。原文或源码片段用 `review_evidence.py --source` 生成，测试摘要绑定机器可读 `verification.json`。绑定、保真度和报告合同的检查细则见 [review-evidence.md](review-evidence.md)。

   ```bash
   python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" \
     --pack "<包绝对路径>" --point <1|2|3> --inputs "<输入清单绝对路径>" --dry-run
   ```

   脚本只使用显式配置的 Responses 通道：`--provider-config <JSON>` 或 `--responses-url <.../responses>` 与 `--model <模型>`，也可用 `RESEARCH_SESSION_*` 环境变量；两者缺一即 `provider_not_configured`，不取锁、不发请求。JSON 白名单 `url/model/provider/api_key_env`；凭据只从 `api_key_env` 命名的环境变量读取，不写入配置/绑定/回执/日志。仅限核实端点，不自动切换通道；每次发送最多一次 HTTP 请求。请求名与响应模型字段不证明最终供应商或实际推理强度。意见**追加到包尾**并生成同名 `.review.json` 回执，不改正文或科研原件。三点均须显式给模型，固定 `reasoning.effort=xhigh`；包尾记录请求值，不代表已核验上游实际强度；上游拒绝该设置时复核未完成，不自动降档。**读 `review_completed` 与 `gate_passed`，不能只看送审是否返回。** `decision` 只用通过/待整改/不通过/未完成：exit `0` = 当前绑定版本通过，`3` = 待整改/不通过，`2` = 通道、材料、绑定或裁决合同未完成。未完成保留具体错误/缺证，不得视为通过，也不以重新送审替代诊断。格式不合格先用保存原文离线定位/无损归一；不得把 `report=null` 当复核基线再送整包。格式失败、截断与首审 `repair.patch` 的受控恢复见[受控格式纠正](#首审报告的受控格式纠正)，不计实质轮次，后续发送须核实授权。输出默认上限 32768，可用 `--max-output-tokens` 调整；截断属未完成，不是科学否决，失败尝试另留诊断；默认不重发，显式 `--retry-truncated-tokens <更高cap>` 才可重试一次，仍用原模型/`xhigh`，不降档。
3. **修复优先，不只转述**：实现阻断同次返回 `repair`：源码足够时给可应用 patch、目标 SHA 与失败用例；否则明确缺哪段上下文、哪项用户取舍或为何不能安全修改。纯证据/科学矛盾不强造补丁。当前脚本只收发文本，不赋予模型文件写权限。主会话核对目标版本、实际 diff、授权与范围后，直接把可接受补丁应用到权威实现/测试并验证；有证据地否定则说明依据。整改记录含问题 ID、接受/质疑、实际改动、命令/结果/产物；改了什么与是否独立通过分开。审查不通过只暂停依赖硬门的步骤，不阻止已授权普通修复；已暂停或只准优化技能时不得借此恢复项目修改。科学协议、阈值、seed、数据、目标、预算、权限、共享配置与冻结证据不在补丁权限内。复核方写补丁不等于已落盘，也不能自称独立验收通过；须由主会话实际回归。
4. **分级处理**：`blocking` 必须定位当前阶段的真实缺陷与验收条件；`advice` 不阻断；`execution_gate` 留到所属执行硬门，不能把当前硬门降为建议，也不能因未获 GPU/训练授权否决只审设计的材料。正式复核中，只要存在已证实的 blocking 缺陷，就判不通过或待整改，不得因同时还有其他缺证而改成未完成；未完成仅用于无已证实阻断且必要材料不足。缺证类阻断用 `domain=evidence`，实现/科学/文字缺陷分别用 `domain=implementation/scientific/wording`。实现阻断须给在声明输入域/真实调用链上可达的反例与可检验断言；仅有“可能还有漏洞”无具体证据时列建议。论文缺证、泄漏或协议矛盾可以原件核对证明，不因写不成 pytest 降级；静态推演不能冒称已运行。计数/比例断言附可复算定位。销项和时间线用 `verification_status` 明确本地/外部核实、未核实、未采集；状态不是通过开关。非必要历史过程缺失时收窄主张；科学硬门不因此降级。
5. **复查阻断项**：主会话修改并本地验证后制作**增量包**：上一轮回执、逐项整改/未解决说明、实际 diff、验证结果及必要原始片段；沿用 `review_id`，更新输入 SHA，调用加 `--previous "<上一轮 .review.json>"`。第二轮只查旧问题、变化与受影响依赖；新增阻断需具体新证据，不能无依据扩张。规则摘要不同时，仅已核实的兼容版本可接续；预检与新回执记录版本迁移，不改旧回执或继承放行。原验收条件已由绑定证据满足就关闭；发现新反例须写清违反哪项原主张，追加独立用例或修正验收，不以换措辞无限延长。历史已关闭 ID 另作注记；未知 ID 不能替代当前 ID。有证据质疑计数/事实时，在第二轮 `disputes` 给 ID、绑定产物及复算命令/JSON pointer；复核方同轮逐项回应。校验器不执行包中命令；纠正一个计数不自动消除同项其他缺证，不为争议自动加轮。
6. **复用或停止**：同对象、复核点、原件及依赖、包正文和合同匹配时复用原回执。扫描报告 `complete=false` 或 `review_complete=false` 时，保留原件并补齐历史覆盖。回执登记只记录独立审查意见，科研执行和定稿依各自授权与项目硬门。

首次正式运行会登记项目身份使用的台账路径。同一用户账户下的不同会话、项目副本和格式纠正共用该登记。已有自定义台账的项目须继续指向原台账，变更目录前先核对历史和权威路径。

回填前用 `python audit_dispatch.py --ledger-backfill <项目根> --ledger-dir <目标台账目录> --dry-run` 查看逐项目 `would_append`、记录种类和覆盖状态。预览不建台账、不取写锁、不改权威路径；它是当前只读快照，不是覆盖完整或可发送的批准。实际追加另获授权，去掉 `--dry-run`，再核对 `appended` 和覆盖状态；历史原件不改写，两种方式均不发送。

发送异常时，代理查看 `review_preflight.py` 的 `send_state`。若 `local_closeout_available` 与 `current_inputs_match` 均为真，等原进程退出，用原参数加 `--finish-review`，零 HTTP 登记已保存响应。其余状态先按下文查验本地原件。补发需要覆盖重复送达与费用的明确授权及证据和一次性预留。授权不足时集中请用户裁决一次。

### 统一复核恢复入口（仅台账维护）

用阻断结果中的台账 `entry_id` 做诊断。继续使用项目原有台账，使用自定义台账时同时传 `--ledger-dir`。诊断读取已登记记录，返回 `recovery_options` 和对应的核查重点。当前是否仍受阻，以复核预检结果为准。

```bash
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" --review-recovery "<entry_id>"
```

在诊断列出的路径中选定 `--recovery-type`。`send-lock` 处理可核查的发送锁，`fixture` 处理夹具误登记，`deadlock` 处理历史残留。以下以 `fixture` 为例，其他两类使用相同参数、各自的证据格式。

```bash
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" --review-recovery "<entry_id>" \
  --recovery-type fixture --recovery-action template
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" --review-recovery "<entry_id>" \
  --recovery-type fixture --recovery-action apply --dry-run \
  --recovery-evidence "<审核记录绝对路径>" --recovery-sha256 "<已核 SHA256>"
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" --review-recovery "<entry_id>" \
  --recovery-type fixture --recovery-action apply --confirm-recovery-review \
  --recovery-evidence "<相同记录>" --recovery-sha256 "<相同 SHA256>"
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" --review-recovery "<entry_id>" \
  --recovery-type fixture --recovery-action revoke --ledger-note "<撤销依据>"
```

撤销 `send-lock` 时传 `recovery_id`。`intent` 仅支持 `apply`，须提供 `--ledger-note`，可用 `--ledger-receipt` 绑定已登记的历史回执。发送结果未知时先按下文查验原请求，已有响应优先走 `--finish-review`。恢复命令仅用于本地维护；原有按类型区分的命令也可继续使用，但不要混用新旧旗标或附带送审参数。

对登记过的回执做 `deadlock` 解除时，审核类别必须为 `receipt_recovered`，并在 `evidence` 列出找回的回执原件（可位于新路径）。其实际文件 SHA256 必须等于旧台账登记值；只有审核记录、说明或其他附件不够。汇总时仍重验这些证据。解除后回执继续计入复核历史，同一对象仍须按原回执和续接规则处理。

### 已核实的测试夹具误登记（仅台账维护）

仅处理已独立核查的具体非权威回执：无正式 schema/pack/intent_id/模型/包摘要绑定。目录名、缺字段、同名源码、哈希或非空说明都不能证明来源；权威 `reviews` 及其子目录中的回执永不允许按夹具排除。

维护者先从台账原条目生成未裁决草稿；独立审核者核对测试源码、输入、完整生成字节与运行记录，在审核原件中逐条给结论、依据、未核实项和限制，并由宿主证据核职责分离。不能自填两个名字冒称独立审核。主会话绑定审核原件 `review_record{path,sha256}` 与全部 `evidence[{path,sha256}]`；路径绝对，审核原件/证据/夹具及其父路径不得为重解析点或符号链接，末端不得有硬链接。

原生消费夹具另加 `native_provenance{path,sha256}`（schema `research-session/native-fixture-provenance/v1`）：`producer` 绑定留存生成源码，`verification` 绑定 `research-session/verification/v1` 成功记录及日志；`rows` 每条含精确 `entry_id`、原台账 `target`、`artifacts[{original,preserved}]`（含回执与其包），前后 SHA 一致。项目内存在匹配 intent/guard/对象/点/包摘要的发送记录时拒绝；任一证据失效恢复阻断。请求、费用、未知发送、轮次与旧条目不删除或重置。

```bash
python "<已安装技能>/scripts/audit_dispatch.py" --fixture-template "<原 entry_id>"
python "<已安装技能>/scripts/audit_dispatch.py" --resolve-fixture "<原 entry_id>" \
  --fixture-attestation "<审核记录绝对路径>" --fixture-sha256 "<已核 SHA256>" --dry-run
python "<已安装技能>/scripts/audit_dispatch.py" --resolve-fixture "<原 entry_id>" \
  --fixture-attestation "<相同记录>" --fixture-sha256 "<相同 SHA256>" --confirm-independent-review
python "<已安装技能>/scripts/audit_dispatch.py" --revoke-fixture "<原 entry_id>" --ledger-note "<撤销依据>"
```

模板 `decision=null`，不是判断或授权。先预检，再由操作者确认已核实独立原件；确认参数只留痕，不认证身份。纠错/撤销与送审互斥，不发送、不改旧回执/判词/次数/授权；台账只追加。扫描前至请求发出期间停止项目相关外部写入；发送进程崩溃不自动清除意图或锁；未知发送按下一节核查。

### 发送中断后的查验与恢复

对同一请求做一次有界查验。用原包和请求编号核对台账、已登记副本、已保存的响应、待发布回执，以及当前可访问的受管服务记录。找到响应就优先本地收尾。查不到就记录查过哪里、结果、时间和限制，旧请求记为“终态未知”。先停止该对象的并行写入，再由实际加载入口生成草稿：

```bash
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" --recovery-template "<锁 entry_id>"
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" --recover-send-lock "<相同 entry_id>" \
  --recovery-evidence "<核查记录绝对路径>" --recovery-sha256 "<已核 SHA256>" --dry-run
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" --recover-send-lock "<相同 entry_id>" \
  --recovery-evidence "<相同记录>" --recovery-sha256 "<相同 SHA256>" --confirm-recovery-review
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" --revoke-send-recovery "<recovery_id>" --ledger-note "<撤销依据>"
```

草稿 `decision/outcome` 为空；模板与 dry-run 不改台账、不清锁。应用前须全部满足：

- 所有已登记根可完整读取，无无法解释的复核记录；原进程已退出或 PID 已复用。
- 精确绑定项目、对象、复核点、周期、包摘要、锁实例、intent 与全部尝试；有后续 intent、其他对象锁或绑定变化时重核。
- 确认失败且无有效回执：`decision=recover_failed_send`，`outcome=not_accepted` 或 `terminated_without_valid_review`；结构化 4xx（不含 408/409/499）且有上游 code 可作证据；超时/5xx/截断须取得逐请求 gateway/upstream 终态原件，不能据本地进程死亡推断远端终止。
- 要认定“已终止”，`upstream_confirmations` 逐请求绑定 intent/guard、response_id、终态、核查时间与原件。无法取得终态时只使用下述未知分支。
- `incomplete` 可作为已终止但未完成审查的终态；`completed` 仅限原始返回无可提取审查正文。
  两者的 `record` 须保留原始Responses JSON或SSE，脚本重新核对实际response_id及status。
  `completed` 含正文时先保全并核对原意见/待发布回执，不能作为失败发送丢弃。摘要、自述或本地退出不能替代原始终态。
- 认领前崩溃未发送：仅现代 guard、完整历史无对应 intent/attempt/receipt 时，填 `source_kind=local_pre_request,terminal_state=not_sent`，绑定 guard、运行轨迹与 `implementation[{role,path,sha256}]`（dispatcher/ledger，SHA 与 guard 创建时一致）。缺证据不能据“没有 intent”推断未发送；已有 intent 或尝试不能走此入口。
- 已有有效回执：`decision=reconcile_receipted_send,outcome=receipt_preserved`，重验回执合同、包前后摘要、intent/guard/周期，保留原回执/判词/次数；不能用旧同对象回执关闭新锁，不能把回执损坏归为失败后重发。

**确需补做一次。** 旧请求身份明确、原进程已退出、没有可恢复的本地响应，且有效授权明确覆盖可能的两次送达及费用时，使用同一草稿，填 `decision=reserve_one_replacement`、`outcome=unknown`、`operator/reviewed_at/basis/limitations`，`review_record` 绑定本次查验记录。`duplicate_risk_authority` 引用原任务的 `approval_source` 或本次请求的独立补充授权文件。补充授权文件用 `- 字段: 值` 各写一行 `intent_entry_id`、`guard_id`、`pack_sha256` 和 `approved_at`，在草稿的 `supplemental_authorization` 对象填相同值。批准时间含时区，最早为最后一次已登记尝试，最晚为实际核查时间，核查时间不得在未来。`authorization_excerpt` 引用独立成段的完整授权原文，核实后填 `duplicate_cost_and_delivery_covered=true`。宿主同时核对原批准与补充授权的批准人、授权语义、范围和原批准中的限制。脚本检查原任务的结构化禁令与请求上限，并在台账认领补发时再次校验绑定原件。补充授权只覆盖这一次的重复送达与计费。

本地恢复返回 `replacement_of`。将原包原字节复制到权威目录的新普通文件，以原送审参数加 `--replace-unknown <replacement_of>` 送一次。原材料、规则、路由、授权须匹配，输出上限不得提高。旧请求继续计入用量，补做记录另有编号；补做仍未知时结束。没有原发送绑定或授权时只记未知，不要求反复查询，也不影响同任务内独立工作。

认定“已终止”或核销已有回执时，由独立审核者核对原件，在 `review_record{path,sha256}` 留结论和限制；操作者填 operator/reviewer/reviewed_at/basis/limitations。证据原件及父路径不得为重解析点，末端不得有硬链接。

应用先追加 `send_lock_prepared`、归档精确锁与包快照，再解除并追加 `send_lock_recovered`；历史 intent/attempt/receipt/判词不改。恢复中断后沿用相同证据重入并重核历史；不因物理锁消失认定完成。撤销只追加记录，不重建物理锁；证据失效则重新阻断。恢复后续动作仍按原授权、其中明确的资源条件和累计历史处理。

读取异常/整体截止时间触发时，attempt保留已经收到的response_id、status、接收字节数和异常类型；
它们用于定位请求，不证明远端终止。明确completed但无文本也保存失败attempt。客户端不能消除上游断流，
也不自动查询未声明的网关接口。只有认定远端终止时才需要相应终态原件。
显式兼容的chat-completions文本返回只有 `finish_reason=stop` 才可进入裁决解析；
只支持一个choice。JSON和SSE均拒绝多choice，不能以第一个choice为空证明没有审查正文。
`length/content_filter/tool_calls`、缺完成状态和缺终态不能放行。
读取异常的body partial计入已收正文；原生chunked read1抛出的协议CRLF partial不计入正文。

### 首审报告的受控格式纠正

已保存且绑定包尾的首审报告若有覆盖状态或问题关联矛盾，先离线核验和无损归一。确需新请求时，核对现有授权是否明确覆盖格式纠正外发及费用，并使用[格式纠正命令](codex-review-pack.md#受控格式纠正旁证)。仅适用原路径的正式 round0/report=null/review_counted=false 合同失败，使用原模型、provider、凭据路由及 `xhigh`。共享台账按原发送身份原子认领一次 HTTP；状态未知、失败或纠正不合格即停止。

纠正只允许修改 coverage 的 status/finding_ids 和对 locator 数组做无损归一。收到有效终态先保存原返回，再解析。旁证 `gate_passed/review_completed/review_counted` 均为 false。后续用 `--corrected-previous` 重核原件、请求、共享认领、原始返回与旁证，绑定全部摘要作为内存中的 effective round1 非通过基线。后续整改按有效授权、证据和累计历史处理。

### 任务内连续整改

按[授权和累计整改](#授权和累计整改)核对实际进展及任务授权，绑定同一 `review_id` 和复核点的上一回执。

处理 [T4](../SKILL.md#6-复核触发条件) 时，使用 `--version-review --previous`，绑定新旧材料、差异及新验证。首次任务授权明确含版本复查时沿用该授权，否则按[通用接口](continuity-version-review.md)核实范围并取得授权。协议目标变化时确定新对象。

```bash
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" \
  --pack "<增量包>" --point 1 --inputs "<当前原件清单>" \
  --previous "<上一有效回执>" --task-approval "<任务批准绑定.json>" --timeout 1200
```

使用任务批准首次送审时省略 `--previous`，先用 `--dry-run` 预检。批准记录、批准来源、全部进展验证与日志须纳入当前 `files`。任务记录使用 `research-session/review-task/v1`：

```json
{
  "schema": "research-session/review-task/v1",
  "task_id": "approved-task",
  "mode": "autonomous",
  "project_id": "category/project-123",
  "review_ids": ["stable-object-id"],
  "points": [1, 2],
  "recipient": {"url": "https://review.example.org/v1/responses", "provider": "responses", "api_key_env": null},
  "approval_source": {"path": "<absolute user decision record>", "sha256": "<full SHA256>"},
  "started_at": "<absolute timestamp with timezone>",
  "revoked": false
}
```

追加批准时另存新记录，用 `continuation.previous` 绑定紧邻的上一个批准（绝对路径和 SHA-256），把整条链及各自的用户决定纳入 `files`。沿已认领的批准链接续。旧批准已绑定接收方时，后续记录也要填写 `recipient`。

增量清单还须含 `remediation_progress:[{finding_id,path,verification}]`，记录上一回执当前 blocking ID 或标明缺证的 `checklist:<编号>`，以及实际改变的受控原件或新增证据、本轮 `verifications` 中的成功机器记录。验证须在上一回执后实际执行，绑定改动原件、日志与前后 SHA。换包名、改批准或只生成日志不算进展。无新进展时停止该项送审。继续执行已经获准且不依赖该复核的步骤。

宿主核实任务终态后，用 `audit_dispatch.py --register-task-stop <终态记录> --task-approval <最终回执使用的批准>` 登记。用户另行批准恢复时，按[跨任务接续](continuity-version-review.md#resuming-an-explicitly-stopped-task)绑定新任务与原终态。

### 历史入口迁移

旧命令中的 `--new-cycle` 只返回迁移诊断，发送次数为零。保留旧包、回执、判词与原身份。历史接续先核对规则兼容范围、有效授权和实际进展，再按当前流程定位同一对象的最新有效回执。

### 复核全面性与不得无据扩张

**隔离候选首审（显式 `first_review`，不适用于已安装版本）**：

1. 主会话列出材料实际作出的关键主张，逐条编号，给结论位置与对应原件；固定必查项不被该清单替代。
2. 复核方先核完固定项与关键主张，再从结论反查原件的字段、版本、口径与分母；发现错误后横查同根因涉及的正文、表图和摘要，同根因合并一项但列全位置。缺证只冻结对应判断，其余继续查完。
3. 每条核对记录标明依据/缺证并关联问题。阻断项写清位置、实际与预期、影响、最小改法、验收；代码原文够就给最小补丁与用例，文字给替换句；无法确定时点明缺哪份原件、字段或决定。
4. 首审有必要缺证 →「未完成」并列出已证实问题，先定向补证，不自动重送；已有充分证据否决主张 →「不通过」；无阻断才「已通过」。待整改逐项标明可本地验收还是需独立判断，并写明后者具体判断什么。

本地验收候选只限复核点 3 已绑定的 Markdown/文本展示更正；所有阻断均满足、原证据与结论不变时，主会话按首审精确替换逐项整改并离线验证；不得变更数据、口径、协议、科学结论或授权。候选输出 `locally_verified`，不写回回执、不等同正式科研门放行。混合项先做本地更正，第二轮仍逐项交代旧阻断，只审需判断项与受影响依赖。输入与命令见[候选合同](codex-review-pack.md#候选首审合同)。

- 首轮一次性给出当前阶段所有可证实阻断，`location/change/acceptance` 写清“改哪里、改成什么、如何验收”；不得只给方向。
- 风格、措辞、可读性、可选优化或“可能还有漏洞”只能记 `advice`；`blocking` 只留会影响当前阶段有效性、且能用原件、调用链或最小反例证明的缺陷。
- 整改复核只审旧阻断、实际 diff 与受影响依赖。无关新问题列为 `advice`。有新证据表明旧结论失效时，新增阻断须说明违反的原主张。数据泄漏、协议矛盾和缺原始证据按科学硬门处理。
- 同一问题不得换措辞重复阻断，也不得每轮抛一个新阻断无限延长；首轮列全、后续收敛是复核方责任。
