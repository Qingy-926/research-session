---
name: research-run
description: Use to prepare or execute an explicitly authorized run under a frozen research protocol, retain artifacts, and register evidence. Not for deciding the protocol, granting authorization, independent verification, or formal review submission.
version: 1.0.0
---

# 执行与登记

以项目规则、当前授权及工作区 `refs/science.md`、`refs/work.md`（存在时）为准。

1. 先核对 `prereg`、`.lock`、批准来源、动作和预算范围、停止条件、设备与资源实证。用单一可复现入口消费冻结配置。触发审批或预算变化时暂停对应动作。
2. 启动门先核验 prereg lock、`inputs[]` 和 `basis[]` 声明的字节哈希，再确认入口全部实际依赖均已绑定。逐项对比行数、分布与自然键。缺文件、缺绑定、哈希差异或必需结果 `unknown` 均退出。
3. 从实际索引重算角色交集和分池，按项目协议核对样本键、角色和泄漏约束。若协议包含按主体日期分池，逐行比对 subject、record、role、date 并检查每个主体 `early < late`。各阶段留存实际消费证据，区分校准观测和冻结评分参照。读取最终测试前，按协议核实适用的模型选择、阈值与其输入已冻结。
4. 用手算样例检查适用的计数、分母及边界。身份识别协议涉及奇数取样、四格计数与最大分并列时，检查取样边界、并列取最小主体身份及分数列与身份标签同时重排后计数不变。
5. 每次使用新 `runs/<id>/`。留 `config.snapshot.yaml`、`env.json`、`data.json`、`run.log`、`manifest.json`，以及适用的 `metrics.json` 和重算所需的预测。清单记录生效入口、输入、逐项断言、退出码和输出哈希。启动断言失败时保留现场，禁止生成正式指标。监督器核对退出码、输出、输入绑定及独立验收后写完成标记。
6. 按协议保留全部运行与种子。结果状态和来源只回既有科研结果总账。确认性标记须有绑定结果的核验通过记录。登记区间的方法与重抽单位，无法估计时写明原因。用 `[[result:id]]` 和 `[[cite:id]]` 绑定稿件数字与引用。

项目交接用既有 README。相同问题连续两次失败且无新证据时按现行规则停手，记录缺口。缺证仅暂停依赖项。登记前独立核验使用 `research-verify`；正式送审使用 `research-session`。
