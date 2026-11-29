# Changelog

All notable changes to this project are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Local deployment,
offline validation and public publication are separate states. GitHub Releases
record actual public publication dates; local-only entries label their source
dates explicitly. Neither local acceptance nor public publication verifies real
online calls through a host/provider.

## [Unreleased]

### Changed

- 本地补丁：`research-session-modes` 0.4.1 增加任务文件读取与合并。backend 读取当前会话 cwd 下的 `tasks.md`/`checklist.md`（优先 `tasks.md`，其次 `.trae/specs/*/tasks.md`），解析未完成/已完成 checkbox；前端与原生 plan 合并为一套待办：文件有 plan 无标「文件」，两边都有标「同步」，plan 有文件无标「计划」，完成状态优先。另保留 `planContext` 桥接，复杂任务先同步任务文件到 `update_plan`。

### Planned

- Online CI execution, clean-host UI loading, and explicitly authorized live-provider checks.

## [7.2.0] - local source date: 2026-11-29

### Added

- 并入 `research-grill`（立项/设计/预注册）、`research-run`（执行/登记）、`research-verify`（登记前独立核验）三个入口，技能总数 16→19。
- 新增 `.claude-plugin/plugin.json`，同一源码可被 Claude 作为 skills-dir 插件加载。

### Changed

- `SKILL.md` 模式路由新增三行，指向三个入口技能；正式送审仍走主入口复核传输。
- 三个入口的技能正文改为引用插件内 `references/preregistration.md` 与工作区 `refs/`，不再依赖缺失的 `templates/prereg.yaml` / `prereg_lint.py`。

## [7.1.0] - local source date: 2026-11-29

### Added

- 汇报参考 `references/reporting.md`：进展、快报、教学、审计、项目全景、导师汇报、逐页讲解七种模式，以及内容层次、证据措辞与文件制作协作边界。原独立 `research-reporting` 技能并入主入口路由，技能清单仍为 16 个。

## [7.0.0] - local source date: 2026-11-29

### Changed

- The first formal dispatch binds each project identity to one authoritative
  ledger for the user account. Existing custom-ledger projects must keep using
  their original directory. Reconcile existing split history before dispatch.
- Formal dispatch reserves each package path. Use a new package for a new
  review round and explicit version authorization for changed, passed material.
- Dry-run and local closeout results carry `gate_passed=false`. Task termination
  and superseded approvals are checked against the shared ledger at claim time.

### Fixed

- Publish packages and failed attempts atomically, and recheck lock generations
  before registering a scan. Independent projects can register while a scan runs.
- Recheck bound inputs and the original receipt after history scans, including
  cached result reuse. A claim cancelled before transport leaves task budget
  available for real requests.
- Apply one transport deadline from DNS through response body. Report uncertain
  sends without retrying automatically. Shared intent records account for format
  corrections and serialize them with substantive review.
- Use `--finish-review` or `--finish-format` to complete local registration from
  retained evidence after an interrupted closeout. See the review documentation
  for the required evidence and the separate path for unknown send outcomes.

## [6.9.4] - local source date: 2026-11-28

### Fixed

- Dispatch and read-only preflight both refer second-round controlled
  disagreements to the user.
- Atomic send claims honor the explicit request timeout, including
  version-only approval.
- Complete responses are retained before report validation or input drift
  checks, with credential redaction across SSE events and verified content
  hashes. Metadata-only records retain their original meaning. Recovery
  grants no authorization to unlock, resend or execute research.

## [6.9.3] - local source date: 2026-11-27

### Fixed

- Windows recovery archive reads and existence checks now use the same extended
  paths as archive writes. Evidence path identities, hard-link and reparse-point
  rejection remain unchanged. Long-path recovery, reentry, interruption resume
  and revocation have explicit offline regression coverage.

## [6.9.2] - local source date: 2026-11-27

### Fixed

- Interrupted response reads retain the received response identity and status,
  byte count and underlying error type without resending or logging credentials.
  Empty completed responses also leave a bound failed attempt.
- Compatibility text responses require a successful finish reason; truncated,
  filtered and unfinished returns cannot produce review approval.
- Controlled recovery accepts exact original incomplete responses and completed
  responses without text. Completed review text must be preserved and reconciled.
  Recovery still requires independent evidence and grants no retry or approval.
- Align evidence guidance with the current output cap, one-request transport
  and task-mode rules. Existing receipts, cumulative history and execution
  authority remain unchanged. Upstream availability remains unverified.

## [6.9.1] - local source date: 2026-11-27

### Fixed

- Read-only preflight now checks remediation consumer evidence against the next
  round of the same material revision. Saved passes retain their original
  target; a changed passed version still starts the next revision at round one.
- The correction changes no transport, ledger, authorization, receipt verdict
  or scientific execution gate. Local deployment is verified separately.

## [6.9.0] - local source date: 2026-11-27

### Added

- Explicit task resumption binds a stopped task's original approval, final
  adverse receipt and terminal record to a new user-approved task.
  Review identity, cycles, material revision and cumulative request history
  remain intact; unchanged deadlines need not be artificially extended.

### Fixed

- Revalidate frozen version permissions at the original initial-review time
  when a current task approval supplies present authority. Controlled reviews
  retain their current permission expiry.
- Keep resumed legacy request budgets cumulative and reject missing or
  mismatched termination evidence before transport.

Local deployment, host loading and real scientific execution require their own
acceptance; this source entry does not claim any of them.

## [6.8.1] - 2026-11-26

### Changed

- Clarify that 6.8.0 local deployment and five-entry consistency were accepted on
  2026-11-26, while real online calls through the host/provider remain unverified.
- Distinguish public publication dates from local source and deployment dates.
  No receipt-reader behavior, response contract, authorization or execution gate
  changes are included in this documentation patch.

## [6.8.0] - local source date: 2026-11-25

Local deployment was accepted on 2026-11-26. This version was not separately
published as a GitHub Release; its functionality is included in 6.8.1.

### Added

- Standard-library-only `review_receipt.inspect_receipt` for byte-pinned project
  consumers, sharing the dispatcher's native parser and lossless normalization.
  It verifies frozen package/raw-report consistency and immediate version-parent
  hashes without reading declared scientific inputs, sending or writing state.
- Readable historical unfinished reports remain history. Project consumers retain
  responsibility for claim coverage, authorization, budgets and execution gates.

### Changed

- Existing dispatcher receipt/contract/parser entry points delegate to the shared
  implementation; response contracts and signed historical bytes are unchanged.
- Consumer repairs use the existing authorized material-version review route;
  no additional package-correction sending protocol is introduced.

## [6.7.0] - 2026-11-24

### Added

- Read-only continuity facts preserve input mismatches, original verdicts, rule compatibility,
  authorization gaps and optional consumer evidence. Explicit next actions retain old ready/exit/gate meanings.
- Explicit post-pass version reviews retain object ID and cumulative budget, verify changed
  content and fresh verification, allocate revisions under the ledger lock and produce v2 receipts.
- Append-only version permission for existing autonomous and legacy unattended tasks;
  new initial task approvals can explicitly enable version reviews.
- Optional project-relative reviews directory with identity/history, ignored-directory and junction guards.
- Shared scope, stage and report-contract metadata for dispatch, offline replay and consumers.

### Limits

- Local validation and installation grant no experiment or model-request authorization.
- Project consumers need v2 and version-round compatibility before version submission.
- Rollback after new history requires isolated old-client refusal checks.
- Offline tests do not establish improved research judgment or cross-host loading.

## [6.6.0] - 2026-11-24

### Added

- A continuation may omit `max_requests` and `reserved_requests` to continue without
  a request cap. Existing explicit counts cannot be changed; a capped approval keeps
  its original allocation. New tasks were already allowed to omit both.

### Fixed

- Ledger scans skip `.pytest_tmp`, `pytest-regression` and `.rs-*` test artifact
  directories, so synthetic receipts and send locks under test roots no longer block
  formal preflight. Review scope, receipts, verdicts, send locks and scientific gates
  are unchanged.

## [6.5.2] - 2026-11-23

### Changed

- Mark the retired unattended entry as legacy-compatible only in current review
  instructions. No new unattended entry, time-budget input or plan artifact is
  introduced. Review contracts, receipts, send locks, ledger semantics, request
  metering, scientific gates and approval scopes are unchanged.
- Clarify in the task-approval section that `mode: unattended` is only for
  existing, verified, still-valid legacy approvals; new tasks use `autonomous`.

## [6.5.1] - 2026-11-23

### Changed

- Use plans and to-do items without an unattended workflow or a time budget.
  Explicit limits in previously approved work still apply.

### Fixed

- Keep independent required actions eligible when another action cannot fit.
- Use the earlier of plan deadline and approval expiry for the legacy guard.

## [6.5.0] - 2026-11-23

### Changed

- New autonomous and in-session unattended tasks omit HTTP request caps.
  Existing approvals retain their original allocations.
- The in-session guard blocks failed actions and their dependents while
  continuing independent actions that fit the approved budget.

## [6.4.4] - 2026-11-23

### Fixed

- Use Node.js 24 versions of checkout, setup-python, and upload-artifact in
  GitHub Actions.

## [6.4.3] - 2026-11-23

### Fixed

- Compare verification start times and file modification times at the recorded
  microsecond precision to avoid rejecting freshly verified inputs on Windows.

## [6.4.2] - 2026-11-23

- Supersede the local-only 6.4.1 candidate before tagging, because the same version had
  already been materialized with different bytes in the host cache. This release contains
  the 6.4.1 fixes plus the Windows/POSIX digest canonicalization and Python 3.10 runtime
  compatibility corrections. Review contracts, receipts, scientific gates, send locks,
  patch continuity and cumulative budgets are unchanged.

## [6.4.1] - 2026-11-23

### Fixed

- Move `PYTHONPYCACHEPREFIX` to step scope so the CI workflow parses; add a `ci-ok`
  aggregate job that fails when any offline matrix job fails, is cancelled, or is skipped.
- Correct current-version declarations in installation and release documentation; keep
  historical versions and build examples unchanged.
- Bind the point-3 criteria references (`paper-audit.md`, `manuscript-writing.md`) to the
  rules digest and centralize the bound-file list. Normalize bound paths and line endings
  so Windows and POSIX checkouts hash each file exactly once with identical bytes. Unknown
  rule changes still fail closed; registered prior receipts continue only after evidence
  revalidation.
- Redact internal model, gateway and project identifiers from compatibility reasons while
  preserving hashes and continuation semantics.
- Restore Python 3.10 support: replace `hashlib.file_digest` and normalize `+HHMM`
  offsets before `datetime.fromisoformat`.

### Added

- Local release preflight binds the source commit, test log hash, two builds, ZIP and
  manifest hashes, and refuses publication before any installed entry changes.

### Unverified

- Remote CI execution, required branch checks, host installation and tag push remain
  unverified in this local increment.

## [6.4.0] - 2026-11-22

- Allow an explicitly approved continuation of a task, including after expiry. Verify
  linked approvals and historical receipt windows before sending, and retain the
  original count start, cumulative request limit, review scope, and receipt chain.
- Check the send time and closeout reserve before dispatch. When recording a response,
  recheck the active approval window and evidence, and preserve fractional seconds
  so receipts remain verifiable when approval and response occur in the same second.

## [6.3.0] - 2026-11-22

- Replacement-style simplification: one home per rule. The three modes are defined once in
  `SKILL.md`; review-contract semantics live in `independent-review.md`; pack format and
  per-point checklists stay in `codex-review-pack.md`.
- Compressed recovery, format-correction and new-cycle prose into lookup sections. No
  script behavior, contract field, review gate or send-lock semantics changed.
- Aligned the repeated-failure stop with the host rule (two failures without new evidence)
  and added the exploratory-analysis exception to `project-work.md`.
- Removed dangling references to the retired `academic-report-writing` skill.

## [6.2.0] - 2026-11-22

- Clarify that autonomous and unattended progress has no plugin-level fixed round or
  request count. Only the task approval's `max_requests`, `reserved_requests`,
  `deadline` and `closeout_seconds`, plus real progress and safe stops, bound the work.
- Treat numbers such as 6 as concrete approval values, not defaults. The two-round
  limit remains specific to the developer-controlled mode.
- Add `session_guard.py`, a stdlib-only in-session state machine that binds
  `research-session/session-plan/v1` to `research-session/session-approval/v1`,
  checks dependencies, deadlines and budgets, and fails closed with exit 2. It never
  executes actions, uses the network or starts background processes.
- Keep extension authorization on the same task approval and evidence directory
  instead of opening a new project/verification tree per time budget.
- Add guard, budget-value (6 and 12) and rejection coverage.

## [6.1.1] - 2026-11-22

- Filter task budget history by ledger time before opening receipts. Legacy sends
  registered within the task window still use their verified receipt timestamp.
- Keep the existing evidence checks for in-window fixture exclusions and the
  current review object. Existing ledgers and receipts need no migration.

## [6.1.0] - 2026-11-22

- Add task-bound continuous remediation for autonomous and unattended session work.
- Keep the same review ID, point, cycle and cumulative round; no new-cycle approval within the approved task.
- Require changed controlled evidence, fresh successful verification and an active blocker before each continuation.
- Atomically count task request allocations across project review sends; preserve locks, unknown-send stops and closeout time.
- Keep the controlled two-round path, scientific gates, immutable receipts and fixture-only background controller.

## [6.0.1] - 2026-11-21

- Add explicit append-only, revocable recovery for independently verified native consumer fixtures.
- Bind producer source, retained execution log, exact ledger entry and original/preserved bytes.
- Preserve real send history and scientific gates; revalidate provenance during scans and claims.
- Retain desktop preferences, original receipts, bounded format correction and ordinary round limits.

## [6.0.0] - 2026-11-21

### Added

- Codex++ Research Session 0.3.0 can send per-chat controlled or autonomous preferences.
  The unattended plan request carries required minutes and an optional CNY estimate.
- The entry skill uses the current request to route plan preparation and scopes optional work
  to the plan's evidence, time and approvals. Real unattended dispatch remains fixture-only.
- Explicit compatibility for the exact 5.3.0 rules digest. Existing receipts require current
  evidence checks, and corrected baselines still require their original provenance.

## [5.3.0] - 2026-11-21

### Added

- Explicit `review_format.py` format-only correction for a published first-round adverse report
  whose contract failed. Requires the original receipt digest, exact provider/model/credential
  route, known rules compatibility, a complete ledger scan and a single persistent claim shared
  across project copies. It performs at most one HTTP call and never retries unknown outcomes.
- Immutable correction sidecars bind the request, shared claim, saved raw response and terminal
  status. Every finding, decision, reason, evidence and quantitative value is preserved with
  JSON type-sensitive comparison. Only coverage status and finding links may be corrected;
  locator arrays are losslessly retained as context.
- Ordinary `--previous ... --corrected-previous ...` rechecks validate the complete correction
  provenance and bind all artifacts. The original round0 receipt stays unchanged; the adverse
  baseline counts as effective round1 and a valid ordinary recheck remains round2.

### Unverified

- Real-provider correction, clean-host UI loading, Ubuntu regression and online CI are not
  established by the offline fixtures. No scientific approval or execution authority is added.

## [5.2.0] - 2026-11-21

### Added

- Opt-in `first_review` contract for isolated candidates: an enumerated key-claim list, fixed
  required checks, conclusion-to-source traceback, same-root-cause sweep, and required
  location/actual/expected/impact/minimal-fix/acceptance fields on every blocker.
- Blocker closure routing `local` versus `recheck`. `local` is limited to exact wording edits in
  bound `.md`/`.txt` reports with unique, non-overlapping `before`/`after` text; everything else
  requires a remaining specific judgment (`recheck`).
- Offline `audit_dispatch.py --verify-local-edits <receipt> --expected-receipt-sha256 <value>`:
  reconstructs the reviewed bytes, rejects duplicates, omissions, extra edits and hash drift, and
  reports `locally_verified` with `gate_passed=false`.
- Recovery contract statuses `local_verification_required`, `locally_verified` and
  `recheck_required`; regression coverage in `test_first_review_candidate.py`.

### Changed

- Review prompts and the candidate response contract require per-row reasons, `finding_ids` and
  `missing_evidence`; a mixed remediation round re-reviews only remaining judgments and affected
  dependencies while accounting for every old blocker.
- Rules digest updated. Registered 5.1.0 receipts remain read-only and require original evidence
  revalidation; three scientific gates, authorization, `xhigh` effort, send locks, original
  verdicts/blockers and the two-round ceiling per `review_id` are unchanged.

### Unverified

- Real-provider first review, clean-host UI loading, online CI and public publication are not
  verified in this release. The only candidate evidence is one synthetic contrast; no real-task
  quality gain is established.

## [5.1.0] - 2026-11-20

### Added

- Gap-driven retrieval and full-text evidence workflow with bounded searches, citation
  traversal when available, counterevidence, version deduplication and explicit stopping limits.
- Claim-support review separating source facts, author interpretation, model inference and
  hypotheses; comparisons retain protocol differences and conclusions receive a scope check.
- Optional offline `evidence_context.py` reusing sources JSON with locations/access levels,
  exact-quote and optional source-hash checks, duplicate-excerpt detection and a visible budget limit.
- A real-paper four-condition pilot on two held-out questions, with independent model-assisted
  blind review and source spot-checks. Judgment scores tied; retrieval arms consulted one
  additional required vision source. No general research-quality gain is established.

### Changed

- Entry, paper-reading, novelty/baseline and reviewer skills route to the shared evidence workflows.
- New workflow references enter the rules digest. Registered prior receipts remain read-only
  and require original evidence revalidation; gates, authorization and review rounds are unchanged.

## [5.0.0] - 2026-11-20

### Added

- Dual-host manifests (`.trae-plugin/plugin.json`, `.codex-plugin/plugin.json`) sharing one
  `skills/`, `scripts/`, `contracts/`, and `assets/` tree.
- Versioned v1 contracts for provider/adapter configuration, redacted run manifests, and
  recovery/error semantics (`contracts/`).
- Opt-in redacted run manifests: disabled by default, enabled only by
  `RESEARCH_SESSION_RUN_MANIFEST_DIR`.
- Offline citation and numeric-claim guard (`claim_citation_guard.py`): `[[cite:ID]]` and
  `[[result:ID]]` binding, verified-source and quote checks, and an optional search-limitation
  note check.
- Offline golden integrity evaluations for fabricated citations, writing without evidence,
  missing providers, degraded search, and reviewer replies without invented numbers.
- Public documentation: installation and configuration, capability matrix, contribution,
  security, third-party notices, release and rollback procedure, and issue/PR templates.
- Offline Windows/Ubuntu CI workflow and deterministic release packaging with checksums.

### Fixed

- Read-only preflight emits opt-in run manifests on both ready and refused normal returns.
- HTTPS responses obey the total request deadline, including slow headers and body reads.
- Read-only preflight recognizes the registered legacy route shape without verifying a live
  route, inheriting approval, or changing dispatch permissions.

### Changed

- Provider, model, credentials, and project paths are explicit configuration. There are no
  implicit defaults; a missing endpoint or model returns `provider_not_configured` without
  sending a request.
- The rules digest changed with this increment. Continuation semantics: an unknown digest
  refuses continuation, only registered compatible digests may continue, and original
  evidence is always revalidated. Compatibility never inherits a previous pass or resets
  review rounds.

### Removed

- Private machine defaults: the local gateway default, the private wire model, private route
  files, and private project paths.
- The `mentor-method-distillation` skill; routing now uses `research-mentor`.
- Backup scripts and `.bak` files from the private maintenance line.

### Breaking

- Configurations that relied on implicit private defaults must now set the provider endpoint,
  model, and credential environment variable explicitly.
- The removed `mentor-method-distillation` entry no longer exists; use `research-mentor`.

### Baseline

- Public 5.0.0 is derived from the private 4.0.5 maintenance line. 4.0.3 is an earlier
  historical baseline recorded in the audit evidence; it is not the direct parent of this tree.

## Earlier history

Versions before 5.0.0 were private maintenance snapshots and are not published here.
