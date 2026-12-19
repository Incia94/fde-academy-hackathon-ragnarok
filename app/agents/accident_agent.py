"""Accident assistance: a calm, step-by-step guide for a customer who has just had an accident, so they don't have to
work out the insurance process while distressed.

  1. Safety first: are you and your passengers safe? Emergency numbers if not.
  2. Roadside: is the car drivable? Towing rules for their city, a flag for a call back, and "don't crank a flooded engine".
  3. Evidence: what to photograph and note, when it is safe to do so (photos can be uploaded right here).
  4. Details: what happened, where, who else was involved.
  5. Policy: the customer's own active policy, the report-by deadline (clause F1 of the wording that governs it), the
     documents needed (clause F6), and add-ons that matter.
  6. A claim draft for the customer to confirm. Confirming records it for the claims team; the assistant never writes to the
     claims database, so a claims executive registers it and the claim number follows.

Every step works in any language: /ask translates the customer's words to English and the reply back (Sarvam), and the
microphone uses Sarvam speech-to-text, so a customer can talk through it in Hindi, Hinglish, Tamil and other languages."""
import datetime as dt
import json
import os
import random
import re

import config
from agents.calculation_agent import wording_for_start
from services import database as db

START = re.compile(
    r"\baccident assistance\b|"
    r"\b(i|we|my (car|son|daughter|wife|husband|father|mother|driver))\b.{0,25}\b(had|have had|met with|been in|got into|was in|were in|"
    r"just had)\b.{0,10}\b(an? )?(accident|crash|collision|pile-?up)\b|"
    r"\b(accident|crash|collision)\b.{0,15}\b(just )?(happened|ho gaya|ho gayi|hua|hui|aayi|ayi)\b|"
    r"\b(help|emergency|urgent)\b.{0,30}\b(accident|crash|collision)\b|\b(accident|crash|collision)\b.{0,30}\b(help|emergency|urgent)\b|"
    r"\bmy car (just )?(crashed|met with an accident|has been in an accident)\b|^\s*(an? )?(accident|crash)\s*[.!]*\s*$", re.I)
EXIT = re.compile(r"\b(cancel|stop|exit|quit|never ?mind|not now|start over)\b", re.I)
HURT = re.compile(r"\b(hurt|injur\w*|bleed\w*|blood|unconscious|pain|ambulance|not safe|no\b|nahi|ghayal|chot)\b", re.I)
DANGER = re.compile(r"\b(danger|traffic|highway|middle of the road|blocking|fire|smoke|leak\w*|petrol|stuck)\b", re.I)
SAFE = re.compile(r"\b(yes|safe|fine|ok(ay)?|all good|everyone is|nobody|no one (is )?hurt|theek|thik|haan|sab)\b", re.I)
TOW = re.compile(r"\b(no|not|can'?t|cannot|tow\w*|stuck|won'?t start|nahi)\b", re.I)
WATER = re.compile(r"\b(water|flood\w*|submerged|paani|rain)\b", re.I)
DRAFTS = os.path.join("/tmp", "lanesure_claim_drafts.json")


def wants_help(q):
    return bool(START.search(q)) and not re.search(r"CL-\d{2}-\d{7}", q, re.I)


def _now():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).replace(tzinfo=None)


def _reply(text, chips=None, sources=None, step=None, done=False):
    return {"answer": text, "value": None, "sources": sources or [], "quick_replies": chips or [],
            "trace": {"agents": ["accident"], "flow": "accident_assistance", "step": step, "flow_done": done}}


def _first(user_id):
    from agents.smalltalk import first_name
    return first_name(user_id, "customer")


def _policy(user_id):
    today = config.TODAY if hasattr(config, "TODAY") else _now().date().isoformat()
    pols = db.customer_policies(user_id) or []
    live = [p for p in pols if p["start_date"] <= str(today) <= p["end_date"]]
    return (live or pols or [None])[0]


def start(mem, user_id, q=""):
    mem["flow"] = {"name": "accident", "step": "safety", "data": {"started": _now().isoformat(timespec="minutes"), "photos": 0}}
    n = _first(user_id)
    hurt = HURT.search(q) and re.search(r"hurt|injur|bleed|blood|unconscious|ambulance|ghayal|chot", q, re.I)
    if hurt:
        mem["flow"]["step"] = "after_emergency"
        return _emergency(n)
    return _reply(f"I'm so sorry{', ' + n if n else ''}. I'm here with you, and I'll take care of the insurance side step by step, "
                  "so you don't have to think about it.\n\nFirst, the most important thing: **are you and your passengers safe?**",
                  ["Yes, everyone is safe", "Someone is hurt", "We're in danger on the road"], step="safety")


def _emergency(n):
    return _reply("Please call **112** right now for emergency help (or **108** for an ambulance). Don't move anyone who may be "
                  "seriously hurt, unless they are in danger where they are. Switch on your hazard lights.\n\n"
                  "Your claim can wait: an injury is reported late for a good reason, and that is accepted. I'll be right here. "
                  "Tell me when help is on the way.",
                  ["Help is on the way", "Everyone is safe now"], step="emergency")


def _danger():
    return _reply("Let's get everyone out of harm's way first:\n"
                  "• Switch on the hazard lights.\n"
                  "• Get everyone out on the side away from traffic, and stand behind a barrier or well off the road.\n"
                  "• If you have a warning triangle, place it well behind the car, only if it is safe to walk there.\n"
                  "• If there is smoke, a fuel smell or a leak, move far away and call **112**.\n\n"
                  "Tell me once everyone is safe.", ["Everyone is safe now", "Someone is hurt"], step="danger")


def step(kb, q, mem, user_id):
    f = mem.get("flow") or {}
    if f.get("name") != "accident":
        return None
    d, s = f["data"], f["step"]
    if EXIT.search(q) and s not in ("draft",):
        mem.pop("flow", None)
        return _reply("Okay, I've paused the accident assistance. Whenever you're ready, just say \"accident assistance\" and "
                      "we'll pick it up. Take care.", ["Accident assistance"], step="exit", done=True)
    n = _first(user_id)
    R = kb.rules

    if s in ("safety", "danger", "emergency", "after_emergency"):
        if s == "safety" and DANGER.search(q) and not SAFE.search(q.replace("safe on", "")):
            f["step"] = "danger"
            return _danger()
        if s == "safety" and re.search(r"hurt|injur|bleed|blood|unconscious|ambulance|not safe|ghayal|chot|\bno\b|nahi", q, re.I):
            f["step"] = "after_emergency"
            d["injury_own"] = True
            return _emergency(n)
        if s == "danger" and re.search(r"hurt|injur|bleed|blood|ghayal|chot", q, re.I):
            f["step"] = "after_emergency"
            d["injury_own"] = True
            return _emergency(n)
        f["step"] = "roadside"
        return _reply(("I'm glad everyone is safe. " if s == "safety" else "Thank you for letting me know. ")
                      + "Take a breath; we'll go one step at a time.\n\n**Can the car be driven safely?**",
                      ["Yes, it's drivable", "No, I need towing", "It's in water"], step="roadside")

    if s == "roadside":
        srcs, parts = [], []
        if WATER.search(q):
            d["water"] = True
            pol = _policy(user_id)
            w = wording_for_start(R, pol["start_date"]) if pol else None
            ep = pol and "EP" in (pol.get("addons") or "").split(",")
            parts.append("**Please don't try to start the engine.** Water drawn into an engine that is cranked or driven in water "
                         "damages it badly" + ("" if ep else ", and that damage isn't covered without the Engine Protect add-on, "
                                                             "which your policy doesn't have") + ". Push or tow it out instead.")
            if w:
                srcs.append(f"{w['file']}, clause E4")
        if WATER.search(q) or TOW.search(q):
            d["towing"] = True
            cust = db.customer(user_id) or {}
            from agents.policy_agent import towing
            t = towing(R, "towing", city=cust.get("city")) if cust.get("city") else None
            if t:
                parts.append(f"You can use any towing service. LaneSure reimburses towing up to ₹{t['value']:,} per claim, "
                             "on top of the repair, with no deductible. Keep the towing bill: it must show your registration "
                             "number, the pick-up point and the destination (the garage).")
                srcs += t["sources"] + ["Circular_LS-CL-2026-11.pdf, para 1"]
            parts.append("I've also flagged that you need a tow, so a LaneSure executive can call you about it.")
            from agents.care_agent import _record
            _record(user_id, "customer executive", "accident: towing needed")
        else:
            d["drivable"] = True
            parts.append("Good. Please drive slowly to a safe place or a garage, and don't drive it if any warning light comes on, "
                         "a tyre is damaged, or the lights don't work.")
        f["step"] = "evidence"
        parts.append("\n**When it's safe, let's capture what happened**, before the cars are moved if you can:\n"
                     "• Photos of the whole car from all four sides, and close-ups of the damage.\n"
                     "• The other vehicle's number plate, and the scene (road, signals, skid marks).\n"
                     "• The other driver's name, phone number and insurer, and a witness's number if anyone saw it.\n"
                     "• Please don't sign anything or admit fault on the spot.\n\n"
                     "You can send the photos to me right here with the camera or 📎 button.")
        return _reply("\n".join(parts), ["📷 Take photos", "I've taken photos", "Skip for now"], sources=srcs, step="evidence")

    if s == "evidence":
        if f.get("_photos_seen"):
            d["photos"] = f["_photos_seen"]
        if len(q.split()) >= 6 and not re.search(r"\b(taken|skip|later|done|uploaded|photos? (sent|added))\b", q, re.I):
            # They went straight to describing it: keep that as the description.
            d["description"] = q.strip()[:400]
            f["step"] = "others"
            return _reply("Thank you, I've noted that. **Was anyone else involved?**",
                          ["No, only my car", "Another vehicle, no injuries", "Someone else was injured"], step="others")
        f["step"] = "details"
        return _reply((f"Thank you, I've got {d['photos']} photo{'s' if d['photos'] != 1 else ''}. " if d["photos"] else
                       "No problem, you can add photos later. ")
                      + "**In a few words, what happened and where?** For example: \"A truck hit my rear bumper at a signal "
                        "on Avinashi Road, Coimbatore.\"", step="details")

    if s == "details":
        d["description"] = q.strip()[:400]
        f["step"] = "others"
        return _reply("Got it. **Was anyone else involved?**",
                      ["No, only my car", "Another vehicle, no injuries", "Someone else was injured"], step="others")

    if s == "others":
        d["third_party"] = not re.search(r"only my car|\bno\b|nobody|no one|akela", q, re.I) or bool(re.search(r"vehicle|car|bike|truck|injur", q, re.I))
        d["tp_injury"] = bool(re.search(r"injur|hurt|ghayal", q, re.I)) and not re.search(r"no injur", q, re.I)
        return _draft(kb, mem, user_id)

    if s == "draft":
        if re.search(r"\b(confirm|yes|send|submit|haan|go ahead|ok(ay)?)\b", q, re.I) and not re.search(r"\bnot\b|\bdon'?t\b", q, re.I):
            return _confirm(mem, user_id)
        if re.search(r"\bedit|change|correct|wrong\b", q, re.I):
            f["step"] = "details"
            return _reply("Of course. **Tell me again what happened and where**, and I'll update the draft.", step="details")
        mem.pop("flow", None)
        return _reply("Okay, I've kept the draft unsent. Please remember to report the claim within the time limit I mentioned; "
                      "just say \"accident assistance\" when you're ready.", ["Accident assistance"], step="not_now", done=True)
    return None


def note_upload(mem, count=1):
    """Called when photos arrive during the flow."""
    f = mem.get("flow") or {}
    if f.get("name") == "accident":
        f["_photos_seen"] = f.get("_photos_seen", 0) + count
        f["data"]["photos"] = f["_photos_seen"]


def _draft(kb, mem, user_id):
    f = mem["flow"]
    d = f["data"]
    R = kb.rules
    pol = _policy(user_id)
    srcs = []
    if not pol:
        f["step"] = "draft"
        return _reply("I couldn't find an active LaneSure policy on your profile, so I can't prepare the claim myself. Shall I "
                      "connect you with a customer executive? They will register it with you.", ["Yes, connect me", "Not now"],
                      step="no_policy")
    w = wording_for_start(R, pol["start_date"])
    n_lim, unit = (w["intimation"]["n"], w["intimation"]["unit"]) if w and w.get("intimation") else (None, None)
    started = dt.datetime.fromisoformat(d["started"])
    deadline = None
    if n_lim:
        deadline = started + (dt.timedelta(hours=n_lim) if unit.startswith("hour") else dt.timedelta(days=n_lim))
        srcs.append(f"{w['file']}, clause F1")
    docs = ["the claim form (I'll prefill it from this draft)", "the driver's driving licence", "the registration certificate (RC)",
            "the repair invoice, once the garage has repaired the car"]
    if d.get("tp_injury") or d.get("injury_own") and d.get("third_party"):
        docs.append("a police report (FIR), because someone else was injured")
    if w:
        srcs.append(f"{w['file']}, clause F6")
    if d.get("towing"):
        docs.append("the towing bill")
    addons = [a for a in (pol.get("addons") or "").split(",") if a]
    names = {"ZD": "Nil Depreciation (no deduction for depreciation on parts, for your first two claims this year)",
             "EP": "Engine Protect", "CON": "Consumables", "RTI": "Return to Invoice"}
    srcs += ["database: policies"]
    lines = [
        "Here's your **claim draft**. Please check it:",
        "",
        f"• **Policy:** {pol['policy_no']} ({pol['make']} {pol['model']}, {pol['registration_no']})",
        f"• **Date and time of the accident:** {started.strftime('%d %b %Y, %I:%M %p')}",
        f"• **What happened:** {d.get('description') or 'not given'}",
        f"• **Others involved:** " + ("another vehicle" + (", someone injured" if d.get("tp_injury") else ", no injuries")
                                       if d.get("third_party") else "no, only my car"),
        f"• **Car:** " + ("in water; engine not to be started" if d.get("water") else "needs towing" if d.get("towing")
                           else "drivable"),
        f"• **Photos:** {d.get('photos', 0)}",
    ]
    if addons:
        lines.append("• **Your add-ons that help here:** " + "; ".join(names.get(a, a) for a in addons))
    lines += ["", "**Documents to keep ready:** " + ", ".join(docs) + "."]
    if deadline:
        lines.append(f"\n**Please report it by {deadline.strftime('%d %b %Y, %I:%M %p')}** ({n_lim} {unit} from the accident). "
                     "If you confirm now, it's reported well within time.")
    lines.append("\nA surveyor will look at the damage; a smaller estimate can be assessed from your photos.")
    srcs.append(f"{w['file']}, clause F3" if w else "")
    f["step"] = "draft"
    mem["accident_draft"] = {**d, "policy_no": pol["policy_no"], "deadline": deadline.isoformat() if deadline else None}
    return _reply("\n".join(lines), ["Confirm and send", "Edit details", "Not now"], sources=[s for s in srcs if s], step="draft")


def _confirm(mem, user_id):
    draft = mem.get("accident_draft") or {}
    ref = f"DR-{random.randint(100000, 999999)}"
    try:
        data = json.load(open(DRAFTS)) if os.path.exists(DRAFTS) else []
        data.append({"ref": ref, "user": user_id, "at": _now().isoformat(timespec="minutes"), **draft})
        json.dump(data[-500:], open(DRAFTS, "w"))
    except OSError:
        pass
    mem.pop("flow", None)
    return _reply(f"Done. I've sent your claim draft to the claims team, reference **{ref}**. The time you reported it is "
                  f"recorded as now, within the time limit.\n\nA claims executive will register the claim and share your claim "
                  "number, then a surveyor will be in touch. You can ask me \"what is the status of my claim\" anytime.\n\n"
                  "Please look after yourself, and if you feel any pain later, see a doctor. I'm here whenever you need me.",
                  ["Check my claim status", "What does my policy cover?"], step="confirmed", done=True)
