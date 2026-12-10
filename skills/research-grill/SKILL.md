---
name: research-grill
description: Use for research project initiation, protocol changes, acceptance-criteria decisions, and pre-freeze review. Not for re-running a frozen protocol, independent verification of results, course reports, or pure polishing.
version: 1.0.0
---

# 立项、设计与预注册

以项目规则、当前授权及工作区 `refs/science.md`（存在时）为准。先读项目接续卡、已有协议和能裁决当前问题的原件。

1. 把主问题、可证伪主张、正反预测和结果会改变的决定写入同一份 prereg。说明已见数据与结果、比较边界及不能主张的结论。
2. 展开设计树。按数据与角色、基线与对照、指标与选点、结果验收、预算与停止排列依赖。每轮只处理当前可裁决的独立问题。先查事实，再向用户给出推荐、取舍与代价。
3. 锁定来源、版本、行数、标签与自然键。声明角色的分区、用途、隔离单位、对称的允许交集和禁止消费流。区分直接进入选择的观测与冻结的评分参照。最终测试禁止回流。
4. 冻结种子、重复、对照可比性、指标定义和分母、操作点与并列规则。预先确定报告区间及其置信水平、点2必需证据、缺证与失败分支。区分控制失效、运行无效、有效阴性。
5. 对影响结论的取值登记原件、位置、SHA-256 与理由。为实际入口及其输入建立哈希声明。资源预算须有依据，未批准的额度保持待定。
6. 使用同批 `../research-session/references/preregistration.md` 的六件套模板；项目另有 `templates/prereg.yaml` 与 `prereg_lint.py` 时优先用项目原件。`TODO(user)` 是待裁决。lint 的 `closed` 只表示该项声明满足检查。锁稿前复核必填设计、来源及一致性，特别是 lint 未检查的条款。
7. 设计裁决与必需声明齐全后可交候选稿。进入正式批准或锁定前，按 [research-session §6](../research-session/SKILL.md#6-复核触发条件) 对候选 `prereg` 和全文 SHA-256 走点 1。点 1 通过且用户批准该摘要后，生成同名 `.lock`，保留只读快照。未通过或未获准时保留候选。修订用新版本，保留旧稿与旧 lock，标记已见结果对确认性的影响。

冻结不授权运行；进入 `research-run` 前另核执行授权、预算与停点。任何正式送审还须有覆盖本次材料和接收方的批准。
