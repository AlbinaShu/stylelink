"""Two reports for the separate fixed-catalog visual diagnostic."""
import csv
import shutil

import stand
from reports import details, doc, esc, events, money, product_card, screenshots
from tools.blind_criteria import insert_criteria


def render(run):
    private = run / "private"
    public = run / "blind_report"
    technical = run / "technical_report"
    public.mkdir(exist_ok=True)
    technical.mkdir(exist_ok=True)
    key = stand.read(private / "blind_key.json")
    manifest = stand.read(private / "manifest.json")
    sections, summaries, links = [], [], []
    for ident, mapping in sorted(key.items()):
        case = stand.read(private / ident / mapping["1"] / "input.json")
        g, p = case["generation"], case["profile"]
        gender = {"female": "женский", "male": "мужской"}.get(p["gender"], p["gender"])
        arms = []
        for label in ("1", "2"):
            trial = private / ident / mapping[label]
            result_file = trial / "outfits_result.json"
            outfits = stand.read(result_file)["outfits"] if result_file.exists() else []
            state = stand.read(trial / "state.json")
            attempted = any(s["status"] == "failed" for s in state.values()) or state["outfits"]["status"] == "completed"
            blocks = [f'<article><h3>Вариант {label}</h3>']
            for rank in range(1, 4):
                outfit = next((o for o in outfits if o["rank"] == rank), None)
                if outfit is None:
                    blocks.append(f'<div class="outfit"><b>Образ {rank}</b><p class="muted">{"Нет результата" if attempted else "Не выполнялось"}</p></div>')
                    continue
                cards = []
                for item in outfit["items"]:
                    candidate_size = item.get("observed_size_candidate")
                    display_item = {**item, "recommended_size": f"{candidate_size} (метка продавца)" if candidate_size else None}
                    cards.append(product_card(run, display_item, public / "assets"))
                blocks.append(f'<div class="outfit"><b>Образ {rank} · товары {money(outfit["price"])}</b><p class="muted">Полная стоимость неизвестна</p><div class="products">{"".join(cards)}</div></div>')
            arms.append("".join(blocks)+"</article>")
        section = (f'<section id="{ident}"><h2>{ident}</h2><p>{esc(g["prompt"])}</p><p class="muted">Пол {esc(gender)} · {esc(g["season"])} · {esc(g["style"])} · бюджет {money(g["budget"])} · '
                   f'рост {esc(p["height"])} см · грудь/талия/бёдра {esc(p["chest"])}/{esc(p["waist"])}/{esc(p["hips"])} см · обувь {esc(p["shoe_size"])}</p><div class="pair">{"".join(arms)}</div></section>')
        sections.append(section)
        (public / f"{ident}.html").write_text(insert_criteria(doc(f"Архивный офисный сценарий {ident}", '<p>Условные образы. Оцениваются доступные фотографии и наблюдавшиеся характеристики.</p>'+section)), encoding="utf-8")
    (public / "index.html").write_text(insert_criteria(doc("Офисные образы — диагностическая оценка", '<p>Шесть парных сценариев на фиксированном архиве. Оцените доступные образы; отсутствие фотографии и результата укажите в таблице. Размеры и цены наблюдались в архиве, полная стоимость неизвестна.</p>'+"".join(sections))), encoding="utf-8")
    ratings = public / "ratings.csv"
    if not ratings.exists():
        with ratings.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file, delimiter=";")
            writer.writerow(["Сценарий", "Вариант", "Образ", "Оценщик", "Полнота (1–5)", "Офисная уместность (1–5)", "Пожелания и ограничения (1–5)", "Сочетаемость (1–5)", "Визуальная привлекательность (1–5)", "Готовность носить (1–5)", "Нет результата / нет фото", "Комментарий"])
            for ident in sorted(key):
                for label in (1, 2):
                    for rank in (1, 2, 3):
                        writer.writerow([ident, label, rank]+[""]*9)
    for entry in manifest["execution_order"]:
        ident = f'{entry["scenario"]}_{entry["variant"]}'
        trial = private / entry["scenario"] / entry["variant"]
        state = stand.read(trial / "state.json")
        parts = [details("Вход", stand.read(trial / "input.json")), details("Состояние", state), details("Исходный промпт", (trial / "system_prompt.txt").read_text(encoding="utf-8")), details("GigaChat и Backend", events(trial, "plans"))]
        files = {}
        for name in ("plans_result.json", "local_retrieval.json", "fashionclip_backend_request.json", "fashionclip_http_payload.json", "submitted_products.json", "fashionclip_response.json", "fashionclip_timing.json", "outfits_result.json"):
            p = trial / name
            files[name] = stand.read(p) if p.exists() else None
            parts.append(details(name, files[name]))
        plan = files["plans_result.json"] or {}
        generation = plan.get("generation_id")
        ranks = private / "ml_trace" / f"{generation}.json"
        parts.append(details("Внутреннее ранжирование FashionCLIP", stand.read(ranks) if ranks.exists() else {"status": "unavailable"}))
        outcome = files["outfits_result.json"] or {}
        submitted = files["submitted_products.json"] or []
        output = outcome.get("outfits", [])
        summaries.append({**entry, "states": state, "plan": (plan.get("contract") or {}).get("plan"), "plan_outcome": (plan.get("contract") or {}).get("outcome"),
                          "local_queries": len((files["local_retrieval.json"] or {}).get("queries", [])), "submitted": len(submitted),
                          "fashionclip_timing": files["fashionclip_timing.json"], "conditional_outfits": len(output), "strict_ready": 0,
                          "strict_checks": [o["strict_check"] for o in output], "new_market_http": 0})
        links.append(f'<li><a href="{ident}.html">{ident}</a> — {esc(state["plans"]["status"])} / {esc(state["market"]["status"])} / {esc(state["outfits"]["status"])}</li>')
        (technical / f"{ident}.html").write_text(doc(f"Диагностическая трассировка {ident}", "".join(parts)), encoding="utf-8")
    stand.write(technical / "summary.json", summaries)
    (technical / "index.html").write_text(doc("Техническая трассировка фиксированного каталога", '<p>Локальная выдача, 0 новых HTTP Маркета. Условные образы имеют статус UNVERIFIED. Все 12 попыток включены.</p><ul>'+"".join(links)+"</ul>"+details("Манифест", manifest)+details("Сводка", summaries)), encoding="utf-8")
    screenshots(run)
    shutil.make_archive(str(run / "blind_report"), "zip", root_dir=public)
