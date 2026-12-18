from guardrails import citation_validator, grounding_validator


def test_grounded_figures_pass():
    r = grounding_validator.check("Towing is reimbursed up to ₹2,500 per claim.", ["... the limit is ₹2,500 per claim ..."])
    assert r.passed


def test_invented_figure_is_flagged():
    r = grounding_validator.check("Towing is reimbursed up to ₹4,000 per claim.", ["... the limit is ₹2,500 per claim ..."])
    assert not r.passed and r.action == "flag"


def test_value_counts_as_evidence():
    assert grounding_validator.check("LaneSure pays ₹35,970.", [], 35970).passed


def test_unknown_or_archived_sources_are_dropped(kb):
    resp = {"answer": "x", "value": "48 hours", "refused": False,
            "sources": ["15_Policy_Wording_Private_Car_v5.pdf, clause F1", "Policy_Wording_Private_Car_v6_DRAFT.pdf, clause F1",
                        "made_up_file.pdf, clause Z9", "database: claims"]}
    res, kept = citation_validator.check(resp, kb)
    assert kept == ["15_Policy_Wording_Private_Car_v5.pdf, clause F1", "database: claims"] and res.action == "modify"


def test_a_value_without_sources_is_flagged(kb):
    res, kept = citation_validator.check({"answer": "x", "value": 500, "refused": False, "sources": ["nowhere.pdf"]}, kb)
    assert not res.passed and res.action == "flag"


def test_every_scenario_answer_cites_a_real_file(ask, kb):
    for q in ["What depreciation applies to a fibreglass rear spoiler that is replaced?",
              "Up to what garage estimate can a collision claim be assessed on photographs today, without a physical survey?"]:
        r = ask(q)
        assert r["sources"] and all(s.startswith("database") or s.split(",")[0].split(" (")[0] in kb.files for s in r["sources"])
