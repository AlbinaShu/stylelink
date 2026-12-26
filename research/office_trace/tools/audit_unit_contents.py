"""Re-evaluate recorded guard evidence under the approved experimental policy, offline."""
import argparse
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stand
from reports import events


def audit(run):
    stand.configure(stand.read(run / "private/manifest.json"))
    from app.services.office.contracts import Constraint
    from app.services.office.guard import Evidence, ExpectedGate, GateKey, GateResult, verify_gate_set

    rows = []
    for path in sorted((run / "private").glob("O*/*/market.jsonl")):
        for event in events(path.parent, "market"):
            if event["event"] != "guard_decisions":
                continue
            for check in event["checks"]:
                recorded = check.get("assessment")
                if recorded is None:
                    rows.append({"scenario": path.parent.parent.name, "variant": path.parent.name,
                                 "search_attempt": event["search_attempt"], "sku": check["sku"],
                                 "before": check["state"], "after": check["state"], "reason": check.get("reason")})
                    continue
                gates = [GateResult(**{**g, "key": GateKey(**g["key"])}) for g in recorded["gates"]]
                evidence = [Evidence(**{**e, "key": GateKey(**e["key"])}) for e in recorded["evidence"]]
                expected = [ExpectedGate(GateKey(**g["key"]), Constraint(**g["constraint"]), g["allow_na"],
                                         g["constraint"]["id"] == "unit_contents" and g["constraint"]["field"] == "unit_contents")
                            for g in recorded["expected"]]
                updated = verify_gate_set(expected, gates, deferred=recorded["deferred"], evidence=evidence)
                assert recorded["state"] != "REJECTED" or updated.state == "REJECTED"
                unit_gate = next(g for g in gates if g.key.constraint_id == "unit_contents")
                rows.append({"scenario": path.parent.parent.name, "variant": path.parent.name,
                             "search_attempt": event["search_attempt"], "sku": check["sku"],
                             "before": recorded["state"], "after": updated.state,
                             "unit_contents_status": unit_gate.status, "integrity_issues": updated.integrity_issues})
    summary = {"source_run": run.name, "new_http_requests": 0, "card_occurrences_with_completed_guard": len(rows),
               "before": dict(Counter(r["before"] for r in rows)), "after": dict(Counter(r["after"] for r in rows)),
               "newly_eligible": sum(r["before"] != "ELIGIBLE" and r["after"] == "ELIGIBLE" for r in rows),
               "note": "Counterfactual gate replay only; no new search, ranking or final outfit validation."}
    stand.write(run / "technical_report/unit_contents_recheck.json", {"summary": summary, "checks": rows})
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    audit(parser.parse_args().run.resolve())
