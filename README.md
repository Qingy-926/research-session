# research-session

research-session 是面向科研全流程的 Codex / Claude 插件。当前 **10.0.0** 支持 [选题定案](workflows/idea-to-prereg/WORKFLOW.md)、[执行登记](workflows/run-to-ledger/WORKFLOW.md)和[复现审计](workflows/repro-audit/WORKFLOW.md)。可直接点名流程和阶段，也可从旧技能进入。

## What this project is

Start with the current research question or last verified result. The [in-session workflow](references/research-progression.md) turns literature into an experiment, uses each result to choose the next authorized action, and assembles the figures and full manuscript. The three scientific review points govern protocol, formal result registration, and finalization.

Ground drafts, citations, metrics, reviewer comments and novelty judgments in verified sources. Mark unsupported drafts as unverified and keep unknown values explicit. Experiment actions, data access and publication follow the user's authorization. The in-session guard checks current plans and approvals.

## Projects and domains

Each project opts in with `.research-session.json`; start from
[assets/project-profile.example.json](assets/project-profile.example.json).
The core stays generic. Reusable domain capability lives in `domains/<name>/`
and loads only when the profile selects it. A project may keep its own packs in
its `domains_dir`, which takes precedence over the shipped ones; create one with
`python tools/new_domain.py` and audit it with `python -m research_session domain check`.
See [domain packs](docs/domains.md).

## Status

- Version **10.0.0** is the current release candidate. It replaces per-send recovery ceremony with one unresolved-intent rule and one-use replacements; see the [CHANGELOG](CHANGELOG.md). Legacy script paths stay available.
- Version **8.1.0** checks each blocker before resubmission, rejects reused evidence and binds the review object throughout dispatch. See the [migration and rollback guide](docs/migration-8.md).
- Version **7.13.0** adds `research-copilot` for stage-by-stage research and `research-scout` for ranking research candidates and drafting their plans. Task approvals bind the user's decision and material scope, with append-only revocation and supersession. See the [authorization contracts](contracts/README.md) for plans and historical receipt compatibility.
- Version **7.11.0** adds a single review-point command, incremental preparation, stable contract identity and request-bound confirmation before every technical-failure resend.
- Version **7.8.0** adds explicit medical plot inputs, native PowerPoint diagrams, and a shorter route to evidence-bound drafts. The source version and any host or distribution acceptance are recorded separately.
- Version **7.7.0** connects question, sources, design, execution, interpretation, writing and closeout.
- Version **7.6.0** continues reviews on the same chain when there is verified progress. Check the current approval before each submission and bind its predecessor when adding a new approval.
- Local deployment of **6.8.0** was accepted on **2026-11-26**, with all five installed entries matching the release manifest. This is installed-file and offline compatibility evidence.
- Public publication dates are the actual dates recorded by GitHub Releases. Local source or deployment dates do not establish public publication or online runtime verification.
- Verified environments: Windows + Python 3.13.5 and Ubuntu 24.04 (WSL2) + Python 3.12.3, both with pytest 8.3.4, offline tests only. Clean-host installation and real online calls through the host/provider remain **unverified** (see [Limitations](#limitations-and-unverified-items)).

## Quick start

Full installation, upgrade, uninstall, and troubleshooting steps live in [docs/install.md](docs/install.md). Summary:

### Codex

1. Place the same directory in Codex's marketplace plugin directory, named `research-session`.
2. Let Codex read `.codex-plugin/plugin.json`.
3. Confirm the entry skill and sub-skills are visible in a session.

### Marketplace (after publication)

The repository includes `.claude-plugin/marketplace.json`. After publication:

```text
/plugin marketplace add Qingy-926/research-session
/plugin install research-session
```

The current tree is the 10.0.0 release source. GitHub Releases record publication separately.

### Claude

Use the plugin manager or install the skills through Claude's user skill directory, as described in [docs/install.md](docs/install.md#claude-安装).

### Codex++ Research Session

配套拓展位于输入框上方的 **Research Session**。用 Codex 原生 Plan 制定计划，展开 Research Session 查看该会话的计划与待办进度。正式复核按已有授权范围沿同一 ID 累计。可复用的任务授权通过 `--task-approval` 绑定。

### Unified entry

From the plugin root (or with that root on `PYTHONPATH`), the package entry is `python -m research_session`. It dispatches to the same
commands as the legacy scripts:

```bash
python -m research_session review dispatch --show-contract --point 1
python -m research_session review preflight --pack <pack> --point 2 --inputs <inputs.json>
python -m research_session figure list templates
```

`scripts/*.py` remain compatibility shims for existing host integrations.

## Run it offline (no provider)

Local checks run without a provider. Use
[`review_prepare.py`](references/review/review-evidence.md#正式送审材料)
with a draft and selected evidence to publish a byte-preserving pack and its SHA-256
manifest in one command. Existing manifests and batches use the same local checks.
To check whether the dispatcher has a provider configured:

```bash
python scripts/audit_dispatch.py --probe
```

Expected: one JSON line on stdout and exit code `2`:

```json
{"decision": "未完成", "disposition": "incomplete_stop", "error": "provider_not_configured",
 "gate_passed": false, "ok": false, "request_started": false, "review_completed": false,
 "review_counted": false, "stage": "probe"}
```

`request_started` is `false`: the plugin refuses the online path instead of guessing a private endpoint. To see the integrity checks themselves, run `python -m pytest tests/golden -q` (expect `5 passed`; pytest is the only test-time tool).

## Capability matrix

Legend: **Built-in offline（内置离线）** = implemented in this tree and covered by offline tests; **Host or external dependency（宿主或外部依赖）** = the workflow exists but retrieval, rendering, training, or a real model must come from the host or another tool; **Offline fixtures only（仅离线夹具）** = only synthetic control semantics are proven; **Not supported（未支持）** = no verifiable implementation in this release.

| Stage | What the plugin provides | Implementation level | Entry point |
|---|---|---|---|
| End-to-end progression (research copilot) | Stage-based next action from question to manuscript; review only at triggers | Built-in offline（内置离线）; execution and retrieval stay external | [`research-copilot`](skills/research-copilot/SKILL.md) |
| Direction scouting and idea generation | Multi-source search, 8–12 candidates, novelty and baseline check, ranked plan and preregistration draft; no experiments | Built-in offline（内置离线）method; retrieval stays external | [`research-scout`](skills/research-scout/SKILL.md) |
| Project continuity and recovery | Resume from README, authorization, ledger and direct evidence; read-only binding inspection | Built-in offline（内置离线） | [`research-session`](skills/research-session/SKILL.md), [`review_preflight.py`](scripts/review_preflight.py) |
| Paper deep reading and source audit | Layered reading with source locations, unread gaps, and L0 source audit | Host or external dependency（宿主或外部依赖） | [paper-deep-reading](skills/paper-deep-reading/SKILL.md), [paper-source-audit](skills/paper-source-audit/SKILL.md) |
| Research judgment and innovation | Falsifiable contribution framing, stress testing, novelty/baseline review | Built-in offline（内置离线）; evidence supplied by the user or retrieval | [innovation-design](skills/innovation-design/SKILL.md), [innovation-stress-test](skills/innovation-stress-test/SKILL.md), [novelty-and-baseline-review](skills/novelty-and-baseline-review/SKILL.md), [research-mentor](skills/research-mentor/SKILL.md), [task-perspectives](skills/task-perspectives/SKILL.md) |
| Experiment design and preregistration | Claim-driven design, pre-execution criteria, review point 1; formal gate needs an explicit provider | Built-in offline（内置离线）design; live review external | [claim-driven-experiment-design](skills/claim-driven-experiment-design/SKILL.md), [preregistration](references/preregistration.md) |
| Reproduction preflight and code audit | Read-only preflight, code causality audit, no PASS on unknown inputs | Built-in offline（内置离线） | [reproduction-preflight](skills/reproduction-preflight/SKILL.md), [research-code-audit](skills/research-code-audit/SKILL.md) |
| Experiment matrix, metrics, log governance | Frozen matrix checks, metric recomputation, log and archive lists | Built-in offline（内置离线）; data collection and training stay external | [experiment-matrix-audit](skills/experiment-matrix-audit/SKILL.md), [metric-verdict-audit](skills/metric-verdict-audit/SKILL.md), [research-log-governance](skills/research-log-governance/SKILL.md) |
| Independent review and controlled recovery | Three review points, request-bound evidence, unresolved-intent blocking, single-use replacement, no automatic resend | Built-in offline（内置离线）contracts and tests; live dispatch needs an explicit provider | [independent-review](references/review/independent-review.md), [`audit_dispatch.py`](scripts/audit_dispatch.py) |
| Review evidence context | Optional expert adjudication and successor lineage, bound by path and SHA-256 | Built-in offline（内置离线）contracts and tests | [independent review](references/review/independent-review.md), [review-evidence-context.v1.json](contracts/review-evidence-context.v1.json) |
| In-session research progression | Prioritize the next authorized action and continue from actual results | Host or external dependency（宿主或外部依赖）for retrieval and the actual project runner | [research-progression](references/research-progression.md) |
| Figures and full manuscript | Render source-bound medical results, build editable PowerPoint diagrams, and revise a native manuscript checked after rendering | Host or external dependency（宿主或外部依赖）for document rendering, optional Matplotlib and python-pptx | [figure contracts](references/figure-inputs.md), [manuscript writing](references/manuscript-writing.md) |
| Full response-letter workflow | End-to-end rebuttal letter generation | Not supported（未支持） | — |

Not supported in this release: a built-in multi-source retriever, retrieving/training/monitoring stacks, a server-side lineage database, a full benchmark/eval-viewer system, and production unattended research. These are not implied by the rows above.

## Configuration

Offline checks need no configuration. Online review requires an explicit Responses endpoint and model; there are no implicit defaults:

- Start from [docs/provider-config.example.json](docs/provider-config.example.json) (only `url`, `model`, `provider`, `api_key_env`).
- Pass it with `--provider-config` or set `RESEARCH_SESSION_PROVIDER_CONFIG`.
- Credentials are read only from the environment variable named by `api_key_env`; they are never written to config files, logs, receipts, or run manifests.

See [docs/install.md](docs/install.md) for flags, environment variables, and troubleshooting.

## Contracts and observability

Continuity and version-review interfaces, authorization records, difference evidence and
consumer checks are described in [continuity and version reviews](docs/continuity-version-review.md).
Existing projects keep their layout; `.review-project.json` may optionally declare a relative
`reviews_dir`. Project identity and cumulative request history do not change with that location.

The [contract guide](contracts/README.md) describes the formal review identity, the project-owned receipt reader, and the versioned provider, run-manifest, and recovery interfaces. Set `RESEARCH_SESSION_RUN_MANIFEST_DIR` to opt into redacted `<run_id>.json` files for supported dispatch commands.

## First-review contract for isolated candidates

Version 5.2.0 adds an opt-in `first_review` contract for isolated candidates: the sender lists
key claims before dispatch, the reviewer must finish the fixed checks and those claims, trace each
conclusion back to original fields/versions/denominators, and sweep every known position sharing a
root cause. Each blocker must state location, actual versus expected, impact, minimal fix and
acceptance. Blockers are routed `local` (exact wording correction in a bound Markdown/text report)
or `recheck` (a specific judgment is still required). `audit_dispatch.py --verify-local-edits`
reconstructs the reviewed bytes offline, rejects duplicates, omissions, extra edits and hash drift,
and reports `locally_verified` with `gate_passed=false`. A mixed remediation round only re-reviews
remaining judgments and affected dependencies while accounting for every old blocker.
Formal gate decisions and authorization follow the current review workflow.

## Evidence-driven retrieval and judgment

Version 5.1.0 adds bounded, gap-driven retrieval, source-location and access-level tracking,
claim-support and counterevidence checks, and a whole-answer scope check. Retrieval still
uses the host's available tools; this plugin does not supply a search backend or certify
semantic entailment. A local excerpt builder reuses the citation guard's sources list
without silently truncating evidence. See [workflow, CLI and evaluation limits](docs/research-quality.md).
These additions are process changes, not proof of stronger model reasoning or universal
research-quality gains.

## Limitations and unverified items

- Clean-machine installation, natural-language figure generation in fresh Codex and Claude sessions, and real provider calls are not covered by the offline suite.
- The code uses `X | None` and `dict[str, ...]`, so Python 3.10+ is required; 3.12.3 (Ubuntu) and 3.13.5 (Windows) have been exercised, 3.10 has not.
- GitHub Actions runs the offline matrix defined in `.github/workflows/`. Release packages are built reproducibly with `tools/package_release.py`.
- Deep retrieval, real training, long-running monitoring, and a complete reviewer-response letter workflow are outside this release.

## License, contributions, and security

- License: [Apache-2.0](LICENSE).
- Contributions: [CONTRIBUTING.md](CONTRIBUTING.md); release and rollback rules: [docs/versioning-release.md](docs/versioning-release.md).
- Security reports: [SECURITY.md](SECURITY.md). Do not post credentials or ledger contents in public issues.
- Third-party references and asset notes: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Version history: [CHANGELOG.md](CHANGELOG.md).
