# Third-Party Notices

research-session is licensed under Apache-2.0 (see [LICENSE](LICENSE)). Adapted workflow passages retain their upstream licenses.

## Adapted workflows

| Upstream revision | Source and license | Adaptation |
|---|---|---|
| [karpathy/autoresearch](https://github.com/karpathy/autoresearch) `228791fb499afffb54b46200aca536f79142f117` | `program.md`, MIT as declared in the pinned `README.md` | [Research progression](skills/research-session/references/research-progression.md): translated and adapted the baseline, bounded comparison, logging and experiment loop to project authorization, run IDs, retention of all results and evidence-driven decisions. |
| [obra/superpowers](https://github.com/obra/superpowers) `22f0b463e7a5e579904dd6211a520321035526f7` | `skills/executing-plans/SKILL.md`, MIT | [Research progression](skills/research-session/references/research-progression.md): adapted task-level execution, evidence and immediate continuation in the open session. |
| [K-Dense-AI/scientific-agent-skills](https://github.com/K-Dense-AI/scientific-agent-skills) `4c84072e38c381581b8217a314211d24cc20a4d3` | `skills/scientific-visualization` v1.4, `SKILL.md`, `assets/publication.mplstyle`, `scripts/image_metadata.py`, MIT (`LICENSE.md`) | Adapted the print settings and figure checks. The local `research_figure.py` implements the count-table, Wilson interval and SVG object-ID logic using Matplotlib. Neither the complete prompt, style file nor metadata CLI is bundled. |
| [K-Dense-AI/scientific-agent-skills](https://github.com/K-Dense-AI/scientific-agent-skills) `4c84072e38c381581b8217a314211d24cc20a4d3` | `skills/scientific-writing` v2.3, `SKILL.md`, `scripts/check_consistency.py`, MIT (`LICENSE.md`) | Adapted the evidence outline and cross-section comparisons in `manuscript-writing.md`. Retained the local citation guard. Neither the complete prompt nor consistency CLI is bundled. |
| [JayDuan123/2027-kdd-ECG-InterpBench](https://github.com/JayDuan123/2027-kdd-ECG-InterpBench/tree/de4e19d9ee8786eadef9d6530a01d585f933e8fc) `de4e19d9ee8786eadef9d6530a01d585f933e8fc` | `scripts/make_multiscale_sae_figures.py`, `scripts/paper_figure_style.py`, and `configs/concepts.csv`, with their [MIT license](skills/research-session/upstream/ecg-interpbench/LICENSE) | Bundled byte for byte. The optional adapter invokes the upstream Fig. 2 renderer on aggregate inputs. The manuscript profile uses the upstream `paper/` build organization. Manuscript content, data, compiled figures, TeX and fonts are external. |

Kassis, T., Agarwal, V., He, Y., Patel, D., and Brueckner, A. M. (2026).
[Scientific Agent Skills: A Library of Procedural Knowledge for Research Agents](https://doi.org/10.48550/arXiv.2609.00065).
IEEE's template and graphic instructions and Nature's Research Figure Guide
are publisher references. The plugin includes a local style inventory and
links to the publisher files.

The pinned autoresearch README designates MIT. Preserve the designation and source reference. The following permission text applies to the Superpowers and Scientific Agent Skills adaptations.

MIT License

Copyright (c) 2025 Jesse Vincent

Copyright (c) 2025 K-Dense Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Referenced projects (design review only)

| Project | Pinned commit | License | How it was used |
|---|---|---|---|
| [HKUSTDial/Supervisor-Skills](https://github.com/HKUSTDial/Supervisor-Skills) | `207bc6f7a1aa107e544099c2c7cc86816fba9628` | CC BY-NC-SA 4.0 | Reviewed `idea-evaluator` evidence levels and `intro-drafter` argument checks. No text copied; no automatic scoring replaces research judgment. |
| [HaoYangJin/Research-workflow-Skill](https://github.com/HaoYangJin/Research-workflow-Skill) | `b089a37bfd9143426bf00f5cdf7eeff78db73568` | MIT | Reviewed the separation of mentor, reviewer, and mixed perspectives. No text copied; the task distinction is reimplemented as separate skills. |
| [wanshuiyin/Auto-claude-code-research-in-sleep](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep) | `341f914024d270dc5c8fa51337d1ad38829273aa` | MIT | Reviewed problem anchoring, method refinement, and claim-driven experiments in `research-refine`. The overnight unattended chain, fixed model, multi-agent loop, and scoring gates were **not** adopted. |

The progression workflow also consulted `papers-we-love/papers-we-love` (`0b33c953aae0c90e6d15c4ed41b01e76358f3c28`, topic indexes), `anthropics/skills` (`c82f95bc9d46711013adb11f692bcd915f559ce0`, writing and rendered-document QA), `d3/d3` (`7b634fc81455388e8ac4c2f7fbf79b20e16b94a8`, explicit scales), and `SakanaAI/AI-Scientist-v2` (`96bd51617cfdbb494a9fc283af00fe090edfae48`, experiment branching). Those references are not bundled. This project does not claim endorsement or affiliation.

## Runtime dependencies

The isolated trial used `anthropics/skills` `c82f95bc9d46711013adb11f692bcd915f559ce0`,
`skills/docx` (Apache-2.0, `LICENSE.txt`), for XSD checks and D3 7.9.0 (ISC)
for a reproducible SVG figure. Both are optional external tools and neither
is bundled. `skills/doc-coauthoring` was consulted without copying its text.

The core and review scripts use the Python standard library. The optional `research_figure.py` helper calls separately installed Matplotlib under its own license. pytest is used for development and testing.

The 7.8.0 authoring steps retain the adaptations above. The medical display contract
and editable diagram generator are implemented here. The generators use external
Matplotlib and the diagram generator also uses external python-pptx (MIT).
The distribution includes neither library. The optional ECG-InterpBench adapter also uses external NumPy and pandas and locally installed Arial faces.

## Visual asset

`assets/research-session-icon.png` was generated with AI assistance in an earlier project session. The repository owner confirmed this provenance on 2026-11-20 and distributes the asset under Apache-2.0 together with the repository (see [LICENSE](LICENSE)). No external icon set or stock artwork is bundled.

## Documentation references

The skill layout follows the public OpenAI skill design notes at `https://developers.openai.com/plugins/build/skills` and `https://developers.openai.com/plugins/concepts/skills`. Those pages are references, not bundled content.
