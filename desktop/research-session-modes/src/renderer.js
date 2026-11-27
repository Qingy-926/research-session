/* global codexPlus */
codexPlus.extension(ctx => {
  'use strict';
  const id = 'research-session-modes';
  const version = '0.4.6';
  const marker = 'data-above-composer-conversation-id';
  const activePageSelector = '[data-app-shell-active-page="true"][data-rail-home-surface="local-thread"]';
  const composerSelector = '[data-codex-composer-root][data-composer-placement="thread"]';
  const summarySelector = '[data-summary-panel-variant="summary"] > div > div:has(> section[role="presentation"])';
  const nativePlanSelector = 'button[aria-label="Plan"],button[aria-label="计划"],button[aria-label="計劃"],button[aria-label="規劃"],button[aria-label="計畫"]';

  const planContext = '若本次为多步骤复杂任务（/spec、≥3 个可验证步骤、跨文件/跨系统），先检查当前任务的 tasks.md / checklist.md；存在则读取未完成的主任务，调用 update_plan 建立 3–10 条中文短待办（每条不超过 30 字），执行中更新完成状态。任务文件是待办真源，update_plan 是执行视图；只同步未完成的主任务，不另建第二套清单；不存在任务文件时按目标自行建计划。简单问答、单文件小改、纯解释不要调用。';
  const plans = new Map();
  const pendingPlans = new Map();
  const taskLoaded = new Set();
  const taskTimers = new Map();
  let disposed = false;
  let summaryView = null;

  const item = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  };
  const marked = node => { node.setAttribute('data-codex-plus-ext', id); return node; };

  const isThreadId = value => typeof value === 'string' && /^[a-zA-Z0-9_.:-]{1,159}$/.test(value) &&
    !value.startsWith('client-new-thread:') && !value.startsWith('chatgpt:');

  function activeThread() {
    const pages = document.querySelectorAll(activePageSelector);
    if (pages.length !== 1) return null;
    const page = pages[0];
    const composers = [...page.querySelectorAll(composerSelector)].filter(node => node.getClientRects().length);
    const ids = new Set();
    for (const composer of composers) {
      for (const portal of composer.querySelectorAll(`[data-above-composer-portal="true"][${marker}]`)) {
        ids.add(portal.getAttribute(marker));
      }
    }
    const threadId = ids.size === 1 ? ids.values().next().value : '';
    return isThreadId(threadId) ? { page, threadId, composers } : null;
  }

  function contextRequest(request) {
    const { params } = request;
    const context = params.additionalContext;
    if (context != null && (typeof context !== 'object' || Array.isArray(context) || Object.hasOwn(context, id))) {
      return null;
    }
    return { ...request, params:{ ...params, additionalContext:{
      ...context, [id]:{ kind:'application', value:planContext },
    } } };
  }
  function paintSummary(scope = activeThread()) {
    const hosts = [...(scope?.page.querySelectorAll(summarySelector) ?? [])].filter(node => node.getClientRects().length);
    const host = hosts.length === 1 ? hosts[0] : null;
    const threadId = scope?.threadId;
    const plan = plans.get(threadId);
    if (!host || !plan?.items.length) {
      summaryView?.root.remove();
      summaryView = null;
      return;
    }
    if (summaryView?.host !== host || summaryView?.threadId !== threadId || !summaryView.root.isConnected) {
      const open = summaryView?.threadId === threadId ? summaryView.root.open : true;
      summaryView?.root.remove();
      const root = marked(item('details', 'rsp-summary-todos'));
      root.dataset.researchSessionVersion = version;
      const heading = item('summary', 'text-sm font-normal text-secondary');
      const title = item('span', 'rsp-summary-title');
      const count = item('span', 'rsp-summary-count text-sm');
      const chevron = item('span', 'rsp-summary-chevron');
      chevron.setAttribute('aria-hidden', 'true');
      const list = item('div', 'rsp-summary-list');
      title.append(item('span', '', '待办'), chevron);
      heading.append(title, count);
      root.open = open;
      root.append(heading, list);
      host.append(root);
      summaryView = { host, threadId, root, list, count, items: null };
    }
    if (summaryView.items === plan.items) return;
    summaryView.items = plan.items;
    const completed = plan.items.filter(row => row.status === 'completed');
    const started = plan.items.filter(row => row.status === 'inProgress');
    const pending = plan.items.filter(row => row.status === 'pending');
    summaryView.count.textContent = completed.length + '/' + plan.items.length;
    const foldCompleted = completed.length >= 5 || (plan.items.length >= 8 && completed.length > 0);
    const current = todoList(foldCompleted ? [...started, ...pending] : [...started, ...pending, ...completed]);
    if (!foldCompleted) {
      summaryView.list.replaceChildren(current);
      return;
    }
    const history = summaryView.list.querySelector('.rsp-summary-completed') ?? item('details', 'rsp-summary-completed');
    let heading = history.querySelector('summary');
    if (!heading) {
      heading = item('summary', 'text-sm font-normal text-secondary');
      const chevron = item('span', 'rsp-summary-chevron');
      chevron.setAttribute('aria-hidden', 'true');
      heading.append(chevron, item('span'));
      history.append(heading);
    }
    heading.lastElementChild.textContent = '已完成 ' + completed.length + ' 项';
    if (history.lastElementChild === heading) history.append(todoList(completed));
    else history.lastElementChild.replaceWith(todoList(completed));
    if (!history.isConnected) summaryView.list.replaceChildren(current, history);
    else summaryView.list.firstElementChild.replaceWith(current);
  }
  function parsePlanText(text) {
    if (typeof text !== 'string') return null;
    const fenced = text.match(/```research-session-plan\s*([\s\S]*?)```/);
    if (fenced) {
      try {
        const data = JSON.parse(fenced[1].trim());
        const items = [];
        const push = (value, kind) => {
          if (typeof value === 'string' && value.trim()) items.push({ kind, text: value.trim(), status:'pending' });
          else if (value && typeof value.text === 'string' && value.text.trim()) items.push({ kind, text: value.text.trim(), status:'pending' });
        };
        for (const value of Array.isArray(data.required) ? data.required : []) push(value, 'required');
        for (const value of Array.isArray(data.extension) ? data.extension : []) push(value, 'extension');
        if (items.length) return items;
      } catch {}
    }
    if (!/必做|条件扩展/.test(text)) return null;
    const items = [];
    let kind = 'step';
    let listIndent = null;
    for (const line of text.split(/\r?\n/)) {
      if (/^\S/.test(line) && !/^[-*]\s/.test(line)) listIndent = null;
      if (/^#{1,6}\s*(必做|必须)/.test(line)) { kind = 'required'; continue; }
      if (/^#{1,6}\s*(条件扩展|可选|扩展)/.test(line)) { kind = 'extension'; continue; }
      if (/^#{1,6}\s*/.test(line)) { kind = 'step'; continue; }
      const match = line.match(/^([ \t]*)[-*]\s+(.+)/);
      if (!match) continue;
      const indent = match[1].replace(/\t/g, '    ').length;
      if (listIndent === null || indent < listIndent) listIndent = indent;
      if (indent === listIndent) items.push({ kind, text: match[2].trim(), status:'pending' });
    }
    return items.length ? items : null;
  }
  function todoList(rows) {
    const list = item('ul','rsp-todos text-sm font-normal');
    for (const row of rows) {
      const li = item('li','rsp-todo');
      li.dataset.kind = row.kind;
      li.dataset.status = row.status;
      li.dataset.source = row.source;
      const mark = item('span','rsp-todo-mark text-secondary');
      mark.title = row.status === 'completed' ? '已完成' : row.status === 'inProgress' ? '进行中' : '未开始';
      mark.setAttribute('role', 'img');
      mark.setAttribute('aria-label', mark.title);
      const label = item('span','rsp-todo-text', row.text);
      if (row.status === 'completed' || row.kind === 'extension') label.classList.add('text-secondary');
      label.title = row.text;
      li.append(mark, label);
      list.append(li);
    }
    return list;
  }
  ctx.effect(() => {
    const style = marked(item('style'));
    style.id = 'codex-plus-ext-research-session-modes-style';
    style.textContent = `
.rsp-summary-todos{
  --rsp-icon-column:18px;
  --rsp-icon-gap:12px;
  min-width:0;
  padding:0 20px 8px;
}
.rsp-summary-todos summary{
  display:flex;align-items:center;gap:6px;min-height:28px;box-sizing:border-box;
  border-radius:4px;cursor:pointer;list-style:none;
}
.rsp-summary-todos>summary{padding-bottom:2px}
.rsp-summary-title{display:inline-flex;align-items:center;align-self:stretch;gap:6px}
.rsp-summary-todos summary::-webkit-details-marker{display:none}
.rsp-summary-todos summary:focus-visible{outline:2px solid var(--color-ring,currentColor);outline-offset:2px}
.rsp-summary-chevron{
  display:grid;flex:none;width:10px;place-items:center;opacity:.75;
}
.rsp-summary-chevron::before{
  content:'';width:5px;height:5px;border:solid currentColor;border-width:0 1px 1px 0;
  transform:rotate(-45deg);
}
.rsp-summary-title>.rsp-summary-chevron{opacity:0}
.rsp-summary-title:hover>.rsp-summary-chevron,
.rsp-summary-todos>summary:focus-visible .rsp-summary-chevron{opacity:.75}
.rsp-summary-todos details[open]>summary>.rsp-summary-chevron::before,
.rsp-summary-todos[open]>summary .rsp-summary-chevron::before{transform:translateY(-1px) rotate(45deg)}
.rsp-summary-count{margin-inline-start:auto;font-variant-numeric:tabular-nums}
.rsp-summary-todos .rsp-todos{list-style:none;margin:0;padding:0;display:grid;gap:2px}
.rsp-summary-todos>.rsp-summary-list{margin-top:2px}
.rsp-summary-todos .rsp-todo{
  display:grid;grid-template-columns:var(--rsp-icon-column) minmax(0,1fr);gap:var(--rsp-icon-gap);
  min-height:28px;align-items:center;
}
.rsp-summary-todos .rsp-todo-text{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rsp-summary-todos .rsp-todo-mark{display:grid;place-items:center;width:14px;height:14px;justify-self:center}
.rsp-todo-mark::before{
  content:'';box-sizing:border-box;width:12px;height:12px;border:1px solid currentColor;border-radius:50%;
}
.rsp-summary-todos [data-status=inProgress] .rsp-todo-mark{color:var(--color-text-info,light-dark(#225ec0,#82b0ff))}
.rsp-summary-todos [data-status=inProgress] .rsp-todo-mark::before{
  background:radial-gradient(circle at center,currentColor 0 2px,transparent 2.5px);
}
.rsp-summary-todos [data-status=completed] .rsp-todo-mark::before{
  width:8px;height:5px;border-width:0 0 1.5px 1.5px;border-radius:0;transform:translateY(-1px) rotate(-45deg);
}
.rsp-summary-completed{margin-top:2px}
.rsp-summary-completed>summary{gap:var(--rsp-icon-gap)}
.rsp-summary-completed>summary>.rsp-summary-chevron{width:var(--rsp-icon-column)}
`;
    document.head.append(style);
    return () => {
      disposed = true;
      for (const timer of taskTimers.values()) clearTimeout(timer);
      taskTimers.clear();
      summaryView?.root.remove();
      summaryView = null;
      style.remove();
    };
  });

  function todoKey(text) {
    return String(text ?? '')
      .replace(/^\s*[-*]\s*\[[ xX]\]\s*/, '')
      .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
      .replace(/`([^`]+)`/g, '$1')
      .replace(/[\s\u3000]+/g, ' ')
      .trim()
      .toLowerCase();
  }
  function mergeItems(nativeItems, fileItems) {
    const rank = { pending:0, inProgress:1, completed:2 };
    const stronger = (a, b) => (rank[a] ?? 0) >= (rank[b] ?? 0) ? a : b;
    const isSubtask = row => row.subtask ||
      /^(?:sub[ -]?task|子任务)\s*(?:\d+(?:\.\d+)*\b|[:：])/i.test(todoKey(row.text));
    const files = [];
    const childKeys = new Set();
    for (const row of fileItems ?? []) {
      const key = todoKey(row.text);
      if (isSubtask(row)) childKeys.add(key);
      else files.push({ ...row, index:files.length, key });
    }
    for (const row of files) childKeys.delete(row.key);
    const used = new Set();
    const merged = [];
    for (const row of nativeItems ?? []) {
      const key = todoKey(row.text);
      if (isSubtask(row) || childKeys.has(key)) continue;
      const match = key && files.find(candidate => !used.has(candidate.index) && candidate.key === key);
      if (match) used.add(match.index);
      merged.push({
        ...row,
        status: match ? stronger(row.status, match.status) : row.status,
        source: match ? 'both' : 'plan',
      });
    }
    for (const row of files) {
      if (!used.has(row.index)) merged.push({ ...row, source:'file' });
    }
    return merged;
  }
  function recordPlan(threadId, patch) {
    if (!isThreadId(threadId)) return;
    const next = { items:[], ...plans.get(threadId), ...patch };
    next.items = mergeItems(next.nativeItems ?? [], next.fileItems ?? []);
    plans.set(threadId, next);
    const scope = activeThread();
    if (scope?.threadId === threadId) paintSummary(scope);
  }
  function recordItems(threadId, rows) {
    if (!Array.isArray(rows)) return;
    const items = rows.filter(row => typeof row?.step === 'string' && row.step.trim()).map(row => ({
      kind: /^必做/.test(row.step) ? 'required' : /^(条件扩展|可选)/.test(row.step) ? 'extension' : 'step',
      text:row.step,
      status: row.status === 'completed' ? 'completed' :
        ['inProgress','in_progress'].includes(row.status) ? 'inProgress' : 'pending',
    }));
    recordPlan(threadId, { nativeItems:items, tracked:true });
  }
  async function refreshTasks(threadId) {
    if (!isThreadId(threadId) || !ctx.backend?.call) return;
    try {
      const result = await ctx.backend.call('readTasks', { threadId });
      if (disposed || !result || !Array.isArray(result.items)) return;
      recordPlan(threadId, { fileItems:result.items });
    } catch {
      // The native plan path remains available when the backend route is unavailable.
    }
  }
  function scheduleTasks(threadId) {
    if (!isThreadId(threadId) || !ctx.backend?.call) return;
    const current = taskTimers.get(threadId);
    if (current) clearTimeout(current);
    taskTimers.set(threadId, setTimeout(() => {
      taskTimers.delete(threadId);
      refreshTasks(threadId);
    }, 250));
  }
  ctx.on('session/event', (event, meta) => {
    const type = event?.type || event?.method;
    const data = event?.data ?? event?.params ?? event;
    const threadId = meta?.sessionId || event?.threadId || data?.threadId;
    if (type === 'assistant/message') {
      if (!plans.get(threadId)?.tracked) {
        const outline = parsePlanText(data?.text);
        if (outline) recordPlan(threadId, { nativeItems:outline });
      }
    } else if (type === 'tool/call' && /(?:^|[.:])update_plan$/.test(data?.name ?? '')) {
      // A call shows intent; wait for the matched successful tool result.
      const callId = data.callId ?? data.call_id;
      if (!isThreadId(threadId) || !callId) return;
      try {
        const input = typeof data.input === 'string' ? JSON.parse(data.input) : data.input;
        if (Array.isArray(input?.plan)) pendingPlans.set(callId, { threadId, rows:input.plan });
        if (pendingPlans.size > 128) pendingPlans.delete(pendingPlans.keys().next().value);
      } catch {}
    } else if (type === 'tool/result') {
      const callId = data?.callId ?? data?.call_id;
      const pending = pendingPlans.get(callId);
      if (pending?.threadId === threadId) {
        pendingPlans.delete(callId);
        const output = data.output;
        const text = typeof output === 'string' ? output :
          Array.isArray(output?.content) ? output.content.find(part => part?.type === 'text')?.text :
          output?.output;
        if (data.success !== false && !data.isError && /^Plan updated\s*$/i.test(text?.trim() ?? '')) {
          recordItems(threadId,pending.rows);
        }
      }
    } else {
      recordNotification(type, data, threadId);
    }
    if (type === 'assistant/message' || type === 'turn/complete') scheduleTasks(threadId);
  });
  function recordNotification(type, params, threadId = params?.threadId) {
    if (type === 'turn/plan/updated') {
      recordItems(threadId, params?.plan?.items ?? params?.plan);
    }
  }
  ctx.listen(window,'codex-message-from-view',event => {
    if (event.__codexForwardedViaBridge !== true) return;
    const message = event.detail;
    if (message?.type === 'app-server-notification') {
      const notification = message.notification ?? message;
      recordNotification(notification.method,notification.params);
    }
  },true);
  function sync() {
    const scope = activeThread();
    if (scope && !taskLoaded.has(scope.threadId)) {
      taskLoaded.add(scope.threadId);
      refreshTasks(scope.threadId);
    }
    paintSummary(scope);
  }
  ctx.onScan(sync,{ phase:'light' });
  sync();
  ctx.intercept('codex/request',(value,next) => {
    if (value?.method !== 'turn/start') return next(value);
    const params = value.params;
    const threadId = params?.threadId;
    const nativeMode = params?.collaborationMode?.mode;
    if (!isThreadId(threadId) || !params.input?.some?.(entry => entry?.type === 'text' && entry.text?.trim()) ||
        (params.collaborationMode != null && nativeMode !== 'default')) return next(value);
    const scope = activeThread();
    if (scope?.threadId !== threadId || scope.composers.some(composer =>
      [...composer.querySelectorAll(nativePlanSelector)].some(button => button.getClientRects().length))) return next(value);
    return next(contextRequest(value) ?? value);
  });
});
