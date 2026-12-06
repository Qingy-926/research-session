# Figure input contracts

## Medical results

Run `python medical_figure.py figure_spec.json bundle` using the installed skill's `scripts/` directory. Provide UTF-8 CSV and a JSON object. The spec stays with the analysis, in its controlled location. The renderer reads finished analytical outputs and checks their shape and provenance. It renders the supplied coordinates in row order. Generate pairs, bins, thresholds, intervals and normalization in the analysis workflow.

| Field | Contract |
|---|---|
| Root | `version: 1`, `panels` (1–8), optional `columns` and `width_in` (default 6.5). |
| Panel | `kind`, optional `title`, `axes` with `x`, `y`, `x_unit`, `y_unit` (`1` for dimensionless). |
| `source` | `table` points to the plotting CSV, relative to the spec or absolute in the controlled environment. `sha256` is the CSV digest. `id` and `result_id` are portable logical identifiers that resolve in project evidence. `command` is the analysis invocation with portable paths or placeholders. `classification` is `restricted`, `aggregate`, or `deidentified`. |
| `analysis` | `population`, `denominator`, `exclusions` (write `none` when none), and `interval`. The latter has `status` of `shown`, `not_shown` or `not_applicable`. For `shown`, include `level` as an open-unit fraction, `method` and `source`, and supply `lower,upper` CSV columns. |

| Panel kinds | `analysis` fields in addition to the common fields |
|---|---|
| `sensor-timeseries`, `sensor-calibration`, `sensor-drift`, `sensor-repeatability` | `participant`, `device`, `time`, `time_basis`, `calibration`, `grouping`, `repeated_measure`, `aggregation`. Identify grouping levels and what a row represents. Keep the mapping to acquisition IDs inside the controlled environment. |
| `bland-altman` | `pair_unit`, `pairing_rule`, `difference` direction, `design` (`independent`, `repeated`, or `clustered`), `method`, `limits_source`, numeric `bias`, `lower`, `upper`. Give `cluster_unit` for repeated or clustered analyses. Provide pair means and differences in the CSV. |
| `roc`, `pr`, `calibration`, `confusion` | `test_set`, `observation_unit`, `positive_class`, `prevalence` (fraction), `prevalence_denominator` (positive integer), `averaging`, and `threshold`. Use `threshold.status: "shown"` with `value`, `rule`, `source_dataset`, and, for curves, the supplied `x,y` of the operating point. Use `not_shown` for curves with an omitted threshold and `not_applicable` where no scalar threshold applies. |
| `calibration` / `confusion` | Calibration adds `binning` and uses precomputed bin coordinates. Confusion adds ordered `labels`, `normalization` with denominator, and one value for each ordered `actual,predicted` combination. A confusion matrix requires threshold provenance or `not_applicable` with the decision `rule`. |

The coordinate CSV header is `x,y` with optional `series`, plus `lower,upper` if intervals are shown. A confusion CSV uses `actual,predicted,value`. Each support table contains only display fields. See `tests/test_medical_figure.py` for runnable fixtures.

The default bundle contains `figure.svg`, `figure.pdf` and `sources.json`. The manifest keeps logical IDs, input and output hashes and rebuild commands. Keep private paths, identifiers and absolute participant times out of labels, commands and shareable exports. Use `--share` only with a reviewed shareable display table and a `source.approval` reference for every panel. A restricted panel can only be rendered for controlled use. Use `--include-tables` to include the explicitly approved aggregate or deidentified display tables. Review actual labels, vector geometry and metadata for disclosure before distributing, including low-count cells and rare traces. The command validates declared fields and known path/date patterns. Verify deidentification and approval against project records.

## Editable diagrams

Run `python research_diagram.py diagram.json bundle` with optional Matplotlib and python-pptx. Write the layout from project methods/code or transcribe visible content from a clear reference image. Use compact labels and a consistent reading direction. Record the basis for each node. Account for omitted or unresolved details in the figure delivery record.

```json
{
  "width_in": 6.5,
  "height_in": 1.5,
  "nodes": [
    {"id":"input","label":"Acquire signal","box":[0.2,0.4,2.0,0.6],"role":"input","source":"Methods 2.1"},
    {"id":"qc","label":"Check signal quality","box":[3.6,0.4,2.2,0.6],"role":"decision","source":"Methods 2.2"}
  ],
  "edges": [
    {"from":"input","to":"qc","from_side":"right","to_side":"left","label":"Signal"}
  ]
}
```

Boxes are `[left, top, width, height]` in inches at final placement size. Roles are `input`, `process`, `decision` or `output`. Use `status: "uncertain"` on unreadable nodes. Give each edge a `source` locator when reconstructing a method. Use optional `panels` entries with `id`, `label` and `box` to group stages or panels, and a top-level `caption` for the export record and slide notes.

Connect on `top`, `left`, `bottom` or `right`. Use `route: "elbow"` between facing sides across an open gap for offset nodes. Leave room for branch labels and arrange paths away from unrelated nodes. Move a node in a PowerPoint copy, save and reopen, and inspect attachment and route. Keep SVG with live text as the vector editing source and use PDF as a print export. Rebuild both from the modified JSON when the layout changes.
