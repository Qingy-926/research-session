---
name: research-session
description: Use when continuing a research project, designing or preregistering experiments, auditing reproduction, running experiments, recording results, conducting independent review, writing papers, or preparing formal research reports. Not for course reports; local text polishing does not trigger experiment governance.
---

# 科研任务入口

版本 v7.2.0（2026-11-29）：并入 `research-grill`、`research-run`、`research-verify` 三个入口；沿用 7.1.0 的汇报参考与复核加固。

## §0 职责

- 主会话集成并核验实际证据，不要求固定第二会话或旧双会话定向。普通委派不代替科研独立复核；旧协作快照只读，不登记新行。
- 用户指令、现行项目协议和规则决定权限；技能、审查通过、修复建议不新增实验/预算/数据/发布权限。冲突只暂停依赖步骤，已授权普通修复继续。
- 缺证限制相关执行、登记或断言，仍可做授权内诊断、推导和草稿；不得猜数字、伪造通过，阴性与失败分别登记。
- 共享事实与交接回项目；私有记忆不维护另一套进度，写记忆和修改规则均须当前授权，不运行时自我改写。
- 宿主已有全局规则时以其为准；本技能只写科研特有增量，不重复通用沟通、失败落盘与权限规则。

## §1 选择读取范围

依赖项目状态时，先读README顶部接续卡、当前任务/授权和直接证据；必要时核实际Git/终态、总账末1—3条及现行预注册。只补本次依赖，不通读历史。入口缺失暂停依赖部分，不能用旧会话记忆替代。

插件更新或历史通过后材料变化时，先用只读 `review_preflight.py`，读取 `rules/files/receipt/authorization/consumer/requirements/next_action`。文件漂移不消除旧判词，也不让旧通过覆盖新文件；按具体缺口准备材料。仅解释会影响当前动作、授权或验收的规则冲突，不每次罗列插件与项目全部差异。预检未查台账、服务通道或项目执行门时如实保留未检查。新版回执的消费证据不足时，先完成项目适配并纳入送审材料；插件不猜测项目代码含义。

只润色已给文字时直接读写作参考并修改，不先查Git、建卡或搜训练材料；需要新增事实才补证。课程报告不属于本技能，按普通写作处理，不启动实验治理。

## §2 模式路由

| 本次目标 | 读取与出口 |
|---|---|
| 立项、设计或预注册 | `research-grill`：先写可证伪主张与判据，再走[预注册](references/preregistration.md)与复核点1 |
| 已批准执行与结果登记 | `research-run`：核 prereg/lock/预算后执行，产物与登记按[项目工作](references/project-work.md) |
| 登记前独立核验 | `research-verify`：只读核验协议、产物与数字；正式送审仍走本技能的复核传输 |
| 需要新增文献、追踪近邻/反证或补正文依据 | [检索与正文证据](references/retrieval-evidence.md)：按缺证迭代，记录访问与覆盖范围；已有材料足够的局部问答直接回答 |
| 综合科学主张、比较结论或发现引用不足以支持表述 | [主张与证据](references/claim-evidence.md)：分清事实/解释/推断/假设，核条件与反证，再读整篇结论；不是新增复核门 |
| 接续/执行/收尾/结果登记 | [项目工作](references/project-work.md)相应节；对账通过后在已有授权内推进，状态变化才写README |
| 实验设计与预注册 | [预注册](references/preregistration.md)，完成设计后走复核点1；设计不授权训练 |
| 提出或评估创新点、查新与对照公平性 | `innovation-design` → `innovation-stress-test` → `novelty-and-baseline-review`；把主张落成可证伪实验用 `claim-driven-experiment-design`，之后接[预注册](references/preregistration.md)与复核点1 |
| 精读单篇论文或理解其方法与实验 | `paper-deep-reading`；只问局部时直接回答，不强制整篇报告 |
| 投稿前审查或预演审稿人质疑 | `research-reviewer`；攻击具体 idea 时结合 `innovation-stress-test`，审稿判断不冒充 CLI 复核 |
| 起草或审计论文引言、贡献与边界表述 | `research-introduction`；先有核源、查新与已测证据，缺证显式标注 |
| 判断研究问题与瓶颈、处理目标/路径不确定 | `research-mentor` / `task-perspectives` 按需组合；常规执行不加载 |
| 独立复核或整改 | [独立复核](references/independent-review.md)与其合同/证据参考；先本地预检，已授权修复直接落实 |
| 隔离首审候选验证 | [候选首审合同](references/codex-review-pack.md#候选首审合同)；固定项和关键主张逐项查完，从结论反查原件、同根因横查影响；不替代正式科研门 |
| 自主推进持续整改 | [独立复核](references/independent-review.md)按任务模式分流；绑定既有任务批准、进展和预算继续，不派生新周期 |
| 新复现、论文方法审计或新对照目标 | [论文审计](references/paper-audit.md)与[复现阶梯](references/reproduction-ladder.md)；按阶梯阶段调用对应审计技能：L0 `paper-source-audit`，L1/L2/L3.5 `reproduction-preflight`，L3/L4 `research-code-audit`，L5 `experiment-matrix-audit`，L6 `metric-verdict-audit`，日志治理 `research-log-governance` |
| 需要计划、待办或明确任务边界 | [任务计划](references/autonomous-start.md)：列交付物、必做项、触发条件与验收证据；有现成任务书就沿用 |
| 执行既有已批准的自动链 | [有界自主](references/autonomy-bounds.md)，权限/门/预算与能力已核实才执行，不自动挂后台 |
| 论文润色、内容修订、科研汇报定稿 | [写作](references/manuscript-writing.md)；局部编辑不送整篇复核，正式定稿仍走点3 |
| 进展汇报、导师/组会讲稿、PPT 逐页讲解 | [汇报](references/reporting.md)：选进展/快报/教学/审计/全景模式，省略操作流水，不自动转文件制作 |
| 落笔前核对引用与数字绑定、审稿回复防编造 | `claim_citation_guard.py` 离线守卫：`--sources` 核 `[[cite:ID]]`、`--evidence` 核 `[[result:ID]]`、`--require-search-note` 核无检索降级；exit 0 通过、2 拒绝，只做机械核对 |
| 需要有界组装已选原文摘录 | `evidence_context.py` 复用 sources JSON，保留来源 ID、位置与访问级别；不截断原文、不认证语义支持，详见[检索参考](references/retrieval-evidence.md) |
| 插件CLI确有需要 | [调用参考](references/plugin-invocation.md)，不是开工强制体检 |

只读触发的参考；同时涉及多种产物再组合。模式名称不创造批准门。目标、科学口径或重大取舍未定时按宿主允许的提问渠道裁决，回答后续做。

### 两种推进方式

| 模式 | 入口标记 | 前置 | 无人干预可做什么 | 停止 |
|---|---|---|---|---|
| 开发者受控 | `[Research Session: 开发者受控]` | 无 | 无；每个决定由用户裁决 | 主审 + 一次整改，两轮后交用户 |
| 自主推进 | `[Research Session: 自主推进]` | 有效任务批准（`mode: autonomous`） | 自行补证、整改、验证和增量复核 | 按共同规则 |

**共同规则**。自主推进不设复核轮数上限，新任务不设 HTTP 请求次数额度。按当前有效批准里的时间、费用和资源边界执行。有可验证的实质进展且授权、预算仍有效时，沿同一 `review_id` 累计复核，无需逐轮确认。发送状态不明、科研硬门未过，或同一问题连续两次失败且无新证据时，暂停受阻步骤及其依赖项。其余不受影响且仍在授权和预算内的步骤应继续执行。

仅当前用户请求中的推进标记生效。无有效标记时默认自主推进。计划和待办记录当前任务，不产生时限或实施权限。旧对话中的预算提示仅为历史；旧批准中明确绑定当前动作且仍有效的限制继续执行。

## §6 三个独立复核点

| 点 | 时机与不可省略项 |
|---|---|
| 1 | 批准前/执行前：事前判据、依据、输入哈希门 |
| 2 | 正式判据出数后/登记前：JSON数字、未事后改判、辅助读数 |
| 3 | 对外科研汇报定稿前：数字四要素、措辞边界、fragile处置 |

三个点共用[独立复核流程](references/independent-review.md)。使用明确配置的 Responses provider、指定模型和 `xhigh`。报告复核是否完成、当前材料是否通过，并用平实中文说明对下一步的影响。历史意见按已验证的兼容范围接续，保留原判词及累计用量。回执丢失按该手册做一次有界查验，依据结果和原授权决定下一步。

轮次与预算见 §2 共同条款；模式未过科研门仍不执行依赖步骤，不修改 ID 清零、不追求必过。输出预算 32768，截断与合同失败属未完成，不新增重试额度。命令、结构化修复与恢复边界见完整流程，不凭入口摘要送审。

## §8 缺证与停止

普通意见不阻断，执行门不冒充当前设计阻断，科学硬门不降为建议。按 §2 的范围执行停止。用户暂停或授权失效时，停止相应授权覆盖的动作。具体行为见[有界自主](references/autonomy-bounds.md)与[项目工作](references/project-work.md)§8。交付具体缺口和已做修复。
