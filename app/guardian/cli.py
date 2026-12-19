"""Command line for LaneSure Guardian alerts: send a bad-weather or flood alert through the real event pipeline, list
notifications and automated calls, and place calls that are due.

Run from the repository root:

  # a flood warning (before) for everyone in Pune who allowed location alerts
  python app/guardian/cli.py alert --city Pune --hazard flood --phase preventive

  # flooding has happened: post-event alert + automated check-in call to each matched customer
  python app/guardian/cli.py alert --city Pune --hazard flood --phase post_event

  # bad weather for one customer (and allow location alerts for them first, for a demo)
  python app/guardian/cli.py alert --customer CU-10027 --hazard thunderstorm --consent

  python app/guardian/cli.py notifications --customer CU-10027
  python app/guardian/cli.py calls
  python app/guardian/cli.py calls-due          # place queued calls whose time has come
  python app/guardian/cli.py reset --customer CU-10027

Hazards: heavy_rainfall, flood, hailstorm, cyclone, landslide, thunderstorm. Phases: preventive (warning) or post_event.
Alerts made here are marked simulated unless --live is given (for an operator relaying a real official warning)."""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("DENSE_ENABLED", "false")


def main(argv=None):
    ap = argparse.ArgumentParser(description="LaneSure Guardian alerts")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("alert", help="send a weather or flood alert through the pipeline")
    a.add_argument("--city", help="registered city to alert (e.g. Pune)")
    a.add_argument("--customer", help="alert one customer instead of a whole city")
    a.add_argument("--hazard", default="flood", choices=["heavy_rainfall", "flood", "hailstorm", "cyclone", "landslide", "thunderstorm"])
    a.add_argument("--phase", default="preventive", choices=["preventive", "post_event"])
    a.add_argument("--consent", action="store_true", help="grant location consent to --customer first (demo only)")
    a.add_argument("--live", action="store_true", help="mark as a real official alert relayed by an operator")
    a.add_argument("--title", help="custom title, e.g. the official warning text")
    n = sub.add_parser("notifications")
    n.add_argument("--customer", required=True)
    c = sub.add_parser("calls")
    c.add_argument("--customer")
    sub.add_parser("calls-due")
    r = sub.add_parser("reset")
    r.add_argument("--customer", required=True)
    args = ap.parse_args(argv)

    from guardian import calls, pipeline, store, weather
    if args.cmd == "alert":
        if not (args.city or args.customer):
            ap.error("give --city or --customer")
        from services import database as db
        city = args.city
        if args.customer:
            cust = db.customer(args.customer) or pipeline._customer(args.customer)
            if not cust:
                ap.error(f"unknown customer {args.customer}")
            city = city or cust.get("city")
            if args.consent:
                store.set_consent(args.customer, "location", True)
        a_ = weather.mock_alert(city, args.hazard, args.phase)
        if args.live:
            a_.update(live=True, simulated=False, provider="Operator relay", title=a_["title"].replace(" (simulated)", ""))
        if args.title:
            a_["title"] = args.title
        a_["key"] = a_["key"] + f"-{args.customer or 'all'}"
        from ingestion import kb as kb_mod
        kb = kb_mod.build()
        try:  # the retrieval index only adds supporting citations; alerts work without it
            from retrieval.index import HybridIndex
            index = HybridIndex(kb.chunks)
        except Exception:
            index = None
        ev = {"source": "disaster" if args.phase == "post_event" else "weather", "type": args.hazard, "area": city,
              "customer_id": args.customer, "simulated": not args.live, "payload": a_}
        res = pipeline.process(ev, kb, index)
        print(json.dumps({"event_id": res["event_id"], "status": res["status"], "notifications": res["notifications"],
                          "skipped": res.get("skipped", []),
                          "delivery": [s for s in res["stages"] if s["stage"] == "notification_delivery"]}, indent=1))
        if res["status"] == "processed" and not res["notifications"]:
            print("No notification: no customer in that area has allowed location alerts. Use --customer ... --consent for a demo.")
        return 0
    if args.cmd == "notifications":
        for x in store.notifications(args.customer):
            print(f"{x['id']}  {x['severity']:<13} {'SIM ' if x['simulated'] else 'LIVE'} {x['status']:<15} {x['title']}")
        return 0
    if args.cmd == "calls":
        for x in calls.all_calls(args.customer):
            print(f"{x['id']}  {x['customer_id']}  to {x['to']}  at {x['scheduled_for']}  [{x['status']}]\n    {x['script']}")
        return 0
    if args.cmd == "calls-due":
        print("placed:", calls.due())
        return 0
    if args.cmd == "reset":
        store.reset(args.customer)
        print("cleared notifications and events for", args.customer)
        return 0


if __name__ == "__main__":
    sys.exit(main())
