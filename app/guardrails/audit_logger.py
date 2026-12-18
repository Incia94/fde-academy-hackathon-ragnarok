"""Structured, redacted execution log: one JSON line per request on stdout (Cloud Run collects it)."""
import json
import logging
import sys
import time

from guardrails.pii_detector import mask_text

_log = logging.getLogger("lanesure.audit")
if not _log.handlers:
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(logging.Formatter("%(message)s"))
    _log.addHandler(h)
    _log.setLevel(logging.INFO)


def log(rid, role, user_id, question, resp):
    tr = resp.get("trace", {})
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "request_id": rid, "role": role, "user": (user_id or "")[:3] + "***",
           "question": mask_text(question, "customer")[:300], "agents": tr.get("agents"), "refused": resp.get("refused"),
           "guardrails": tr.get("guardrails"), "sources": resp.get("sources"), "value": resp.get("value"),
           "llm": tr.get("llm"), "latency_ms": tr.get("latency_ms"), "policy_version": tr.get("policy_version")}
    _log.info(mask_text(json.dumps(rec, ensure_ascii=False, default=str), "customer"))
