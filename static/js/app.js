/* ============================================================
   BriefForge · Team BATMAN
   Vanilla ES6 front end for the uncertainty-first brief workflow.
   ============================================================ */
(() => {
  'use strict';

  const API = '/api';
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const CATEGORY_ORDER = [
    'Users & Roles', 'Core Features', 'Business Rules', 'Workflows',
    'Integrations & Payments', 'Constraints & Non-Functional', 'Scope Boundary',
  ];

  const state = {
    health: null,
    presets: [],
    sessions: [],
    data: null,
    sessionId: null,
    loading: true,
    filter: 'All',
    search: '',
    grouped: false,
    brief: null,
    briefTab: 'document',
    build: null,
    buildTimer: null,
    studio: null,
    studioKind: 'app',
    studioTimer: null,
    chat: null,
    chatKind: 'app',
    libraryOpen: false,
    titleSaving: false,
    toastTimer: null,
    lastFocused: null,
  };

  const ICONS = {
    check: '<path d="M5 12.5l4.2 4.2L19 7"/>',
    edit: '<path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16v4z"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    flag: '<path d="M6 21V4m0 1h9l2 3-2 3H6"/>',
    arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
    download: '<path d="M12 4v11M8 11l4 4 4-4M5 20h14"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/>',
    print: '<path d="M7 8V4h10v4M7 17H5a2 2 0 0 1-2-2v-4a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v4a2 2 0 0 1-2 2h-2"/><rect x="7" y="14" width="10" height="6" rx="1"/>',
    doc: '<path d="M5 4h10l4 4v12H5z"/><path d="M15 4v4h4M8 12h8M8 16h5"/>',
    spark: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/><path d="M18 16l.8 2.2L21 19l-2.2.8L18 22l-.8-2.2L15 19l2.2-.8z"/>',
    warning: '<path d="M12 3l9 17H3z"/><path d="M12 9v5M12 17.5v.5"/>',
    shield: '<path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z"/><path d="M9 12l2 2 4-4"/>',
    layers: '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5M3 17l9 5 9-5"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    bolt: '<path d="M13 2L4 14h6l-1 8 9-12h-6z"/>',
    eye: '<path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12z"/><circle cx="12" cy="12" r="2.6"/>',
    chevron: '<path d="M9 6l6 6-6 6"/>',
    refresh: '<path d="M20 11a8 8 0 1 0-2.3 6.3M20 5v6h-6"/>',
  };

  function icon(name, size = 14) {
    return `<svg class="icon" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ''}</svg>`;
  }

  function esc(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[ch]));
  }

  function timeAgo(iso) {
    if (!iso) return '';
    const then = new Date(iso).getTime();
    if (Number.isNaN(then)) return '';
    const diff = Math.max(0, Date.now() - then);
    const mins = Math.round(diff / 60000);
    if (mins < 1) return 'just now';
    if (mins < 60) return `${mins}m ago`;
    const hrs = Math.round(mins / 60);
    if (hrs < 24) return `${hrs}h ago`;
    const days = Math.round(hrs / 24);
    if (days < 7) return `${days}d ago`;
    return new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
  }

  function fmtTime(iso) {
    if (!iso) return '';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    return date.toLocaleString(undefined, {
      day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
    });
  }

  function sourceLabel(req) {
    if (!req) return 'Source';
    if ((req.source_ref || '').includes('User Approved Inference')) return 'User approved';
    if ((req.source_ref || '').includes('Manual Entry')) return 'Manual entry';
    const match = /Clarification #\d+/.exec(req.source_ref || '');
    if (match) return match[0];
    if ((req.source_type || '') === 'Conflict Resolution') return 'Conflict resolution';
    if ((req.source_type || '') === 'AI Inference') return 'AI inference';
    return req.source_type || 'Source';
  }

  // ------------------------------------------------------------------ api
  async function api(path, options = {}) {
    const { method = 'GET', body } = options;
    let response;
    try {
      response = await fetch(API + path, {
        method,
        headers: body ? { 'Content-Type': 'application/json' } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      });
    } catch (networkError) {
      throw new Error('Cannot reach the BriefForge server. Is it still running?');
    }
    let data = null;
    try { data = await response.json(); } catch { /* empty body */ }
    if (!response.ok) {
      const message = data?.error?.message || `Request failed (${response.status}).`;
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function applyState(view, message) {
    state.data = view;
    state.loading = false;
    state.sessionId = view?.session?.id || null;
    if (view?.session) {
      document.title = `${view.session.title} · BriefForge`;
      updateSessionInList(view.session);
    }
    hideError();
    renderAll();
    if (message) showToast(message, 'success');
  }

  function hideError() { $('#errorBanner').hidden = true; }

  function showError(message) {
    $('#errorText').textContent = message;
    $('#errorBanner').hidden = false;
  }

  function showToast(message, type = 'info') {
    const root = $('#toastRoot');
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    const mark = type === 'success' ? '✓' : type === 'error' ? '!' : '◆';
    toast.innerHTML = `<span class="toast-icon">${mark}</span><span>${esc(message)}</span>`;
    root.appendChild(toast);
    setTimeout(() => {
      toast.classList.add('leaving');
      setTimeout(() => toast.remove(), 240);
    }, 4200);
  }

  async function withBusy(el, fn) {
    if (!el) return fn();
    el.classList.add('is-busy');
    if ('disabled' in el) el.disabled = true;
    try {
      return await fn();
    } finally {
      el.classList.remove('is-busy');
      if ('disabled' in el) el.disabled = false;
    }
  }

  // ------------------------------------------------------------------ boot
  async function init() {
    const savedTheme = localStorage.getItem('briefforge-theme');
    const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
    setTheme(savedTheme || (prefersDark ? 'dark' : 'light'));
    bindEvents();
    if (!navigator.platform.toLowerCase().includes('mac')) {
      const kbd = $('#searchKbd');
      if (kbd) kbd.textContent = 'Ctrl K';
    }
    renderSkeletons();
    try {
      const [health, presets, sessions] = await Promise.all([
        api('/health'), api('/presets'), api('/sessions'),
      ]);
      state.health = health;
      state.presets = presets.presets || [];
      state.sessions = sessions.sessions || [];
      renderEngine();
      renderLibrary();
      if (state.sessions.length) {
        await loadSession(state.sessions[0].id, true);
      } else {
        state.loading = false;
        renderAll();
      }
    } catch (error) {
      state.loading = false;
      renderAll();
      showError(error.message);
    }
  }

  async function loadSession(id, keepSkeleton = false) {
    state.sessionId = id;
    state.loading = true;
    if (!keepSkeleton) renderSkeletons();
    try {
      const view = await api(`/sessions/${id}`);
      state.loading = false;
      applyState(view);
      closeLibrary();
      if (state.data?.requirements?.length) {
        const intro = state.data.readiness?.gate_applied
          ? 'Demo session loaded with an open contradiction. Resolve it in the Clarification Studio.'
          : 'Session loaded.';
        if (state.data.session.id === id && state.data.active_contradictions?.length) {
          showToast(intro, 'info');
        }
      }
      return view;
    } catch (error) {
      state.loading = false;
      renderAll();
      showError(error.message);
      throw error;
    }
  }

  async function refreshSessions() {
    try {
      const response = await api('/sessions');
      state.sessions = response.sessions || [];
      renderLibrary();
    } catch { /* non-fatal */ }
  }

  function updateSessionInList(session) {
    if (!session) return;
    const index = state.sessions.findIndex((item) => item.id === session.id);
    const view = state.data;
    const payload = {
      ...(index >= 0 ? state.sessions[index] : {}),
      ...session,
      requirement_count: view?.requirements?.length ?? state.sessions[index]?.requirement_count ?? 0,
      active_conflicts: view?.active_contradictions?.length ?? state.sessions[index]?.active_conflicts ?? 0,
    };
    if (index >= 0) state.sessions.splice(index, 1);
    state.sessions.unshift(payload);
    renderLibrary();
  }

  // ------------------------------------------------------------------ chrome
  function setTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('briefforge-theme', theme);
  }

  function toggleTheme() {
    const next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    setTheme(next);
    showToast(next === 'dark' ? 'Dark theme on.' : 'Light theme on.');
  }

  function shortModel(model) {
    return String(model || 'live model').split('/').pop();
  }

  function renderEngine() {
    const engine = state.health?.engine;
    const pill = $('#enginePill');
    const label = $('#engineLabel');
    if (!engine) {
      pill.classList.add('offline');
      label.textContent = 'Engine offline';
      return;
    }
    pill.classList.toggle('connected', engine.connected);
    pill.classList.toggle('offline', !engine.connected);
    label.textContent = engine.connected
      ? `${engine.provider_label || 'Live'} · ${shortModel(engine.model)}`
      : 'Deterministic Fallback';
    pill.title = engine.connected
      ? `${engine.provider_label} live inference · ${engine.model} (fallback ${shortModel(engine.fallback_model)}). ${engine.hint || ''}`
      : (engine.hint || 'No live API key detected. Every feature runs on the deterministic rule engine.');
    const drawerEngine = $('#drawerEngine');
    if (drawerEngine) drawerEngine.textContent = engine.label;
  }

  function liveEngineOn() {
    return Boolean(state.health?.engine?.connected);
  }

  function readinessRing(score, size, radius) {
    const circumference = 2 * Math.PI * radius;
    const offset = circumference * (1 - Math.max(0, Math.min(100, score)) / 100);
    const center = size / 2;
    return `<svg viewBox="0 0 ${size} ${size}" aria-hidden="true">
      <circle class="ring-bg" cx="${center}" cy="${center}" r="${radius}"></circle>
      <circle class="ring-fg" cx="${center}" cy="${center}" r="${radius}"
        stroke-dasharray="${circumference.toFixed(2)}" stroke-dashoffset="${offset.toFixed(2)}"></circle>
      <text x="${center}" y="${center}" class="ring-num" text-anchor="middle" dominant-baseline="central">${score}</text>
    </svg>`;
  }

  function renderChrome() {
    const view = state.data;
    const titleText = $('#projectTitleText');
    const editing = $('#titleEditInput');
    if (!editing) {
      titleText.textContent = view?.session?.title || 'No brief selected';
    }
    const meta = $('#projectMeta');
    if (view) {
      const counts = view.readiness?.breakdown || {};
      meta.innerHTML = [
        esc(view.session.stage || 'Interview'),
        `${view.requirements.length} requirements`,
        `${counts.confirmed || 0} confirmed`,
        `${view.clarifications.length} clarifications`,
        view.active_contradictions.length ? `<strong style="color:var(--crimson)">${view.active_contradictions.length} conflict</strong>` : null,
      ].filter(Boolean).join(' <span class="dot-sep">·</span> ');
      document.title = `${view.session.title} · BriefForge`;
    } else {
      meta.textContent = 'Create a session to forge your first brief';
    }

    const chip = $('#gaugeChip');
    const readiness = view?.readiness;
    chip.className = 'gauge-chip' + (readiness ? ` tone-${readiness.tone}` : '');
    if (readiness) {
      $('#gaugeMini').innerHTML = readinessRing(readiness.score, 40, 16);
      $('#gaugeScore').textContent = `${readiness.score}%`;
      $('#gaugeLabel').textContent = readiness.label.replace(/^Draft · /, '');
      chip.title = `Readiness ${readiness.score}% · ${readiness.label}. Click for the breakdown.`;
    } else {
      $('#gaugeMini').innerHTML = readinessRing(0, 40, 16);
      $('#gaugeScore').textContent = '—';
      $('#gaugeLabel').textContent = 'No session';
    }
    $('#groupBtn').classList.toggle('active', state.grouped);
  }

  // ------------------------------------------------------------------ rail
  function renderRail() {
    const root = $('#railContent');
    const view = state.data;
    if (state.loading && !view) {
      root.innerHTML = `<div class="rail-card"><div class="skeleton sk-line w40"></div><div class="skeleton sk-line w90"></div><div class="skeleton sk-line w70"></div></div>`;
      return;
    }
    if (!view) {
      root.innerHTML = `
        <div class="rail-card">
          <div class="rail-eyebrow">BriefForge</div>
          <p class="rail-note">Pick a demo preset or describe a project. The engine extracts requirements, labels every statement by truth state, and interviews you until the brief is safe to build.</p>
          <div class="rail-actions" style="margin-top:10px">
            <button class="btn btn-primary btn-block" data-action="new-session">${icon('plus', 14)} New brief</button>
            <button class="btn btn-secondary btn-block" data-action="open-library">Session library</button>
          </div>
        </div>`;
      return;
    }

    const r = view.readiness;
    const b = r.breakdown;
    const pct = (value) => Math.max(0, Math.min(100, value));
    const confirmedWidth = b.confirmed ? pct(b.confirmed / Math.max(1, view.requirements.length) * 100) : 0;
    const inferredWidth = b.inferred ? pct(b.inferred / Math.max(1, view.requirements.length) * 100) : 0;
    const conflictWidth = b.conflicting ? pct(b.conflicting / Math.max(1, view.requirements.length) * 100) : 0;

    root.innerHTML = `
      <div class="rail-card" id="readinessCard">
        <div class="rail-eyebrow"><span>Project readiness</span><span>${esc(r.label.split('·')[0].trim())}</span></div>
        <div class="readiness-hero tone-${r.tone}">
          <div class="readiness-ring">${readinessRing(r.score, 76, 32)}</div>
          <div class="readiness-copy">
            <div class="status-label tone-text-${r.tone}">${esc(r.label)}</div>
            <div class="status-note">${b.confirmed} of ${view.requirements.length} requirements confirmed. ${b.unknown_blockers ? `${b.unknown_blockers} critical blocker${b.unknown_blockers > 1 ? 's' : ''} open.` : 'No critical blockers.'}</div>
          </div>
        </div>
        ${r.gate_applied ? `<div class="gate-flag">${icon('warning', 13)} <span>Readiness gate: capped at ${r.gate_cap}% until ${b.conflicts} contradiction is resolved. Both statements are preserved.</span></div>` : ''}
        <div class="breakdown-grid">
          <div class="breakdown-item"><span class="swatch swatch-confirmed"></span>Confirmed <b>${b.confirmed}</b></div>
          <div class="breakdown-item"><span class="swatch swatch-inferred"></span>Inferred <b>${b.inferred}</b></div>
          <div class="breakdown-item"><span class="swatch swatch-unknown"></span>Unknown <b>${b.unknown}</b></div>
          <div class="breakdown-item"><span class="swatch swatch-conflicting"></span>Conflicts <b>${b.conflicting}</b></div>
        </div>
        <div class="weight-line"><span>Weighted coverage</span><span>${r.earned_weight} / ${r.total_weight || 0} pts</span></div>
        <div class="weight-bar">
          <span style="width:${confirmedWidth}%;background:var(--green)"></span>
          <span style="width:${inferredWidth}%;background:var(--amber)"></span>
          <span style="width:${conflictWidth}%;background:var(--crimson)"></span>
        </div>
        ${b.out_of_scope ? `<div class="weight-line"><span>${b.out_of_scope} item${b.out_of_scope > 1 ? 's' : ''} out of scope</span><span>excluded from score</span></div>` : ''}
      </div>

      <div class="rail-card">
        <div class="rail-eyebrow"><span>Blocking issues</span><span>${r.blockers.length}</span></div>
        ${r.blockers.length ? `<div class="blocker-list">${r.blockers.map((blocker) => `
          <button class="blocker-item" data-action="focus-req" data-id="${esc(blocker.id)}">
            <span class="blocker-dot"></span>
            <span><b>${esc(blocker.type === 'conflict' ? 'Conflict' : 'Unknown blocker')}</b>${esc(blocker.code)} · ${esc(blocker.title)}</span>
          </button>`).join('')}</div>`
        : `<div class="no-blockers">${icon('shield', 14)} No blocking issues. Gate clear.</div>`}
      </div>

      <div class="rail-card">
        <div class="rail-eyebrow"><span>Session pulse</span><span>${esc(view.session.stage)}</span></div>
        <div class="rail-stats">
          <div class="rail-stat"><b>${view.requirements.length}</b><span>Requirements</span></div>
          <div class="rail-stat"><b>${view.clarifications.length}</b><span>Answers captured</span></div>
          <div class="rail-stat"><b>${b.unknown}</b><span>Open unknowns</span></div>
          <div class="rail-stat"><b>${b.out_of_scope}</b><span>Out of scope</span></div>
        </div>
        <div class="rail-actions" style="margin-top:10px">
          <button class="btn btn-secondary btn-block" data-action="start-intake">${icon('plus', 13)} Add project detail</button>
          <button class="btn btn-ghost btn-block" data-action="open-brief">${icon('doc', 13)} Compile brief</button>
        </div>
      </div>

      <div class="rail-card">
        <div class="rail-eyebrow">Demo playbook</div>
        <p class="rail-note"><b>1.</b> Resolve the contradiction in the radar.<br><b>2.</b> Answer the high-impact question.<br><b>3.</b> Confirm the amber inferences.<br><b>4.</b> Compile the verified brief at 90%+.</p>
      </div>`;
  }

  // ------------------------------------------------------------------ board
  const FILTERS = [
    { key: 'All', label: 'All' },
    { key: 'Confirmed', label: 'Confirmed' },
    { key: 'Inferred', label: 'Inferred' },
    { key: 'Unknown', label: 'Unknown' },
    { key: 'Conflicting', label: 'Conflicting' },
    { key: 'Blockers', label: 'Blockers Only' },
  ];

  function filterCount(key) {
    const reqs = state.data?.requirements || [];
    if (key === 'All') return reqs.length;
    if (key === 'Blockers') {
      return reqs.filter((r) => r.scope !== 'Out of Scope' && r.priority === 'Critical (Blocker)' && ['Unknown', 'Conflicting'].includes(r.status)).length;
    }
    return reqs.filter((r) => r.status === key).length;
  }

  function visibleRequirements() {
    let reqs = state.data?.requirements || [];
    if (state.filter === 'Blockers') {
      reqs = reqs.filter((r) => r.scope !== 'Out of Scope' && r.priority === 'Critical (Blocker)' && ['Unknown', 'Conflicting'].includes(r.status));
    } else if (state.filter !== 'All') {
      reqs = reqs.filter((r) => r.status === state.filter);
    }
    const q = state.search.trim().toLowerCase();
    if (q) {
      reqs = reqs.filter((r) => [r.code, r.title, r.description, r.category, r.source_ref, r.source_type]
        .join(' ').toLowerCase().includes(q));
    }
    return reqs;
  }

  function renderFilterTabs() {
    $('#filterTabs').innerHTML = FILTERS.map((f) => {
      const count = filterCount(f.key);
      return `<button class="filter-tab ${state.filter === f.key ? 'active' : ''} ${f.key === 'Conflicting' ? 'tab-conflicting' : ''}"
        data-action="filter" data-filter="${f.key}" role="tab" aria-selected="${state.filter === f.key}">
        ${f.label} <span class="count">${count}</span>
      </button>`;
    }).join('');
  }

  function statusBadge(status) {
    const cls = { Confirmed: 'confirmed', Inferred: 'inferred', Unknown: 'unknown', Conflicting: 'conflicting' }[status] || 'unknown';
    return `<span class="truth-badge badge-${cls}">${esc(status)}</span>`;
  }

  function cardActions(req) {
    if (req.status === 'Conflicting') {
      return `<span class="conflict-hint">${icon('warning', 12)} Two statements preserved</span>
        <span class="spacer"></span>
        <button class="btn btn-small btn-secondary" data-action="scroll-radar">Open radar ${icon('arrow', 11)}</button>`;
    }
    const buttons = [];
    if (req.status === 'Inferred') {
      buttons.push(`<button class="btn btn-small btn-primary" data-action="confirm-req" data-id="${esc(req.id)}">${icon('check', 12)} Confirm as fact</button>`);
    }
    buttons.push(`<button class="btn btn-small btn-secondary" data-action="edit-req" data-id="${esc(req.id)}">${icon('edit', 11)} Edit</button>`);
    if (req.status === 'Inferred') {
      buttons.push(`<button class="link-btn" data-action="reject-req" data-id="${esc(req.id)}">Reject</button>`);
    }
    if (req.status === 'Unknown') {
      buttons.push(`<button class="link-btn" data-action="focus-question">Answer in interview</button>`);
    }
    buttons.push(`<button class="link-btn" data-action="toggle-scope" data-id="${esc(req.id)}">${req.scope === 'Out of Scope' ? 'Bring in scope' : 'Move out of scope'}</button>`);
    return buttons.join('');
  }

  function requirementCard(req) {
    const statusClass = req.status.toLowerCase();
    const confidenceColor = req.status === 'Confirmed' ? 'var(--green)' : req.status === 'Inferred' ? 'var(--amber)' : 'var(--slate)';
    const out = req.scope === 'Out of Scope';
    return `
      <article class="req-card status-${statusClass}" id="card-${esc(req.code)}" data-card-id="${esc(req.id)}">
        <div class="req-top">
          <span class="req-code">${esc(req.code)}</span>
          ${statusBadge(req.status)}
          <span class="priority-chip ${req.priority.startsWith('Critical') ? 'critical' : req.priority === 'Optional' ? 'optional' : ''}">${esc(req.priority.replace(' (Blocker)', ''))}</span>
          <span class="scope-chip ${out ? 'out' : ''}">${esc(req.scope)}</span>
        </div>
        <h3 class="req-title">${esc(req.title)}</h3>
        <p class="req-desc">${esc(req.description)}</p>
        <div class="req-meta">
          <button class="source-pill" data-action="trace" data-id="${esc(req.id)}" title="${esc(req.source_ref)}">
            <span class="src-dot"></span>${icon('doc', 9)} ${esc(sourceLabel(req))}
          </button>
          <span class="confidence-chip">
            <span class="confidence-track"><span style="width:${Math.max(4, Math.min(100, req.confidence))}%;background:${confidenceColor}"></span></span>
            ${req.confidence}%
          </span>
          <span class="req-category">${esc(req.category)}</span>
        </div>
        <div class="req-actions">${cardActions(req)}</div>
      </article>`;
  }

  function renderBoard() {
    renderFilterTabs();
    const view = state.data;
    if (!view) {
      $('#boardSub').textContent = 'Nothing loaded yet';
      $('#requirementBoard').innerHTML = `
        <div class="board-empty">
          <div class="empty-icon">${icon('layers', 30)}</div>
          <h3>No requirements to show</h3>
          <p>Start a new brief or load one from the session library. Presets run end-to-end in under a minute.</p>
          <button class="btn btn-primary" data-action="new-session">${icon('spark', 14)} Start a brief</button>
        </div>`;
      return;
    }
    const reqs = visibleRequirements();
    const b = view.readiness.breakdown;
    $('#boardSub').textContent = `${view.requirements.length} requirements · ${b.confirmed} confirmed · ${b.inferred} inferred · ${b.unknown} unknown · ${b.conflicts} conflict${b.conflicts === 1 ? '' : 's'}`;

    if (!reqs.length) {
      $('#requirementBoard').innerHTML = `
        <div class="board-empty">
          <div class="empty-icon">${icon('eye', 28)}</div>
          <h3>No matching requirements</h3>
          <p>${state.search ? `Nothing matches “${esc(state.search)}” in this filter.` : 'This filter is clear. Every requirement in it is resolved.'}</p>
          <button class="btn btn-secondary btn-small" data-action="filter" data-filter="All">Show all requirements</button>
        </div>`;
      return;
    }

    if (!state.grouped) {
      $('#requirementBoard').innerHTML = reqs.map(requirementCard).join('');
      return;
    }
    let html = '';
    for (const category of CATEGORY_ORDER) {
      const group = reqs.filter((r) => r.category === category);
      if (!group.length) continue;
      html += `<section class="board-group">
        <div class="board-group-head">${esc(category)} <span class="count">${group.length}</span></div>
        ${group.map(requirementCard).join('')}
      </section>`;
    }
    $('#requirementBoard').innerHTML = html;
  }

  // ------------------------------------------------------------------ interview
  function renderInterview() {
    const root = $('#interviewPane');
    if (state.loading && !state.data) {
      root.innerHTML = `<div class="sk-card"><div class="skeleton sk-line w40"></div><div class="skeleton sk-line w90"></div><div class="skeleton sk-line w70"></div><div class="sk-actions"><div class="skeleton sk-pill"></div><div class="skeleton sk-pill"></div></div></div>`;
      return;
    }
    const view = state.data;
    if (!view) {
      root.innerHTML = `<div class="interview-done"><div class="done-mark">${icon('spark', 20)}</div><h3>Ready to forge</h3><p>Create a brief to start the adaptive clarification interview.</p><button class="btn btn-primary" data-action="new-session">Start a brief</button></div>`;
      return;
    }
    const parts = [];
    for (const contradiction of view.active_contradictions || []) {
      parts.push(contradictionCard(contradiction, view));
    }
    if (view.active_contradictions?.length) {
      parts.push(`<div class="section-block"><div class="section-body" style="padding-top:12px">
        <p class="rail-note" style="border-color:var(--crimson)">The interview is paused. Resolve the contradiction above so neither statement is silently overwritten.</p>
      </div></div>`);
    } else if (view.next_question) {
      parts.push(questionCard(view.next_question, view));
    } else {
      parts.push(interviewCompleteCard(view));
    }
    parts.push(historySection(view));
    parts.push(scopeGuard(view));
    root.innerHTML = parts.join('');
  }

  function contradictionCard(contradiction, view) {
    const req = view.requirements.find((r) => r.id === contradiction.requirement_id);
    return `
      <section class="radar" id="radar-${esc(contradiction.code)}">
        <div class="radar-head">
          <span class="radar-title"><span class="radar-pulse"></span> ${icon('warning', 12)} Contradiction radar</span>
          <span class="radar-cap">${esc(contradiction.code)} · READINESS CAPPED</span>
        </div>
        <div class="radar-req">${req ? esc(req.code) + ' · ' + esc(req.title) : 'Conflicting statements'}</div>
        <div class="radar-sub">New input conflicts with a fact that was already Confirmed. Nothing was overwritten.</div>
        <div class="statements">
          <div class="statement">
            <div class="stmt-label"><span>Statement A</span><span>${esc(contradiction.source_a)}</span></div>
            <blockquote>${esc(contradiction.statement_a)}</blockquote>
          </div>
          <div class="statement statement-b">
            <div class="stmt-label"><span>Statement B</span><span>${esc(contradiction.source_b)}</span></div>
            <blockquote>${esc(contradiction.statement_b)}</blockquote>
          </div>
        </div>
        <div class="resolution-actions">
          <button class="btn btn-secondary" data-action="resolve-conflict" data-cid="${esc(contradiction.id)}" data-choice="keep_a">${icon('check', 11)} Keep Statement A</button>
          <button class="btn btn-secondary" data-action="resolve-conflict" data-cid="${esc(contradiction.id)}" data-choice="accept_b">Accept Statement B</button>
          <button class="btn btn-ghost btn-merge" data-action="toggle-merge" data-target="merge-${esc(contradiction.id)}">Merge / custom rule</button>
        </div>
        <div class="merge-box" id="merge-${esc(contradiction.id)}" hidden>
          <textarea id="merge-note-${esc(contradiction.id)}" placeholder="Write the merged rule, e.g. “Cash is accepted at the counter, but online prepayment stays available for students.”"></textarea>
          <button class="btn btn-primary btn-small" data-action="resolve-conflict" data-cid="${esc(contradiction.id)}" data-choice="merge">Save merged rule</button>
        </div>
        <div class="radar-foot"><span>Readiness cannot pass 65% while this conflict is active.</span><span>${timeAgo(contradiction.created_at)}</span></div>
      </section>`;
  }

  function questionCard(question, view) {
    const targets = (question.targets || []).filter((t) => t.status !== 'Confirmed');
    const answered = view.clarifications.length;
    return `
      <section class="question-card" id="questionCard">
        <div class="q-eyebrow">
          <span class="q-topic">${esc(question.topic)}</span>
          ${question.estimate ? `<span class="q-boost">${icon('bolt', 10)} up to +${question.estimate}%</span>` : ''}
        </div>
        <h2 class="q-text">${esc(question.text)}</h2>
        <div class="q-why"><b>Why this matters:</b> ${esc(question.why)}</div>
        <div class="options">
          ${question.options.map((option, index) => `
            <button class="option-btn" data-action="answer-option" data-qid="${esc(question.id)}" data-oid="${esc(option.id)}">
              <span class="opt-key">${String.fromCharCode(65 + index)}</span>
              <span class="opt-copy">
                <span class="opt-label">${esc(option.label)}</span>
                <span class="opt-detail">${esc(option.detail)}</span>
              </span>
            </button>`).join('')}
        </div>
        <div class="custom-answer">
          <textarea id="customAnswer" rows="2" placeholder="Or write a precise answer in your own words…" aria-label="Custom clarification answer"></textarea>
          <div class="row">
            <span class="hint">Typed answers are saved as Confirmed with you as the source.</span>
            <button class="btn btn-small btn-secondary" data-action="submit-custom" data-qid="${esc(question.id)}">Send answer</button>
          </div>
        </div>
        <div class="q-footer">
          <span class="q-progress-text">${targets.length ? `Resolves ${targets.map((t) => esc(t.code)).join(' · ')}` : 'No open targets'}</span>
          <button class="defer-btn" data-action="defer-question" data-qid="${esc(question.id)}">Skip / Defer</button>
        </div>
        <div class="q-progress-text" style="margin-top:6px;opacity:.75">${answered} answer${answered === 1 ? '' : 's'} captured so far</div>
      </section>`;
  }

  function interviewCompleteCard(view) {
    const r = view.readiness;
    const ready = r.score >= 90 && !r.gate_applied;
    return `
      <div class="interview-done">
        <div class="done-mark">${ready ? icon('check', 20) : icon('eye', 18)}</div>
        <h3>${ready ? 'Interview complete — brief is development-ready' : 'No high-impact questions left'}</h3>
        <p>${ready
          ? 'Every critical blocker is resolved and the readiness gate is clear. Compile the verified engineering brief for export.'
          : `Readiness is ${r.score}%. Review unresolved items and confirm inferred statements before compiling the brief.`}</p>
        <button class="btn btn-primary" data-action="open-brief">${icon('doc', 14)} Compile &amp; export brief</button>
      </div>`;
  }

  function historySection(view) {
    const clarifications = view.clarifications || [];
    const r = view.readiness;
    return `
      <section class="section-block">
        <button class="section-head" data-action="toggle-section" data-target="historyBody">
          ${icon('clock', 12)} Interview progress &amp; history <span class="count">${clarifications.length}</span>
          <span class="chev">${icon('chevron', 13)}</span>
        </button>
        <div class="section-body" id="historyBody">
          <div class="progress-track"><span style="width:${Math.max(2, r.score)}%"></span></div>
          <div class="progress-caption"><span>${clarifications.length} answers captured</span><span>${r.score}% readiness</span></div>
          ${clarifications.length ? `<ul class="history-list">
            ${clarifications.slice().reverse().map((c) => `
              <li class="history-item">
                <span class="history-seq">${c.seq}</span>
                <div class="history-copy">
                  <div class="history-answer">${esc(c.answer)}</div>
                  <div class="history-q">${esc(c.question || 'Clarification')}</div>
                  <div class="history-actions">
                    <button data-action="revise-clarification" data-cid="${c.id}">Revise</button>
                    <span class="time">${fmtTime(c.created_at)}</span>
                  </div>
                </div>
              </li>`).join('')}
          </ul>` : '<div class="scope-empty">No answers yet. Choose an option above to start the traceable interview.</div>'}
        </div>
      </section>`;
  }

  function scopeGuard(view) {
    const inScope = view.scope?.in || [];
    const outScope = view.scope?.out || [];
    return `
      <section class="section-block">
        <button class="section-head" data-action="toggle-section" data-target="scopeBody">
          ${icon('shield', 12)} Scope guard <span class="count">${inScope.length}/${outScope.length}</span>
          <span class="chev">${icon('chevron', 13)}</span>
        </button>
        <div class="section-body" id="scopeBody">
          <div class="scope-columns">
            <div class="scope-col">
              <h4 class="in">In scope · ${inScope.length}</h4>
              <ul class="scope-list">
                ${inScope.length ? inScope.map((item) => `<li><button data-action="focus-req" data-id="${esc(item.id)}"><span class="sc-code">${esc(item.id.split(':').pop())}</span><span>${esc(item.title)}</span></button></li>`).join('') : '<li class="scope-empty">Nothing yet</li>'}
              </ul>
            </div>
            <div class="scope-col">
              <h4 class="out">Out of scope · ${outScope.length}</h4>
              <ul class="scope-list">
                ${outScope.length ? outScope.map((item) => `<li><button data-action="focus-req" data-id="${esc(item.id)}"><span class="sc-code">${esc(item.id.split(':').pop())}</span><span>${esc(item.title)}</span></button></li>`).join('') : '<li class="scope-empty">No exclusions</li>'}
              </ul>
            </div>
          </div>
        </div>
      </section>`;
  }

  function renderAll() {
    renderChrome();
    renderBoard();
    renderInterview();
    renderRail();
  }

  function renderSkeletons() {
    renderChrome();
    $('#requirementBoard').innerHTML = Array.from({ length: 4 }).map(() => `
      <div class="sk-card">
        <div class="skeleton sk-line w40"></div>
        <div class="skeleton sk-line w90"></div>
        <div class="skeleton sk-line w70"></div>
        <div class="sk-actions"><div class="skeleton sk-pill"></div><div class="skeleton sk-pill"></div></div>
      </div>`).join('');
    renderInterviewSkeletonOnly();
    $('#railContent').innerHTML = `<div class="rail-card"><div class="skeleton sk-line w40"></div><div class="skeleton sk-line w90"></div><div class="skeleton sk-line w70"></div></div>`;
  }

  function renderInterviewSkeletonOnly() {
    $('#interviewPane').innerHTML = `<div class="sk-card"><div class="skeleton sk-line w40"></div><div class="skeleton sk-line w90"></div><div class="skeleton sk-line w70"></div><div class="sk-actions"><div class="skeleton sk-pill"></div><div class="skeleton sk-pill"></div></div></div>`;
  }

  function renderBoardSkeleton() {
    $('#requirementBoard').innerHTML = Array.from({ length: 3 }).map(() => `
      <div class="sk-card"><div class="skeleton sk-line w40"></div><div class="skeleton sk-line w90"></div><div class="skeleton sk-line w70"></div></div>`).join('');
  }

  // ------------------------------------------------------------------ library
  function renderLibrary() {
    const list = $('#sessionList');
    if (!list) return;
    if (!state.sessions.length) {
      list.innerHTML = '<div class="scope-empty" style="padding:10px">No saved sessions yet.</div>';
      return;
    }
    list.innerHTML = state.sessions.map((session) => `
      <div class="session-item ${session.id === state.sessionId ? 'active' : ''}">
        <button class="session-load" data-action="load-session" data-id="${esc(session.id)}">
          <h3>${esc(session.title)}</h3>
          <div class="session-meta">
            <span>${esc(session.stage || 'Draft')}</span>
            <span>${session.requirement_count || 0} reqs</span>
            ${session.active_conflicts ? `<span class="mini-badge conflict">${session.active_conflicts} conflict</span>` : ''}
            <span>${timeAgo(session.updated_at)}</span>
          </div>
        </button>
        <div class="session-tools">
          <button class="icon-btn" data-action="duplicate-session" data-id="${esc(session.id)}" title="Duplicate session" aria-label="Duplicate session">${icon('copy', 12)}</button>
          <button class="icon-btn" data-action="delete-session" data-id="${esc(session.id)}" title="Delete session" aria-label="Delete session">${icon('x', 12)}</button>
        </div>
      </div>`).join('');
  }

  function openLibrary() {
    state.libraryOpen = true;
    $('#libraryDrawer').classList.add('open');
    $('#libraryDrawer').setAttribute('aria-hidden', 'false');
    $('#libraryScrim').hidden = false;
  }

  function closeLibrary() {
    state.libraryOpen = false;
    $('#libraryDrawer').classList.remove('open');
    $('#libraryDrawer').setAttribute('aria-hidden', 'true');
    $('#libraryScrim').hidden = true;
  }

  // ------------------------------------------------------------------ modals
  function openModal(html, { small = false, wide = false } = {}) {
    closePopover();
    state.lastFocused = document.activeElement;
    const root = $('#modalRoot');
    root.innerHTML = `<div class="modal-overlay" data-overlay="true">
      <div class="modal-panel ${small ? 'small' : ''} ${wide ? 'wide' : ''}" role="dialog" aria-modal="true">${html}</div>
    </div>`;
    document.body.classList.add('no-scroll');
    const focusTarget = root.querySelector('input, textarea, select, button.btn-primary, button');
    if (focusTarget) setTimeout(() => focusTarget.focus(), 30);
  }

  function closeModal() {
    if (state.studio) {
      state.studio = null;
      clearInterval(state.studioTimer);
      state.studioTimer = null;
    }
    $('#modalRoot').innerHTML = '';
    document.body.classList.remove('no-scroll');
    const last = state.lastFocused;
    state.lastFocused = null;
    if (last && last.isConnected && typeof last.focus === 'function') {
      setTimeout(() => last.focus(), 20);
    }
  }

  function modalHead(title, subtitle) {
    return `<div class="modal-head">
      <div><h2>${esc(title)}</h2>${subtitle ? `<p>${esc(subtitle)}</p>` : ''}</div>
      <button class="icon-btn ghost modal-close" data-action="close-modal" aria-label="Close">×</button>
    </div>`;
  }

  function openNewSession(prefill = '') {
    closeLibrary();
    const presets = state.presets.map((preset) => `
      <button class="preset-card" data-action="use-preset" data-key="${esc(preset.key)}">
        <h4>${esc(preset.title)}</h4>
        <p>${esc(preset.blurb)}</p>
        <span class="preset-tag">1-CLICK DEMO · ${preset.requirement_count} REQS</span>
      </button>`).join('');
    openModal(`
      ${modalHead('Start a new brief', 'Vague request in. Verified engineering brief out.')}
      <div class="modal-body">
        <div class="preset-grid">${presets}</div>
        <div class="divider-or">or describe your own project</div>
        <div class="intake-label"><span>Project request</span><span class="char-count" id="charCount">${prefill.length} / 6000</span></div>
        <textarea class="intake-area" id="newRequest" maxlength="6000" placeholder="Example: I need an internal tool for employees to book meeting rooms and for facilities to approve catering requests.">${esc(prefill)}</textarea>
        <div class="form-hint">One sentence or a full RFP both work. The engine labels every statement Confirmed, Inferred or Unknown.</div>
        <div class="form-field" style="margin-top:12px">
          <label for="newTitleInput">Project title (optional)</label>
          <input id="newTitleInput" maxlength="90" placeholder="Leave blank to let BriefForge name it">
        </div>
      </div>
      <div class="modal-foot">
        <span class="left-note">${liveEngineOn() ? 'Custom requests use the live model with strict JSON validation. Presets stay deterministic so demos repeat exactly.' : 'Presets and custom requests run on the deterministic rule engine.'}</span>
        <button class="btn btn-ghost" data-action="close-modal">Cancel</button>
        <button class="btn btn-primary" data-action="create-session">${icon('spark', 14)} Analyze &amp; forge brief</button>
      </div>`);
    setTimeout(() => $('#newRequest')?.focus(), 40);
  }

  async function createSession(body, trigger) {
    await withBusy(trigger, async () => {
      closeModal();
      showToast('Forging requirements from the request…');
      try {
        const view = await api('/sessions', { method: 'POST', body });
        state.data = view;
        state.sessionId = view.session.id;
        state.filter = 'All';
        state.search = '';
        state.grouped = false;
        const search = $('#searchInput');
        if (search) search.value = '';
        await refreshSessions();
        applyState(view);
        const engineNote = view.session.engine_mode === 'live'
          ? `${state.health?.engine?.provider_label || 'Live model'} analysis`
          : 'deterministic engine';
        showToast(`Brief created with ${view.requirements.length} requirements via ${engineNote}.`, 'success');
        renderEngine();
      } catch (error) {
        showError(error.message);
        showToast(error.message, 'error');
      }
    });
  }

  function openRequirementModal(req = null) {
    if (!state.data) return;
    const editing = Boolean(req);
    const categories = CATEGORY_ORDER.map((category) => `<option value="${esc(category)}" ${req?.category === category ? 'selected' : ''}>${esc(category)}</option>`).join('');
    const priorities = ['Critical (Blocker)', 'Important', 'Optional'].map((p) => `<option value="${esc(p)}" ${req?.priority === p ? 'selected' : ''}>${esc(p)}</option>`).join('');
    openModal(`
      ${modalHead(editing ? `Edit ${req.code}` : 'Add a requirement', editing ? 'Changes to a Confirmed statement run a conflict check.' : 'Inject a rule or constraint the client just gave you.')}
      <div class="modal-body">
        <div class="form-field">
          <label for="reqTitle">Title</label>
          <input id="reqTitle" maxlength="120" value="${esc(req?.title || '')}" placeholder="What must be true?">
        </div>
        <div class="form-field">
          <label for="reqDescription">Testable description</label>
          <textarea id="reqDescription" rows="4" placeholder="State the rule so a test can verify it.">${esc(req?.description || '')}</textarea>
        </div>
        <div class="form-row">
          <div class="form-field">
            <label for="reqCategory">Category</label>
            <select id="reqCategory">${categories}</select>
          </div>
          <div class="form-field">
            <label for="reqPriority">Priority</label>
            <select id="reqPriority">${priorities}</select>
          </div>
        </div>
        ${editing ? '' : `<div class="form-row">
          <div class="form-field">
            <label for="reqStatus">Truth state</label>
            <select id="reqStatus">
              <option value="Confirmed" selected>Confirmed — user stated it</option>
              <option value="Inferred">Inferred — deduction</option>
              <option value="Unknown">Unknown — gap</option>
            </select>
          </div>
          <div class="form-field">
            <label for="reqScope">Scope</label>
            <select id="reqScope">
              <option value="In Scope" selected>In scope</option>
              <option value="Out of Scope">Out of scope</option>
            </select>
          </div>
        </div>`}
        ${editing && req.status === 'Confirmed' ? '<div class="form-hint">If the edit contradicts the confirmed statement, the original is preserved and a contradiction opens. Nothing is silently overwritten.</div>' : ''}
      </div>
      <div class="modal-foot">
        <button class="btn btn-ghost" data-action="close-modal">Cancel</button>
        <button class="btn btn-primary" data-action="save-requirement" data-mode="${editing ? 'edit' : 'add'}" data-id="${esc(req?.id || '')}">${editing ? 'Save changes' : 'Add requirement'}</button>
      </div>`);
  }

  function openConfirm({ title, message, label = 'Confirm', danger = false, onConfirm }) {
    state.confirmAction = onConfirm;
    openModal(`
      ${modalHead(title, '')}
      <div class="modal-body"><p style="font-size:12px;line-height:1.55;color:var(--muted)">${esc(message)}</p></div>
      <div class="modal-foot">
        <button class="btn btn-ghost" data-action="close-modal">Cancel</button>
        <button class="btn ${danger ? 'btn-danger' : 'btn-primary'}" data-action="confirm-action">${esc(label)}</button>
      </div>`, { small: true });
  }

  function openAudit() {
    if (!state.data) return;
    const id = state.data.session.id;
    openModal(`
      ${modalHead('Audit trail', `${state.data.session.title} · every state change is recorded`)}
      <div class="modal-body" id="auditBody">
        <div class="skeleton sk-line w70"></div><div class="skeleton sk-line w90"></div><div class="skeleton sk-line w50"></div>
      </div>`, { small: false });
    api(`/sessions/${id}/audit`).then((response) => {
      const body = $('#auditBody');
      if (!body) return;
      const entries = response.audit || [];
      body.innerHTML = entries.length ? `<div class="audit-list">${entries.map((entry) => {
        const danger = /conflict|rejected|gated/i.test(entry.action);
        const success = /resolved|confirmed|created|ready/i.test(entry.action);
        return `<div class="audit-item ${danger ? 'danger' : success ? 'success' : ''}">
          <span class="audit-dot"></span>
          <div class="audit-copy">
            <div class="audit-action">${esc(entry.action.replace(/_/g, ' '))}</div>
            <div class="audit-detail">${esc(entry.detail || '')}</div>
            <div class="audit-time">${esc(entry.actor)} · ${esc(fmtTime(entry.created_at))}</div>
          </div>
        </div>`;
      }).join('')}</div>` : '<div class="scope-empty">No audit entries yet.</div>';
    }).catch((error) => {
      const body = $('#auditBody');
      if (body) body.innerHTML = `<div class="scope-empty">${esc(error.message)}</div>`;
    });
  }

  function openHelp() {
    const shortcuts = [
      ['⌘ / Ctrl + K', 'Focus requirement search'],
      ['⌘ / Ctrl + Enter', 'Compile & open the brief'],
      ['N', 'Start a new brief'],
      ['B', 'Open the compiled brief'],
      ['T', 'Toggle dark / light theme'],
      ['?', 'Show this shortcut list'],
      ['Esc', 'Close modal, brief or drawer'],
    ];
    openModal(`
      ${modalHead('Keyboard shortcuts', 'Move fast without leaving the keyboard.')}
      <div class="modal-body">
        <table style="width:100%;border-collapse:collapse;font-size:12px">
          ${shortcuts.map(([key, label]) => `<tr><td style="padding:7px 0;border-bottom:1px solid var(--line);width:45%"><kbd style="font-family:var(--mono);font-size:10.5px;border:1px solid var(--line-strong);background:var(--surface-2);padding:2px 6px;border-radius:5px">${esc(key)}</kbd></td><td style="padding:7px 0;border-bottom:1px solid var(--line);color:var(--muted)">${esc(label)}</td></tr>`).join('')}
        </table>
      </div>
      <div class="modal-foot"><button class="btn btn-primary" data-action="close-modal">Got it</button></div>`);
  }

  function openReadiness() {
    const view = state.data;
    if (!view) { showToast('Create a session first.', 'error'); return; }
    const r = view.readiness;
    const b = r.breakdown;
    openModal(`
      ${modalHead('Readiness breakdown', `${r.label} · weighted truth-state scoring`)}
      <div class="modal-body">
        <div class="readiness-hero tone-${r.tone}" style="margin-bottom:14px">
          <div class="readiness-ring">${readinessRing(r.score, 76, 32)}</div>
          <div class="readiness-copy">
            <div class="status-label tone-text-${r.tone}">${esc(r.label)}</div>
            <div class="status-note">Raw weighted coverage ${r.raw_score}%${r.penalty ? ` minus ${r.penalty}% blocker penalty` : ''}${r.gate_applied ? ` · capped at ${r.gate_cap}% by the conflict gate` : ''}.</div>
          </div>
        </div>
        <div class="breakdown-grid">
          <div class="breakdown-item"><span class="swatch swatch-confirmed"></span>Confirmed <b>${b.confirmed}</b></div>
          <div class="breakdown-item"><span class="swatch swatch-inferred"></span>Inferred <b>${b.inferred}</b></div>
          <div class="breakdown-item"><span class="swatch swatch-unknown"></span>Unknown <b>${b.unknown}</b></div>
          <div class="breakdown-item"><span class="swatch swatch-conflicting"></span>Conflicting <b>${b.conflicting}</b></div>
        </div>
        <div class="weight-line"><span>Weighted coverage</span><span>${r.earned_weight} / ${r.total_weight || 0} pts</span></div>
        <div class="weight-bar"><span style="width:${r.score}%;background:var(--brand-2)"></span></div>
        <div style="margin-top:14px">
          <div class="rail-eyebrow">Blocking issues</div>
          ${r.blockers.length ? `<div class="blocker-list">${r.blockers.map((item) => `<div class="blocker-item"><span class="blocker-dot"></span><span><b>${esc(item.type === 'conflict' ? 'Conflict' : 'Unknown blocker')}</b>${esc(item.code)} · ${esc(item.title)}</span></div>`).join('')}</div>` : '<div class="no-blockers">No blockers. Gate clear.</div>'}
        </div>
      </div>
      <div class="modal-foot"><button class="btn btn-primary" data-action="close-modal">Close</button></div>`);
  }

  // ------------------------------------------------------------------ trace popover
  function closePopover() {
    const node = $('#popoverRoot .trace-popover');
    if (node) node.remove();
  }

  function showTrace(reqId, anchor) {
    const req = state.data?.requirements.find((r) => r.id === reqId);
    if (!req) return;
    const trace = req.traceability || {};
    const linked = trace.clarifications || [];
    const rect = anchor.getBoundingClientRect();
    const width = Math.min(400, window.innerWidth - 24);
    const left = Math.max(12, Math.min(rect.left, window.innerWidth - width - 12));
    const top = Math.min(rect.bottom + 8, window.innerHeight - 320);
    const history = (req.history || []).slice(-10).reverse();
    const html = `
      <div class="tp-head">
        <div>
          <h4>${esc(req.code)} · ${esc(req.title)}</h4>
          <div class="tp-sub">Traceability ledger · ${esc(req.source_type)}</div>
        </div>
        <button class="icon-btn" data-action="close-popover" aria-label="Close">×</button>
      </div>
      <div class="trace-section">
        <div class="trace-label">Verbatim source</div>
        <div class="trace-quote">${esc(trace.source_ref || req.source_ref)}</div>
      </div>
      ${(state.data?.initial_request || '').trim() ? `<div class="trace-section">
        <div class="trace-label">Initial request</div>
        <div class="trace-quote">${esc(state.data.initial_request)}</div>
      </div>` : ''}
      ${linked.length ? `<div class="trace-section">
        <div class="trace-label">Clarification answers</div>
        ${linked.map((c) => `<div class="trace-qa" style="margin-bottom:7px">
          <div class="q">${esc(c.question)}</div>
          <div class="a">“${esc(c.answer)}” <span style="color:var(--muted);font-weight:500">· ${esc(fmtTime(c.created_at))}</span></div>
        </div>`).join('')}
      </div>` : ''}
      ${trace.contradiction ? `<div class="trace-section">
        <div class="trace-label">Contradiction ${esc(trace.contradiction.code || '')} · ${esc(trace.contradiction.status)}</div>
        <div class="trace-quote" style="border-left-color:var(--crimson)">${esc(trace.contradiction.statement_b)}</div>
      </div>` : ''}
      <div class="trace-section">
        <div class="trace-label">Edit history (${(req.history || []).length})</div>
        ${history.length ? `<ul class="trace-history">${history.map((h) => `
          <li><b>${esc(h.field)}</b>: ${esc((h.old_value || '—').slice(0, 70))} → ${esc((h.new_value || '—').slice(0, 70))}
          <br><span style="color:var(--muted-2)">${esc(h.actor)} · ${esc(fmtTime(h.created_at))}</span></li>`).join('')}</ul>`
        : '<div class="scope-empty">Created at intake; no edits since.</div>'}
      </div>`;
    $('#popoverRoot').innerHTML = `<div class="trace-popover" style="left:${left}px;top:${top}px">${html}</div>`;
  }

  // ------------------------------------------------------------------ brief
  async function openBrief() {
    if (!state.data) { showToast('Create a brief first.', 'error'); return; }
    state.brief = null;
    state.briefTab = 'document';
    const id = state.data.session.id;
    $('#modalRoot').innerHTML = '';
    document.body.classList.add('no-scroll');
    $('#popoverRoot').innerHTML = `<div class="brief-overlay">
      <div class="brief-toolbar">
        <div class="brief-toolbar-title">
          <span class="eyebrow">Verified engineering brief</span>
          <strong>${esc(state.data.session.title)}</strong>
        </div>
        <div class="brief-score"><span class="dot"></span>Compiling…</div>
        <div class="brief-actions">
          <button class="btn btn-ghost" data-action="close-brief">Close</button>
        </div>
      </div>
      <div class="brief-body"><div class="brief-loading">
        <div class="sk-card"><div class="skeleton sk-line w40"></div><div class="skeleton sk-line w90"></div><div class="skeleton sk-line w80"></div><div class="skeleton sk-line w90"></div><div class="skeleton sk-line w60"></div></div>
      </div></div>
    </div>`;
    try {
      const brief = await api(`/sessions/${id}/brief`);
      if (!document.querySelector('.brief-overlay')) return;
      state.brief = brief;
      renderBrief();
    } catch (error) {
      closeBrief();
      showError(error.message);
      showToast(error.message, 'error');
    }
  }

  function closeBrief() {
    state.brief = null;
    state.briefTab = 'document';
    $('#popoverRoot').innerHTML = '';
    document.body.classList.remove('no-scroll');
  }

  function briefScoreClass(brief) {
    if (brief.readiness.gate_applied) return 'gated';
    if (brief.readiness.score >= 90) return 'ready';
    return '';
  }

  function renderBrief() {
    const brief = state.brief;
    if (!brief) return;
    const readiness = brief.readiness;
    const session = state.data.session;
    const generated = brief.spec.generated_at ? fmtTime(brief.spec.generated_at) : fmtTime(new Date().toISOString());
    const scoreClass = briefScoreClass(brief);
    const gateClass = readiness.gate_applied ? '' : readiness.score >= 90 ? 'good' : 'caution';
    const gateText = readiness.gate_applied
      ? `Readiness gate active — ${readiness.breakdown.conflicts} contradiction(s) unresolved. Score capped at ${readiness.gate_cap}%. Engineering should not start until this is resolved.`
      : readiness.score >= 90
        ? 'Verified and development-ready. The readiness gate is clear and all critical blockers are resolved.'
        : `Draft at ${readiness.score}%. ${readiness.breakdown.unknown_blockers} critical blocker(s) and ${readiness.breakdown.inferred} unconfirmed assumption(s) remain.`;
    $('#popoverRoot').innerHTML = `
      <div class="brief-overlay">
        <div class="brief-toolbar">
          <div class="brief-toolbar-title">
            <span class="eyebrow">Verified engineering brief · Team BATMAN</span>
            <strong>${esc(session.title)}</strong>
          </div>
          <div class="brief-score ${scoreClass}"><span class="dot"></span>${readiness.score}% · ${esc(readiness.label)}</div>
          <div class="brief-tabs" role="tablist">
            <button class="brief-tab ${state.briefTab === 'document' ? 'active' : ''}" data-action="brief-tab" data-tab="document">Document</button>
            <button class="brief-tab ${state.briefTab === 'json' ? 'active' : ''}" data-action="brief-tab" data-tab="json">JSON spec</button>
          </div>
          <div class="brief-actions">
            <button class="btn btn-ghost" data-action="copy-md">${icon('copy', 13)} Copy Markdown</button>
            <button class="btn btn-secondary" data-action="download-md">${icon('download', 13)} .md</button>
            <button class="btn btn-secondary" data-action="download-json">${icon('download', 13)} .json</button>
            <button class="btn btn-primary" data-action="open-build">${icon('spark', 13)} Build app</button>
            <button class="btn btn-secondary" data-action="print-brief">${icon('print', 13)} Print / PDF</button>
            <button class="icon-btn" data-action="close-brief" aria-label="Close brief" style="margin-left:2px">×</button>
          </div>
        </div>
        <div class="brief-gate ${gateClass}">${icon(readiness.gate_applied || readiness.score < 90 ? 'warning' : 'check', 14)} ${esc(gateText)}</div>
        <div class="brief-body">
          ${state.briefTab === 'document' ? `
            <div class="brief-paper">
              <div class="print-only print-header"><span>BriefForge · Team BATMAN</span><span>${esc(session.title)}</span></div>
              <article class="markdown-body">${renderMarkdown(brief.markdown)}</article>
              <div class="print-only print-footer">Verified Engineering Brief · ${readiness.score}% readiness · generated ${esc(generated)} · Session ${esc(session.id)}</div>
            </div>`
          : `<pre class="brief-json">${esc(JSON.stringify(brief.spec, null, 2))}</pre>`}
        </div>
      </div>`;
  }

  function inlineMd(text) {
    let html = esc(text);
    html = html.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    html = html.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
    html = html.replace(/`([^`]+)`/g, '<code>$1</code>');
    return html;
  }

  function renderMarkdown(markdown) {
    const blocks = String(markdown).replace(/\r/g, '').split(/\n{2,}/);
    const out = [];
    for (const rawBlock of blocks) {
      const block = rawBlock.replace(/\s+$/, '');
      if (!block.trim()) continue;
      const lines = block.split('\n');
      const first = lines[0].trim();

      if (/^#{1,4}\s/.test(first) && lines.length === 1) {
        const level = first.match(/^#+/)[0].length;
        out.push(`<h${level}>${inlineMd(first.replace(/^#+\s*/, ''))}</h${level}>`);
        continue;
      }
      if (/^-{3,}$/.test(first)) { out.push('<hr>'); continue; }
      if (lines.every((line) => line.trim().startsWith('|'))) {
        const rows = lines.filter((line) => !/^\|\s*:?-{2,}/.test(line.trim()));
        const cells = (line) => line.trim().replace(/^\|/, '').replace(/\|$/, '').split(/(?<!\\)\|/).map((cell) => cell.trim().replace(/\\\|/g, '|'));
        if (!rows.length) continue;
        const head = cells(rows[0]).map((cell) => `<th>${inlineMd(cell)}</th>`).join('');
        let table = `<table><thead><tr>${head}</tr></thead>`;
        if (rows.length > 1) {
          table += '<tbody>' + rows.slice(1).map((line) =>
            `<tr>${cells(line).map((cell) => `<td>${inlineMd(cell)}</td>`).join('')}</tr>`
          ).join('') + '</tbody>';
        }
        table += '</table>';
        out.push(table);
        continue;
      }
      if (lines.every((line) => /^>\s?/.test(line.trim()))) {
        out.push(`<blockquote>${lines.map((line) => inlineMd(line.trim().replace(/^>\s?/, ''))).join('<br>')}</blockquote>`);
        continue;
      }
      if (/^(\s*)(-|\d+\.)\s+/.test(lines[0])) {
        const ordered = /^\s*\d+\./.test(lines[0]);
        const items = [];
        for (const line of lines) {
          const match = line.match(/^\s*(-|\d+\.)\s+(.*)$/);
          if (match) items.push({ text: match[2], task: /^\[[ xX]\]\s+/.test(match[2]) });
          else if (items.length) items[items.length - 1].text += ' — ' + line.trim();
        }
        out.push(`<${ordered ? 'ol' : 'ul'}>${items.map((item) => {
          if (item.task) return `<li class="task"><span class="box"></span><span>${inlineMd(item.text.replace(/^\[[ xX]\]\s+/, ''))}</span></li>`;
          return `<li>${inlineMd(item.text)}</li>`;
        }).join('')}</${ordered ? 'ol' : 'ul'}>`);
        continue;
      }
      out.push(`<p>${lines.map((line, index) => {
        const hardBreak = /  $/.test(line);
        const content = inlineMd(line.replace(/\s+$/, ''));
        return content + (hardBreak && index < lines.length - 1 ? '<br>' : ' ');
      }).join('').trim()}</p>`);
    }
    return out.join('\n');
  }

  function briefFilename(ext) {
    const title = (state.data?.session?.title || 'brief').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 50) || 'brief';
    return `briefforge-${title}.${ext}`;
  }

  function downloadBlob(content, mime, filename) {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1200);
  }

  async function copyMarkdown() {
    if (!state.brief) return;
    try {
      await navigator.clipboard.writeText(state.brief.markdown);
      showToast('Clean Markdown copied to clipboard.', 'success');
    } catch {
      const area = document.createElement('textarea');
      area.value = state.brief.markdown;
      area.style.position = 'fixed';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.select();
      try {
        document.execCommand('copy');
        showToast('Clean Markdown copied to clipboard.', 'success');
      } catch {
        showToast('Copy blocked by the browser. Use Download .md instead.', 'error');
      }
      area.remove();
    }
  }

  function downloadMarkdown() {
    if (!state.brief) return;
    downloadBlob(state.brief.markdown, 'text/markdown;charset=utf-8', briefFilename('md'));
    showToast('Markdown file downloaded.', 'success');
  }

  function downloadJson() {
    if (!state.brief) return;
    downloadBlob(JSON.stringify(state.brief.spec, null, 2), 'application/json', briefFilename('json'));
    showToast('Structured JSON spec downloaded.', 'success');
  }

  function printBrief() {
    if (!state.brief) return;
    if (state.briefTab !== 'document') {
      state.briefTab = 'document';
      renderBrief();
    }
    setTimeout(() => window.print(), 120);
  }

  // ------------------------------------------------------------------ build
  function confirmedCount() {
    return (state.data?.requirements || [])
      .filter((req) => req.status === 'Confirmed' && req.scope !== 'Out of Scope').length;
  }

  function openBuildPanel() {
    if (!state.data) { showToast('Create a brief first.', 'error'); return; }
    const engine = state.health?.engine || {};
    const live = Boolean(engine.connected);
    const confirmed = confirmedCount();
    const readiness = state.data.readiness;
    state.build = null;
    $('#modalRoot').innerHTML = `
      <div class="modal-overlay" role="presentation">
        <div class="modal-panel medium" role="dialog" aria-modal="true" aria-labelledby="buildTitle">
          <div class="modal-head">
            <div>
              <h2 id="buildTitle">Build the app</h2>
              <p>Turn the verified brief into a runnable web app you can download and open.</p>
            </div>
            <button class="icon-btn ghost modal-close" data-action="close-modal" aria-label="Close">×</button>
          </div>
          <div class="modal-body" id="buildBody">
            <div class="build-facts">
              <div><span>${confirmed}</span><small>Confirmed requirements</small></div>
              <div><span>${readiness.score}%</span><small>Readiness</small></div>
              <div><span>${live ? 'Live' : 'Local'}</span><small>${live ? esc(engine.provider_label || 'Model') : 'No API key'}</small></div>
            </div>
            <p class="build-note">${readiness.score >= 90 && !readiness.gate_applied
              ? 'The brief passed the readiness gate. The build implements every confirmed requirement.'
              : 'This brief is not fully ready. The build implements confirmed requirements only and lists the open questions in the README.'}</p>
            <p class="build-note">${live
              ? `Live build uses <b>${esc(engine.provider_label)}</b> · <code>${esc((engine.model || '').split('/').pop())}</code> and usually finishes under 2 minutes.`
              : 'No live key is set. The local builder writes a working prototype with no API call.'}</p>
          </div>
          <div class="modal-foot">
            <button class="btn btn-ghost" data-action="close-modal">Cancel</button>
            <button class="btn btn-secondary" data-action="run-build" data-engine="local">Build locally</button>
            <button class="btn btn-primary" data-action="run-build" data-engine="live" ${live && confirmed ? '' : 'disabled'}>${icon('spark', 13)} Build with ${live ? esc(engine.provider_label || 'model') : 'model'}</button>
          </div>
        </div>
      </div>`;
  }

  function buildProgress(engine) {
    const live = engine === 'live';
    const body = $('#buildBody');
    if (!body) return;
    body.innerHTML = `
      <div class="build-running">
        <div class="build-spinner" aria-hidden="true"></div>
        <div>
          <strong>${live ? 'Writing the app from your brief…' : 'Building the prototype…'}</strong>
          <p class="build-note">${live ? 'The model is generating files. Keep this window open.' : 'Generating files from the confirmed brief.'}</p>
          <p class="build-elapsed" id="buildElapsed">0 s</p>
        </div>
      </div>
      <ul class="build-steps" id="buildSteps">
        <li class="done">Read the verified brief</li>
        <li class="active">${live ? 'Generate the app files with the model' : 'Generate the app files with the local builder'}</li>
        <li>Validate, package and zip</li>
      </ul>`;
    const started = Date.now();
    clearInterval(state.buildTimer);
    state.buildTimer = setInterval(() => {
      const el = $('#buildElapsed');
      if (!el) { clearInterval(state.buildTimer); return; }
      el.textContent = `${Math.round((Date.now() - started) / 1000)} s`;
    }, 500);
  }

  function renderBuildResult(build) {
    state.build = build;
    const body = $('#buildBody');
    const foot = $('.modal-foot');
    if (!body || !foot) return;
    const live = build.engine === 'live';
    const totalKb = Math.max(1, Math.round(build.files.reduce((sum, file) => sum + file.bytes, 0) / 1024));
    body.innerHTML = `
      <div class="build-result-head">
        <div>
          <span class="engine-tag ${live ? 'live' : ''}">${live ? 'Model build' : 'Local build'}</span>
          <strong>${esc(build.app_name)}</strong>
          <p class="build-note">${esc(build.summary || 'Runnable app generated from the brief.')}</p>
        </div>
      </div>
      <div class="build-meta">
        <span>${build.files.length} files</span><span>${totalKb} KB</span>
        <span>${live ? esc((build.provider || 'model') + ' · ' + (build.model || '').split('/').pop()) : 'No API call'}</span>
      </div>
      <div class="build-files">${build.files.map((file) => `
        <div class="build-file"><code>${esc(file.path)}</code><span>${Math.max(1, Math.round(file.bytes / 1024))} KB</span></div>`).join('')}</div>
      ${build.run_steps?.length ? `<div class="build-run"><b>Run it</b><ol>${build.run_steps.map((step) => `<li>${esc(step)}</li>`).join('')}</ol></div>` : ''}`;
    foot.innerHTML = `
      <button class="btn btn-ghost" data-action="close-build">Close</button>
      <button class="btn btn-secondary" data-action="open-build">Build again</button>
      <a class="btn btn-primary" href="${esc(build.download)}" download>${icon('download', 13)} Download .zip</a>`;
  }

  async function runBuild(engine, trigger) {
    if (!state.data) return;
    buildProgress(engine);
    $$('.modal-foot .btn').forEach((button) => { button.disabled = true; });
    try {
      const response = await api(`/sessions/${state.data.session.id}/build`, { method: 'POST', body: { engine } });
      renderBuildResult(response.build);
      showToast(response.build.engine === 'live'
        ? 'App generated by the model. Download the zip and open index.html.'
        : 'Local prototype generated. Download the zip and open index.html.', 'success');
    } catch (error) {
      if (engine === 'live' && error.status !== 409) {
        showToast(`${error.message} Retry with Build locally.`, 'error');
      } else {
        showToast(error.message, 'error');
      }
      openBuildPanel();
    } finally {
      clearInterval(state.buildTimer);
      state.buildTimer = null;
      if (trigger) trigger.classList.remove('is-busy');
    }
  }

  // ------------------------------------------------------------------ studio
  const STUDIO_EXAMPLES = {
    app: [
      'A habit tracker with daily check-offs, streaks, a 7-day chart and dark mode.',
      'A small CRM for freelancers: contacts, notes, deal stages and search.',
      'A recipe box where I add recipes with ingredients, steps and a shopping list.',
    ],
    game: [
      'A space shooter where I dodge asteroids and shoot them, with score and lives.',
      'A memory match game with cards, a timer, moves and a best score.',
      'A snake game with keyboard and touch control, speed levels and a saved best score.',
    ],
  };

  function studioExamples(kind) {
    return (STUDIO_EXAMPLES[kind] || []).map((prompt) => `
      <button class="studio-chip" type="button" data-action="studio-example" data-prompt="${esc(prompt)}">${esc(prompt)}</button>`).join('');
  }

  function openStudio() {
    const engine = state.health?.engine || {};
    const live = Boolean(engine.connected);
    const kind = state.studioKind || 'app';
    state.studio = null;
    openModal(`
      <div class="modal-head">
        <div>
          <h2>Build studio</h2>
          <p>Describe an app or a game. Three agents plan it, write it and check it.</p>
        </div>
        <button class="icon-btn ghost modal-close" data-action="close-modal" aria-label="Close">×</button>
      </div>
      <div class="modal-body">
        <div class="studio-kinds" role="tablist" aria-label="Build type">
          <button class="studio-kind ${kind === 'app' ? 'active' : ''}" type="button" role="tab" aria-selected="${kind === 'app'}" data-action="studio-kind" data-kind="app">App</button>
          <button class="studio-kind ${kind === 'game' ? 'active' : ''}" type="button" role="tab" aria-selected="${kind === 'game'}" data-action="studio-kind" data-kind="game">Game</button>
        </div>
        <div class="intake-label"><span>Your prompt</span><span class="char-count" id="studioCount">0 / 4000</span></div>
        <textarea class="intake-area" id="studioPrompt" maxlength="4000" placeholder="${kind === 'game' ? 'Example: a snake game with keyboard and touch controls, speed levels and a saved best score.' : 'Example: a habit tracker with daily check-offs, streaks and a 7-day chart.'}"></textarea>
        <div class="studio-examples" id="studioExamples">${studioExamples(kind)}</div>
        <div class="studio-agents" aria-label="Agents">
          <div><span class="studio-agent-num">1</span><div><b>Architect</b><small>Plans the screens, data and rules</small></div></div>
          <div><span class="studio-agent-num">2</span><div><b>Engineer</b><small>Writes every file in full</small></div></div>
          <div><span class="studio-agent-num">3</span><div><b>Reviewer</b><small>Finds defects and returns fixes</small></div></div>
        </div>
        <p class="build-note">${live
          ? `Runs on <b>${esc(engine.provider_label || 'the model')}</b> <code>${esc((engine.model || '').split('/').pop())}</code>. A full multi-agent build usually takes 1 to 3 minutes.`
          : 'No model key is set, so the local builder writes a working app or game. Add NVIDIA_API_KEY to .env for model-written builds.'}</p>
      </div>
      <div class="modal-foot">
        <span class="left-note">${live ? 'Live model · NVIDIA first' : 'Local builder'}</span>
        <button class="btn btn-ghost" data-action="close-modal">Cancel</button>
        <button class="btn btn-secondary" data-action="studio-run" data-engine="local">Build locally</button>
        <button class="btn btn-primary" data-action="studio-run" data-engine="live" ${live ? '' : 'disabled'}>${icon('spark', 13)} Build with ${live ? esc(engine.provider_label || 'model') : 'NVIDIA'}</button>
      </div>`, { wide: true });
    setTimeout(() => $('#studioPrompt')?.focus(), 60);
  }

  function setStudioKind(kind) {
    state.studioKind = kind;
    $$('.studio-kind').forEach((button) => {
      const active = button.dataset.kind === kind;
      button.classList.toggle('active', active);
      button.setAttribute('aria-selected', String(active));
    });
    const examples = $('#studioExamples');
    if (examples) examples.innerHTML = studioExamples(kind);
    const area = $('#studioPrompt');
    if (area) area.placeholder = kind === 'game'
      ? 'Example: a snake game with keyboard and touch controls, speed levels and a saved best score.'
      : 'Example: a habit tracker with daily check-offs, streaks and a 7-day chart.';
  }

  function studioRunning(kind) {
    const body = $('#modalRoot .modal-body');
    if (!body) return;
    body.id = 'studioBody';
    body.innerHTML = `
      <div class="build-running">
        <div class="build-spinner" aria-hidden="true"></div>
        <div>
          <strong>Agents are building your ${kind === 'game' ? 'game' : 'app'}…</strong>
          <p class="build-note">Keep this panel open. You can read each agent's result below.</p>
          <p class="build-elapsed" id="studioElapsed">0 s</p>
        </div>
      </div>
      <ol class="agent-list" id="studioStages"></ol>`;
  }

  function stageMark(stageState) {
    if (stageState === 'done') return '<span class="agent-dot done" aria-hidden="true">✓</span>';
    if (stageState === 'failed') return '<span class="agent-dot failed" aria-hidden="true">!</span>';
    if (stageState === 'running') return '<span class="agent-dot running" aria-hidden="true"></span>';
    return '<span class="agent-dot" aria-hidden="true"></span>';
  }

  function renderStudioStages(job) {
    const list = $('#studioStages');
    const elapsed = $('#studioElapsed');
    if (elapsed) elapsed.textContent = `${Math.round(job.elapsed || 0)} s`;
    if (!list) return;
    list.innerHTML = job.stages.map((stage) => `
      <li class="agent-row ${esc(stage.state)}">
        ${stageMark(stage.state)}
        <div><b>${esc(stage.label)}</b>${stage.detail ? `<small>${esc(stage.detail)}</small>` : ''}</div>
      </li>`).join('');
  }

  function renderStudioResult(job) {
    const build = job.build;
    const body = $('#studioBody');
    const foot = $('.modal-foot');
    if (!build || !body || !foot) return;
    const live = build.engine === 'live';
    const totalKb = Math.max(1, Math.round(build.files.reduce((sum, file) => sum + file.bytes, 0) / 1024));
    const issues = job.issues || [];
    body.innerHTML = `
      <div class="build-result-head">
        <span class="engine-tag ${live ? 'live' : ''}">${live ? 'Multi-agent build' : 'Local build'}</span>
        <strong>${esc(build.app_name)}</strong>
        <p class="build-note">${esc(build.summary || 'Runnable build from your prompt.')}</p>
      </div>
      <div class="build-meta">
        <span>${build.files.length} files</span><span>${totalKb} KB</span>
        <span>${live ? esc((build.provider || 'model') + ' · ' + (build.model || '').split('/').pop()) : 'No API call'}</span>
        ${build.reviewed ? '<span>Reviewed and fixed</span>' : ''}
      </div>
      ${job.note ? `<p class="build-note">${esc(job.note)}</p>` : ''}
      <div class="studio-preview"><iframe src="${esc(build.preview)}" title="Preview of ${esc(build.app_name)}" loading="lazy"></iframe></div>
      <div class="studio-preview-actions">
        <a class="btn btn-small btn-secondary" href="${esc(build.preview)}" target="_blank" rel="noopener">Open full screen</a>
        <span class="build-note">If the preview is blank, download the zip and open index.html.</span>
      </div>
      ${issues.length ? `<div class="studio-issues"><b>Reviewer notes</b><ul>${issues.map((issue) => `<li class="${esc(issue.severity)}">${esc(issue.file ? issue.file + ': ' : '')}${esc(issue.problem)}</li>`).join('')}</ul></div>` : ''}
      <div class="build-files" style="margin-top:11px">${build.files.map((file) => `
        <div class="build-file"><code>${esc(file.path)}</code><span>${Math.max(1, Math.round(file.bytes / 1024))} KB</span></div>`).join('')}</div>
      ${build.run_steps?.length ? `<div class="build-run"><b>Run it</b><ol>${build.run_steps.map((step) => `<li>${esc(step)}</li>`).join('')}</ol></div>` : ''}`;
    foot.innerHTML = `
      <button class="btn btn-ghost" data-action="close-modal">Close</button>
      <button class="btn btn-secondary" data-action="studio-again">${icon('refresh', 13)} Build another</button>
      <a class="btn btn-primary" href="${esc(build.download)}" download>${icon('download', 13)} Download .zip</a>`;
  }

  async function startStudio(engine, trigger) {
    const prompt = ($('#studioPrompt')?.value || '').trim();
    if (prompt.length < 10) { showToast('Describe the app or game in at least 10 characters.', 'error'); return; }
    const kind = state.studioKind || 'app';
    state.studio = { jobId: null, engine };
    studioRunning(kind);
    $$('.modal-foot .btn').forEach((button) => { button.disabled = true; });
    const started = Date.now();
    clearInterval(state.studioTimer);
    state.studioTimer = setInterval(() => {
      const el = $('#studioElapsed');
      if (!el) { clearInterval(state.studioTimer); return; }
      el.textContent = `${Math.round((Date.now() - started) / 1000)} s`;
    }, 500);
    try {
      const response = await api('/studio/build', { method: 'POST', body: { prompt, kind, engine } });
      const jobId = response.job.id;
      if (state.studio) state.studio.jobId = jobId;
      renderStudioStages(response.job);
      await pollStudio(jobId);
    } catch (error) {
      showToast(error.message, 'error');
      openStudio();
    } finally {
      clearInterval(state.studioTimer);
      state.studioTimer = null;
      if (trigger) trigger.classList.remove('is-busy');
    }
  }

  async function pollStudio(jobId) {
    while (state.studio && state.studio.jobId === jobId) {
      await new Promise((resolve) => setTimeout(resolve, 1400));
      if (!state.studio || state.studio.jobId !== jobId) return;
      const response = await api(`/studio/jobs/${jobId}`);
      const job = response.job;
      renderStudioStages(job);
      if (job.status === 'done') {
        renderStudioResult(job);
        showToast(job.build?.engine === 'live'
          ? 'Build finished. Check the preview, then download the zip.'
          : 'Local build finished. Check the preview, then download the zip.', 'success');
        return;
      }
      if (job.status === 'error') throw new Error(job.error || 'The build failed.');
    }
  }

  // ------------------------------------------------------------------ chat
  const CHAT_HELLO = 'Tell me what you want to make. One sentence is enough.\n' +
    'Example: a habit tracker with streaks and a 7-day chart.\n' +
    'Or: a snake game with touch controls and a saved best score.';

  const CHAT_SUGGESTIONS = [
    'Build a habit tracker with streaks and a 7-day chart.',
    'Build a snake game with touch controls and a best score.',
    'A small CRM with contacts, notes and deal stages.',
    'A memory match game with a timer and moves.',
  ];

  function chatState() {
    if (!state.chat) {
      state.chat = { messages: [{ role: 'assistant', text: CHAT_HELLO }], busy: false };
      state.chatKind = state.studioKind || 'app';
    }
    return state.chat;
  }

  function openChat() {
    const chat = chatState();
    const engine = state.health?.engine || {};
    const live = Boolean(engine.connected);
    const kind = state.chatKind || 'app';
    openModal(`
      <div class="modal-head chat-head">
        <div class="chat-title">
          <span class="chat-avatar" aria-hidden="true">F</span>
          <div>
            <h2>Forge chat</h2>
            <p>${live
              ? `Talks with ${esc(engine.provider_label || 'the model')} and builds the app or game you describe.`
              : 'No model key is set. The local builder still writes a working app or game.'}</p>
          </div>
        </div>
        <button class="icon-btn ghost modal-close" data-action="close-modal" aria-label="Close">×</button>
      </div>
      <div class="chat-log" id="chatLog" aria-live="polite"></div>
      <div class="chat-suggest" id="chatSuggest">${CHAT_SUGGESTIONS.map((item) =>
        `<button class="studio-chip" type="button" data-action="chat-suggest" data-prompt="${esc(item)}">${esc(item)}</button>`).join('')}</div>
      <div class="chat-composer">
        <div class="chat-kinds" role="tablist" aria-label="Build type">
          <button class="studio-kind ${kind === 'app' ? 'active' : ''}" type="button" role="tab" aria-selected="${kind === 'app'}" data-action="chat-kind" data-kind="app">App</button>
          <button class="studio-kind ${kind === 'game' ? 'active' : ''}" type="button" role="tab" aria-selected="${kind === 'game'}" data-action="chat-kind" data-kind="game">Game</button>
        </div>
        <div class="chat-input-row">
          <textarea id="chatInput" class="chat-input" rows="1" maxlength="2000" placeholder="Describe the app or game you want…" aria-label="Chat message"></textarea>
          <button class="btn btn-primary chat-send" id="chatSend" data-action="chat-send">${icon('arrow', 14)} Send</button>
        </div>
        <p class="chat-hint">Enter sends · Shift + Enter adds a line · a build takes 1 to 3 minutes</p>
      </div>`, { wide: true });
    renderChat();
    resumeChatBuilds();
    const input = $('#chatInput');
    if (input) {
      const grow = () => { input.style.height = 'auto'; input.style.height = `${Math.min(140, input.scrollHeight)}px`; };
      input.addEventListener('input', grow);
      input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); sendChat(); }
      });
      setTimeout(() => input.focus(), 60);
    }
  }

  function setChatKind(kind) {
    state.chatKind = kind;
    state.studioKind = kind;
    $$('.chat-kinds .studio-kind').forEach((button) => {
      const active = button.dataset.kind === kind;
      button.classList.toggle('active', active);
      button.setAttribute('aria-selected', String(active));
    });
    const input = $('#chatInput');
    if (input) input.focus();
  }

  function renderChat() {
    const log = $('#chatLog');
    if (!log || !state.chat) return;
    log.innerHTML = state.chat.messages.map((msg) => {
      if (msg.role === 'user') {
        return `<div class="chat-row user"><div class="chat-bubble user">${esc(msg.text)}</div></div>`;
      }
      const bubble = msg.pending
        ? '<span class="chat-typing" aria-label="Thinking"><i></i><i></i><i></i></span>'
        : esc(msg.text);
      return `<div class="chat-row assistant">
        <span class="chat-avatar" aria-hidden="true">F</span>
        <div class="chat-side">
          <div class="chat-bubble assistant">${bubble}</div>
          ${msg.job ? chatBuildCard(msg) : ''}
        </div>
      </div>`;
    }).join('');
    log.scrollTop = log.scrollHeight;
  }

  function chatBuildCard(msg) {
    const job = msg.job;
    const build = job.build;
    const done = job.status === 'done' && Boolean(build);
    const failed = job.status === 'error';
    const liveBuild = build && build.engine === 'live';
    const title = done ? build.app_name : failed ? 'Build stopped' : 'Building your ' + (msg.kind === 'game' ? 'game' : 'app') + '…';
    if (!done && !failed) {
      return `<div class="chat-build">
        <div class="chat-build-head">
          <span class="engine-tag">${msg.kind === 'game' ? 'Game' : 'App'}</span>
          <b>${esc(title)}</b>
          <span class="chat-build-time">${Math.round(job.elapsed || 0)} s</span>
        </div>
        <ol class="agent-list">${(job.stages || []).map((stage) => `
          <li class="agent-row ${esc(stage.state)}">${stageMark(stage.state)}
            <div><b>${esc(stage.label)}</b>${stage.detail ? `<small>${esc(stage.detail)}</small>` : ''}</div></li>`).join('')}</ol>
      </div>`;
    }
    if (failed) {
      return `<div class="chat-build">
        <div class="chat-build-head"><span class="engine-tag">Build</span><b>${esc(title)}</b></div>
        <p class="build-note">${esc(job.error || 'The build failed. Try again with a shorter request.')}</p>
      </div>`;
    }
    const totalKb = Math.max(1, Math.round(build.files.reduce((sum, file) => sum + file.bytes, 0) / 1024));
    return `<div class="chat-build done">
      <div class="chat-build-head">
        <span class="engine-tag ${liveBuild ? 'live' : ''}">${liveBuild ? 'Model build' : 'Local build'}</span>
        <b>${esc(build.app_name)}</b>
      </div>
      <p class="build-note">${esc(build.summary || '')}</p>
      <div class="chat-preview"><iframe src="${esc(build.preview)}" title="Preview of ${esc(build.app_name)}" loading="lazy"></iframe></div>
      <div class="chat-build-actions">
        <span class="build-meta"><span>${build.files.length} files</span><span>${totalKb} KB</span><span>${esc(liveBuild ? (build.model || '').split('/').pop() : 'No API call')}</span></span>
        <a class="btn btn-small btn-secondary" href="${esc(build.preview)}" target="_blank" rel="noopener">Open</a>
        <a class="btn btn-small btn-primary" href="${esc(build.download)}" download>${icon('download', 12)} Zip</a>
      </div>
    </div>`;
  }

  async function sendChat() {
    const chat = chatState();
    if (chat.busy) return;
    const input = $('#chatInput');
    const text = (input?.value || '').trim();
    if (text.length < 2) { showToast('Write a message first.', 'error'); return; }
    if (input) { input.value = ''; input.style.height = 'auto'; }
    chat.messages.push({ role: 'user', text });
    const reply = { role: 'assistant', text: '', pending: true };
    chat.messages.push(reply);
    chat.busy = true;
    renderChat();
    try {
      const history = chat.messages
        .filter((msg) => !msg.pending && !msg.job && msg.text)
        .slice(-12)
        .map((msg) => ({ role: msg.role, content: msg.text }));
      const response = await api('/studio/chat', { method: 'POST', body: { messages: history, kind: state.chatKind } });
      reply.pending = false;
      reply.text = response.reply || 'I did not get a clear answer.';
      renderChat();
      if (response.build) {
        chat.busy = false;
        startChatBuild(reply, response.build.prompt, response.build.kind);
      }
    } catch (error) {
      reply.pending = false;
      reply.text = `I could not send that. ${error.message}`;
    } finally {
      chat.busy = false;
      renderChat();
      const box = $('#chatInput');
      if (box) box.focus();
    }
  }

  async function startChatBuild(msg, prompt, kind) {
    const live = Boolean(state.health?.engine?.connected);
    msg.kind = kind;
    msg.job = {
      status: 'running', elapsed: 0, build: null,
      stages: [
        { key: 'architect', label: 'Architect · plan the product', state: 'pending', detail: '' },
        { key: 'engineer', label: 'Engineer · write every file', state: 'pending', detail: '' },
        { key: 'reviewer', label: 'Reviewer · find and fix defects', state: 'pending', detail: '' },
      ],
    };
    renderChat();
    try {
      const response = await api('/studio/build', { method: 'POST', body: { prompt, kind, engine: live ? 'live' : 'local' } });
      msg.job = response.job;
      renderChat();
      await pollChatBuild(msg, response.job.id);
    } catch (error) {
      msg.job = { ...msg.job, status: 'error', error: error.message };
      renderChat();
    }
  }

  async function pollChatBuild(msg, jobId) {
    msg.jobId = jobId;
    msg.polling = true;
    try {
      while (msg.job && msg.job.status === 'running') {
        await new Promise((resolve) => setTimeout(resolve, 1500));
        if (!state.chat || !state.chat.messages.includes(msg)) return;
        const response = await api(`/studio/jobs/${jobId}`);
        msg.job = response.job;
        renderChat();
      }
      if (msg.job?.status === 'done' && $('#chatLog')) {
        showToast(msg.job.build?.engine === 'live'
          ? 'Build finished. Check the preview, then download the zip.'
          : 'Local build finished. Check the preview, then download the zip.', 'success');
      }
    } catch (error) {
      msg.job = { ...(msg.job || {}), status: 'error', error: error.message };
      renderChat();
    } finally {
      msg.polling = false;
    }
  }

  function resumeChatBuilds() {
    if (!state.chat) return;
    state.chat.messages.forEach((msg) => {
      if (msg.job && msg.job.status === 'running' && msg.job.id && !msg.polling) {
        pollChatBuild(msg, msg.job.id);
      }
    });
  }

  function openIntake() {
    if (!state.data) { openNewSession(); return; }
    openModal(`
      ${modalHead('Add project detail', 'New information is extracted and appended without losing existing state.')}
      <div class="modal-body">
        <div class="intake-label"><span>Additional request detail</span><span class="char-count" id="charCount">0 / 6000</span></div>
        <textarea class="intake-area" id="intakeText" maxlength="6000" placeholder="Paste the client follow-up, new constraints, or a clarification email…"></textarea>
        <div class="form-hint">Only genuinely new requirements are added. Existing confirmed facts are never overwritten.</div>
      </div>
      <div class="modal-foot">
        <button class="btn btn-ghost" data-action="close-modal">Cancel</button>
        <button class="btn btn-primary" data-action="submit-intake">${icon('plus', 14)} Extract &amp; merge</button>
      </div>`);
  }

  async function submitIntake(trigger) {
    const text = ($('#intakeText')?.value || '').trim();
    if (text.length < 10) { showToast('Add at least 10 characters of detail.', 'error'); return; }
    await withBusy(trigger, async () => {
      try {
        const response = await api(`/sessions/${state.data.session.id}/intake`, { method: 'POST', body: { text } });
        closeModal();
        applyState(response, 'Intake merged. Review the new requirement cards.');
      } catch (error) {
        showToast(error.message, 'error');
      }
    });
  }

  // ------------------------------------------------------------------ actions
  async function handleAction(action, el) {
    switch (action) {
      case 'theme-toggle': toggleTheme(); return;
      case 'help': openHelp(); return;
      case 'open-library': openLibrary(); return;
      case 'close-library': closeLibrary(); return;
      case 'new-session': openNewSession(); return;
      case 'edit-title': startTitleEdit(); return;
      case 'scroll-readiness': openReadiness(); return;
      case 'open-audit': openAudit(); return;
      case 'open-brief': openBrief(); return;
      case 'close-brief': closeBrief(); return;
      case 'close-modal': closeModal(); return;
      case 'close-popover': closePopover(); return;
      case 'dismiss-error': hideError(); return;
      case 'retry': hideError(); init(); return;
      case 'filter':
        state.filter = el.dataset.filter || 'All';
        renderBoard();
        return;
      case 'toggle-group':
        state.grouped = !state.grouped;
        renderChrome();
        renderBoard();
        return;
      case 'toggle-section': {
        const target = document.getElementById(el.dataset.target);
        if (target) target.hidden = !target.hidden;
        return;
      }
      case 'load-session': {
        if (el.dataset.id === state.sessionId) { closeLibrary(); return; }
        closeLibrary();
        await loadSession(el.dataset.id);
        return;
      }
      case 'duplicate-session':
        await withBusy(el, async () => {
          try {
            const response = await api(`/sessions/${el.dataset.id}/duplicate`, { method: 'POST' });
            state.sessions.unshift({
              ...response.session,
              requirement_count: response.requirements.length,
              active_conflicts: response.active_contradictions.length,
            });
            renderLibrary();
            showToast('Session duplicated.', 'success');
          } catch (error) { showToast(error.message, 'error'); }
        });
        return;
      case 'delete-session': {
        const session = state.sessions.find((s) => s.id === el.dataset.id);
        openConfirm({
          title: 'Delete this session?',
          message: `“${session?.title || 'Session'}” and its requirements, answers, contradictions and audit log will be deleted from SQLite. This cannot be undone.`,
          label: 'Delete session',
          danger: true,
          onConfirm: async () => {
            try {
              await api(`/sessions/${el.dataset.id}`, { method: 'DELETE' });
              closeModal();
              state.sessions = state.sessions.filter((s) => s.id !== el.dataset.id);
              if (state.sessionId === el.dataset.id) {
                state.data = null;
                state.sessionId = null;
                if (state.sessions.length) await loadSession(state.sessions[0].id);
                else { renderAll(); renderLibrary(); }
              } else {
                renderLibrary();
                showToast('Session deleted.', 'success');
              }
            } catch (error) { showToast(error.message, 'error'); }
          },
        });
        return;
      }
      case 'use-preset':
        await createSession({ preset_key: el.dataset.key }, el);
        return;
      case 'create-session': {
        const text = ($('#newRequest')?.value || '').trim();
        const title = ($('#newTitleInput')?.value || '').trim();
        if (text.length < 10) { showToast('Describe the project in at least 10 characters, or pick a preset.', 'error'); return; }
        await createSession({ initial_request: text, ...(title ? { title } : {}) }, el);
        return;
      }
      case 'start-intake': openIntake(); return;
      case 'submit-intake': await submitIntake(el); return;
      case 'add-requirement': openRequirementModal(); return;
      case 'edit-req': {
        const req = state.data?.requirements.find((r) => r.id === el.dataset.id);
        if (req) openRequirementModal(req);
        return;
      }
      case 'save-requirement': await saveRequirement(el); return;
      case 'confirm-req':
        await withBusy(el, async () => {
          try {
            const response = await api(`/sessions/${state.data.session.id}/requirements/${el.dataset.id}/confirm`, { method: 'POST' });
            applyState(response.state, 'Inference confirmed as fact with you as the source.');
          } catch (error) { showToast(error.message, 'error'); }
        });
        return;
      case 'reject-req': {
        const req = state.data?.requirements.find((r) => r.id === el.dataset.id);
        openConfirm({
          title: `Reject ${req?.code || 'inference'}?`,
          message: 'The rejected inference stays in the traceability ledger and moves to Out of Scope. It will no longer affect readiness.',
          label: 'Reject & exclude',
          danger: true,
          onConfirm: async () => {
            try {
              const response = await api(`/sessions/${state.data.session.id}/requirements/${el.dataset.id}/reject`, { method: 'POST' });
              closeModal();
              applyState(response.state, 'Inference rejected and moved out of scope.');
            } catch (error) { showToast(error.message, 'error'); }
          },
        });
        return;
      }
      case 'toggle-scope': {
        const req = state.data?.requirements.find((r) => r.id === el.dataset.id);
        if (!req) return;
        const nextScope = req.scope === 'Out of Scope' ? 'In Scope' : 'Out of Scope';
        await withBusy(el, async () => {
          try {
            const response = await api(`/sessions/${state.data.session.id}/requirements/${req.id}/scope`, {
              method: 'POST', body: { scope: nextScope },
            });
            applyState(response.state, `Scope updated: ${req.code} is now ${nextScope}.`);
          } catch (error) { showToast(error.message, 'error'); }
        });
        return;
      }
      case 'trace':
        showTrace(el.dataset.id, el);
        el.classList.add('active');
        return;
      case 'focus-req': focusReq(el.dataset.id); return;
      case 'focus-question': {
        const card = $('#questionCard');
        if (!card) {
          showToast('No open question for this item. Edit the requirement or add project detail.', 'info');
          return;
        }
        card.scrollIntoView({ behavior: 'smooth', block: 'center' });
        card.classList.add('flash');
        setTimeout(() => card.classList.remove('flash'), 1700);
        return;
      }
      case 'scroll-radar': {
        const radar = $('.radar');
        radar?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        return;
      }
      case 'toggle-merge': {
        const target = document.getElementById(el.dataset.target);
        if (target) { target.hidden = !target.hidden; if (!target.hidden) target.querySelector('textarea')?.focus(); }
        return;
      }
      case 'resolve-conflict': {
        const note = el.dataset.choice === 'merge' ? ($(`#merge-note-${CSS.escape(el.dataset.cid)}`)?.value || '').trim() : '';
        if (el.dataset.choice === 'merge' && !note) { showToast('Write the merged rule first.', 'error'); return; }
        await withBusy(el, async () => {
          try {
            const response = await api(`/sessions/${state.data.session.id}/contradictions/${el.dataset.cid}/resolve`, {
              method: 'POST', body: { choice: el.dataset.choice, note },
            });
            applyState(response.state, 'Contradiction resolved. Readiness gate released.');
          } catch (error) { showToast(error.message, 'error'); }
        });
        return;
      }
      case 'answer-option': {
        await withBusy(el, async () => {
          try {
            const response = await api(`/sessions/${state.data.session.id}/clarifications`, {
              method: 'POST',
              body: { question_id: el.dataset.qid, option_id: el.dataset.oid },
            });
            const message = response.conflict_id
              ? `Contradiction ${response.conflict_id} detected. Readiness is gated until you resolve it.`
              : 'Answer saved and requirements updated.';
            applyState(response.state, message);
          } catch (error) { showToast(error.message, 'error'); }
        });
        return;
      }
      case 'submit-custom': {
        const text = ($('#customAnswer')?.value || '').trim();
        if (text.length < 3) { showToast('Write a longer answer first.', 'error'); return; }
        await withBusy(el, async () => {
          try {
            const response = await api(`/sessions/${state.data.session.id}/clarifications`, {
              method: 'POST', body: { question_id: el.dataset.qid, custom_text: text },
            });
            applyState(response.state, 'Custom answer saved as Confirmed.');
          } catch (error) { showToast(error.message, 'error'); }
        });
        return;
      }
      case 'defer-question': {
        await withBusy(el, async () => {
          try {
            const response = await api(`/sessions/${state.data.session.id}/clarifications`, {
              method: 'POST', body: { question_id: el.dataset.qid, option_id: '__defer__' },
            });
            applyState(response.state, 'Question skipped. The gap stays open and counts against readiness.');
          } catch (error) { showToast(error.message, 'error'); }
        });
        return;
      }
      case 'revise-clarification': {
        const clarification = state.data?.clarifications.find((c) => String(c.id) === String(el.dataset.cid));
        if (!clarification) return;
        openModal(`
          ${modalHead('Revise a past answer', `Clarification #${clarification.seq}`)}
          <div class="modal-body">
            <div class="q-why" style="margin-bottom:10px"><b>Original question:</b> ${esc(clarification.question)}</div>
            <div class="form-field">
              <label for="revisedAnswer">Revised answer</label>
              <textarea id="revisedAnswer" rows="3">${esc(clarification.answer)}</textarea>
            </div>
            <div class="form-hint">A revision is added to the traceability ledger. If it contradicts a Confirmed fact, both statements are preserved and a contradiction opens.</div>
          </div>
          <div class="modal-foot">
            <button class="btn btn-ghost" data-action="close-modal">Cancel</button>
            <button class="btn btn-primary" data-action="save-revision" data-cid="${clarification.id}">Save revision</button>
          </div>`);
        return;
      }
      case 'save-revision': {
        const text = ($('#revisedAnswer')?.value || '').trim();
        if (text.length < 3) { showToast('Write a longer answer first.', 'error'); return; }
        await withBusy(el, async () => {
          try {
            const response = await api(`/sessions/${state.data.session.id}/clarifications/${el.dataset.cid}/revise`, {
              method: 'POST', body: { custom_text: text },
            });
            closeModal();
            applyState(response.state, 'Past answer revised and recorded.');
          } catch (error) { showToast(error.message, 'error'); }
        });
        return;
      }
      case 'brief-tab':
        state.briefTab = el.dataset.tab;
        renderBrief();
        return;
      case 'copy-md': await copyMarkdown(); return;
      case 'download-md': downloadMarkdown(); return;
      case 'download-json': downloadJson(); return;
      case 'print-brief': printBrief(); return;
      case 'open-build': openBuildPanel(); return;
      case 'open-studio': openStudio(); return;
      case 'open-chat': openChat(); return;
      case 'chat-send': sendChat(); return;
      case 'chat-kind': setChatKind(el.dataset.kind); return;
      case 'chat-suggest': {
        const input = $('#chatInput');
        if (input) input.value = el.dataset.prompt || '';
        sendChat();
        return;
      }
      case 'studio-kind': setStudioKind(el.dataset.kind); return;
      case 'studio-example': {
        const area = $('#studioPrompt');
        if (area) { area.value = el.dataset.prompt || ''; area.focus(); }
        return;
      }
      case 'studio-run': await startStudio(el.dataset.engine, el); return;
      case 'studio-again': openStudio(); return;
      case 'run-build': await runBuild(el.dataset.engine, el); return;
      case 'close-build': closeModal(); return;
      case 'confirm-action': {
        const fn = state.confirmAction;
        state.confirmAction = null;
        if (fn) await fn();
        return;
      }
      default:
        return;
    }
  }

  async function saveRequirement(el) {
    const title = ($('#reqTitle')?.value || '').trim();
    const description = ($('#reqDescription')?.value || '').trim();
    if (!title || !description) { showToast('Title and description are required.', 'error'); return; }
    const isEdit = el.dataset.mode === 'edit';
    const sessionId = state.data.session.id;
    const body = {
      title,
      description,
      category: $('#reqCategory')?.value,
      priority: $('#reqPriority')?.value,
      status: $('#reqStatus')?.value,
      scope: $('#reqScope')?.value,
    };
    await withBusy(el, async () => {
      try {
        let response;
        if (isEdit) {
          response = await api(`/sessions/${sessionId}/requirements/${el.dataset.id}`, { method: 'PATCH', body });
        } else {
          response = await api(`/sessions/${sessionId}/requirements`, { method: 'POST', body });
        }
        closeModal();
        const conflict = response.conflict_id;
        applyState(response.state, conflict
          ? `Edit conflicts with the confirmed statement. ${conflict} opened; nothing was overwritten.`
          : isEdit ? 'Requirement updated.' : 'Requirement added.');
      } catch (error) { showToast(error.message, 'error'); }
    });
  }

  function focusReq(reqId) {
    state.filter = 'All';
    state.search = '';
    const search = $('#searchInput');
    if (search) search.value = '';
    renderBoard();
    const card = $$('[data-card-id]').find((node) => node.dataset.cardId === reqId);
    if (!card) { showToast('Item is outside the current board view.', 'error'); return; }
    card.scrollIntoView({ behavior: 'smooth', block: 'center' });
    card.classList.add('flash');
    setTimeout(() => card.classList.remove('flash'), 1800);
  }

  // ------------------------------------------------------------------ title editing
  function startTitleEdit() {
    if (!state.data || $('#titleEditInput')) return;
    const button = $('#projectTitle');
    const current = state.data.session.title;
    const previous = button.innerHTML;
    button.classList.add('editing');
    button.innerHTML = `<input id="titleEditInput" maxlength="90" value="${esc(current)}" aria-label="Project title">`;
    const input = $('#titleEditInput');
    input.focus();
    input.select();
    let done = false;
    const cancel = () => {
      if (done) return;
      done = true;
      button.classList.remove('editing');
      button.innerHTML = previous;
    };
    const save = async () => {
      if (done || state.titleSaving) return;
      const value = input.value.trim();
      if (!value || value === current) { cancel(); return; }
      done = true;
      state.titleSaving = true;
      try {
        const response = await api(`/sessions/${state.data.session.id}`, { method: 'PATCH', body: { title: value } });
        button.classList.remove('editing');
        button.innerHTML = previous;
        applyState(response, 'Project renamed.');
      } catch (error) {
        showToast(error.message, 'error');
        cancel();
      } finally {
        state.titleSaving = false;
      }
    };
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') { event.preventDefault(); save(); }
      if (event.key === 'Escape') { event.preventDefault(); cancel(); }
    });
    input.addEventListener('blur', save);
  }

  // ------------------------------------------------------------------ events
  function bindEvents() {
    document.addEventListener('click', (event) => {
      const overlay = event.target.closest('.modal-overlay');
      if (overlay && event.target === overlay) {
        closeModal();
        return;
      }
      const trigger = event.target.closest('[data-action]');
      if (!trigger) {
        if (!event.target.closest('.trace-popover')) closePopover();
        return;
      }
      if (trigger.tagName === 'A' && trigger.getAttribute('href')) return;
      event.preventDefault();
      handleAction(trigger.dataset.action, trigger).catch((error) => {
        console.error(error);
        showToast(error.message || 'Unexpected error.', 'error');
      });
    });

    document.addEventListener('keydown', (event) => {
      const active = document.activeElement;
      const typing = active && (['INPUT', 'TEXTAREA', 'SELECT'].includes(active.tagName) || active.isContentEditable);
      if (event.key === 'Tab') {
        const panel = $('.modal-panel');
        if (panel) {
          const focusable = $$('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])', panel)
            .filter((node) => !node.disabled && node.offsetParent !== null);
          if (focusable.length) {
            const first = focusable[0];
            const last = focusable[focusable.length - 1];
            if (event.shiftKey && active === first) { event.preventDefault(); last.focus(); }
            else if (!event.shiftKey && active === last) { event.preventDefault(); first.focus(); }
          }
        }
      }
      if (event.key === 'Escape') {
        if ($('#modalRoot').innerHTML.trim()) { closeModal(); return; }
        if (state.brief) { closeBrief(); return; }
        if ($('#popoverRoot').innerHTML.trim()) { closePopover(); return; }
        if (state.libraryOpen) { closeLibrary(); return; }
        return;
      }
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        $('#searchInput')?.focus();
        return;
      }
      if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
        event.preventDefault();
        openBrief();
        return;
      }
      if (typing) return;
      if (event.key === '?') { event.preventDefault(); openHelp(); return; }
      if (event.key === '/') { event.preventDefault(); $('#searchInput')?.focus(); return; }
      if (event.key.toLowerCase() === 't') { toggleTheme(); return; }
      if (event.key.toLowerCase() === 'n') { event.preventDefault(); openNewSession(); return; }
      if (event.key.toLowerCase() === 'b') { event.preventDefault(); openBrief(); return; }
    });

    $('#searchInput').addEventListener('input', (event) => {
      state.search = event.target.value;
      renderBoard();
    });

    document.addEventListener('input', (event) => {
      if (event.target.id === 'newRequest' || event.target.id === 'intakeText') {
        const counter = $('#charCount');
        if (counter) counter.textContent = `${event.target.value.length} / 6000`;
      }
      if (event.target.id === 'studioPrompt') {
        const counter = $('#studioCount');
        if (counter) counter.textContent = `${event.target.value.length} / 4000`;
      }
    });
  }

  document.addEventListener('DOMContentLoaded', init);
})();
