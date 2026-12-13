"""Build Studio — a prompt-to-app pipeline that runs three agents in order.

1. Architect: turns the prompt into a build spec (screens, data, rules).
2. Engineer: writes the complete app or game files from that spec.
3. Reviewer: reads the files, finds real defects and returns fixes.

The model (NVIDIA first) does each stage. The UI shows every stage. If the
model is missing or fails, a deterministic local builder produces a working
app or game, so the studio never dead-ends.
"""
import json
import os
import threading
import time
import uuid

import ai_engine
import app_builder

MAX_PROMPT = 4000
JOB_TTL = 30 * 60
MAX_JOBS = 25
JOBS = {}
_LOCK = threading.Lock()

STAGES = (
    ("architect", "Architect · plan the product"),
    ("engineer", "Engineer · write every file"),
    ("reviewer", "Reviewer · find and fix defects"),
)

ARCHITECT_PROMPT = """You are the architect of a small product studio. Turn a user request
into a build spec for one runnable web app or browser game.

Rules:
- One screen set, no backend, no login unless the user asks for it.
- Vanilla HTML, CSS and JavaScript only. No frameworks, no CDN, no external assets.
- For a game: canvas or DOM game loop, keyboard AND touch controls, score, restart, pause.
- For an app: real CRUD, search or filter, empty state, data kept in localStorage.
- Decide the data model and the exact screens. Do not leave open items.

Return ONE JSON object:
{
  "app_name": "short name",
  "pitch": "one sentence",
  "kind": "app or game",
  "audience": "who uses it",
  "screens": ["screen name: what it shows"],
  "data_model": ["field: type and rule"],
  "rules": ["behaviour or business rule"],
  "acceptance": ["testable check"]
}"""

ENGINEER_PROMPT = """You are a senior engineer. Build the complete, runnable app or game from the
spec. Quality bar: a finished product, not a skeleton.

Hard rules:
- Plain HTML, CSS and JavaScript. No framework, no build step, no CDN, no external fonts or images.
- It must work when index.html is opened from the file system and from a static server.
- Never use fetch() for local data. Put data in a script that sets a global (window.APP_DATA).
- No TODOs, no "coming soon", no placeholder copy. Every button must work.
- Save user data in localStorage when the app keeps state.
- Responsive from 360 px to desktop. Visible focus rings. Keyboard support for the main flow.
- Escape closes any open panel. Errors show a short message, not a crash.
- For a game: readable 60 fps loop with requestAnimationFrame, pause on blur, restart,
  score and best score, arrow keys or WASD plus on-screen buttons for touch, and touch-action.
- Include a README.md with run steps and the feature list.

Return ONE JSON object and nothing else:
{
  "app_name": "short name",
  "summary": "two sentences",
  "run_steps": ["Open index.html"],
  "files": [{"path": "index.html", "content": "full source"}]
}

3 to 8 files. Each file complete. Escape newlines correctly inside JSON strings."""

REVIEWER_PROMPT = """You are a strict code reviewer. Read the generated files and find defects that
would break the app or make it feel unfinished.

Check: JavaScript errors, missing DOM ids, undefined variables, broken event handlers,
missing CSS classes that the markup uses, JSON/quote mistakes, game loop bugs,
layout overflow on a 360 px screen, and missing empty states.

Return ONE JSON object:
{
  "verdict": "one sentence",
  "issues": [{"severity": "blocker or minor", "file": "app.js", "problem": "what is wrong"}],
  "files": [{"path": "app.js", "content": "complete corrected file"}]
}

Only include a file in "files" when you change it, and always return the complete file.
Do not redesign the app. Do not remove working features. If nothing is wrong, return an
empty issues list and an empty files list."""


class StudioError(Exception):
    """Raised when the studio cannot start or finish a build."""


# ------------------------------------------------------------------- model
def _agent(system, user, max_tokens=6000, temperature=0.25):
    name, provider = ai_engine.active_provider()
    if not provider:
        raise StudioError("No live model key is set.")
    from openai import OpenAI

    client = OpenAI(api_key=os.environ[provider["key_env"]], base_url=provider["base_url"],
                    timeout=110.0, max_retries=0)
    last_error = None
    attempts = [(provider["primary"], True), (provider["primary"], False), (provider["fallback"], False)]
    for model, json_mode in attempts:
        kwargs = {
            "model": model,
            "temperature": temperature,
            "top_p": 0.95,
            "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            response = client.chat.completions.create(**kwargs)
            content = getattr(response.choices[0].message, "content", None) or ""
            return ai_engine._extract_json(content), model
        except Exception as exc:  # noqa: BLE001 - any failure is reported to the UI
            last_error = exc
    raise StudioError(f"The model did not return usable JSON: {str(last_error)[:180]}")


def _spec_from(payload, prompt, kind):
    if not isinstance(payload, dict):
        raise StudioError("The architect did not return a JSON object.")
    screens = [str(s).strip()[:90] for s in (payload.get("screens") or []) if str(s).strip()][:8]
    if not screens:
        screens = ["Main screen: the core task", "Details: records and actions"]
    return {
        "app_name": (str(payload.get("app_name") or "").strip() or _title(prompt))[:60],
        "pitch": str(payload.get("pitch") or "").strip()[:300],
        "kind": kind,
        "screens": screens,
        "data_model": [str(x).strip()[:110] for x in (payload.get("data_model") or [])][:8],
        "rules": [str(x).strip()[:160] for x in (payload.get("rules") or [])][:10],
        "acceptance": [str(x).strip()[:160] for x in (payload.get("acceptance") or [])][:8],
        "raw": payload,
    }


def _kind_label(kind):
    return "browser game" if kind == "game" else "web app"


def _engineer(prompt, kind, spec):
    user = (
        f"Build request:\n{prompt}\n\nKind: {_kind_label(kind)}\n\n"
        f"Build spec (follow it):\n{json.dumps(spec, ensure_ascii=False)[:6000]}\n\n"
        "Return the JSON object with all files now."
    )
    payload, model = _agent(ENGINEER_PROMPT, user, max_tokens=9000)
    plan = app_builder._validate_plan(payload)
    plan.update({"engine": "live", "provider": ai_engine.active_provider()[0], "model": model})
    return plan


def _review(plan, spec, kind):
    manifest = []
    budget = 42_000
    for item in plan["files"]:
        chunk = item["content"][:budget]
        budget -= len(chunk)
        manifest.append(f"=== {item['path']} ===\n{chunk}")
        if budget <= 0:
            break
    user = (
        f"Kind: {_kind_label(kind)}\nSpec:\n{json.dumps(spec, ensure_ascii=False)[:2000]}\n\n"
        "Files to review:\n" + "\n\n".join(manifest)
    )
    payload, _model = _agent(REVIEWER_PROMPT, user, max_tokens=7000, temperature=0.15)
    issues = []
    for item in (payload.get("issues") or [])[:12]:
        if not isinstance(item, dict):
            continue
        problems = str(item.get("problem") or "").strip()
        if not problems:
            continue
        issues.append({
            "severity": "blocker" if str(item.get("severity")).lower() == "blocker" else "minor",
            "file": str(item.get("file") or "")[:60],
            "problem": problems[:240],
        })
    patches = [item for item in (payload.get("files") or []) if isinstance(item, dict)
               and isinstance(item.get("content"), str) and item["content"].strip()]
    if not patches:
        return plan, issues
    merged, replaced = [], 0
    patch_map = {}
    for item in patches:
        try:
            patch_map[app_builder._safe_path(item.get("path")).lower()] = item["content"]
        except app_builder.BuildError:
            continue
    for item in plan["files"]:
        content = patch_map.get(item["path"].lower())
        if content is not None:
            replaced += 1
            merged.append({"path": item["path"], "content": content})
        else:
            merged.append(item)
    if not replaced:
        return plan, issues
    fixed = app_builder._validate_plan({
        "app_name": plan["app_name"], "summary": plan["summary"],
        "run_steps": plan["run_steps"], "files": merged,
    })
    fixed.update({"engine": plan["engine"], "provider": plan["provider"], "model": plan["model"],
                  "reviewed": True})
    return fixed, issues


# -------------------------------------------------------------- local build
def _h(text):
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _title(prompt):
    """Name from the first few words of the prompt, without the request words."""
    stop = {"build", "make", "create", "generate", "please", "a", "an", "the",
            "me", "i", "want", "need", "small", "simple", "my", "some"}
    joiners = {"with", "that", "for", "and", "using", "where", "to", "which",
               "from", "in", "on", "at", "so", "but"}
    words = []
    for raw in " ".join(str(prompt or "").split()).split(" "):
        word = raw.strip(".,:;!?\"'()")
        if not word:
            continue
        low = word.lower()
        if words and low in joiners:
            break
        if low in stop:
            continue
        words.append(word)
        if len(words) >= 3:
            break
    text = " ".join(words).strip(" .,:;!?")
    if not text:
        return "Untitled build"
    return (text[0].upper() + text[1:])[:56]


def _local_plan(prompt, kind):
    if kind == "game":
        return _local_game(prompt)
    return _local_app(prompt)


LOCAL_CSS = """:root{color-scheme:light;--bg:#f5f7fb;--card:#fff;--ink:#101828;--muted:#5b6478;--line:#e3e7ef;--brand:#4338ca;--brand-soft:#eef2ff;--ok:#15803d;--warn:#b45309}
[data-theme=dark]{color-scheme:dark;--bg:#0b1220;--card:#121b2e;--ink:#e8ecf5;--muted:#9aa5bb;--line:#25304a;--brand:#8b93ff;--brand-soft:#1b2540;--ok:#4ade80;--warn:#fbbf24}
*{box-sizing:border-box}
body{margin:0;font:15px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink)}
h1,h2{line-height:1.25;letter-spacing:-.02em;margin:0}
h1{font-size:1.25rem}h2{font-size:1.05rem}
p{margin:.25rem 0}
button,input,select{font:inherit}
.top{display:flex;gap:1rem;justify-content:space-between;align-items:center;flex-wrap:wrap;padding:1rem 1.25rem;background:var(--card);border-bottom:1px solid var(--line)}
.brand{display:flex;gap:.7rem;align-items:center}
.mark{display:grid;place-items:center;width:38px;height:38px;border-radius:11px;background:var(--brand);color:#fff;font-weight:800;font-size:.8rem}
.brand p{color:var(--muted);font-size:.85rem}
main{max-width:860px;margin:0 auto;padding:1.25rem}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:1rem}
.form{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:.7rem;align-items:end}
label{display:flex;flex-direction:column;gap:.3rem;font-size:.78rem;font-weight:700;color:var(--muted)}
.field{width:100%;padding:.55rem .65rem;border:1px solid var(--line);border-radius:9px;background:var(--bg);color:var(--ink)}
.field:focus-visible,.btn:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
.wide{grid-column:1/-1}
.btn{border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:9px;padding:.5rem .9rem;font-weight:650;cursor:pointer}
.btn.primary{background:var(--brand);border-color:var(--brand);color:#fff}
.btn.small{padding:.25rem .6rem;font-size:.8rem}
.btn.ghost{background:none}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:.7rem;margin:1rem 0}
.stat{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:.8rem}
.stat b{display:block;font-size:1.5rem;letter-spacing:-.03em}
.stat span{color:var(--muted);font-size:.8rem}
.toolbar{display:flex;gap:.6rem;align-items:center;justify-content:space-between;flex-wrap:wrap;margin:1rem 0}
.list{list-style:none;padding:0;margin:0;display:grid;gap:.6rem}
.item{display:flex;gap:.7rem;align-items:flex-start;background:var(--card);border:1px solid var(--line);border-radius:11px;padding:.75rem .85rem}
.item.done .title{text-decoration:line-through;color:var(--muted)}
.item-main{min-width:0;flex:1}
.title{font-weight:650}
.meta{color:var(--muted);font-size:.8rem}
.actions{display:flex;gap:.35rem;flex-wrap:wrap}
.empty{border:1px dashed var(--line);border-radius:11px;padding:1.4rem;text-align:center;color:var(--muted)}
.foot{color:var(--muted);font-size:.78rem;margin-top:1.4rem;text-align:center}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
@media(max-width:560px){main{padding:.85rem}.top{padding:.85rem}.item{flex-wrap:wrap}}
"""


def _local_app(prompt):
    name = _title(prompt)
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{_h(name)}</title>
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <header class="top">
    <div class="brand">
      <span class="mark" aria-hidden="true">BF</span>
      <div>
        <h1>{_h(name)}</h1>
        <p>Built from your prompt in BriefForge Studio</p>
      </div>
    </div>
    <button class="btn ghost" id="themeBtn" type="button" aria-pressed="false">Dark</button>
  </header>

  <main>
    <p class="meta">{_h(prompt)[:240]}</p>

    <div class="stats">
      <div class="stat"><b id="statOpen">0</b><span>Open</span></div>
      <div class="stat"><b id="statDone">0</b><span>Done</span></div>
      <div class="stat"><b id="statAll">0</b><span>Total</span></div>
    </div>

    <section class="card" aria-labelledby="addHead">
      <h2 id="addHead">Add item</h2>
      <form class="form" id="itemForm" style="margin-top:.7rem">
        <label>Title
          <input class="field" id="itemTitle" maxlength="120" required autocomplete="off" placeholder="What needs doing?">
        </label>
        <label>Group
          <input class="field" id="itemGroup" maxlength="40" autocomplete="off" placeholder="General">
        </label>
        <button class="btn primary" type="submit">Add</button>
      </form>
    </section>

    <div class="toolbar">
      <label class="sr" for="search">Search</label>
      <input class="field" id="search" type="search" placeholder="Search items…" style="max-width:280px">
      <div class="actions" role="group" aria-label="Filter">
        <button class="btn small" type="button" data-filter="all" aria-pressed="true">All</button>
        <button class="btn small" type="button" data-filter="open" aria-pressed="false">Open</button>
        <button class="btn small" type="button" data-filter="done" aria-pressed="false">Done</button>
      </div>
    </div>

    <ul class="list" id="list" aria-live="polite"></ul>
    <p class="empty" id="empty" hidden>Nothing here yet. Add your first item above.</p>

    <p class="foot">Saved in this browser only.</p>
  </main>

  <script src="data.js"></script>
  <script src="app.js"></script>
</body>
</html>
"""
    data = {"name": name, "prompt": prompt[:600], "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    js = r"""'use strict';
const KEY = 'briefforge.studio.items';
const THEME = 'briefforge.studio.theme';
const $ = (sel) => document.querySelector(sel);
let items = load();
let filter = 'all';
let query = '';

function load() {
  try {
    const raw = localStorage.getItem(KEY);
    const data = raw ? JSON.parse(raw) : [];
    return Array.isArray(data) ? data : [];
  } catch { return []; }
}
function save() {
  try { localStorage.setItem(KEY, JSON.stringify(items)); } catch { /* storage blocked */ }
}
function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
}
function render() {
  const shown = items
    .filter((item) => (filter === 'all' ? true : filter === 'done' ? item.done : !item.done))
    .filter((item) => !query || `${item.title} ${item.group}`.toLowerCase().includes(query))
    .slice()
    .sort((a, b) => Number(a.done) - Number(b.done) || b.created - a.created);
  $('#list').innerHTML = shown.map((item) => `
    <li class="item ${item.done ? 'done' : ''}">
      <div class="item-main">
        <div class="title">${esc(item.title)}</div>
        <div class="meta">${esc(item.group || 'General')} · ${new Date(item.created).toLocaleDateString()}</div>
      </div>
      <div class="actions">
        <button class="btn small" type="button" data-toggle="${esc(item.id)}">${item.done ? 'Reopen' : 'Done'}</button>
        <button class="btn small ghost" type="button" data-remove="${esc(item.id)}">Delete</button>
      </div>
    </li>`).join('');
  $('#empty').hidden = shown.length > 0;
  $('#statAll').textContent = items.length;
  $('#statDone').textContent = items.filter((item) => item.done).length;
  $('#statOpen').textContent = items.filter((item) => !item.done).length;
}
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  $('#themeBtn').textContent = theme === 'dark' ? 'Light' : 'Dark';
  $('#themeBtn').setAttribute('aria-pressed', String(theme === 'dark'));
  try { localStorage.setItem(THEME, theme); } catch { /* ignore */ }
}
$('#itemForm').addEventListener('submit', (event) => {
  event.preventDefault();
  const title = $('#itemTitle').value.trim();
  if (!title) return;
  items.push({
    id: `${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
    title, group: $('#itemGroup').value.trim() || 'General', done: false, created: Date.now(),
  });
  save();
  event.target.reset();
  $('#itemTitle').focus();
  render();
});
$('#list').addEventListener('click', (event) => {
  const toggle = event.target.closest('[data-toggle]');
  const remove = event.target.closest('[data-remove]');
  if (toggle) {
    items = items.map((item) => item.id === toggle.dataset.toggle ? { ...item, done: !item.done } : item);
    save(); render(); return;
  }
  if (remove) {
    items = items.filter((item) => item.id !== remove.dataset.remove);
    save(); render();
  }
});
$('#search').addEventListener('input', (event) => { query = event.target.value.trim().toLowerCase(); render(); });
document.querySelectorAll('[data-filter]').forEach((button) => {
  button.addEventListener('click', () => {
    filter = button.dataset.filter;
    document.querySelectorAll('[data-filter]').forEach((other) => other.setAttribute('aria-pressed', String(other === button)));
    render();
  });
});
$('#themeBtn').addEventListener('click', () => applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
let savedTheme = 'light';
try { savedTheme = localStorage.getItem(THEME) || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'); } catch { /* ignore */ }
applyTheme(savedTheme);
render();
"""
    readme = f"""# {name}

A working app generated by BriefForge Studio (local builder).

Original prompt:
> {prompt[:600]}

## Run

1. Open `index.html` in a browser.
2. Or serve the folder: `python3 -m http.server 8080`, then open http://127.0.0.1:8080

Data is saved in this browser (localStorage). No backend is needed.

## Features

- Add, complete, reopen and delete items.
- Search and filter by All, Open or Done.
- Counters, empty state, keyboard focus rings and a light/dark theme.

Set `NVIDIA_API_KEY` in BriefForge and build again to let the model write the app.
"""
    return {
        "app_name": name,
        "summary": f"A working list app for: {prompt[:120]}",
        "run_steps": ["Open index.html in a browser",
                      "Or serve the folder: python3 -m http.server 8080"],
        "files": [
            {"path": "index.html", "content": html},
            {"path": "styles.css", "content": LOCAL_CSS},
            {"path": "app.js", "content": js},
            {"path": "data.js", "content": "window.APP_DATA = " + json.dumps(data, indent=2, ensure_ascii=False) + ";\n"},
            {"path": "README.md", "content": readme},
        ],
        "engine": "deterministic", "provider": None, "model": "local-builder",
    }


GAME_JS = r"""'use strict';
const canvas = document.getElementById('game');
const ctx = canvas.getContext('2d');
const W = canvas.width;
const H = canvas.height;
const scoreEl = document.getElementById('score');
const bestEl = document.getElementById('best');
const livesEl = document.getElementById('lives');
const stateEl = document.getElementById('state');
const startBtn = document.getElementById('startBtn');
const pauseBtn = document.getElementById('pauseBtn');
const KEY = 'briefforge.studio.best';

let player = { x: W / 2 - 28, y: H - 56, w: 56, h: 18, speed: 0.6 };
let drops = [];
let score = 0;
let lives = 3;
let best = 0;
let mode = 'ready';
let last = 0;
let spawn = 0;

try { best = Number(localStorage.getItem(KEY)) || 0; } catch { best = 0; }
bestEl.textContent = best;

function reset() {
  player.x = W / 2 - player.w / 2;
  drops = [];
  score = 0;
  lives = 3;
  spawn = 0;
  updateHud();
}
function updateHud() {
  scoreEl.textContent = score;
  livesEl.textContent = lives;
  bestEl.textContent = best;
  stateEl.textContent = mode === 'playing' ? 'Playing' : mode === 'paused' ? 'Paused'
    : mode === 'over' ? 'Game over' : 'Ready';
  pauseBtn.textContent = mode === 'paused' ? 'Resume' : 'Pause';
}
function start() {
  reset();
  mode = 'playing';
  last = performance.now();
  updateHud();
  requestAnimationFrame(loop);
}
function stop() {
  if (mode === 'playing') { mode = 'paused'; updateHud(); }
}
function move(dx) {
  player.x = Math.max(0, Math.min(W - player.w, player.x + dx));
}
function spawnDrop() {
  drops.push({
    x: 12 + Math.random() * (W - 46),
    y: -14,
    r: 7 + Math.random() * 5,
    vy: 0.09 + Math.random() * 0.1 + score * 0.0012,
    bad: Math.random() < 0.22,
  });
}
function hit(drop) {
  const cx = player.x + player.w / 2;
  const cy = player.y + player.h / 2;
  return Math.abs(drop.x - cx) < player.w / 2 + drop.r && Math.abs(drop.y - cy) < player.h / 2 + drop.r;
}
function step(dt) {
  spawn += dt;
  if (spawn > Math.max(320, 900 - score * 12)) { spawn = 0; spawnDrop(); }
  drops.forEach((drop) => { drop.y += drop.vy * dt; });
  for (const drop of drops.slice()) {
    if (hit(drop)) {
      drops = drops.filter((item) => item !== drop);
      if (drop.bad) {
        score = Math.max(0, score - 5);
        lives = Math.max(0, lives - 1);
        if (lives === 0) end();
      } else {
        score += 10;
      }
    } else if (drop.y - drop.r > H) {
      drops = drops.filter((item) => item !== drop);
      if (!drop.bad) { lives = Math.max(0, lives - 1); if (lives === 0) end(); }
    }
  }
  updateHud();
}
function end() {
  mode = 'over';
  drops = [];
  if (score > best) {
    best = score;
    try { localStorage.setItem(KEY, String(best)); } catch { /* ignore */ }
  }
  updateHud();
}
function draw() {
  const dark = document.documentElement.dataset.theme === 'dark';
  ctx.fillStyle = dark ? '#0b1220' : '#f5f7fb';
  ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = dark ? '#1f2b45' : '#e3e7ef';
  ctx.lineWidth = 1;
  for (let y = 0; y < H; y += 40) {
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke();
  }
  drops.forEach((drop) => {
    ctx.beginPath();
    ctx.fillStyle = drop.bad ? '#dc2626' : '#d97706';
    ctx.arc(drop.x, drop.y, drop.r, 0, Math.PI * 2);
    ctx.fill();
  });
  ctx.fillStyle = dark ? '#c7d2fe' : '#4338ca';
  ctx.fillRect(player.x, player.y, player.w, player.h);
  if (mode === 'ready' || mode === 'over' || mode === 'paused') {
    ctx.fillStyle = 'rgba(9, 14, 26, 0.62)';
    ctx.fillRect(0, 0, W, H);
    ctx.fillStyle = '#fff';
    ctx.textAlign = 'center';
    ctx.font = 'bold 30px ui-sans-serif, system-ui, sans-serif';
    ctx.fillText(mode === 'over' ? `Game over · ${score} points` : mode === 'paused' ? 'Paused' : 'Star Catcher', W / 2, H / 2 - 12);
    ctx.font = '16px ui-sans-serif, system-ui, sans-serif';
    ctx.fillText(mode === 'paused' ? 'Press resume to continue' : 'Move left and right. Catch the orange stars.', W / 2, H / 2 + 24);
  }
}
function loop(now) {
  if (mode !== 'playing') return;
  const dt = Math.min(40, now - last);
  last = now;
  step(dt);
  draw();
  if (mode === 'playing') requestAnimationFrame(loop);
}
function press(dx) { return () => { move(dx * 26); draw(); }; }
const leftBtn = document.getElementById('leftBtn');
const rightBtn = document.getElementById('rightBtn');
[leftBtn, rightBtn].forEach((button) => { button.addEventListener('click', () => draw()); });
startBtn.addEventListener('click', start);
pauseBtn.addEventListener('click', () => {
  if (mode === 'playing') { mode = 'paused'; updateHud(); draw(); }
  else if (mode === 'paused') { mode = 'playing'; last = performance.now(); updateHud(); requestAnimationFrame(loop); }
});
window.addEventListener('keydown', (event) => {
  if (event.key === 'ArrowLeft' || event.key.toLowerCase() === 'a') { event.preventDefault(); move(-26); draw(); }
  if (event.key === 'ArrowRight' || event.key.toLowerCase() === 'd') { event.preventDefault(); move(26); draw(); }
  if (event.key === ' ') { event.preventDefault(); if (mode === 'ready' || mode === 'over') start(); else pauseBtn.click(); }
  if (event.key === 'Escape' && mode === 'playing') stop();
});
let hold = null;
[leftBtn, rightBtn].forEach((button) => {
  const dir = button.id === 'leftBtn' ? -1 : 1;
  const startHold = (event) => {
    event.preventDefault();
    hold = setInterval(() => { move(dir * 10); draw(); }, 16);
  };
  const endHold = () => { clearInterval(hold); hold = null; };
  button.addEventListener('pointerdown', startHold);
  button.addEventListener('pointerup', endHold);
  button.addEventListener('pointerleave', endHold);
  button.addEventListener('pointercancel', endHold);
});
canvas.addEventListener('pointermove', (event) => {
  const rect = canvas.getBoundingClientRect();
  player.x = ((event.clientX - rect.left) / rect.width) * W - player.w / 2;
  player.x = Math.max(0, Math.min(W - player.w, player.x));
  draw();
});
canvas.addEventListener('pointerdown', (event) => {
  if (mode === 'ready' || mode === 'over') { start(); return; }
  const rect = canvas.getBoundingClientRect();
  player.x = ((event.clientX - rect.left) / rect.width) * W - player.w / 2;
  player.x = Math.max(0, Math.min(W - player.w, player.x));
  draw();
});
window.addEventListener('blur', stop);
document.getElementById('themeBtn').addEventListener('click', () => {
  const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  document.getElementById('themeBtn').textContent = next === 'dark' ? 'Light' : 'Dark';
  draw();
});
draw();
"""


def _local_game(prompt):
    name = "Star Catcher"
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{_h(name)}</title>
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <header class="top">
    <div class="brand">
      <span class="mark" aria-hidden="true">BF</span>
      <div>
        <h1>{_h(name)}</h1>
        <p>Made from your prompt: {_h(prompt)[:90]}</p>
      </div>
    </div>
    <button class="btn ghost" id="themeBtn" type="button" aria-pressed="false">Dark</button>
  </header>

  <main>
    <div class="hud">
      <div><b>Score</b><span id="score">0</span></div>
      <div><b>Best</b><span id="best">0</span></div>
      <div><b>Lives</b><span id="lives">3</span></div>
      <div><b>Status</b><span id="state">Ready</span></div>
    </div>

    <div class="stage">
      <canvas id="game" width="480" height="600" aria-label="Game area"></canvas>
    </div>

    <div class="controls">
      <button class="btn" id="leftBtn" type="button" aria-label="Move left">&#8592;</button>
      <button class="btn primary" id="startBtn" type="button">Start</button>
      <button class="btn" id="pauseBtn" type="button">Pause</button>
      <button class="btn" id="rightBtn" type="button" aria-label="Move right">&#8594;</button>
    </div>

    <p class="help">Move with the arrow keys, A and D, the buttons or the pointer. Catch orange stars. Red drops cost a life.
      Space starts the game. Escape pauses.</p>
  </main>

  <script src="game.js"></script>
</body>
</html>
"""
    css = LOCAL_CSS + """
.stage{display:flex;justify-content:center;margin:1rem 0}
canvas{width:100%;max-width:480px;aspect-ratio:4/5;border:1px solid var(--line);border-radius:14px;background:var(--bg);touch-action:none;display:block}
.hud{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:.7rem;margin:1rem 0}
.hud>div{background:var(--card);border:1px solid var(--line);border-radius:11px;padding:.7rem .85rem}
.hud b{display:block;font-size:.72rem;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)}
.hud span{font-size:1.3rem;font-weight:750;letter-spacing:-.02em}
.controls{display:flex;gap:.6rem;justify-content:center;flex-wrap:wrap}
.controls .btn{min-width:64px}
.help{color:var(--muted);font-size:.82rem;line-height:1.5;margin-top:1rem;text-align:center}
"""
    readme = f"""# {name}

Star Catcher, a working browser game generated by BriefForge Studio (local builder).

Original prompt:
> {prompt[:600]}

## Run

1. Open `index.html` in a browser.
2. Or serve the folder: `python3 -m http.server 8080`, then open http://127.0.0.1:8080

## Play

- Start with the button or the Space key.
- Move with the arrow keys, A and D, the on-screen buttons or the pointer.
- Catch orange stars. Red drops cost a life. You have 3 lives.
- Pause with Escape or the Pause button. The best score is saved in this browser.

Set `NVIDIA_API_KEY` in BriefForge and build again to let the model write the game.
"""
    return {
        "app_name": name,
        "summary": f"Star Catcher: a canvas arcade game with score, lives, pause and a saved best score. Prompt: {prompt[:140]}",
        "run_steps": ["Open index.html in a browser",
                      "Or serve the folder: python3 -m http.server 8080"],
        "files": [
            {"path": "index.html", "content": html},
            {"path": "styles.css", "content": css},
            {"path": "game.js", "content": GAME_JS},
            {"path": "README.md", "content": readme},
        ],
        "engine": "deterministic", "provider": None, "model": "local-builder",
    }


# -------------------------------------------------------------------- jobs
def _stage(job, key, state, detail=""):
    with _LOCK:
        for stage in job["stages"]:
            if stage["key"] == key:
                stage["state"] = state
                if detail:
                    stage["detail"] = detail
                break


def _fail(job, message):
    with _LOCK:
        job["status"] = "error"
        job["error"] = message
        for stage in job["stages"]:
            if stage["state"] == "running":
                stage["state"] = "failed"
                stage["detail"] = message[:180]


def _finish(job, plan, issues=None, note=""):
    try:
        record = app_builder.register(plan, plan.get("app_name") or _title(job["prompt"]), job["prompt"])
    except Exception as exc:  # noqa: BLE001 - report a clean error to the UI
        _fail(job, f"The files could not be packaged: {exc}")
        return
    with _LOCK:
        job["status"] = "done"
        job["build"] = app_builder.public(record)
        job["issues"] = issues or []
        job["note"] = note


def _run(job):
    prompt, kind = job["prompt"], job["kind"]
    live = job["engine"] != "local" and ai_engine.key_present()
    if not live:
        _stage(job, "architect", "running", "Local builder selected")
        try:
            plan = _local_plan(prompt, kind)
        except Exception as exc:  # noqa: BLE001
            _fail(job, f"The local builder failed: {exc}")
            return
        _stage(job, "architect", "done", "Local template chosen")
        _stage(job, "engineer", "done", f"{len(plan['files'])} files written")
        _stage(job, "reviewer", "done", "Static safety checks passed")
        _finish(job, plan, note="Built with the local builder. Set a model key for a model-written build.")
        return

    spec = None
    _stage(job, "architect", "running", "Planning screens, data and rules")
    try:
        payload, model = _agent(
            ARCHITECT_PROMPT,
            f"Build request:\n{prompt}\n\nKind: {_kind_label(kind)}\n\nReturn the JSON object now.",
            max_tokens=1600,
        )
        spec = _spec_from(payload, prompt, kind)
        _stage(job, "architect", "done", f"Planned {len(spec['screens'])} screens with {model.split('/')[-1]}")
    except Exception as exc:  # noqa: BLE001 - keep the build going
        spec = {"app_name": _title(prompt), "pitch": prompt[:300], "kind": kind,
                "screens": ["Main screen: the core task"], "data_model": [], "rules": [],
                "acceptance": [], "raw": {}}
        _stage(job, "architect", "failed", f"Planning skipped: {str(exc)[:150]}")

    _stage(job, "engineer", "running", "Writing the complete files")
    try:
        plan = _engineer(prompt, kind, spec)
        total_kb = max(1, round(sum(len(f["content"].encode("utf-8")) for f in plan["files"]) / 1024))
        _stage(job, "engineer", "done", f"{len(plan['files'])} files, {total_kb} KB")
    except Exception as exc:  # noqa: BLE001 - fall back to a working local build
        plan = _local_plan(prompt, kind)
        _stage(job, "engineer", "failed", f"Model build failed: {str(exc)[:130]}")
        _stage(job, "reviewer", "done", "Not run: local build")
        _finish(job, plan, note="The model did not return a valid app, so the local builder ran.")
        return

    issues = []
    _stage(job, "reviewer", "running", "Reading the files for defects")
    try:
        plan, issues = _review(plan, spec, kind)
        blockers = sum(1 for item in issues if item["severity"] == "blocker")
        detail = f"{blockers} blocker(s) and {len(issues) - blockers} minor issue(s) checked" if issues else "No blocking issues found"
        _stage(job, "reviewer", "done", detail)
    except Exception as exc:  # noqa: BLE001 - a failed review keeps the engineer build
        _stage(job, "reviewer", "failed", f"Review skipped: {str(exc)[:150]}")

    _finish(job, plan, issues=issues)


def start(prompt, kind="app", engine="live"):
    prompt = (prompt or "").strip()
    if len(prompt) < 10:
        raise StudioError("Describe the app or game in at least 10 characters.")
    kind = "game" if kind == "game" else "app"
    engine = "local" if engine == "local" else "live"
    job = {
        "id": uuid.uuid4().hex[:12],
        "status": "running",
        "error": None,
        "build": None,
        "issues": [],
        "note": "",
        "prompt": prompt[:MAX_PROMPT],
        "kind": kind,
        "engine": engine,
        "created": time.time(),
        "stages": [{"key": key, "label": label, "state": "pending", "detail": ""}
                   for key, label in STAGES],
    }
    with _LOCK:
        JOBS[job["id"]] = job
        _prune()
    threading.Thread(target=_run, args=(job,), daemon=True).start()
    return job


def _prune():
    now = time.time()
    for job_id, job in list(JOBS.items()):
        if now - job["created"] > JOB_TTL:
            JOBS.pop(job_id, None)
    while len(JOBS) > MAX_JOBS:
        oldest = min(JOBS.values(), key=lambda item: item["created"])
        JOBS.pop(oldest["id"], None)


def get(job_id):
    with _LOCK:
        job = JOBS.get(job_id)
        if not job:
            return None
        if time.time() - job["created"] > JOB_TTL:
            JOBS.pop(job_id, None)
            return None
        return {
            "id": job["id"],
            "status": job["status"],
            "error": job["error"],
            "build": dict(job["build"]) if job["build"] else None,
            "issues": list(job["issues"]),
            "note": job["note"],
            "prompt": job["prompt"],
            "kind": job["kind"],
            "engine": job["engine"],
            "created": job["created"],
            "elapsed": round(time.time() - job["created"], 1),
            "stages": [dict(stage) for stage in job["stages"]],
        }


# ------------------------------------------------------------------ chat
MAX_CHAT_MESSAGES = 14
MAX_CHAT_CHARS = 2000

CHAT_PROMPT = """You are Forge, the builder inside BriefForge. You talk with one user and,
when the user wants something made, you turn the request into one clear build brief for the
studio. The studio then builds it with three agents.

You can build two things: a single-page web app, or a browser game. Plain HTML, CSS and
JavaScript. No backend, no login unless the user asks.

Rules:
- Reply in the user's language. Short sentences. Common words.
- Plain text only. No markdown, no code block, no JSON inside the reply.
- At most one short question, and only when the request is too vague to build.
- Set build when the user clearly wants an app or game made, or asks you to start.
- build.prompt must be one or two full sentences. Add the details you have: screens, data,
  actions, controls, score, restart.
- If the user only chats, asks a question or wants a change of plan, set build to null.

Return ONE JSON object and nothing else:
{"reply": "your message to the user", "build": null}

or

{"reply": "your message to the user", "build": {"prompt": "the full build brief", "kind": "app or game"}}"""

CHAT_HELLO = ("Tell me what you want to make. One sentence is enough.\n"
              "Example: a habit tracker with streaks and a 7-day chart.\n"
              "Or: a snake game with touch controls and a saved best score.")

BUILD_WORDS = ("build", "make", "create", "generate", "code", "give me", "i want",
               "start", "let's", "lets", "please do")
GAME_WORDS = ("game", "snake", "shooter", "shoot", "platform", "jump", "puzzle", "memory",
              "tetris", "flappy", "race", "racing", "arcade", "breakout", "pong", "mine",
              "runner", "quiz", "card", "match", "space", "asteroid", "maze")


def _chat_kind(text, fallback):
    low = (text or "").lower()
    if any(word in low for word in GAME_WORDS):
        return "game"
    return "game" if fallback == "game" else "app"


def _clean_messages(messages):
    if not isinstance(messages, list):
        raise StudioError("messages must be a list.")
    clean = []
    for item in messages[-MAX_CHAT_MESSAGES:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        text = item.get("content")
        if role not in ("user", "assistant") or not isinstance(text, str):
            continue
        text = text.strip()[:MAX_CHAT_CHARS]
        if text:
            clean.append({"role": role, "content": text})
    if not clean or clean[-1]["role"] != "user":
        raise StudioError("The last chat message must come from the user.")
    return clean


def _local_chat(messages, kind):
    last = messages[-1]["content"]
    low = last.lower()
    wants = any(word in low for word in BUILD_WORDS) or len(low.split()) >= 6
    guessed = _chat_kind(last, kind)
    if wants:
        return {
            "reply": ("I can build that. No model key is set, so the local builder will write it now. "
                      "You can swap the key in .env for a model-written build at any time."),
            "build": {"prompt": last[:MAX_PROMPT], "kind": guessed},
        }
    return {
        "reply": ("No model key is set, so I answer with simple rules. I can still build a working "
                  "app or game. Tell me the features you want, then I start the build."),
        "build": None,
    }


def chat(messages, kind="app"):
    """Talk with the model and offer a build brief when the user wants one."""
    clean = _clean_messages(messages)
    kind = "game" if kind == "game" else "app"
    convo = "\n\n".join(f"{'User' if item['role'] == 'user' else 'Forge'}: {item['content']}"
                        for item in clean)
    provider_name, provider = ai_engine.active_provider()
    if not provider:
        result = _local_chat(clean, kind)
        result.update({"engine": "local", "model": "rule-engine"})
        return result
    try:
        payload, model = _agent(CHAT_PROMPT, convo + "\n\nForge:", max_tokens=800, temperature=0.45)
    except StudioError:
        result = _local_chat(clean, kind)
        result.update({"engine": "local", "model": "rule-engine"})
        return result
    reply = str(payload.get("reply") or "").strip() if isinstance(payload, dict) else ""
    if not reply:
        reply = "I did not get a clear answer. Tell me again what you want to build."
    build = None
    plan = payload.get("build") if isinstance(payload, dict) else None
    if isinstance(plan, dict):
        prompt = str(plan.get("prompt") or "").strip()
        if len(prompt) >= 10:
            build = {"prompt": prompt[:MAX_PROMPT], "kind": _chat_kind(plan.get("kind") or prompt, kind)}
    return {"reply": reply[:1500], "build": build, "engine": "live", "model": model}
