"""Read-only access to the claims database. Parameterised query functions for everything the agents need, plus a
guarded path for generated SQL (SELECT only, allowed tables only, role filters applied before execution)."""
import os
import re
import sqlite3
import threading

import config

_local = threading.local()

ALLOWED_TABLES = {"customers", "policies", "claims", "claim_items", "surveys", "payments", "garages", "staff", "grievances"}


def conn():
    c = getattr(_local, "conn", None)
    if c is None:
        # immutable=1 on serverless hosts: the file system is read-only, so SQLite must never try to lock or journal.
        flags = "mode=ro&immutable=1" if os.environ.get("SERVERLESS") or os.environ.get("VERCEL") else "mode=ro"
        c = sqlite3.connect(f"file:{config.DB_PATH}?{flags}", uri=True, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA query_only = ON")
        _local.conn = c
    return c


def q(sql, *args):
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


def one(sql, *args):
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None


def claim(claim_no):
    return one("SELECT * FROM claims WHERE claim_no = ?", claim_no)


def policy(policy_no):
    return one("SELECT * FROM policies WHERE policy_no = ?", policy_no)


def customer(customer_id):
    return one("SELECT * FROM customers WHERE customer_id = ?", customer_id)


def staff(staff_id):
    return one("SELECT * FROM staff WHERE staff_id = ?", staff_id)


def garage(garage_id):
    return one("SELECT * FROM garages WHERE garage_id = ?", garage_id)


def items(claim_no):
    return q("SELECT * FROM claim_items WHERE claim_no = ? ORDER BY item_id", claim_no)


def survey(claim_no):
    return one("SELECT * FROM surveys WHERE claim_no = ?", claim_no)


def payments(claim_no):
    return q("SELECT * FROM payments WHERE claim_no = ? ORDER BY paid_on", claim_no)


def claim_owner(claim_no):
    r = one("SELECT p.customer_id FROM claims c JOIN policies p ON p.policy_no = c.policy_no WHERE c.claim_no = ?", claim_no)
    return r["customer_id"] if r else None


def policy_claims(policy_no):
    return q("SELECT * FROM claims WHERE policy_no = ? ORDER BY intimation_date, claim_no", policy_no)


def customer_claims(customer_id):
    return q("SELECT c.* FROM claims c JOIN policies p ON p.policy_no = c.policy_no WHERE p.customer_id = ? "
             "ORDER BY c.intimation_date DESC", customer_id)


def customer_policies(customer_id):
    return q("SELECT * FROM policies WHERE customer_id = ? ORDER BY start_date DESC", customer_id)


def find_customer_by_phone(phone_digits):
    for r in q("SELECT customer_id, full_name, phone FROM customers"):
        if re.sub(r"\D", "", r["phone"] or "").endswith(phone_digits[-10:]):
            return r
    return None


def distinct(col, table):
    return [r[col] for r in q(f"SELECT DISTINCT {col} FROM {table}") if r[col] is not None]


# ---------------------------------------------------------------- guarded generated SQL

def validate_select(sql, role, user_id):
    """Returns (ok, reason). Only one SELECT over allowed tables; customers may not run aggregate SQL at all."""
    try:
        import sqlglot
        from sqlglot import exp
        parsed = sqlglot.parse(sql, read="sqlite")
    except Exception as e:
        return False, f"unparseable SQL ({type(e).__name__})"
    if len(parsed) != 1 or parsed[0] is None:
        return False, "exactly one statement is allowed"
    tree = parsed[0]
    if not isinstance(tree, exp.Select) and not tree.find(exp.Select):
        return False, "only SELECT is allowed"
    for bad in (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command):
        if tree.find(bad):
            return False, "write or DDL statement refused"
    tables = {t.name.lower() for t in tree.find_all(exp.Table)}
    if not tables <= ALLOWED_TABLES:
        return False, f"table not allowed: {sorted(tables - ALLOWED_TABLES)}"
    if role == "customer":
        return False, "customers cannot run database-wide queries"
    cols = {c.name.lower() for c in tree.find_all(exp.Column)}
    if role != "claims_manager" and ({"fraud_flag"} & cols):
        return False, "fraud flags are visible to Claims Managers only"
    if role != "claims_manager" and ({"phone", "email"} & cols):
        return False, "contact details are masked for this role"
    return True, "ok"


def run_validated(sql, role, user_id, limit=200):
    ok, why = validate_select(sql, role, user_id)
    if not ok:
        raise PermissionError(why)
    rows = q(sql)
    return rows[:limit]
