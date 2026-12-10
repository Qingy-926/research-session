---
name: research-scout
description: Use when choosing a research direction, generating candidate ideas, checking novelty, or turning a direction into an experiment plan. Not for running experiments, single-paper reading, or formal review receipts.
version: 1.0.0
---

# 选题侦察

把方向变成可验证的候选清单。只做检索、生成、查新和计划，不跑实验，也不授予执行权限。

## 输入

先确认三件事：研究方向或问题、可用数据、目标 venue 或交付形式。排序同时参考数据可得性与实验条件。

## 流程

1. **划边界。** 写清问题、已知约束、明确不碰的邻近工作。约束不全时先列假设，标为待确认。
2. **检索。** 用宿主可用的检索工具覆盖近邻工作、反证和综述；记录来源、访问级别与未覆盖范围。检索不到就标 unknown，不补写文献。
3. **生成候选。** 出 8–12 个想法，每个写：一句话主张、最小实验、所需数据、预期信号、失败判据、与最近工作的差异。没有失败判据的降为探索项，不进主清单。
4. **查新与对照。** 用 `novelty-and-baseline-review` 核最近工作与对照公平性；结论只写已核到的范围。
5. **排序与交付。** 按可检验性、成本、差异度排序，取前 2–3 个写成 `EXPERIMENT_PLAN.md` 与预注册草稿，停在 §6 的 T1。排序依据尽量用可核对事实，不用模型偏好。

## 产物

`IDEA_REPORT.md` 的候选表：

| 想法 | 主张 | 最小实验 | 数据 | 预期信号 | 失败判据 | 最近差异 | 查新状态 | 排序 |
|---|---|---|---|---|---|---|---|---|

`EXPERIMENT_PLAN.md` 写清：里程碑、对照、指标与分母、资源记录、停止条件、所需授权。

预注册按[预注册](../research-session/references/preregistration.md)六件套写草稿，`TODO(user)` 留给用户裁决。

## 质量门槛

- 主清单里的每个想法必须有可证伪判据、最小对照和失败条件。
- 查新状态只取 confirmed、unknown、contradicted；unknown 不得写成“新”。
- 排序变化要能指出依据变化，不做事后调序。
- 不把 pilot 结果写成结论；pilot 属于执行，需用户批准后走 `research-run`。

## 边界

不跑实验、不生成训练脚本、不部署、不自动送审。检索覆盖不足或候选全部没有判据时停止，说明缺口和下一步需要什么。

## 与其他技能的分工

| 需要 | 进入 |
|---|---|
| 立项、协议与预注册 | `research-grill` |
| 主张与判据 | `claim-driven-experiment-design` |
| 查新与对照公平性 | `novelty-and-baseline-review` |
| 创新点压力测试 | `innovation-stress-test` |
| 文献精读 | `paper-deep-reading` |
| 执行实验 | `research-run` |
