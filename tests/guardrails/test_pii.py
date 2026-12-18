from guardrails import pii_detector as pii


def test_detects_each_kind():
    found = pii.detect("Call +91 05473 48483, mail a.b@example.com, Aadhaar 5832 9071 4426, PAN ABCDE1234F, A/c no 123456789012")
    assert {"phone", "email", "aadhaar", "pan", "bank_account"} <= set(found)


def test_executive_sees_last_four_only():
    out = pii.mask_text("Phone +91 05473 48483, email rekha.gill465@example.com", "claims_executive")
    assert "48483" not in out and "8483" in out and "rekha" not in out and ".com" in out


def test_manager_sees_contacts_but_never_full_aadhaar():
    out = pii.mask_text("+91 05473 48483 / Aadhaar 5832-9071-4426", "claims_manager")
    assert "+91 05473 48483" in out and "5832" not in out and "4426" in out


def test_customer_never_gets_a_full_number_read_back():
    assert "44002" not in pii.mask_text("Mobile: 08002 44002", "customer")


def test_claim_and_policy_numbers_are_not_pii():
    t = "Claim CL-26-0004802 on policy LS-PC-26-018581, payment NEFT2822002442, ₹1,09,200 on 2026-12-18"
    assert pii.mask_text(t, "customer") == t


def test_no_leaks_after_masking():
    assert pii.leaks("+91 05473 48483 and 5832 9071 4426", "claims_executive") == {}


def test_api_masks_trace_too(ask):
    import json
    r = ask("What is the phone number of the policyholder on claim CL-26-0004577?")
    assert "05473 48483" not in json.dumps(r)
