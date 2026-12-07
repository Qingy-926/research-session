# Scientific figure production

## Choose a style and template

Start with the shared entry instead of copying font sizes, colors or coordinates into a new script.

```bash
python figure.py list styles
python figure.py list templates
python figure.py preview workflow.json preview-v1 --style nature
python figure.py render workflow-r2.json export-v2 --style nature
python figure.py render workflow-r2.json export-v2 --style nature --pptx
python figure.py check export-v2
```

Start from the user's one-sentence brief and available sources. Recommend a format and final size: an existing template for a matching graphic, the medical panel contract for analyzed medical data, or a custom diagram layout for native PowerPoint editing. Draft the structured spec for the user. Show the local `preview.png`, take feedback in plain language, update the spec, and preview in a new directory. Use that same revised spec for export. Do not ask the user to edit JSON for routine layout or label changes. Keep the spec and permitted sources with the handoff; do not copy restricted inputs into a shared folder.

| Style | Intended placement |
|---|---|
| `ieee` | IEEE Transactions double column, 7.16 in |
| `nature` | Nature single or double column, 7.09 in, 5–7 pt text |
| `thesis` | Thesis body, 6.3 in, Times/SimSun, wider text boxes |
| `slides` | Group-meeting slides, 10 in, larger type |
| `compact` | Four-stage paired workflow, ECG waveform and ROC; Georgia headings and Arial body |
| `journal-classic` | Times-family ECG, metrics and diagram templates, 8 pt minimum, 600 dpi PNG |

| Template | Use |
|---|---|
| `flow` | Staged workflow, architecture, decisions, image grids, orthogonal arrows |
| `ecg-waveform` / `ecg-stacked` / `ecg-fiducials` / `ecg-baseline` | ECG traces, stacked records, P/QRS/T marks, baseline panels |
| `roc` / `threshold-sweep` / `eer-series` / `eer-bars` | ROC or open-set tradeoff, threshold sweeps, EER series/bars |
| `matrix` / `auth-flow` / `cnn-2d` | Kernel or mask heatmap, authentication flow, CNN schematic |

The [template gallery](../templates/gallery.md) registers 12 templates with previews and runnable examples.

A template spec names the template, style, columns or data, and nodes or series. Example specs live in `templates/examples/`. The renderer writes PDF, SVG and PNG plus `figure-spec.json` (style, spec and input hashes, rebuild command) and `figure-check.json` (font size, text bounds and overlap, embedded PDF fonts, effective DPI, grayscale palette). An output directory is never overwritten; `check` re-runs the static checks, and `check --write` refreshes only `figure-check.json`.

`--pptx` adds a one-slide `<stem>.pptx` for every template in the gallery, except the fixed `compact` flow and legacy mask `matrix`. Curves, reference lines and point markers use native XY charts; `eer-bars` uses native clustered columns. The threshold sweep writes horizontal and vertical step vertices explicitly. ECG baseline panels retain the same sample times, horizontal scale and plot width. Boxes, connectors, axis labels, legends and annotations remain editable slide objects. The flag does not change the PDF/SVG/PNG output. It requires `python-pptx` and `openpyxl`.

### Cross-format checks and edit limits

The same render records a source baseline in `figure-spec.json`. `check` reads the saved PPTX against that baseline and reports separate data, text, geometry and file-integrity results. It reports the specific mismatch even if the PPTX hash also changed. Rerender older bundles without a parity baseline.

| Check | What it verifies |
|---|---|
| `pptx_data` | Exact chart cache values and categories in order, corresponding workbook cells, declared axis limits, and data coordinates of markers and reference lines. EER uses the plotted percent units; the threshold sweep contains repeated vertices to encode the steps. |
| `pptx_text` | Editable text matches the plotted wording, including axis titles, units, ticks and notes. Text is checked against the selected style's font floor (`journal-classic`: 8 pt). |
| `pptx_geometry` | Slide size, declared panels, node outlines, chart frames and plot rectangles within 1 pt; plot rectangles stay inside their frames; connectors reference the intended outlines and attachment sites. |
| `output_integrity` | The saved PDF, SVG, PNG and PPTX match the output hashes from the same render. |
| `pptx_render_review` | The automated check does not run the Office renderer. Inspect in PowerPoint for clipping, overlaps, font substitution and grayscale legibility. PDF font embedding, SVG text and PNG DPI remain separate checks. |

For formal template delivery, agree on samples, placement size and the review environment before rendering. Inspect the four exports at placement size and review the PPTX in PowerPoint, including color and grayscale. Retain the bundle and a JSON sign-off: `status: "pass"`, `reviewer`, `environment` (include app/version and target size), the exact `output_sha256` map from `figure-spec.json`, and `baseline_sha256` mapping `figure-spec.json` and `figure-check.json` to their retained byte hashes. Set `capture` to the screenshot or equivalent review record (relative to the sign-off or absolute), and record its `capture_sha256`. Then run `python figure.py check <bundle> --delivery-review <sign-off.json> --json`. This read-only gate requires all four formats, a parity baseline, passing static checks (including `grayscale_grid_text` where applicable), and a sign-off matching the retained bytes. An ordinary `check` does not establish visual acceptance. A palette advisory remains visible; a failed check or missing required check blocks delivery. Each report lists its applicable exceptions in `pptx_exceptions`:

| Exception | Allowed difference and reason |
|---|---|
| `font_metrics` | Office and the PDF renderer can wrap or space glyphs differently. Wording, minimum size and readable fit are still required. |
| `native_chart_paint` | Office paints dashes, markers, hatch and column spacing differently. In `matrix`, describe the outlined white PowerPoint columns for `High`/`Low` as the non-peak groups; their PDF/PNG counterparts use solid gray. Series values, order and declared plot bounds still have to match. |
| `matrix_window` | Two editable boundary series replace the shaded band. Both edges and the center must match the exported time coordinates. |
| `plot_labels` | Axes, ticks, legends and annotations are independent slide objects so the export can preserve the source labels and positions. They are not linked to worksheet values. |
| `auth_trace_labels` | `auth-flow` waveform scales, `mV` and duration are drawn separately from the native chart to retain the source layout. They are not linked to worksheet values. |

**After editing data, render a new bundle for delivery.** State in the handoff which labels are independent of the workbook, and use the embedded workbook for presentation-only edits on a copy. The worksheet and chart cache can update together while PDF/SVG/PNG, manual labels, annotation positions, and derived values such as AUC remain unchanged. Edit the source spec or table, export all four formats into a new directory, and rerun the delivery gate; do not refresh hashes or replace the baseline to bless an edited slide. Keep patient-level traces and their embedded workbooks in the controlled environment.

`compact` is a fixed, print-tuned `flow` layout: it requires exactly two development views, one baseline, one decision, two training arms and two evaluation rows, and it rejects longer labels or other topologies. Use `ieee`, `nature` or `thesis` for general flow specs.

`preview` and `render` accept the existing specs: `template` selects the template renderer; native diagram layouts declare `nodes` and `edges`; medical specs declare `panels`. `--style` applies only to templates. `preview` writes one PNG at 144 dpi, without a delivery bundle. A diagram preview is the vector layout, not a screenshot of PowerPoint. A medical preview remains controlled, even if it does not contain a source table. `--share` and `--include-tables` are medical `render` options and still require approval.

Native diagrams always export PowerPoint shapes, text and attached connectors alongside PDF/SVG; they do not need `--pptx`. Medical panels reject `--pptx`; use their PDF/SVG bundle. The older `research_diagram.py` and `medical_figure.py` commands remain valid. Run `python figure.py check <bundle>` after export. For a medical or editable diagram bundle it checks the declared output hashes, SVG text and PDF font programs. Inspect layout at placement size and test PowerPoint edits on a separate copy.

## Choose the input path

- **Project methods or code.** Extract stages, branches, and relationships with source locations. Draw a panel layout around the idea the figure must explain. Use [editable diagrams](figure-inputs.md#editable-diagrams) for a PowerPoint source and vector exports.
- **Reference process or architecture image.** Transcribe clear nodes and connectors into that same layout. Mark ambiguous nodes as uncertain and list unresolved links. Redraw statistical figures from verified data.
- **Analyzed medical data.** Use the [medical figure input contract](figure-inputs.md#medical-results) for sensor panels, Bland–Altman, ROC/PR, calibration, and confusion matrices. Render the declared estimates, intervals, limits and thresholds. Send missing statistics back to the analysis step. Keep patient-level inputs and identifying geometry in the controlled environment.
- **Individual binomial proportions.** Continue using `research_figure.py` with a `label,successes,total` CSV for marginal Wilson intervals. Use project analysis outputs for paired, repeated or clustered designs.
- **ECG-InterpBench Fig. 2.** When the project explicitly selects the upstream six-model semantic accessibility atlas and has matching aggregate tables, run `ecg_interpbench_figure.py` with the contract below. See the [original figure](https://arxiv.org/pdf/2607.27404#page=4) at manuscript width.

## ECG-InterpBench Fig. 2

The pinned renderer preserves the six heatmaps, shared color scale, model intervals, concept-family panel, and original Arial style. Use the [upstream manuscript tree](https://github.com/JayDuan123/2027-kdd-ECG-InterpBench/tree/de4e19d9ee8786eadef9d6530a01d585f933e8fc/paper) for the original embedded PDF and caption placement. The public checkout contains the finished figure. Rebuilding its empirical values requires the original analysis tables.

```bash
python ecg_interpbench_figure.py figure-spec.json new-output --arial-dir "<directory containing Arial faces>"
```

Use NumPy, pandas and Matplotlib, and supply the four Arial faces named in the upstream `paper_figure_style.py`. Set `version` to `1`. In `analysis`, describe `test_set`, `observation_unit`, `denominator`, `exclusions`, and `interval_source`. Declare `family_aggregation` as `unweighted_mean` and `display_peak` as `per_model_grid_max` only when those conventions match the reviewed analysis. The upstream code takes the concept means and marks each model's highest grid cell solely for display. Scientific selection, interval estimation and threshold selection belong to the analysis step.

For each entry under `sources`, provide `table` (path relative to the spec or a controlled absolute path), byte `sha256`, `result_id`, portable generating `command`, `classification: aggregate`, and the existing sharing `approval` ID. Use only these CSV headers.

| Source | Columns |
|---|---|
| `surface` | `model,relative_depth,expansion_E,test_semantic_alignment_mean` |
| `model_profiles` | `model,metric,observed_common_scale_auc,ci_low,ci_high` |
| `concept_profiles` | `model,concept,observed_common_scale_auc_abs_correlation` |

Use the six upstream models, a common complete depth/expansion grid, one `semantic_alignment` profile per model, and the same set of registered concepts per model. The new folder contains PDF, 300 DPI PNG, and a provenance record with hashes and the rebuild command. The spec and CSVs remain in the input location. For an editable research source retain the spec, permitted aggregate inputs and pinned renderer. For separate native editing of workflow figures use the editable diagram route.

## Plan the panels around the research question

1. Select the comparison, mechanism, or procedure the figure needs to explain. Inspect the target journal's current figure instructions and one comparable published example. Record final width, panel labels, smallest readable text, permitted formats and raster resolution. Published layouts guide visual hierarchy. The author template governs submission.
2. Sketch the panel order and map each visual mark to a source. Record units, experimental unit, denominator, normalization, filtering, orientation, uncertainty method and control. Declare exploratory additions in the caption or text.
3. Use a standard plotting or diagram library. Develop the most demanding panel first, then compose the others at final physical width. Use nested grids for multiple scales or insets, shared axes and color limits where readings are comparable, and directly labeled differences or controls.

The [Nature Research Figure Guide](https://research-figure-guide.nature.com/figures/preparing-figures-our-specifications/) is an example of a venue-specific specification for lettering, vector text, scale bars and image resolution. Apply its exact numbers only to a compatible target venue.

| Figure family | Implementation and checks |
|---|---|
| Effect, ablation, trade-off and agreement | Matplotlib error bars or forest plots. Encode groups with marker shape plus color. For 2D trade-offs, supply independent asymmetric `xerr` and `yerr`, annotate the desired direction, and distinguish marginal intervals from a joint region. For agreement, implement the protocol's difference and limits on matched observations. |
| Learning, sensitivity, kinetics and survival | Use aligned line or step panels, with a defined uncertainty band. Label the time/iteration scale and aggregation. Use the analysis package's actual survival estimates and risk counts. |
| Distribution, paired changes and intersections | Show actual points, paired connections or counts when useful. Use box/violin plots for distributions, and UpSet for many intersections. Record the box, density and inclusion definitions and use an explicit baseline for effects. |
| ROC, PR, DET and threshold panels | Obtain curves from the analysis library. Plot the supplied coordinates and operating points. State averaging and threshold rules and prevalence for PR. Retain the threshold-source reference. |
| Confusion, heatmap, attention and embeddings | Identify axes, denominator and shared color limits with a colorbar. For paired predictions, verify identical observation IDs and labels across arms, then independently compare cell counts and class-wise differences. D3 is optional for complex SVG panels built from explicit scales and data joins. Keep transform and random state for embeddings. Use equal scales for comparable embeddings only when their coordinates support the comparison. State what an attribution map measures. |
| ECG, IMU, waveforms and spectrograms | Plot from calibrated signals or labeled simulation. Show time/frequency and amplitude units, lead or channel, preprocessing and segmentation boundaries. Use synchronized small multiples, fixed scales and a zoom inset where needed. |
| Workflow, architecture, acquisition and decisions | Group the method into named stages. Separate signals, feature paths and decisions with aligned nodes, orthogonal routes and labeled branches. Attach source locators to nodes and edges. Export the [editable diagram](figure-inputs.md#editable-diagrams) and inspect it at placement width. |
| Microscopy, photographs and imaging montages | Start with original acquisition files, orientation and calibration. Match intensity scaling where compared, mark ROI and insets, include a real scale bar and retain acquisition/crop provenance. |
| Geometries, skeletons and surfaces | Use coordinates, a reconstruction or a declared simulation. Record coordinate frame, equal aspect when meaningful, viewpoint and color quantity. Use multipanel projections if occlusion hides the evidence. |
| Mechanism, concept map and graphical abstract | Map observed and hypothesized relationships separately and label arrows by meaning. For an abstract, arrange input, method and supported result in that order. In a diagram-plus-data figure, distinguish schematics from observed marks under one caption. Use the configured `image-route` for illustration if needed and retain its prompt and route evidence. Keep scientific labels and relationships in editable vectors. |

## Deliver and inspect

- Deliver an editable SVG or native editor file with selectable text and separate panel, data-mark and diagram objects. Name or group related objects; retain raster source only for acquired imagery or illustrative assets, with labels, scale bars and arrows as vectors. Keep the input data, script or diagram source, rebuild command, and figure-to-source mapping.
- Open an editable copy in the target editor. Change a label and move a separate mark or node, save and reopen. In PowerPoint check the endpoints stay attached to their nodes. If only structural editability can be checked, report that scope. With a Word picture supply the separate editor file. For in-document editing use native charts or shapes and verify the requested edits in Word.
- Export at final physical width; use vector PDF where allowed and raster at the venue's effective DPI (pixel width divided by placed width in inches). Set fonts explicitly. In Word, embed the vector with a high-resolution fallback, disable picture compression, and inspect Word's PDF.
- Check caption IDs, units, denominators, intervals and illustrative/acquired status against the source. Inspect the export and manuscript at column size in color and grayscale for clipping, substituted glyphs, overlaps and color-only encodings. Fix the source and render again.
