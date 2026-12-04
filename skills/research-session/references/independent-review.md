## §6 独立模型异步复核（三个固定点）

> **决策索引（先读这里，细节按需下查）**
> - 送审前：包只能放 `01-资料/reviews`；先 `--dry-run`；脚本只用显式 Responses provider。
> - 读结果：看 `review_completed` 与 `gate_passed`，不只看是否返回；exit 0/3/2。
> - 整改复核沿用同一 `review_id` 和累计历史，核实本次授权与新进展后继续。
> - 科学硬门：数据泄漏、协议矛盾、缺原始证据始终阻断。
> - 格式失败/截断：先离线诊断，不重发未知响应；受控格式纠正见下。
> - 台账异常/未知发送：先人工核对，不自动重发。
> - 候选首审：只在隔离候选，本地验收不等于正式放行。
> - 一切结论是审查意见，不是实证或授权。

复核授权见 [`SKILL.md` §2](../SKILL.md#正式复核与任务授权)。可复用的任务授权通过 `--task-approval` 绑定。已有逐次授权在核实后按原范围使用。原 `--unattended-state` 控制器仅供离线合成夹具使用。

等待期间请求方保持静默：不重复催问、不重复送审、不空转输出；可推进不依赖该门的已授权工作，但不得把未复核结果写成已通过。旧双会话固定分工退役，主模型可按收益使用授权内子任务；下列三个复核点仍须完成，不由一般委派替代。

| 复核点 | 时机 | 必查项 |
|---|---|---|
| 1 批准前 | 预注册草稿完成后、执行前 | 判据出数前写死、门阈值依据、输入哈希门完整 |
| 2 出数后 | 正式判据出数、登记前 | 数字与 JSON 一致、未事后改判、辅助读数齐 |
| 3 汇报前 | 对外汇报文稿定稿前 | 数字四要素齐全、措辞边界遵守、不声称清单、fragile 宣称已按三选一处置（paper-audit.md 双门核查） |

流程（模板、JSON 合同与增量包见 [codex-review-pack.md](codex-review-pack.md)）：

1. **固定审查对象与关闭条件**。协议是否自洽、实现是否符合协议、运行是否就绪分栏说明。实现主张须审前固定适用输入域、可信边界、正/负/边界验收用例与测试入口（模板 `acceptance_cases.json`）。科学和来源主张固定所需原件、字段与核对方式。主会话先完成本地可机械核验的检查，再制作当前复核点的[最小证据包与输入清单](review-evidence.md#正式送审材料)。复核包从项目权威 `01-资料/reviews` 送审。发送前在台账锁内重核历史并登记发送意图。同一项目、`review_id`、复核点只允许一个进程发送。历史项目用 `--ledger-backfill <项目根>` 回填登记并保留历史原件。
2. **先本地预检，再首次送审**：同一命令先加 `--dry-run`，检查绑定、包内保真度与当前合同模板，确认 active ID 与整改表一致。调用前按[入口与只读核对](plugin-invocation.md#independent-review-entry-and-read-only-continuity-check)设置 `RS_SKILL_ROOT`，只用本会话实际加载技能附带的脚本；同名共享副本与插件副本不能混用。新会话先从 README 定位原件/输入清单/历史回执，用 `review_preflight.py` 核脚本路径、规则摘要与精确兼容关系；该检查不发送、不碰台账、不继承旧通过。`--show-contract --point <1|2|3>` 输出生产/消费共用字段与模板；`--validate-report <原报告或回执> --point ...` 仅离线解析已收到意见，可追加 `--previous <基线>`，不访问代理、不产生放行。原文/源码片段只用 `review_evidence.py --source` 从文件生成，带路径/SHA/行范围并逐字节对账；测试摘要绑定机器可读 `verification.json`（命令、起止时间、exit、输入及日志 SHA）。`--lint-pack` 可独立离线检查，正常送审也强制执行同一检查；细则见 [review-evidence.md](review-evidence.md)。

   ```bash
   python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" \
     --pack "<包绝对路径>" --point <1|2|3> --inputs "<输入清单绝对路径>" --dry-run
   ```

   脚本只使用显式配置的 Responses 通道：`--provider-config <JSON>` 或 `--responses-url <.../responses>` 与 `--model <模型>`，也可用 `RESEARCH_SESSION_*` 环境变量；两者缺一即 `provider_not_configured`，不取锁、不发请求。JSON 白名单 `url/model/provider/api_key_env`；凭据只从 `api_key_env` 命名的环境变量读取，不写入配置/绑定/回执/日志。仅限核实端点，不自动切换通道；每次发送最多一次 HTTP 请求。请求名与响应模型字段不证明最终供应商或实际推理强度。意见**追加到包尾**并生成同名 `.review.json` 回执，不改正文或科研原件。三点均须显式给模型，固定 `reasoning.effort=xhigh`；包尾记录请求值，不代表已核验上游实际强度；上游拒绝该设置时复核未完成，不自动降档。**读 `review_completed` 与 `gate_passed`，不能只看送审是否返回。** `decision` 只用通过/待整改/不通过/未完成：exit `0` = 当前绑定版本通过，`3` = 待整改/不通过，`2` = 通道、材料、绑定或裁决合同未完成。未完成保留具体错误/缺证，不得视为通过，也不以重新送审替代诊断。格式不合格先用保存原文离线定位/无损归一；不得把 `report=null` 当复核基线再送整包。格式失败、截断与首审 `repair.patch` 的受控恢复见[受控格式纠正](#首审报告的受控格式纠正)，不计实质轮次，后续发送须核实授权。输出默认上限 32768，可用 `--max-output-tokens` 调整；截断属未完成，不是科学否决，失败尝试另留诊断；默认不重发，显式 `--retry-truncated-tokens <更高cap>` 才可重试一次，仍用原模型/`xhigh`，不降档。
3. **修复优先，不只转述**：实现阻断同次返回 `repair`：源码足够时给可应用 patch、目标 SHA 与失败用例；否则明确缺哪段上下文、哪项用户取舍或为何不能安全修改。纯证据/科学矛盾不强造补丁。当前脚本只收发文本，不赋予模型文件写权限。主会话核对目标版本、实际 diff、授权与范围后，直接把可接受补丁应用到权威实现/测试并验证；有证据地否定则说明依据。整改记录含问题 ID、接受/质疑、实际改动、命令/结果/产物；改了什么与是否独立通过分开。审查不通过只暂停依赖硬门的步骤，不阻止已授权普通修复；已暂停或只准优化技能时不得借此恢复项目修改。科学协议、阈值、seed、数据、目标、预算、权限、共享配置与冻结证据不在补丁权限内。复核方写补丁不等于已落盘，也不能自称独立验收通过；须由主会话实际回归。
4. **分级处理**：`blocking` 必须定位当前阶段的真实缺陷与验收条件；`advice` 不阻断；`execution_gate` 留到所属执行硬门，不能把当前硬门降为建议，也不能因未获 GPU/训练授权否决只审设计的材料。正式复核中，只要存在已证实的 blocking 缺陷，就判不通过或待整改，不得因同时还有其他缺证而改成未完成；未完成仅用于无已证实阻断且必要材料不足。缺证类阻断用 `domain=evidence`，实现/科学/文字缺陷分别用 `domain=implementation/scientific/wording`。实现阻断须给在声明输入域/真实调用链上可达的反例与可检验断言；仅有“可能还有漏洞”无具体证据时列建议。论文缺证、泄漏或协议矛盾可以原件核对证明，不因写不成 pytest 降级；静态推演不能冒称已运行。计数/比例断言附可复算定位。销项和时间线用 `verification_status` 明确本地/外部核实、未核实、未采集；状态不是通过开关。非必要历史过程缺失时收窄主张；科学硬门不因此降级。
5. **复查阻断项**：主会话修改并本地验证后制作**增量包**：上一轮回执、逐项整改/未解决说明、实际 diff、验证结果及必要原始片段；沿用 `review_id`，更新输入 SHA，调用加 `--previous "<上一轮 .review.json>"`。第二轮只查旧问题、变化与受影响依赖；新增阻断需具体新证据，不能无依据扩张。规则摘要不同时，仅已核实的兼容版本可接续；预检与新回执记录版本迁移，不改旧回执或继承放行。原验收条件已由绑定证据满足就关闭；发现新反例须写清违反哪项原主张，追加独立用例或修正验收，不以换措辞无限延长。历史已关闭 ID 另作注记；未知 ID 不能替代当前 ID。有证据质疑计数/事实时，在第二轮 `disputes` 给 ID、绑定产物及复算命令/JSON pointer；复核方同轮逐项回应。校验器不执行包中命令；纠正一个计数不自动消除同项其他缺证，不为争议自动加轮。
6. **核对进展和历史**。有实质进展且本次复核经用户授权时，沿原 `review_id` 累计增量复核。台账异常或发送状态未知时先按下文诊断，暂停新的发送。扫描结果中的 `complete=false` 或 `review_complete=false` 表示历史覆盖不足。保留无法读取的原件，在恢复可读性后完整回填。无法补齐必要证据、缺少新进展或实际验证不支持主张时，如实记录已完成工作和受阻动作。改变任务目标仍须用户决定。
7. **复用绑定，不复用口头结论**：同对象、复核点、原件/依赖、包正文与规则不变时直接复用回执，不再请求模型；任一绑定变化不能继承旧通过。旧包/意见/回执留作沿革，README 仍是唯一当前交接入口。
8. 结论始终是审查意见，不是实证，不新增执行、登记或定稿授权；已获授权时不重复求批；项目硬门与 `autonomy-bounds.md` 边界不变。

首次正式运行会登记项目身份使用的台账路径。同一用户账户下的不同会话、项目副本和格式纠正共用该登记。已有自定义台账的项目须继续指向原台账，变更目录前先核对历史和权威路径。

发送异常后先看 `review_preflight.py` 的 `send_state`。若 `local_closeout_available` 与 `current_inputs_match` 均为真，原发送进程退出后，用原发送参数追加 `--finish-review`，从已保存的响应完成回执发布与台账登记。新响应保留同次发送的回执草稿。原件匹配且当次发送获授权时，即使授权已到期或待发布回执尚未落盘，也可完成本地登记。`closeout_complete=true` 表示本地登记完成，当前绑定仍需单独核对。其余未知状态按下文核查。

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

**确需补做一次。** 旧请求身份明确、原进程已退出、没有可恢复的本地响应，且有效原授权明确覆盖可能的两次送达及费用时，使用同一草稿，填 `decision=reserve_one_replacement`、`outcome=unknown`、`operator/reviewed_at/basis/limitations`，`review_record` 绑定本次查验记录。`duplicate_risk_authority` 引用原任务的 `approval_source`，`authorization_excerpt` 引用其中明确授权的完整原文段落，核实后填 `duplicate_cost_and_delivery_covered=true`。可读中文或英文原文，无需改写旧批准。宿主对照原文核实授权语义。脚本检查原文绑定、送达与费用用语，以及原批准明确规定的请求上限。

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

已保存且绑定包尾的首审报告若有覆盖状态/问题关联矛盾，不能由请求方改判或重送整包。取得明确的格式维护授权并核对既有请求上限后，使用[格式纠正命令](codex-review-pack.md#受控格式纠正旁证)。只适用原路径的正式 round0/report=null/review_counted=false 合同失败；精确兼容规则、原模型/provider/credential route 与 `xhigh` 不变。单 HTTP；原发送身份在共享台账目录原子认领；原件副本、并发或移走本地 marker 均不能增加请求。未知/失败/不合格纠正保持停止，无自动重试。

纠正只允许修改 coverage 的 status/finding_ids 和对 locator 数组做无损归一。收到有效终态先保存原返回，再解析。旁证 `gate_passed/review_completed/review_counted` 均为 false。后续用 `--corrected-previous` 重核原件、请求、共享认领、原始返回与旁证，绑定全部摘要作为内存中的 effective round1 非通过基线。后续整改按有效授权、证据和累计历史处理。

### 任务内连续整改

正式认领会核对已登记的任务批准继承链。续批开始后，旧批准和同一旧批准派生的其他续批会被拒绝。通过后证据变化走新版复核。格式纠正同样先登记一笔请求并计入累计用量，未完成的纠正先核对原有证据。

**通过后受审材料变化走新版复核。** 同一对象、复核点通过后，受审内容变化时使用 `--version-review --previous`，提供完整的新旧映射、可核差异、晚于旧回执的新验证和版本复核授权。新版从第 1 轮开始，使用 v2 回执和锁内 revision，保留任务边界及累计用量。既有任务可用追加授权。新任务可在初始批准中显式启用。缺少原件、授权或消费支持时先补齐对应条件。协议目标变化须单独确定新对象。详见[通用接口](../../../docs/continuity-version-review.md)。

宿主先对照用户原文，核实当前对象、动作、递交正文与引用材料、实际接收方及批准明写的资源条件。AI 从现有任务书和对话整理绑定，用户已明确批准的范围可直接使用。接收方或外发范围实质变化时，先确认实际变更。上一回执包含 Responses 地址时，程序在预检和认领时比较地址、provider 与凭据环境变量名。旧回执缺接收方字段时由宿主核对历史请求与原授权。材料清单核验文件身份与字节，授权原文与自由文本里的材料范围仍由宿主判断。经同等核验且仍有效的旧无人值守批准可走兼容路径。沿用 `review_id`、复核点和完整旧判词，逐次累计轮次。历史回执按已验证的精确兼容范围接续。原授权对后续调用、时间或费用的限制继续生效。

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
  "approval_source": {"path": "<absolute user decision record>", "sha256": "<full SHA256>"},
  "started_at": "<absolute timestamp with timezone>",
  "revoked": false
}
```

`mode` 也可为 `unattended`，但仅用于既有、经宿主核验且仍有效的旧批准兼容路径；新任务只用 `autonomous`。首审、整改和新版复核的新授权均无需期限、收尾预留或请求配额。每次发送及失败尝试仍逐次登记。旧批准明写的截止时间、收尾预留和 `max_requests` / `reserved_requests` 对其授权的新外发仍有效。旧请求额度从最初的 `started_at` 累计，续批沿用。单次传输的 `--timeout` 只用于处理网络故障。发送状态未知时暂停受影响的送审及依赖步骤。

用户再次明确批准时，用新文件保存续批并增加 `continuation: {"previous":{"path":"<上一批准绝对路径>","sha256":"<完整 SHA256>"}}`。旧批准到期后，核实新的用户决定即可用该链接继续原复核。用户明确批准接收方时，可用 `recipient: {"url":"<Responses 地址>","provider":"<provider 名>","api_key_env":null}` 固定接收方，有凭据时将 `null` 换为环境变量名。之后续批继续保留该字段。所有链接批准与各自的独立用户来源均须纳入当前 `files`。

**历史回执永久留存，并持续证明当时对所绑定材料作出的判词。** 读取历史判词及核对回执绑定时无需时间窗口。新回执记录 `sent_at` 用于核对发送事实。本地登记已保存的旧响应时，仍按实际发送的时间核对旧批准条款，缺 `sent_at` 的旧记录兼容读取 `created_at`。每次新外发都检查当前授权及其中明写的限制。已通过的关键材料变化时，按版本规则复核。

增量清单还须含 `remediation_progress:[{finding_id,path,verification}]`，记录上一回执当前 blocking ID 或标明缺证的 `checklist:<编号>`，以及实际改变的受控原件或新增证据、本轮 `verifications` 中的成功机器记录。验证须在上一回执后实际执行，绑定改动原件、日志与前后 SHA。换包名、改批准或只生成日志不算进展。无新进展时停止该项送审。继续执行已经获准且不依赖该复核的步骤。

旧任务已经正式结束而用户明确批准新任务时，可在新的初始批准中使用 `resumption`，
绑定旧任务、最终不通过回执、终态原件和终态时间；格式及机械要求见
[跨任务接续](../../../docs/continuity-version-review.md#resuming-an-explicitly-stopped-task)。
它不伪装为同task_id/start的续批，不要求虚构更晚的截止时间。
新外发使用新批准的授权窗口，历史发送仍按当时的批准窗口核对。原对象、周期、版本、
判词、未知发送保护与累计请求继续沿用。终态、用户身份及授权语义由宿主核实，
绑定检查不替代这些判断。项目消费器没有对应支持时，只准备和适配，不发送或执行。

宿主核实终态后，运行 `audit_dispatch.py --register-task-stop <终态记录> --task-approval <最终回执使用的批准>`。登记后，该任务的旧批准与同任务续批均不能认领新请求。恢复须使用明确批准的新任务与 `resumption` 绑定；已发出的请求仍按原响应证据核对。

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
