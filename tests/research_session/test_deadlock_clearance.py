"""文件缺失型卡死：根因排除与独立审核解除。"""
import hashlib
import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'scripts'))
import review_ledger as l


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def setup(tmp_path, name='project-992'):
    project = tmp_path / name
    canonical = project / '01-资料' / 'reviews'
    canonical.mkdir(parents=True)
    broken = project / 'tests' / 'case' / 'broken.review.json'
    broken.parent.mkdir(parents=True)
    broken.write_text('{not json', encoding='utf8')
    home = tmp_path / 'ledger'
    scope = {'project_id': l.project_identity(str(project)),
             'project_root': str(project), 'canonical': str(canonical)}
    l.scan_and_register(str(project), scope['project_id'], str(canonical), str(home))
    row = next(x for x in l.read_entries(str(home)) if x['kind'] == 'unreadable')
    return scope, home, broken, row


def summary(scope, home):
    return l.summarize(l.read_entries(str(home)), scope['project_id'], 'review', 1,
                       scope['canonical'])


def attested(home, row, category='misregistered_fixture', **overrides):
    base = home.parent
    evidence = base / 'evidence.txt'
    evidence.write_text('independent review notes', encoding='utf8')
    record = base / 'review-output.txt'
    record.write_text('reviewer transcript', encoding='utf8')
    document = {
        'schema': l.DEADLOCK_SCHEMA, 'target': l._deadlock_target_keys(row),
        'category': category, 'reviewer': 'independent-reviewer', 'operator': 'operator',
        'reviewed_at': '2026-12-01T10:00:00+08:00',
        'basis': 'Confirmed the path is a pytest basetemp artifact from an earlier scan.',
        'limitations': 'Path existence verified on this machine only.',
        'evidence': [{'path': str(evidence), 'sha256': sha(evidence)}],
        'review_record': {'path': str(record), 'sha256': sha(record)},
    }
    document.update(overrides)
    attestation = base / 'deadlock-attestation.json'
    attestation.write_text(json.dumps(document), encoding='utf8')
    return l.resolve_deadlock(str(home), row['entry_id'], str(attestation), sha(attestation))


def test_pytest_basetemp_dirs_are_not_scanned(tmp_path):
    project = tmp_path / 'project-993'
    canonical = project / '01-资料' / 'reviews'
    canonical.mkdir(parents=True)
    bad = project / 'tests' / '.pytest_tmp_p028_doctor_20261129_green' / 'case' / 'a.md.review.json'
    bad.parent.mkdir(parents=True)
    bad.write_text('{bad', encoding='utf8')
    home = tmp_path / 'ledger'
    scope = {'project_id': l.project_identity(str(project)),
             'project_root': str(project), 'canonical': str(canonical)}
    result = l.scan_and_register(str(project), scope['project_id'], str(canonical), str(home))
    assert result['coverage']['unreadable_count'] == 0
    assert not any(x['kind'] == 'unreadable' for x in l.read_entries(str(home)))


def test_unreadable_is_cleared_by_reviewed_attestation_and_rechecked(tmp_path):
    scope, home, broken, row = setup(tmp_path)
    blocked = l.blocking_reason(summary(scope, home))
    assert blocked is not None and blocked[0] == 'ledger'
    before = (home / 'ledger.jsonl').read_bytes()
    attested(home, row)
    assert (home / 'ledger.jsonl').read_bytes().startswith(before)
    assert l.blocking_reason(summary(scope, home)) is None
    (home.parent / 'evidence.txt').write_text('edited after review', encoding='utf8')
    assert l.blocking_reason(summary(scope, home)) is not None


def test_revocation_restores_blocking(tmp_path):
    scope, home, broken, row = setup(tmp_path)
    attested(home, row)
    assert l.blocking_reason(summary(scope, home)) is None
    l.revoke_deadlock_resolution(str(home), row['entry_id'], 'second review found real history')
    assert l.blocking_reason(summary(scope, home)) is not None


def test_receipt_cannot_be_cleared_as_removed_artifact(tmp_path):
    scope, home, broken, row = setup(tmp_path)
    project = pathlib.Path(scope['project_root'])
    receipt = project / 'tests' / 'case' / 'fixture.review.json'
    receipt.write_text(json.dumps({'binding': {'review_id': 'review', 'point': 1},
                                   'report': {'decision': '通过'}, 'round': 1}), encoding='utf8')
    l.scan_and_register(scope['project_root'], scope['project_id'], scope['canonical'], str(home))
    target = next(x for x in l.read_entries(str(home)) if x['kind'] == 'receipt')
    with pytest.raises(ValueError):
        attested(home, target, category='artifact_removed')


@pytest.mark.parametrize('recovered', ['missing', 'different_bytes', 'original_bytes'])
def test_receipt_recovered_requires_retained_original_bytes(tmp_path, recovered):
    scope, home, _, _ = setup(tmp_path)
    receipt = pathlib.Path(scope['project_root']) / 'tests' / 'case' / 'original.review.json'
    original = json.dumps({'binding': {'review_id': 'review', 'point': 1},
                           'report': {'decision': '通过'}, 'round': 1}).encode('utf8')
    receipt.write_bytes(original)
    l.scan_and_register(scope['project_root'], scope['project_id'], scope['canonical'], str(home))
    target = next(x for x in l.read_entries(str(home)) if x['kind'] == 'receipt')
    receipt.unlink()
    before = (home / 'ledger.jsonl').read_bytes()
    assert summary(scope, home)['missing_receipts']

    evidence = []
    if recovered != 'missing':
        retained = tmp_path / 'recovered.review.json'
        retained.write_bytes(original if recovered == 'original_bytes' else original + b'\n')
        evidence = [{'path': str(retained), 'sha256': sha(retained)}]
    if recovered != 'original_bytes':
        with pytest.raises(ValueError, match='证据绑定无效'):
            attested(home, target, category='receipt_recovered',
                     **({'evidence': evidence} if evidence else {}))
        assert (home / 'ledger.jsonl').read_bytes() == before
        assert summary(scope, home)['missing_receipts']
        return

    attested(home, target, category='receipt_recovered', evidence=evidence)
    assert not summary(scope, home)['outside_receipts']
    assert not summary(scope, home)['missing_receipts']
    retained.unlink()
    assert summary(scope, home)['missing_receipts']


@pytest.mark.parametrize('registered_in_canonical', [True, False])
def test_receipt_recovery_preserves_the_no_duplicate_first_review_guard(tmp_path, registered_in_canonical):
    project = tmp_path / 'project-992'
    canonical = project / '01-资料' / 'reviews'
    canonical.mkdir(parents=True)
    scope = {'project_id': l.project_identity(str(project)),
             'project_root': str(project), 'canonical': str(canonical)}
    home = tmp_path / 'ledger'
    receipt = (canonical if registered_in_canonical else project) / 'original.review.json'
    receipt.write_text(json.dumps({'binding': {'review_id': 'review', 'point': 1},
                                   'report': {'decision': '通过'}, 'round': 1}), encoding='utf8')
    l.scan_and_register(str(project), scope['project_id'], str(canonical), str(home))
    target = next(x for x in l.read_entries(str(home)) if x['kind'] == 'receipt')
    retained = receipt.rename(tmp_path / 'recovered.review.json')
    attested(home, target, category='receipt_recovered',
             evidence=[{'path': str(retained), 'sha256': sha(retained)}])
    status = summary(scope, home)
    assert not status['missing_receipts']
    assert not status['outside_receipts']
    assert bool(status['canonical_receipts']) is registered_in_canonical

    binding = {'review_id': 'review', 'point': 1, 'pack_sha256': 'a' * 64, 'model': 'fixture-model'}
    claim = l.claim_send(str(home), scope, binding, str(project / 'fresh-pack.md'), 1)
    assert not claim['claimed']
    stage, _, details = claim['reason']
    assert stage == 'review_history'
    assert [row['entry_id'] for row in details['ledger_entries']] == [target['entry_id']]


def test_template_rejects_unknown_entry(tmp_path):
    scope, home, broken, row = setup(tmp_path)
    with pytest.raises(ValueError):
        l.deadlock_attestation_template(str(home), 'not-an-entry')
