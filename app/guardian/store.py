"""Guardian's own state: events, notifications, consents and engine baselines.

The LaneSure claims database stays read-only (the assistant never changes it), so Guardian keeps its records in a separate
SQLite file, GUARDIAN_DB (default /tmp/lanesure_guardian.db; set it to a persistent volume in production). The schema is
created and upgraded by the numbered migrations below, which run on first use; the applied version is kept in
schema_version."""
import json
import os
import sqlite3
import threading
import time
import uuid

PATH = os.environ.get("GUARDIAN_DB", os.path.join("/tmp", "lanesure_guardian.db"))
_lock = threading.RLock()

MIGRATIONS = [
    # 1: initial schema
    """
    CREATE TABLE IF NOT EXISTS events (
        id TEXT PRIMARY KEY, customer_id TEXT, source TEXT, type TEXT, dedupe_key TEXT, simulated INTEGER,
        payload TEXT, assessment TEXT, status TEXT, created_at REAL);
    CREATE INDEX IF NOT EXISTS ix_events_dedupe ON events(dedupe_key, created_at);
    CREATE TABLE IF NOT EXISTS notifications (
        id TEXT PRIMARY KEY, customer_id TEXT, event_id TEXT, title TEXT, body TEXT, severity TEXT, source TEXT,
        vehicle TEXT, recommended_action TEXT, actions TEXT, why TEXT, simulated INTEGER, live INTEGER,
        created_at REAL, read_at REAL, status TEXT, response TEXT);
    CREATE INDEX IF NOT EXISTS ix_notif_customer ON notifications(customer_id, created_at);
    CREATE TABLE IF NOT EXISTS consents (
        customer_id TEXT, kind TEXT, granted INTEGER, at REAL, PRIMARY KEY (customer_id, kind));
    """,
    # 2: per-customer engine baseline (a recording of their own engine running normally)
    """
    CREATE TABLE IF NOT EXISTS baselines (customer_id TEXT PRIMARY KEY, profile TEXT, at REAL);
    """,
    # 3: the area an area event (weather, disaster) was issued for
    """
    ALTER TABLE events ADD COLUMN area TEXT;
    """,
]


def _conn():
    c = sqlite3.connect(PATH, timeout=10, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def migrate():
    with _lock, _conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS schema_version (v INTEGER)")
        row = c.execute("SELECT MAX(v) FROM schema_version").fetchone()
        v = row[0] or 0
        for i, sql in enumerate(MIGRATIONS[v:], start=v + 1):
            c.executescript(sql)
            c.execute("INSERT INTO schema_version VALUES (?)", (i,))
        return len(MIGRATIONS)


_ready = False


def db():
    global _ready
    if not _ready:
        migrate()
        _ready = True
    return _conn()


def new_id(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


# ---- consents
def set_consent(customer_id, kind, granted):
    with _lock, db() as c:
        c.execute("INSERT OR REPLACE INTO consents VALUES (?,?,?,?)", (customer_id, kind, int(bool(granted)), time.time()))


def consents(customer_id):
    with db() as c:
        rows = c.execute("SELECT kind, granted FROM consents WHERE customer_id = ?", (customer_id,)).fetchall()
    out = {"location": False, "microphone": False, "notifications": False}
    out.update({r["kind"]: bool(r["granted"]) for r in rows})
    return out


def consenting(kind):
    with db() as c:
        return [r[0] for r in c.execute("SELECT customer_id FROM consents WHERE kind = ? AND granted = 1", (kind,))]


# ---- events
def recent_event(dedupe_key, window_s):
    with db() as c:
        r = c.execute("SELECT * FROM events WHERE dedupe_key = ? AND created_at > ? AND status != 'skipped' ORDER BY created_at DESC LIMIT 1",
                      (dedupe_key, time.time() - window_s)).fetchone()
    return dict(r) if r else None


def save_event(ev):
    with _lock, db() as c:
        c.execute("INSERT INTO events (id, customer_id, source, type, dedupe_key, simulated, payload, assessment, status, "
                  "created_at, area) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (ev["id"], ev.get("customer_id"), ev["source"], ev["type"], ev["dedupe_key"], int(ev.get("simulated", True)),
                   json.dumps(ev.get("payload", {})), json.dumps(ev.get("assessment", {})), ev.get("status", "processed"),
                   ev.get("created_at", time.time()), ev.get("area")))


def event(eid):
    with db() as c:
        r = c.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["payload"], d["assessment"] = json.loads(d["payload"] or "{}"), json.loads(d["assessment"] or "{}")
    return d


# ---- notifications
def count_recent(customer_id, window_s, source=None):
    with db() as c:
        q = "SELECT COUNT(*) FROM notifications WHERE customer_id = ? AND created_at > ?"
        args = [customer_id, time.time() - window_s]
        if source:
            q += " AND source = ?"
            args.append(source)
        return c.execute(q, args).fetchone()[0]


def save_notification(n):
    with _lock, db() as c:
        c.execute("INSERT INTO notifications VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (n["id"], n["customer_id"], n["event_id"], n["title"], n["body"], n["severity"], n["source"],
                   n.get("vehicle"), n.get("recommended_action"), json.dumps(n.get("actions", [])), json.dumps(n.get("why", {})),
                   int(n.get("simulated", True)), int(n.get("live", False)), n.get("created_at", time.time()), None, "open", None))


def _notif(r):
    d = dict(r)
    d["actions"], d["why"] = json.loads(d["actions"] or "[]"), json.loads(d["why"] or "{}")
    d["simulated"], d["live"], d["read"] = bool(d["simulated"]), bool(d["live"]), d["read_at"] is not None
    d["response"] = json.loads(d["response"]) if d.get("response") else None
    return d


def notifications(customer_id, limit=50):
    with db() as c:
        rows = c.execute("SELECT * FROM notifications WHERE customer_id = ? ORDER BY created_at DESC LIMIT ?",
                         (customer_id, limit)).fetchall()
    return [_notif(r) for r in rows]


def notification(nid):
    with db() as c:
        r = c.execute("SELECT * FROM notifications WHERE id = ?", (nid,)).fetchone()
    return _notif(r) if r else None


def mark_read(nid):
    with _lock, db() as c:
        c.execute("UPDATE notifications SET read_at = COALESCE(read_at, ?) WHERE id = ?", (time.time(), nid))


def respond(nid, action, status):
    with _lock, db() as c:
        c.execute("UPDATE notifications SET response = ?, status = ?, read_at = COALESCE(read_at, ?) WHERE id = ?",
                  (json.dumps({"action": action, "at": time.time()}), status, time.time(), nid))


def reset(customer_id):
    """Clears a customer's notifications and the events behind them (including area events that reached them)."""
    with _lock, db() as c:
        c.execute("DELETE FROM events WHERE id IN (SELECT event_id FROM notifications WHERE customer_id = ?)", (customer_id,))
        c.execute("DELETE FROM notifications WHERE customer_id = ?", (customer_id,))
        c.execute("DELETE FROM events WHERE customer_id = ?", (customer_id,))


# ---- engine baselines
def save_baseline(customer_id, profile):
    with _lock, db() as c:
        c.execute("INSERT OR REPLACE INTO baselines VALUES (?,?,?)", (customer_id, json.dumps(profile), time.time()))


def baseline(customer_id):
    with db() as c:
        r = c.execute("SELECT profile FROM baselines WHERE customer_id = ?", (customer_id,)).fetchone()
    return json.loads(r[0]) if r else None
