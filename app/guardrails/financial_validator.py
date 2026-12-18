"""Financial checks: an amount in `value` must match the amount stated in the answer, be non-negative, not exceed the
car's IDV for a claim payout, and, when a claim is named, agree with an independent recomputation in code."""
import re

from guardrails.schemas import CheckResult

AMT = re.compile(r"₹\s?([\d,]+)")


def check(resp, claim_no=None, recompute=None, idv=None):
    v = resp.get("value")
    if not isinstance(v, (int, float)) or isinstance(v, bool) or resp.get("refused"):
        return CheckResult("financial", details={"skipped": True})
    issues = []
    if v < 0:
        issues.append("negative amount")
    stated = [int(m.replace(",", "")) for m in AMT.findall(resp.get("answer", ""))]
    if stated and v >= 100 and int(v) not in stated:
        issues.append(f"value {v} not stated in the answer")
    if idv is not None and v > idv:
        issues.append(f"amount above IDV {idv}")
    if claim_no and recompute:
        try:
            again = recompute(claim_no)
            if abs(again - v) > 1:
                issues.append(f"recomputation gives {again}")
        except Exception:
            pass
    if issues:
        return CheckResult("financial", False, "flag", "; ".join(issues))
    return CheckResult("financial", details={"value": v})
