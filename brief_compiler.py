"""Development-ready brief compiler for BriefForge.

Builds the ten-section Verified Engineering Brief from the deterministic state.
Only Confirmed requirements produce user stories.
"""
import re
from datetime import datetime, timezone

CATEGORY_ORDER = [
    "Users & Roles",
    "Core Features",
    "Business Rules",
    "Workflows",
    "Integrations & Payments",
    "Constraints & Non-Functional",
    "Scope Boundary",
]

ROLE_PATTERNS = [
    ("student", ("student", "students")),
    ("patient", ("patient", "patients")),
    ("doctor", ("doctor", "doctors", "clinician", "clinicians")),
    ("driver", ("driver", "drivers")),
    ("dispatcher", ("dispatcher", "dispatchers")),
    ("finance admin", ("finance", "finance admin")),
    ("receptionist", ("reception", "receptionist", "receptionists")),
    ("canteen staff", ("canteen staff", "counter staff", "kitchen staff")),
    ("manager", ("manager", "managers", "approver", "approvers")),
    ("employee", ("employee", "employees")),
    ("customer", ("customer", "customers")),
    ("administrator", ("administrator", "administrators", "admin", "admins")),
]

DEFAULT_ROLES = {
    "Food ordering": "student",
    "Healthcare": "patient",
    "Logistics": "dispatcher",
    "Finance operations": "employee",
    "Education": "student",
    "Retail": "customer",
}

VERBS = {
    "place", "pay", "sign", "browse", "add", "track", "manage", "update", "view", "submit",
    "upload", "book", "cancel", "receive", "choose", "approve", "assign", "notify", "create",
    "configure", "use", "have", "follow", "complete", "see", "get", "access", "record",
    "sync", "calculate", "store", "send", "process", "authenticate", "confirm", "define", "enforce",
    "keep", "know", "share", "capture", "report", "handle", "show", "allow", "let", "give",
}

PLURAL_ACTORS = {
    "students", "patients", "doctors", "drivers", "employees", "managers", "customers",
    "users", "admins", "administrators", "dispatchers", "receptionists", "owners", "members",
}

DOMAIN_GOALS = {
    "Food ordering": [
        (("notification", "reminder"), "receive a notification when the order is ready"),
        (("role", "permission", "staff"), "manage canteen orders and the menu with clear staff permissions"),
        (("privacy", "retention", "data"), "know student data is protected and deleted on schedule"),
        (("gateway", "settlement"), "pay through a secure payment gateway with daily settlement"),
        (("refund", "cancellation", "cancel"), "cancel an order and receive a clear refund"),
        (("slot", "capacity"), "book a pickup slot that the kitchen can meet"),
        (("orders/day", "order volume", "peak", "volume"), "use the app during lunch peak without delays"),
        (("tax", "gst"), "see tax-inclusive prices on the menu and receipt"),
        (("tracking", "order status", "status"), "track order status in real time"),
        (("menu", "prices"), "see the live menu with prices and availability"),
        (("fulfillment", "pickup", "delivery"), "choose pickup or delivery for the order"),
        (("online payment", "pay online", "payment", "checkout"), "pay online at checkout"),
        (("sign in", "identity", "login"), "sign in with college identity"),
    ],
    "Healthcare": [
        (("reminder", "notification"), "receive appointment reminders and queue updates"),
        (("privacy", "consent", "retention", "medical data"), "know medical data is protected and access is logged"),
        (("triage", "priority", "urgent"), "have urgent cases prioritised safely"),
        (("role", "permission"), "use the portal with the right clinical access"),
        (("no-show", "reschedule", "late"), "reschedule without losing the slot"),
        (("payment", "fee", "billing"), "pay the consultation fee securely"),
        (("ehr", "lab", "integration", "sync"), "have reports available to the doctor"),
        (("video", "remote"), "attend a video consultation"),
        (("queue", "wait"), "know the place in the doctor's queue"),
        (("scale", "branches", "appointments/day", "volume"), "use the portal during clinic peak hours"),
    ],
    "Logistics": [
        (("notification", "alert", "notify", "sms", "whatsapp", "message", "messaging"), "get an alert when the package arrives"),
        (("role", "permission"), "manage vans and routes with clear permissions"),
        (("retention", "history"), "know location history is kept for the agreed period"),
        (("driver",), "use the route and confirm each delivery on a phone"),
        (("offline", "network"), "keep working when the network drops"),
        (("proof", "signature", "photo"), "confirm each delivery with proof"),
        (("erp", "order system", "integration", "sync"), "sync delivery jobs with the order system"),
        (("scale", "vans", "fleet"), "track the whole fleet without lag"),
        (("pricing", "charge", "surcharge"), "see delivery charges before dispatch"),
        (("geofence", "arrival"), "detect arrival automatically"),
        (("map", "tracking", "location"), "see every van on a live map"),
        (("route", "dispatch"), "assign and follow efficient routes"),
    ],
    "Finance operations": [
        (("reminder", "sla", "notification"), "get a reminder when a claim is waiting for review"),
        (("audit", "history", "trail"), "trust that every claim decision is recorded"),
        (("limit", "policy", "cap"), "know which claims break company policy"),
        (("ocr", "extract", "receipt data"), "have receipt details filled in automatically"),
        (("role", "permission", "approv"), "approve the right claims and nothing more"),
        (("sso", "saml", "sign in", "login", "identity"), "sign in with the company account"),
        (("erp", "xero", "accounting", "integration", "sync"), "send approved claims to accounting"),
        (("currency",), "claim expenses in another currency"),
        (("mobile", "photo", "capture"), "capture a receipt with a phone"),
        (("scale", "volume", "employees", "claims/month"), "use the tool at company scale"),
    ],
}

CATEGORY_GOALS = {
    "Users & Roles": "have a clear definition of {title}",
    "Core Features": "use {title}",
    "Business Rules": "have the system apply {title}",
    "Workflows": "complete {title}",
    "Integrations & Payments": "rely on {title}",
    "Constraints & Non-Functional": "have confidence in {title}",
    "Scope Boundary": "keep {title} clear",
}

OUTCOMES = {
    "Users & Roles": "each person can do their job with the right access and nothing more",
    "Core Features": "the core task is completed without help from staff",
    "Business Rules": "the rules are applied the same way for every user",
    "Workflows": "the work moves forward without manual handoffs",
    "Integrations & Payments": "money and data move correctly between systems",
    "Constraints & Non-Functional": "the product stays fast, secure and reliable",
    "Scope Boundary": "the release boundary stays clear",
}


def _clean(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _role(req, default_role="user"):
    text = f"{req['title']} {req['description']}"
    if re.search(r"\b(proof of delivery|proof|signature)\b", req["title"], re.I) and re.search(r"\b(delivery|driver)\b", text, re.I):
        return "driver"
    if re.search(r"\b(geofence|arrival detection)\b", req["title"], re.I):
        return "dispatcher"
    best_role, best_position, best_length = None, 10 ** 9, 0
    for role, words in ROLE_PATTERNS:
        for word in words:
            match = re.search(r"\b" + re.escape(word) + r"\b", text, re.I)
            if not match:
                continue
            position = match.start()
            if position < best_position or (position == best_position and len(word) > best_length):
                best_role, best_position, best_length = role, position, len(word)
    if best_role:
        return best_role
    if re.search(r"\bstaff\b", text, re.I):
        return "canteen staff"
    if req["category"] == "Users & Roles" and default_role == "user":
        return "administrator"
    return default_role


def _role_phrase(role):
    if role == "canteen staff":
        return "a canteen staff member"
    if role in ("administrator", "employee"):
        return f"an {role}"
    return f"{_article(role)} {role}"


def _role_subject(role):
    return f"{role} member" if role == "canteen staff" else role


def _strip_actor(title):
    words = _clean(title).split()
    if len(words) > 1 and re.sub(r"[^a-z]", "", words[0].lower()) in PLURAL_ACTORS:
        return " ".join(words[1:])
    return " ".join(words)


def _action(req, domain=None, role=None):
    action = _clean(_strip_actor(req["title"])).rstrip(".")
    if not action:
        action = "complete the requirement"
    title_low = _clean(req["title"]).lower()
    if domain == "Logistics" and "channel" in title_low:
        return "choose how I get updates about my delivery"
    if domain == "Healthcare" and "role" in title_low:
        return {
            "receptionist": "manage appointments and check-in with clear permissions",
            "doctor": "see the right patient data with clear clinical permissions",
        }.get(role, "use the portal with the right access")
    if domain == "Logistics" and role == "customer" and re.search(r"\b(notify|notification|sms|alert|messaging)\b", title_low):
        return "get a text when the package arrives"
    first = re.sub(r"[^a-z]", "", action.split()[0].lower())
    if first in VERBS:
        return action[:1].lower() + action[1:]
    for keywords, phrase in DOMAIN_GOALS.get(domain or "", []):
        if any(keyword in title_low for keyword in keywords):
            return phrase
    template = CATEGORY_GOALS.get(req["category"], "use {title}")
    return template.format(title=action[:1].lower() + action[1:])


def _article(word):
    return "an" if word[:1].lower() in "aeiou" else "a"


def _gherkin(req, role, action):
    outcome = OUTCOMES.get(req["category"], "the requested outcome is delivered")
    subject = _role_subject(role)
    return [
        {
            "given": f"{_role_phrase(role)} is signed in with the {role} role",
            "when": f"the {subject} wants to {action}",
            "then": f"the system completes the action, shows the updated state and records it in the audit trail so {outcome}",
        },
        {
            "given": "required information is missing, invalid or not permitted for this role",
            "when": f"the {subject} tries to {action}",
            "then": "the system blocks the change, shows a specific error message and saves nothing",
        },
        {
            "given": "the action is repeated, or the connection drops during the request",
            "when": f"the {subject} retries the same action",
            "then": "the system prevents duplicate effects and confirms the final saved state",
        },
    ]


def user_stories(requirements, domain=None):
    stories = []
    default_role = DEFAULT_ROLES.get(domain or "", "user")
    confirmed = [r for r in requirements if r["status"] == "Confirmed" and r["scope"] != "Out of Scope"]
    seen = set()
    for req in confirmed:
        role = _role(req, default_role)
        action = _action(req, domain, role)
        story = {
            "id": f"US-{len(stories) + 1:02d}",
            "requirement_id": req["id"],
            "requirement_code": req.get("code", req["id"]),
            "requirement_title": _clean(req["title"]),
            "role": role,
            "action": action,
            "outcome": OUTCOMES.get(req["category"], "the requested outcome is delivered"),
            "priority": req["priority"],
            "narrative": f"As {_role_phrase(role)}, I want to {action}, so that {OUTCOMES.get(req['category'], 'the requested outcome is delivered')}.",
            "acceptance_criteria": _gherkin(req, role, action),
        }
        key = story["narrative"].lower()
        if key not in seen:
            seen.add(key)
            stories.append(story)
    return stories


def _blockers_markdown(readiness):
    if not readiness["blockers"]:
        return "No blocking issues. The readiness gate is clear."
    return "\n".join(f"- **{b['type'].replace('_', ' ').title()}** · {b.get('code', b['id'])} — {b['message']}" for b in readiness["blockers"])


def _req_line(req):
    return f"- **[{req.get('code', req['id'])}] {_clean(req['title'])}** — {_clean(req['description'])}  \n  *Source: {_clean(req['source_type'])} · {_clean(req['source_ref'])}* · Confidence {req['confidence']}%"


def _escape_table(text):
    return _clean(text).replace("|", "\\|")


def compile_brief(view):
    session = view["session"]
    requirements = view["requirements"]
    readiness = view["readiness"]
    contradictions = view.get("contradictions", [])
    clarifications = view.get("clarifications", [])
    generated = datetime.now(timezone.utc)
    in_scope = [r for r in requirements if r["scope"] == "In Scope"]
    confirmed = [r for r in in_scope if r["status"] == "Confirmed"]
    inferred = [r for r in in_scope if r["status"] == "Inferred"]
    unknown = [r for r in in_scope if r["status"] == "Unknown"]
    conflicting = [r for r in in_scope if r["status"] == "Conflicting"]
    out_of_scope = [r for r in requirements if r["scope"] == "Out of Scope"]
    stories = user_stories(requirements, session.get("domain"))

    title = _clean(session["title"])
    lines = []
    lines.append(f"# {title}")
    lines.append("")
    lines.append("**BriefForge · Verified Engineering Brief**  ")
    lines.append("Prepared by **Team BATMAN** for engineering and client sign-off.")
    lines.append("")
    lines.append(f"`Session {session['id']}` · Generated {generated.strftime('%d %b %Y, %H:%M UTC')} · Requirements {len(requirements)} · Clarifications {len(clarifications)}")
    lines.append("")
    if readiness["gate_applied"]:
        lines.append(f"> **READINESS GATE ACTIVE — capped at {readiness['gate_cap']}%.** {len([c for c in contradictions if c['status'] == 'Active'])} unresolved contradiction(s) must be resolved before this brief is treated as development-ready.")
    elif readiness["score"] < 90:
        lines.append(f"> **NOT DEVELOPMENT-READY — {readiness['score']}%.** {len(unknown)} unknown item(s) and {len(inferred)} unconfirmed assumption(s) remain. Treat this as a draft until the client signs off.")
    else:
        lines.append("> **VERIFIED · DEVELOPMENT-READY.** Critical blockers are resolved and the coverage score passed the 90% gate.")
    lines.append("")

    # 1
    lines.append("## 1. Project Overview")
    lines.append("")
    lines.append(f"**Domain:** {_clean(session.get('domain') or 'Software')}  ")
    lines.append(f"**Status:** {session.get('stage', 'Interview')}  ")
    lines.append("**Client request (verbatim):**")
    lines.append("")
    lines.append(f"> {_clean(session.get('initial_request')).replace(chr(10), '  ' + chr(10) + '> ')}")
    lines.append("")
    lines.append(f"The goal is to deliver a production-ready solution for {_clean(session['title'])}. BriefForge extracted {len(requirements)} requirements from the client input, asked targeted clarification questions and preserved the exact source of every statement. This brief separates confirmed facts from assumptions and open questions so engineering does not build on guesswork.")
    lines.append("")

    # 2
    lines.append("## 2. Readiness & Verification Summary")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| Readiness score | **{readiness['score']}%** ({readiness['label']}) |")
    lines.append(f"| Raw weighted coverage | {readiness['raw_score']}% |")
    lines.append(f"| Readiness gate | {'CAPPED AT 65% — unresolved conflict' if readiness['gate_applied'] else 'Clear'} |")
    lines.append(f"| Confirmed requirements | {readiness['breakdown']['confirmed']} |")
    lines.append(f"| Inferred assumptions | {readiness['breakdown']['inferred']} |")
    lines.append(f"| Unknown items | {readiness['breakdown']['unknown']} |")
    lines.append(f"| Unknown critical blockers | {readiness['breakdown']['unknown_blockers']} |")
    lines.append(f"| Active contradictions | {readiness['breakdown']['conflicts']} |")
    lines.append(f"| Out of scope | {readiness['breakdown']['out_of_scope']} |")
    lines.append("")
    lines.append("**Blocking issues**")
    lines.append("")
    lines.append(_blockers_markdown(readiness))
    lines.append("")

    # 3
    lines.append("## 3. Confirmed Requirements")
    lines.append("")
    if not confirmed:
        lines.append("_No requirements are confirmed yet. Answer clarification questions or confirm inferred items._")
        lines.append("")
    for category in CATEGORY_ORDER:
        group = [r for r in confirmed if r["category"] == category]
        if not group:
            continue
        lines.append(f"### {category}")
        lines.append("")
        for req in group:
            lines.append(_req_line(req))
        lines.append("")

    # 4
    lines.append("## 4. Inferred Assumptions (Unconfirmed)")
    lines.append("")
    lines.append("These statements are **not facts**. They are deductions from the request and need stakeholder sign-off.")
    lines.append("")
    if inferred:
        lines.append("| ID | Assumption | Source | Confidence | Sign-off |")
        lines.append("| --- | --- | --- | --- | --- |")
        for req in inferred:
            lines.append(f"| {req.get('code', req['id'])} | {_escape_table(req['title'])} — {_escape_table(req['description'])} | {_escape_table(req['source_ref'])} | {req['confidence']}% | Pending |")
    else:
        lines.append("_No inferred assumptions remain._")
    lines.append("")

    # 5
    lines.append("## 5. Missing Information / Open Questions")
    lines.append("")
    if unknown:
        for index, req in enumerate(unknown, 1):
            lines.append(f"{index}. **[{req.get('code', req['id'])}] {_clean(req['title'])}** — {_clean(req['description'])}  ")
            lines.append(f"   Priority: {req['priority']} · Source: {_clean(req['source_ref'])}")
    else:
        lines.append("_No unresolved Unknown items._")
    if conflicting:
        lines.append("")
        lines.append("**Conflicting items that still block readiness:**")
        for req in conflicting:
            lines.append(f"- [{req.get('code', req['id'])}] {_clean(req['title'])} — {_clean(req['description'])}")
    lines.append("")

    # 6
    lines.append("## 6. Contradiction & Resolution Log")
    lines.append("")
    if contradictions:
        lines.append("| ID | Requirement | Statement A | Statement B | Status | Resolution |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for item in contradictions:
            resolution = item.get("resolution") or "Awaiting user decision"
            lines.append(f"| {item.get('code', item['id'])} | {item.get('requirement_code') or '—'} | {_escape_table(item['statement_a'])[:220]} | {_escape_table(item['statement_b'])[:220]} | {item['status']} | {_escape_table(resolution)[:160]} |")
    else:
        lines.append("_No contradictions were detected in this session._")
    lines.append("")

    # 7
    lines.append("## 7. Scope Boundary")
    lines.append("")
    lines.append("### In Scope")
    lines.append("")
    if in_scope:
        for req in in_scope:
            lines.append(f"- [{req.get('code', req['id'])}] {_clean(req['title'])} ({req['status']})")
    else:
        lines.append("- _Nothing is explicitly in scope yet._")
    lines.append("")
    lines.append("### Out of Scope")
    lines.append("")
    if out_of_scope:
        for req in out_of_scope:
            lines.append(f"- [{req.get('code', req['id'])}] {_clean(req['title'])} — excluded by client or analyst decision")
    else:
        lines.append("- _No explicit exclusions recorded._")
    lines.append("")

    # 8
    lines.append("## 8. User Stories & Acceptance Criteria")
    lines.append("")
    lines.append("Generated **only from Confirmed, in-scope requirements**. Each story is traceable to its source requirement.")
    lines.append("")
    if stories:
        for story in stories:
            lines.append(f"### {story['id']} · [{story['requirement_code']}] {story['requirement_title']}")
            lines.append("")
            lines.append(f"**As** {_role_phrase(story['role'])}, **I want to** {story['action']}, **so that** {story['outcome']}.")
            lines.append("")
            for ac in story["acceptance_criteria"]:
                lines.append(f"- **Given** {ac['given']}, **When** {ac['when']}, **Then** {ac['then']}.")
            lines.append("")
    else:
        lines.append("_No user stories yet. Confirm at least one requirement first._")
        lines.append("")

    # 9
    lines.append("## 9. Technical & Edge-Case Considerations")
    lines.append("")
    roles = sorted({_role(r, DEFAULT_ROLES.get(session.get("domain") or "", "user")) for r in confirmed if r["category"] == "Users & Roles"}) or ["end user", "administrator"]
    lines.append(f"- **Roles and permissions:** enforce least-privilege access for {', '.join(roles)}. Every role has an explicit allow-list of actions, and permission checks run server-side.")
    integrations = [r for r in confirmed if r["category"] == "Integrations & Payments"]
    if integrations:
        lines.append(f"- **Integrations and money movement:** {len(integrations)} confirmed integration/payment requirement(s). Use idempotency keys, verify webhook signatures, reconcile settlement daily and show a clear failure state to the user.")
    else:
        lines.append("- **Integrations:** validate every external dependency early. Use timeouts, retries and a visible degraded state instead of silent failure.")
    lines.append("- **Failure states:** handle duplicate submission, timeout after a successful write, partial data, concurrent edits and notification delivery failure. Never lose a user action without a recoverable state.")
    lines.append("- **Data and audit:** record sensitive actions with actor, timestamp and before/after values. Apply parameterized queries, output encoding and least-privilege database access.")
    if unknown:
        lines.append(f"- **Open technical risks:** {len(unknown)} unresolved item(s), including {', '.join(r.get('code', r['id']) for r in unknown[:4])}. Resolve them before estimating sprint 1.")
    lines.append("- **Baseline quality:** responsive layout, keyboard navigation, visible focus states, WCAG 2.1 AA colour contrast, structured error messages and automated backup of the database.")
    lines.append("")

    # 10
    lines.append("## 10. Recommended Next Steps")
    lines.append("")
    steps = []
    if contradictions:
        steps.append("Resolve every contradiction in the Contradiction Radar and re-run the readiness check.")
    if inferred:
        steps.append(f"Get client sign-off on {len(inferred)} inferred assumption(s) listed in section 4.")
    if unknown:
        steps.append(f"Close the {len(unknown)} open item(s) in section 5, starting with critical blockers.")
    steps.extend([
        "Walk engineering through the confirmed requirements and acceptance criteria; record objections.",
        "Freeze the release-1 scope and open a change request for anything outside section 7.",
        "Estimate the confirmed stories, define sprint 1 and assign a delivery owner.",
        "Prepare test data, UAT owners and a launch checklist, including rollback.",
    ])
    for step in steps:
        lines.append(f"- [ ] {step}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(f"*Generated by BriefForge · Team BATMAN · Verification status: {readiness['label']} ({readiness['score']}%). Statements labelled Inferred or Unknown are not facts and must not be built without sign-off.*")

    markdown = "\n".join(lines)

    spec = {
        "format": "briefforge.engineering-brief.v1",
        "team": "BATMAN",
        "generated_at": generated.isoformat(timespec="seconds"),
        "session": {
            "id": session["id"],
            "title": session["title"],
            "domain": session.get("domain"),
            "stage": session.get("stage"),
            "initial_request": session.get("initial_request"),
            "engine_mode": session.get("engine_mode"),
            "created_at": session.get("created_at"),
        },
        "readiness": readiness,
        "requirements": [{
            "id": r["id"], "code": r.get("code", r["id"]), "category": r["category"], "title": r["title"],
            "description": r["description"], "status": r["status"], "priority": r["priority"],
            "scope": r["scope"], "source_type": r["source_type"], "source_ref": r["source_ref"],
            "confidence": r["confidence"],
            "history": [{"field": h["field"], "from": h["old_value"], "to": h["new_value"],
                         "actor": h["actor"], "at": h["created_at"], "note": h["note"]} for h in r.get("history", [])],
        } for r in requirements],
        "requirements_grouped": {
            cat: [r.get("code", r["id"]) for r in confirmed if r["category"] == cat] for cat in CATEGORY_ORDER
        },
        "confirmed": [r.get("code", r["id"]) for r in confirmed],
        "inferred": [r.get("code", r["id"]) for r in inferred],
        "unknown": [r.get("code", r["id"]) for r in unknown],
        "conflicting": [r.get("code", r["id"]) for r in conflicting],
        "out_of_scope": [r.get("code", r["id"]) for r in out_of_scope],
        "scope": {
            "in": [r.get("code", r["id"]) for r in in_scope],
            "out": [r.get("code", r["id"]) for r in out_of_scope],
        },
        "contradictions": contradictions,
        "clarifications": [{
            "seq": c["seq"], "question": c["question"], "answer": c["answer"],
            "at": c["created_at"], "target_ids": c.get("target_ids", []),
        } for c in clarifications],
        "user_stories": stories,
        "technical_considerations": {
            "roles": roles,
            "integration_requirement_ids": [r.get("code", r["id"]) for r in integrations],
            "open_risk_ids": [r.get("code", r["id"]) for r in unknown],
        },
        "next_steps": steps,
    }
    return {"markdown": markdown, "spec": spec, "readiness": readiness}
