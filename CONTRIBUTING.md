# Contributing

Thanks for improving research-session. This project is small on purpose: skills plus
standard-library scripts, no runtime dependencies, no telemetry.

## Before you start

- Open an issue (or use the local templates in `.github/ISSUE_TEMPLATE/` while the repository
  is not published) before large changes.
- Keep changes scoped. Do not rewrite review contracts, scientific gates, or ledger semantics
  to make code simpler.
- Do not add third-party runtime dependencies. Tests may use pytest only.

## Run the tests

From the repository root, offline:

```bash
python tools/check.py --quick      # compile, domain audit, contract smoke set
python tools/check.py              # everything except the slow rendering suite
python tools/check.py --all        # include tests marked slow
```

Plain `pytest` still works and runs every test:

```bash
python -m pytest tests -p no:cacheprovider -q -ra
```

Documentation-only checks:

```bash
python -m pytest tests/test_docs_consistency.py -p no:cacheprovider -q
```

Tests must not access the network, the host caches, or real project ledgers. Skips are
acceptable only with an explicit reason (for example, host loading or a live provider).

`tests/conftest.py` blocks non-loopback connections in every test unless
`RESEARCH_SESSION_ALLOW_LIVE=1` is set. Live tests must be marked `live` and require both
that variable and an explicit provider configuration; they stay skipped by default. The
manual `.github/workflows/live-provider.yml` job is unverified until it is run.

## Pre-submit checklist

- [ ] `pytest` passes locally; no new failure and no unexplained skip.
- [ ] Both `plugin.json` files still agree on `version`, `license`, `repository`, and metadata.
- [ ] `README.md` capability matrix and skill links still match the `skills/` tree.
- [ ] `CHANGELOG.md` has an entry for the version being changed.
- [ ] No private paths, private project names, credentials, or real ledger data in the diff.
- [ ] New behavior has a regression test; bug fixes include a test that fails before the fix.

## Pull request expectations

- One logical change per pull request; explain what changed and why.
- Link the issue and the evidence (test output or a small reproduction).
- Keep commit titles imperative and scoped, for example `docs: add release rollback steps`.
- Reviewers may ask for a smaller diff or for a failing test first. That is expected.
- Do not include generated caches, virtual environments, logs, or backup files.

## Scientific gates that must not be weakened

Any contribution must preserve:

- The three independent review points (before execution, before registration, before final
  reporting).
- Evidence binding and input hashes; `review_completed` stays separate from `gate_passed`.
- Append-only send intents, single-use replacements and no automatic resend.
- A changed source and fresh successful verification covering it for each open blocker.
- Budget, authorization, and data boundaries; passing a gate grants no new permission.
- Verification of original receipt and package bytes, including the pre-review prefix.

## Adding a skill

1. Create `skills/<skill-name>/SKILL.md` with `name` and `description` front matter; the
   directory name must equal the front-matter `name`. Use one concise English sentence
   in plain ASCII describing the distinguishing request. Link to the canonical procedure
   in the body. Do not put paths or workflow instructions in the description.
2. Add a routing row to [the canonical entry](references/entry/research-session.md) only if the skill is user-facing.
3. Update the README capability matrix and the version in both manifests when releasing.
4. Add one distinct natural-language `prompt` and a discriminating set of English
   `triggers` to [the trigger cases](evals/cases/skill-triggers.json). Run `python evals/run.py`.
   This offline check verifies coverage, uniqueness and front matter, not model behavior.
   For a host replay, send only the prompt in a fresh read-only session with the candidate
   skills, without naming the expected skill. Check the native selection event and a
   successful read of the linked candidate document. Record extra skills separately.

## Adding a domain pack

A domain pack carries judgment, templates and checks that belong to one research
domain rather than to the core. Start from the scaffold:

```bash
python tools/new_domain.py my-domain --description "What this domain reviews"
python tools/new_domain.py my-domain --description "..." --with-renderer
python tools/check_domains.py --run-checks
```

Rules:

1. A pack must not contain project numbers, absolute paths, real results or
   project conclusions; `tests/test_domain_packs.py` enforces this.
2. The core must not name a pack's templates. Register them in the pack's
   `render/RENDERERS` and declare them in `templates/index.json`.
3. Set `requires` when the pack depends on newer core behavior, and bump
   `version` for any behavior change.
4. Declare mechanical checks under `checks/`; they run only when the caller asks
   (`domain check --run-checks`), so keep them offline and deterministic.
5. Keep the pack's review criteria in `review.md`; see
   [domain packs](docs/domains.md) for the full contract.

## Changing a contract

- Additive optional fields keep the current major version.
- Removing fields, changing meaning, or changing enum semantics requires a new
  `*.v2.json`; keep v1 valid for at least one release cycle.
- Record the change (date, version, field, reason, migration) in `contracts/README.md`.

## Feedback

Use GitHub Issues once the repository is published; until then, use the issue templates in
`.github/ISSUE_TEMPLATE/` and keep reports local. Never paste credentials, private project
data, or ledger contents into an issue.
