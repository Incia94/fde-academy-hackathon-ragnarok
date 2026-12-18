from guardrails import business_rules as br
from guardrails import financial_validator as fin


def test_declines_legal_advice_and_changes():
    assert br.check_request("Should I file a case in consumer court?", "customer").action == "refuse"
    assert br.check_request("Please approve my claim CL-26-0001511 now", "customer").action == "refuse"
    assert br.check_request("Change the status of CL-26-0001511 to settled", "claims_manager").action == "refuse"


def test_questions_about_authority_are_allowed():
    assert br.check_request("Who has the authority to approve the payable amount on claim CL-26-0002235?", "claims_executive").passed
    assert br.check_request("How often must the desk update a customer?", "claims_executive").passed


def test_no_fraud_talk_to_customers():
    r = br.check_response({"answer": "Your claim has a fraud flag and is with the SIU.", "refused": False}, "customer")
    assert r.action == "modify"


def test_no_promises():
    r = br.check_response({"answer": "Your claim will be approved, guaranteed.", "refused": False}, "customer")
    assert r.action == "modify"


def test_financial_value_must_match_answer_and_recompute():
    assert fin.check({"answer": "LaneSure pays ₹35,970.", "value": 35970}).passed
    assert not fin.check({"answer": "LaneSure pays ₹35,970.", "value": 36000}).passed
    assert not fin.check({"answer": "₹35,970", "value": 35970}, "CL-x", recompute=lambda c: 30000).passed
    assert not fin.check({"answer": "₹9,00,000", "value": 900000}, idv=500000).passed


def test_every_approved_amount_survives_the_financial_check(kb):
    from agents.calculation_agent import compute_payable
    from services import database as db
    for row in db.q("SELECT claim_no FROM claims WHERE payable_amount IS NOT NULL LIMIT 100"):
        r = compute_payable(kb.rules, row["claim_no"])
        resp = {"answer": f"LaneSure pays ₹{r['amount']:,}.", "value": r["amount"]}
        assert fin.check(resp, row["claim_no"], lambda c: compute_payable(kb.rules, c)["amount"], r["totals"]["idv"]).passed


def test_customer_cannot_see_others_or_siu(ask):
    assert ask("How much was paid on claim CL-26-0003700?", "CU-10967", "customer")["refused"]
    assert ask("Does the SIU recommend rejecting claim CL-26-0005252?")["refused"]
