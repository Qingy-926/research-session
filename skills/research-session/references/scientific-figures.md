# Scientific figure production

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
| Workflow, architecture, acquisition and decisions | Use an editable SVG or vector diagram. Build from the method or implementation. Use a stage grid, explicit tensor dimensions or signal samples, orthogonal routes, labeled branches and a consistent reading direction. Keep a diagram source that can rebuild the export. |
| Microscopy, photographs and imaging montages | Start with original acquisition files, orientation and calibration. Match intensity scaling where compared, mark ROI and insets, include a real scale bar and retain acquisition/crop provenance. |
| Geometries, skeletons and surfaces | Use coordinates, a reconstruction or a declared simulation. Record coordinate frame, equal aspect when meaningful, viewpoint and color quantity. Use multipanel projections if occlusion hides the evidence. |
| Conceptual illustration | Draw a vector schematic first. If a conceptual asset needs image generation, use the host's configured `image-route` when available. Retain the output, prompt, source inputs, and observable route/model information. Label it as illustrative where needed. Overlay scientific labels and edges in editable vectors. Empirical imagery, curves, traces, measurements and statistical marks come from their real sources. |

## Deliver and inspect

- Deliver an editable SVG or native editor file with selectable text and separate panel, data-mark and diagram objects. Name or group related objects; retain raster source only for acquired imagery or illustrative assets, with labels, scale bars and arrows as vectors. Keep the input data, script or diagram source, rebuild command, and figure-to-source mapping.
- Open an editable copy in the target editor. Change a label and move a separate mark or node, save and reopen. In PowerPoint check the endpoints stay attached to their nodes. If only structural editability can be checked, report that scope. With a Word picture supply the separate editor file. For in-document editing use native charts or shapes and verify the requested edits in Word.
- Export at final physical width; use vector PDF where allowed and raster at the venue's effective DPI (pixel width divided by placed width in inches). Set fonts explicitly. In Word, embed the vector with a high-resolution fallback, disable picture compression, and inspect Word's PDF.
- Check caption IDs, units, denominators, intervals and illustrative/acquired status against the source. Inspect the export and manuscript at column size in color and grayscale for clipping, substituted glyphs, overlaps and color-only encodings. Fix the source and render again.
