"""Dispatch v2 approvals through the CLI, ledger and loopback transport."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from test_authorization_v2 import pin, write_json
from test_unknown_replacement import client as client_fixture, ledger, reserve, task
from test_review_point import confirm, run_point
import review_preflight

client = client_fixture


def approval(client, name, *, supersedes=None, replacement_of=None, include=(), task_id='fixture-task'):
    manifest = json.loads(client.manifest.read_bytes())
    source = client.project / (name + '.md')
    source.write_text(f'User decision {name}. A replacement may duplicate delivery and billing.',
                      encoding='utf-8')
    prior_files = {row['path'] for row in manifest['files']}
    manifest['files'].extend(pin(path) for path in include if str(path) not in prior_files)
    if supersedes:
        old = json.loads(supersedes.read_bytes())
        history = {str(supersedes), old['approver']['path']}
    else:
        history = set()
    event = write_json(client.project / (name + '.json'), {
        'schema': 'research-session/task-approval/v2', 'task_id': task_id,
        'approver': pin(source), 'revoked': False,
        'scope': {'project_id': ledger.project_identity(client.project),
                  'review_ids': [client.review_id], 'points': [1],
                  'materials': [row for row in manifest['files'] if row['path'] not in history]},
        'supersedes': pin(supersedes) if supersedes else None, 'replacement_of': replacement_of,
    })
    manifest['files'].extend([pin(event), pin(source)])
    write_json(client.manifest, manifest)
    return event, source


def dispatch(client, pack, event, *options, previous=None):
    run, outcome = client.invoke(pack, previous, extra=['--task-approval', str(event),
                                                       '--timeout', '5', *options])
    return run.returncode, outcome


def test_issue_cli_pins_the_user_decision_and_does_not_overwrite(client):
    source = client.project / 'decision.md'
    source.write_text('User approves the listed input for independent review.', encoding='utf-8')
    events = client.project / 'authorization-events'
    events.mkdir()
    event = events / 'approval.json'
    url = f'http://127.0.0.1:{client.server.server_port}/v1/responses'
    config = write_json(client.project / 'provider.json', {
        'url': url, 'provider': 'responses', 'api_key_env': None, 'model': 'fixture-review-model',
    })
    command = [sys.executable, '-B', str(task.closure.ROOT / 'scripts' / 'review_task.py'),
               'issue', '--output', str(event), '--approver', str(source),
               '--inputs', str(client.manifest), '--project-id', ledger.project_identity(client.project),
               '--task-id', 'fixture-task', '--point', '1', '--provider-config', str(config)]
    run = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', timeout=15)
    assert run.returncode == 0, run.stdout + run.stderr
    raw = event.read_bytes()
    assert json.loads(raw)['approver']['sha256'] == pin(source)['sha256']
    assert Path(json.loads(raw)['approver']['path']).resolve() == source.resolve()
    assert json.loads(raw)['scope']['recipient'] == {'url': url, 'provider': 'responses', 'api_key_env': None}
    client.update_manifest(extra=[event, source])
    code, outcome = dispatch(client, client.pack(), event, '--provider-config', str(config))
    assert code == 0 and outcome['gate_passed'], outcome
    again = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', timeout=15)
    assert again.returncode == 2 and event.read_bytes() == raw


def test_scope_order_and_remediation_with_superseding_material_pin(client):
    event, source = approval(client, 'initial')
    client.adverse()
    code, outcome, run = run_point(client, client.pack(), approval=event)
    assert code == 3, run.stdout + run.stderr
    assert outcome['work_order'][0]['id'] == 'B1'
    assert outcome['work_order'][0]['authorization_state'] == 'active'
    assert outcome['requirements']['authorization_state'] == 'active'
    previous = Path(outcome['receipt'])
    original = previous.read_bytes()
    client.progress(2)
    successor, _ = approval(client, 'remediation', supersedes=event, include=(event, source))
    task.closure.Proxy.response = task.closure.report()
    task.closure.Proxy.response['closed_findings'] = [
        {'id': 'B1', 'status': '已解决', 'evidence': 'Verified changed threshold.'}]
    code, result = dispatch(client, client.pack('round-2.md'), successor, previous=previous)
    assert code == 0, result
    assert result['round'] == 2 and result['gate_passed']
    assert previous.read_bytes() == original and len(task.closure.Proxy.requests) == 2


@pytest.mark.parametrize('checklist_only', [False, True])
def test_recheck_current_progress_with_successor_is_read_only(client, checklist_only):
    event, source = approval(client, 'initial')
    client.adverse()
    if checklist_only:
        report = task.closure.report('未完成')
        report['checklist'][0].update(status='存疑', reason='Missing threshold evidence.')
        task.closure.Proxy.response = report
    pack = client.pack()
    code, first = dispatch(client, pack, event)
    assert code == (2 if checklist_only else 3), first
    previous = Path(first['receipt'])
    check = subprocess.run([
        sys.executable, '-B', str(task.closure.ROOT / 'scripts/review_preflight.py'),
        '--pack', str(pack), '--point', '1', '--inputs', str(client.manifest),
        '--task-approval', str(event), '--receipt', str(previous)],
        capture_output=True, encoding='utf-8', timeout=15)
    assert check.returncode == 0, check.stdout + check.stderr
    baseline = json.loads(check.stdout)
    client.progress(2, evidence=client.project / 'fresh.txt')
    manifest = json.loads(client.manifest.read_bytes())
    if checklist_only:
        manifest['remediation_progress'][0]['finding_id'] = 'checklist:1'
    manifest['files'].append(pin(previous))
    write_json(client.manifest, manifest)
    successor, _ = approval(client, 'remediation', supersedes=event, include=(event, source))
    candidate = client.pack('next.md', 'Incremental material and threshold evidence.')
    code, preview = dispatch(client, candidate, successor, '--dry-run', previous=previous)
    assert code == 0, preview
    Path(preview['prompt_path']).unlink()
    ledger_file = Path(ledger.ledger_path())
    before = ledger_file.read_bytes(), candidate.read_bytes(), previous.read_bytes()

    def ready():
        return review_preflight.recheck_progress(client.project, baseline['binding'], baseline['receipt'], preview)

    assert ready()
    assert before == (ledger_file.read_bytes(), candidate.read_bytes(), previous.read_bytes())
    assert len(task.closure.Proxy.requests) == 1
    preview['ledger']['coverage_review_complete'] = False
    assert not ready()
    preview['ledger']['coverage_review_complete'] = True
    from review_paths import guard_path
    guard = Path(guard_path(client.directory, client.review_id, 1))
    guard.write_bytes(b'{}')
    assert not ready()
    guard.unlink()
    assert ready()
    rows = preview['binding']['remediation_progress']
    preview['binding']['remediation_progress'] = []
    assert not ready()
    preview['binding']['remediation_progress'] = [dict(rows[0], finding_id='B-foreign')]
    assert not ready()
    preview['binding']['remediation_progress'] = rows
    log = Path(json.loads(Path(rows[0]['verification']).read_bytes())['log'])
    log.write_bytes(b'changed after dry-run')
    with pytest.raises(ValueError, match='SHA256'):
        ready()


def test_v2_task_stop_requires_an_authorization_event(client):
    event, _ = approval(client, 'initial')
    code, result = dispatch(client, client.pack(), event)
    assert code == 0 and result['gate_passed'], result
    receipt = Path(result['receipt'])
    terminal = write_json(client.project / 'terminal.json', {
        'task_id': 'fixture-task', 'status': 'stopped', 'observed_at': ledger.utc_now(),
        'terminal_for_current_user_authorization': True, 'review': {'receipt': pin(receipt)},
    })
    before = ledger.read_entries()
    run = subprocess.run([sys.executable, '-B', str(task.closure.SCRIPT), '--register-task-stop',
                          str(terminal), '--task-approval', str(event)], capture_output=True, text=True,
                         encoding='utf-8', timeout=15)
    assert run.returncode == 2, run.stdout + run.stderr
    assert 'revoke' in json.loads(run.stdout)['error']
    assert ledger.read_entries() == before


@pytest.mark.parametrize('invalid', ['revoked', 'superseded', 'unapproved input', 'recipient', 'invalid authorization event'])
def test_refuses_send_outside_active_scope(client, invalid):
    event, _ = approval(client, 'initial')
    if invalid == 'revoked':
        events = event.parent / 'authorization-events'
        events.mkdir()
        decision = event.parent / 'withdraw.md'
        decision.write_text('The user withdraws this review approval.', encoding='utf-8')
        write_json(events / 'revoke.json', {
            'schema': 'research-session/authorization-revocation/v1', 'approval': pin(event),
            'approver': pin(decision),
            'revoked_at': '2026-12-10T00:00:00+00:00',
        })
    elif invalid == 'superseded':
        manifest = client.manifest.read_bytes()
        successor, _ = approval(client, 'successor', supersedes=event)
        events = event.parent / 'authorization-events'
        events.mkdir()
        successor.rename(events / successor.name)
        client.manifest.write_bytes(manifest)
    elif invalid == 'recipient':
        event_record = json.loads(event.read_bytes())
        event_record['scope']['recipient'] = {'url': 'https://other.example/v1/responses',
                                             'provider': 'responses', 'api_key_env': None}
        write_json(event, event_record)
        client.update_manifest(extra=[event, Path(event_record['approver']['path'])])
    elif invalid == 'invalid authorization event':
        events = event.parent / 'authorization-events'
        events.mkdir()
        write_json(events / 'incomplete.json', {'schema': 'research-session/task-approval/v2'})
    else:
        material = client.project / 'unapproved.txt'
        material.write_text('Unapproved extra evidence.', encoding='utf-8')
        manifest = json.loads(client.manifest.read_bytes())
        manifest['files'].append(pin(material))
        write_json(client.manifest, manifest)
    code, result = dispatch(client, client.pack(), event)
    assert code == 2 and invalid in result['error'], result
    assert task.closure.Proxy.requests == []


def test_replacement_requires_a_fresh_event_and_consumes_the_unknown_intent(client):
    event, source = approval(client, 'initial')
    home = os.environ['RESEARCH_SESSION_LEDGER_DIR']
    scope = {'project_id': ledger.project_identity(client.project), 'project_root': str(client.project),
             'canonical': ledger.canonical_reviews(str(client.project))}
    task.closure.Proxy.response_status = 'in_progress'
    old_pack = client.pack()
    code, result = dispatch(client, old_pack, event)
    assert code == 2 and len(task.closure.Proxy.requests) == 1, result
    task.closure.Proxy.response_status = 'completed'
    lock = ledger.preflight(home, scope, client.review_id, 1)['unknown_locks'][0]['entry_id']
    assessment = ledger.send_lock_recovery_template(home, lock)
    note = client.project / 'inspection.txt'
    note.write_text('Local and loopback records were inspected. The old result is unknown.', encoding='utf-8')
    assessment.update(decision='reserve_one_replacement', outcome='unknown', operator='fixture',
                      reviewed_at=ledger.utc_now(), basis='bounded inspection', limitations='outcome unknown',
                      review_record=pin(note), duplicate_risk_authority=pin(source),
                      authorization_excerpt=source.read_text(encoding='utf-8'),
                      duplicate_cost_and_delivery_covered=True)
    target = reserve(client, home, lock, assessment)['replacement_of']
    code, result = dispatch(client, client.pack('old-approval.md'), event, '--replace-unknown', target)
    assert code == 2 and 'new authorization event' in result['error'], result
    successor, _ = approval(client, 'replacement', supersedes=event,
                            replacement_of={'intent_id': target, 'review_id': client.review_id, 'point': 1})
    code, result = dispatch(client, client.pack('replacement.md'), successor, '--replace-unknown', target)
    assert code == 0 and result['gate_passed'], result
    code, result = dispatch(client, client.pack('repeat.md'), successor, '--replace-unknown', target)
    assert code == 2 and 'new authorization event' in result['error'], result
    intents = [row for row in ledger.read_entries(home) if row['kind'] == 'send_intent']
    assert len(intents) == len(task.closure.Proxy.requests) == 2
    assert intents[1]['replaces_unknown_intent'] == target


def test_confirmed_resend_requires_new_v2_event_before_recovering_lock(client):
    event, _ = approval(client, 'initial')
    task.closure.Proxy.response_status = 'in_progress'
    pack = client.pack()
    code, stop, _ = run_point(client, pack, approval=event)
    assert code == 2 and stop['decision_point'] == 'fault_confirmation', stop
    confirmation = confirm(client, stop)
    opts = ['--resend-confirmed', '--confirmation', str(confirmation)]
    task.closure.Proxy.response_status = 'completed'
    lock = next(client.directory.glob('.review-send-*.lock'))
    code, refused, _ = run_point(client, pack, approval=event, extra=opts)
    assert code == 2 and 'new authorization event' in refused['error'], refused
    assert lock.is_file() and len(task.closure.Proxy.requests) == 1
    intent = next(row for row in ledger.read_entries() if row['kind'] == 'send_intent')
    successor, _ = approval(client, 'replacement', supersedes=event,
                            replacement_of={'intent_id': intent['entry_id'],
                                            'review_id': client.review_id, 'point': 1})
    code, outcome, run = run_point(client, pack, approval=successor, extra=opts)
    assert code == 0 and outcome['gate_passed'], run.stdout + run.stderr
    assert len(task.closure.Proxy.requests) == 2
