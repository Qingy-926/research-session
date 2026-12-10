---
name: research-session
description: Use when starting or resuming a research project, reading papers, designing or running experiments, interpreting results, reproducing findings, or preparing research figures and manuscripts.
---

# 科研任务入口

版本 v7.13.0（2026-12-10）。

## 默认推进

| 交付范围 | 首次读取 |
|---|---|
| 给定段落的局部润色 | [局部编辑](references/manuscript-writing.md#define-this-delivery)。直接修订并对照原文。 |
| 已有材料制图 | [科研图制作](references/scientific-figures.md)及图件直接来源。 |
| 单项科研工作 | 选 §2 对应入口。 |
| 启动、接续或跨阶段交付 | 按[科研推进](references/research-progression.md)定位阶段，继续下一项已授权工作。 |
| 正式复核或回执解释 | 按 §6 定位触发条件，再加载[独立复核](references/independent-review.md)。 |

按交付物分流。范围明确时直接做；科学口径或交付物待定时只问会改变做法的取舍。

## §0 职责

- 默认按科研副驾驶推进：先给下一项已授权动作并交付产物，复核只在触发条件满足时介入。
- 科研执行以用户授权为准。正式复核按用户决定绑定对象、材料及获批接收方，在不可逆动作前确认授权仍为 `active`，判词按回执合同登记。
- 主会话集成并核验实际证据，不要求固定第二会话或旧双会话定向。普通委派不代替科研独立复核；旧协作快照只读，不登记新行。
- 按当前明确授权、项目协议和规则执行；技能、审查通过、修复建议不新增权限。冲突只暂停依赖步骤，已授权普通修复继续。
- 缺证限制相关执行、登记或断言，仍可做授权内诊断、推导和草稿；不得猜数字、伪造通过，阴性与失败分别登记。
- 共享事实与交接回项目；私有记忆不维护另一套进度，写记忆和修改规则均须当前授权，不运行时自我改写。
- 宿主已有全局规则时以其为准；本技能只写科研特有增量，不重复通用沟通、失败落盘与权限规则。

## §1 选择读取范围

依赖项目状态时，先读README顶部接续卡、当前任务/授权和直接证据；必要时核实际Git/终态、总账末1—3条及现行预注册。只补本次依赖，不通读历史。入口缺失暂停依赖部分，不能用旧会话记忆替代。

当前动作依赖既有正式回执，且插件或绑定材料已变化时，用只读 `review_preflight.py`，读取 `rules/files/receipt/authorization/consumer/requirements/next_action`。文件漂移不消除旧判词，也不让旧通过覆盖新文件；按具体缺口准备材料。仅报告影响当前动作的冲突及未核验范围。新版回执的消费证据不足时，完成项目适配并纳入送审材料。

课程报告按普通写作处理。给定材料足以完成局部任务时跳过项目状态检查。

## §2 模式路由

| 本次目标 | 读取与出口 |
|---|---|
| 从想法推进到成稿、不确定下一步 | `research-copilot`：按阶段给出下一项已授权动作并交付产物；复核只在 §6 触发时介入 |
| 找选题、批量生成研究想法或查新 | `research-scout`：检索→候选清单→查新排序→实验计划与预注册草稿；停在 T1，不跑实验 |
| 普通动作与接续 | 按[科研推进](references/research-progression.md)直接执行当前已授权动作；按 §6 判断是否转入复核 |
| 立项、设计或预注册 | `research-grill`：写可证伪主张与判据，再走[预注册](references/preregistration.md)；复核时点见 §6 |
| 已批准执行与结果登记 | `research-run`：核 prereg/lock 与执行授权后执行，产物与登记按[项目工作](references/project-work.md) |
| 登记前独立核验 | `research-verify`：只读核验协议、产物与数字；正式送审仍走本技能的复核传输 |
| 需要新增文献、追踪近邻/反证或补正文依据 | [检索与正文证据](references/retrieval-evidence.md)：按缺证迭代，记录访问与覆盖范围；已有材料足够的局部问答直接回答 |
| 综合科学主张、比较结论或发现引用不足以支持表述 | [主张与证据](references/claim-evidence.md)：分清事实/解释/推断/假设，核条件与反证，再读整篇结论；不是新增复核门 |
| 收尾与正式结果登记 | [项目工作](references/project-work.md)相应节；状态变化回既有 README |
| 提出或评估创新点、查新与对照公平性 | `innovation-design` → `innovation-stress-test` → `novelty-and-baseline-review`；把主张落成可证伪实验用 `claim-driven-experiment-design`，之后接[预注册](references/preregistration.md) |
| 精读单篇论文或理解其方法与实验 | `paper-deep-reading`；只问局部时直接回答，不强制整篇报告 |
| 投稿前审查或预演审稿人质疑 | `research-reviewer`；攻击具体 idea 时结合 `innovation-stress-test`，审稿判断不冒充 CLI 复核 |
| 起草或审计论文引言、贡献与边界表述 | `research-introduction`；先有核源、查新与已测证据，缺证显式标注 |
| 判断研究问题与瓶颈、处理目标/路径不确定 | `research-mentor` / `task-perspectives` 按需组合；常规执行不加载 |
| §6 触发正式复核或需要解释回执 | [独立复核](references/independent-review.md)；由状态图定位证据、命令和停点 |
| 隔离首审候选验证 | [候选首审合同](references/codex-review-pack.md#候选首审合同)；固定项和关键主张逐项查完，从结论反查原件、同根因横查影响；不替代正式科研门 |
| 新复现、论文方法审计或新对照目标 | [论文审计](references/paper-audit.md)与[复现阶梯](references/reproduction-ladder.md)；按阶梯阶段调用对应审计技能：L0 `paper-source-audit`，L1/L2/L3.5 `reproduction-preflight`，L3/L4 `research-code-audit`，L5 `experiment-matrix-audit`，L6 `metric-verdict-audit`，日志治理 `research-log-governance` |
| 需要计划、待办或明确任务边界 | [任务计划](references/autonomous-start.md)：列交付物、必做项、触发条件与验收证据；有现成任务书就沿用 |
| 执行既有已批准的自动链 | [有界自主](references/autonomy-bounds.md)，权限、授权与能力已核实才执行，不自动挂后台 |
| 科研绘图 | [科研图制作](references/scientific-figures.md)：先用 `figure.py list` 选样式与模板，再交编辑源、数据与经检查的导出件 |
| 论文润色、完整稿件或正式定稿 | [稿件写作](references/manuscript-writing.md)；局部编辑直接完成，复核时点见 §6 |
| 进展汇报、导师/组会讲稿、PPT 逐页讲解 | [汇报](references/reporting.md)：选进展/快报/教学/审计/全景模式，省略操作流水，不自动转文件制作 |
| 落笔前核对引用与数字绑定、审稿回复防编造 | `claim_citation_guard.py` 离线守卫：`--sources` 核 `[[cite:ID]]`、`--evidence` 核 `[[result:ID]]`、`--require-search-note` 核无检索降级；exit 0 通过、2 拒绝，只做机械核对 |
| 需要有界组装已选原文摘录 | `evidence_context.py` 复用 sources JSON，保留来源 ID、位置与访问级别；不截断原文、不认证语义支持，详见[检索参考](references/retrieval-evidence.md) |
| 插件CLI确有需要 | [调用参考](references/plugin-invocation.md)，不是开工强制体检 |

只读触发的参考；同时涉及多种产物再组合。模式名称不创造批准门。目标、科学口径或重大取舍未定时按宿主允许的提问渠道裁决，回答后续做。

## §6 复核触发条件

| 编号 | 条件 | 处理 |
|---|---|---|
| T1 | 预注册正式批准、锁定或不可逆执行前 | 点 1 核对事前判据、依据和输入哈希门 |
| T2 | 正式判据出数后、登记前 | 点 2 核对原始字段、未事后改判和辅助读数 |
| T3 | 对外科研汇报定稿前 | 点 3 核对数字四要素、措辞边界、不声称清单和 `fragile` 处置（[双门核查](references/paper-audit.md)） |
| T4 | 通过后绑定材料发生变化 | 当前动作需要有效复核时，按当前绑定走新版首审。保留旧判词 |
| T5 | 同一分支连续两次失败且无新证据 | 暂停该分支，请用户选择继续、换设计或停止 |
| T6 | 外发、发布、公共接口变更或需要新授权 | 取得覆盖该动作的授权后再执行 |

局部润色、只读阅读和接续、已批准范围内的 exploratory、候选预注册草稿、草稿图、科学口径相同的格式或措辞修正，直接做本次交付。按实际动作保存产物、命令与哈希。

触发正式复核或需要解释回执时，读[独立复核](references/independent-review.md)，按[任务授权](references/independent-review.md#授权和累计整改)核对本次批准。正式复核使用[单命令入口](references/independent-review.md#一条命令推进一个复核点)，报告当前材料是否通过及下一步。科学硬门未过时暂停依赖步骤。

## §8 缺证与停止

普通意见不阻断，科学硬门不降为建议。收到暂停指令或授权失效时，停止相应动作。按[有界自主](references/autonomy-bounds.md)与[项目工作](references/project-work.md)§8报告缺口、已做修复和恢复条件。
