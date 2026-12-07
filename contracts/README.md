# 双端契约 v1

本目录是 research-session 5.0.0 的最小版本化契约，Trae 与 Codex 共用同一份文件；测试只依赖标准库，不引入 JSON Schema 库或遥测服务。

- `provider-adapter.v1.json`：provider 配置允许的键只有 `url`、`model`、`provider`、`api_key_env`，与 `audit_dispatch.py` 的 `_provider_config` 严格一致。`api_key_env` 只写环境变量名，任何密钥值都不得写入配置、日志或回执。解析后的路由把 `wire_model` 视为 `model` 后仍应符合该 schema。
- `run-manifest.v1.json`：支持此功能的 CLI 运行的脱敏 JSON 清单。只有 `status=gate_passed` 表示复核门通过；`completed` 仅表示进程正常结束，不是科学通过或授权。默认关闭：设置 `RESEARCH_SESSION_RUN_MANIFEST_DIR` 可让 `audit_dispatch.py` 与 `autonomy_run.py` 的适用命令写入 `<run_id>.json`，不覆盖既有文件。`review_preflight.py` 与 dispatch `--dry-run` 不写清单。
- `recovery.v1.json`：暂停/恢复与错误语义的稳定字符串，逐项对应脚本真实输出；新增状态必须先改脚本再加枚举。

## 版本策略

2026-11-29，7.0.0：`recovery.v1.json` 增加本地收尾及格式纠正阶段。升级后沿原权威台账登记。收尾结果仅确认本地登记，复用前仍需核对当前输入。

2026-11-28，6.9.4：`recovery.v1.json` 新增错误阶段 `response_evidence`，表示完整响应已收到、终态凭据未能保存。本次发送保持锁定，后续沿原对账流程处理。

2026-11-24，6.7.0：新增 `review-context.v1.json`，区分复核范围/阶段、报告合同及材料 revision。普通流程保留 `research-session/review/v1`；显式版本链使用 `research-session/review/v2`，包含 `revision >= 2`、`context`、`version_parent{path,sha256,revision,cycle}`，并绑定 `binding.version`。新客户端仍读 v1，历史缺省 revision=1，不修改原件；旧客户端不得把 v2 当 v1。输入差异、追加授权与消费记录见[接口说明](../docs/continuity-version-review.md)。

2026-11-22，6.1.0：`recovery.v1.json`新增可选出口`task_revise`，用于已批准任务内连续整改；受控模式已有状态保持原义。新任务绑定和CLI用法见[独立复核](../skills/research-session/references/independent-review.md#任务内连续整改)。

契约版本固定为 `v1`，文件名带主版本号。稳定接口是上述三个文件的字段名、枚举值与必填集；新增可选字段不升主版本，删除或改义字段、改变枚举语义必须新建 `*.v2.json` 并保留 v1 至少一个发布周期。变更与弃用在本文件登记一行：日期、版本、字段、原因、迁移方式；已弃用字段在下一主版本移除，旧清单只读保留，不就地改写。
