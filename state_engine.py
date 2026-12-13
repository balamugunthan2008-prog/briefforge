"""Deterministic requirement state engine for BriefForge.

Owns the truth-label state machine, readiness scoring, contradiction radar,
adaptive question selection and traceability. No AI is required here.
"""
import copy
import re
import uuid

import database as db
from scenarios import PRESET_MAP, PRESETS

WEIGHTS = {"Critical (Blocker)": 10, "Important": 6, "Optional": 3}
CREDIT = {"Confirmed": 1.0, "Inferred": 0.45, "Unknown": 0.0, "Conflicting": 0.0}
STATUSES = ["Confirmed", "Inferred", "Unknown", "Conflicting"]
PRIORITIES = ["Critical (Blocker)", "Important", "Optional"]
SCOPES = ["In Scope", "Out of Scope", "TBD"]
SOURCE_TYPES = ["Initial Request", "Clarification Answer", "AI Inference", "Conflict Resolution"]

CATEGORIES = [
    "Users & Roles",
    "Core Features",
    "Business Rules",
    "Workflows",
    "Integrations & Payments",
    "Constraints & Non-Functional",
    "Scope Boundary",
]


def _code(req_id):
    return str(req_id).split(":", 1)[-1]


def _weight(req):
    return WEIGHTS.get(req.get("priority"), 6)


def _in_scope(req):
    return req.get("scope") != "Out of Scope"


def readiness(requirements, contradictions):
    """Weighted truth-state readiness with a hard conflict gate."""
    active = [c for c in (contradictions or []) if c.get("status") == "Active"]
    live = [r for r in requirements if _in_scope(r)]
    total_weight = sum(_weight(r) for r in live)
    earned = sum(_weight(r) * CREDIT.get(r.get("status"), 0.0) for r in live)
    unknown_blockers = [r for r in live if r.get("status") == "Unknown" and r.get("priority") == "Critical (Blocker)"]
    conflicting = [r for r in live if r.get("status") == "Conflicting"]

    raw = int(round((earned / total_weight) * 100)) if total_weight else 0
    penalty = 2 * len(unknown_blockers)
    score = max(0, min(100, raw - penalty))
    gate_applied = bool(active)
    if gate_applied:
        score = min(score, 65)

    if score >= 90 and not active:
        label, tone = "Development-Ready", "ready"
    elif score >= 75:
        label, tone = "Nearly Ready", "near"
    elif score >= 40:
        label, tone = "Needs Clarification", "clarify"
    else:
        label, tone = "Draft · High Uncertainty", "draft"

    blockers = []
    for r in unknown_blockers:
        blockers.append({"id": r["id"], "code": r.get("code", _code(r["id"])), "title": r["title"], "type": "unknown_blocker",
                         "message": f"Unknown critical blocker: {r['title']}"})
    for r in conflicting:
        blockers.append({"id": r["id"], "code": r.get("code", _code(r["id"])), "title": r["title"], "type": "conflict",
                         "message": f"Unresolved contradiction: {r['title']}"})

    return {
        "score": score,
        "raw_score": raw,
        "gate_applied": gate_applied,
        "gate_cap": 65 if gate_applied else None,
        "label": label,
        "tone": tone,
        "total_weight": total_weight,
        "earned_weight": round(earned, 1),
        "penalty": penalty,
        "breakdown": {
            "confirmed": len([r for r in live if r.get("status") == "Confirmed"]),
            "inferred": len([r for r in live if r.get("status") == "Inferred"]),
            "unknown": len([r for r in live if r.get("status") == "Unknown"]),
            "conflicting": len(conflicting),
            "out_of_scope": len([r for r in requirements if not _in_scope(r)]),
            "unknown_blockers": len(unknown_blockers),
            "conflicts": len(active),
        },
        "blockers": blockers,
    }


def _session_stage(requirements, contradictions, readiness_score):
    active = [c for c in contradictions if c.get("status") == "Active"]
    if active:
        return "Conflict Review"
    if readiness_score >= 90:
        return "Development-Ready"
    if any(r.get("status") in ("Unknown", "Inferred") for r in requirements if _in_scope(r)):
        return "Interview"
    return "Brief Ready"


def _refresh_stage(session_id, requirements, contradictions, conn=None):
    score = readiness(requirements, contradictions)["score"]
    stage = _session_stage(requirements, contradictions, score)
    db.touch_session(session_id, stage=stage, conn=conn)
    return stage


def _seq(session_id):
    return len(db.get_clarifications(session_id)) + 1


def _find(requirements, req_id):
    return next((r for r in requirements if r["id"] == req_id), None)


def _answered_ids(session_id):
    """A deferred question is skipped for this pass; the requirement stays open."""
    return {c["question_id"] for c in db.get_clarifications(session_id)}


def _apply_effect(session_id, requirement, effect, source_ref, conn):
    """Apply one confirmed clarification effect with full history."""
    changes = {}
    if effect.get("status") and effect["status"] != requirement["status"]:
        changes["status"] = effect["status"]
    if effect.get("title") and effect["title"] != requirement["title"]:
        changes["title"] = effect["title"]
    if effect.get("description"):
        changes["description"] = effect["description"]
    if effect.get("scope") and effect["scope"] != requirement["scope"]:
        changes["scope"] = effect["scope"]
    if effect.get("confidence") is not None:
        changes["confidence"] = int(effect["confidence"])
    if not changes:
        return
    changes["source_type"] = "Clarification Answer"
    changes["source_ref"] = source_ref
    for field, new in changes.items():
        old = requirement.get(field)
        if field in ("title", "description", "status", "scope"):
            db.log_history(conn, session_id, requirement["id"], field, str(old), str(new), "user",
                           f"Clarification: {source_ref}")
    db.update_requirement_row(requirement["id"], changes, conn)
    requirement.update(changes)


def _create_conflict(session_id, requirement, new_statement, source_b, conn):
    total_count = len(db.get_contradictions(session_id))
    cid = f"CON-{total_count + 1:03d}"
    source_a = f"{requirement['source_type']} · {requirement['source_ref']}"
    db.create_contradiction(session_id, cid, requirement["id"], requirement["description"],
                            source_a, new_statement, source_b)
    old_status = requirement["status"]
    db.update_requirement_row(requirement["id"], {
        "status": "Conflicting",
        "source_type": "Conflict Resolution",
        "source_ref": f"Pending resolution · {cid}",
    }, conn)
    db.log_history(conn, session_id, requirement["id"], "status", old_status, "Conflicting", "system",
                   f"New statement conflicted. Contradiction {cid} opened.")
    requirement["status"] = "Conflicting"
    requirement["source_type"] = "Conflict Resolution"
    requirement["source_ref"] = f"Pending resolution · {cid}"
    db.audit(session_id, "contradiction_detected",
             f"{cid}: “{requirement['title']}” conflicts with a new statement. Readiness gated at 65%.", "system", conn)
    return cid


# ---------------------------------------------------------------- questions
def _normalize_preset_question(session, question, by_key, requirements):
    targets = [by_key[k] for k in question["resolves"] if k in by_key]
    if not targets:
        return None
    options = []
    for opt in question["options"]:
        effects = []
        for eff in opt.get("effects", []):
            target = by_key.get(eff["req"])
            if not target:
                continue
            effect = dict(eff)
            effect["req_id"] = target["id"]
            effects.append(effect)
        conflict = None
        if opt.get("conflict"):
            target = by_key.get(opt["conflict"]["req"])
            if target:
                conflict = {"req_id": target["id"], "statement": opt["conflict"]["statement"]}
        options.append({
            "id": opt["id"], "label": opt["label"], "detail": opt["detail"],
            "effects": effects, "conflict": conflict,
        })
    answered = _answered_ids(session["id"])
    in_scope_targets = [t for t in targets if _in_scope(t)]
    if not in_scope_targets:
        return None
    open_targets = [t for t in in_scope_targets if t["status"] in ("Unknown", "Inferred")]
    if not open_targets:
        return None
    if any(t["status"] == "Conflicting" for t in in_scope_targets):
        return None
    return {
        "id": question["id"], "topic": question["topic"], "text": question["text"],
        "why": question["why"], "targets": targets, "options": options,
        "answered": question["id"] in answered,
    }


def _generic_question(req):
    if req["status"] == "Conflicting" or not _in_scope(req):
        return None
    desc = req["description"]
    return {
        "id": f"gen_{req['id']}",
        "topic": req["category"],
        "text": f"How should “{req['title']}” work for this project?",
        "why": (f"This is a {req['priority'].replace(' (Blocker)', '').lower()} requirement in {req['category']} "
                f"and is still {req['status'].lower()}. Confirming it removes ambiguity from the engineering brief."),
        "targets": [req],
        "options": [
            {"id": "confirm", "label": "Confirm the proposed approach",
             "detail": "Accept the specification currently shown on the requirement card.",
             "effects": [{"req_id": req["id"], "status": "Confirmed", "confidence": 92,
                          "description": desc}], "conflict": None},
            {"id": "simplify", "label": "Simplify for release 1",
             "detail": "Ship a minimal version now and keep the full version for later.",
             "effects": [{"req_id": req["id"], "status": "Confirmed", "confidence": 84,
                          "title": req["title"],
                          "description": f"Release 1 uses a minimal implementation: {req['title'].lower()}. Advanced options are deferred to a later phase."}],
             "conflict": None},
            {"id": "exclude", "label": "Move out of scope",
             "detail": "Record an explicit scope exclusion so the brief stays honest.",
             "effects": [{"req_id": req["id"], "status": "Confirmed", "scope": "Out of Scope",
                          "confidence": 95}], "conflict": None},
            {"id": "defer", "label": "Defer — keep as an open question",
             "detail": "Leave this unresolved and list it under missing information.",
             "effects": [], "conflict": None},
        ],
        "answered": False,
    }


def build_bank(session, requirements):
    preset = PRESET_MAP.get(session.get("preset_key") or "")
    answered = _answered_ids(session["id"])
    bank = []
    if preset:
        by_key = {r["req_key"]: r for r in requirements if r.get("req_key")}
        for q in preset["questions"]:
            normalized = _normalize_preset_question(session, q, by_key, requirements)
            if normalized:
                bank.append(normalized)
        covered = set()
        for q in bank:
            if q["id"] not in answered:
                covered.update(t["id"] for t in q["targets"])
        for req in requirements:
            if req["status"] in ("Unknown", "Inferred") and _in_scope(req) and req["id"] not in covered:
                generic = _generic_question(req)
                if generic and generic["id"] not in answered:
                    bank.append(generic)
    else:
        for req in requirements:
            if req["status"] in ("Unknown", "Inferred") and _in_scope(req):
                q = _generic_question(req)
                if q:
                    bank.append(q)
    for q in bank:
        open_targets = [t for t in q["targets"] if _in_scope(t) and t["status"] in ("Unknown", "Inferred")]
        q["impact"] = sum(_weight(t) * (1 - CREDIT.get(t["status"], 0)) for t in open_targets)
        projected = copy.deepcopy(requirements)
        for target in open_targets:
            item = _find(projected, target["id"])
            if item:
                item["status"] = "Confirmed"
        projected_score = readiness(projected, [])["score"]
        current = readiness(requirements, [])["score"]
        q["estimate"] = max(1, projected_score - current) if open_targets else 0
    return bank


def next_question(session, requirements, contradictions):
    if any(c.get("status") == "Active" for c in contradictions):
        return None
    answered = _answered_ids(session["id"])
    bank = [q for q in build_bank(session, requirements) if q["id"] not in answered]
    if not bank:
        return None
    bank.sort(key=lambda q: q["impact"], reverse=True)
    return bank[0]


# ---------------------------------------------------------------- answers
def answer_question(session_id, question_id, option_id=None, custom_text=None):
    session = db.get_session(session_id)
    if not session:
        raise ValueError("Session not found")
    requirements = db.get_requirements(session_id)
    contradictions = db.get_contradictions(session_id)
    if any(c["status"] == "Active" for c in contradictions):
        raise PermissionError("Resolve the active contradiction before answering more questions.")
    bank = build_bank(session, requirements)
    question = next((q for q in bank if q["id"] == question_id), None)
    if not question:
        raise ValueError("Question is no longer active")
    seq = _seq(session_id)
    source_ref = f"Clarification #{seq}"
    conn = db.get_db()
    new_conflict = None
    try:
        if option_id == "__defer__":
            answer_text = "Deferred — no decision yet"
            option_label = "Deferred"
        elif custom_text:
            answer_text = custom_text.strip()
            if not answer_text:
                raise ValueError("Answer text is empty")
            primary = next((t for t in question["targets"] if _in_scope(t) and t["status"] in ("Unknown", "Inferred")), None)
            if primary:
                db.log_history(conn, session_id, primary["id"], "description", primary["description"],
                               answer_text, "user", f"Custom answer to {question['id']}")
                db.update_requirement_row(primary["id"], {
                    "status": "Confirmed", "description": answer_text, "confidence": 90,
                    "source_type": "Clarification Answer",
                    "source_ref": f"{source_ref}: {answer_text[:80]}",
                }, conn)
            else:
                db.insert_requirement(session_id, {
                    "category": question["topic"] if question["topic"] in CATEGORIES else CATEGORIES[1],
                    "title": question["text"].rstrip("?")[:90],
                    "description": answer_text, "status": "Confirmed",
                    "priority": "Important", "scope": "In Scope",
                    "source_type": "Clarification Answer",
                    "source_ref": f"{source_ref}: {answer_text[:80]}", "confidence": 90,
                }, "user", "Custom clarification answer", conn)
            option_label = "Custom answer"
        else:
            opt = next((o for o in question["options"] if o["id"] == option_id), None)
            if not opt:
                raise ValueError("Option not found")
            answer_text = opt["label"]
            option_label = opt["label"]
            for effect in opt["effects"]:
                target = _find(requirements, effect["req_id"])
                if target:
                    _apply_effect(session_id, target, effect, f"{source_ref}: {opt['label']}", conn)
            if opt.get("conflict"):
                target = _find(requirements, opt["conflict"]["req_id"])
                if target:
                    new_conflict = _create_conflict(session_id, target, opt["conflict"]["statement"],
                                                    f"{source_ref}: {opt['label']}", conn)
        conn.execute(
            """INSERT INTO clarifications (session_id, question_id, question, why, answer, option_id, seq, target_ids, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (session_id, question_id, question["text"], question["why"], answer_text,
             option_id or "custom", seq,
             __import__("json").dumps([t["id"] for t in question["targets"]]), db.now()),
        )
        db.audit(session_id, "clarification_answered",
                 f"Clarification #{seq} · {question['topic']} · “{option_label}”", "user", conn)
        conn.commit()
    finally:
        conn.close()

    requirements = db.get_requirements(session_id)
    contradictions = db.get_contradictions(session_id)
    _refresh_stage(session_id, requirements, contradictions)
    return new_conflict


# ---------------------------------------------------------------- requirement actions
def confirm_inference(session_id, req_id):
    req = db.get_requirement(req_id)
    if not req or req["session_id"] != session_id:
        raise ValueError("Requirement not found")
    if req["status"] != "Inferred":
        raise ValueError("Only inferred requirements can be confirmed")
    conn = db.get_db()
    try:
        db.update_requirement_row(req_id, {
            "status": "Confirmed", "confidence": 100,
            "source_type": "AI Inference", "source_ref": "User Approved Inference",
        }, conn)
        db.log_history(conn, session_id, req_id, "status", "Inferred", "Confirmed", "user",
                       "User confirmed the AI inference as fact.")
        db.audit(session_id, "requirement_confirmed",
                 f"{_code(req_id)} “{req['title']}” approved as Confirmed with source User Approved Inference.", "user", conn)
        conn.commit()
    finally:
        conn.close()
    _refresh_stage(session_id, db.get_requirements(session_id), db.get_contradictions(session_id))
    return db.get_requirement(req_id)


def _text_conflict(old, new):
    old_l, new_l = old.lower(), new.lower()
    groups = [
        (("online", "card", "upi", "prepaid", "prepay"), ("cash", "in person", "offline")),
        (("delivery", "deliver"), ("pickup", "collection at counter")),
        (("approve", "approval"), ("auto-approve", "auto approve", "no approval")),
        (("notify", "notification", "sms", "email"), ("no notification", "no automatic")),
        (("doctor", "clinician"), ("reception manages", "no doctor login")),
    ]
    for group_a, group_b in groups:
        a_old = any(w in old_l for w in group_a)
        b_new = any(w in new_l for w in group_b)
        b_old = any(w in old_l for w in group_b)
        a_new = any(w in new_l for w in group_a)
        if (a_old and b_new) or (b_old and a_new):
            return True
    return False


def update_requirement(session_id, req_id, fields, actor="user"):
    req = db.get_requirement(req_id)
    if not req or req["session_id"] != session_id:
        raise ValueError("Requirement not found")
    if req["status"] == "Conflicting":
        raise PermissionError("Resolve the active contradiction before editing this requirement")
    changes = {}
    for key in ("title", "description", "priority"):
        if key in fields and fields[key] is not None and str(fields[key]).strip():
            value = str(fields[key]).strip()
            if value != req[key]:
                changes[key] = value
    if not changes:
        return req, None

    conflict_id = None
    conn = db.get_db()
    try:
        edited_text = changes.get("description", req["description"])
        if req["status"] == "Confirmed" and "description" in changes and _text_conflict(req["description"], edited_text):
            conflict_id = _create_conflict(session_id, req, edited_text, "Edit by user", conn)
            db.audit(session_id, "edit_conflict_guard",
                     f"{_code(req_id)} was not overwritten. The earlier Confirmed statement and the edit are both preserved.", "user", conn)
        else:
            for field, value in changes.items():
                db.log_history(conn, session_id, req_id, field, str(req[field]), value, actor,
                               "Manual edit" if actor == "user" else "Updated")
            db.update_requirement_row(req_id, changes, conn)
            db.audit(session_id, "requirement_edited",
                     f"{_code(req_id)} · {', '.join(f'{k} updated' for k in changes)}.", actor, conn)
        conn.commit()
    finally:
        conn.close()
    requirements = db.get_requirements(session_id)
    _refresh_stage(session_id, requirements, db.get_contradictions(session_id))
    return db.get_requirement(req_id), conflict_id


def set_scope(session_id, req_id, scope):
    if scope not in SCOPES:
        raise ValueError("Invalid scope")
    req = db.get_requirement(req_id)
    if not req or req["session_id"] != session_id:
        raise ValueError("Requirement not found")
    if req["status"] == "Conflicting" and scope == "Out of Scope":
        raise PermissionError("Resolve the contradiction first")
    conn = db.get_db()
    try:
        db.log_history(conn, session_id, req_id, "scope", req["scope"], scope, "user", "Scope decision")
        db.update_requirement_row(req_id, {"scope": scope}, conn)
        db.audit(session_id, "scope_changed", f"{_code(req_id)} “{req['title']}” moved to {scope}.", "user", conn)
        conn.commit()
    finally:
        conn.close()
    _refresh_stage(session_id, db.get_requirements(session_id), db.get_contradictions(session_id))
    return db.get_requirement(req_id)


def reject_inference(session_id, req_id):
    req = db.get_requirement(req_id)
    if not req or req["session_id"] != session_id:
        raise ValueError("Requirement not found")
    if req["status"] != "Inferred":
        raise ValueError("Only inferred requirements can be rejected")
    conn = db.get_db()
    try:
        db.log_history(conn, session_id, req_id, "scope", req["scope"], "Out of Scope", "user",
                       "User rejected the AI inference")
        db.update_requirement_row(req_id, {"scope": "Out of Scope", "source_ref": "User Rejected Inference"}, conn)
        db.audit(session_id, "inference_rejected",
                 f"{_code(req_id)} “{req['title']}” rejected and moved out of scope.", "user", conn)
        conn.commit()
    finally:
        conn.close()
    _refresh_stage(session_id, db.get_requirements(session_id), db.get_contradictions(session_id))
    return db.get_requirement(req_id)


def add_manual_requirement(session_id, payload):
    title = (payload.get("title") or "").strip()
    description = (payload.get("description") or "").strip()
    if not title or not description:
        raise ValueError("Title and description are required")
    category = payload.get("category") if payload.get("category") in CATEGORIES else CATEGORIES[1]
    priority = payload.get("priority") if payload.get("priority") in PRIORITIES else "Important"
    status = payload.get("status") if payload.get("status") in STATUSES else "Confirmed"
    scope = payload.get("scope") if payload.get("scope") in SCOPES else "In Scope"
    conn = db.get_db()
    try:
        req_id = db.insert_requirement(session_id, {
            "category": category, "title": title, "description": description,
            "status": status, "priority": priority, "scope": scope,
            "source_type": "Clarification Answer", "source_ref": "Manual Entry by User",
            "confidence": 100 if status == "Confirmed" else 70,
        }, "user", "Requirement added manually", conn)
        db.audit(session_id, "requirement_added", f"{_code(req_id)} “{title}” added manually as {status}.", "user", conn)
        conn.commit()
    finally:
        conn.close()
    _refresh_stage(session_id, db.get_requirements(session_id), db.get_contradictions(session_id))
    return db.get_requirement(req_id)


# ---------------------------------------------------------------- contradictions
def revise_answer(session_id, clarification_id, custom_text):
    clar = next((c for c in db.get_clarifications(session_id) if c["id"] == clarification_id), None)
    if not clar:
        raise ValueError("Clarification not found")
    text = (custom_text or "").strip()
    if len(text) < 3:
        raise ValueError("The revised answer is too short")
    seq = _seq(session_id)
    requirements = db.get_requirements(session_id)
    targets = [r for r in requirements if r["id"] in (clar.get("target_ids") or [])]
    conn = db.get_db()
    try:
        primary = targets[0] if targets else None
        if primary and primary["status"] == "Conflicting":
            raise PermissionError("Resolve the active contradiction before revising this answer")
        if primary:
            if primary["status"] == "Confirmed" and primary["description"].strip() != text:
                _create_conflict(session_id, primary, text, f"Clarification #{seq}: revised answer", conn)
            else:
                db.log_history(conn, session_id, primary["id"], "description", primary["description"],
                               text, "user", f"Revised clarification #{clar['seq']}")
                db.update_requirement_row(primary["id"], {
                    "status": "Confirmed", "description": text, "confidence": 92,
                    "source_type": "Clarification Answer",
                    "source_ref": f"Clarification #{seq}: revised answer",
                }, conn)
        conn.execute(
            """INSERT INTO clarifications (session_id, question_id, question, why, answer, option_id, seq, target_ids, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (session_id, clar["question_id"], clar["question"], clar.get("why") or "", text,
             "revision", seq, __import__("json").dumps([t["id"] for t in targets]), db.now()),
        )
        db.audit(session_id, "clarification_revised",
                 f"Clarification #{clar['seq']} revised with: “{text[:140]}”", "user", conn)
        conn.commit()
    finally:
        conn.close()
    _refresh_stage(session_id, db.get_requirements(session_id), db.get_contradictions(session_id))
    return seq


def resolve_contradiction(session_id, contradiction_id, choice, note=""):
    contra = db.get_contradiction(contradiction_id)
    if not contra or contra["session_id"] != session_id:
        raise ValueError("Contradiction not found")
    if contra["status"] != "Active":
        raise ValueError("Contradiction is already resolved")
    req = db.get_requirement(contra["requirement_id"]) if contra["requirement_id"] else None
    if not req:
        raise ValueError("Linked requirement not found")

    labels = {"keep_a": "Kept Statement A", "accept_b": "Accepted Statement B", "merge": "Merged custom rule"}
    if choice not in labels:
        raise ValueError("Invalid resolution choice")
    if choice == "merge" and not (note or "").strip():
        raise ValueError("A custom rule is required for a merge")

    conn = db.get_db()
    try:
        fields = {"status": "Confirmed", "confidence": 92}
        if choice == "accept_b":
            fields["description"] = contra["statement_b"]
            fields["source_type"] = "Conflict Resolution"
            fields["source_ref"] = "Conflict resolution · Accepted Statement B"
        elif choice == "merge":
            fields["description"] = note.strip()
            fields["source_type"] = "Conflict Resolution"
            fields["source_ref"] = "Conflict resolution · Merged custom rule"
        else:
            original_source = contra["source_a"].split(" · ")[0]
            fields["source_type"] = original_source if original_source in SOURCE_TYPES else "Initial Request"
            fields["source_ref"] = contra["source_a"]
        for field in ("status", "description", "source_type", "source_ref"):
            if field in fields:
                db.log_history(conn, session_id, req["id"], field, str(req.get(field)), str(fields[field]),
                               "user", f"Contradiction {contradiction_id}: {labels[choice]}")
        db.update_requirement_row(req["id"], fields, conn)
        db.resolve_contradiction(contradiction_id, labels[choice], note.strip(), conn)
        db.audit(session_id, "contradiction_resolved",
                 f"{contradiction_id} resolved: {labels[choice]}"
                 + (f" · Rule: {note.strip()}" if choice == "merge" else ""), "user", conn)
        conn.commit()
    finally:
        conn.close()
    _refresh_stage(session_id, db.get_requirements(session_id), db.get_contradictions(session_id))
    return db.get_contradiction(contradiction_id)


# ---------------------------------------------------------------- view / seed
def traceability(session, req):
    requirements = db.get_requirements(session["id"])
    clarifications = db.get_clarifications(session["id"])
    contradiction = None
    for c in db.get_contradictions(session["id"]):
        if c["requirement_id"] == req["id"]:
            contradiction = c
            break
    linked = []
    for clar in clarifications:
        if req["id"] in (clar.get("target_ids") or []) or req["source_ref"].startswith(f"Clarification #{clar['seq']}"):
            linked.append(clar)
    return {
        "source_type": req["source_type"],
        "source_ref": req["source_ref"],
        "clarifications": linked,
        "contradiction": contradiction,
        "history": req.get("history", []),
    }


def session_view(session_id, include_audit=False):
    session = db.get_session(session_id)
    if not session:
        return None
    requirements = db.get_requirements(session_id)
    contradictions = db.get_contradictions(session_id)
    clarifications = db.get_clarifications(session_id)
    ready = readiness(requirements, contradictions)
    question = next_question(session, requirements, contradictions)
    if question:
        question.pop("impact", None)
        question.pop("answered", None)
    for req in requirements:
        req["traceability"] = traceability(session, req)
    view = {
        "session": session,
        "initial_request": session.get("initial_request", ""),
        "requirements": requirements,
        "readiness": ready,
        "contradictions": contradictions,
        "active_contradictions": [c for c in contradictions if c["status"] == "Active"],
        "clarifications": clarifications,
        "next_question": question,
        "scope": {
            "in": [{"id": r["id"], "title": r["title"], "status": r["status"]} for r in requirements if r["scope"] == "In Scope"],
            "out": [{"id": r["id"], "title": r["title"], "status": r["status"]} for r in requirements if r["scope"] == "Out of Scope"],
        },
        "categories": CATEGORIES,
        "engine": session.get("engine_mode", "deterministic"),
    }
    if include_audit:
        view["audit"] = db.get_audit(session_id)
    return view


def seed_demo():
    """Create one in-progress demo session on a fresh install."""
    if db.list_sessions():
        return
    session_id = uuid.uuid4().hex[:12]
    preset = PRESET_MAP["canteen"]
    db.create_session(session_id, preset["title"], preset["request"], preset["key"], preset["domain"], "deterministic")
    for item in preset["requirements"]:
        db.insert_requirement(session_id, {
            **item,
            "source_type": "Initial Request" if item["source_type"] == "Initial Request" else "AI Inference",
            "source_ref": "Initial Request" if item["source_type"] == "Initial Request" else "Inferred from initial request",
        }, "system", "Initial extraction from request")
    requirements = db.get_requirements(session_id)
    payment = next((r for r in requirements if r["req_key"] == "online_pay"), None)
    if payment:
        db.add_clarification(
            session_id, "q_payment", "How should students pay, and what happens when an order is cancelled?",
            "Payment method and refund rules determine the checkout design and block safe launch.",
            "Cash at the counter only", "cash", [payment["id"]])
        db.create_contradiction(
            session_id, "CON-001", payment["id"],
            payment["description"],
            "Initial Request · Students pay online at checkout",
            "Students pay cash at the counter only. The app should not take online payments.",
            "Clarification #1: Cash at the counter only")
        conn = db.get_db()
        try:
            db.update_requirement_row(payment["id"], {
                "status": "Conflicting", "source_type": "Conflict Resolution",
                "source_ref": "Pending resolution · CON-001"}, conn)
            db.log_history(conn, session_id, payment["id"], "status", "Confirmed", "Conflicting",
                           "system", "Contradiction CON-001 opened: cash-only answer conflicts with online payment.")
            db.audit(session_id, "demo_seeded",
                     "In-progress demo: canteen request extracted, one contradiction open, readiness gated at 65%.", "system", conn)
            conn.commit()
        finally:
            conn.close()
    requirements = db.get_requirements(session_id)
    _refresh_stage(session_id, requirements, db.get_contradictions(session_id))


def preset_list():
    return [{
        "key": p["key"], "title": p["title"], "blurb": p["blurb"], "request": p["request"],
        "domain": p["domain"], "requirement_count": len(p["requirements"]),
    } for p in PRESETS]
