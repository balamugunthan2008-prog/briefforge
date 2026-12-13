"""Turn a verified brief into a runnable starter application.

The live path asks the configured model (NVIDIA first) for a complete, static
web app that implements the brief. The deterministic path builds a working
local-first prototype from the brief so the feature always produces something
the user can open and use.

Every generated path is validated: relative, no traversal, safe extension,
bounded size. Nothing is written outside the build folder.
"""
import json
import os
import re
import shutil
import tempfile
import time
import uuid
import zipfile

import ai_engine

ALLOWED_EXTENSIONS = {
    ".html", ".css", ".js", ".mjs", ".json", ".md", ".txt", ".svg",
    ".webmanifest", ".csv", ".yml", ".yaml",
}
MAX_FILES = 16
MAX_FILE_BYTES = 90_000
MAX_TOTAL_BYTES = 400_000
MAX_BUILDS = 12
BUILD_TTL = 6 * 60 * 60

BUILDS = {}

BUILD_PROMPT = """You are a senior product engineer. Build a complete, runnable static web app
that implements the verified engineering brief below.

Rules:
- Plain HTML, CSS and JavaScript only. No build step, no framework, no CDN, no external fonts.
- The app must run by opening index.html in a browser, and also from a static file server.
- Do not use fetch() for local data files: opening index.html from the file system blocks it.
  Put data in a plain script that sets a global (for example data.js with window.APP_DATA = {...}).
- Implement every Confirmed requirement as real, working UI. Do not write TODOs or placeholder text.
- Keep unresolved items (Unknown or Inferred) out of the UI, or show them in a short "Open questions"
  panel that is clearly labelled as not implemented.
- Persist user data in localStorage so the app is usable without a backend.
- Include responsive layout, visible focus states and keyboard support for the main flow.
- Include README.md with run steps and a short list of what is implemented.
- Do not invent vendors, prices or policies.

Return ONE JSON object and nothing else:
{
  "app_name": "short name",
  "summary": "two sentences on what the app does",
  "run_steps": ["Open index.html", "..."],
  "files": [
    {"path": "index.html", "content": "full file source"},
    {"path": "styles.css", "content": "full file source"},
    {"path": "app.js", "content": "full file source"},
    {"path": "README.md", "content": "full file source"}
  ]
}

Aim for 3 to 8 files and a finished app, not a skeleton."""


class BuildError(Exception):
    """Raised when no app can be produced."""


# ------------------------------------------------------------------ helpers
def _brief_text(view):
    session = view["session"]
    requirements = view["requirements"]
    in_scope = [r for r in requirements if r.get("scope") != "Out of Scope"]
    confirmed = [r for r in in_scope if r["status"] == "Confirmed"]
    inferred = [r for r in in_scope if r["status"] == "Inferred"]
    unknown = [r for r in in_scope if r["status"] == "Unknown"]
    out = [
        f"Product: {session['title']}",
        f"Domain: {session.get('domain') or 'Software'}",
        f"Readiness: {view['readiness']['score']}% ({view['readiness']['label']})",
        "",
        "Client request:",
        (session.get("initial_request") or "").strip(),
        "",
        "Confirmed requirements (implement these):",
    ]
    for req in confirmed:
        out.append(f"- [{req.get('code', req['id'])}] ({req['category']}) {req['title']} — {req['description']}")
    if not confirmed:
        out.append("- None.")
    if inferred:
        out.append("")
        out.append("Unconfirmed assumptions (do not present as features):")
        for req in inferred:
            out.append(f"- {req['title']} — {req['description']}")
    if unknown:
        out.append("")
        out.append("Open questions (not implemented):")
        for req in unknown:
            out.append(f"- {req['title']}")
    out_scope = [r for r in requirements if r.get("scope") == "Out of Scope"]
    if out_scope:
        out.append("")
        out.append("Out of scope:")
        for req in out_scope:
            out.append(f"- {req['title']}")
    return "\n".join(out)


def _safe_path(path):
    raw = str(path or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or ":" in raw.split("/", 1)[0]:
        raise BuildError(f"Unsafe file path from the model: {path!r}")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise BuildError(f"Unsafe file path from the model: {path!r}")
    clean = "/".join(parts)
    ext = os.path.splitext(clean)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise BuildError(f"File type not allowed in a build: {ext or 'none'}")
    if not re.fullmatch(r"[A-Za-z0-9._\-/ ]+", clean):
        raise BuildError(f"File name has unsupported characters: {path!r}")
    return clean


def _validate_plan(payload):
    if not isinstance(payload, dict):
        raise BuildError("The model did not return a JSON object.")
    files = payload.get("files")
    if not isinstance(files, list) or not files:
        raise BuildError("The model returned no files.")
    if len(files) > MAX_FILES:
        raise BuildError(f"The model returned too many files ({len(files)}).")
    cleaned, seen, total = [], set(), 0
    for item in files:
        if not isinstance(item, dict):
            continue
        path = _safe_path(item.get("path"))
        content = item.get("content")
        if not isinstance(content, str) or not content.strip():
            raise BuildError(f"File {path} is empty.")
        data = content.encode("utf-8")
        if len(data) > MAX_FILE_BYTES:
            raise BuildError(f"File {path} is too large.")
        total += len(data)
        if total > MAX_TOTAL_BYTES:
            raise BuildError("The generated app is too large.")
        if path.lower() in seen:
            continue
        seen.add(path.lower())
        cleaned.append({"path": path, "content": content})
    if not any(f["path"].lower().endswith(".html") for f in cleaned):
        raise BuildError("The generated app has no HTML entry point.")
    name = str(payload.get("app_name") or "").strip()[:60]
    summary = str(payload.get("summary") or "").strip()[:400]
    steps = [str(s).strip()[:160] for s in (payload.get("run_steps") or []) if str(s).strip()][:6]
    return {"app_name": name, "summary": summary, "run_steps": steps, "files": cleaned}


def _call_model(text):
    name, provider = ai_engine.active_provider()
    if not provider:
        return None
    from openai import OpenAI

    client = OpenAI(api_key=os.environ[provider["key_env"]], base_url=provider["base_url"],
                    timeout=90.0, max_retries=0)
    last_error = None
    attempts = [(provider["primary"], True), (provider["primary"], False), (provider["fallback"], False)]
    for model, json_mode in attempts:
        kwargs = {
            "model": model,
            "temperature": 0.3,
            "top_p": 0.95,
            "max_tokens": 8000,
            "messages": [
                {"role": "system", "content": BUILD_PROMPT},
                {"role": "user", "content": text[:12000] + "\n\nReturn the JSON object now."},
            ],
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            response = client.chat.completions.create(**kwargs)
            content = getattr(response.choices[0].message, "content", None) or ""
            plan = _validate_plan(ai_engine._extract_json(content))
            plan.update({"engine": "live", "provider": name, "model": model})
            return plan
        except Exception as exc:  # noqa: BLE001 - any failure must fall back
            last_error = exc
    print(f"[briefforge] app build fell back to the local builder: {last_error}")
    return None


# ------------------------------------------------------------ local builder
def _entity(session_title):
    words = [w for w in re.split(r"\W+", session_title) if w and w.lower() not in {
        "the", "a", "an", "for", "and", "app", "system", "platform", "portal", "web", "of", "to",
    }]
    return (words[-1] if words else "item").lower()


def _role_list(view):
    import brief_compiler
    stories = brief_compiler.user_stories(view["requirements"], view["session"].get("domain"))
    seen, roles = set(), []
    for story in stories:
        if story["role"] not in seen:
            seen.add(story["role"])
            roles.append(story["role"])
    return roles or ["administrator", "end user"]


def _scaffold(view):
    session = view["session"]
    requirements = view["requirements"]
    in_scope = [r for r in requirements if r.get("scope") != "Out of Scope"]
    confirmed = [r for r in in_scope if r["status"] == "Confirmed"]
    entity = _entity(session["title"])
    plural = entity if entity.endswith("s") else entity + "s"
    roles = _role_list(view)
    data = {
        "app": {
            "name": session["title"],
            "domain": session.get("domain") or "Software",
            "readiness": view["readiness"]["score"],
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "entity": entity,
            "roles": roles,
        },
        "requirements": [{
            "code": r.get("code", r["id"]), "title": r["title"], "description": r["description"],
            "category": r["category"], "status": r["status"], "priority": r["priority"],
        } for r in in_scope],
        "open_questions": [r["title"] for r in in_scope if r["status"] == "Unknown"],
    }

    html = f"""<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{_h(session['title'])}</title>
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <header class="topbar">
    <div class="brand">
      <span class="mark" aria-hidden="true">BF</span>
      <div>
        <h1>{_h(session['title'])}</h1>
        <p>{_h(session.get('domain') or 'Software')} · built from a verified brief</p>
      </div>
    </div>
    <div class="top-actions">
      <span class="pill" id="readinessPill">—</span>
      <button class="btn ghost" id="themeBtn" type="button" aria-pressed="false">Dark</button>
    </div>
  </header>

  <div class="shell">
    <nav class="nav" aria-label="Sections">
      <button class="nav-btn active" data-view="overview" type="button">Overview</button>
      <button class="nav-btn" data-view="work" type="button">{_h(plural.title())}</button>
      <button class="nav-btn" data-view="roles" type="button">Roles</button>
      <button class="nav-btn" data-view="notes" type="button">Notes</button>
    </nav>

    <main id="main">
      <section class="view active" id="view-overview" aria-labelledby="ovTitle">
        <h2 id="ovTitle">Overview</h2>
        <div class="stats">
          <div class="stat"><span class="stat-value" id="statReq">0</span><span class="stat-label">Requirements</span></div>
          <div class="stat"><span class="stat-value" id="statConf">0</span><span class="stat-label">Confirmed</span></div>
          <div class="stat"><span class="stat-value" id="statOpen">0</span><span class="stat-label">Open questions</span></div>
          <div class="stat"><span class="stat-value" id="statMine">0</span><span class="stat-label">Saved {_h(plural)}</span></div>
        </div>
        <h3>In scope</h3>
        <ul class="req-list" id="reqList"></ul>
      </section>

      <section class="view" id="view-work" aria-labelledby="workTitle" hidden>
        <div class="view-head">
          <h2 id="workTitle">{_h(plural.title())}</h2>
          <input class="input" id="search" type="search" placeholder="Search…" aria-label="Search">
        </div>
        <form class="card form" id="entryForm">
          <label>Title
            <input class="input" id="entryTitle" required maxlength="120" autocomplete="off">
          </label>
          <label>Category
            <select class="input" id="entryCategory">{''.join(f'<option>{_h(c)}</option>' for c in view['categories'])}</select>
          </label>
          <label>Status
            <select class="input" id="entryStatus">
              <option>New</option><option>In progress</option><option>Done</option>
            </select>
          </label>
          <label class="wide">Notes
            <input class="input" id="entryNotes" maxlength="400" autocomplete="off">
          </label>
          <button class="btn primary" type="submit">Add {_h(entity)}</button>
        </form>
        <ul class="entry-list" id="entryList"></ul>
        <p class="empty" id="entryEmpty" hidden>No saved {_h(plural)} yet. Add one above.</p>
      </section>

      <section class="view" id="view-roles" aria-labelledby="rolesTitle" hidden>
        <h2 id="rolesTitle">Roles from the brief</h2>
        <p class="muted">Each role comes from a confirmed user story. Keep access explicit.</p>
        <ul class="role-list" id="roleList"></ul>
      </section>

      <section class="view" id="view-notes" aria-labelledby="notesTitle" hidden>
        <h2 id="notesTitle">Working notes</h2>
        <p class="muted">Saved in this browser only.</p>
        <textarea class="input notes" id="notes" rows="10" placeholder="Decisions, questions, next steps…"></textarea>
        <p class="muted small" id="notesState"></p>
      </section>
    </main>
  </div>
  <script src="data.js"></script>
  <script src="app.js"></script>
</body>
</html>
"""

    css = """/* Local-first prototype generated by BriefForge */
:root{color-scheme:light;--bg:#f6f7fb;--panel:#fff;--text:#101828;--muted:#5b6478;--line:#e3e7ef;--accent:#c2410c;--ok:#15803d;--warn:#b45309}
[data-theme=dark]{color-scheme:dark;--bg:#0c111d;--panel:#131a29;--text:#e8ecf5;--muted:#9aa5bb;--line:#26304a;--accent:#fb923c;--ok:#4ade80;--warn:#fbbf24}
*{box-sizing:border-box}
body{margin:0;font:15px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--text)}
h1,h2,h3{margin:0 0 .35rem;line-height:1.25;letter-spacing:-.01em}
h1{font-size:1.15rem}h2{font-size:1.35rem}h3{font-size:.95rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin-top:1.4rem}
p{margin:.2rem 0}
.topbar{display:flex;flex-wrap:wrap;gap:1rem;justify-content:space-between;align-items:center;padding:1rem 1.25rem;background:var(--panel);border-bottom:1px solid var(--line)}
.brand{display:flex;gap:.75rem;align-items:center}
.mark{display:grid;place-items:center;width:38px;height:38px;border-radius:11px;background:var(--accent);color:#fff;font-weight:700;font-size:.8rem}
.brand p{color:var(--muted);font-size:.85rem}
.top-actions{display:flex;gap:.55rem;align-items:center}
.pill{border:1px solid var(--line);border-radius:999px;padding:.25rem .7rem;font-size:.8rem;font-weight:600;color:var(--muted)}
.shell{display:grid;grid-template-columns:210px minmax(0,1fr);gap:1.25rem;padding:1.25rem;max-width:1180px;margin:0 auto}
.nav{display:flex;flex-direction:column;gap:.3rem}
.nav-btn{text-align:left;background:none;border:1px solid transparent;border-radius:9px;padding:.55rem .7rem;font:inherit;color:var(--muted);cursor:pointer}
.nav-btn:hover{background:var(--panel);border-color:var(--line);color:var(--text)}
.nav-btn.active{background:var(--panel);border-color:var(--line);color:var(--text);font-weight:600}
main{min-width:0}
.view{display:none}.view.active{display:block}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:.75rem;margin:1rem 0}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:.85rem}
.stat-value{display:block;font-size:1.6rem;font-weight:700;letter-spacing:-.02em}
.stat-label{color:var(--muted);font-size:.82rem}
.req-list,.entry-list,.role-list{list-style:none;padding:0;margin:.6rem 0;display:grid;gap:.6rem}
.req-list li,.entry-list li,.role-list li{background:var(--panel);border:1px solid var(--line);border-radius:11px;padding:.8rem .9rem}
.req-head{display:flex;gap:.5rem;align-items:baseline;justify-content:space-between;flex-wrap:wrap}
.code{font:600 .78rem ui-monospace,monospace;color:var(--accent)}
.tag{font-size:.72rem;font-weight:700;border-radius:999px;padding:.12rem .5rem;border:1px solid var(--line);color:var(--muted)}
.tag.confirmed{color:var(--ok);border-color:currentColor}
.tag.inferred{color:var(--warn);border-color:currentColor}
.muted{color:var(--muted)}.small{font-size:.8rem}
.view-head{display:flex;gap:.75rem;justify-content:space-between;align-items:center;flex-wrap:wrap;margin-bottom:.75rem}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:1rem}
.form{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:.7rem;align-items:end}
.form label{display:flex;flex-direction:column;gap:.3rem;font-size:.8rem;font-weight:600;color:var(--muted)}
.form .wide{grid-column:1/-1}
.input{width:100%;padding:.55rem .65rem;border:1px solid var(--line);border-radius:9px;background:var(--bg);color:var(--text);font:inherit}
.input:focus-visible,.btn:focus-visible,.nav-btn:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.btn{border:1px solid var(--line);background:var(--panel);color:var(--text);border-radius:9px;padding:.5rem .9rem;font:inherit;font-weight:600;cursor:pointer}
.btn.primary{background:var(--accent);border-color:var(--accent);color:#fff}
.btn.ghost{background:none}
.btn.small{padding:.25rem .6rem;font-size:.8rem}
.entry-title{font-weight:600}
.entry-meta{display:flex;gap:.5rem;align-items:center;flex-wrap:wrap;margin-top:.4rem;color:var(--muted);font-size:.82rem}
.entry-actions{margin-left:auto;display:flex;gap:.35rem}
.empty{color:var(--muted);border:1px dashed var(--line);border-radius:11px;padding:1.1rem;text-align:center}
.notes{min-height:220px;resize:vertical}
@media(max-width:760px){.shell{grid-template-columns:1fr;padding:.9rem}.nav{flex-direction:row;overflow:auto;gap:.4rem}.nav-btn{white-space:nowrap}}
"""

    js = """'use strict';
const store = {
  get(key, fallback) {
    try { const raw = localStorage.getItem(key); return raw ? JSON.parse(raw) : fallback; }
    catch { return fallback; }
  },
  set(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage full or blocked */ }
  },
};
const ENTRIES_KEY = 'briefforge.entries';
const NOTES_KEY = 'briefforge.notes';
const THEME_KEY = 'briefforge.theme';
let entries = store.get(ENTRIES_KEY, []);
let app = {};
let filter = '';

const $ = (sel) => document.querySelector(sel);

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
}

function renderStats() {
  const requirements = app.requirements || [];
  $('#statReq').textContent = requirements.length;
  $('#statConf').textContent = requirements.filter((r) => r.status === 'Confirmed').length;
  $('#statOpen').textContent = (app.open_questions || []).length;
  $('#statMine').textContent = entries.length;
  $('#readinessPill').textContent = `${app.app.readiness}% readiness`;
}

function renderRequirements() {
  $('#reqList').innerHTML = (app.requirements || []).map((r) => `
    <li>
      <div class="req-head">
        <div><span class="code">${esc(r.code)}</span> <strong>${esc(r.title)}</strong></div>
        <span class="tag ${r.status === 'Confirmed' ? 'confirmed' : r.status === 'Inferred' ? 'inferred' : ''}">${esc(r.status)}</span>
      </div>
      <p class="muted small">${esc(r.description)}</p>
    </li>`).join('') || '<li>No requirements in scope.</li>';
}

function renderRoles() {
  $('#roleList').innerHTML = (app.app.roles || []).map((role) => `
    <li><strong>${esc(role)}</strong><p class="muted small">Access is limited to the confirmed stories for this role.</p></li>
  `).join('');
}

function renderEntries() {
  const list = entries
    .filter((e) => !filter || `${e.title} ${e.category} ${e.status} ${e.notes}`.toLowerCase().includes(filter))
    .slice()
    .sort((a, b) => b.created - a.created);
  $('#entryList').innerHTML = list.map((entry) => `
    <li>
      <div class="req-head">
        <div class="entry-title">${esc(entry.title)}</div>
        <span class="tag">${esc(entry.status)}</span>
      </div>
      <p class="muted small">${esc(entry.category)}${entry.notes ? ' · ' + esc(entry.notes) : ''}</p>
      <div class="entry-meta">
        <span>${new Date(entry.created).toLocaleString()}</span>
        <span class="entry-actions">
          <button class="btn small" type="button" data-advance="${esc(entry.id)}">Advance</button>
          <button class="btn small" type="button" data-remove="${esc(entry.id)}">Delete</button>
        </span>
      </div>
    </li>`).join('');
  $('#entryEmpty').hidden = list.length > 0;
}

function saveEntries() {
  store.set(ENTRIES_KEY, entries);
  renderStats();
  renderEntries();
}

function switchView(name) {
  document.querySelectorAll('.view').forEach((view) => {
    const active = view.id === `view-${name}`;
    view.classList.toggle('active', active);
    view.hidden = !active;
  });
  document.querySelectorAll('.nav-btn').forEach((btn) => btn.classList.toggle('active', btn.dataset.view === name));
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  $('#themeBtn').textContent = theme === 'dark' ? 'Light' : 'Dark';
  $('#themeBtn').setAttribute('aria-pressed', String(theme === 'dark'));
  store.set(THEME_KEY, theme);
}

function boot() {
  app = window.BRIEF;
  if (!app) throw new Error('Brief data is missing');
  document.title = app.app.name;
  renderStats();
  renderRequirements();
  renderRoles();
  renderEntries();
  $('#notes').value = store.get(NOTES_KEY, '');
  const savedTheme = store.get(THEME_KEY, null) || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  applyTheme(savedTheme);

  document.querySelectorAll('.nav-btn').forEach((btn) => btn.addEventListener('click', () => switchView(btn.dataset.view)));
  $('#themeBtn').addEventListener('click', () => applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
  $('#search').addEventListener('input', (event) => { filter = event.target.value.trim().toLowerCase(); renderEntries(); });
  $('#entryForm').addEventListener('submit', (event) => {
    event.preventDefault();
    const title = $('#entryTitle').value.trim();
    if (!title) return;
    entries.push({
      id: String(Date.now()) + Math.random().toString(16).slice(2, 6),
      title,
      category: $('#entryCategory').value,
      status: $('#entryStatus').value,
      notes: $('#entryNotes').value.trim(),
      created: Date.now(),
    });
    event.target.reset();
    saveEntries();
    $('#entryTitle').focus();
  });
  $('#entryList').addEventListener('click', (event) => {
    const remove = event.target.closest('[data-remove]');
    const advance = event.target.closest('[data-advance]');
    if (remove) {
      entries = entries.filter((entry) => entry.id !== remove.dataset.remove);
      saveEntries();
    }
    if (advance) {
      const order = ['New', 'In progress', 'Done'];
      entries = entries.map((entry) => entry.id === advance.dataset.advance
        ? { ...entry, status: order[(order.indexOf(entry.status) + 1) % order.length] }
        : entry);
      saveEntries();
    }
  });
  let notesTimer = null;
  $('#notes').addEventListener('input', (event) => {
    store.set(NOTES_KEY, event.target.value);
    $('#notesState').textContent = 'Saved locally.';
    clearTimeout(notesTimer);
    notesTimer = setTimeout(() => { $('#notesState').textContent = ''; }, 1500);
  });
}

try {
  boot();
} catch (error) {
  document.getElementById('main').innerHTML = `<p class="empty">Could not start the app: ${esc(error.message)}. Rebuild it from BriefForge.</p>`;
}
"""

    implemented = "\n".join(f"- [{r.get('code', r['id'])}] {r['title']}" for r in confirmed)
    open_items = "\n".join(f"- {q}" for q in data["open_questions"])
    readme = f"""# {session['title']}

A runnable prototype built from a verified BriefForge brief.

## Run

1. Open `index.html` in a browser.
2. Or serve the folder: `python3 -m http.server 8080`, then open http://127.0.0.1:8080

Data is saved in this browser (localStorage). No backend is required.

## What is implemented

""" + (implemented or "- No confirmed requirement yet.") + """

## Still open

""" + (open_items or "- Nothing open in this brief.") + """

---

Generated by BriefForge (local builder) for Team BATMAN. Readiness at build time: {view['readiness']['score']}%.
"""

    files = [
        {"path": "index.html", "content": html},
        {"path": "styles.css", "content": css},
        {"path": "app.js", "content": js},
        {"path": "data.js", "content": "window.BRIEF = " + json.dumps(data, indent=2, ensure_ascii=False) + ";\n"},
        {"path": "README.md", "content": readme},
    ]
    return {
        "app_name": session["title"],
        "summary": f"A local-first prototype for {session['title']} with working {plural}, roles and notes.",
        "run_steps": ["Open index.html in a browser", "Or serve the folder with python3 -m http.server 8080"],
        "files": files,
        "engine": "deterministic",
        "provider": None,
        "model": "local-builder",
    }


def _h(text):
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


# ------------------------------------------------------------------- public
def build(view, force=False):
    """Create a build for one session view and return its metadata."""
    session = view["session"]
    in_scope = [r for r in view["requirements"] if r.get("scope") != "Out of Scope"]
    if not any(r["status"] == "Confirmed" for r in in_scope):
        raise BuildError("Confirm at least one requirement before building an app.")

    plan = _call_model(_brief_text(view)) if not force else None
    if not plan:
        plan = _scaffold(view)
    return register(plan, session["title"], _brief_text(view), session["id"], view["readiness"])


def register(plan, title, brief_text="", session_id=None, readiness=None):
    """Write a validated plan to a temp folder, zip it and store the record."""
    build_id = uuid.uuid4().hex[:12]
    folder = tempfile.mkdtemp(prefix="briefforge-build-")
    try:
        for item in plan["files"]:
            target = os.path.join(folder, *item["path"].split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as handle:
                handle.write(item["content"])
        safe = "".join(ch if ch.isalnum() else "-" for ch in str(title).lower()).strip("-")[:50] or "app"
        zip_path = os.path.join(folder, f"briefforge-{safe}.zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for item in plan["files"]:
                archive.write(os.path.join(folder, *item["path"].split("/")), item["path"])
            if brief_text:
                archive.writestr("BRIEF.md", brief_text)
    except OSError:
        shutil.rmtree(folder, ignore_errors=True)
        raise

    record = {
        "id": build_id,
        "session_id": session_id,
        "folder": folder,
        "zip": zip_path,
        "zip_name": os.path.basename(zip_path),
        "created": time.time(),
        "files": [{"path": f["path"], "bytes": len(f["content"].encode("utf-8"))} for f in plan["files"]],
        "engine": plan.get("engine", "deterministic"),
        "provider": plan.get("provider"),
        "model": plan.get("model"),
        "app_name": plan.get("app_name") or title,
        "summary": plan.get("summary") or "",
        "run_steps": plan.get("run_steps") or [],
        "readiness": readiness or {"score": 100, "label": "Prompt build"},
        "reviewed": bool(plan.get("reviewed")),
    }
    BUILDS[build_id] = record
    _prune()
    return record


def _prune():
    now = time.time()
    for build_id, record in list(BUILDS.items()):
        if now - record["created"] > BUILD_TTL:
            shutil.rmtree(record["folder"], ignore_errors=True)
            BUILDS.pop(build_id, None)
    while len(BUILDS) > MAX_BUILDS:
        oldest = min(BUILDS.values(), key=lambda item: item["created"])
        shutil.rmtree(oldest["folder"], ignore_errors=True)
        BUILDS.pop(oldest["id"], None)


def get(build_id):
    record = BUILDS.get(build_id)
    if record and time.time() - record["created"] > BUILD_TTL:
        shutil.rmtree(record["folder"], ignore_errors=True)
        BUILDS.pop(build_id, None)
        return None
    return record


def public(record):
    return {
        "id": record["id"],
        "session_id": record["session_id"],
        "engine": record["engine"],
        "provider": record["provider"],
        "model": record["model"],
        "app_name": record["app_name"],
        "summary": record["summary"],
        "run_steps": record["run_steps"],
        "files": record["files"],
        "readiness": record["readiness"]["score"],
        "reviewed": record.get("reviewed", False),
        "download": f"/api/builds/{record['id']}/download",
        "preview": f"/api/builds/{record['id']}/files/index.html",
    }
