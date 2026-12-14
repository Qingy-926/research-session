# ECG 图件模板

`ecg` 领域包包含 4 个 ECG 专用模板和 6 个生物识别指标/框图模板，连同示例与预览一并归属本包。核心图件库只保留通用模板；本包在项目 profile 声明 `"domain": "ecg"` 时加载。

| 模板 | 预览 | 示例 spec | 替换什么 |
| --- | --- | --- | --- |
| `ecg-waveform` | ![ECG 波形与对齐心拍](../previews/ecg-waveform.png) | [JSON](../examples/ecg-waveform.json) | 校准波形、R 峰位置、心拍窗口 |
| `ecg-stacked` | ![ECG 多记录叠放](../previews/ecg-stacked.png) | [JSON](../examples/ecg-gallery/ecg-stacked.json) | 面板标签、波形 CSV、可选峰线 CSV |
| `ecg-fiducials` | ![ECG P/QRS/T 标注](../previews/ecg-fiducials.png) | [JSON](../examples/ecg-gallery/ecg-fiducials.json) | 波形、标记位置、标记类型 |
| `ecg-baseline` | ![ECG 去基线三面板](../previews/ecg-baseline.png) | [JSON](../examples/ecg-gallery/ecg-baseline.json) | 原始、基线、差值三条曲线 |
| `threshold-sweep` | ![开集阈值扫描](../previews/threshold-sweep.png) | [JSON](../examples/ecg-gallery/threshold-sweep.json) | 各方法的 FPIR 和 1 − FNIR 数据表 |
| `eer-series` | ![EER 折线](../previews/eer-series.png) | [JSON](../examples/ecg-gallery/eer-series.json) | 有序数值横轴、各方法 EER 列 |
| `eer-bars` | ![EER 分组柱状](../previews/eer-bars.png) | [JSON](../examples/ecg-gallery/eer-bars.json) | 组名、各方法 EER 列 |
| `matrix` | ![矩阵与卷积核](../previews/matrix.png) | [JSON](../examples/ecg-gallery/matrix.json) | 波形窗口、卷积核权重、响应值 |
| `auth-flow` | ![认证流程](../previews/auth-flow.png) | [JSON](../examples/ecg-gallery/auth-flow.json) | 阶段、短文本或波形 CSV |
| `cnn-2d` | ![二维 CNN 架构](../previews/cnn-2d.png) | [JSON](../examples/ecg-gallery/cnn-2d.json) | 层组、示意参数、说明 |

示例均为合成数据，只演示版式与口径，不是任何论文或数据集的实测结果。

## 数据口径

- ECG 数据用 `time_s,amplitude_mV`，时间严格递增；`ecg-waveform` 可在 CSV 里用 `r_peak` 列显式给峰，否则按幅度阈值检测。
- 标记表用 `sample,label,kind,dx_pt,dy_pt`，`sample` 是该 CSV 中从 0 开始的数据行号。`line` 画竖线，`marked` 画圆点，`estimated` 画空心方块。标记来源要由作者说明。
- `ecg-baseline` 的三张输入表使用完全相同的时间采样。模板不估计基线，也不计算差值。
- 振幅必须有校准单位（`unit`），模板不改写原始幅值。
- `threshold-sweep` 沿用 `fpr,tpr` 列名，两列依次表示 FPIR 和 1 − FNIR，须为非降的 `[0,1]` 比例；它不画机会线、不标 EER，也不计算 AUC。
- EER 表指定 `csv`、横轴列 `x`、系列 `series`（`column` 与 `label`）和 `input_unit`（`fraction` 或 `percent`）。纵轴总是百分数；模板不算 EER，不跨折或跨组汇总。
- `auth-flow` 和 `cnn-2d` 依据 `stages` 顺序排版，`weight` 调整相对框宽；真实波形用 `normalize: false`，每框 CSV 必须有相同时间采样。
- `matrix` 不带 `signal` 时仍支持 `cells` 和零起始 `highlights`；带 `signal` 时用 `csv`、零起始 `window_start`、两个升序 `thresholds_mV`。

## 出图

从插件源码根目录运行；每次用一个不存在的输出目录。CSV 路径相对于 spec 所在目录。

```powershell
python -X utf8 -m research_session figure render domains/ecg/examples/ecg-waveform.json ecg-waveform-export
python -X utf8 -m research_session figure render domains/ecg/examples/ecg-gallery/ecg-stacked.json ecg-stacked-export
python -X utf8 -m research_session figure check ecg-stacked-export --json
```

ECG 模板交付要求 `grayscale_grid_text` 通过，并目视核对四种格式的灰度可读性；保留校准刻度及显式峰位线，绘图区不加网格。旧字段 `ecg_grid` 选择面板的校准刻度间距。模板按名称解析：`figure list templates` 默认只列核心模板，`--all` 合并各领域包，`--domain ecg` 只看本包。
