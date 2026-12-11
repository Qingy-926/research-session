# Codex 复核包（自包含）· 模板与各复核点必查项

按下列必查项和模板组包。数字附原始产物路径和字段。调用、授权和整改见[独立复核](independent-review.md)。

## 一、各复核点必查项

### 复核点 1 · 预注册批准前

- [ ] 判据（门阈值 + 分支动作）全部出数前写死，无"视结果而定"的余地
- [ ] 每个门阈值给了依据（历史均值 / σ / 成本约束），不是拍脑袋
- [ ] 输入哈希门覆盖全部会影响结果的输入（数据、协议 bundle、评分脚本）
- [ ] marker 语义 fail-closed（只在 rc=0 后写）
- [ ] 单变量声明：与对照的差异只有一个
- [ ] 诚实边界写死了不得声称的内容
- [ ] 已知先验（设计者已见过的数据）已声明（如补充预注册场景）

### 复核点 2 · 正式判据出数后（登记前）

- [ ] 汇总数字与原始 JSON 字段逐位一致（列出 JSON 路径 + 字段名 + 值）
- [ ] 判定命中预注册写死的分支，未事后改判
- [ ] 预注册要求一并登记的辅助读数齐全（如同构区间、极差、配对差）
- [ ] 已知缺陷（0 字节文件、缺失产物等）如实注记
- [ ] 证据层级如实（本地有什么 / 缺什么）

### 复核点 3 · 对外汇报前

- [ ] 每个数字有四要素：数据集、协议、指标、seed
- [ ] 出处可回溯（总账编号 + 原始产物路径）
- [ ] 措辞边界逐条过（如：部署线不得称 EER、不得称"接近复现"等项目特定禁语）
- [ ] "不声称"清单：未复现 / 部分改善等结论没有夸大
- [ ] 与既有裁定一致，或明确说明为何修订并另行登记

## 二、复核包模板

````markdown
# Codex 复核包 · <主题>（复核点 <1/2/3>）
- 生成：<YYYY-MM-DD HH:MM>；生成者：<会话 / AI 名>
- 项目：<项目名>；请求：<请 Codex 做什么裁决 / 检查>
- 对象：<协议 / 实现符合性 / 结果 / 文稿>；当前要证明的主张、适用输入域和不审范围：<明确列出>
- 复核要求：首轮一次列全当前阶段可证实的阻断项，并写清具体修改位置、改法与验收条件；不用风格、措辞或可选优化制造阻断。整改轮只查旧阻断、实际 diff 和受影响依赖；与修改无关的问题只有在新证据使旧结论失效时才新增阻断，数据泄漏、协议矛盾、缺原始证据等科学硬门仍须阻断。

## 1. 背景与现状（自包含，3–6 行）
（当前权威数字和总账编号、本包的审查对象与本次复核原因。整改包补上上一有效回执和待核问题编号。）

## 2. 待复核材料
（预注册判据表 / 数字表 / 汇报稿段落，直接粘贴进包）
数字表格式：| 值 | 原始产物路径 | 字段名 |
实现附件只附相关 diff、源码/测试绑定和验收矩阵；与本次裁决直接相关的函数/断言片段可展开，不堆叠全部历史。

## 3. 我方自查结论（逐条对照必查项）
（每条：通过 / 不适用 / 存疑 + 原因）

## 4. 请 Codex 裁决的问题（编号列出）
1. ...

## 5. 复核结论（Codex 填写）
（脚本追加结构化意见；通过 / 待整改 / 不通过 / 未完成）
````

按[正式送审材料](review-evidence.md#正式送审材料)用 `review_manifest.py` 从选定文件生成清单，与包分开保存。`files` 排除会追加意见的包自身、本次将生成的回执和持续更新的状态 README。按本轮实际需要绑定已有回执等证据。清单记录输入版本，材料内容仍由项目和复核方核对。

```json
{
  "review_id": "本项目-本研究对象的稳定标识",
  "files": [
    {"path": "原件的绝对路径或相对本清单的路径", "sha256": "实物的64位SHA256"}
  ]
}
```

`files` 应覆盖所有会改变本次裁决的原件、数据/协议/评分等依赖。审计模型没有文件工具，不假设它能按路径打开附件；缺材料时补所需片段，不机械嵌入整仓库或历史长日志。

## 三、送审与裁决合同

用[单命令入口](independent-review.md#一条命令推进一个复核点)送审。先按 `--show-contract` 的完整模板编写报告，由 `--validate-report` 核对结构与裁决一致性。判断阻断范围时见[复核全面性](independent-review.md#复核全面性与不得无据扩张)。正式复核有已证实阻断时判待整改或不通过；仅有必要材料缺失时判未完成。候选首审按下节处理缺证。

### 本地合同校验与故障恢复

```bash
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" --point 1 --show-contract
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" \
  --point 1 --validate-report "<原始报告JSON或旧回执>" --previous "<上一轮原报告或回执>"
```

首审省略 `--previous`。读取 `schema_validated` 及诊断；按证据成立的意见先整改。`report=null` 按[受控格式纠正](independent-review.md#首审报告的受控格式纠正)处理。

### 受控格式纠正旁证

取得覆盖格式纠正请求的用户授权。沿用 v1 批准时，按原批准核对请求上限。固定原回执 SHA 后运行：

```bash
python "$RS_SKILL_ROOT/scripts/review_format.py" \
  --receipt "<原包.md.review.json>" --expected-receipt-sha256 "<首次核对值>" \
  --output "<同目录新文件.format-correction.json>" \
  --responses-url "<原responses URL>" --model "<原model>" --dry-run
```

正式调用在有效授权内移除 `--dry-run`，使用 `xhigh`、cap ≤32768 和一次 HTTP，传送已保存报告与合同。原判词必须为待整改、不通过或未完成。纠正只处理 coverage 状态与关联，以及无损 locator 归一。规则未知、输入漂移、未闭合发送、缺终态、原件缺失或纠正不合格时保存 marker 并停止。用 `--corrected-previous` 绑定旁证准备增量包，保留原 round0，以内存中的 effective round1 为整改基线。详见[独立复核](independent-review.md#首审报告的受控格式纠正)。

原复核指定 `--ledger-dir` 时，格式纠正及收尾沿用同一目录。若已保存完整响应，但旁证发布或台账登记中断，使用相同原回执、摘要和输出路径运行 `review_format.py --finish-format`，可补完本地收尾。缺少完整响应时保留认领，停止重试。

**人工兜底**（脚本 exit 2 且用户要求时）：

> 请读取文件 `<绝对路径>\01-资料\reviews\<文件名>.md`，按本复核点和上述 JSON 合同审查；不要修改科研原件。

人工意见仍须绑定原件并由主会话验证；不得手工把 failed 回执的 `gate_passed` 改成 true。

## 候选首审合同

在**隔离候选**输入清单中添加 `first_review`：

```json
{
  "claims": ["report.md 表2的 A 组成功率与 counts.json /cohorts/A 一致"],
  "editable_reports": ["<已在 files 绑定的绝对路径>/report.md"]
}
```

`claims` 是送审前从材料中提取的关键主张，用数组顺序编号。复核点 1/2 或无授权修改展示文件时，`editable_reports` 用空数组。合同以 `--show-contract --point … --inputs …` 为准：

- `checklist` 与 `claim_checks` 逐项给出非空 `reason` 与 `finding_ids`；缺证条目给精确 `missing_evidence`。
- 阻断必须能追到某条覆盖记录。`location` 写全受影响位置，`evidence` 对照实际与预期；`change` 给具体替换句、补丁或补证目标，`acceptance` 给验收条件。
- `closure.mode=recheck` 时给必须独立判断的 `reason`。`closure.mode=local` 仅适用于 `domain=wording` 的精确展示更正，`edits` 每条为 `path/before/after`，各原文在首审文件中独立、唯一且不重叠；替换后的片段也须唯一可定位。不能唯一定位时转需二次复核。例：`before="A 组成功率 96%"`，`after="A 组成功率 94%"`；报告须指出原件已确定读数 `47/50=94%`。
- 所有阻断均可本地验收时才显示 `local_verification_required`；任一须再判断则显示 `recheck_required`，输出 `recheck_ids` 与 `local_verification_ids`。缺证不当作待整改，不开启自动重审。

首次送审时独立留存命令输出的 `receipt_sha256`，不可事后从待核回执反算。主会话对照首审证据应用精确更正后，单独运行 `audit_dispatch.py --verify-local-edits <首审回执> --expected-receipt-sha256 <首次留存值>`：只读对比全文及其他受控文件，重复、遗漏、额外改动或哈希漂移均不放行。输出 `local_release_ready=true` 仅表示**隔离候选的本地验收**，`gate_passed=false`，原判词仍为待整改。调用方保留输出中的回执和文件摘要；此入口不读写台账、不发请求、不增加轮次。

## 四、整改、增量与停止

主会话收到意见后先逐项处理，不以转述建议结束。整改表必须有：

| 问题 ID | 处置及证据 | 原件实际改动 | 验证命令/结果/产物 | 已解决或待决 | verification_status |
|---|---|---|---|---|---|

授权内普通修正直接改原件并验证；有证据地质疑意见时明确理由，不能默默丢弃阻断项。科研目标、协议、预算等实质变化请求用户裁决，不因审计意见自行扩权。实现缺陷采用**同次修复交付**：复核方以 `domain=implementation` 标记，并返回 `repair` 补丁或具体不能安全修改的原因；主会话核对目标 SHA、路径与权限后直接应用可接受补丁、运行失败用例与受影响回归。审计脚本没有文件工具，不能假称复核方已改文件；落盘后的独立复核按任务模式办理，不由补丁作者自证。

增量包依次为：基线回执路径及摘要 → 整改表 → 实际 diff → 本地验证结果 → 变化及依赖所需证据片段；不再粘贴整份旧包或旧审查全文。输入清单沿用 `review_id`、更新真实 SHA：

```bash
python "$RS_SKILL_ROOT/scripts/audit_dispatch.py" \
  --pack "<增量包绝对路径>" --point <1|2|3> --inputs "<更新后的输入清单>" \
  --previous "<上一轮包名>.review.json"
```

带上一轮回执运行 `--show-contract`，按输出的阻断 ID 填 `closed_findings`。

核对本次授权、实际进展及批准中的明确限制，沿同一对象与复核点累计整改复核。把未解决的阻断及其影响记入 README。用户选择停止、缩小主张或变更方案时记录实际决定。同一对象与复核点的包和回执保留在项目权威 `01-资料/reviews`。台账按项目身份累计历史，历史记录用 `--ledger-backfill` 登记，保留旧回执原样。

`reused=true` 表示复用已有回执。点 2 依当前绑定的判词登记结果。

## 五、有限验收与拆包

协议主稿只承担研究目标、对照、阈值/依据、seed、指标、停止门、预算和诚实边界。comparator、registry、marker 和 fixture 归实现附件，用“主张 → 相关源码 SHA → 用例 → 结果 → 影响面”矩阵连接。实现附件不是免审区：关系当前硬门的真实缺陷仍阻断其依赖项；不能以任一未来实现细节否决已自洽的协议。分栏不增加固定外审次数，也不把“几个测试通过”冒充所有实现可信。

对可执行实现主张，首次审查前冻结项目本地的 `acceptance_cases.json` 并绑定输入清单；至少给正例、拒绝例、边界和调用可达性。这是已有实现验收的规格，不要求每个纯文字润色建文件，也不授权本轮改动正在运行的科研项目。最小结构示例：

```json
{
  "scope": "comparator conforms to the declared scalar checkpoint input schema",
  "claim": "Declared unsupported role inputs are rejected, even when both arms are identical.",
  "cases": [{
    "id": "reject_empty_role",
    "input": {"a": {"checkpoint": {"path": [], "sha256": []}}, "b": {"checkpoint": {"path": [], "sha256": []}}},
    "call": {"target": "parent_loading.diff_single_variable", "kwargs": {"line": "F", "arm_a": "control", "arm_b": "treatment"}},
    "expected": "CONTROL_INVALID",
    "assertion": "The entry raises ControlInvalid; no control-valid report is returned.",
    "test": "tests/test_comparator.py::test_reject_empty_role"
  }]
}
```

实际文件须有目标函数所需的**全部**参数、调用前置/可信登记及可运行测试，不能把上述局部示例直接冒充项目验收。异常类型和期望判词从冻结实现/协议获取，不为凑用例改科学含义。有现成 Hypothesis 可用于边界生成；没有时先用参数化正/负/边界矩阵，不为此擅自装依赖、发起真实评估或延长运行预算。

实现 blocking 须给最小反例、可达调用、实际与期望差异，以及明确验收断言；无法复现时先检查输入域/调用前置，不把假设当已发生故障。静态上已能定位的必现错误不因尚未运行就丢弃；无法给具体反例或原件矛盾的纯加固设想记 advice。**不是“写不成失败测试就自动降级”**：数据泄漏、统计无效、缺原始证据、协议矛盾仍可凭原件核查阻断。

复核方应在相同回复内给最小失败用例；上下文足够时附仅限实现/测试的可应用 patch，不碰阈值、seed、预算或科学判词。主会话复现、应用或有证据地否定该 patch，回归原通过用例和反例，再按原验收销项。若要求证明“所有可能绕过都不存在”，须改写为本对象的可判定主张，或明确是无法满足的目标问题，而不是不断追加补丁。

新的可达反例可纠正覆盖缺口，但须关联原主张并登记为新用例；原条件已满足的旧项先关闭，不用同 ID 吞并无关新要求。绑定已通过的无变化材料在增量审查中可沿用其限域结论，注明未重新核实，不再凭记忆猜旧数字；源内容缺失影响本轮判断时只索取对应片段。
