"""Exercise the v2 plan and its approval through the guard CLI."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from test_session_guard import default_actions, invoke, start


def pin(path):
    path = Path(path)
    return {"path": str(path.resolve()), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def write_json(path, value):
    path = Path(path)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def records(tmp_path, edit=None):
    actions = [{key: value for key, value in action.items() if key != 'seconds'}
               for action in default_actions()]
    actions[-1]['condition'] = 'The user requests a draft after verification.'
    plan = {'schema': 'research-session/autonomous-plan/v2', 'task_id': 'plan-task',
            'project_id': 'fixture/project-991', 'actions': actions}
    if edit:
        edit(plan)
    plan_path = write_json(tmp_path / 'plan.json', plan)
    source = tmp_path / 'user-decision.md'
    source.write_text('Approve the actions in this exact plan.', encoding='utf-8')
    approval = write_json(tmp_path / 'approval.json', {
        'schema': 'research-session/task-approval/v2', 'task_id': plan['task_id'],
        'approver': pin(source), 'revoked': False,
        'scope': {'project_id': plan['project_id'], 'review_ids': ['plan-task'],
                  'points': [1], 'materials': [pin(plan_path)]},
    })
    return {'plan': plan_path, 'approval': approval, 'state': tmp_path / 'state.json'}


def test_plan_v2_claims_in_dependency_order(tmp_path):
    record = records(tmp_path)
    code, result = start(record)
    assert code == 0, result
    state = record['state']
    code, result = invoke('claim', '--state', state, '--action', 'verify')
    assert code == 2 and 'dependencies' in result['error'], result
    for action in ('inspect', 'verify', 'draft'):
        assert invoke('next', '--state', state)[1]['action']['id'] == action
        code, result = invoke('claim', '--state', state, '--action', action)
        assert code == 0 and result['action']['status'] == 'in_flight', result
        assert 'seconds' not in result['action']
        assert invoke('claim', '--state', state, '--action', action)[0] == 2
        assert invoke('complete', '--state', state, '--action', action, '--evidence', 'checked')[0] == 0
    assert invoke('next', '--state', state)[1]['reason'] == 'all_actions_complete'


@pytest.mark.parametrize('inactive', ['revoked', 'superseded'])
def test_inactive_authorization_preserves_only_claimed_progress(tmp_path, inactive):
    project = tmp_path / 'project-991-fixture'
    approvals = project / 'approvals'
    approvals.mkdir(parents=True)
    write_json(project / '.review-project.json', {'project_id': 'fixture/project-991'})
    record = records(tmp_path)
    record['approval'] = record['approval'].rename(approvals / 'approval.json')
    assert start(record)[0] == 0
    state = record['state']
    assert invoke('claim', '--state', state, '--action', 'inspect')[0] == 0
    events = project / 'authorization-events'
    events.mkdir()
    decision = project / 'change.md'
    decision.write_text(f'The user authorizes this plan to be {inactive}.', encoding='utf-8')
    if inactive == 'revoked':
        write_json(events / 'revocation.json', {
            'schema': 'research-session/authorization-revocation/v1', 'approval': pin(record['approval']),
            'approver': pin(decision), 'revoked_at': '2026-12-10T00:00:00+00:00',
        })
    else:
        approval = json.loads(Path(record['approval']).read_bytes())
        approval.update(approver=pin(decision), supersedes=pin(record['approval']))
        write_json(events / 'successor.json', approval)
    before = state.read_bytes()
    code, rejected = invoke('pause', '--state', state, '--reason', 'should be rejected')
    assert code == 2 and inactive in rejected['error'], rejected
    assert state.read_bytes() == before
    assert invoke('complete', '--state', state, '--action', 'inspect', '--evidence', 'checked')[0] == 0
    code, rejected = invoke('claim', '--state', state, '--action', 'verify')
    assert code == 2 and inactive in rejected['error'], rejected
    code, status = invoke('status', '--state', state)
    assert code == 0 and status['authorization_state'] == inactive, status
    assert status['counts']['completed'] == 1


def test_concurrent_claim_allows_one_winner(tmp_path):
    record = records(tmp_path)
    assert start(record)[0] == 0
    state = record['state']
    script = Path(__file__).resolve().parents[2] / 'scripts' / 'session_guard.py'
    command = [sys.executable, '-B', str(script), 'claim', '--state', str(state), '--action', 'inspect']
    first = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    second = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    results = [first.communicate(), second.communicate()]
    codes = sorted([first.returncode, second.returncode])
    assert codes == [0, 2], results
    saved = json.loads(state.read_bytes())
    assert saved['actions']['inspect']['status'] == 'in_flight'
    assert saved['actions']['inspect']['attempts'] == 1


def test_plan_byte_drift_cannot_use_the_same_approval(tmp_path):
    record = records(tmp_path)
    assert start(record)[0] == 0
    path = record['plan']
    path.write_bytes(path.read_bytes() + b'\n')
    code, result = invoke('next', '--state', record['state'])
    assert code == 2 and 'plan hash drift' in result['error'], result


@pytest.mark.parametrize(('edit', 'error'), [
    (lambda plan: plan.update(deadline='2099-01-01T00:00:00Z'), 'unknown fields'),
    (lambda plan: plan['actions'][0].update(requires=['verify']), 'earlier action'),
    (lambda plan: plan['actions'][0].update(kind='shell'), 'action kind'),
    (lambda plan: plan['actions'][-1].update(condition='  '), 'trigger condition'),
    (lambda plan: plan['actions'][-1].update(requires=[]), 'earlier action'),
])
def test_invalid_v2_plan_is_rejected(tmp_path, edit, error):
    code, result = start(records(tmp_path, edit))
    assert code == 2 and error in result['error'], result


def test_approval_must_bind_exact_plan_at_start(tmp_path):
    record = records(tmp_path)
    approval = json.loads(record['approval'].read_bytes())
    other = write_json(tmp_path / 'other.json', {'artifact': 'different'})
    approval['scope']['materials'] = [pin(other)]
    write_json(record['approval'], approval)
    code, result = start(record)
    assert code == 2 and 'does not bind this plan' in result['error'], result
