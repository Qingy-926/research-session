"""Exercise the v2 plan and its approval through the guard CLI."""

import json

import pytest

from test_authorization_v2 import pin, write_json
from test_session_guard import default_actions, invoke, start


def records(tmp_path, edit=None):
    actions = [{key: value for key, value in action.items() if key != 'seconds'}
               for action in default_actions()]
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


def test_late_revocation_blocks_new_claim_but_preserves_progress(tmp_path):
    record = records(tmp_path)
    assert start(record)[0] == 0
    state = record['state']
    assert invoke('claim', '--state', state, '--action', 'inspect')[0] == 0
    events = tmp_path / 'authorization-events'
    events.mkdir()
    write_json(events / 'revocation.json', {
        'schema': 'research-session/authorization-revocation/v1', 'approval': pin(record['approval']),
        'revoked_at': '2026-12-10T00:00:00+00:00',
    })
    assert invoke('complete', '--state', state, '--action', 'inspect', '--evidence', 'checked')[0] == 0
    code, rejected = invoke('claim', '--state', state, '--action', 'verify')
    assert code == 2 and 'revoked' in rejected['error'], rejected
    code, status = invoke('status', '--state', state)
    assert code == 0 and status['authorization_state'] == 'revoked', status
    assert status['counts']['completed'] == 1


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
