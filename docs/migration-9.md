# 9.0.0 迁移与回退

9.0.0 把实现收进 `research_session` 包，把领域内容收进 `domains/`，并让核心图件库只保留通用模板。复核判据、台账格式、回执协议与授权事件语义不变。

## 改了什么

| 区域 | 8.1.1 | 9.0.0 |
|---|---|---|
| 代码实现 | `scripts/*.py` 为实现 | `research_session/` 为实现，`scripts/*.py` 为兼容 shim，保留一个发布周期 |
| 项目约定 | 按 028 目录结构推断 | `.research-session.json` 显式声明 `reviews_dir`、`domains_dir`、`domain`；旧布局仍可用 |
| 领域能力 | 核心夹带 ECG 模板与判据 | `domains/<name>/` 独立领域包；项目本地优先、插件内置兜底 |
| 图件模板 | 核心 8 个模板 | 核心只有 `flow`、`roc`；其余 10 个在 `ecg` 包内 |
| 预览副本 | `previews/repro/*.png` 逐字节副本 | `previews/repro.json` 记录 SHA-256 |
| 质量门 | 单次全量 | 默认跳过 `slow` 渲染集；`--all` 全跑；每道门都做领域审计 |

## 升级步骤

1. 备份当前插件目录与项目侧 `.research-session.json`（如有）。
2. 用完整安装树替换插件目录，不要只复制 `skills/`。安装后的载荷必须包含 `research_session/`、`domains/`、`tools/`、`evals/`。
3. 项目侧二选一：
   - 新建 `.research-session.json`，至少写 `schema`、`project_id`、`reviews_dir`；
   - 或沿用旧布局（`01-资料/reviews`），无需改动。
4. 需要领域判据时在 profile 写 `"domain": "ecg"`；项目自带领域包时把 `domains_dir` 指向项目内目录。
5. 运行 `python -m research_session domain check` 与 `python tools/check.py --quick`，两者都应通过。
6. 使用过 8.x 复核材料的项目：材料复用哈希绑定的是实现文件路径，路径已从 `scripts/` 变为 `research_session/`。用当前实现对既有输入重新生成一次材料清单并重新签发授权；历史回执、总账与原始材料保持原样，不重写。

## 回退

1. 用 8.1.1 的完整安装载荷覆盖插件目录。
2. 删除项目侧 `.research-session.json`（8.1.1 不读取它，留着也无害）。
3. 复核材料回退到升级前保存的清单与授权；不要用 9.0.0 生成的清单在 8.1.1 上重放。
4. 已写入的 9.0.0 回执按原路径保留为历史；8.1.1 读取同一格式的回执不需要迁移。

## 9.0.0 候选内迁移

- 预检按材料所在项目选择领域包，新增 `domain.source`。同名项目包整包覆盖内置包。要恢复使用内置包，将 `domains_dir` 指向项目中没有同名包的目录，重启进程并核对 `domain show` 的 `source`。
- 新脚手架使用 `<包名>-example`。单个旧 `example` 仍然有效。重名时同步改索引、定义、示例、渲染注册和检查脚本。旧脚手架用 `plt.figure(..., layout="constrained")` 创建画布，确保正式导出可读取文字范围。
- 自定义 `stages` 布局若带刻度轴，在 `trace.unit_label` 写入单位。旧模板回退时一并恢复同版的领域包和导出器。清单字段和检查规则见[领域包契约](domains.md)。

## 兼容边界

- `scripts/*.py` 仍可直接执行，参数与输出保持不变；新代码请用 `python -m research_session`。
- 回执写入格式统一为 `research-session/review` + `format: 1`；v1/v2 回执通过兼容层只读。
- 授权 v2 字段与撤销语义不变；项目 profile 只影响路径与领域选择，不改变授权判定。
- `assets/profile.template.json` 是复现治理 profile（`rigorous-paper-reproduction/v1`），与 `.research-session.json` 不是同一个东西。
