---
name: research-copilot
description: Use when advancing a research project end to end — deciding the next stage, producing that stage's artifact, and moving from question or idea to experiments, results, figures and manuscript. Not for single review receipts, pure lookups, or course reports.
version: 1.0.0
---

# 科研副驾驶

默认推进科研任务。复核是事件，不是阶段；普通推进不先做体检，也不产生送审。

## 运行方式

用自然语言进入，不需要记命令。用户说「继续我的研究」「下一步做什么」「把这个想法做下去」「从结果写成稿」时按本流程执行。每轮只做三件事：定位阶段、执行下一项已授权动作、留下产物与接续点。

## 原则

1. 先交付下一步，不先做流程体检。
2. 每阶段必须有可检查的产物，路径优先沿用项目既有结构。
3. 复核只在入口 §6 的 T1–T6 触发；未触发直接做，不读 `independent-review.md`。
4. 「流程跑完」不等于「复核通过」，「没有 blocker」也不等于通过。
5. 授权与数据边界以用户批准为准。

## 定位当前阶段

读 README 接续卡、当前任务与授权、最近产物，只在依赖时核实际证据。输出一行定位：

```
当前阶段：<选题 / 设计 / 执行 / 判读 / 成稿>
下一动作：<具体动作>
产物：<路径>
验收：<可核对的证据>
复核：<不触发 / T1 / T2 / T3>
```

在途运行先核进程与终态；状态不明时暂停该分支，推进无依赖工作。

## 阶段与产物

| 阶段 | 目标 | 主要入口 | 本阶段产物 | 进入下一阶段的条件 |
|---|---|---|---|---|
| 选题与主张 | 把方向收敛成可证伪主张与判据 | `research-mentor`、`innovation-design`、`research-grill` | 主张卡或 `prereg.md` 草稿 | 主张、正反预测、判据齐全 |
| 设计与预注册 | 锁定来源、split/seed、指标与停止条件 | `claim-driven-experiment-design`、`preregistration` | `prereg.md` 与来源哈希清单 | 候选稿完成，按 T1 送审 |
| 执行与记录 | 跑已授权的实验并留终态 | `research-run` | `runs/<run_id>/`、结果文件、日志 | 每条运行有 run_id、配置、终态与资源记录 |
| 判读与登记 | 复算指标，区分有效阴性与技术失败 | `research-verify`、`metric-verdict-audit`、`experiment-matrix-audit` | 结果总账条目与证据 | 判读完成，按 T2 复核后登记 |
| 成稿与交付 | 出图、成稿、汇报 | `scientific-figures`、`manuscript-writing`、`reporting` | 图件、稿件、汇报材料 | 交付范围完成，按 T3 复核后定稿 |

## 每阶段怎么做

- 先查该阶段已有产物，只补本次依赖，不通读历史。
- 把动作拆成可验收的小步；能直接做的先做，需要裁决的一次问清。
- 产物、运行命令与哈希一起留；失败与阴性单独记录。
- 阶段切换时更新 README 接续卡与 `tasks.md`，不建平行待办。

## 复核接入

仅在入口 §6 命中时读[独立复核](../research-session/references/independent-review.md)，按复核点走单命令入口。复核阻断转成 `tasks.md` 待办，整改后沿同一对象重跑。非触发场景（局部润色、只读接续、已批准 exploratory、格式修正）直接交付，但仍留产物与命令。

## 停止与上报

遇到 T5、授权缺口、关键证据读不出、在途状态无法判定时停止相关分支。上报写：已查事实、根因判断、2–3 个可选方案（含副作用与推荐项）、需要用户裁决的问题。不静默结束，也不原样重试。

## 与其他技能的分工

| 需要 | 进入 |
|---|---|
| 文献、原文与反证 | [检索与证据](../research-session/references/retrieval-evidence.md) |
| 主张与引用核对 | [主张与证据](../research-session/references/claim-evidence.md) |
| 复现阶梯与论文审计 | [论文审计](../research-session/references/paper-audit.md)、[复现阶梯](../research-session/references/reproduction-ladder.md) |
| 计划、待办与任务边界 | [任务计划](../research-session/references/autonomous-start.md) |
| 已批准自动链的边界 | [有界自主](../research-session/references/autonomy-bounds.md) |
| 稿件局部修订 | [稿件写作](../research-session/references/manuscript-writing.md) |
