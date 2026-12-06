# 科研图件模板图库 v3

预览分两类：

- `previews/`：11 张 `Real` 来自 PTB-XL、ECG-ID 和 Project-028 G-rev4；1 张 `Schematic` 是架构示意。均直接复制原生 600 dpi PNG，不用校样、不放大。主图不是模板默认输出，也不新增论文结果。
- [`previews/repro/`](previews/repro/)：12 张独立复现预览，仅用于测试和复现。由 `build_gallery_previews.py` 从示例 spec 原生渲染为 600 dpi PNG；保留各图的物理尺寸和比例，窄栏图不拉伸到通栏。`cnn-2d` 是示意参数复现，其余为 **Synthetic repro**。

下表链接的示例 spec 属于 **Synthetic repro**（`cnn-2d` 是使用示意参数的架构 spec，不含样本）；样式写在各自 spec 内。九种 ECG 相关模板示范 `journal-classic`（Times 系列、至少 8 pt、600 dpi PNG）。

| 模板 | 预览 | 类型 | 示例 spec | 替换什么 |
| --- | --- | --- | --- | --- |
| `flow` | ![真实 PTB rev4 工作流](previews/flow.png) | Real | [JSON](examples/workflow-digits.json) | 节点、分组、连线；[紧凑 Digits 复现示例](previews/repro/flow.png) |
| `ecg-waveform` | ![真实 PTB 单记录波形](previews/ecg-waveform.png) | Real | [JSON](examples/ecg-waveform.json) | 校准波形和 R 峰位置 |
| `roc` | ![真实开集阈值 tradeoff](previews/roc.png) | Real | [JSON](examples/roc.json) | `fpr,tpr`、可选工作点 |
| `ecg-stacked` | ![真实多记录叠放](previews/ecg-stacked.png) | Real | [JSON](examples/ecg-gallery/ecg-stacked.json) | 面板标签、波形 CSV、可选峰线 CSV |
| `ecg-fiducials` | ![真实 P Q R S T 标记](previews/ecg-fiducials.png) | Real | [JSON](examples/ecg-gallery/ecg-fiducials.json) | 波形、标记位置、标记类型 |
| `ecg-baseline` | ![真实去基线三面板](previews/ecg-baseline.png) | Real | [JSON](examples/ecg-gallery/ecg-baseline.json) | 原始、基线、差值三条曲线 |
| `threshold-sweep` | ![真实开集阈值扫描](previews/threshold-sweep.png) | Real | [JSON](examples/ecg-gallery/threshold-sweep.json) | 各方法的 FPIR 和 1 − FNIR 数据表 |
| `eer-series` | ![真实 EER 折线](previews/eer-series.png) | Real | [JSON](examples/ecg-gallery/eer-series.json) | 有序数值横轴、各方法 EER 列 |
| `eer-bars` | ![真实 EER 分组柱状](previews/eer-bars.png) | Real | [JSON](examples/ecg-gallery/eer-bars.json) | 组名、各方法 EER 列 |
| `matrix` | ![真实 ECG 段与 3×3 卷积核热图](previews/matrix.png) | Real | [JSON](examples/ecg-gallery/matrix.json) | 波形窗口、卷积核权重、响应值；[复现示例](previews/repro/matrix.png) |
| `auth-flow` | ![真实 ECG-ID 波形与认证流程](previews/auth-flow.png) | Real | [JSON](examples/ecg-gallery/auth-flow.json) | 阶段、短文本或波形 CSV；[复现示例](previews/repro/auth-flow.png) |
| `cnn-2d` | ![二维 CNN 架构示意](previews/cnn-2d.png) | Schematic | [JSON](examples/ecg-gallery/cnn-2d.json) | 层组、示意参数、说明 |

## 真实预览来源

- PTB-XL / ECG-ID 图件：`04-验证/20261206__figure-skill-v1/20261206__real-ecg-classic/README.md`
- PTB G-rev4 workflow：`04-验证/20261206__figure-skill-v1/20261206__ptb-rev4-workflow/README.md`
- 12 张主图的原生导出文件、尺寸和 SHA-256 对照：`04-验证/20261206__figure-skill-v1/20261206__gallery-native-previews/README.md`（项目验证目录，不随技能分发）。
- `roc` 预览是开集 FPIR 与 1 − FNIR 的 tradeoff，不是 closed-set ROC，也不计算 AUC；`threshold-sweep` 同口径。
- `auth-flow` 的前两框为同一段 ECG-ID 导联 I 的原始和去基线信号。后两框是方法说明，并不展示认证结果。
- `matrix` 左侧是 1.5 秒真实 ECG，中心线标记所选窗口。中间是 3×3 卷积核热图，右侧是声明值构成的响应条。热图权重和响应均为示意值。论文使用时须在正文或图注标明，并按真实权重替换 spec。旧的二值掩膜版式仍可由 `signal` + `cells` 表示。
- `cnn-2d` 重绘已发表的架构。池化尺寸 32/16/8 和全连接层 256 units 是示意值，不是 `11.pdf` Table 3 的 112/56/28 和 1024 units。论文使用时注明 “Adapted from Hammad et al. (2019), Fig. 14 and Table 3” (`11.pdf`)。

## 出图

从插件源码根目录运行；每次用一个不存在的输出目录。CSV 路径相对于 spec 所在目录。

```powershell
python -X utf8 skills/research-session/scripts/figure.py list templates
python -X utf8 skills/research-session/scripts/figure.py render skills/research-session/templates/examples/ecg-gallery/ecg-stacked.json ecg-stacked-export
python -X utf8 skills/research-session/scripts/figure.py render skills/research-session/templates/examples/ecg-gallery/cnn-2d.json cnn-2d-export --pptx
python -X utf8 skills/research-session/scripts/figure.py check ecg-stacked-export --json
```

- ECG 数据用 `time_s,amplitude_mV`，时间严格递增。标记表用 `sample,label,kind,dx_pt,dy_pt`，`sample` 是该 CSV 中从 0 开始的数据行号。`line` 画竖线，`marked` 画圆点，`estimated` 画空心方块。标记来源要由作者说明。
- `ecg-baseline` 的三张输入表使用完全相同的时间采样。模板不估计基线，也不计算差值。
- `threshold-sweep` 沿用 `fpr,tpr` 列名，两列依次表示 FPIR 和 1 − FNIR，须为非降的 `[0,1]` 比例；它不画机会线、不标 EER，也不计算 AUC。
- EER 表指定 `csv`、横轴列 `x`、系列 `series`（`column` 与 `label`）和 `input_unit`（`fraction` 或 `percent`）。纵轴总是百分数；模板不算 EER，不跨折或跨组汇总。
- `auth-flow` 和 `cnn-2d` 依据 `stages` 顺序排版，`weight` 调整相对框宽。`auth-flow` 默认 `normalize: true`，图内标 `normalized`，不显示 mV。真实波形用 `normalize: false`，每框 CSV 必须有相同时间采样；共用可选 `ylim` 或由所有波形计算的范围，并标 mV。CNN 的参数照 spec 绘制。
- `matrix` 不带 `signal` 时仍支持原来的 `cells` 和零起始 `highlights`。带 `signal` 时用 `csv`、零起始 `window_start`、两个升序 `thresholds_mV`，可选 `view`（上下文波形的零起始首尾行，含端点；时间沿用 CSV）。放大图以中间样本为 0 ms。连续三个样本映射为列，幅度由高到低分成三行（`≥ 上界`、`[下界, 上界)`、`< 下界`）；与 `cells` 二值掩膜逐项相乘求和，不翻核。

新增九种模板的 `figure-spec.json` 还记录 PDF、SVG、PNG 的 SHA-256；`check` 会报告缺失或变动。出图后结合 `figure-check.json` 目视检查，再核对科学口径。

`--pptx` 为本库 12 个模板生成可编辑 PowerPoint，固定 `compact` 流程图和旧掩膜 `matrix` 版式除外。ECG、ROC、扫描阶梯和 EER 使用原生图表；`check` 对照来源核对数据、文字与几何。图内刻度和注释可能是独立对象，改数后跨格式同步须从源重出。见[一致性口径与例外](../references/scientific-figures.md#cross-format-checks-and-edit-limits)。

八类 ECG 和指标图的交付要求 `grayscale_grid_text` 通过，并目视核对四种格式的灰度可读性。渲染时检查可见网格笔画是否穿过图例或标注的文字框，浅色网格同样计入。`check` 在输出哈希一致时沿用该结果。曲线对比、标记、斜线填充和字体仍需图面复核。ECG 保留校准刻度及显式峰位线，绘图区无网格。旧字段 `ecg_grid` 选择面板的校准刻度间距。ROC 和 EER 保留浅色横网格，图例位于绘图区下方，ROC 的工作点和 EER 点通过图例符号标明。

图库的合成复现预览可重建到任意新目录，例如 `python -X utf8 skills/research-session/templates/examples/build_gallery_previews.py gallery-repro-export`；`previews/repro/` 是当前保留的合成预览副本。真实预览从 `04-验证` 的真实图件复制，不由该脚本生成。
