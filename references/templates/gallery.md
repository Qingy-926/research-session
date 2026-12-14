# 科研图件模板图库

预览为 600 dpi PNG，由示例 spec 原生渲染，保留各图物理尺寸和比例，不做校样、不放大；[`previews/repro.json`](previews/repro.json) 记录同一次渲染的 SHA-256，供重建比对。

ECG 专用模板（`ecg-waveform`、`ecg-stacked`、`ecg-fiducials`、`ecg-baseline`）及生物识别指标模板（`threshold-sweep`、`eer-series`、`eer-bars`、`matrix`、`auth-flow`、`cnn-2d`）属于 `ecg` 领域包：定义、示例与说明见 [`domains/ecg/templates/gallery.md`](../../domains/ecg/templates/gallery.md)。本图库只列核心通用模板。

下表为演示用例。重建预览时 `flow` 使用 `--style compact`，其余使用 spec 中的样式。

| 模板 | 预览 | 示例 spec | 替换什么 |
| --- | --- | --- | --- |
| `flow` | ![流程与架构图](previews/flow.png) | [JSON](examples/workflow-digits.json) | 节点、分组、连线 |
| `roc` | ![ROC / EER 曲线](previews/roc.png) | [JSON](examples/roc.json) | `fpr,tpr`、可选工作点 |

列出领域模板用 `python -m research_session figure list templates --all`，单个包用 `--domain <name>`。

## 出图

从插件源码根目录运行；每次用一个不存在的输出目录。CSV 路径相对于 spec 所在目录。

```powershell
python -X utf8 -m research_session figure list templates
python -X utf8 -m research_session figure list templates --all
python -X utf8 -m research_session figure render references/templates/examples/workflow-digits.json workflow-export --style nature
python -X utf8 -m research_session figure render domains/ecg/examples/ecg-gallery/cnn-2d.json cnn-2d-export --pptx
python -X utf8 -m research_session figure check cnn-2d-export --json
```

领域模板的输入口径、降级规则与例外写在所属领域包的 `templates/gallery.md` 中；核心只保证通用的哈希、跨格式与灰度检查。

新增模板的 `figure-spec.json` 还记录 PDF、SVG、PNG 的 SHA-256；`check` 会报告缺失或变动。出图后结合 `figure-check.json` 目视检查，再核对科学口径。

`--pptx` 为核心模板和声明了原生图表的领域模板生成可编辑 PowerPoint，固定 `compact` 流程图和旧掩膜 `matrix` 版式除外。`check` 对照来源核对数据、文字与几何。图内刻度和注释可能是独立对象，改数后跨格式同步须从源重出。见[一致性口径与例外](../scientific-figures.md#cross-format-checks-and-edit-limits)。

指标图交付要求 `grayscale_grid_text` 通过，并目视核对四种格式的灰度可读性。渲染时检查可见网格笔画是否穿过图例或标注的文字框，浅色网格同样计入。`check` 在输出哈希一致时沿用该结果。曲线对比、标记、斜线填充和字体仍需图面复核。ROC 和 EER 保留浅色横网格，图例位于绘图区下方，ROC 的工作点和 EER 点通过图例符号标明。

用 `python -X utf8 -m references.templates.examples.build_gallery_previews gallery-repro-export` 在新目录重建合成预览（含领域包模板）；输出目录会写入 `repro.json`，与 [`previews/repro.json`](previews/repro.json) 比对 SHA-256 即可确认重跑一致。
