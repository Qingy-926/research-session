# repro_governance plugin invocation (cross-client, via Git Bash)

## Unified entry

Implementation lives in the `research_session` package. Prefer the package
entry from the plugin root, or add that root to `PYTHONPATH` when the working directory matters. `scripts/*.py` remain compatibility shims for one release cycle:

```bash
python -m research_session review dispatch --probe
python -m research_session review preflight --pack <pack> --point 2 --inputs <inputs.json>
python -m research_session figure list templates
```

The legacy paths in this document still work and keep the same stdout, exit
codes and JSON contracts.

## Location and invocation

- Set `PLUGIN_ROOT` to the independently installed public plugin root; do not assume a marketplace or shared-skill location.
- For a shared entry linked to a complete plugin installation, resolve the loaded `SKILL.md` path first; its skill directory is `<PLUGIN_ROOT>/skills/research-session`. Related skills are readable at `<PLUGIN_ROOT>/skills/<name>/SKILL.md` even when the host exposes only the shared entry. Do not copy a single skill directory and assume the plugin-level CLI or manifests were installed.
- CLI: `$PLUGIN_ROOT/scripts/repro_governance.py`, standard library only.
- stdout is UTF-8 JSON; use a UTF-8 terminal.

```bash
python "$PLUGIN_ROOT/scripts/repro_governance.py" <subcommand> --profile "<absolute profile.json path>"
```

## Eleven subcommands

| Command | Purpose | Typical time |
|---|---|---|
| status | Overview health check, preflight-style output | Optional fourth opening step |
| init | Initialize profile | First project integration |
| audit-paper | Paper audit | Before reproduction |
| freeze-protocol | Bind criteria to SHA-256 | Finalizing preregistration |
| preflight | Pre-execution checks | Before training/evaluation |
| verify-matrix | Matrix completeness | After grid results |
| audit-metrics | Metric audit | Before registration |
| verdict | Verdict semantics: BLOCKED / CRITERIA_MET / CRITERIA_NOT_MET | Closeout |
| snapshot-code | Code snapshot | Before execution |
| audit-logs | Log governance | Closeout |
| archive | Archive | End of project stage |

## Exit and verdict semantics

- `0` means pass; **CRITERIA_NOT_MET can also return exit 0**. Read JSON `failures` and `decision`, not just the exit code.
- `2` means missing evidence or failure. Report failures honestly; stop dependent steps, continue authorized work that does not depend on them, and do not relax gates.

## Independent review entry and read-only continuity check

The read-only check reports `files`, `authorization`, `send_state`,
`blocked_conditions` and `domain`. A stale hash does not suppress other facts.
Read the action and all missing conditions; retain the old exit/ready/gate
meanings. `blocked_steps` keeps its legacy action list. Details are in
[continuity and version reviews](review/continuity-version-review.md).

Resolve the path of the `skills/research-session/SKILL.md` loaded by the host, then take its plugin root as `PLUGIN_ROOT`. If the loaded path cannot be established, report the missing path and pause dependent dispatch.

Use the same root for `scripts/audit_dispatch.py`, `scripts/review_point.py`, `scripts/review_evidence.py` and `scripts/review_preflight.py`. The read-only preflight reads local files and existing ledger entries without writing history, loading provider configuration or contacting a service.

```bash
PLUGIN_ROOT="<absolute root of the plugin version loaded by this session>"
python -B "$PLUGIN_ROOT/scripts/review_preflight.py" \
  --pack "<original bound pack>" --point 2 --inputs "<inputs.json>" --receipt "<old receipt>"
```

Inspect `files` and `receipt_current` separately from `ready`. Exit 0 only confirms local inspection. The reported paths, versions and hashes identify the loaded code and criteria. They cannot verify the live route or grant send permission. Registration, finalization and automatic reruns still require their own gates. Use `audit_dispatch.py --dry-run` to preview the request with its configured route and current review history.

To preview a history import without touching the target ledger, use `python -B "$PLUGIN_ROOT/scripts/audit_dispatch.py" --ledger-backfill <project-root> --ledger-dir <target-directory> --dry-run`. Review `would_append` and coverage; only omit `--dry-run` for an authorized append. See [ledger history](review/independent-review.md) for the difference from review preflight.

## Profile lookup fallback

1. Project root `governance-profile.json`.
2. `02-执行/governance/profile.json`.
3. Pointers in project `CLAUDE.md` or `README.md`.
4. If absent, report plugin not integrated and follow the normal process: skill §§1–6 do not depend on the plugin. You may propose `init`; do not create it unilaterally.

## Observed smoke test (2026-09-18, Git Bash)

`status` with a nonexistent profile returned **exit 2** and JSON:

```json
{
  "action": "preflight",
  "passed": false,
  "checks": [],
  "failures": [
    {"check": "profile", "context": "",
     "error": "[Errno 2] No such file or directory: '<传入路径>'"}
  ],
  "limitations": ["Checks validate recorded evidence; human/AI semantic review and truthful upstream artifacts remain necessary."],
  "generated_at": "<UTC 时间戳，+00:00>"
}
```

There was no Chinese output or mojibake on this path; JSON used ASCII escapes and timestamp was UTC.

## Boundaries

- Do not copy the plugin script into a project; always call the absolute path above so upgrades remain in the plugin directory.
- Give `--output` a **new path**. The plugin refuses to overwrite existing files to protect evidence; do not bypass it.
- The plugin performs mechanical checks only. Its `limitations` states: “Checks validate recorded evidence; human/AI semantic review and truthful upstream artifacts remain necessary.” Semantic review and upstream artifact truth still require human/AI judgment.
