# Continuity and version reviews

## Project configuration and offline inspection

Existing layouts need no change. An existing `.review-project.json` containing only
`project_id` still means `01-资料/reviews`. Optional `reviews_dir` must be relative
to the project root, scanned, and free of symlinks/junctions. Moving the authority
directory, changing identity, or using a copied root with history requires
explicit reconciliation; configuration cannot create a fresh review history.

```json
{"project_id": "team/example-study", "reviews_dir": "evidence/review"}
```

Use the skill root actually loaded in the host:

```bash
python -B "$RS_SKILL_ROOT/scripts/review_preflight.py" \
  --pack "<original pack>" --inputs "<current inputs.json>" --point 1 \
  --receipt "<historical receipt>" --task-approval "<current task approval>" \
  --consumer-check "<optional consumer evidence>"
```

The command does not send, scan/write the review ledger or read credentials.
To inspect a separate candidate pack, pass `--previous` in place of `--receipt`
and supply the new pack, inputs, consumer check and applicable approval. The
inspection verifies the exact `version_review` rule transition and uses dispatch's
material validation. Read `version_candidate.state` for the local result. The
exit status remains 2 because the candidate has no current receipt.
Local preflight prints its report to stdout and does not write a run manifest, even when `RESEARCH_SESSION_RUN_MANIFEST_DIR` is set. Redirect stdout explicitly when saving a new copy is authorized.
Output retains the v1 `ready`, exit-code and gate-flag meanings. Additive facts:

- `rules`: current, compatible or unknown, with exact rule digests and action scope.
- `files`: declared hash versus current bytes, and previous receipt versus current
  materials. Every row includes availability and actual/declared/previous SHA.
  `missing` is distinct from intentional removal. Explicit `renames[{from,to}]`
  maps old to new paths; absent a mapping, report removed/omitted plus added.
- `receipt`: historical decision, point, round, material revision and contract.
- `authorization`: current event state and scope, plus legacy approval limits where recorded. Ledger usage is unchecked.
- `consumer`: checked local compatibility evidence, incompatibility or unchecked.
- `requirements`, `blocked_conditions`, `unverified`, `summary`, `next_action`:
  missing evidence first, then unknown rule compatibility, then expired task,
  then initial review, version preparation, remediation or prior-verdict continuity.
  The legacy `blocked_steps` list remains unchanged.

Known compatible upgrades do not inherit a pass for changed bytes. Unknown send
history, current service route and project execution gates are explicitly unchecked.
Do not repeat every plugin/project rule difference; report only the evidence or
decision affecting the current action. User and project authorization still apply.

## Version submission

Use `--version-review --previous "<latest passed receipt>"` only when the same
research object, point and cycle have changed. A changed research question or
protocol goal is a new object. Keep the previous receipt and its pack intact.
Supply an independent new pack and bind the previous receipt, all old snapshots,
new sources, difference evidence, verification records/logs and authorization.
Version sends also require `--consumer-check "<verified consumer record>"`.
Bind that record, the consumer source, its verification and log in `files`.
The check must match the planned v2 revision and round; absent, stale or
incompatible evidence stops before sending. V2 remediation supplies a check for
its next round too. The preflight option remains optional and reports absent
evidence as unchecked.

`inputs.json` adds `version_changes`. Each row declares `kind` as `modified`,
`added`, `deleted` or `renamed`:

```json
{
  "kind": "modified",
  "old": {"path": "<reviewed source>", "sha256": "<old SHA>",
          "snapshot": {"path": "<old byte copy>", "sha256": "<same old SHA>"}},
  "new": {"path": "<current source>", "sha256": "<new SHA>"},
  "diff": {"path": "<difference JSON>", "sha256": "<difference SHA>"},
  "verification": "<fresh verification JSON>"
}
```

Added rows omit `old`; deleted rows omit `new`. Renamed rows give both distinct
paths. Text difference JSON is `{"lines": [...]}`, using standard-library
`difflib.ndiff(old.splitlines(keepends=True), new.splitlines(keepends=True))`.
Validation reconstructs both byte streams without executing a patch. Binary
changes use `"format":"binary"` with byte-bound snapshots instead of `diff`.
Verification uses the existing `review_evidence.py --verify` contract, succeeds
after the previous receipt, and covers the submitted new source. Deletion checks
must bind affected current material. Approval/log/timestamp/pack-name changes alone
are not substantive progress; all controlled source changes must be accounted for.

Dispatch `--dry-run` and the atomic claim both check the latest passed
predecessor in registered history. Inside the ledger lock the CLI rechecks inputs
and permission, allocates `revision`, then records intent. One competing process
can send. Version rounds start at 1. Continue from the latest receipt when
there is verified progress and current user authorization. Prior approval terms
that explicitly limit new sends still apply. Reconcile unfinished sends before
another request. A revision with an adverse verdict requires remediation.

## Authorization

For an authorization v2 version review, obtain the user's decision on the new
materials. Issue a new approval with `--supersedes` pointing to the preceding
task approval. Its material scope includes the latest passed receipt, changes,
verification and consumer check. Add the approval chain and decision sources to
`files`. Pass the active event as `--task-approval` with `--version-review` and
`--previous`. For remediation, bind the superseding event for the corrected
materials and use the immediate previous receipt. The receipt retains its
original version parent and permission.

Legacy task approvals can carry `allow_version_rechecks: true`. For legacy
or controlled submissions with a separate decision, bind a
`research-session/version-approval/v1` record and invoke
`--version-approval "<record>"`:

```json
{
  "schema": "research-session/version-approval/v1",
  "project_id": "team/example-study",
  "review_id": "example-point-1",
  "point": 1,
  "previous": {"path": "<latest pass>", "sha256": "<receipt SHA>"},
  "approval_source": {"path": "<separate user decision>", "sha256": "<source SHA>"},
  "task_approval": {"path": "<current task approval>", "sha256": "<task SHA>",
                    "task_id": "<unchanged task ID>"},
  "revoked": false
}
```

The host verifies the user's version-review decision. Include `task_approval`
for a reusable task authorization, including verified legacy task approvals.
A verified per-action decision uses the same record without `task_approval`
and applies only to the stated action. For a successor approval, bind its
immediate predecessor by path and SHA-256 and follow the claimed approval chain.

### Starting a legacy v1 task from a passed revision

When the old task cannot cover a new version review, obtain separate approval
for a new autonomous task scoped to this object and point. Its initial approval
uses a new `task_id` and `started_at`, binds the new user decision, and includes
`version_continuation` with the proofs below:

```json
{
  "previous": {"path": "<task approval bound by the pass>", "sha256": "<task SHA>"},
  "receipt": {"path": "<latest passed receipt>", "sha256": "<receipt SHA>"}
}
```

Bind all historical approval records and their decision sources. The first send
uses the bound pass as its version predecessor. Apply the original v1 limits to
the old task and check same-object claims, fresh progress and unresolved attempts.

## Report and consumer contracts

### Resuming an explicitly stopped task

For legacy v1 recovery, record the verified terminal state with
`audit_dispatch.py --register-task-stop <terminal> --task-approval <final-v1-approval>`.
The initial `research-session/review-task/v1` successor binds `resumption`:

```json
{
  "resumption": {
    "previous": {"path": "<old task approval>", "sha256": "<SHA256>"},
    "receipt": {"path": "<old final adverse receipt>", "sha256": "<SHA256>"},
    "terminal": {"path": "<old terminal record>", "sha256": "<SHA256>"},
    "ended_at": "<terminal observation time, with timezone>"
  }
}
```

Keep the new task's real `task_id`, `started_at` and user decision source.
This initial link goes in place of `continuation`. The previous task must cover the same project, review IDs and points; its ID and start
cannot be reused. Bind both approval sources, both tasks, the final adverse
receipt and terminal record in `files`. The terminal record must contain
`task_id`, a nonempty `status`, `observed_at`,
`terminal_for_current_user_authorization: true`, and
`review.receipt: {path,sha256}` matching the linked final receipt.
The receipt must be counted, error-free and adverse, with its original
task binding; receipt time <= terminal time < new task start.

These checks bind records, not the human identity or semantic truth of the
termination; the host must verify those before constructing the new approval.
The first resumed remediation uses the exact linked final receipt. Later rounds
retain normal adjacency, progress evidence and closure requirements.
Resumption records and terminal evidence alone are not remediation progress.

The CLI retains the same object, point, cycle, revision, original decisions and
all send history. A legacy request ceiling remains cumulative from the earliest
linked start. Check current scope, explicitly approved limits, unknown-send locks,
scientific gates and consumer compatibility before sending. For remediation,
bind the current task approval and the original version decision.
Project consumers must support these distinctions before execution.

`audit_dispatch.py --show-contract --point N` and `--validate-report "<receipt>"`
use the same parser as dispatch. `context` distinguishes formal/isolated-candidate
scope, initial/remediation/version-initial stage, report contract and material
revision, separately from `plugin_version`. Historical plugin versions absent
from the receipt remain `not_recorded`. V1 historical context is inferred only from verifiable fields.
Project-specific extension fields remain project-owned.

### Read-only Python consumer API

`scripts/review_receipt.py` is a supported, standard-library-only module. Project
consumers may load its exact path and SHA-256 in an isolated interpreter instead
of relying on `sys.path` or whichever plugin version happens to be installed.
New configurations must bind that module; never rewrite a signed old run card.

`inspect_receipt(path, checklist_count, *, raw=None)` returns `receipt`, `context`
and `diagnostics`. Optional `raw` supplies already hash-verified receipt bytes.
The caller remains responsible for pinning the receipt itself. Inspection verifies
the frozen package and prefix, raw appendix and normalized report agreement, and
the immediate v2 parent's SHA. It reads only receipt/package/parent evidence.
It sends no request, writes no state and returns no execution approval.

Native historical v1.2 reports need not contain candidate-only `claim_checks`,
`finding_ids` or `missing_evidence` fields. A readable unfinished report remains
history only. Claim scope, closure-chain coverage, current authorization, input
bindings, resources and execution safety remain the project's responsibility.
A complete current claim review can establish fresh coverage; omitted current
claims can inherit coverage only through an unbroken matching scope. Missing old
markers must never be invented or silently treated as current coverage.

The existing `audit_dispatch` parser/receipt functions remain supported wrappers.
Consumer code or package-material changes use the existing authorized version
review route and fresh evidence; this API adds no corrective-send exception.

Ordinary reviews continue to produce v1. Version chains produce
`research-session/review/v2`, with `revision >= 2`, `context`, `version_parent`
and `binding.version`. The previous pass does not certify the new revision.
Version remediation binds its immediate preceding v2 receipt and preserves the
version parent and permission. Old-client rollback must be tested for refusal.

Consumer evidence uses `research-session/consumer-check/v1`:
`target{receipt_schema,revision,round}`, `compatible`, `reason`,
`evidence[{path,sha256}]`, and `basis`. A static counterexample has
`compatible:false,basis:"static_counterexample"` and exact consumer/source
evidence. Positive compatibility additionally requires a SHA-bound successful
`verification{path,sha256}` and its input/log artifacts in `evidence`.
The target must match the contemplated receipt. The preflight never runs commands
from a record, certifies reviewer identity or grants project execution permission.
Missing or stale consumer evidence is unchecked, not compatible.
