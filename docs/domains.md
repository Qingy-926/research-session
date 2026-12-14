# Domain packs

A domain pack is how the plugin accumulates reusable domain capability without
baking one project's layout or results into the core.

## Two roots

Packs are discovered from two places, project first:

1. `<project>/<domains_dir>` (default `domains`), so a project can grow its own
   domain capability without touching the plugin tree;
2. the plugin's shipped `domains/` directory.

A project pack with the same name shadows the shipped one. `domain list` reports
the resolved `source` (`project` or `plugin`) so a shadow never goes unnoticed.

`review preflight` resolves the profile relative to the review material and
reports `domain.source`. Figure and domain commands prefer the nearest ancestor
profile. Only when no profile exists do they look for the nearest `domains/`
containing a manifest. An invalid explicit directory produces an error.

The project pack replaces the entire shipped pack of the same name. There is
no field inheritance. Core templates work without optional manifests.
The two legacy figure imports still refer to the shipped renderer for one
compatibility cycle.

## Layout

```text
domains/
  <name>/
    manifest.json     # schema, name, version, requires, description, codeowners,
                      # documentation, review, renderer, templates, examples, checks
    review.md         # domain criteria: leakage, grouping, operating points, claim levels
    render/           # optional renderer entry named by manifest "renderer"
    templates/        # optional figure templates (index.json + definitions)
    examples/         # optional de-identified examples
    checks/           # optional mechanical checks, run explicitly by the caller
```

The project profile selects a pack:

```json
{
  "schema": "research-session/project/v1",
  "project_id": "my-paper",
  "reviews_dir": ".research-session/reviews",
  "domains_dir": "domains",
  "domain": "ecg"
}
```

`domains_dir` is optional and defaults to `domains`. It must be a project-relative
path: absolute paths and `..` are rejected.

Do not confuse this project profile with the reproduction profile
`assets/profile.template.json` (`rigorous-paper-reproduction/v1`), which describes
a frozen reproduction protocol for `repro` commands.

## Manifest fields

| Field | Required | Meaning |
|---|---|---|
| `schema` | yes | `research-session/domain/v1` |
| `name` | yes | Must equal the directory name, lowercase letters/digits/hyphens |
| `version` | yes | `x.y.z` |
| `requires` | no | `>=9.0.0` or `9.0.0` for a minimum, `==9.0.0` for an exact core version |
| `description` | yes | One line, shown by `domain list` and `figure list --all` |
| `review` | yes | Review criteria file, loaded only when the profile names this pack |
| `codeowners` | no | List of nonempty owner strings |
| `documentation` | no | Existing pack-relative file or HTTP(S) URL |
| `renderer` | no | Relative entry module exposing `RENDERERS` |
| `panel_renderer` | no | Shipped-only Python module for legacy unqualified panel specs |
| `templates` | no | Template indexes; names must be unique across installed packs |
| `examples` | no | De-identified example specs |
| `checks` | no | Mechanical checks; the core never runs them implicitly |

## Panel exports

The [medical pack](../domains/medical/review.md) owns validation, rendering, sharing
and the allowed output names for unqualified `panels` specs. These predate domain
selection. Both the legacy command and unified CLI use the single shipped panel
renderer, never a project override. Project templates and review criteria retain
project-first lookup. Template and diagram specs take precedence over `panels`.

The module provides `main`, `build_bundle` and `bundle_outputs`. It requires no
template index. The core checks file digests and vector text. Without this pack,
panel operations fail explicitly while core templates and diagrams remain available.

## Commands

```bash
python -m research_session domain list
python -m research_session domain show ecg
python -m research_session domain check                # static audit of every pack
python -m research_session domain check ecg --run-checks
python -m research_session figure list templates --all
python -m research_session figure list templates --domain ecg
```

`domain check` runs the same static audit as `tools/check_domains.py`; the tool
additionally loads each renderer to compare declared templates against
`RENDERERS` and verify that each value is callable. `--run-checks` executes
declared checks for valid packs in their pack directories. A nonzero script
exit fails the command and appears in its report. `domain check` exits 2 on
failure. The repository tool exits 1.

`tools/check.py` runs the static audit on every gate; `--run-checks` stays an
explicit choice because a check may be slow.

## Creating a pack

```bash
python tools/new_domain.py my-domain --description "What this domain reviews"
python tools/new_domain.py my-domain --description "..." --with-renderer
```

The first form creates review criteria only, which is a valid pack: a domain that
adds judgment but no figures. The second adds a runnable example template,
renderer and check. The template name is `<pack>-example` so several new
packs can coexist. Render the generated example with
`python -m research_session figure render domains/my-domain/examples/example.json my-export`.

## Accumulating a pack after a project

1. Separate project-specific artifacts (dataset names, result tables, receipts)
   from domain-general lessons.
2. Put recurring review risks in `review.md`.
3. Put recurring figures in `templates/`, with de-identified examples.
4. Put their drawing code in `render/` and register the templates in
   `RENDERERS`; the core stays free of their names.
5. Put mechanical checks in `checks/` with a minimal test. The core never runs
   them implicitly; `domain check --run-checks` runs them on request.
6. Bump `manifest.json` (`version`, and `requires` if the pack needs a newer
   core), run `python tools/check_domains.py --run-checks`, `python evals/run.py`
   and the domain tests.

A pack must not contain project numbers, absolute paths, real results or project
conclusions; `tests/test_domain_packs.py` enforces this for every installed pack.

## Renderer contract

`manifest.json` may name a relative `"renderer": "render/__init__.py"`. The
figure registry loads that module on demand; the core never imports it directly.

- `RENDERERS`: maps template names to `render(spec, style, ctx)`, returning
  `(matplotlib_figure, meta)` with at least `width_in` and `height_in`.
- `ctx` carries the shared readers and helpers: `read_csv`, `series_values`,
  `text`, `real`, `obj`, `choice`, `template_defaults`, `render_roc`,
  `compact_plot` and `compact_data_axes`.
- Optional declarations: `GRID_CHECK` (run the grid/text check),
  `PLOT_TEMPLATES` (native chart PPTX), `COMPACT_FONTS` (panel font metadata),
  `NAME_FALLBACK` (input keys fall back to a basename) and
  `input_paths(spec)` (input tables recorded in `figure-spec.json`).

An index entry supplies `name`, `label` and a `definition` file relative to
the index directory. Its JSON object has the same `name` and a `defaults`
object. Names must be unique across all effective indexes, including core.
`RENDERERS` and the indexes must declare the same names.

Discovery reads manifests and indexes afresh. Dispatch imports only the owner
of the requested template. A renderer and its relative imports are cached by
resolved entry path and pack version. Restart a long-lived process after
editing renderer code in place, or bump the pack version.

## Gallery previews

A gallery row names a template, a relative PNG and a relative JSON spec. Rebuilds
use those rows, not every JSON example. Duplicate output names across core and
domain galleries are errors.

Each preview directory also holds `repro.json`, a SHA-256 record of its PNGs.
Gallery rows, disk files and manifest entries must match exactly within each
directory. Each filename is the lowercase template name followed by `.png`.
`tools/package_release.py` refuses a release when a preview, its hash or the
manifest disagree. Rebuild with
`python -m references.templates.examples.build_gallery_previews <new-dir>` and
compare the produced `repro.json`; the repository stores hashes instead of a
second copy of the bytes.
