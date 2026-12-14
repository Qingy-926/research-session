# Continuity and version reviews

## Project configuration and offline inspection

Existing layouts need no change. A `.review-project.json` containing only
`project_id` still means `01-资料/reviews`. Optional `reviews_dir` must be relative
to the project root, scanned, and free of symlinks/junctions. Configuration cannot
create a fresh review history; changing the object or protocol goal starts a new
review object.

```json
{"project_id": "team/example-study", "reviews_dir": "evidence/review"}
```

Use the skill root actually loaded in the host:

```bash
python -B "$PLUGIN_ROOT/scripts/review_preflight.py" \
  --pack "<original pack>" --inputs "<current inputs.json>" --point 1 \
  --receipt "<historical receipt>" --task-approval "<current authorization>"
```

The command does not send, write the ledger or read credentials. To inspect a
separate candidate pack, pass `--previous` in place of `--receipt`. Output keeps
the `ready` and exit-code meanings; `files`, `authorization`, `send_state`,
`blocked_conditions` and `domain` report local facts. An unresolved send sets
`send_state.state=unresolved_send` and is not ready to send.

## Version submission

Use `--version-review --previous "<latest passed receipt>"` only when the same
research object and point have changed. A changed research question or protocol
goal is a new object. Keep the previous receipt and its pack intact.

Supply an independent new pack. `inputs.json` adds `version_changes`; each row
declares `kind` as `modified`, `added`, `deleted` or `renamed`:

```json
{
  "kind": "modified",
  "old": {"path": "<reviewed source>", "sha256": "<old SHA>"},
  "new": {"path": "<current source>", "sha256": "<new SHA>"}
}
```

Added rows omit `old`; deleted rows omit `new`; renamed rows give both distinct
paths. The old SHA must appear in the previous receipt and the new SHA must be a
current input. At least one substantive change is required; approval, receipt and
package artifacts do not count. All declared rows are checked, but unrelated
unchanged files need no separate proof.

Dispatch `--dry-run` and the atomic claim both check the latest passed
predecessor in registered history. Inside the ledger lock the CLI rechecks inputs
and permission, allocates `revision`, then records intent. One competing process
can send. Version rounds start at 1; later remediation keeps the version parent.
A revision with an adverse verdict requires remediation and fresh progress.

## Authorization

For a version review, obtain the user's decision on the new materials and issue an
authorization covering this object and point. Pass it as `--task-approval` with
`--version-review` and `--previous`; no separate `--version-approval` is needed.

Legacy or controlled submissions may instead bind a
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
  "revoked": false
}
```

The host verifies the user's decision. Previous authorization chains, task
resumption records and format corrections belong to the old protocol; historical
receipts remain readable but do not grant new sends.

## Report and consumer contracts

`audit_dispatch.py --show-contract --point N` and `--validate-report "<receipt>"`
use the same parser as dispatch. `context` distinguishes formal/isolated-candidate
scope, initial/remediation/version-initial stage, report contract and material
revision, separately from `plugin_version`. Historical plugin versions absent from
the receipt remain `not_recorded`.

### Read-only Python consumer API

Import `inspect_receipt` from `research_session.review.reader` (standard library
only). Pin and verify the whole package tree by path and SHA-256 before importing
it in an isolated interpreter. The legacy shim alone does not identify the reader.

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

New receipts use `research-session/review` with `format: 1`. Ordinary reviews set
`lineage.parent` to null and `review.revision` to 1. Version chains set
`lineage.parent`, `review.revision >= 2` and `binding.version`; the previous pass
does not certify the new revision. Historical v1/v2 receipts remain readable
through the compatibility adapter.
