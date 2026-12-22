"""Offline audit of a bounded or access-stopped real Backend Market attempt."""
import argparse
import csv
from collections import Counter
from pathlib import Path
import sys
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stand
from reports import doc, details, esc, events, money, render_technical


def report(run):
    manifest = stand.read(run / "private/manifest.json")
    stand.configure(manifest)
    from scripts.office_market_p0_p2 import facet_observations

    render_technical(run)
    technical = run / "technical_report"
    private = run / "private"
    rows, pages, http, responses, errors, replays = [], [], [], [], [], []
    ml_calls, complete_outfits, ml_combinations, gigachat_calls = 0, 0, 0, 0
    final_checks = Counter()
    preserved = set((manifest.get("continuation") or {}).get("preserved_completed_trials", []))
    new_plans = set((manifest.get("new_gigachat_plans") or {}).get("trials", []))
    new_repairs = set((manifest.get("new_gigachat_repairs") or {}).get("trials", []))
    for entry in manifest["execution_order"]:
        scenario, variant = entry["scenario"], entry["variant"]
        trial = private / scenario / variant
        new_attempt = f"{scenario}/{variant}" not in preserved
        if f"{scenario}/{variant}" in new_plans:
            gigachat_calls += sum(e["event"] == "request" and e.get("stage") == "gigachat" for e in events(trial, "plans"))
        if f"{scenario}/{variant}" in new_repairs:
            gigachat_calls += sum(e["event"] == "repair_request" and e.get("stage") == "gigachat" for e in events(trial, "plans"))
        if new_attempt:
            ml_calls += sum(e["event"] == "backend_request" and e.get("stage") == "fashionclip" for e in events(trial, "outfits"))
        outfit_result = trial / "outfits_result.json"
        if outfit_result.exists():
            outcome = stand.read(outfit_result)
            contract = outcome.get("contract") or {}
            ml_combinations += len((contract.get("assembler") or {}).get("response", {}).get("outfits", []))
            final_checks.update(row.get("state", "UNKNOWN") for row in contract.get("final_checks", []))
            if outcome.get("backend_status") == "completed" and outcome.get("status") == "completed":
                complete_outfits += len(outcome.get("outfits", []))
        log = events(trial, "market")
        guard_checks = {
            (event.get("source_query_id"), event.get("search_attempt"), str(check["sku"])): check
            for event in log if event["event"] == "guard_decisions"
            for check in event["checks"]
        }
        requests = {e["http_attempt"]: e for e in log if e["event"] == "http_request"}
        if new_attempt:
            http.extend(requests.values())
            errors.extend(e for e in log if e["event"] == "http_error")
        for replay in (e for e in log if e["event"] == "http_replay"):
            raw = trial / replay["raw_file"]
            assert stand.sha(raw) == replay["sha256"], "Replayed response hash mismatch"
            if new_attempt:
                replays.append(replay)
            parsed = urlsplit(replay["url"])
            if parsed.path == "/search":
                filters = []
                document = raw.read_text(encoding="utf-8", errors="replace")
                for key, value in parse_qsl(parsed.query):
                    if key == "glfilter":
                        ident, requested = value.split(":", 1)
                        filters.append({"filter_id": ident, "requested": requested.split(","), "observed": facet_observations(document, ident)})
                pages.append({"scenario": scenario, "variant": variant, "source_http_attempt": replay["source_http_attempt"], "source_run": replay["source_run"],
                              "replayed": True, "filters": filters, "raw_sha256": replay["sha256"]})
        for response in (e for e in log if e["event"] == "http_response"):
            raw = trial / response["raw_file"]
            assert stand.sha(raw) == response["sha256"], "Raw response hash mismatch"
            if new_attempt:
                responses.append(response)
            request = requests[response["http_attempt"]]
            if request["path"] != "/search" or response["status"] != 200:
                continue
            document = raw.read_text(encoding="utf-8", errors="replace")
            filters = []
            for key, value in request["query"]:
                if key == "glfilter":
                    ident, requested = value.split(":", 1)
                    observed = facet_observations(document, ident)
                    filters.append({"filter_id": ident, "requested": requested.split(","), "observed": observed})
            pages.append({"scenario": scenario, "variant": variant, "http_attempt": response["http_attempt"], "filters": filters,
                          "region": response["region"], "raw_sha256": response["sha256"]})
        for event in log:
            if event["event"] != "card_decision" or event.get("decision") != "retained":
                continue
            product = event["product"]
            raw = product.get("raw_data") or {}
            facts = raw.get("office_facts", [])
            values = {field: [f["value"] for f in facts if f["field"] == field] for field in {f["field"] for f in facts}}
            check_key = (event.get("source_query_id"), event.get("search_attempt"), str(product["external_id"]))
            check = guard_checks.get(check_key)
            assessment = (check or {}).get("assessment")
            rows.append({"scenario": scenario, "variant": variant, "role": event.get("role"), "sku": str(product["external_id"]), "brand": product.get("brand"),
                         "name": product.get("name"), "price": product.get("price"), "product_url": product.get("product_url"),
                         "image_url": product.get("image_url"), "gender_evidence": raw.get("gender_evidence"),
                         "verified_card_facts": values, "strict_backend_guard": assessment["state"] if assessment else (check.get("state", "EXCLUDED_BEFORE_ASSESSMENT") if check else "NOT_RUN_FOR_INTERRUPTED_SEARCH"),
                         "guard_check": check, "search_attempt": event.get("search_attempt"), "source_query_id": event.get("source_query_id")})
    budget = stand.read(private / "market_budget.json")
    summary = {"scope": manifest["scope"], "http_attempts": len(http),
               "http_status_counts": dict(Counter(str(e["status"]) for e in responses)),
               "replayed_http_success_responses": len(replays),
               "prior_http_attempts": (manifest.get("continuation") or {}).get("prior_http_count", 0),
               "redirect_targets": [{"http_attempt": e["http_attempt"], "target": e.get("redirect_target")} for e in responses if 300 <= e["status"] < 400],
               "transport_errors": dict(Counter(e.get("error_type") for e in errors)), "stop_reason": budget["stop_reason"],
               "provider_retained_cards": len(rows), "unique_skus": len({r["sku"] for r in rows}),
               "verified_product_line_counts": dict(Counter((r["gender_evidence"] or {}).get("line") for r in rows)),
               "gender_evidence_status_counts": dict(Counter((r["gender_evidence"] or {}).get("status") for r in rows)),
               "exact_variant_identity_count": sum(r["verified_card_facts"].get("variant_identity") == [True] for r in rows),
               "brands": dict(Counter(r["brand"] for r in rows)), "guard_decision_counts": dict(Counter(r["strict_backend_guard"] for r in rows)), "new_gigachat_calls": gigachat_calls, "new_ml_calls": ml_calls,
               "ml_combinations": ml_combinations, "final_check_counts": dict(final_checks),
               "complete_outfits": complete_outfits, "status": "PAUSED_FOR_REVIEW" if budget["stop_reason"]=="backend_guard_exclusion" else "BLOCKED"}
    stand.write(technical / "real_market_partial.json", {"summary": summary, "filter_pages": pages, "products": rows})
    with (technical / "real_market_partial.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file, delimiter=";")
        writer.writerow(["SKU", "Бренд", "Название", "Цена", "Линия", "Точный размер из карточки", "Ссылка", "Фото URL"])
        for row in rows:
            writer.writerow([row["sku"], row["brand"], row["name"], row["price"], (row["gender_evidence"] or {}).get("line"),
                             str(row["verified_card_facts"].get("variant_sizes", "UNKNOWN")), row["product_url"], row["image_url"]])
    cards = "".join(f'<tr><td>{esc(row["sku"])}</td><td><a href="{esc(row["product_url"])}" target="_blank" rel="noopener noreferrer">{esc(row["brand"])} · {esc(row["name"])}</a></td><td>{money(row["price"])}</td><td>{esc((row["gender_evidence"] or {}).get("line"))}</td><td>{esc(row["verified_card_facts"].get("variant_sizes"))}</td><td>{details("Факты и источник пола", row)}</td></tr>' for row in rows)
    explanation="Поиск приостановлен после исключения карточек Backend для проверки причин." if budget["stop_reason"]=="backend_guard_exclusion" else "Поиск прерван при отказе доступа."
    (technical / "real_market_partial.html").write_text(doc("Частичный результат реального поиска O01", f'<p>{explanation} Карточки приняты провайдером с независимой проверкой линии товара; строгий отбор и формирование образов не завершены.</p>'+details("Сводка", summary)+details("Фактически переданные и выбранные фильтры", pages)+f'<table><tr><th>SKU</th><th>Товар</th><th>Цена</th><th>Линия</th><th>Метка размера</th><th>Доказательства</th></tr>{cards}</table>'), encoding="utf-8")
    index = technical / "index.html"
    text = index.read_text(encoding="utf-8")
    index.write_text(text.replace("</main>", f'<h2>Остановка реального поиска</h2><p><a href="real_market_partial.html">{len(rows)} сохранившихся карточек и проверка фактических фильтров</a> · <a href="real_market_partial.json">JSON</a> · <a href="real_market_partial.csv">CSV</a></p></main>'), encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    report(parser.parse_args().run.resolve())
