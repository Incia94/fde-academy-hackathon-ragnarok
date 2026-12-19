"""What happens when a customer answers a Guardian notification. Some answers just close it (I am safe, False alarm,
Dismiss); emergency assistance shows the emergency numbers (LaneSure never calls anyone automatically); the rest open a
conversation with the assistant that already knows the event, the vehicle and the policy. Nothing here submits a claim:
the accident flow ends with a claim draft the customer must confirm."""
import datetime as dt
import time

from guardian import pipeline, store

CLOSE = {"I am safe": ("safe", "I'm glad you're safe. If you notice any damage later, open this notification and tap "
                                "\"My vehicle is damaged\", and I'll help you from there."),
         "False alarm": ("false_positive", "Thanks for letting us know. I've marked this as a false alarm, which helps us "
                                           "tune ImpactSense. Drive safe!"),
         "Dismiss": ("dismissed", "Dismissed. You can find it again in your notifications.")}
EMERGENCY = ("Please call **112** now for emergency help (or **108** for an ambulance). LaneSure has not called anyone "
             "for you. Don't move anyone who may be seriously hurt, switch on your hazard lights and stay away from traffic. "
             "When everyone is safe, open this notification again and tap \"My vehicle is damaged\" if you need help with the car.")


def respond(kb, index, notif, action, user_id):
    if action not in notif["actions"]:
        raise ValueError(f"That action isn't available for this notification. Use one of {notif['actions']}.")
    ev = store.event(notif["event_id"]) or {"payload": {}, "source": notif["source"], "assessment": {}, "area": None,
                                             "created_at": notif["created_at"], "id": notif["event_id"], "simulated": True}
    if action in CLOSE:
        status, msg = CLOSE[action]
        store.respond(notif["id"], action, status)
        return {"status": status, "message": msg, "open_chat": False}
    if action == "I need emergency assistance":
        store.respond(notif["id"], action, "emergency_info")
        return {"status": "emergency_info", "message": EMERGENCY, "open_chat": False, "emergency_numbers": ["112", "108"]}
    store.respond(notif["id"], action, "in_conversation")
    conv = f"g-{notif['id']}"
    from agents.orchestrator import MEMORY
    mem = MEMORY.setdefault(conv, {})
    mem["guardian_event"] = notif["event_id"]
    ctx = pipeline.policy_context(kb, index, user_id, {**ev, "source": ev["source"], "payload": ev["payload"]}) \
        if ev.get("payload") is not None else {"citations": [], "missing_policy": True, "customer_id": user_id}
    cover = pipeline._coverage_line(ev, ctx)
    resp = _reply_for(kb, action, notif, ev, ctx, cover, mem, user_id)
    resp.setdefault("trace", {})["guardian_event"] = notif["event_id"]
    from agents import response_agent
    trace = {"request_id": "guardian", "role": "customer", "agents": ["guardian"], "guardrails": [],
             "guardian_event": notif["event_id"], "guardian_notification": notif["id"]}
    out = response_agent.finalise(resp, "customer", user_id, trace, kb, question=action)
    mem["last_answer"] = {k: out.get(k) for k in ("answer", "value", "sources", "refused", "quick_replies")}
    return {"status": "in_conversation", "open_chat": True, "conversation_id": conv, "reply": out,
            "context_label": f"{notif['title']} · {notif.get('vehicle') or ''}".strip(" ·")}


def _started(ev):
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    return dt.datetime.fromtimestamp(ev.get("created_at") or time.time(), ist).replace(tzinfo=None)


def _start_accident(mem, ev, intro, cover):
    mem["flow"] = {"name": "accident", "step": "roadside",
                   "data": {"started": _started(ev).isoformat(timespec="minutes"), "photos": 0,
                            "guardian_event": ev.get("id")}}
    return {"answer": f"{intro} {cover}\n\nLet's sort this out one step at a time. **Can the car be driven safely?**",
            "value": None, "sources": [], "quick_replies": ["Yes, it's drivable", "No, I need towing", "It's in water"],
            "trace": {"agents": ["guardian", "accident"], "flow": "accident_assistance"}}


def _reply_for(kb, action, notif, ev, ctx, cover, mem, user_id):
    src = ctx.get("citations", [])
    p = ev.get("payload") or {}
    if action == "My vehicle is damaged":
        when = _started(ev).strftime("%d %b, %I:%M %p")
        r = _start_accident(mem, ev, f"I'm sorry about this. I've noted the possible impact detected at {when}"
                                     f"{' (simulated readings)' if notif['simulated'] else ''}.", cover)
        r["sources"] = src
        return r
    if action == "My vehicle was affected":
        if p.get("hazard") in pipeline.WATER:
            from agents import flood_agent
            r = flood_agent.answer(kb, user_id)
            r["answer"] = "I'm sorry your car was caught in this. " + r["answer"].split("\n", 1)[-1].lstrip()
            return r
        return {**_start_accident(mem, ev, "I'm sorry your car was affected.", cover), "sources": src}
    if action == "Review my coverage":
        if ctx.get("missing_policy"):
            return {"answer": cover, "value": None, "sources": [], "quick_replies": ["Connect me to a customer executive"]}
        f = ctx["facts"]
        lines = [f"Here's how your policy {ctx['policy_no']} for your {ctx['vehicle']} relates to this alert:", "", cover, "",
                 f"• Report any damage within {f['intimation']}." if f.get("intimation") else "",
                 f"• You pay the first ₹{f['compulsory_deductible'] + f['voluntary_deductible']:,} of an own-damage claim "
                 "(your deductibles).",
                 "• A surveyor inspects the car before any amount is agreed, so I can't promise what would be paid.",
                 "", "If anything happens, I'll help you step by step and prepare the claim for you to confirm."]
        return {"answer": "\n".join(l for l in lines if l is not None), "value": None, "sources": src,
                "quick_replies": ["My vehicle was affected" if "My vehicle was affected" in notif["actions"] else
                                  "What does my policy cover?", "Connect me to a customer executive"]}
    if action == "Find a garage":
        from agents import claims_agent as ca
        from services import database as db
        city = (db.customer(user_id) or {}).get("city")
        if city and db.one("SELECT 1 FROM garages WHERE city = ?", city):
            r = ca.garages_in_city(kb.rules, city, "customer")
            r["answer"] = "A professional inspection is a good idea. " + r["answer"]
            r["quick_replies"] = ["Check engine protection cover", "Connect me to a customer executive"]
            return r
        return ca.ask_garage_city()
    if action == "Check engine protection cover":
        f = ctx.get("facts") or {}
        has = f.get("engine_protect")
        lines = [("You have the **Engine Protect** add-on. " if has else "Your policy **doesn't include Engine Protect**. ")
                 + "Engine Protect pays for damage to the engine caused by water getting into it, hydrostatic lock, or oil "
                   "leaking after an accident, subject to depreciation and your deductibles.",
                 "",
                 "It doesn't cover mechanical or electrical breakdown or wear and tear, which your policy excludes. So if the "
                 "inspection finds a fault from normal use, the repair is yours to pay; if the engine was damaged in an "
                 "accident or by water, tell us and we'll look at a claim."]
        if not has:
            lines += ["", "You can add Engine Protect when your policy renews."]
        return {"answer": "\n".join(lines), "value": None, "sources": ["03_Addon_Covers_Wording.pdf, clauses P1 and P2"] + src,
                "quick_replies": ["Find a garage", "Connect me to a customer executive"]}
    if action == "Request assistance":
        from agents.care_agent import _record, _phone_tail
        _record(user_id, "customer executive", f"Guardian alert {notif['id']}: {notif['title']}")
        tail = _phone_tail(user_id)
        return {"answer": "I've asked a customer executive to get in touch with you about this alert"
                          + (f" on your registered mobile number ending {tail}" if tail else "")
                          + ", during helpline hours (8 AM to 10 PM, every day). Is there anything I can help with meanwhile?",
                "value": None, "sources": [], "quick_replies": ["What does my policy cover?"]}
    # "Ask the assistant" for an engine anomaly
    return {"answer": "I listened to the recording, and it sounded different from a normal idling engine: "
                      + "; ".join(n.replace("Signals: ", "").rstrip(".") for n in p.get("notes", [])[:1]) + ". I can't tell what the cause is, "
                      "and it may be nothing serious, but it's worth having a mechanic take a look soon.\n\n" + cover
                      + "\n\nUntil then, avoid long drives, and stop if a warning light comes on or the car loses power. "
                        "Would you like a customer executive to call you?",
            "value": None, "sources": src, "quick_replies": ["Connect me to a customer executive", "What does my policy cover?"]}
