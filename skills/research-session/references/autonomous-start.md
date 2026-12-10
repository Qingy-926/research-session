# 任务计划与待办

有步骤依赖、里程碑或分项验收时，主会话主动列待办。已有任务书时，按原顺序选出本轮未完成的主任务，保留依赖、阻塞和验收证据；缺任务书时，按交付物列可核验的已授权动作。简单问答、局部编辑和只有一个直接动作的接续直接处理。

项目的 `tasks.md` 或 `checklist.md` 用于交接与整改登记，沿用现有文件。会话待办由本轮复杂任务通过结构化待办工具提交，只显示本轮进度，不读取或合并任务文件。开始、验收完成或受阻时按证据更新项目文件条目；完成项附验收依据，受阻项留原因和可恢复条件。宿主没有待办工具时沿用现有项目记录。

收到阻断工单时，可用[离线工单入口](independent-review.md#将复核工单追加到项目待办)追加到项目待办。实际整改通过本地验收后勾选对应项；正式复核销项按同一对象、同一复核点的复核结果登记。计划中列入已授权动作，资源限制按当前有效批准核对。

## 自主计划 v2

计划填写 `schema`、`task_id`、`project_id` 和 `actions`：

```json
{
  "schema": "research-session/autonomous-plan/v2",
  "task_id": "check-results",
  "project_id": "team/example-study",
  "actions": [{"id": "verify", "kind": "test", "description": "Verify the results",
               "requires": [], "phase": "required"}]
}
```

用 v2 批准的 `scope.materials` 绑定计划原文件及 SHA-256，任务和项目身份与计划一致。扩展动作填写触发条件并依赖更早的动作。沿用下方 `session_guard.py` 命令启动、查看下一项、领取和登记结果。启动、查看下一项及领取都会检查当前授权；撤销或取代后仍可查看状态和登记已领取动作的结果。旧守卫记录按 v1 字段解释。

## 旧批准与启动卡

以下命令用于核对已有会话守卫记录或旧 v1 启动卡。常规计划使用宿主待办。旧批准链按[有界自主](autonomy-bounds.md)办理，原范围、撤回和显式期限仍有效。

### 旧会话守卫

轮次与预算按 `SKILL.md` §2。批准记录可选带 `threadId`（非空字符串）与 `verifiedByHost`（出现时必须为 `true`）；后者只是宿主声明，不认证用户身份，也不替代来源 SHA 校验。动作和收尾须在计划截止、批准到期两者较早的时间前完成。独立必做项按各自耗时判断，可选项须给未完成的必做项预留时间。

核对既有记录（`research-session/session-plan/v1`、`session-approval/v1`）时，从实际加载的技能根执行：

```powershell
python -B "$RS_SKILL_ROOT/scripts/session_guard.py" start --plan "<计划.json>" --approval "<批准.json>" --state "<状态.json>"
python -B "$RS_SKILL_ROOT/scripts/session_guard.py" next --state "<状态.json>"
python -B "$RS_SKILL_ROOT/scripts/session_guard.py" claim --state "<状态.json>" --action "<动作ID>"
python -B "$RS_SKILL_ROOT/scripts/session_guard.py" complete --state "<状态.json>" --action "<动作ID>" --evidence "<证据>"
python -B "$RS_SKILL_ROOT/scripts/session_guard.py" fail --state "<状态.json>" --action "<动作ID>" --reason "<原因>"
python -B "$RS_SKILL_ROOT/scripts/session_guard.py" status --state "<状态.json>"
```

`plan_sha256` 是去掉该字段后的计划规范化 JSON（键排序、紧凑分隔符、UTF-8）的 SHA256。守卫只在本会话校验绑定、依赖、时限和预算，不执行动作、不联网、不启动后台进程；进程结束或会话关闭即停止。

复核阶段在整改、验证和增量复核期间维持已认领状态。达到阶段验收条件后登记 `complete`。确认该分支无法继续时登记 `fail`，守卫标记失败项及其依赖，`next` 继续返回可执行的独立项。用户要求暂停整个会话时登记 `pause`。

### 本地启动卡检查

模型把已整理内容写成 JSON 后，从本会话实际加载的技能根执行：

```powershell
python -B "$RS_SKILL_ROOT/scripts/autonomy_start.py" --card "<启动卡.json>"
python -B "$RS_SKILL_ROOT/scripts/autonomy_start.py" --card "<启动卡.json>" --choice "<选项ID>"
python -B "$RS_SKILL_ROOT/scripts/autonomy_start.py" --card "<启动卡.json>" --choice "<选项ID>" --confirmation "<选择记录.json>"
```

`RS_SKILL_ROOT` 的解析见[实际加载入口](plugin-invocation.md#independent-review-entry-and-read-only-continuity-check)。检查器只读取卡及获准列入的项目材料计算 SHA，不探测通道/台账/服务，不写文件、不执行动作；不得把敏感材料或未授权台账列入卡。它不是自然语言解析器、文件系统隔离或人类授权认证器；结构化文件由 AI 整理，不要求用户手写。

### v1 字段

| 字段 | 要求 |
|---|---|
| `project_root`、`goal`、`expires_at_utc` | 项目根；目标；UTC 绝对有效期（面向用户按本地时区显示） |
| `context:[{path,sha256}]` | 本项目绝对路径与当前字节 SHA，至少绑定 README；外部依赖显式标缺口 |
| `budgets` | `runtime_seconds,closeout_seconds,max_action_seconds,model_calls,gpu_seconds,disk_bytes,cost_minor,currency,cost_metered`；非负整数；总时长/收尾/单动作时限须正且收尾小于总时长；`currency` 为三字母币种；付费估算非零但无计量声明时，记录该估算 |
| `prohibited`、`stop_conditions` | 非空文本列表 |
| `recommended_option` | 候选 ID |
| `options` | 1—3 项，含 `id,deliverables,reason,write_scope,new_permissions,actions`；新增权限只作提醒 |
| 每个动作 | `id,kind,description,context_paths,phase,requires,condition,estimate`；`kind` 限 `inspect,recompute,candidate_patch,test,draft,approved_task`；`phase` 为 `required` 或 `extension`；依赖只能指向同包前面的动作，扩展须有前置与非空证据；必做不能依赖扩展 |
| `estimate` | `seconds,model_calls,gpu_seconds,disk_bytes` 的未知值写 `null`。已知费用写 `cost_minor`，金额与预算使用同一币种。未知费用省略 `cost_minor`，旧卡的 `null` 仍可读取。选项内所有费用已知时才汇总金额。 |

选择记录 schema 为 `research-session/start-selection/v1`，字段 `card_sha256,option_id,expires_at_utc,revoked`；摘要绑定卡原始字节，格式/输入/授权/选择变化都不能继承旧绑定。记录可伪造，须由宿主另核人类来源及有效状态；不能仅凭 JSON、SHA 或“我已批准”授予权限。

没有选择输出 `awaiting_choice`；已选择但无匹配记录输出 `awaiting_confirmation`，均 exit 2。匹配且本地校验通过输出 `preparation_complete`、exit 0，仅表示材料一致；`authorization_verified`、`execution_enabled`、`gate_passed` 始终为 false，成本与权限列表只是声明。坏卡、过期、原件漂移或坏依赖返回缺口，不猜默认值，只停依赖该缺口的分支；脚本不写文件、不延长截止、不刷新批准、不发正式复核。
