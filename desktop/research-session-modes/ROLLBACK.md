# Rollback · research-session-modes 0.4.1

> 2026-11-27：0.4.1 增加 backend 任务文件读取与 plan 合并（`tasks.md`/`checklist.md`）。回滚到 0.4.0 本地补丁可用 `其他/备份/research-session-modes.before-taskfile-read-20261127-100222`；回滚到 0.4.0 桥接前可用 `其他/备份/research-session-modes.before-taskfile-bridge-20261127-093339`。

## 扩展回滚

1. 在 Codex++ 管理器的「本地拓展」里停用 `research-session-modes`。
2. 如需回到 0.3.16：用 `codexpp_extension_write` 把 `baseline/0.3.16/renderer.js` 与 `baseline/0.3.16/codexpp.json` 写回同 id 扩展，或在管理器里重载。
3. 不手改 `C:\Users\HUAWEI\AppData\Roaming\Codex++`、`C:\Users\HUAWEI\.codex\config.toml` 或 `hooks.json`。

## spec 技能回滚

把 `C:\Users\HUAWEI\.agents\skills\spec\SKILL.md` 的流程第 5 步恢复为：

```text
5. **停下等确认**。用户确认前不写实现代码。确认后按 `tasks.md` 交接；同一会话继续执行时，逐项对照 `checklist.md` 验收。
```

把硬规则最后一条恢复为：

```text
- 三份文档确认前，不声称任务已开始实现。
```

并删除 `### 启动提问` 小节。Claude 通过 Junction 共用同一文件，恢复后两端同时生效。

## 验证

- 扩展回滚后，Codex++ 管理器显示的版本应为 0.3.16。
- 技能回滚后，`SKILL.md` 不应再含 `request_user_input` / `AskUserQuestion` 的启动提问流程。
- 科研回执、台账、数据与受保护配置不在回滚范围内，也不应被触碰。
