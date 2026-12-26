"""Separate blinded preview of real ML combinations blocked only by unknown fees."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stand
from reports import doc, esc, events, money, product_card
from tools.blind_criteria import insert_criteria
from tools.publish_pairs import autonomous


def provisional_outfits(trial):
    result = trial / "outfits_result.json"
    if not result.exists():
        return []
    contract = stand.read(result).get("contract") or {}
    response = (contract.get("assembler") or {}).get("response", {})
    log = events(trial, "outfits")
    requests = [e["payload"] for e in log if e["event"] == "backend_request" and e.get("stage") == "fashionclip"]
    if len(requests) != 1:
        return []
    payload = requests[0]
    products = {p["product_id"]: p for p in payload["products"]}
    submitted = {c["uuid"]: c for c in contract.get("submitted", [])}
    sizes = {str(e["sku"]): e.get("selected_size") for e in log if e["event"] == "size_decision" and e.get("decision") == "retained"}
    cards = {str(e["sku"]): e["product"] for e in events(trial, "market") if e["event"] == "card_decision" and e.get("decision") == "retained"}
    outfits = []
    for combination, check in zip(response.get("outfits", []), contract.get("final_checks", []), strict=True):
        if check.get("state") != "UNVERIFIED":
            continue
        candidate_checks, configuration = check["gates"][:-1], check["gates"][-1]
        if len(candidate_checks) != len(combination["items"]) or any(a.get("state") != "ELIGIBLE" for a in candidate_checks):
            continue
        blockers = [g for g in configuration["gates"] if g["required"] and g["status"] not in ("PASS", "NA")]
        if len(blockers) != 1 or blockers[0].get("reason_code") != "MANDATORY_FEES_UNKNOWN":
            continue
        if any(a.get("integrity_issues") for a in check["gates"]):
            continue
        items = []
        for selection in combination["items"]:
            uid = selection["product_id"]
            p = products[uid]
            sku = str(submitted[uid]["sku"])
            card = cards[sku]
            if p["price"] != card["price"] or p["image_url"] != card["image_url"]:
                raise ValueError("Stored card differs from submitted product")
            items.append({**p, "sku": sku, "brand": card.get("brand"), "product_url": card["product_url"],
                          "recommended_size": sizes.get(sku)})
        outfits.append({"rank": combination["rank"], "price": sum(p["price"] for p in items), "items": items})
    return outfits


def render(run, scenario):
    directory = run / "provisional_visual"
    directory.mkdir(exist_ok=True)
    key = stand.read(run / "private/blind_key.json")[scenario]
    case = stand.read(run / "private" / scenario / key["1"] / "input.json")
    g, p = case["generation"], case["profile"]
    gender = {"female": "женский", "male": "мужской"}.get(p.get("gender"), p.get("gender"))
    arms = []
    for label, variant in key.items():
        outfits = {o["rank"]: o for o in provisional_outfits(run / "private" / scenario / variant)}
        rows = [f'<article><h3>Вариант {esc(label)}</h3>']
        for rank in range(1, 4):
            outfit = outfits.get(rank)
            if outfit:
                cards = "".join(product_card(run, item, directory / "assets") for item in outfit["items"])
                rows.append(f'<div class="outfit"><b>Образ {rank} · товары {money(outfit["price"])}</b><div class="products">{cards}</div></div>')
            else:
                rows.append(f'<div class="outfit"><b>Образ {rank}</b><p class="muted">Пока нет результата</p></div>')
        arms.append("".join(rows) + "</article>")
    section = (f'<section id="{esc(scenario)}"><h2>{esc(scenario)}</h2><p>{esc(g["prompt"])}</p><p class="muted">Пол {esc(gender)} · {esc(g["season"])} · {esc(g["style"])} · бюджет {money(g["budget"])} · '
               f'рост {esc(p["height"])} см · грудь/талия/бёдра {esc(p["chest"])}/{esc(p["waist"])}/{esc(p["hips"])} см · обувь {esc(p["shoe_size"])}</p>'
               '<p>Предварительный просмотр фактических комбинаций модели. Указана сумма цен товаров, итоговая стоимость с возможными доплатами неизвестна. Оценку размеров приводим на этапе отбора.</p>'
               f'<div class="pair">{"".join(arms)}</div></section>')
    html = autonomous(insert_criteria(doc(f"Предварительные офисные образы {scenario}", section)), directory)
    path = directory / f"{scenario}.html"
    path.write_text(html, encoding="utf-8")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--scenario", default="O01")
    args = parser.parse_args()
    print(render(args.run.resolve(), args.scenario))
