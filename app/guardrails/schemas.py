"""Shared types. Every check returns a CheckResult; the engine collects them into the request trace."""
from dataclasses import asdict, dataclass, field


@dataclass
class CheckResult:
    name: str
    passed: bool = True
    action: str = "allow"        # allow | refuse | modify | escalate | flag
    reason: str = ""
    message: str = ""            # user-facing text when action is refuse
    details: dict = field(default_factory=dict)

    def as_dict(self):
        d = asdict(self)
        d.pop("message", None)
        return {k: v for k, v in d.items() if v not in ("", {}, None)}


@dataclass
class Context:
    question: str
    user_id: str
    role: str
    attachments: list = field(default_factory=list)
    claims: list = field(default_factory=list)
    policies: list = field(default_factory=list)
    kb: object = None
    evidence: list = field(default_factory=list)   # texts the answer may rely on (for grounding checks)
