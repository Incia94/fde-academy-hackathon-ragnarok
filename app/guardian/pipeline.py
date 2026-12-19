"""The proactive intelligence engine. Every event, real or simulated, goes through the same stages:

  ingestion -> validation -> deduplication -> risk assessment -> customer matching -> policy context retrieval ->
  action decision -> response generation -> guardrails -> notification delivery

Risk classification is deterministic (rules in telematics.py, audio.py and HAZARD_SEVERITY below). Notification text comes
from templates grounded in the customer's own policy; an LLM may rephrase it only when GUARDIAN_LLM=true, and the rephrase
is discarded if it adds a number or clause the template did not have. Severity is informational / low / moderate / high:
an ordering for attention, never a probability of damage or of a claim."""
import hashlib
import json
import logging
import os
import re
import time

from guardian import store, telematics
from guardian.weather import HAZARDS, LABEL, CITY_STATE
from services import database as db

log = logging.getLogger("lanesure.guardian")
SOURCES = ("engine_audio", "obd", "service", "telematics", "weather", "disaster")
SEVERITIES = ("informational", "low", "moderate", "high")
DEDUPE_WINDOW = {"obd": 600, "service": 24 * 3600, "engine_audio": 120, "telematics": 120, "weather": 6 * 3600, "disaster": 12 * 3600}
MAX_PER_HOUR = int(os.environ.get("GUARDIAN_MAX_PER_HOUR", "6"))
HAZARD_SEVERITY = {("heavy_rainfall", "preventive"): "moderate", ("thunderstorm", "preventive"): "moderate",
                   ("hailstorm", "preventive"): "moderate", ("flood", "preventive"): "high",
                   ("cyclone", "preventive"): "high", ("landslide", "preventive"): "high"}
WATER = {"heavy_rainfall", "flood", "cyclone"}
BANNED = re.compile(r"\b(guarantee\w*|definitely (covered|paid|approved)|will be (paid|approved|covered)|you are covered for this|"
                    r"\d{1,3}\s?% (chance|probability|likely)|probability of (a )?claim|your engine has (a|an)\b)", re.I)


class PipelineError(ValueError):
    pass


def _mask(cid):
    return (cid or "")[:3] + "***" if cid else None


def _stage(trace, name, ok=True, **info):
    trace.append({"stage": name, "ok": ok, **info})


# ------------------------------------------------------------------ main entry
def process(raw, kb=None, index=None):
    """Runs one event through the whole pipeline. Returns {event_id, status, assessment, notifications, stages}."""
    trace = []
    ev = {"id": store.new_id("EV"), "created_at": time.time(), "source": raw.get("source"), "type": raw.get("type") or "",
          "customer_id": raw.get("customer_id"), "area": raw.get("area"), "payload": raw.get("payload") or {},
          "simulated": bool(raw.get("simulated", True))}
    _stage(trace, "ingestion", event_id=ev["id"], source=ev["source"], simulated=ev["simulated"])

    # validation
    try:
        _validate(ev)
    except (PipelineError, ValueError) as e:
        _stage(trace, "validation", False, error=str(e))
        return {"event_id": ev["id"], "status": "invalid", "error": str(e), "notifications": [], "stages": trace}
    _stage(trace, "validation")

    # deduplication
    key = raw.get("dedupe_key") or _dedupe_key(ev)
    ev["dedupe_key"] = key
    dup = store.recent_event(key, DEDUPE_WINDOW.get(ev["source"], 600))
    if dup:
        _stage(trace, "deduplication", False, duplicate_of=dup["id"])
        return {"event_id": dup["id"], "status": "duplicate", "notifications": [], "stages": trace}
    _stage(trace, "deduplication")

    # risk assessment
    a = assess(ev)
    ev["assessment"] = a
    _stage(trace, "risk_assessment", severity=a["severity"], classification=a["classification"], notify=a["notify"])

    # customer matching
    targets, skipped = match(ev)
    _stage(trace, "customer_matching", matched=len(targets), skipped=skipped)
    store.save_event({**ev, "status": "processed" if (targets or not a["notify"]) else "skipped"})
    log.info(json.dumps({"event": "guardian_event", "id": ev["id"], "source": ev["source"], "customer": _mask(ev["customer_id"]),
                         "severity": a["severity"], "class": a["classification"], "simulated": ev["simulated"]}))
    if not a["notify"] or not targets:
        _stage(trace, "action_decision", decision="no_notification",
               reason="below notification threshold" if not a["notify"] else "no consenting customer matched")
        return {"event_id": ev["id"], "status": "processed", "assessment": a, "notifications": [], "skipped": skipped,
                "stages": trace}

    made = []
    for cid in targets:
        ctx = policy_context(kb, index, cid, ev)
        _stage(trace, "policy_context", customer=_mask(cid), policy=ctx.get("policy_no"), citations=len(ctx["citations"]))
        decision = decide(ev, ctx)
        _stage(trace, "action_decision", decision="notify", actions=decision["actions"], escalate=decision["escalate"])
        n = generate(ev, ctx, decision)
        _stage(trace, "response_generation", llm=n.pop("_llm", False))
        n, notes = guard(n)
        _stage(trace, "guardrails", rewrites=notes)
        delivered = deliver(n, ev)
        _stage(trace, "notification_delivery", ok=delivered["stored"], **delivered)
        if delivered["stored"]:
            made.append(n["id"])
    return {"event_id": ev["id"], "status": "processed", "assessment": a, "notifications": made, "skipped": skipped,
            "stages": trace}


# ------------------------------------------------------------------ stages
def _validate(ev):
    if ev["source"] not in SOURCES:
        raise PipelineError(f"Unknown event source. Use one of {list(SOURCES)}.")
    p = ev["payload"]
    if not isinstance(p, dict):
        raise PipelineError("payload must be an object.")
    if ev["source"] in ("engine_audio", "obd", "service", "telematics") and not ev["customer_id"]:
        raise PipelineError("A vehicle event needs the customer it belongs to.")
    if ev["source"] == "engine_audio":
        if p.get("result") not in ("normal", "anomaly", "insufficient"):
            raise PipelineError("engine_audio events carry an EngineSense result.")
    elif ev["source"] in ("obd", "service"):
        if p.get("result") not in ("ok", "attention", "inspection", "service_due", "insufficient"):
            raise PipelineError(f"{ev['source']} events carry an EngineGuard result.")
    elif ev["source"] == "telematics":
        p["readings"] = telematics.validate(p.get("readings"))
    else:
        if p.get("hazard") not in HAZARDS:
            raise PipelineError(f"Unknown hazard. Use one of {list(HAZARDS)}.")
        if p.get("phase") not in ("preventive", "post_event"):
            raise PipelineError("phase must be preventive or post_event.")
        if not (ev["area"] or ev["customer_id"]):
            raise PipelineError("A weather or disaster event needs an area or a customer.")
    if ev["customer_id"] and not _customer(ev["customer_id"]):
        raise PipelineError("Unknown customer.")


def _customer(cid):
    c = db.customer(cid)
    if c:
        return c
    try:
        from services import alerts
        return alerts._signup_profile(cid)
    except Exception:
        return None


def _dedupe_key(ev):
    p = ev["payload"]
    if ev["source"] == "telematics":
        r = p["readings"]
        basis = [round(r[0]["t"], 1), round(r[-1]["t"], 1), round(max(abs(x["ax"]) for x in r), 2), len(r), p.get("scenario")]
    elif ev["source"] == "engine_audio":
        basis = [p.get("sha1"), p.get("result")]
    elif ev["source"] in ("obd", "service"):
        basis = [p.get("result"), sorted(f["signal"] for f in p.get("findings", []))]
    else:
        basis = [p.get("hazard"), p.get("phase"), p.get("key") or p.get("title")]
    raw = json.dumps([ev["source"], ev["customer_id"] or ev["area"], basis], default=str)
    return hashlib.sha1(raw.encode()).hexdigest()[:20]


def assess(ev):
    p, s = ev["payload"], ev["source"]
    if s == "engine_audio":
        if p["result"] == "anomaly":
            return {"classification": "engine_acoustic_anomaly", "severity": "moderate", "notify": True,
                    "signal": f"anomaly index {p.get('anomaly_index')} against a threshold of {p.get('threshold')}",
                    "details": p.get("notes", [])}
        return {"classification": f"engine_{p['result']}", "severity": "informational", "notify": False,
                "signal": p.get("label"), "details": p.get("notes", [])}
    if s in ("obd", "service"):
        notify = p["result"] in ("inspection", "service_due", "attention") and s == "obd" or p["result"] == "service_due"
        return {"classification": f"{s}_{p['result']}", "severity": p.get("severity", "low"), "notify": notify,
                "signal": "; ".join(f["signal"] for f in p.get("findings", [])) or p["result"]}
    if s == "telematics":
        c = telematics.classify(p["readings"])
        sev, notify = {"possible_collision": ("high", True), "pothole_impact": ("low", True),
                       "hard_braking": ("informational", False), "normal": ("informational", False)}[c["class"]]
        return {"classification": c["class"], "label": c["label"], "severity": sev, "notify": notify,
                "signal": "; ".join(c["reasons"]), "signals": c["signals"]}
    h, ph = p["hazard"], p["phase"]
    sev = "high" if ph == "post_event" else HAZARD_SEVERITY.get((h, ph), "moderate")
    return {"classification": f"{h}_{ph}", "severity": sev, "notify": True,
            "signal": f"{p.get('title')} ({p.get('provider', 'feed')})"}


def match(ev):
    """Vehicle events go to their owner. Area events go to customers whose registered vehicle location is in the area
    and who have given location consent. Returns (customer_ids, skipped reasons)."""
    skipped = []
    if ev["customer_id"]:
        cid = ev["customer_id"]
        if ev["source"] in ("weather", "disaster") and not store.consents(cid)["location"]:
            return [], [{"customer": _mask(cid), "reason": "no location consent"}]
        if ev["source"] in ("weather", "disaster"):
            city = (_customer(cid) or {}).get("city")
            area = ev["area"] or city
            if area and city and area.lower() not in (city.lower(), CITY_STATE.get(city, "").lower()):
                return [], [{"customer": _mask(cid), "reason": "registered location is outside the alert area"}]
        return [cid], skipped
    area = (ev["area"] or "").lower()
    out = []
    for cid in store.consenting("location"):
        city = (_customer(cid) or {}).get("city") or ""
        if area and area in (city.lower(), CITY_STATE.get(city, "").lower()):
            out.append(cid)
    return out, skipped


def _policy(cid):
    pols = db.customer_policies(cid) or []
    from agents.policy_agent import today
    t = str(today())
    live = [p for p in pols if p["start_date"] <= t <= p["end_date"]]
    return (live or [None])[0]


def policy_context(kb, index, cid, ev):
    """The customer's active policy and the clauses that bear on this event, each one checked to exist in the corpus."""
    pol = _policy(cid)
    ctx = {"customer_id": cid, "policy_no": None, "vehicle": None, "citations": [], "facts": {}, "rag": []}
    if not pol:
        ctx["missing_policy"] = True
        return ctx
    from agents.calculation_agent import wording_for_start, compulsory_deductible
    R = kb.rules
    w = wording_for_start(R, pol["start_date"])
    addons = {a for a in (pol.get("addons") or "").split(",") if a}
    ded, _ = compulsory_deductible(w, pol["engine_cc"])
    ctx.update(policy_no=pol["policy_no"], vehicle=f"{pol['make']} {pol['model']} ({pol['registration_no']})",
               wording=w["file"], addons=sorted(addons),
               facts={"compulsory_deductible": ded, "voluntary_deductible": pol.get("voluntary_deductible") or 0,
                      "intimation": f"{w['intimation']['n']} {w['intimation']['unit']}" if w.get("intimation") else None,
                      "engine_protect": "EP" in addons, "idv": pol["idv"]})
    s, p = ev["source"], ev["payload"]
    if s in ("engine_audio", "obd", "service"):
        clauses, query = ["E5"], "mechanical electrical breakdown wear and tear exception"
    elif s == "telematics":
        clauses, query = ["C1", "C5", "C6", "F1", "F3"], "accident external means own damage claim intimation survey"
    else:
        h = p["hazard"]
        clauses = ["C1", "F1"] + (["E4"] if h in WATER and "EP" not in addons else [])
        query = f"{LABEL[h]} {HAZARDS[h][1] or ''} own damage cover engine water"
    have = {c.citation for c in kb.chunks}
    ctx["citations"] = [f"{w['file']}, clause {c}" for c in clauses if f"{w['file']}, clause {c}" in have]
    if index is not None:
        from guardrails.retrieval_validator import allow_for
        allow = allow_for("customer")
        try:
            hits = index.search(query, lambda c: allow(c) and c.meta.get("status") == "in_force", k=4)[0]
            ctx["rag"] = [h[0].citation for h in hits if h[0].citation in have][:4]
        except Exception:
            ctx["rag"] = []
    return ctx


def decide(ev, ctx):
    s, a, p = ev["source"], ev["assessment"], ev["payload"]
    escalate = bool(ctx.get("missing_policy"))
    if s in ("engine_audio", "obd"):
        actions = ["Find a garage", "Check engine protection cover", "Dismiss"]
        rec = "Arrange a professional inspection"
    elif s == "service":
        actions = ["Find a garage", "Dismiss"]
        rec = "Book a service"
    elif s == "telematics" and a["classification"] == "possible_collision":
        actions = ["I am safe", "I need emergency assistance", "My vehicle is damaged", "False alarm"]
        rec = "Confirm that everyone is safe"
    elif s == "telematics":
        actions = ["My vehicle is damaged", "Dismiss"]
        rec = "Check your tyres and wheels if the car pulls or vibrates"
    else:
        h = p["hazard"]
        named = HAZARDS[h][1] is not None
        escalate = escalate or not named
        if p["phase"] == "preventive":
            actions = ["Review my coverage", "Request assistance", "Dismiss"]
            rec = "Follow official advisories and move the car to safe, covered parking"
        else:
            actions = ["Review my coverage", "My vehicle was affected", "Request assistance", "Dismiss"]
            rec = "Check your vehicle when it is safe to do so"
    return {"actions": actions, "recommended_action": rec, "escalate": escalate}


def _coverage_line(ev, ctx):
    """What the policy says about this kind of event, in plain words. Only what the wording states."""
    if ctx.get("missing_policy"):
        return ("We couldn't find an active LaneSure policy for your vehicle, so we can't say what would be covered. "
                "A customer executive can help.")
    f = ctx["facts"]
    s, p = ev["source"], ev["payload"]
    if s in ("engine_audio", "obd", "service"):
        return ("Mechanical or electrical breakdown and wear and tear are not covered by your policy's own-damage cover, so "
                "an early inspection can help avoid a larger repair bill. Damage caused by an accident may be covered.")
    if s == "telematics":
        ded = f["compulsory_deductible"] + f["voluntary_deductible"]
        return (f"Accidental damage to your car is covered under your policy's own-damage cover, subject to the deductibles "
                f"(₹{ded:,} in total on your policy) and the policy's exclusions. A surveyor assesses every claim. Report "
                f"any claim within {f['intimation']}.")
    h = p["hazard"]
    peril = HAZARDS[h][1]
    if peril:
        line = (f"Your policy's own-damage cover names {peril} among the causes it covers, so damage to your car from this "
                f"may be covered, subject to the policy's terms, deductibles and a survey.")
    else:
        line = (f"Your policy wording doesn't name {LABEL[h].lower()} as a separate cause of damage, so a LaneSure executive "
                f"would need to confirm how any damage is treated.")
    if h in WATER and not f["engine_protect"]:
        line += (" Your policy doesn't include Engine Protect, so engine damage from water getting into the engine (for "
                 "example after starting or driving the car in water) would not be covered.")
    return line


def generate(ev, ctx, decision):
    s, a, p = ev["source"], ev["assessment"], ev["payload"]
    sim = ev["simulated"]
    tag = " (simulated)" if sim else ""
    if s == "obd":
        title = "Engine readings need checking"
        body = ("Your latest OBD-II readings show " + "; ".join(f["signal"] for f in p.get("findings", [])[:3]) + ". This does "
                "not confirm a mechanical fault, but a professional inspection may be appropriate.")
        src = "EngineGuard: OBD-II readings you provided"
        limits = ["Trouble codes point to an area to check, not to a specific fault.",
                  "Readings depend on the reader and on when they were taken."]
    elif s == "service":
        title = "Service due for your car"
        body = ("Based on your service history, " + "; ".join(f["signal"] for f in p.get("findings", []) if f["level"] >= 2)
                + ". A service now helps prevent breakdowns, which aren't covered by your policy.")
        src = "EngineGuard: service history you provided and LaneSure's repair records"
        limits = ["Servicing intervals vary by maker; your owner's manual has the exact schedule."]
    elif s == "engine_audio":
        title = "Unusual engine sound detected" + (" (demonstration sample)" if p.get("demo_sample") else "")
        body = (("Your recent engine recording differs from its previous baseline. " if "baseline" in (p.get("compared_with") or "")
                 else "Your recent engine recording differs from a normal engine sound. ")
                + "This does not confirm a mechanical fault, but a professional inspection may be appropriate.")
        src = "EngineSense: engine audio " + ("demonstration sample" if p.get("demo_sample") else "recording you provided")
        limits = ["This is a screening of the sound only, not a diagnosis of any specific fault.",
                  f"The recording was compared with {p.get('compared_with', 'a reference recording')}; phones, distance "
                  f"and background noise affect the result.",
                  "The anomaly index is a distance from the reference, not a probability of a fault or of a claim."]
    elif s == "telematics" and a["classification"] == "possible_collision":
        title = "Possible vehicle impact detected" + tag
        body = "A possible vehicle impact has been detected. Are you and your passengers safe?"
        src = "ImpactSense: " + ("simulated telematics readings" if sim else "telematics readings")
        limits = ["A strong jolt is not a confirmed accident: kerbs, potholes and dropped phones can cause similar readings.",
                  "LaneSure has not contacted emergency services and has not opened a claim.",
                  "This web prototype uses simulated readings; it is not a continuous crash-detection system."]
    elif s == "telematics":
        title = "Road impact noticed" + tag
        body = ("A sharp jolt was detected that looks like a pothole or road-surface impact rather than a collision. If the "
                "car pulls to one side or vibrates, have the tyres and wheels checked.")
        src = "ImpactSense: " + ("simulated telematics readings" if sim else "telematics readings")
        limits = ["Classified as a road-surface impact from the shape of the jolt; it may be wrong.",
                  "This web prototype uses simulated readings."]
    else:
        h = p["hazard"]
        city = ev["area"] or (_customer(ctx["customer_id"]) or {}).get("city", "your area")
        if p["phase"] == "preventive":
            title = f"{LABEL[h]} forecast near {city}" + tag
            body = (f"{LABEL[h]} is forecast near your registered vehicle location. Follow official safety advisories and "
                    f"take appropriate precautions to protect your vehicle.") if h != "heavy_rainfall" else \
                   ("Heavy rainfall is forecast near your registered vehicle location. Follow official safety advisories and "
                    "take appropriate precautions to protect your vehicle.")
        else:
            title = f"{LABEL[h]} reported near {city}" + tag
            body = ("A severe weather event has been reported near your registered vehicle location. Was your vehicle "
                    "affected? LaneSure can help you review your policy and understand your claim options.")
        src = f"GeoGuard: {p.get('provider', 'weather feed')}" + (" (simulated event)" if sim else " (live feed)")
        limits = ["Being near an affected area does not mean your vehicle was damaged, and it does not by itself make a "
                  "claim payable.",
                  "Matching uses your registered vehicle location, not the car's live position."]
    why = {"brand": "LaneSure EngineGuard" if s in ("engine_audio", "obd", "service") else
           "LaneSure ImpactSense" if s == "telematics" else "LaneSure GeoGuard",
           "badge": ("Service due" if s == "service" else "Inspection recommended") if s in ("engine_audio", "obd", "service") else None,
           "event_source": src, "detected_signal": a.get("signal"),
           "reason": _reason(ev), "policy": _coverage_line(ev, ctx), "policy_sources": ctx["citations"],
           "next_steps": _next_steps(ev, decision), "limitations": limits,
           "escalation": "A LaneSure executive should review this with you." if decision["escalate"] else None}
    n = {"id": store.new_id("NT"), "customer_id": ctx["customer_id"], "event_id": ev["id"], "title": title, "body": body,
         "severity": a["severity"], "source": s, "vehicle": ctx.get("vehicle"), "recommended_action": decision["recommended_action"],
         "actions": decision["actions"], "why": why, "simulated": sim, "live": not sim, "created_at": time.time()}
    n["_llm"] = _llm_polish(n)
    return n


def _reason(ev):
    s, a = ev["source"], ev["assessment"]
    if s == "engine_audio":
        return "The engine recording differed from a normal idling engine by more than the screening threshold."
    if s in ("obd", "service"):
        return "One or more of the readings crossed EngineGuard's screening rules."
    if s == "telematics":
        return f"The readings matched the rule for '{a.get('label', a['classification'])}': {a.get('signal')}."
    return ("An official or forecast alert covers your registered vehicle location, and you have allowed LaneSure to use "
            "that location for alerts.")


def _next_steps(ev, decision):
    s, p = ev["source"], ev["payload"]
    if s == "service":
        return ["Book a service at a garage you trust.", "Mention any recurring problems listed here."]
    if s in ("engine_audio", "obd"):
        return ["Avoid long drives until the car is checked.", "Book an inspection at a garage you trust.",
                "Ask the assistant if you are unsure what to do next."]
    if s == "telematics" and ev["assessment"]["classification"] == "possible_collision":
        return ["If anyone is hurt, call 112 (ambulance 108).", "If the car is damaged, the assistant will guide you and "
                "prepare a claim draft for you to confirm.", "If nothing happened, tap False alarm."]
    if s == "telematics":
        return ["Check the tyres and wheels for damage.", "If the car was damaged, tap My vehicle is damaged."]
    steps = ["Follow advisories from IMD, NDMA and local authorities."]
    if p["hazard"] in WATER:
        steps += ["Park on higher ground or in covered parking, away from drains and underpasses.",
                  "Never start or drive the car through standing water."]
    elif p["hazard"] in ("hailstorm", "thunderstorm", "cyclone"):
        steps += ["Park under cover, away from trees, hoardings and loose structures."]
    elif p["hazard"] == "landslide":
        steps += ["Avoid hill roads and slopes in the affected area."]
    if p["phase"] == "post_event":
        steps += ["When it is safe, check the car and take photos of any damage before moving it."]
    return steps


def _llm_polish(n):
    if os.environ.get("GUARDIAN_LLM", "false").lower() != "true":
        return False
    try:
        from llm import gateway
        if not gateway.available():
            return False
        text, _meta = gateway.complete("Rewrite this insurance notification in warm, plain English, at most 3 sentences. Do not add "
                                "facts, numbers, promises or clause references.", n["why"]["policy"])
        if text and set(re.findall(r"\d[\d,]*", text)) <= set(re.findall(r"\d[\d,]*", n["why"]["policy"])) \
                and not re.search(r"clause|section|\bE\d\b|\bC\d\b", text, re.I):
            n["why"]["policy"] = text.strip()
            return True
    except Exception:
        return False
    return False


def guard(n):
    """No promises of cover or approval, no probabilities, no diagnosis, no internal clause numbers in customer text."""
    notes = []
    for f in ("title", "body"):
        if BANNED.search(n[f]):
            notes.append(f"{f}: removed '{BANNED.search(n[f]).group()}'")
            n[f] = BANNED.sub("", n[f])
    w = n["why"]
    for f in ("policy", "reason"):
        if w.get(f) and BANNED.search(w[f]):
            notes.append(f"why.{f}: removed '{BANNED.search(w[f]).group()}'")
            w[f] = BANNED.sub("", w[f])
    try:
        from guardrails import business_rules
        chk = business_rules.check_response({"answer": n["body"] + " " + (w.get("policy") or "")}, "customer")
        if not chk.passed:
            notes.append("business_rules: " + chk.reason)
    except Exception:
        pass
    return n, notes


def deliver(n, ev):
    """Stores the notification (in-app) unless rate limited, then tries Web Push when the customer has allowed it."""
    if n["severity"] != "high" and store.count_recent(n["customer_id"], 3600) >= MAX_PER_HOUR:
        return {"stored": False, "channel": None, "reason": "rate limited"}
    store.save_notification(n)
    pushed = False
    if store.consents(n["customer_id"])["notifications"]:
        pushed = _push(n)
    call = None
    try:
        from guardian import calls
        call = calls.schedule(n, ev, _customer(n["customer_id"]))
    except Exception:
        call = None
    return {"stored": True, "channel": "in_app" + ("+push" if pushed else "") + ("+call" if call else ""),
            "notification_id": n["id"], "call": (call or {}).get("status")}


def _push(n):
    priv = os.environ.get("VAPID_PRIVATE_KEY")
    if not priv:
        return False
    try:
        from pywebpush import webpush
        subs = json.load(open("/tmp/lanesure_push_subscriptions.json")).get(n["customer_id"], [])
        for sub in subs:
            webpush(sub, json.dumps({"title": n["title"], "body": n["body"][:180], "tag": n["id"]}), vapid_private_key=priv,
                    vapid_claims={"sub": os.environ.get("VAPID_SUBJECT", "mailto:claims@lanesure.example")})
        return bool(subs)
    except Exception:
        return False
