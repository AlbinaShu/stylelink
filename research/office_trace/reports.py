"""Render private diagnostic and public blinded artifacts from local evidence only."""
import csv
import hashlib
import html
import json
import shutil
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from stand import STAGES, now, read, write
from blind_ratings import rating_controls, rating_fields, rating_script


CSS = """body{font:16px/1.5 system-ui,sans-serif;background:#f7f6f2;color:#242724;margin:0}main{max-width:1320px;margin:auto;padding:32px}h1{font:36px Georgia,serif}h2{border-bottom:1px solid #bbb}section{margin:24px 0}.pair{display:grid;grid-template-columns:1fr 1fr;gap:20px}article{background:white;border:1px solid #d4d8cf;padding:18px;border-radius:8px}.products{display:flex;flex-wrap:wrap;gap:12px}.product{width:150px;font-size:13px}.product img,.placeholder{height:150px;width:100%;object-fit:contain;background:#eee}.placeholder{display:grid;place-items:center;color:#666}.muted{color:#686b65}.outfit{border-top:1px solid #ddd;padding:12px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#eee;padding:10px}a{color:#315a42}table{border-collapse:collapse;width:100%}th,td{text-align:left;vertical-align:top;border-bottom:1px solid #ddd;padding:8px;overflow-wrap:anywhere}details{margin:10px 0}summary{cursor:pointer;font-weight:bold}@media(max-width:760px){.pair{grid-template-columns:1fr}}"""


def esc(value):
    return html.escape(str(value if value is not None else "Неизвестно"), quote=True)


def doc(title, body):
    return f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)}</title><style>{CSS}</style></head><body><main><h1>{esc(title)}</h1>{body}</main></body></html>'


def money(value):
    if not isinstance(value, (int, float)):
        return "Неизвестно"
    formatted = f"{value:,.0f}" if value == int(value) else f"{value:,.2f}"
    return formatted.replace(",", " ").replace(".", ",") + " ₽"


def details(title, value):
    return f'<details><summary>{esc(title)}</summary><pre>{esc(json.dumps(value, ensure_ascii=False, indent=2))}</pre></details>'


def events(trial, stage):
    path = trial / f"{stage}.jsonl"
    rows = []
    if path.exists():
        for index, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows.append({"stage": stage, "event": "trace_incomplete", "line": index})
    return rows


def trials(run):
    for entry in read(run / "private/manifest.json")["execution_order"]:
        yield run / "private" / entry["scenario"] / entry["variant"], entry


def image_allowed(url):
    try:
        p = urlsplit(url or "")
        host = p.hostname or ""
        return p.scheme == "https" and p.username is None and p.password is None and p.port in (None, 443) and any(host == d or host.endswith("."+d) for d in ("yandex.ru", "yandex.net"))
    except (TypeError, ValueError):
        return False


def image_urls(run):
    urls = set()
    for trial, _ in trials(run):
        for event in events(trial, "market"):
            if event["event"] == "page_inventory":
                urls.update(row["picture"] for row in event.get("preview_products", []) if isinstance(row.get("picture"), str))
            if event["event"] not in {"card_parsed", "card_decision"}:
                continue
            product = event.get("product") or {}
            if product.get("image_url"):
                urls.add(product["image_url"])
            for value in event.get("json_ld") or []:
                images = value.get("image") or []
                if isinstance(images, str):
                    images = [images]
                urls.update(image for image in images if isinstance(image, str))
    return sorted(urls)


def url_digest(url):
    return hashlib.sha256(url.encode()).hexdigest()


def snapshots(run, url):
    if not isinstance(url, str):
        return []
    digest = url_digest(url)
    files = [* (run / "private/ml_trace/images" / digest).glob("*.image"),
             * (run / "private/image_archive" / digest).glob("*.image")]
    return list({file.name: file for file in files}.values())


def validated_extension(file):
    from PIL import Image
    try:
        with Image.open(file) as img:
            extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif"}.get(img.format)
            img.verify()
            return extension
    except (OSError, ValueError):
        return None


def archive_images(run, limit, *, urls=None):
    """Separately approved photo requests for cards not already archived by ML."""
    import requests
    path = run / "private/image_http.json"
    log = read(path) if path.exists() else {"count": 0, "stop_reason": None, "requests": []}
    seen = {row["url"] for row in log["requests"]}
    for url in image_urls(run) if urls is None else urls:
        if log["stop_reason"] or log["count"] >= limit:
            break
        if snapshots(run, url) or url in seen or not image_allowed(url):
            continue
        row = {"url": url, "at": now(), "status": "started"}
        log["count"] += 1
        log["requests"].append(row)
        write(path, log)
        try:
            with requests.get(url, timeout=10, stream=True, allow_redirects=False) as response:
                row["http_status"] = response.status_code
                if response.status_code in (403, 429) or 300 <= response.status_code < 400:
                    log["stop_reason"] = "access_blocked_or_redirect"
                    row["status"] = "unavailable"
                elif response.status_code == 200 and response.headers.get("Content-Type", "").startswith("image/"):
                    data = bytearray()
                    for chunk in response.iter_content(65536):
                        data.extend(chunk)
                        if len(data) > 5_000_000:
                            break
                    if len(data) <= 5_000_000:
                        digest = hashlib.sha256(data).hexdigest()
                        file = run / "private/image_archive" / url_digest(url) / f"{digest}.image"
                        file.parent.mkdir(parents=True, exist_ok=True)
                        file.write_bytes(data)
                        row["status"] = "archived" if validated_extension(file) else "invalid_image"
                        row["sha256"] = digest
                    else:
                        row["status"] = "size_limit"
                else:
                    row["status"] = "unavailable"
        except requests.RequestException as error:
            row.update(status="unavailable", error_type=type(error).__name__)
        write(path, log)


def asset(run, url, destination):
    files = snapshots(run, url)
    if len(files) != 1:
        return None, "multiple_snapshots" if len(files) > 1 else "unavailable"
    extension = validated_extension(files[0])
    if not extension:
        return None, "invalid_image"
    name = f"{files[0].stem}.{extension}"
    destination.mkdir(exist_ok=True)
    if not (destination / name).exists():
        shutil.copyfile(files[0], destination / name)
    return f"assets/{name}", "archived"


def product_card(run, item, assets):
    photo, _ = asset(run, item.get("image_url"), assets)
    picture = f'<img src="{esc(photo)}" alt="Фото товара">' if photo else '<div class="placeholder">Фото недоступно</div>'
    link = item.get("product_url")
    title = esc(item.get("name"))
    if image_allowed(link):
        title = f'<a href="{esc(link)}" target="_blank" rel="noopener noreferrer">{title}</a>'
    return f'<div class="product">{picture}<div>{esc(item.get("brand"))} · {title}</div><b>{money(item.get("price"))}</b><div>Размер {esc(item.get("recommended_size"))}</div></div>'


def actual_search_phrases(trial):
    """Display decoded search phrases from actual HTTP requests and verified replays."""
    queries={}
    for event in events(trial,"market"):
        if event["event"] not in {"http_request","http_replay"}:continue
        url=urlsplit(event.get("url", ""))
        if url.path!="/search":continue
        params=dict(parse_qsl(url.query,keep_blank_values=True))
        phrase=params.get("text")
        if not phrase:continue
        role=event.get("role")
        ranges=queries.setdefault((role,phrase),[])
        window=(params.get("pricefrom"),params.get("priceto"))
        if window not in ranges:ranges.append(window)
    if not queries:return '<p class="muted">Поисковые запросы пока не отправлялись.</p>'
    names={"top":"Верх","bottom":"Низ","dress":"Платье","shoes":"Обувь","outerwear":"Верхняя одежда и жакеты","accessory":"Аксессуары"}
    rows=[]
    for (role,phrase),ranges in queries.items():
        windows=[]
        for low,high in ranges:
            if low and high:windows.append(f"{low}–{high} ₽")
            elif low:windows.append(f"от {low} ₽")
            elif high:windows.append(f"до {high} ₽")
            else:windows.append("без ценового фильтра")
        rows.append(f'<li><b>{esc(names.get(role,role))}</b> · {esc(phrase)}<br><span class="muted">{esc(", ".join(windows))}</span></li>')
    return '<details open><summary>Поисковые запросы к Яндекс Маркету</summary><ul>'+"".join(rows)+'</ul></details>'


def render_blind(run):
    public = run / "blind_report"
    public.mkdir(exist_ok=True)
    key = read(run / "private/blind_key.json")
    manifest = read(run / "private/manifest.json")
    settings = manifest["settings"]
    study_id = manifest.get("rating_study_id") or (manifest.get("source_plans") or {}).get("run") or run.name
    product_prices_only = settings.get("legacy_budget", False) or settings.get("budget_product_prices_only", False)
    sections = []
    for ident, mapping in sorted(key.items()):
        case = read(run / "private" / ident / mapping["1"] / "input.json")
        g, p = case["generation"], case["profile"]
        gender = {"female": "женский", "male": "мужской"}.get(p.get("gender"), p.get("gender"))
        arms = []
        for label in ("1", "2"):
            trial = run / "private" / ident / mapping[label]
            result = trial / "outfits_result.json"
            outcome = read(result) if result.exists() else {}
            states = read(trial / "state.json")
            statuses = {value["status"] for value in states.values()}
            empty_label = "Не выполнялось" if statuses == {"not_run"} else (
                "Нет результата" if "failed" in statuses or states["outfits"]["status"] == "completed" else "Формирование не завершено")
            outfits = outcome.get("outfits", []) if outcome.get("backend_status") == "completed" and outcome.get("status") == "completed" else []
            arm = [f'<article><h3>Вариант {label}</h3>',actual_search_phrases(trial)]
            for rank in range(1, 4):
                outfit = next((value for value in outfits if value["rank"] == rank), None)
                if outfit:
                    cards = "".join(product_card(run, item, public / "assets") for item in outfit["items"])
                    minor = outfit.get("confirmed_total_minor")
                    total = money(minor / 100) if isinstance(minor, int) else "Итоговая стоимость неизвестна"
                    if product_prices_only and isinstance(minor, int):
                        total += " · сумма цен товаров"
                    if not isinstance(minor, int) or minor / 100 != outfit["price"]:
                        total += f' · товары {money(outfit["price"])}'
                    arm.append(f'<div class="outfit"><b>Образ {rank} · {total}</b><div class="products">{cards}</div>{rating_fields(ident,label,rank,"ready")}</div>')
                else:
                    status="empty" if empty_label=="Нет результата" else "pending"
                    arm.append(f'<div class="outfit"><b>Образ {rank}</b><p class="muted">{empty_label}</p>{rating_fields(ident,label,rank,status)}</div>')
            arms.append("".join(arm) + "</article>")
        section = (f'<section id="{ident}"><h2>{ident}</h2><p>{esc(g["prompt"])}</p><p class="muted">Пол {esc(gender)} · {esc(g["season"])} · {esc(g["style"])} · бюджет {money(g["budget"])} · '
                   f'рост {esc(p["height"])} см · грудь/талия/бёдра {esc(p["chest"])}/{esc(p["waist"])}/{esc(p["hips"])} см · обувь {esc(p["shoe_size"])}</p><div class="pair">{"".join(arms)}</div></section>')
        sections.append(section)
        (public / f"{ident}.html").write_text(doc(f"Офисный сценарий {ident}", rating_controls()+section+rating_script(study_id)), encoding="utf-8")
    (public / "index.html").write_text(doc("Офисные образы StyleLink", '<p>Заполните оценки под каждым образом и скачайте HTML с результатами.</p>'+rating_controls()+"".join(sections)+rating_script(study_id)), encoding="utf-8")
    ratings = public / "ratings.csv"
    if not ratings.exists():
        with ratings.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file, delimiter=";")
            writer.writerow(["Сценарий", "Вариант", "Образ", "Оценщик", "Полнота (1–5)", "Офисная уместность (1–5)", "Пожелания и ограничения (1–5)", "Сочетаемость (1–5)", "Визуальная привлекательность (1–5)", "Готовность носить (1–5)", "Нет результата / нет фото", "Комментарий"])
            for ident in sorted(key):
                for display in (1, 2):
                    for rank in (1, 2, 3):
                        writer.writerow([ident, display, rank] + [""]*9)


def screenshots(run):
    public = run / "blind_report"
    key = read(run / "private/blind_key.json")
    result = {ident: {"status": "not_run"} for ident in key}
    eligible = [ident for ident, mapping in key.items() if any(
        any(stage["status"] in {"failed", "completed"} for stage in
            read(run / "private" / ident / variant / "state.json").values())
        for variant in mapping.values())]
    if eligible:
        try:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError:
                sys.path.insert(0, str(Path(__file__).resolve().parents[3] / ".browser-tools"))
                from playwright.sync_api import sync_playwright
            with sync_playwright() as playwright:
                chrome = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
                browser = playwright.chromium.launch(executable_path=str(chrome) if chrome.exists() else None, headless=True)
                try:
                    for ident in eligible:
                        page = browser.new_page(viewport={"width": 1440, "height": 1000})
                        try:
                            page.route("**/*", lambda route: route.continue_() if route.request.url.startswith("file:") else route.abort())
                            page.goto((public / f"{ident}.html").resolve().as_uri(), wait_until="load", timeout=15000)
                            loaded = page.locator("img").evaluate_all("imgs => imgs.map(i => i.complete && i.naturalWidth > 0)")
                            page.screenshot(path=str(public / f"{ident}.png"), full_page=True, timeout=15000)
                            result[ident] = {"status": "captured", "file": f"{ident}.png", "images_loaded": sum(loaded), "images_expected": len(loaded)}
                        except Exception as error:
                            result[ident] = {"status": "unavailable", "reason": type(error).__name__}
                        finally:
                            page.close()
                finally:
                    browser.close()
        except Exception as error:
            for ident in eligible:
                if result[ident]["status"] == "not_run":
                    result[ident] = {"status": "unavailable", "reason": type(error).__name__}
    write(public / "screenshots.json", result)
    write(run / "technical_report/screenshots.json", {"report": result,
          "market_site": {"status": "unavailable", "reason": "Backend HTTP response only"},
          "app_ui": {"status": "unavailable", "reason": "isolated Backend pipeline"}})


def summarize_products(run, trial):
    rows = []
    log = events(trial, "market")
    for event in log:
        if event["event"] != "card_parsed":
            continue
        p = event["product"]
        decisions = [row for row in log if row["event"] == "card_decision" and row.get("search_attempt") == event.get("search_attempt") and row.get("url") == event.get("url")]
        checks = [check for row in log if row["event"] == "guard_decisions" and row.get("search_attempt") == event.get("search_attempt") for check in row["checks"] if check["sku"] == event["sku"]]
        rows.append({"search_attempt": event.get("search_attempt"), "source_query_id": event.get("source_query_id"), "sku": event["sku"],
                     "product": p, "attributes": event["attributes"], "provider_decisions": decisions, "guard_checks": checks,
                     "image_status": "available" if len(snapshots(run, p.get("image_url"))) == 1 else "unknown_or_unavailable"})
    return rows


def render_technical(run):
    private = run / "private"
    technical = run / "technical_report"
    technical.mkdir(exist_ok=True)
    links, summary = [], []
    for trial, entry in trials(run):
        ident = f'{entry["scenario"]}_{entry["variant"]}'
        state = read(trial / "state.json")
        parts = [details("Входные пользовательские данные", read(trial / "input.json")), details("Состояние стадий", state),
                 details("Версия системного промпта", (trial / "system_prompt.txt").read_text(encoding="utf-8"))]
        results = {}
        for stage in STAGES:
            path = trial / f"{stage}_result.json"
            results[stage] = read(path) if path.exists() else None
            parts.extend([details(f"{stage} — результат и контракт", results[stage]), details(f"{stage} — журнал этапов", events(trial, stage))])
        for filename, label in (("outfits_original_result.json", "Исходная проверка образов до изменения правила бюджета"),
                                ("outfits_original.jsonl", "Исходный журнал FashionCLIP"),
                                ("recorded_ml.json", "Запрос и ответ FashionCLIP, воспроизведённые при повторной проверке"),
                                ("original_plan/plans_result.json", "Исходная проверка поискового плана"),
                                ("original_plan/plans.jsonl", "Исходный ответ GigaChat и журнал проверки")):
            path = trial / filename
            if path.exists():
                value = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.suffix == ".jsonl" else read(path)
                parts.append(details(label, value))
        products = summarize_products(run, trial)
        rows = []
        for record in products:
            p = record["product"]
            picture, _ = asset(run, p.get("image_url"), technical / "assets")
            image = f'<img src="{esc(picture)}" width="85" alt="Фото">' if picture else "Фото отсутствует"
            rows.append(f'<tr><td>{esc(record["search_attempt"])} / {esc(record["sku"])}</td><td>{image}<br>{esc(p.get("name"))}<br>{esc(p.get("brand"))}</td><td>{money(p.get("price"))}<br>{esc(p.get("sizes"))}<br>{esc(p.get("product_url"))}</td><td>{details("Решения и характеристики", record)}</td></tr>')
        parts.append('<h2>Все разобранные карточки</h2><table><tr><th>Попытка / SKU</th><th>Товар</th><th>Цена, размеры, ссылка</th><th>Решения и данные</th></tr>' + "".join(rows) + '</table>')
        # Inventory shows URLs for cards never fetched because of pagination, filters or access stop.
        log = events(trial, "market")
        inventory = [{"search_attempt": page.get("search_attempt"), "page": page["page"],
                      "preview_products": page.get("preview_products", []),
                      "unfetched_links": [url for url in page["card_links"] if not any(e.get("search_attempt") == page.get("search_attempt") and e.get("url") == url and e["event"] in {"card_parsed", "card_decision"} for e in log)]}
                     for page in log if page["event"] == "page_inventory"]
        parts.append(details("Ссылки выдачи без полученных карточек (характеристики неизвестны)", inventory))
        generation = trial / "generation.json"
        ml = private / "ml_trace" / f'{read(generation)["generation_id"]}.json' if generation.exists() else None
        parts.append(details("FashionCLIP: внутренние оценки и ранжирование", read(ml) if ml and ml.exists() else {"status": "unavailable", "reason": "not_run_or_ml_trace_missing"}))
        parts.append(f'<p><a href="../private/{entry["scenario"]}/{entry["variant"]}/">Папка первичных артефактов</a></p>')
        (technical / f"{ident}.html").write_text(doc(f"Трассировка {ident}", "".join(parts)), encoding="utf-8")
        write(technical / f"{ident}_products.json", products)
        outcome = next((results[s] for s in reversed(STAGES) if results[s]), {})
        diagnostic = [{"component": e["stage"], "event": e["event"],
                       **{name: e[name] for name in ("error_type", "error_code", "reason", "stop_reason", "backend_stage", "outcome") if name in e}}
                      for stage in STAGES for e in events(trial, stage)
                      if e["event"] in {"error", "http_error", "pipeline_error", "search_error", "search_blocked", "trace_incomplete"}]
        contract_outcome = (outcome.get("contract") or {}).get("outcome") or {}
        if contract_outcome.get("reason_code") in {"ATTR_UNKNOWN", "WEARER_DATA_MISSING", "BUDGET_UNKNOWN", "TARGET_UNKNOWN"}:
            diagnostic.append({"component": "insufficient_data", "outcome": contract_outcome})
        if contract_outcome.get("reason_code") == "ASSEMBLER_COVERAGE_LIMIT":
            diagnostic.append({"component": "fashionclip", "outcome": contract_outcome})
        http = [e for e in log if e["event"] == "http_request"]
        replies = [e for e in log if e["event"] == "http_response"]
        guard_checks = [check for row in log if row["event"] == "guard_decisions" for check in row["checks"]]
        submission = (results["market"] or {}).get("contract") or {}
        summary.append({**entry, "states": state, "card_occurrences": len(products), "outfit_count": len((results["outfits"] or {}).get("outfits", [])),
                        "search_http_count": sum(e.get("path") == "/search" for e in http), "http_count": len(http),
                        "http_response_ms": sum(e.get("elapsed_ms", 0) for e in replies),
                        "stage_elapsed_ms": {stage: (results[stage] or {}).get("elapsed_ms") for stage in STAGES},
                        "guard_checks_count": len(guard_checks), "fashionclip_input_count": len(submission.get("submitted", [])),
                        "outcome": contract_outcome or None, "error_type": outcome.get("error_type"), "diagnostics": diagnostic})
        links.append(f'<li><a href="{ident}.html">{ident}</a> — {esc(state["plans"]["status"])} / {esc(state["market"]["status"])} / {esc(state["outfits"]["status"])}</li>')
    write(technical / "summary.json", summary)
    image_inventory = [{"url": url, "files": [str(path.relative_to(run)) for path in snapshots(run, url)],
                        "status": "archived" if len(snapshots(run, url)) == 1 else "multiple_snapshots" if snapshots(run, url) else "unavailable"} for url in image_urls(run)]
    write(technical / "images.json", image_inventory)
    body = '<p>Включены все 12 попыток. Неизвестные данные и этапы без запуска остаются в журнале.</p><ul>' + "".join(links) + '</ul>'
    body += details("Ограничения и итог по каждой попытке", summary) + details("Изображения", image_inventory) + details("Лимит HTTP Маркета", read(private / "market_budget.json"))
    (technical / "index.html").write_text(doc("Техническая трассировка StyleLink", body), encoding="utf-8")


def render(run):
    render_blind(run)
    render_technical(run)
    screenshots(run)
    shutil.make_archive(str(run / "blind_report"), "zip", root_dir=run / "blind_report")
