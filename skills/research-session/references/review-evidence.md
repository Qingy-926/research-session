# 包保真、证据状态与修复交付

主会话确定送审材料是否充分、运行命令是否可信。离线工具核对绑定与证据结构。

## 正式送审材料

确定送审对象和复核点后，选出支持当前主张的原件、直接依赖和必要验证。包正文只纳入本点裁决需要的原文片段、数字与定位。草稿、检索和本地排障可以先进行，正式送审时再固定材料。

```bash
python "$RS_SKILL_ROOT/scripts/review_prepare.py" \
  --draft "<复核包草稿>" --output "<项目权威 reviews 目录中的新包路径>" \
  --review-id "<稳定对象 ID>" --input "<原件>" --input "<直接依赖>" \
  --inputs "<新的 inputs.json>"
```

每个材料用一个 `--input`，以 `--subject` 记录稳定主原件。现成清单中的引用证据一并列入 `files`，路径变动可用 `renames` 标明对应。送审前按[独立复核](independent-review.md)预检。

### 一次准备并校验

已有草稿和 `inputs.json` 时，单包直接运行（相对路径从调用目录解析）：

```bash
python "$RS_SKILL_ROOT/scripts/review_prepare.py" \
  --draft "draft.md" --inputs "inputs.json" --output "pack.md"
```

批量处理时，把要处理的包列成作业文件：

```json
[
  {"draft": "draft.md", "inputs": "inputs.json", "output": "pack.md"}
]
```

```bash
python "$RS_SKILL_ROOT/scripts/review_prepare.py" "jobs.json"
```

作业路径相对作业文件，材料路径相对各自清单。保持草稿和证据稳定；写入中断后用原参数重跑，查看工具的逐项结果。

### 按差异准备下一轮材料

单包调用可加 `--material-plan "<plan.json>"`，使用完整的现成 `--inputs`，在项目权威 reviews 目录输出包及 `<包名>.materials.json`。计划将本轮主张和直接来源显式列出。来源应是可发送的 UTF-8 文本或已按本轮范围选定的证据片段。各路径以输入清单所在目录为基准，须列在该清单中。

```json
{
  "point": 2,
  "target": "project-verdict-registration",
  "claims": [{"id": "M1", "text": "The result uses the declared endpoint.", "sources": ["metrics.json"]}],
  "toolchain": ["analysis-config.json"],
  "authorization": ["task-approval.json"],
  "consumer": ["consumer-check.json"]
}
```

首轮留存 `material_snapshot_sha256`，下一轮传 `--reuse-from <上轮材料快照> --expected-reuse-sha256 <留存摘要>`。把新增或改写的主张与直接来源写入本轮计划。准备与送审使用同一 `--reference` 和材料范围，查看 `submitted_sources` 与 `reused_sources`。

## 原文从文件生成

原文代码块用 `review_evidence.py --source` 或 `render_source()` 生成，源文件列入 `files`。

```bash
python "$RS_SKILL_ROOT/scripts/review_evidence.py" \
  --source "<源码绝对路径>" --lines 10 35 --output "<新的片段md路径>"
```

省略 `--lines` 取全文，用 `--output` 保留编码和行尾。示例围栏前一行写 `<!-- research-example -->`。行内代码及叙述由主会话核对。

```bash
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" \
  --pack "<新包>" --inputs "<清单>" --lint-pack
```

按 `--lint-pack` 的错误修复机械缺陷。历史意见用 `--validate-report` 回放。

## 运行证据

数字化pytest结果必须绑定 `verification.json`，不再只给日志路径或手抄摘要。
在既有授权内运行验证时，用下面的显式命令记录器；lint/送审不会执行记录或包内提供的命令。

```bash
python "$RS_SKILL_ROOT/scripts/review_evidence.py" \
  --verify "<新的verification.json>" --input "<实现文件>" --input "<测试文件>" \
  --cwd "<测试目录>" -- python -m pytest tests -q
```

用多个 `--input` 绑定本次实现、测试及配置。没有当时输入与命令的历史运行标为未核实。

输入清单的 `files` 同时绑定上述输入、verification文件及日志；另加：

```json
{"verifications": ["verification.json"]}
```

`verifications` 路径相对清单。正文按命令和范围分行写 pytest 摘要，由 `--lint-pack` 对照记录；其他工具与自然语言读数附原始字段，由主会话核对。绑定过期时重跑受影响的验证。

## 状态与争议

输入清单可附 `timeline`、`closures`、`disputes`，会进入绑定和提示，不再静默丢弃。
每条时间线/我方销项必须有 `id/evidence/verification_status`；时间线另有 `event/timestamp`：

- `verified_local`：本地已核对，附具体证据；不表示复核方已重新核对。
- `verified_external`：有可绑定的外部核验记录；不表示本地已复现。
- `unverified`：有说法或记录但未核实，不得推定为真。
- `absent`：从未采集/确无记录，时间写null，不虚构历史。

模型的 `closed_findings` 也填此字段。旧格式缺字段只归为unverified，不追改旧回执或销项裁决。
状态本身不决定科学有效性：泄漏、协议矛盾、缺原始证据仍按当前硬门处理；非必要过程记录缺失时明确限制主张，
不把历史没采集变成永远补不齐的任务。例如无法核验盲态就不能称盲注册，不要求补造设计者历史接触时间。

第二轮允许在输入清单给定量异议；只引用上一轮当前blocking ID：

```json
{"disputes": [{"id": "D1", "finding_id": "B02", "claim": "表有142条记录、141个唯一路径，并非140条",
  "reproduction": {"artifact": "<已绑定原件绝对路径>", "command": ["<复算工具>", "<参数>"],
                   "observed": 142, "expected": 142}}]}
```

也可用 `json_pointer`（RFC6901，根为 `""`）替代command；复杂计数还须说明统计口径/分母，pointer只定位数据，不自动证明计数。
复核方的新定量断言在对应finding给 `quantitative_claim`，结构同reproduction；lint只验定位结构，不执行命令。
同轮 `dispute_resolutions` 逐项给 `id/status/evidence/verification_status/reproduction`，状态accepted/rejected/unresolved。
未决不能自动通过，接受计数异议也不自动关闭该finding的其他缺陷，不为异议开第三轮。
缺结构字段是合同未完成，先本地查错；不把格式失败当科学否决，也不能由harness代替模型自动降级真实阻断。

## 修复优先

实现缺陷同次给最小补丁及可达的失败用例。缺上下文时给具体函数、行或字段；需要裁决时写明科学取舍。字段结构以 `audit_dispatch.py --show-contract` 为准。主会话按[正式送审流程](independent-review.md#正式送审流程)核对、应用并验证；证据不足只补相关片段。

## 未通过的终点

按[授权和累计整改](independent-review.md#授权和累计整改)核对进展；发送失败与已存响应走[查验与恢复](independent-review.md#发送中断后的查验与恢复)。
