/* global codexPlus */
codexPlus.extension(ctx => {
  'use strict';
  const id = 'research-session-modes';
  const version = '0.3.16';
  const title = '计划与待办';
  const marker = 'data-above-composer-conversation-id';
  const rootSelector = '[data-codex-composer-root]';
  const activePageSelector = '[data-app-shell-active-page="true"][data-rail-home-surface]';
  const homePageSelector = activePageSelector + '[data-rail-home-surface="home"]';
  const creatingPageSelector = activePageSelector + '[data-rail-home-surface="client-local-thread"]';

  const homeComposerSelector = rootSelector + '[data-composer-placement="home"]';
  const modelSelector = 'button[data-composer-navigation-target="reasoning"]';
  const tiers = [
    { key:'controlled', name:'开发者受控', summary:'新周期由你批准', icon:'sliders' },
    { key:'autonomous', name:'自主推进', summary:'授权范围内补证与整改', icon:'route' },

  ];
  const icons = {
    flask:'<path d="M10 2v7.31a2 2 0 0 1-.34 1.11L4.34 18.4A2 2 0 0 0 6 22h12a2 2 0 0 0 1.66-3.6l-5.32-7.98A2 2 0 0 1 14 9.31V2M8.5 2h7m-9.1 13h11.2"/>',
    sliders:'<path d="M4 21v-7m0-4V3m8 18v-9m0-4V3m8 18v-5m0-4V3M2 14h4m4-6h4m4 8h4"/>',
    route:'<circle cx="6" cy="18" r="2"/><path d="M9 18h6.5a3.5 3.5 0 0 0 0-7h-7a3.5 3.5 0 0 1 0-7H15m0 0-2-2m2 2-2 2"/>',

    check:'<path d="m20 6-11 11-5-5"/>',
    down:'<path d="m6 9 6 6 6-6"/>',
    close:'<path d="m18 6-12 12M6 6l12 12"/>',
  };
  const controlledContext = '[Research Session: \u5f00\u53d1\u8005\u53d7\u63a7]';
  const mounts = new Map();
  const plans = new Map();
  const pendingPlans = new Map();
  const draftSettings = new Map();

  const homeVisits = new WeakMap();
  const homeOwners = new WeakMap();

  let active = null;

  const item = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  };
  const marked = node => { node.setAttribute('data-codex-plus-ext', id); return node; };
  function icon(name, cls = '') {
    const span = item('span', 'rsp-icon ' + cls);
    span.setAttribute('aria-hidden', 'true');
    span.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">' + icons[name] + '</svg>';
    return span;
  }
  function composerFor(button) {
    const slot = button.closest('[data-codex-plus-ui-slot="composer.above"]');
    const inside = slot?.closest(rootSelector);
    if (inside) return inside;
    // The extension slot and the native composer can be siblings in one surface.
    const siblings = Array.from(slot?.parentElement?.children ?? []).filter(node => node.matches(rootSelector));
    if (siblings.length) return siblings.length === 1 ? siblings[0] : null;
    const page = slot?.closest(homePageSelector);
    const composers = Array.from(page?.querySelectorAll(homeComposerSelector) ?? []).filter(node =>
      node.closest('[data-app-shell-active-page]') === page && node.getClientRects().length &&
      node.querySelector('[data-codex-composer="true"][contenteditable="true"]')?.getClientRects().length);
    return composers.length === 1 ? composers[0] : null;
  }
  const validId = value => typeof value === 'string' && /^[a-zA-Z0-9_.:-]{1,159}$/.test(value);
  const isDraftId = value => validId(value) && value.startsWith('client-new-thread:');
  const isDraftKey = value => typeof value === 'symbol' || isDraftId(value);

  const isThreadId = value => validId(value) && !isDraftId(value) && !value.startsWith('chatgpt:');

  function reactFiber(node) {
    const key = Object.getOwnPropertyNames(node).find(name => name.startsWith('__reactFiber$'));
    return key ? node[key] : null;
  }
  function retainedPageView(page) {
    if (!page?.matches(activePageSelector)) return null;
    const visit = page.getAttribute('data-rail-home-visit');
    const surface = page.getAttribute('data-rail-home-surface');
    if (!visit) return null;
    let fiber = reactFiber(page);
    for (let depth = 0; fiber && depth < 16; depth++, fiber = fiber.return) {
      const props = fiber.memoizedProps;
      const view = props?.view;
      if (props?.active !== true || view?.route?.routeKind !== surface ||
          view.navigationLocation?.location?.key !== visit) continue;
      return view;
    }
    return null;
  }
  function submittedDraft(view) {
    const state = view?.location?.location?.state;
    return state?.pendingChatStart === true && isDraftId(state.submittedThreadId) ? state.submittedThreadId : '';
  }
  function nativeComposerIdentity(composer, page) {
    let fiber = reactFiber(composer);
    let value, route, thread;
    // Desktop scope providers can expose individual values or a Map of token records.
    const take = (brand, entry) => {
      if (brand === 'ComposerScope') value ??= entry;
      else if (brand === 'RouteScope') route ??= entry;
      else if (brand === 'ThreadScope') thread ??= entry;
    };
    for (let depth = 0; fiber && depth < 96; depth++, fiber = fiber.return) {
      const props = fiber.memoizedProps;
      take(props?.scope?.__scopeBrand, props?.value);
      if (props?.value instanceof Map) {
        for (const entry of props.value.values()) {
          const token = entry?.token ?? entry?.[0];
          take(token?.__scopeBrand, entry?.token ? entry.value : entry?.[1]);
        }
      }
      if (value && route && thread) break;
    }
    if (value?.kind === 'local') {
      const threadId = isThreadId(value.conversationId) ? value.conversationId : '';
      const scopeDraft = threadId && thread?.routeConversationId === threadId ? thread.clientThreadId : '';
      const candidates = [value.clientThreadId, scopeDraft].filter(isDraftId);
      if (new Set(candidates).size > 1) return { conflict:true };
      return {
        draftId:candidates[0] ?? '',
        threadId,
      };
    }
    if (value?.kind !== 'new' || !['home', 'panel'].includes(value.entrypoint)) return null;
    // A project home can omit the browser-mention ID while its route retains the native draft.
    const candidates = [value.browserTabMentionConversationId, value.clientThreadId, thread?.clientThreadId];
    if (value.entrypoint === 'home') {
      if (route?.routeKind === 'home') candidates.push(route.homeDraftClientThreadId, route.clientThreadId);
      if (composer.matches(homeComposerSelector)) candidates.push(retainedPageView(page)?.route.homeDraftClientThreadId);
    }
    const drafts = new Set(candidates.filter(isDraftId));
    if (drafts.size > 1) return { conflict:true };
    return { draftId:drafts.values().next().value ?? '', threadId:'' };
  }
  function composerScope(button) {
    const composer = composerFor(button);
    const page = composer?.closest('[data-app-shell-active-page]');
    const unknown = { key:'', threadId:'', draftId:'', plan:false };
    if (!composer?.getClientRects().length || page?.getAttribute('data-app-shell-active-page') === 'false') {
      return unknown;
    }
    const markers = composer.querySelectorAll('[data-above-composer-portal="true"][' + marker + ']');
    // Codex can render both the regular and fixed-content portals for one chat.
    const ids = new Set(Array.from(markers, node => node.getAttribute(marker)));
    if (ids.size > 1) return unknown;
    const native = draftSettings.size || !ids.size ? nativeComposerIdentity(composer, page) : null;
    if (native?.conflict) return unknown;
    const local = ids.values().next().value;
    const markerThread = isThreadId(local) ? local : '';
    if (markerThread && native?.threadId && markerThread !== native.threadId) return unknown;
    if (markerThread && native?.draftId && !native.threadId) return unknown;
    const threadId = markerThread || native?.threadId || '';
    const nativeDraft = native?.draftId ?? '';
    if (nativeDraft && isDraftId(local) && nativeDraft !== local) return unknown;
    const onHomeSurface = page?.matches(homePageSelector) || page?.matches(creatingPageSelector);
    const visit = onHomeSurface && composer.matches(homeComposerSelector)
      ? page.getAttribute('data-rail-home-visit') || '' : '';
    const owner = visit ? homeOwners.get(page) : null;
    const ownerDraft = owner?.visit === visit && visit ? owner.id : '';
    const draftId = nativeDraft || (isDraftId(local) ? local : '') || ownerDraft;
    if (ownerDraft && (threadId || ownerDraft !== draftId)) return unknown;
    let key = threadId || draftId;
    if (threadId) {
      const home = page ? homeVisits.get(page) : null;
      if (home && draftSettings.has(home.key)) {
        try {
          if (ctx.storage.get('thread:' + threadId, null) === null) saveSetting(threadId, draftSettings.get(home.key));
        } catch {}
        draftSettings.delete(home.key);
      }
    } else if (page) {
      let home = homeVisits.get(page);
      if (!home) {
        home = { visit, key:Symbol() };
        homeVisits.set(page,home);
      } else if (visit && home.visit !== visit) {
        draftSettings.delete(home.key);
        home = { visit, key:Symbol() };
        homeVisits.set(page,home);
      }
      key ||= home.key;
      const previous = draftSettings.get(key);
      if (previous?.visit && visit && previous.visit !== visit) {
        draftSettings.delete(key);
      }
      if (draftId && draftSettings.has(home.key)) {
        if (!draftSettings.has(draftId)) {
          draftSettings.set(draftId,draftSettings.get(home.key));
        }
        draftSettings.delete(home.key);
      }
    }
    // This composer indicator only renders when the native mode is Plan.
    const indicator = composer.querySelector('button[aria-label="Plan"],button[aria-label="计划"],button[aria-label="計劃"],button[aria-label="規劃"],button[aria-label="計畫"]');
    // Only the new-conversation surface counts, and only before a thread exists.
    const creating = !!key && !threadId && !!page?.matches(creatingPageSelector);
    return { key, threadId, draftId, visit, creating, plan:!!key && !!indicator?.getClientRects().length };
  }
  function setting(key) {
    const value = isDraftKey(key) ? draftSettings.get(key) : key ? ctx.storage.get('thread:' + key, null) : null;
    const mode = tiers.some(tier => tier.key === value?.mode) ? value.mode : null;
    return { mode:mode ?? 'autonomous', optedIn:mode !== null && value?.optedIn === true };
  }
  function saveSetting(key, value) {
    if (isDraftKey(key)) {
      const visit = active?.key === key ? active.visit : draftSettings.get(key)?.visit;
      draftSettings.set(key, { ...value, visit });
    } else {
      ctx.storage.set('thread:' + key, value);
    }
  }
  function promoteDraft({ threadId, draftId }) {
    if (!threadId || !draftSettings.has(draftId)) return;
    const saved = setting(draftId);
    try {
      if (saved.optedIn && ctx.storage.get('thread:' + threadId, null) === null) saveSetting(threadId, saved);
      draftSettings.delete(draftId);
    } catch {
      // Keep the draft preference available if the host storage write fails.
    }
  }
  function modeRequest(request, text) {
    const { params } = request;
    const context = params.additionalContext;
    if (context != null && (typeof context !== 'object' || Array.isArray(context) || Object.hasOwn(context, id))) {
      return null;
    }
    return { ...request, params:{ ...params, additionalContext:{
      ...context, [id]:{ kind:'application', value:text },
    } } };
  }
  const menu = marked(item('section', 'rsp-popover'));
  menu.id = 'rs-picker-popover';
  menu.setAttribute('role', 'dialog');
  menu.setAttribute('aria-label', title);
  menu.setAttribute('popover', 'manual');
  menu.hidden = true;

  function syncFont(mount, force = false) {
    const model = composerFor(mount.button)?.querySelector(modelSelector);
    if (!force && mount.nativeModel === model) return;
    mount.nativeModel = model;
    mount.button.style.fontFamily = model ? getComputedStyle(model).fontFamily : '';
  }

  function update(mount) {
    const { key, creating, plan } = composerScope(mount.button);
    const current = setting(key);
    const tier = tiers.find(row => row.key === current.mode);
    const name = tier.name;
    let label = name;
    if (!key) label = '\u672a\u8bc6\u522b\u804a\u5929';
    else if (creating) label = current.optedIn ? name + ' \u00b7 \u6b63\u5728\u521b\u5efa' : '\u6b63\u5728\u521b\u5efa';
    else if (!current.optedIn) label = '\u672a\u542f\u7528';
    if (mount.mode.textContent !== label) mount.mode.textContent = label;
    const expanded = String(active?.mount === mount);
    if (mount.button.getAttribute('aria-expanded') !== expanded) mount.button.setAttribute('aria-expanded', expanded);
  }
  function dismiss(restore = false) {
    const previous = active;
    if (!previous) return;
    active = null;
    if (menu.matches(':popover-open')) menu.hidePopover();
    menu.hidden = true;
    menu.replaceChildren();
    update(previous.mount);
    if (restore && previous.mount.button.isConnected) previous.mount.button.focus({ preventScroll:true });
  }
  function place() {
    if (!active) return;
    const bounds = active.mount.button.getBoundingClientRect();
    if (!bounds.width || !bounds.height) { dismiss(); return; }
    const width = Math.min(344, Math.max(0, innerWidth - 20));
    const above = bounds.top - 17;
    const below = innerHeight - bounds.bottom - 17;
    menu.style.width = width + 'px';
    menu.style.left = Math.max(10, Math.min(bounds.left, innerWidth - width - 10)) + 'px';
    // The composer lives near the bottom; flip for a composer at the top.
    const preferAbove = above >= below || above >= menu.scrollHeight;
    menu.style.maxHeight = Math.max(40, preferAbove ? above : below) + 'px';
    menu.style.top = (preferAbove ? Math.max(10, bounds.top - menu.offsetHeight - 7) : bounds.bottom + 7) + 'px';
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
        if (items.length) return { items, stop: typeof data.stop === 'string' ? data.stop : '', acceptance: Array.isArray(data.acceptance) ? data.acceptance : [] };
      } catch {}
    }
    if (!/必做|条件扩展/.test(text)) return null;
    const items = [];
    let kind = 'step';
    for (const line of text.split(/\r?\n/)) {
      if (/^#{1,6}\s*(必做|必须)/.test(line)) { kind = 'required'; continue; }
      if (/^#{1,6}\s*(条件扩展|可选|扩展)/.test(line)) { kind = 'extension'; continue; }
      if (/^#{1,6}\s*/.test(line)) { kind = 'step'; continue; }
      const match = line.match(/^\s*[-*]\s+(.+)/);
      if (match) items.push({ kind, text: match[1].trim(), status:'pending' });
    }
    return items.length ? { items, stop:'', acceptance:[] } : null;
  }
  function planList(plan) {
    const section = item('div','rsp-plan');
    const items = plan.items;
    section.setAttribute('aria-label','计划与待办');
    const text = typeof plan.text === 'string' ? plan.text.trim() : '';
    if (!items.length && !text) return section;
    const done = items.filter(row => row.status === 'completed').length;
    if (items.length) section.append(item('div','rsp-plan-head','计划 ' + done + '/' + items.length));
    const list = item('ul','rsp-todos');
    if (text) {
      const planRow = item('li','rsp-todo');
      planRow.dataset.kind = 'plan';
      planRow.dataset.status = 'pending';
      planRow.append(item('span','rsp-todo-mark','≡'), item('span','rsp-todo-text', text));
      list.append(planRow);
    }
    for (const row of items) {
      const li = item('li','rsp-todo');
      li.dataset.kind = row.kind;
      li.dataset.status = row.status;
      const mark = item('span','rsp-todo-mark',
        row.status === 'completed' ? '✓' : row.status === 'inProgress' ? '•' : '○');
      mark.title = row.status === 'completed' ? '完成' : row.status === 'inProgress' ? '进行中' : '待办';
      li.append(mark, item('span','rsp-todo-text', row.text));
      list.append(li);
    }
    section.append(list);
    return section;
  }
  function draw(focus) {
    if (!active) return;
    const { key, threadId, plan } = active;
    const current = setting(key);
    const header = item('div','rsp-header');
    header.append(item('strong','',title));
    if (!threadId) header.append(item('span','rsp-caption',key ? '新会话草稿' : '未识别聊天'));
    const close = item('button','rsp-icon-button');
    close.type = 'button'; close.setAttribute('aria-label','关闭'); close.title = '关闭';
    close.append(icon('close')); close.onclick = () => dismiss(true); header.append(close);
    const toggle = item('button','rsp-switch');
    toggle.type = 'button';
    toggle.disabled = !key;
    toggle.setAttribute('role','switch');
    toggle.setAttribute('aria-checked',String(current.optedIn));
    const track = item('span','rsp-switch-track');
    track.setAttribute('aria-hidden','true');
    toggle.append(item('span','', threadId ? '在此聊天启用' : '在此新会话启用'), track);
    toggle.onclick = () => {
      const scope = active && composerScope(active.mount.button);
      if (!scope?.key || scope.key !== key || scope.visit !== active.visit || scope.plan !== plan) { dismiss(); return; }
      const saved = setting(key);
      const optedIn = !saved.optedIn;
      try { saveSetting(key,{ ...saved, optedIn }); }
      catch { ctx.toast('\u672a\u80fd\u4fdd\u5b58\u5f53\u524d\u804a\u5929\u7684\u542f\u7528\u72b6\u6001\u3002',{ type:'error' }); return; }
      for (const mount of mounts.values()) update(mount);
      draw('switch');
    };
    const rows = item('div','rsp-rows');
    rows.setAttribute('role','group'); rows.setAttribute('aria-label','推进模式');
    for (const tier of tiers) {
      const selected = current.optedIn && current.mode === tier.key;
      const summary = tier.summary;
      const button = item('button','rsp-row');
      button.type = 'button'; button.dataset.mode = tier.key;
      button.setAttribute('aria-label',tier.name);
      button.setAttribute('aria-description',summary);
      button.setAttribute('aria-pressed',String(selected));
      button.disabled = !key;
      const copy = item('span','rsp-label');
      copy.append(item('span','rsp-name',tier.name),item('span','rsp-caption',summary));
      const tail = item('span','rsp-tail');
      if (selected) tail.append(icon('check','rsp-check'));
      button.append(icon(tier.icon,'rsp-mode-icon'),copy,tail);
      button.onclick = () => {
        const scope = active && composerScope(active.mount.button);
        if (scope?.key !== key || scope.visit !== active.visit || scope.plan !== plan) { dismiss(); return; }
        if (!key) return;
        try { saveSetting(key,{ mode:tier.key, optedIn:true }); }
        catch { ctx.toast('未能保存当前聊天的推进模式。',{ type:'error' }); return; }
        for (const mount of mounts.values()) update(mount);
        dismiss(true);
      };
      rows.append(button);
    }
    menu.replaceChildren(header, toggle, rows);
    menu.append(item('div','rsp-plan-content'));
    paintPlan(threadId);
    menu.append(item('div','rsp-version', version));
    place();
    if (focus === 'switch') toggle.focus({ preventScroll:true });
    else if (focus) menu.querySelector('[data-mode="' + focus + '"]:not(:disabled)')?.focus({ preventScroll:true });
  }
  function open(mount) {
    if (active?.mount === mount) { dismiss(true); return; }
    dismiss();
    const scope = composerScope(mount.button);
    promoteDraft(scope);
    active = { mount, ...scope };
    syncFont(mount, true);
    // The popover lives under body, outside the composer's inheritance tree.
    menu.style.fontFamily = getComputedStyle(mount.button).fontFamily;
    menu.hidden = false;
    if (typeof menu.showPopover === 'function') menu.showPopover();
    update(mount);
    const current = setting(scope.key);
    draw(current.optedIn ? current.mode : 'switch');
  }
  function sync() {
    for (const [container, mount] of mounts) {
      if (!container.isConnected || !mount.button.isConnected) {
        if (typeof mount.scopeKey === 'symbol') draftSettings.delete(mount.scopeKey);
        if (active?.mount === mount) dismiss();
        mounts.delete(container);
        continue;
      }
      const scope = composerScope(mount.button);
      if (typeof mount.scopeKey === 'symbol' && mount.scopeKey !== scope.key) draftSettings.delete(mount.scopeKey);
      mount.scopeKey = scope.key;
      promoteDraft(scope);
      if (scope.threadId && draftSettings.size) {
        const view = retainedPageView(mount.button.closest(activePageSelector));
        if (view?.route.conversationId === scope.threadId) {
          promoteDraft({ threadId:scope.threadId, draftId:submittedDraft(view) });
        }
      }
      if (active?.mount === mount) {
        if (active.key !== scope.key || active.visit !== scope.visit) dismiss();
        else if (active.plan !== scope.plan) active.plan = scope.plan;
      }
      syncFont(mount);
      update(mount);
    }
  }
  ctx.effect(() => {
    const style = marked(item('style'));
    style.id = 'codex-plus-ext-research-session-modes-style';
    style.textContent = `
.rsp-trigger,.rsp-popover{--rsp-fg:var(--codex-plus-text,var(--color-text-default,light-dark(#202020,#eee)));--rsp-muted:light-dark(#505050,#b4b4b4);--rsp-border:var(--codex-plus-border,light-dark(#dedede,#3c3c3c));--rsp-fill:light-dark(#ededee,#353535);--rsp-focus:light-dark(#0866bb,#78b8ff);--rsp-accent:light-dark(#08685d,#82d9c3);font-family:inherit;letter-spacing:0}
.rsp-anchor{display:flex;justify-content:flex-start;min-width:0;padding:2px 1px 4px}
.rsp-icon{display:inline-flex;align-items:center;justify-content:center;width:16px;height:16px;flex:none;line-height:0}.rsp-icon svg{width:100%;height:100%}
.rsp-trigger{display:flex;align-items:center;gap:7px;box-sizing:border-box;min-height:28px;max-width:100%;padding:3px 7px;color:var(--rsp-fg);background:transparent;border:1px solid transparent;border-radius:7px;font-size:12px;line-height:1.4;cursor:pointer;text-align:left}
.rsp-trigger>.rsp-icon:first-child{color:var(--rsp-accent)}.rsp-trigger>.rsp-icon:last-child{width:13px;height:13px;color:var(--rsp-muted)}
.rsp-trigger:hover,.rsp-trigger[aria-expanded=true]{background:var(--rsp-fill)}.rsp-current{color:var(--rsp-muted);font-size:11px;min-width:0;padding-left:7px;border-left:1px solid var(--rsp-border)}
.rsp-trigger:focus-visible,.rsp-popover button:focus-visible{outline:2px solid var(--rsp-focus);outline-offset:-2px}
.rsp-popover{position:fixed;inset:auto;margin:0;z-index:2000;box-sizing:border-box;padding:5px;overflow:auto;overscroll-behavior:contain;scrollbar-width:thin;border:1px solid var(--rsp-border);border-radius:8px;color:var(--rsp-fg);background:var(--codex-plus-bg-elevated,light-dark(#fafafa,#262626));box-shadow:0 8px 28px #0004,0 2px 5px #0002;font-size:13px;line-height:1.35;text-align:left;animation:rsp-in 120ms ease}
@keyframes rsp-in{from{opacity:0;transform:translateY(2px)}to{opacity:1;transform:none}}
@media(prefers-reduced-motion:reduce){.rsp-popover{animation:none}}
.rsp-popover[hidden]{display:none}.rsp-header{display:flex;align-items:center;gap:8px;min-height:30px;padding:0 4px 3px 8px}.rsp-header strong{font-size:12px;font-weight:640;margin-right:auto}.rsp-caption{color:var(--rsp-muted);font-size:11px;line-height:1.4}
.rsp-icon-button{display:grid;place-items:center;width:24px;height:24px;border:0;border-radius:5px;background:transparent;color:var(--rsp-muted);cursor:pointer}.rsp-icon-button .rsp-icon{width:13px;height:13px}.rsp-icon-button:hover{background:var(--rsp-fill);color:var(--rsp-fg)}
.rsp-switch{display:flex;align-items:center;justify-content:space-between;gap:8px;width:100%;min-height:34px;margin-bottom:4px;padding:5px 9px;border:0;border-radius:6px;background:transparent;color:inherit;text-align:left;font:inherit;font-size:12px;cursor:pointer}
.rsp-switch:hover:not(:disabled){background:var(--rsp-fill)}.rsp-switch:disabled{opacity:.58;cursor:default}
.rsp-switch-track{display:flex;align-items:center;flex:none;box-sizing:border-box;width:28px;height:16px;padding:2px;border:1px solid var(--rsp-muted);border-radius:8px;color:var(--rsp-muted)}
.rsp-switch-track::after{content:"";width:10px;height:10px;border-radius:50%;background:currentColor}
.rsp-switch[aria-checked=true] .rsp-switch-track{justify-content:flex-end;color:var(--rsp-accent);border-color:currentColor;background:color-mix(in srgb,var(--rsp-accent) 14%,transparent)}
.rsp-rows{display:grid;gap:2px}.rsp-row{display:grid;grid-template-columns:26px minmax(0,1fr) 36px;align-items:center;gap:8px;box-sizing:border-box;width:100%;min-height:43px;padding:5px 8px;border:0;border-radius:6px;background:transparent;color:inherit;text-align:left;cursor:pointer;font:inherit}.rsp-row:disabled{opacity:.58;cursor:default}.rsp-row[aria-pressed=true]{background:color-mix(in srgb,var(--rsp-accent) 10%,transparent)}.rsp-row:hover:not(:disabled){background:var(--rsp-fill)}
.rsp-mode-icon{width:17px;height:17px;justify-self:center;color:var(--rsp-muted)}.rsp-row[aria-pressed=true] .rsp-mode-icon,.rsp-check{color:var(--rsp-accent)}.rsp-label{display:grid;gap:2px;min-width:0}.rsp-name{font-size:13px;font-weight:590}.rsp-tail{display:flex;align-items:center;justify-content:flex-end;gap:4px;color:var(--rsp-muted)}.rsp-tail .rsp-icon{width:14px;height:14px}
.rsp-plan{margin:6px 3px 1px;padding:8px 5px 3px;border-top:1px solid var(--rsp-border)}.rsp-plan-head{padding:0 3px 4px;color:var(--rsp-muted);font-size:11px}.rsp-todos{list-style:none;margin:0;padding:0;display:grid;gap:3px}.rsp-todo{display:grid;grid-template-columns:12px minmax(0,1fr);gap:6px;align-items:baseline;font-size:11px;line-height:1.45}.rsp-todo-mark{color:var(--rsp-muted);text-align:center}.rsp-todo[data-status=completed] .rsp-todo-text{color:var(--rsp-muted);text-decoration:line-through}.rsp-todo[data-status=inProgress] .rsp-todo-mark{color:var(--rsp-accent)}.rsp-todo[data-kind=extension] .rsp-todo-text{color:var(--rsp-muted)}.rsp-version{margin:6px 8px 2px;color:var(--rsp-muted);font-size:10px;text-align:right}
.rsp-plan-content:empty{display:none}
.rsp-plan-text{padding:0 3px 6px;font-size:12px}
.rsp-plan-text summary{cursor:pointer}
.rsp-plan-body{white-space:pre-wrap;overflow-wrap:anywhere;margin-top:5px}
.rsp-todo-text{overflow-wrap:anywhere}
.rsp-todo[data-kind=plan] .rsp-todo-text{white-space:pre-wrap;color:var(--rsp-fg)}
@media(max-width:320px){.rsp-trigger{gap:4px}.rsp-current{padding-left:4px}.rsp-row{gap:5px}.rsp-header{gap:4px}}
`;
    document.head.append(style);
    document.body.append(menu);
    return () => { dismiss(); for (const mount of mounts.values()) mount.root.remove(); mounts.clear(); menu.remove(); style.remove(); };
  });
  ctx.registerSlot({ slot:'composer.above', render:({ container }) => {
    const root = marked(item('div','rsp-anchor'));
    root.dataset.researchSessionVersion = version;
    const button = item('button','rsp-trigger');
    button.type = 'button'; button.setAttribute('aria-haspopup','dialog'); button.setAttribute('aria-controls',menu.id);
    const mode = item('span','rsp-current');
    button.append(icon('flask'), item('span','',title), mode, icon('down'));
    const mount = { root,button,mode,scopeKey:composerScope(button).key };
    mounts.set(container,mount); root.append(button); container.replaceChildren(root); syncFont(mount); update(mount);
    button.onclick = () => open(mount);
    button.onkeydown = event => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault(); event.stopPropagation(); if (active?.mount !== mount) open(mount);
      }
    };
    return () => {
      if (typeof mount.scopeKey === 'symbol') {
        draftSettings.delete(mount.scopeKey);
      }
      if (active?.mount === mount) dismiss();
      if (mounts.get(container) === mount) mounts.delete(container);
      root.remove();
    };
  } });
  ctx.listen(menu,'keydown',event => {
    const keys = ['ArrowDown','ArrowUp','Home','End'];
    if (!keys.includes(event.key) || !event.target.closest('.rsp-row')) return;
    const rows = [...menu.querySelectorAll('.rsp-row:not(:disabled)')];
    if (!rows.length) return;
    event.preventDefault(); event.stopPropagation();
    const current = rows.indexOf(document.activeElement);
    const index = event.key === 'Home' ? 0 : event.key === 'End' ? rows.length - 1 :
      current < 0 ? (event.key === 'ArrowDown' ? 0 : rows.length - 1) :
      (current + (event.key === 'ArrowDown' ? 1 : -1) + rows.length) % rows.length;
    rows[index].focus({ preventScroll:true });
  });
  ctx.listen(document,'pointerdown',event => {
    if (active && !menu.contains(event.target) && !active.mount.button.contains(event.target)) dismiss();
  },true);
  ctx.listen(document,'focusin',event => {
    if (active && !menu.contains(event.target) && !active.mount.button.contains(event.target)) dismiss();
  });
  ctx.listen(document,'keydown',event => {
    if (!active || event.key !== 'Escape') return;
    event.preventDefault(); event.stopPropagation(); dismiss(true);
  },true);
  ctx.listen(window,'resize',place);
  // The desktop reports this owner on the home, pending and resolved routes, including
  // when React has already removed the submitting composer. A selected browser tab
  // can have a different owner, so it cannot attest the active chat.
  function observeOwner(message) {
    if (message.browserTabId != null || !isDraftId(message.conversationId)) return;
    const id = message.conversationId;
    const route = message.ownerRoutePath?.split('?')[0];
    if (route === '/' || route === '/projects') {
      const pages = document.querySelectorAll(homePageSelector);
      const page = pages.length === 1 ? pages[0] : null;
      const visit = page?.getAttribute('data-rail-home-visit');
      if (!visit || message.sessionConversationId != null) return;
      homeOwners.set(page,{ id, visit });
      for (const mount of mounts.values()) {
        if (mount.button.closest(homePageSelector) === page) composerScope(mount.button);
      }
      return;
    }
    const threadId = message.sessionConversationId;
    if (isThreadId(threadId) && route === '/local/' + threadId) {
      promoteDraft({threadId,draftId:id});
      for (const mount of mounts.values()) update(mount);
    }
  }
  ctx.listen(window,'codex-message-from-view',event => {
    const message = event.detail;
    const prefix = 'thread-client-id-v1:';
    if (event.__codexForwardedViaBridge !== true) return;
    if (message?.type === 'browser-sidebar-owner-sync') { observeOwner(message); return; }
    if (!draftSettings.size ||
        message?.type !== 'persisted-atom-update' || message.deleted !== false ||
        !isDraftId(message.value) || typeof message.key !== 'string' || !message.key.startsWith(prefix)) return;
    let destination;
    try { destination = decodeURIComponent(message.key.slice(prefix.length)); } catch { return; }
    if (!destination.startsWith('local:')) return;
    const threadId = destination.slice('local:'.length);
    if (!isThreadId(threadId)) return;
    // Resolve any draft identity that appeared since the last composer scan.
    for (const mount of mounts.values()) composerScope(mount.button);
    promoteDraft({ threadId, draftId:message.value });
  },true);
  function paintPlan(threadId) {
    const target = active?.threadId === threadId && menu.querySelector('.rsp-plan-content');
    const plan = plans.get(threadId);
    if (!target || !plan) return;
    const wasOpen = target.querySelector('details')?.open;
    target.replaceChildren(planList(plan));
    if (wasOpen && target.querySelector('details')) target.querySelector('details').open = true;
    place();
  }
  function recordPlan(threadId, patch) {
    if (!isThreadId(threadId)) return;
    plans.set(threadId, { items:[], ...plans.get(threadId), ...patch });
    paintPlan(threadId);
  }
  function recordItems(threadId, rows) {
    if (!Array.isArray(rows)) return;
    const items = rows.filter(row => typeof row?.step === 'string' && row.step.trim()).map(row => ({
      kind: /^必做/.test(row.step) ? 'required' : /^(条件扩展|可选)/.test(row.step) ? 'extension' : 'step',
      text:row.step,
      status: row.status === 'completed' ? 'completed' :
        ['inProgress','in_progress'].includes(row.status) ? 'inProgress' : 'pending',
    }));
    recordPlan(threadId, { items, tracked:true });
  }
  ctx.on('session/event', (event, meta) => {
    const type = event?.type || event?.method;
    const data = event?.data ?? event?.params ?? event;
    const threadId = meta?.sessionId || event?.threadId || data?.threadId;
    if (type === 'assistant/message') {
      const text = data?.text;
      const proposal = typeof text === 'string' && text.match(/<proposed_plan>\s*([\s\S]*?)<\/proposed_plan>/);
      const outline = parsePlanText(text);
      if (proposal?.[1]?.trim()) recordPlan(threadId, { text:proposal[1].trim() });
      if (outline && !plans.get(threadId)?.tracked) recordPlan(threadId, { items:outline.items });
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
  });
  function recordNotification(type, params, threadId = params?.threadId) {
    if (type === 'turn/plan/updated') {
      recordItems(threadId, params?.plan?.items ?? params?.plan);
    } else if (type === 'item/completed' && params?.item?.type === 'plan') {
      const text = params.item.text;
      if (typeof text === 'string' && text.trim()) recordPlan(threadId,{ text:text.trim() });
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
  ctx.onScan(sync,{ phase:'light' });
  ctx.intercept('codex/request',(value,next) => {
    if (value?.method !== 'turn/start') return next(value);
    const params = value.params;
    const threadId = params?.threadId;
    const nativeMode = params?.collaborationMode?.mode;
    if (!isThreadId(threadId) || !params.input?.some?.(entry => entry?.type === 'text' && entry.text?.trim()) ||
        (params.collaborationMode != null && nativeMode !== 'default')) return next(value);
    const scopes = [...mounts.values()].filter(mount => mount.button.getClientRects().length > 0)
      .map(mount => composerScope(mount.button)).filter(scope => scope.threadId === threadId);
    if (scopes.length !== 1 || scopes[0].plan) return next(value);
    promoteDraft(scopes[0]);
    const current = setting(threadId);
    if (!current.optedIn) return next(value);
    if (current.mode === 'autonomous') return next(value);
    const prepared = modeRequest(value, controlledContext);
    return next(prepared ?? value);
  });
});
