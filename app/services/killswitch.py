"""Kill switch. One switch, one meaning: pause everything. A Claims Executive or a Claims Manager (or an admin holding
ADMIN_TOKEN) turns it on with a reason, and off again; there are no partial options in the app.

"Everything" (INCLUDES below): every question to the assistant from customers and staff, in chat and through POST /ask;
photo and document uploads; voice in and out (Sarvam speech-to-text, read-aloud); calls to external AI models (language,
vision and translation); proactive alerts, trip assistance and push notifications. The switch itself, sign-in and the
status page keep working, so staff can see the pause and lift it. Nothing in the database changes either way.

The finer scopes remain for operators only, through the API or the environment variable, with a reason. Every change is written to the audit log. The environment variable KILL_SWITCH (e.g. "all" or
"llm,voice") engages scopes at start-up and cannot be lifted from the UI: that is the hard stop for an incident.

Scopes: all (every /ask, upload and voice call), customers (customer-facing answers only; staff keep working),
llm (no calls to external language models; deterministic answers continue), voice, uploads, alerts."""
import json
import os
import time

SCOPES = ("all", "customers", "llm", "voice", "uploads", "alerts")
ROLES = ("claims_executive", "claims_manager")
INCLUDES = [
    "Every question to the assistant, from customers and staff, in the chat and through the /ask API",
    "Photo and document uploads",
    "Voice: speaking to the assistant and having answers read aloud",
    "Calls to external AI models, including translation and photo analysis",
    "Proactive alerts, road-trip assistance and push notifications, and LaneSure Guardian (engine sound checks, impact "
    "alerts, weather and disaster alerts, and the demo simulator)",
]
PATH = os.path.join("/tmp", "lanesure_killswitch.json")
MESSAGE = ("LaneSure AI is paused for a short while for safety checks. Please call the helpline (8 AM to 10 PM, every "
           "day) or try again later. Your claims are not affected.")


def _env_scopes():
    return {s.strip() for s in os.environ.get("KILL_SWITCH", "").split(",") if s.strip() in SCOPES}


def state():
    try:
        st = json.load(open(PATH))
    except Exception:
        st = {"scopes": [], "reason": "", "by": None, "at": None, "history": []}
    env = _env_scopes()
    st["env_scopes"] = sorted(env)
    st["active"] = sorted(set(st.get("scopes", [])) | env)
    return st


def set_state(scopes, reason, by):
    st = state()
    scopes = sorted({s for s in scopes if s in SCOPES})
    entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "by": by, "scopes": scopes, "reason": (reason or "")[:300]}
    hist = (st.get("history") or [])[-49:] + [entry]
    new = {"scopes": scopes, "reason": entry["reason"], "by": by, "at": entry["at"], "history": hist}
    try:
        json.dump(new, open(PATH, "w"))
    except OSError:
        pass
    from guardrails.audit_logger import _log
    _log.info(json.dumps({"event": "kill_switch", **entry}))
    return state()


def blocked(scope, role=None):
    act = set(state()["active"])
    if "all" in act:
        return True
    if scope == "ask" and role == "customer" and "customers" in act:
        return True
    return scope in act
