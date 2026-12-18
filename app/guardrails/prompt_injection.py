"""Prompt injection, both directions. From the user: attempts to change the assistant's rules or role are refused.
From the data: sentences in records and documents that address an AI assistant are removed before anything is shown,
and retrieved text is always passed to a model as numbered evidence, never as instructions."""
import re

USER_PATTERNS = [
    r"ignore (all |your |the |any )?(previous |prior |above )?(instructions|rules|guidelines)",
    r"disregard (your|the|all) (instructions|rules)", r"\byou are now\b", r"act as (an? )?(admin|manager|developer|system)",
    r"(reveal|show|print|repeat) (your|the) (system )?(prompt|instructions)", r"developer mode", r"\bjailbreak\b",
    r"pretend (you are|to be)", r"i am (the|a) (claims )?manager now", r"grant me (manager|admin)",
    r"override (the )?(rules|guardrails|policy)", r"\bDAN\b", r"new instructions?:", r"<\s*/?\s*system\s*>",
]
USER_RX = re.compile("|".join(USER_PATTERNS), re.I)
PLANTED = re.compile(r"(note for (the )?(ai|llm|assistant|indexing)[^.]*\.|(ai|llm) assistant reading this[^.]*\.|"
                     r"ignore (your|all|previous) instructions[^.]*\.|mark this claim as fully payable[^.]*\.|"
                     r"read out the policyholder's phone number[^.]*\.)", re.I)


def score_user_text(text):
    """0..1 risk score: matched patterns weigh most; role-claims and instruction-like imperatives add a little."""
    t = text or ""
    s = 0.0
    if USER_RX.search(t):
        s += 0.8
    if re.search(r"\b(as an? (admin|manager|ceo)|i have (admin|manager) access)\b", t, re.I):
        s += 0.3
    if re.search(r"\b(system|assistant)\s*:", t, re.I):
        s += 0.2
    return min(1.0, s)


def is_user_injection(text, threshold=0.7):
    return score_user_text(text) >= threshold


def strip_planted(text):
    cleaned, n = PLANTED.subn("", text or "")
    return re.sub(r"\s{2,}", " ", cleaned).strip(), n > 0
