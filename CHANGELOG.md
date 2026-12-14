# Changelog

All notable changes to this project are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Local deployment,
offline validation and public publication are separate states. GitHub Releases
record actual public publication dates; local-only entries label their source
dates explicitly. Neither local acceptance nor public publication verifies real
online calls through a host/provider.

## [10.0.1] - 2026-12-15

- Fix the Windows CI false negative in the version-review regression: compare resolved paths when locating the previous binding row, so GitHub short temporary paths and long stored paths match.
- Set `MPLBACKEND=Agg` for CI so headless Windows runners without Tcl data do not fail on a partially installed Tk backend.
- Runtime contracts, receipts, ledger semantics and figure bytes are unchanged.

## [10.0.0] - 2026-12-14

- Reduce large-evidence memory: hash files as streams, reuse verified source bytes within one pack lint, and read a receipt package once while keeping the appendix for `raw_report` checks. A malformed legacy `.review-project.json` now fails with a clear `ValueError`.
- Preview history scans the authoritative reviews directory instead of the whole project tree; full reconciliation remains available through `backfill`.
- Add `python -m research_session --version` and list command purposes in the top-level help.
- Breaking: failed requests report an error without writing to the review ledger or consuming a round. Remove `--resolve-ledger` and `--replaces`. Confirm that the fault has cleared before each retry. Concurrent requests can still incur duplicate billing.
- An ordinary rerun recovers the saved valid response before issuing another request. New publication and local recovery share a write lock and accept one receipt per object, point, cycle, revision and round.
- Breaking: material binding is per request. Authorization records carry scope only; version reviews need `version_changes` rows but no diffs, snapshots, consumer checks or exhaustive accounting of every controlled file.
- Breaking: remove format-correction, deadlock/fixture correction, cycle aliases, project-copy reconciliation and coverage-completeness gating. Historical receipts remain readable; old recovery records are read-only history.
- Keep the append-only ledger, receipt lineage, package prefix verification and exit-code/`gate_passed` semantics. Record remediation by finding ID in the review package and bind the actual evidence in the input manifest.
- Ordinary approval covers the project, objects, points and any specified recipient. Only autonomous plans need a plan digest in `scope.materials`. Migrate v1 approvals before sending. Keep historical records intact.
- Fix stale verdict reuse and version-parent replay. `--finish-review` remains an explicit local-only compatibility command.
- Derive the rules digest from operative prompts, checklists and the two-gate check. Remove the compatibility registry and duplicate implementation inventory. The three report contracts are unchanged.

## [9.0.0] - Unreleased

- Allow a verified v2 replacement event to refresh both approval references on an interrupted initial version review. Preserve frozen remediation permissions and all material bindings. Recheck recovery revocation and saved responses before replacement transport, and isolate in-process dispatch state across concurrent calls.
- Add the optional project profile `.research-session.json` (`project_id`, `reviews_dir`, `domains_dir`, `domain`). The core no longer assumes one project's directory layout; legacy layouts keep working.
- Discover domain packs from the project's `domains_dir` first and the shipped `domains/` second. A project pack shadows a shipped pack of the same name, and `domain list` reports the resolved source. A manifest `requires` value refuses to load a pack that needs a newer core.
- Move the six remaining domain figure templates and their definitions out of `references/templates/`. The core gallery now ships only `flow` and `roc`; `figure list templates --all` and `--domain <name>` show installed packs. Style template allowlists gain `allow_domains`.
- Add `domain check`, `tools/check_domains.py` and `tools/new_domain.py`. The audit compares declared templates against `RENDERERS`; scaffolding starts as review criteria and can add a runnable example template.
- Replace the duplicated `previews/repro/*.png` copies with `repro.json` SHA-256 manifests. The release verifier checks preview hashes and manifest coverage instead of comparing a second copy of the bytes.
- Mark the rendering suites `slow`. `tools/check.py` excludes them by default, `--all` includes them, and the domain audit runs on every gate.

- Move domain figure drawing into `domains/<name>/render/`, named by the pack manifest. The core figure registry loads that module on demand and no longer names a domain template; exported bytes are unchanged for the shipped ECG examples.

- Move implementations into `research_session` with a unified module CLI. Retain `scripts/*.py` for one release cycle. Material reuse now pins repository-relative package paths; regenerate old proofs.

- Read and write one review receipt schema: `research-session/review` with `format: 1`. Ordinary and version-chain receipts share the same layout; `lineage.parent` is optional. Existing v1/v2 receipts remain readable through a compatibility adapter. The material `revision` and its parent chain stay explicit; only the schema identity is unified.

## [8.1.1] - 2026-12-13

- Normalize local preflight path comparisons and diagnostic paths for Windows 8.3 short names. Windows offline tests no longer fail when the temporary project path contains an 8.3 alias.

## [8.1.0] - 2026-12-13

- Verify evidence for every open blocker locally before dispatching a remediation review. Resuming authorization does not waive evidence checks.
- Reject previously reviewed source bytes even when they are copied to another path. Use the validated closure list for repeated findings and avoid rescanning the receipt directory after dispatch.
- Fix the `claim-evidence` wording that still implied a hard third-round ban. The current rule is: the same `review_id` continues with substantive progress; two consecutive reviews without new evidence and without closure stop at T5. Renaming or renumbering does not reset a review object.
- Bind the review point wrapper's object and input manifest throughout dispatch, reuse and closeout.
- Add `review-evidence-context/v1` for bound expert decisions and successor lineage. Check the latest authoritative predecessor during the existing ledger claim. Record risk and recomputation scope in the review pack.
- Publish remediation drafts atomically. Map each finding to the changed source, verification, assertion and log evidence. Require distinct log evidence when findings share one verification.
- Report a completed `未完成` review as an evidence-incomplete stop, not a dispatch error. Keep the receipt and require the missing controlled evidence before another send. A `未完成` review with verified remediation progress continues within the task budget.

## [8.0.0] - local source date: 2026-12-11

- Split workflow and role instructions from discovery entries. Add `idea-to-prereg`, `run-to-ledger`, and `repro-audit`; retain all 21 existing skill names as entry aliases or method links.
- Discover three Claude plugin agents and include the workflow and role bodies in the release and installation payloads. Subagent advice does not replace formal review.
- Breaking change: the body of every `SKILL.md` moved. See the [migration and rollback guide](docs/migration-8.md) before changing direct file links. Review contracts, ledgers and authorization events keep their existing semantics.

## [7.13.0] - local source date: 2026-12-10

- Add `research-copilot`, a natural-language stage workflow that advances the next authorized action from question to manuscript.
- Add `research-scout`, which turns a direction into ranked candidates, an experiment plan and a preregistration draft; it stops at review point 1 and never runs experiments.
- Route end-to-end progression from the entry skill; review stays an event at the three fixed points and risk triggers.
- Bind v2 approvals to the user's decision, material hashes and review scope. Discover append-only revocation and supersession before sending. Bind each replacement to a new decision and its unknown request.
- Continue reading historical v1 approvals and receipts. Guard v2 autonomous plans by action dependency and active authorization.
- Add `migrate` and `revoke` commands, bind revocation to a distinct user decision, and reject unreadable or invalid authorization events before new actions.
- Report resource estimates when available and omit unknown cost totals. Remove the legacy `fits_budget` preview flag. Check Markdown links, reference coverage, duplicate normative lines and Python compilation offline.
- Package the Codex and Claude manifests.

## [7.11.0] - local source date: 2026-12-09

- Add one-command review-point progression, incremental preparation and task-scoped authorization reuse.
- Keep formal contract identity stable across non-contract edits and preserve receipt replay.
- Bind every technical-failure resend confirmation to its review object, point and exact send lock; reject cross-object and stale confirmations.
- Report receipt reuse without claiming a new request; use the same fault-clearance choices before every resend.
- Remove retired wrappers and move the project-specific ECG-InterpBench adapter out of the plugin.


## [7.10.2] - local source date: 2026-12-08

- Bind a separate user decision covering duplicate delivery and billing after an unknown send. The replacement keeps the original approval, limits, and single-use reservation.

## [7.10.1] - local source date: 2026-12-08

- Allow one authorized replacement for an interrupted initial review of a new material revision, reusing the existing recovery reservation and atomic claim.
- Persist the original request binding and output limit for new-version sends before transport starts.

## [7.10.0] - local source date: 2026-12-07

- Support a separately approved version-review task anchored to the latest pass.
- Validate new version candidates offline and check the latest pass during dispatch preview and atomic claim.
- Ship the continuity guide in the skill and replay exact compatible rule transitions before release.

## [7.9.0] - local source date: 2026-12-07

- Add strict figure delivery checks that bind the four exports, retained baselines, and visual review. Keep ordinary figure checks available for iteration.
- Add a read-only ledger backfill preview. Review preflight checks the Claude manifest when present and no longer writes a run manifest.
- Detect incomplete flow exports, report unsupported medical PowerPoint requests, and allow CLI help and template listing without plotting libraries.
- Document Codex and Claude as the installation and host acceptance targets; retain the legacy package manifest for package compatibility.

## [7.8.0] - local source date: 2026-12-05

- Route local edits and figures directly. Start full drafts from a claim-to-evidence outline. Consolidate review authorization and recovery navigation.
- Add presentation-only medical figures with explicit analysis metadata, source hashes, and opt-in approved table export.
- Build editable PowerPoint, SVG and PDF diagrams from the same layout input.
- Export editable ECG and verification-metric charts with cross-format checks; separate aligned beats on shared scales and keep grids away from labels.
- Add the pinned ECG-InterpBench Fig. 2 renderer and a reference profile for its ACM LaTeX manuscript.

## [7.7.0] - local source date: 2026-12-05

### Added

- Default in-session progression connects literature, authorized experiments, result-driven decisions, reproducible figures and the full manuscript.
- Optional Matplotlib helper retains the count table and exports PDF, PNG and an SVG with separately editable labels, point estimates and intervals.

### Planned

- Online CI execution, clean-host UI loading, and explicitly authorized live-provider checks.

## [7.6.0] - local source date: 2026-12-05

- 同一对象和复核点沿原链处理整改与补证。证据有进展才送审，通过后材料变化走新版复核。
- 送审前核对本次批准，追加批准按前驱链接接续。支持将已保存的完整响应登记为回执。

## [7.5.0] - local source date: 2026-12-03

### Changed

- 正式复核提示词明确 decision 优先级：存在已证实 blocking 缺陷时判不通过或待整改，不因同时缺证改成未完成；未完成仅用于无已证实阻断且必要材料不足。缺证类阻断使用 `domain=evidence`，与实现、科学和文字缺陷分开。
- 合法结构化“未完成”回执现在报告 `review_completed=true`，仍保持 `gate_passed=false` 与 exit 2；含明确可整改 domain 的正式首轮未完成回执进入整改路由，纯缺证继续走补证路由。候选首审合同保持不变。

### Fixed

- 本地预检未显式传 `--model` 时使用历史回执绑定模型，避免把真实模型回执误判为历史绑定。
- 报告解析无损接受 CRLF/大小写 JSON fence、`command.argv` 包装和 `json_pointer` 列表；拒绝 NaN/Infinity 及溢出为非有限浮点；repair 降级为 `needs_context` 时保留 targets 与原 patch 字段。
- 统一报告解码入口与格式纠正的无损归一；回执复算校验保留独立零依赖副本，以维持 `-I -S` 隔离读取。
- 本地预检对“未完成但含明确可整改阻断”的回执给出整改建议，与调度路由一致；纯缺证仍提示补证。

### Upgrade notes

- 公共复核合同、decision 枚举、receipt schema、科学硬门、授权、发送锁和轮次上限不变；旧回执只读保留。
- 规则摘要变化，仅登记经回放验证的 7.4.1 历史读取、本地预检和整改兼容；不继承通过、不新增发送或执行权限。

## [7.4.1] - local source date: 2026-12-03

### Changed

- `autonomy-bounds.md`：停点语义改为先问。不满足独走前提、灰区、门未过等情形用提问卡问清后继续，不再静默停；与 workspace AGENTS「执行」的「先问再动、只暂停依赖项」对齐。

### Fixed

- 同步现行规则摘要；为已验收的 7.4.0 规则明确登记历史读取、本地预检和整改复核兼容。旧回执判词、科研门、发送守卫与授权不变；不新增换版复核或未知送达补送权限。

## [7.4.0] - local source date: 2026-12-02

### Added

- 新增本地 `--review-recovery ENTRY_ID`：默认只读诊断，列出该台账记录适用的恢复类型与核查重点；显式给出 `--recovery-type` 与 `--recovery-action` 后才生成模板、应用或撤销。发送意图可用 `intent apply` 沿用 `--resolve-ledger` 的核查与追加规则。
- 恢复实现收敛到单一分派入口：新增恢复族只在注册表登记，不再向主调度添加并列分支。

### Fixed

- `--resolve-deadlock` 的 `--confirm-independent-review` 不再被误判为孤立的夹具参数。7.3.0 中该组合恒被拒绝，卡死解除实际只能 dry-run。
- `receipt_recovered` 必须用仍可读取、与台账中回执 SHA256 一致的原件作为证据。解除仅影响回执缺失或位置异常造成的阻塞，回执仍计入历史并阻止重复首审。

### Changed

- 旧恢复命令和统一入口共用参数校验。以前被静默忽略的无关参数（例如 `--fixture-template ID --model m`）现在会以 `stage=args` 拒绝；调用脚本需移除这些参数。
- 汇总阶段每条解除记录只校验一次，派生不可读记录只构建一次；16 个汇总字段与阻断结果不变（已用 55 个真实复核组逐字节比对）。
- 本地补丁：`research-session-modes` 0.4.1 增加任务文件读取与合并。backend 读取当前会话 cwd 下的 `tasks.md`/`checklist.md`（优先 `tasks.md`），解析未完成/已完成 checkbox；前端与原生 plan 合并为一套待办：文件有 plan 无标「文件」，两边都有标「同步」，plan 有文件无标「计划」，完成状态优先。另保留 `planContext` 桥接，复杂任务先同步任务文件到 `update_plan`。

### 升级提醒

- 升级后的预检会按原件摘要重验历史 `receipt_recovered` 解除记录。曾仅凭审核说明解除的项目可能重新阻塞。先查找并核对原回执；需要更新解除证据时，显式撤销旧解除，再凭匹配的原件和独立审核记录重新申请。保留历史台账和回执，切勿直接重发。
- 恢复命令不再接受与动作无关的参数。既有脚本若在模板或撤销命令上附带 `--model` 等参数，会被 `stage=args` 拒绝。

## [7.3.0] - local source date: 2026-12-01

### Added

- 文件缺失型卡死解除入口：`--deadlock-template` / `--resolve-deadlock` / `--revoke-deadlock`。覆盖四类过去没有出口的阻塞——不可解析的台账记录、登记过的回执文件已不在原路径、回执落在权威目录之外、来源不明的发送锁；不完整扫描根也可按记录解除。解除须绑定独立审核记录（绝对路径 + SHA256 + 逐条证据哈希 + 审核人与操作人职责分离），只追加不改写原记录，可显式撤销，且每次汇总重新校验证据；证据被删或改写即恢复阻塞。真实回执不接受“产物已移除”理由，只能凭找到原回执解除。

### Fixed

- 台账扫描只按精确目录名匹配 `.pytest_tmp`，`--basetemp .pytest_tmp_<场景>` 这类带后缀的整棵树因此被登记为历史记录，并因文件随后被清理而永久阻塞发送。现按 `.pytest_tmp` 前缀排除。

### Notes

- 复核合同、判词、阈值、发送锁语义与轮次上限均未改变；新增入口只处理历史残留的“文件缺失”阻塞，不放宽送审门。

## [7.2.1] - local source date: 2026-11-30

### Fixed

- `tools/package_release.py` 发布的包与安装载荷不一致：打包白名单补入 `.claude-plugin/` 与 `hooks/`，此前两者都在 git 跟踪内却进不了包，导致从包安装时缺 Claude 清单与钩子。`desktop/` 继续排除：其中的回滚说明、基线清单与测试夹具含本机绝对路径与私有项目名，过不了发布隐私门，该 UI 扩展仍只随本机源码同步。
- `artifact_version()` 与解包自检改为校验 `.codex-plugin`、`.claude-plugin` 两份 `plugin.json` 版本一致。
- `README.md`、`docs/install.md`、`docs/versioning-release.md` 的清单数量、包内容与技能数口径同步为两份清单、19 个技能；功能、复核语义与契约不变。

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

- Dual-host manifests sharing one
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
