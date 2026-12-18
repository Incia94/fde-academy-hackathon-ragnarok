"""Which retrieved chunks may reach a model or an answer: status and access filters, run before ranking."""
from guardrails import config

NEVER = {"archive", "draft", "excluded_sensitive", "noise", "unreadable"}


def allow_for(role, include=("in_force", "approved_future", "reference", "public_simplified"), extra_files=()):
    def allow(c):
        m = c.meta
        if m["status"] in NEVER:
            return False
        if (m["access"] == "manager" or m["status"] == "restricted") and role != "claims_manager":
            return False
        if role == "customer" and m["doc_type"] in ("approval_emails", "claim_file", "siu", "helpline_transcripts"):
            return False
        return m["status"] in include or c.file in extra_files
    return allow


def validate_hits(hits, role):
    """Defence in depth: drop anything a filter should already have removed."""
    allow = allow_for(role, include=("in_force", "approved_future", "reference", "public_simplified"))
    kept = [h for h in hits if allow(h[0]) and not config.BANNED_SOURCES.search(h[0].path)]
    return kept, len(hits) - len(kept)
