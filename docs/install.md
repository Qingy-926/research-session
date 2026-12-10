# 安装与配置

Codex 和 Claude 使用同一份 research-session 源码，共享 `skills/`、`scripts/`、`references/`、`contracts/` 与 `assets/`；发布包不依赖本机私有 marketplace 或 workspace。

## 目录形态

插件目录必须整体保留以下结构（复制时不要只挑 `skills/`）：

```
research-session/
├── .trae-plugin/plugin.json      # 旧包格式兼容，不用于宿主安装
├── .codex-plugin/plugin.json    # Codex 清单
├── .claude-plugin/plugin.json   # Claude 清单
├── skills/                      # 1 个入口技能 + 18 个子技能
├── scripts/                     # 通用治理 CLI
├── references/                  # 通用参考
├── contracts/                   # v1 契约（provider、run manifest、recovery）
├── assets/                      # 图标与配置模板
└── docs/                        # 本安装说明与 provider 示例
```

插件包的三份清单 `version` 必须一致。运行时预检检查已存在的清单及技能版本；直接按技能目录安装时可没有外层插件清单。

## Codex 安装

1. 将同一插件目录放入 Codex 的 marketplace 插件目录（保持目录名与清单 `name` 一致：`research-session`）。
2. Codex 以 `plugin.json` 的 `version`（当前 `7.11.0`）识别与升级插件。
3. 在会话中确认入口技能与子技能可见。

## Claude 安装

从 Claude 的插件管理入口加载插件包，或按宿主的用户技能方式加载对应技能目录。单独安装入口技能不等于安装全部子技能。以新会话实际可调用的技能和运行时路径为准。

## 升级

- 用新版本整体替换插件目录，不保留旧目录的混合文件；项目侧的复核台账与证据不做迁移。
- 源验证完后用宿主插件管理流程安装，不直接改写安装缓存。分别检查安装状态、安装文件 SHA 与新会话实际加载版本。
- 通过后版本链使用 v2 回执；项目消费者须先验证格式及新版第 1 轮兼容性。配置与例子见[接续与版本复核](continuity-version-review.md)。
- 规则摘要变化时的续接语义：
  - 未知规则摘要一律拒绝续接，旧回执仍然只读保留；
  - 只有已登记为兼容对的版本之间可以续接；
  - 无论是否兼容，都必须重新核验原证据，不因升级把旧结论当作当前通过。

## 卸载

- 删除插件目录即可；不会删除用户项目中的复核台账、证据或记录。
- 也不会删除 `~/.agents/state/research-review`（Windows 为 `%USERPROFILE%\.agents\state\research-review`）：
  - 它是跨项目的只追加复核台账（`ledger.jsonl`）与发送锁记录，在首次执行复核/治理相关命令时创建；
  - 记录项目身份、review_id、回执路径与哈希，用于跨目录续接与发送锁恢复；
  - 需要彻底重置复核历史时再自行删除该目录，删除后历史续接与锁恢复证据随之丢失；可用 `RESEARCH_SESSION_LEDGER_DIR` 指向其他目录。

## 配置在线复核（可选）

离线预检、只读治理与合成夹具不需要任何 provider。`review_preflight.py` 只输出到 stdout，不写运行清单。在线复核必须显式配置 Responses 端点与模型：

- 参考 `docs/provider-config.example.json` 创建自己的 provider 配置（只含 `url`、`model`、`provider`、`api_key_env` 四个键）；
- 远端 Responses 端点须用 `https://`。本地夹具可用 `http://127.0.0.1`、`http://[::1]` 或 `http://localhost`；探活和正式请求均禁止重定向。已保存的旧 HTTP 回信仍可按原绑定离线核对、归档或本地收尾；
- 凭据只从 `api_key_env` 指定的环境变量读取，配置文件、日志与回执中都不出现密钥；
- 通过 `--provider-config` 传入，或设置 `RESEARCH_SESSION_PROVIDER_CONFIG`。

## 故障排查

- **`provider_not_configured`**：缺少端点或模型，或路由不符合上述要求。命令以退出码 2 停止，`request_started` 为 `false`。正式送审显示 `stage=provider`，探活显示 `stage=probe`。
- **CLI 自检**：在插件根执行
  `python -m pytest tests skills/research-session/tests -q`。
  测试不访问网络；真实 provider 调用不在默认测试范围内。
- **绘图自检**：在插件根执行 `python skills/research-session/scripts/figure.py list templates`，再用图库样例分别运行 `preview`、`render` 和 `check`。帮助和列表只需 Python；绘图需要 `matplotlib`，原生 PowerPoint 与可编辑框图需要 `python-pptx`，模板的 PPTX 工作簿核验还需要 `openpyxl`。安装到执行绘图的同一 Python 环境，例如 `python -m pip install matplotlib python-pptx openpyxl`。
- **Codex 或 Claude 未识别插件**：
  1. 确认对应宿主的清单存在且可解析；按技能目录安装时，确认安装了所需技能；
  2. 确认包内清单的 `version` 一致且等于技能文件声明的 `7.11.0`；
  3. 确认清单 `skills` 指向的 `./skills/` 存在，且其中含 `research-session/SKILL.md`；
  4. 重新加载宿主。
- **清单版本不一致**：预检直接报错（fail-closed），不会选用其中一份继续。

## Python 与验证状态

- 代码使用 `X | None` 与 `dict[str, ...]` 等语法，最低 Python 3.10；已在 3.12.3（Ubuntu）与 3.13.5（Windows）实机验证，3.10 尚未实机验证。
- 已验证：Windows + Python 3.13.5 与 Ubuntu 24.04（WSL2）+ Python 3.12.3 的离线测试（离线夹具、契约、双端一致性），pytest 8.3.4。
- CI 矩阵声明 Python 3.10 与 3.13（Windows/Ubuntu），但 GitHub Actions **尚未在线运行**；在 CI 通过前，不得把 3.10 写成已验证版本。
- 离线测试不覆盖干净环境实装、Codex 和 Claude 新会话自然语言绘图、真实 provider 在线调用。
