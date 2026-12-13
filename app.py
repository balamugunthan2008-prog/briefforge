"""BriefForge API server — Flask, CORS, rate limiting, structured errors."""
import json
import os
import threading
import time
import uuid
from collections import defaultdict, deque
from functools import wraps

from flask import Flask, jsonify, request, send_file, send_from_directory
from flask_cors import CORS
from werkzeug.exceptions import HTTPException

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_dotenv(path):
    """Read KEY=VALUE pairs from .env without overriding real environment values."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(os.path.join(BASE_DIR, ".env"))

import ai_engine  # noqa: E402 - must load after .env
import app_builder  # noqa: E402
import app_studio  # noqa: E402
import brief_compiler  # noqa: E402
import database as db  # noqa: E402
import state_engine  # noqa: E402

STATIC_DIR = os.path.join(BASE_DIR, "static")

app = Flask(__name__, static_folder=STATIC_DIR, static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
app.json.sort_keys = False

ALLOWED_ORIGIN = (os.environ.get("BRIEFFORGE_ALLOWED_ORIGIN") or "").strip()
if ALLOWED_ORIGIN:
    CORS(app, resources={r"/api/*": {"origins": [o.strip() for o in ALLOWED_ORIGIN.split(",") if o.strip()]}})

db.init_db()
state_engine.seed_demo()


class ApiError(Exception):
    def __init__(self, message, status=400, code="bad_request"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


_hits = defaultdict(deque)
_hits_lock = threading.Lock()


def rate_limit(limit=90, window=60):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            ip = request.remote_addr or "local"
            bucket = (ip, fn.__name__)
            current = time.time()
            with _hits_lock:
                dq = _hits[bucket]
                while dq and dq[0] < current - window:
                    dq.popleft()
                if len(dq) >= limit:
                    raise ApiError("Too many requests. Wait a moment and try again.", 429, "rate_limited")
                dq.append(current)
            return fn(*args, **kwargs)
        return wrapper
    return decorator


@app.before_request
def guard_cross_origin():
    """Block browser state changes from other origins (CSRF guard)."""
    if request.method not in ("POST", "PATCH", "DELETE") or not request.path.startswith("/api/"):
        return None
    origin = request.headers.get("Origin")
    if not origin:
        return None
    allowed = {request.host_url.rstrip("/")}
    if ALLOWED_ORIGIN:
        allowed.update(o.strip().rstrip("/") for o in ALLOWED_ORIGIN.split(",") if o.strip())
    if origin.rstrip("/") not in allowed:
        raise ApiError("Cross-origin request blocked.", 403, "origin_blocked")
    return None


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    # Generated previews are framed by this same origin; everything else is not.
    response.headers["X-Frame-Options"] = "SAMEORIGIN" if request.path.startswith("/api/builds/") else "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; font-src 'self' data:; base-uri 'self'; form-action 'self'"
    )
    return response


@app.errorhandler(ApiError)
def handle_api_error(exc):
    return jsonify({"error": {"code": exc.code, "message": exc.message}}), exc.status


@app.errorhandler(404)
def handle_404(_exc):
    if request.path.startswith("/api/"):
        return jsonify({"error": {"code": "not_found", "message": "Endpoint not found."}}), 404
    return send_from_directory(STATIC_DIR, "index.html")


@app.errorhandler(405)
def handle_405(_exc):
    return jsonify({"error": {"code": "method_not_allowed", "message": "Method not allowed."}}), 405


@app.errorhandler(413)
def handle_413(_exc):
    return jsonify({"error": {"code": "payload_too_large", "message": "Payload is too large."}}), 413


@app.errorhandler(Exception)
def handle_unexpected(exc):
    if isinstance(exc, ApiError):
        return handle_api_error(exc)
    if isinstance(exc, HTTPException):
        return jsonify({"error": {"code": "http_error", "message": exc.description}}), exc.code
    app.logger.exception("Unhandled error: %s", exc)
    if request.path.startswith("/api/"):
        return jsonify({"error": {"code": "internal_error", "message": "The server hit an unexpected error. Your data is safe; retry or use the deterministic mode."}}), 500
    return "Internal server error", 500


def payload():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("Request body must be a JSON object.")
    return data


def text_field(data, key, limit=None):
    value = data.get(key)
    if value is None:
        value = ""
    if not isinstance(value, (str, int, float)):
        raise ApiError(f"{key} must be text.", 400, "invalid_field")
    value = str(value).strip()
    return value[:limit] if limit else value


def text_body(data, fields, limit=4000):
    for key in fields:
        if key in data and data[key] is not None and not isinstance(data[key], (str, int, float)):
            raise ApiError(f"{key} must be text.", 400, "invalid_field")
        if isinstance(data.get(key), str) and len(data[key]) > limit:
            raise ApiError(f"{key} is too long (maximum {limit} characters).", 413, "field_too_long")
    return data


def session_or_404(session_id):
    session = db.get_session(session_id)
    if not session:
        raise ApiError("Session not found.", 404, "session_not_found")
    return session


def require_requirement(session_id, req_id):
    req = db.get_requirement(req_id)
    if not req or req["session_id"] != session_id:
        raise ApiError("Requirement not found.", 404, "requirement_not_found")
    return req


# ------------------------------------------------------------------- routes
@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/api/health")
def health():
    return jsonify({
        "status": "ok",
        "app": "BriefForge",
        "team": "BATMAN",
        "version": "1.4.0",
        "engine": ai_engine.engine_status(),
        "time": db.now(),
    })


@app.get("/api/presets")
def presets():
    return jsonify({"presets": state_engine.preset_list()})


@app.get("/api/sessions")
def list_sessions():
    return jsonify({"sessions": db.list_sessions()})


@app.post("/api/sessions")
@rate_limit(limit=12, window=60)
def create_session():
    data = payload()
    preset_key = data.get("preset_key")
    if preset_key is not None and not isinstance(preset_key, str):
        raise ApiError("preset_key must be text.", 400, "invalid_field")
    initial_request = text_field(data, "initial_request", 6000)
    if preset_key:
        from scenarios import PRESET_MAP
        preset = PRESET_MAP.get(preset_key)
        if not preset:
            raise ApiError("Unknown preset.", 404, "preset_not_found")
        initial_request = initial_request or preset["request"]
    if len(initial_request) < 10:
        raise ApiError("Describe the project in at least 10 characters, or choose a demo preset.")

    analysis = ai_engine.analyze(initial_request)
    session_id = uuid.uuid4().hex[:12]
    title = text_field(data, "title", 90) or analysis["title"][:90] or "Untitled Project"
    db.create_session(session_id, title, initial_request,
                      analysis.get("preset_key") or preset_key,
                      analysis.get("domain", "Software"),
                      analysis.get("engine", "deterministic"))
    for item in analysis["requirements"]:
        db.insert_requirement(session_id, item, "system", "Extraction from initial request")
    db.audit(session_id, "session_created",
             f"Request analysed with {analysis.get('engine', 'deterministic')} engine "
             f"({analysis.get('model', 'rule-engine')}). {len(analysis['requirements'])} requirements extracted.",
             "system")
    state_engine._refresh_stage(session_id, db.get_requirements(session_id), [])
    return jsonify(state_engine.session_view(session_id)), 201


@app.get("/api/sessions/<session_id>")
def get_session(session_id):
    session_or_404(session_id)
    return jsonify(state_engine.session_view(session_id, include_audit=True))


@app.patch("/api/sessions/<session_id>")
def patch_session(session_id):
    session_or_404(session_id)
    data = payload()
    title = text_field(data, "title", 90)
    if not title:
        raise ApiError("Title cannot be empty.")
    db.update_session_title(session_id, title[:90])
    db.audit(session_id, "session_renamed", f"Project title changed to “{title[:90]}”.", "user")
    return jsonify(state_engine.session_view(session_id))


@app.delete("/api/sessions/<session_id>")
def delete_session(session_id):
    session_or_404(session_id)
    db.delete_session(session_id)
    return jsonify({"deleted": session_id})


@app.post("/api/sessions/<session_id>/duplicate")
def duplicate_session(session_id):
    source = session_or_404(session_id)
    new_id = uuid.uuid4().hex[:12]
    db.create_session(new_id, f"{source['title']} (copy)", source["initial_request"],
                      source.get("preset_key"), source.get("domain"), source.get("engine_mode", "deterministic"))
    id_map = {}
    for item in db.get_requirements(session_id):
        clone = {k: v for k, v in item.items()
                 if k not in ("id", "session_id", "history", "code", "created_at", "updated_at")}
        clone["key"] = item.get("req_key")
        id_map[item["id"]] = db.insert_requirement(new_id, clone, "user", f"Duplicated from {session_id}")
    # Keep the interview history and any open contradiction so the copy is never stuck.
    for clar in db.get_clarifications(session_id):
        db.add_clarification(new_id, clar["question_id"], clar["question"], clar.get("why") or "",
                             clar["answer"], clar.get("option_id") or "",
                             [id_map.get(t, t) for t in (clar.get("target_ids") or [])])
    for contra in db.get_contradictions(session_id, status="Active"):
        db.create_contradiction(new_id, contra["code"], id_map.get(contra["requirement_id"]),
                                contra["statement_a"], contra["source_a"],
                                contra["statement_b"], contra["source_b"])
    db.audit(new_id, "session_duplicated", f"Created from session {session_id} with answers and open conflicts.", "user")
    state_engine._refresh_stage(new_id, db.get_requirements(new_id), db.get_contradictions(new_id))
    return jsonify(state_engine.session_view(new_id)), 201


@app.post("/api/sessions/<session_id>/intake")
@rate_limit(limit=12, window=60)
def expand_intake(session_id):
    session = session_or_404(session_id)
    data = payload()
    text = text_field(data, "text", 6000)
    if len(text) < 10:
        raise ApiError("Add at least 10 characters of new project detail.")
    analysis = ai_engine.analyze(text)
    existing = {r["title"].strip().lower() for r in db.get_requirements(session_id)}
    added = 0
    for item in analysis["requirements"]:
        if item["title"].strip().lower() in existing:
            continue
        db.insert_requirement(session_id, item, "user", "Added through intake drawer")
        added += 1
    merged = (session["initial_request"] + "\n\nAdditional detail: " + text)[:8000]
    conn = db.get_db()
    conn.execute("UPDATE sessions SET initial_request = ?, updated_at = ? WHERE id = ?", (merged, db.now(), session_id))
    conn.commit()
    conn.close()
    db.audit(session_id, "intake_expanded", f"Added {added} requirement(s) from additional client detail.", "user")
    state_engine._refresh_stage(session_id, db.get_requirements(session_id), db.get_contradictions(session_id))
    return jsonify(state_engine.session_view(session_id))


@app.get("/api/sessions/<session_id>/audit")
def audit_trail(session_id):
    session_or_404(session_id)
    return jsonify({"audit": db.get_audit(session_id), "session_id": session_id})


@app.post("/api/sessions/<session_id>/requirements")
def add_requirement(session_id):
    session_or_404(session_id)
    body = text_body(payload(), ("title", "description", "category", "priority", "status", "scope"), 2000)
    try:
        req = state_engine.add_manual_requirement(session_id, body)
    except ValueError as exc:
        raise ApiError(str(exc), 400, "invalid_requirement") from exc
    return jsonify({"requirement": req, "state": state_engine.session_view(session_id)}), 201


@app.patch("/api/sessions/<session_id>/requirements/<req_id>")
def edit_requirement(session_id, req_id):
    session_or_404(session_id)
    require_requirement(session_id, req_id)
    body = text_body(payload(), ("title", "description", "priority", "category", "status", "scope"), 2000)
    try:
        updated, conflict_id = state_engine.update_requirement(session_id, req_id, body)
    except PermissionError as exc:
        raise ApiError(str(exc), 409, "conflict_open") from exc
    except ValueError as exc:
        raise ApiError(str(exc), 400, "invalid_requirement") from exc
    message = "Requirement updated."
    if conflict_id:
        message = f"Edit conflicts with the Confirmed statement. Contradiction {conflict_id} opened; nothing was overwritten."
    return jsonify({"requirement": updated, "conflict_id": conflict_id, "message": message,
                    "state": state_engine.session_view(session_id)})


@app.post("/api/sessions/<session_id>/requirements/<req_id>/confirm")
def confirm_requirement(session_id, req_id):
    session_or_404(session_id)
    require_requirement(session_id, req_id)
    try:
        req = state_engine.confirm_inference(session_id, req_id)
    except ValueError as exc:
        raise ApiError(str(exc), 400, "invalid_state") from exc
    return jsonify({"requirement": req, "state": state_engine.session_view(session_id)})


@app.post("/api/sessions/<session_id>/requirements/<req_id>/reject")
def reject_requirement(session_id, req_id):
    session_or_404(session_id)
    require_requirement(session_id, req_id)
    try:
        req = state_engine.reject_inference(session_id, req_id)
    except ValueError as exc:
        raise ApiError(str(exc), 400, "invalid_state") from exc
    return jsonify({"requirement": req, "state": state_engine.session_view(session_id)})


@app.post("/api/sessions/<session_id>/requirements/<req_id>/scope")
def change_scope(session_id, req_id):
    session_or_404(session_id)
    require_requirement(session_id, req_id)
    data = payload()
    try:
        req = state_engine.set_scope(session_id, req_id, text_field(data, "scope", 40))
    except PermissionError as exc:
        raise ApiError(str(exc), 409, "conflict_open") from exc
    except ValueError as exc:
        raise ApiError(str(exc), 400, "invalid_scope") from exc
    return jsonify({"requirement": req, "state": state_engine.session_view(session_id)})


@app.post("/api/sessions/<session_id>/clarifications")
@rate_limit(limit=40, window=60)
def answer_clarification(session_id):
    session_or_404(session_id)
    data = payload()
    question_id = text_field(data, "question_id", 200)
    option_id = text_field(data, "option_id", 200)
    custom_text = text_field(data, "custom_text", 4000)
    if not question_id:
        raise ApiError("question_id is required.")
    if not option_id and not custom_text:
        raise ApiError("Choose an option or type a custom answer.")
    try:
        conflict_id = state_engine.answer_question(session_id, question_id, option_id, custom_text or None)
    except PermissionError as exc:
        raise ApiError(str(exc), 409, "conflict_open") from exc
    except ValueError as exc:
        raise ApiError(str(exc), 400, "invalid_answer") from exc
    view = state_engine.session_view(session_id)
    return jsonify({"conflict_id": conflict_id, "state": view})


@app.post("/api/sessions/<session_id>/clarifications/<int:clarification_id>/revise")
def revise_clarification(session_id, clarification_id):
    session_or_404(session_id)
    data = payload()
    try:
        seq = state_engine.revise_answer(session_id, clarification_id, text_field(data, "custom_text", 4000))
    except PermissionError as exc:
        raise ApiError(str(exc), 409, "conflict_open") from exc
    except ValueError as exc:
        raise ApiError(str(exc), 400, "invalid_revision") from exc
    return jsonify({"seq": seq, "state": state_engine.session_view(session_id)})


@app.post("/api/sessions/<session_id>/contradictions/<contradiction_id>/resolve")
def resolve_contradiction(session_id, contradiction_id):
    session_or_404(session_id)
    data = payload()
    try:
        resolved = state_engine.resolve_contradiction(
            session_id, contradiction_id, text_field(data, "choice", 20), text_field(data, "note", 2000))
    except (ValueError, PermissionError) as exc:
        raise ApiError(str(exc), 400, "invalid_resolution") from exc
    return jsonify({"contradiction": resolved, "state": state_engine.session_view(session_id)})


@app.get("/api/sessions/<session_id>/brief")
@rate_limit(limit=40, window=60)
def compiled_brief(session_id):
    session_or_404(session_id)
    view = state_engine.session_view(session_id)
    brief = brief_compiler.compile_brief(view)
    return jsonify(brief)


@app.get("/api/sessions/<session_id>/brief.md")
def brief_markdown_file(session_id):
    session = session_or_404(session_id)
    brief = brief_compiler.compile_brief(state_engine.session_view(session_id))
    safe = "".join(ch if ch.isalnum() else "-" for ch in session["title"].lower()).strip("-")[:50] or "brief"
    response = app.response_class(brief["markdown"], mimetype="text/markdown")
    response.headers["Content-Disposition"] = f'attachment; filename="briefforge-{safe}.md"'
    return response


@app.get("/api/sessions/<session_id>/brief.json")
def brief_json_file(session_id):
    session = session_or_404(session_id)
    brief = brief_compiler.compile_brief(state_engine.session_view(session_id))
    return jsonify(brief["spec"])


@app.post("/api/sessions/<session_id>/build")
@rate_limit(limit=4, window=300)
def build_app(session_id):
    """Generate a runnable app from the verified brief and return its download link."""
    session_or_404(session_id)
    body = payload()
    engine = text_field(body, "engine", 20) or "live"
    view = state_engine.session_view(session_id)
    try:
        record = app_builder.build(view, force=engine == "local")
    except app_builder.BuildError as exc:
        raise ApiError(str(exc), 409, "build_blocked") from exc
    db.audit(session_id, "app_built",
             f"Generated a runnable app with {len(record['files'])} file(s) using {record['engine']} "
             f"({record['model']}) at {record['readiness']['score']}% readiness.", "user")
    return jsonify({"build": app_builder.public(record)}), 201


@app.get("/api/builds/<build_id>")
def get_build(build_id):
    record = app_builder.get(build_id)
    if not record:
        raise ApiError("Build not found or expired.", 404, "build_not_found")
    return jsonify({"build": app_builder.public(record)})


@app.post("/api/studio/build")
@rate_limit(limit=6, window=300)
def studio_build():
    """Start a multi-agent build from a free prompt (app or game)."""
    body = payload()
    prompt = text_field(body, "prompt", app_studio.MAX_PROMPT)
    kind = text_field(body, "kind", 12) or "app"
    if kind not in ("app", "game"):
        raise ApiError("kind must be app or game.", 400, "invalid_kind")
    engine = text_field(body, "engine", 12) or "live"
    if engine not in ("live", "local"):
        raise ApiError("engine must be live or local.", 400, "invalid_engine")
    try:
        job = app_studio.start(prompt, kind, engine)
    except app_studio.StudioError as exc:
        raise ApiError(str(exc), 400, "invalid_prompt") from exc
    return jsonify({"job": app_studio.get(job["id"])}), 202


@app.post("/api/studio/chat")
@rate_limit(limit=40, window=60)
def studio_chat():
    """Talk with the model and get a build brief when the user wants one."""
    body = payload()
    messages = body.get("messages")
    if messages is None:
        raise ApiError("messages is required.", 400, "invalid_field")
    kind = text_field(body, "kind", 12) or "app"
    if kind not in ("app", "game"):
        raise ApiError("kind must be app or game.", 400, "invalid_kind")
    try:
        result = app_studio.chat(messages, kind)
    except app_studio.StudioError as exc:
        raise ApiError(str(exc), 400, "invalid_chat") from exc
    return jsonify(result)


@app.get("/api/studio/jobs/<job_id>")
def studio_job(job_id):
    job = app_studio.get(job_id)
    if not job:
        raise ApiError("Build job not found or expired.", 404, "job_not_found")
    return jsonify({"job": job})


@app.get("/api/builds/<build_id>/files/<path:name>")
def build_file(build_id, name):
    """Serve one generated file so the UI can show a live preview."""
    record = app_builder.get(build_id)
    if not record:
        raise ApiError("Build not found or expired.", 404, "build_not_found")
    try:
        safe = app_builder._safe_path(name)
    except app_builder.BuildError as exc:
        raise ApiError(str(exc), 400, "invalid_path") from exc
    return send_from_directory(record["folder"], safe)


@app.get("/api/builds/<build_id>/download")
def download_build(build_id):
    record = app_builder.get(build_id)
    if not record or not os.path.exists(record["zip"]):
        raise ApiError("Build not found or expired.", 404, "build_not_found")
    return send_file(record["zip"], as_attachment=True, download_name=record["zip_name"],
                     mimetype="application/zip")


if __name__ == "__main__":
    port = int(os.environ.get("PORT") or 5050)
    if port <= 0:
        port = 5050
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    print(f"BriefForge API on http://127.0.0.1:{port} · engine: {ai_engine.engine_status()['label']}")
    app.run(host="127.0.0.1", port=port, debug=debug, threaded=True)
