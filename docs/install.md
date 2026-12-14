# 安装与配置

Codex 和 Claude 使用同一份 research-session 源码，共享 `skills/`、`research_session/`、`scripts/`、`references/`、`contracts/` 与 `assets/`；发布包不依赖本机私有 marketplace 或 workspace。

## 目录形态

插件目录必须整体保留以下结构（复制时不要只挑 `skills/`）：

```
research-session/
├── .codex-plugin/plugin.json    # Codex 清单
├── .claude-plugin/plugin.json   # Claude 清单
├── .claude-plugin/marketplace.json  # Claude 本地市场清单
├── skills/                      # 24 个发现入口
├── workflows/                   # 3 个工作流正文
├── roles/                       # 3 个角色正文及 Claude 代理入口
├── scripts/                     # 旧入口兼容转发
├── research_session/            # 统一运行时：Result、回执模型与兼容适配
├── domains/                     # 可选领域包（按项目 profile 或图件模板懒加载）
├── hooks/                       # 宿主会话提醒与独立的 Git 开发守卫
├── tools/                       # 本地检查与打包工具
├── evals/                       # 结构化触发评估
├── references/                  # 通用参考
├── contracts/                   # provider、运行清单、复核、授权及计划契约
├── assets/                      # 图标与配置模板
└── docs/                        # 本安装说明与 provider 示例
```

插件包的 Codex、Claude 清单与技能声明使用同一版本。直接按技能目录安装时，运行时预检读取技能版本。

## Codex 安装

1. 将同一插件目录放入 Codex 的 marketplace 插件目录（保持目录名与清单 `name` 一致：`research-session`）。
2. Codex 以 `plugin.json` 的 `version`（当前 `10.0.1`）识别与升级插件。
3. 在会话中确认入口技能与子技能可见。

## Marketplace 安装（公开发布后）

仓库根已包含 `.claude-plugin/marketplace.json`。公开发布后可使用：

```text
/plugin marketplace add Qingy-926/research-session
/plugin install research-session
```

当前为本地 10.0.1 补丁候选，尚未发布；未发布前仍按目录安装方式。

## Claude 安装

从 Claude 的插件管理入口加载插件包，或按宿主的用户技能方式加载对应技能目录。单独安装入口技能不等于安装全部子技能。以新会话实际可调用的技能和运行时路径为准。

## 统一入口

实现位于 `research_session/` 包内；旧 `scripts/*.py` 保留一个发布周期。在插件根目录运行下列命令；需要保留项目工作目录时，将插件根目录加入 `PYTHONPATH`。

```bash
python -m research_session review dispatch --show-contract --point 1
python -m research_session review preflight --pack <复核包> --point 2 --inputs <清单>
python -m research_session figure list templates
```

Shim 只负责转发和导出名字，不再包含业务实现。

## 升级

- 用新版本整体替换插件目录，不保留旧目录的混合文件；项目侧的复核台账与证据不做迁移。
- 源验证完后用宿主插件管理流程安装，不直接改写安装缓存。分别检查安装状态、安装文件 SHA 与新会话实际加载版本。
- 新回执使用 `research-session/review`、`format: 1`；历史 v1/v2 回执只读适配。项目消费者须先验证格式及新版第 1 轮兼容性。配置与例子见[接续与版本复核](continuity-version-review.md)。
- 规则摘要用于追溯。接续时核验原回执、包字节和当前证据，无需登记兼容对。旧结论只覆盖当时的材料。

## 卸载

- 删除插件目录即可；不会删除用户项目中的复核台账、证据或记录。
- 也不会删除 `~/.agents/state/research-review`（Windows 为 `%USERPROFILE%\.agents\state\research-review`）：
  - 只追加台账 `ledger.jsonl` 记录项目、复核对象、发送意图与回执摘要。保留历史，沿用原台账位置。
  - 自定义位置使用 `RESEARCH_SESSION_LEDGER_DIR`。未完成发送按[请求失败与本地收尾](../references/review/independent-review.md#请求失败与本地收尾)处理。

## 配置在线复核（可选）

离线预检、只读治理与合成夹具不需要任何 provider。`review_preflight.py` 只输出到 stdout，不写运行清单。在线复核必须显式配置 Responses 端点与模型：

- 参考 `docs/provider-config.example.json` 创建自己的 provider 配置（只含 `url`、`model`、`provider`、`api_key_env` 四个键）；
- 远端 Responses 端点须用 `https://`。本地夹具可用 `http://127.0.0.1`、`http://[::1]` 或 `http://localhost`；探活和正式请求均禁止重定向。已保存的旧 HTTP 回信仍可按原绑定离线核对、归档或本地收尾；
- 凭据只从 `api_key_env` 指定的环境变量读取，配置文件、日志与回执中都不出现密钥；
- 通过 `--provider-config` 传入，或设置 `RESEARCH_SESSION_PROVIDER_CONFIG`。

## 故障排查

- **`provider_not_configured`**：缺少端点或模型，或路由不符合上述要求。命令以退出码 2 停止，`request_started` 为 `false`。正式送审显示 `stage=provider`，探活显示 `stage=probe`。
- **CLI 自检**：在插件根执行
  `python tools/check.py --quick`（编译、领域审计与契约冒烟集），或 `python -m pytest tests -q` 跑全部。
  测试不访问网络；真实 provider 调用不在默认测试范围内。
- **绘图自检**：在插件根执行 `python -m research_session figure list templates`，再用图库样例分别运行 `preview`、`render` 和 `check`；`--all` 合并各领域包，`--domain <name>` 只看单个包。帮助和列表只需 Python；绘图需要 `matplotlib`，原生 PowerPoint 与可编辑框图需要 `python-pptx`，模板的 PPTX 工作簿核验还需要 `openpyxl`。安装到执行绘图的同一 Python 环境，例如 `python -m pip install matplotlib python-pptx openpyxl`。
- **Codex 或 Claude 未识别插件**：
  1. 确认对应宿主的清单存在且可解析；按技能目录安装时，确认安装了所需技能；
  2. 确认两个清单 `version` 一致且等于入口正文声明的 `10.0.1`；
  3. 确认 Codex 清单的 `./skills/` 和 Claude 默认 `skills/` 存在，薄入口能解析到同一个安装包的正文；
  4. 重新加载宿主。
- **清单版本不一致**：预检直接报错（fail-closed），不会选用其中一份继续。

## Python 与验证状态

- 代码使用 `X | None` 与 `dict[str, ...]` 等语法，最低 Python 3.10；已在 3.12.3（Ubuntu）与 3.13.5（Windows）实机验证，3.10 尚未实机验证。
- 已验证：Windows + Python 3.13.5 与 Ubuntu 24.04（WSL2）+ Python 3.12.3 的离线测试（离线夹具、契约、双端一致性），pytest 8.3.4。
- CI 矩阵声明 Python 3.10 与 3.13（Windows/Ubuntu），但 GitHub Actions **尚未在线运行**；在 CI 通过前，不得把 3.10 写成已验证版本。
- 离线测试不覆盖干净环境实装、Codex 和 Claude 新会话自然语言绘图、真实 provider 在线调用。
