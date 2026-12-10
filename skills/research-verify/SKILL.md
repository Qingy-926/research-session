---
name: research-verify
description: Use for independent read-only verification of protocols, run artifacts, and claims before formal number registration or final-draft acceptance. Not for implementation, fixes, re-runs, design, or as a substitute for formal review submission.
version: 1.0.0
---

# 独立核验

按阶段读取候选 `prereg`（点 1），或冻结 `prereg` 与 lock、run 目录、适用的对照 run、原件证据、既有总账、前序 verdict 和拟发布最终稿（点 2/3）。实现者自检只作为待复核证据。正式送审走 [research-session §6](../research-session/SKILL.md#6-复核触发条件)，另核本次材料和接收方授权；本地核验不代替正式回执。

| 检查 | 判据 |
|---|---|
| `protocol-match` | 比对锁及实际生效配置，检查必需动作的授权和输入绑定 |
| `data-integrity` | 实算哈希、行数、分布、自然键和清单日期 |
| `role-overlap` | 按声明逐角色对重算实际索引及允许交集 |
| `selection-contamination` | 查实际参与梯度、选模、阈值与种子选择的角色及日志。访问不可观测记 `unknown` |
| `metric-correct` | 用独立手算例与逐查询预测重算分母、分流、并列裁决和操作点 |
| `numbers-traceable` | 按数字所指产物 SHA、字段、分母复算。核对最终稿中同一处数字与措辞 |
| `claim-boundary` | 人审因果、泛化、适用边界、先验暴露和假设变化 |

基线可比性单列 `baseline-fair`。客观比较数据、资源条件、选模规则，科学公平性仍须人判。

- `pass` 表示已看到并核对满足冻结判据的决定性字段、摘录或重算输出。证据写明来源、SHA-256、位置及观察值。`block` 表示发现违反，或冻结判据明确把缺件定为阻断。给出命令或文件及具体位置。
- 只在批准的读取范围内核证。仅有路径、摘要或间接投影时登记缺失的决定性字段。需要扩大范围时记 `unknown` 和所需授权，等待裁决。
- `unknown` 表示缺证、不可观测或尚未核验，逐项给原因。任何必需项或待销前序阻断为 `unknown` 时，整体最多 `unverified`。有实际阻断则整体 `block`。整体 `pass` 要求全部适用必要项通过。
- `verdict.json` 初始为 `unverified` 且各项 `unknown`。新核验生成新 `review_id`，`supersedes` 指向上一版，被替代记录保持可读。按旧阻断 ID 说明新证据及裁决，缺证保留原阻断。首版 `supersedes` 为 `null`。
- 核验绑定 prereg、run 与最终稿 SHA-256。更改稿件或结果后，为新哈希重新核验并追溯上一版。出稿前核对数字及引文 guard。
- 核验会话只读原件、冻结协议与运行产物，隔离实现者对话。独立结论写入获准的核验位置。单机同账号仅能提供上下文隔离，记录输入来源及隔离限制。
