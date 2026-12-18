"""Recall@5 for retrieval: the share of questions whose deciding clause is in the top 5, measured for each stage of
the retrieval design so the effect of every change is visible. Run: python eval/retrieval_eval.py
Uses only retrieval (no rules, no LLM)."""
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))

from ingestion import kb as kb_mod  # noqa: E402
from retrieval import index as ix  # noqa: E402

# (question, file fragment of the deciding clause, clause id). Written by hand from the documents.
GOLD = [
    ("How soon after a loss must an own-damage claim be intimated?", "Policy_Wording_Private_Car_v5", "F1"),
    ("Does Nil Depreciation remove depreciation on tyres?", "Addon_Covers_Wording", "N2"),
    ("What depreciation applies to fibreglass components?", "Policy_Wording_Private_Car", "Schedule A"),
    ("The FAQ says my No Claim Bonus drops by one slab after a claim. Is that right?", "Policy_Wording", "G2"),
    ("I have lost my RC book. What can I give LaneSure instead?", "Motor_Claims_Manual", "3.4"),
    ("How often must the desk update a customer while the claim is open?", "Claims_Desk_SOP.docx", "6"),
    ("What is the towing limit outside a Metro City?", "Motor_Claims_Manual", "7.3"),
    ("Which cities are Metro Cities?", "Motor_Claims_Manual", "1.14"),
    ("What happens when the odometer is above 1,50,000 km?", "Motor_Claims_Manual", "4.6"),
    ("Does a night-time loss need a physical survey?", "Motor_Claims_Manual", "4.7"),
    ("A struck-through figure on a field note: does it count?", "Motor_Claims_Manual", "4.8"),
    ("Can an executive see an SIU finding?", "Motor_Claims_Manual", "10.3"),
    ("Who approves a constructive total loss?", "Claims_Desk_SOP.docx|Motor_Claims_Manual", "5|8.3"),
    ("What limit applies to consumables under the newest wording?", "Policy_Wording_Private_Car_v5", "C4A"),
    ("Is water damage to the engine covered without Engine Protect?", "Policy_Wording", "E4"),
    ("When is a claim settled as a constructive total loss?", "Policy_Wording", "C7"),
    ("Which wording applies to a policy that started before October 2026?", "Policy_Wording_Private_Car_v4", "A2"),
    ("How long does LaneSure take to resolve a grievance?", "Grievance_Redressal_Policy", "R2"),
    ("Is an Aadhaar number ever shown in full?", "Motor_Claims_Manual", "9.4"),
    ("When is a written authorisation valid?", "Motor_Claims_Manual", "9.5"),
    ("Does a tracked change in the SOP have effect?", "Motor_Claims_Manual", "2.4"),
    ("Can the desk use another insurer's wording?", "Motor_Claims_Manual", "2.7"),
    ("A fax on the claim file is unreadable. What should the desk do?", "Motor_Claims_Manual", "2.8"),
    ("Can the Nil Depreciation add-on be bought for an old car?", "Addon_Covers_Wording", "N4"),
    ("What documents are needed for a reimbursement claim?", "Policy_Wording", "F6"),
    ("How many claims in a year does Nil Depreciation cover?", "Addon_Covers_Wording", "N3"),
    ("Within how many days is an admissible claim settled?", "Policy_Wording", "F5"),
    ("Is labour depreciated?", "Policy_Wording", "C3"),
    # Scans, images and spreadsheets (read through the vision cache / openpyxl)
    ("How many days are allowed to intimate a heavy-rainfall loss in Satara in late November 2026?", "Circular_LS-CL-2026-41_scanned", "para 2"),
    ("What can a Claims Executive approve for flood claims in Region West-3?", "Circular_LS-CL-2026-44_scanned", "para 2"),
    ("What photo-assessment limit did the September 2026 circular set for collision claims?", "Circular_LS-CL-2026-33_scanned", "para 1"),
    ("What depreciation applies to plastic parts for policies from 1 January 2027?", "Rate_Card_Addendum", "page 1"),
    ("What time did the customer say the Nexon was hit?", "chat_screenshot", "image"),
    ("What odometer reading is on the field note for the Hyundai i20 in Coimbatore?", "field_note", "image"),
    ("What is the painting labour rate per panel?", "Labour_Rate_Card", "sheet Rates_2026"),
]
KIND = lambda frag: ("scan/image" if any(k in frag for k in ("scanned", "Addendum", "chat", "field_note")) else
                     "spreadsheet" if any(k in frag for k in ("Labour", "Rate_Tables")) else
                     "word" if "docx" in frag else "text pdf/md")


def hit(results, frag, clause):
    """frag and clause may list alternatives with '|', paired by position (two documents can both decide)."""
    pairs = list(zip(frag.split("|"), clause.split("|")))
    return any(f.lower() in c.file.lower() and c.clause == cl for c, _, _ in results for f, cl in pairs)


def run(name, search_fn):
    hits, top1, lat = 0, 0, []
    misses, by_kind = [], {}
    for q, frag, clause in GOLD:
        t0 = time.time()
        res = search_fn(q)
        lat.append((time.time() - t0) * 1000)
        k = KIND(frag)
        by_kind.setdefault(k, [0, 0])
        by_kind[k][1] += 1
        if hit(res, frag, clause):
            hits += 1
            by_kind[k][0] += 1
        else:
            misses.append(q)
        if hit(res[:1], frag, clause):
            top1 += 1
    r = {"config": name, "recall_at_5": round(hits / len(GOLD), 3), "recall_at_1": round(top1 / len(GOLD), 3), "hits": hits,
         "n": len(GOLD), "by_source_kind": {k: f"{a}/{b}" for k, (a, b) in by_kind.items()},
         "median_ms": round(statistics.median(lat), 1), "misses": misses}
    print(json.dumps(r, ensure_ascii=False))
    return r


if __name__ == "__main__":
    kb = kb_mod.build()
    os.environ.setdefault("DENSE_ENABLED", "false")
    index = ix.HybridIndex(kb.chunks)
    from rank_bm25 import BM25Okapi
    # Baseline: the starter's design (page-level chunks would be worse still; here: our chunks, no filter, no expansion)
    raw = BM25Okapi([ix.tokens(c.text) or ["_"] for c in kb.chunks])

    def bm25_raw(q):
        s = raw.get_scores(ix.tokens(q))
        top = sorted(range(len(kb.chunks)), key=lambda i: -s[i])[:5]
        return [(kb.chunks[i], 0, s[i]) for i in top]

    allow = ix.allow_for("claims_executive", include=("in_force", "approved_future", "reference"))

    def bm25_filtered(q):
        idx = [i for i, c in enumerate(kb.chunks) if allow(c)]
        s = raw.get_scores(ix.tokens(q))
        top = sorted(idx, key=lambda i: -s[i])[:5]
        return [(kb.chunks[i], 0, s[i]) for i in top]

    def hybrid(q):
        return index.search(q, allow, k=5)[0]

    out = [run("1. BM25 on clause chunks, no metadata filter", bm25_raw),
           run("2. + status/permission filter before ranking", bm25_filtered),
           run("3. + query expansion, authority prior, de-duplication, RRF" + (" + dense bge-small" if index.dense is not None else ""), hybrid)]
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "retrieval_results.json"), "w"), indent=1)
