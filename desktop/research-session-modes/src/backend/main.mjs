import fs from 'node:fs/promises';
import path from 'node:path';

const MAX_BYTES = 1024 * 1024;
const NAMES = ['tasks.md', 'checklist.md'];

function empty() {
  return { path: '', items: [], total: 0, completed: 0, mtime: 0 };
}

function isInside(root, target) {
  const relative = path.relative(root, target);
  return relative !== '..' && !relative.startsWith('..' + path.sep) && !path.isAbsolute(relative);
}

async function safeRealpath(value) {
  try {
    return await fs.realpath(value);
  } catch {
    return '';
  }
}

async function readItems(file) {
  const stat = await fs.stat(file);
  if (!stat.isFile() || stat.size > MAX_BYTES) return null;
  const text = await fs.readFile(file, 'utf8');
  const items = [];
  const indents = [];
  let fenced = false;
  for (const line of text.split(/\r?\n/)) {
    if (/^\s*```/.test(line)) {
      fenced = !fenced;
      continue;
    }
    if (fenced) continue;
    const list = line.match(/^([ \t]*)(?:[-*+]|\d{1,9}[.)])[ \t]+(.*)$/);
    if (!list) {
      if (/^\S/.test(line) || /^ {0,3}#{1,6}(?:\s|$)/.test(line)) indents.length = 0;
      continue;
    }
    const indent = list[1].replace(/\t/g, '    ').length;
    while (indents.length && indents.at(-1) >= indent) indents.pop();
    const nested = indents.length > 0;
    indents.push(indent);
    const match = list[2].match(/^\[([ xX])\]\s+(.+?)\s*$/);
    if (!match) continue;
    const label = match[2]
      .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
      .replace(/`([^`]+)`/g, '$1')
      .trim();
    if (!label) continue;
    items.push({
      kind: 'file',
      text: label,
      status: match[1].toLowerCase() === 'x' ? 'completed' : 'pending',
      subtask: nested || /^(?:sub[ -]?task|子任务)\s*(?:\d+(?:\.\d+)*\b|[:：])/i.test(label),
    });
  }
  return { items, mtime: stat.mtimeMs };
}

function* referencedPaths(events, cwd) {
  const pattern = /`([^`\r\n]+)`|<([^<>\r\n]+)>|(?:^|[\s(])((?:[^\s"'`<>()]+[\\/])+(?:tasks|checklist)\.md)(?=$|[\s),.;])/gi;
  for (let i = (events?.length ?? 0) - 1; i >= 0; i--) {
    const event = events[i];
    if (!['user/message', 'assistant/message'].includes(event?.type)) continue;
    const text = event?.data?.text;
    if (typeof text !== 'string') continue;
    const dirs = new Set();
    for (const match of text.matchAll(pattern)) {
      const raw = match[1] ?? match[2] ?? match[3];
      if (!/[\\/](?:tasks|checklist)\.md$/i.test(raw)) continue;
      dirs.add(path.dirname(path.resolve(cwd, raw)));
    }
    for (const dir of dirs) yield dir;
  }
  yield cwd;
}

async function readTasks(sessionQuery, { threadId } = {}) {
  if (!threadId) return empty();
  let result;
  try {
    result = await sessionQuery.readSession(threadId);
  } catch {
    return empty();
  }
  const session = result?.session ?? result;
  const cwdValue = session?.cwd;
  if (typeof cwdValue !== 'string' || !cwdValue) return empty();
  const cwd = await safeRealpath(cwdValue);
  if (!cwd) return empty();

  const seen = new Set();
  for (const dir of referencedPaths(result?.events, cwd)) {
    if (!isInside(cwd, dir) || seen.has(dir)) continue;
    seen.add(dir);
    for (const name of NAMES) {
      const file = await safeRealpath(path.join(dir, name));
      if (!file || !isInside(cwd, file)) continue;
      const parsed = await readItems(file).catch(() => null);
      if (!parsed?.items.length) continue;
      const mainItems = parsed.items.filter(row => !row.subtask);
      return {
        path: path.relative(cwd, file).split(path.sep).join('/'),
        items: parsed.items,
        total: mainItems.length,
        completed: mainItems.filter(row => row.status === 'completed').length,
        mtime: parsed.mtime,
      };
    }
  }
  return empty();
}

export default ({ sessionQuery }) => ({
  readTasks: (params) => readTasks(sessionQuery, params),
});
