import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import backend from '../src/backend/main.mjs';

async function fixture(t, files, messages = []) {
  const cwd = await fs.mkdtemp(path.join(os.tmpdir(), 'rsp-task-files-'));
  t.after(() => fs.rm(cwd, { recursive: true, force: true }));
  for (const [name, text] of Object.entries(files)) {
    const file = path.join(cwd, name);
    await fs.mkdir(path.dirname(file), { recursive: true });
    await fs.writeFile(file, text);
  }
  const readSession = async id => id === 'test-thread' && ({
    session: { cwd },
    events: messages.map(text => ({ type: 'assistant/message', data: { text } })),
  });
  return backend({ sessionQuery: { readSession } }).readTasks({ threadId: 'test-thread' });
}

test('a shared workdir with unrelated specs supplies no task file', async t => {
  const result = await fixture(t, {
    '.trae/specs/previous/tasks.md': '- [x] Historical task',
    '.trae/specs/unrelated/tasks.md': '- [ ] Another task',
  });
  assert.equal(result.path, '');
  assert.deepEqual(result.items, []);
});

test('the latest explicit task reference wins over the older spec in the same chat', async t => {
  const result = await fixture(t, {
    '.trae/specs/previous/tasks.md': '- [x] Historical task',
    '.trae/specs/current one/tasks.md': '- [ ] Verify `model_a`\n- [x] Freeze inputs',
  }, [
    'See `.trae/specs/previous/tasks.md`.',
    'Continue from `.trae/specs/current one/tasks.md`.',
  ]);
  assert.equal(result.path, '.trae/specs/current one/tasks.md');
  assert.deepEqual(result.items.map(({ text, status }) => [text, status]), [
    ['Verify model_a', 'pending'],
    ['Freeze inputs', 'completed'],
  ]);
});

test('a bare checklist mention cannot override the root tasks file', async t => {
  const result = await fixture(t, {
    'tasks.md': '- [x] Real task',
    'checklist.md': '- [ ] Check criteria',
  }, ['Review tasks.md / checklist.md.', 'The checklist.md is available.']);
  assert.equal(result.path, 'tasks.md');
});

test('task-file progress counts only top-level checkboxes', async t => {
  const result = await fixture(t, {
    'tasks.md': [
      '- [x] Parent A',
      '  - [ ] Gather inputs',
      '- [x] SubTask 1.2: Legacy child',
      '- Plain list parent',
      '  - [x] Nested checkbox',
      '',
      '## Next section',
      '  - [ ] Parent B',
      '    - [x] Confirm results',
      '  - [x] Parent C',
    ].join('\n'),
  });
  assert.deepEqual(result.items.filter(row => !row.subtask).map(row => row.text), [
    'Parent A', 'Parent B', 'Parent C',
  ]);
  assert.deepEqual(result.items.filter(row => row.subtask).map(row => row.text), [
    'Gather inputs', 'SubTask 1.2: Legacy child', 'Nested checkbox', 'Confirm results',
  ]);
  assert.equal(result.total, 3);
  assert.equal(result.completed, 2);
});
