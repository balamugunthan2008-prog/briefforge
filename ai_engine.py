"""Live inference client with strict validation and deterministic fallback.

NVIDIA NIM is the primary provider. Cerebras is also supported when its key is
set. The API key never leaves the server. If the provider is missing, slow,
malformed or rate-limited, analysis falls back to the scenario library and the
rule engine.
"""
import json
import os
import re

from scenarios import PRESETS, PRESET_MAP, CAT

PROVIDERS = {
    "nvidia": {
        "label": "NVIDIA",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "key_env": "NVIDIA_API_KEY",
        "primary": "openai/gpt-oss-120b",
        "fallback": "qwen/qwen3-next-80b-a3b-instruct",
        "credits": "https://build.nvidia.com",
    },
    "cerebras": {
        "label": "Cerebras",
        "base_url": "https://api.cerebras.ai/v1",
        "key_env": "CEREBRAS_API_KEY",
        "primary": "gpt-oss-120b",
        "fallback": "qwen-3-235b-a22b-instruct-2507",
        "credits": "https://cloud.cerebras.ai",
    },
}

KEY_ENV = "NVIDIA_API_KEY"
BASE_URL = PROVIDERS["nvidia"]["base_url"]
PRIMARY_MODEL = PROVIDERS["nvidia"]["primary"]
FALLBACK_MODEL = PROVIDERS["nvidia"]["fallback"]

STATUSES = {"Confirmed", "Inferred", "Unknown"}
PRIORITIES = {"Critical (Blocker)", "Important", "Optional"}
SCOPES = {"In Scope", "Out of Scope", "TBD"}

SYSTEM_PROMPT = """You are a senior requirements analyst. Convert a vague project request into a
strict, verifiable requirement set.

Return ONE JSON object and nothing else, with this exact schema:
{
  "project_title": "short product name, max 6 words",
  "domain": "industry or product domain, max 4 words",
  "requirements": [
    {
      "category": "Users & Roles | Core Features | Business Rules | Workflows | Integrations & Payments | Constraints & Non-Functional | Scope Boundary",
      "title": "concise requirement summary, max 80 chars",
      "description": "specific, testable specification statement",
      "status": "Confirmed | Inferred | Unknown",
      "priority": "Critical (Blocker) | Important | Optional",
      "scope": "In Scope | Out of Scope | TBD",
      "confidence": 0-100,
      "source_ref": "exact quote from the request, or 'Gap identified'"
    }
  ]
}

Rules:
- Confirmed ONLY when the request explicitly states the requirement. Quote it in source_ref.
- Inferred for a reasonable deduction; source_ref must be "Inferred from request".
- Unknown for a missing decision that blocks delivery; source_ref must be "Gap identified".
- 10 to 16 requirements. At least 4 Unknown items and at least 2 Confirmed items.
- Cover users/roles, core features, business rules, workflows, payments or integrations if relevant,
  non-functional constraints and scope boundaries.
- Never invent a vendor, price or policy as Confirmed. Use Unknown instead.
- Do not add markdown, comments or trailing text."""


class EngineResult(dict):
    pass


def active_provider():
    """Return the configured live provider, NVIDIA first, or None."""
    for name in ("nvidia", "cerebras"):
        if os.environ.get(PROVIDERS[name]["key_env"]):
            return name, PROVIDERS[name]
    return None, None


def key_present():
    return active_provider()[0] is not None


def engine_status():
    name, provider = active_provider()
    if not provider:
        return {
            "mode": "deterministic",
            "provider": None,
            "provider_label": "Rule engine",
            "connected": False,
            "model": "rule-engine",
            "fallback_model": None,
            "base_url": None,
            "label": "Deterministic Fallback Mode",
            "hint": "Set NVIDIA_API_KEY in .env to turn on live inference.",
        }
    return {
        "mode": name,
        "provider": name,
        "provider_label": provider["label"],
        "connected": True,
        "model": provider["primary"],
        "fallback_model": provider["fallback"],
        "base_url": provider["base_url"],
        "label": f"{provider['label']} {provider['primary']} connected",
        "hint": "Live inference is on. Every AI statement is still validated and truth-labelled.",
    }


def _clean(value, allowed, default):
    return value if value in allowed else default


def _validate(payload):
    if not isinstance(payload, dict):
        raise ValueError("AI response is not a JSON object")
    requirements = payload.get("requirements")
    if not isinstance(requirements, list) or len(requirements) < 6:
        raise ValueError("AI response has too few requirements")
    title = str(payload.get("project_title") or "").strip()
    if not title:
        raise ValueError("AI response has no project title")
    domain = str(payload.get("domain") or "Software").strip()
    cleaned, seen = [], set()
    for raw in requirements[:18]:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("title") or "").strip()
        desc = str(raw.get("description") or "").strip()
        category = raw.get("category")
        if not name or not desc or category not in CAT.values():
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        status = _clean(raw.get("status"), STATUSES, "Unknown")
        source_ref = str(raw.get("source_ref") or "").strip()[:180] or ("Inferred from request" if status == "Inferred" else "Gap identified")
        cleaned.append({
            "category": category,
            "title": name[:90],
            "description": desc,
            "status": status,
            "priority": _clean(raw.get("priority"), PRIORITIES, "Important"),
            "scope": _clean(raw.get("scope"), SCOPES, "In Scope"),
            "source_type": "Initial Request" if status == "Confirmed" else "AI Inference",
            "source_ref": source_ref if status == "Confirmed" else source_ref,
            "confidence": max(0, min(100, int(raw.get("confidence", 60) or 60))),
        })
    if len(cleaned) < 6:
        raise ValueError("AI response failed schema validation")
    if not any(r["status"] == "Confirmed" for r in cleaned):
        raise ValueError("AI response has no confirmed requirements")
    if not any(r["status"] == "Unknown" for r in cleaned):
        raise ValueError("AI response has no unknown requirements")
    return {"title": title[:70], "domain": domain[:40], "requirements": cleaned, "engine": "live"}


def _extract_json(content):
    """Parse a JSON object even when the model wraps it in prose or fences."""
    text = (content or "").strip()
    if not text:
        raise ValueError("AI response is empty")
    text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text).strip()
    start = text.find("{")
    if start < 0:
        raise ValueError("AI response has no JSON object")
    payload, _ = json.JSONDecoder().raw_decode(text[start:])
    return payload


def _call_model(text, provider, model, json_mode=True):
    from openai import OpenAI
    client = OpenAI(api_key=os.environ[provider["key_env"]], base_url=provider["base_url"],
                    timeout=28.0, max_retries=0)
    kwargs = {
        "model": model,
        "temperature": 0.2,
        "top_p": 0.95,
        "max_tokens": 3200,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Project request:\n\"\"\"\n{text[:6000]}\n\"\"\"\n\nReturn the JSON object now."},
        ],
    }
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    response = client.chat.completions.create(**kwargs)
    message = response.choices[0].message
    content = getattr(message, "content", None) or ""
    return _extract_json(content)


def _analyze_with_provider(text):
    name, provider = active_provider()
    if not provider:
        return None
    last_error = None
    attempts = [
        (provider["primary"], True),
        (provider["primary"], False),
        (provider["fallback"], False),
    ]
    for model, json_mode in attempts:
        try:
            payload = _call_model(text, provider, model, json_mode)
            result = _validate(payload)
            result["model"] = model
            result["engine"] = "live"
            result["provider"] = name
            return result
        except Exception as exc:  # noqa: BLE001 - any failure must fall back safely
            last_error = exc
    print(f"[briefforge] {provider['label']} unavailable, using deterministic engine: {last_error}")
    return None


# ------------------------------------------------------------ deterministic
def match_preset(text):
    low = re.sub(r"\s+", " ", (text or "").lower())
    best, best_score = None, 0
    keyword_sets = {
        "canteen": ["canteen", "food", "students order", "college", "menu"],
        "clinic": ["clinic", "patient", "doctor", "appointment", "triage"],
        "fleet": ["fleet", "van", "logistics", "route", "package", "delivery"],
        "expense": ["expense", "receipt", "reimbursement", "approval", "employee"],
    }
    for preset in PRESETS:
        hits = sum(1 for kw in keyword_sets[preset["key"]] if kw in low)
        exact = preset["request"].lower() == low
        score = hits + (10 if exact else 0)
        if score > best_score:
            best, best_score = preset, score
    if best and best_score >= 2:
        return best
    return None


def _preset_result(preset):
    return {
        "title": preset["title"],
        "domain": preset["domain"],
        "requirements": [dict(r) for r in preset["requirements"]],
        "engine": "deterministic",
        "model": "rule-engine",
        "preset_key": preset["key"],
    }


DOMAIN_MAP = [
    (("canteen", "food", "restaurant", "menu"), "Food ordering"),
    (("clinic", "patient", "doctor", "health"), "Healthcare"),
    (("fleet", "van", "logistics", "delivery", "package"), "Logistics"),
    (("expense", "receipt", "reimbursement", "finance"), "Finance operations"),
    (("school", "student", "course", "learning"), "Education"),
    (("shop", "store", "ecommerce", "cart"), "Retail"),
    (("booking", "appointment", "schedule"), "Scheduling"),
    (("chat", "social", "community"), "Social"),
]


def _guess_domain(text):
    low = text.lower()
    for words, domain in DOMAIN_MAP:
        if any(w in low for w in words):
            return domain
    return "Software"


def _short_title(text, domain):
    cleaned = re.sub(r"\s+", " ", text).strip()
    first = re.split(r"(?<=[.!?])\s", cleaned)[0]
    first = first.rstrip(".!?")
    words = first.split()
    if len(words) > 7:
        first = " ".join(words[:7])
    title = first[:60]
    if len(title) < 12:
        title = f"{domain} Platform"
    return title[:70]


def _heuristic_analysis(text):
    low = text.lower()
    quote = re.sub(r"\s+", " ", text).strip()[:220]
    domain = _guess_domain(text)
    title = _short_title(text, domain)
    requirements = []

    def add(category, name, desc, status, priority, confidence, source_ref="", scope="In Scope"):
        requirements.append({
            "category": category, "title": name, "description": desc, "status": status,
            "priority": priority, "scope": scope,
            "source_type": "Initial Request" if status == "Confirmed" else "AI Inference",
            "source_ref": source_ref or ("Initial Request" if status == "Confirmed" else "Inferred from request"),
            "confidence": confidence,
        })

    add(CAT["core"], "Deliver the requested core experience",
        f"The product delivers the primary capability described in the request: “{quote[:160]}”.",
        "Confirmed", "Critical (Blocker)", 92, quote)

    if any(w in low for w in ("pay", "price", "checkout", "billing", "subscription")):
        add(CAT["int"], "Payments and financial flow",
            "Users complete payments in the product and receive a receipt. Collection, settlement and refund rules must be confirmed.",
            "Inferred", "Critical (Blocker)", 60)
    if any(w in low for w in ("order", "book", "request", "submit", "apply")):
        add(CAT["flow"], "Primary request-to-completion workflow",
            "A user can start the primary task, track its progress and receive a clear completion state.",
            "Inferred", "Critical (Blocker)", 62)
    if any(w in low for w in ("approve", "approval", "manager")):
        add(CAT["flow"], "Approval and decision workflow",
            "A reviewer can approve, reject or request changes, and the requester is notified of the decision.",
            "Inferred", "Critical (Blocker)", 64)
    if any(w in low for w in ("notify", "notification", "alert", "email", "sms")):
        add(CAT["int"], "Notifications for key events",
            "The product notifies the right people when a key event happens. The channel and timing need confirmation.",
            "Inferred", "Important", 58)

    add(CAT["users"], "User roles and permissions",
        "The product defines every user role, what each role can see and do, and who administers access.",
        "Unknown", "Critical (Blocker)", 25, "Gap identified")
    add(CAT["rules"], "Business rules and validation",
        "The product defines the rules that accept, reject or escalate a user action, including limits and required evidence.",
        "Unknown", "Critical (Blocker)", 22, "Gap identified")
    add(CAT["nfr"], "Expected scale and performance",
        "The product defines expected user count, peak load, response-time targets and availability.",
        "Unknown", "Important", 20, "Gap identified")
    add(CAT["nfr"], "Data privacy and retention",
        "The product defines what personal data is stored, who can access it and when it is deleted.",
        "Unknown", "Important", 20, "Gap identified")
    add(CAT["int"], "Third-party integrations",
        "The product defines which external systems it connects to, in which direction data flows, and what happens when they fail.",
        "Unknown", "Important", 20, "Gap identified")
    add(CAT["scope"], "Reporting and analytics",
        "The product defines whether dashboards, exports or operational reports are in the first release.",
        "Unknown", "Optional", 25, "Gap identified")
    add(CAT["core"], "Administrative console",
        "An authorised administrator can view and manage product data and user accounts.",
        "Inferred", "Important", 55)
    add(CAT["nfr"], "Audit and accountability",
        "Sensitive actions are recorded with actor, timestamp and before/after values.",
        "Inferred", "Important", 54)
    add(CAT["scope"], "Launch scope boundary",
        "The first release is limited to the confirmed capabilities; any new feature requires a scope review.",
        "Inferred", "Optional", 50)
    return {
        "title": title, "domain": domain, "requirements": requirements,
        "engine": "deterministic", "model": "rule-engine", "preset_key": None,
    }


def analyze(text):
    """Prefer live inference for real requests, keep curated demos deterministic."""
    preset = match_preset(text)
    if preset and preset["request"].strip().lower() == re.sub(r"\s+", " ", text.strip().lower()):
        return _preset_result(preset)
    result = _analyze_with_provider(text)
    if result:
        result["preset_key"] = None
        return result
    if preset:
        return _preset_result(preset)
    return _heuristic_analysis(text)
