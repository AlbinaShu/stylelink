"""Render a P1 diagnostic from the actual trace and archived photos."""
import argparse
import base64
from collections import Counter
from statistics import median
from datetime import datetime, timezone, timedelta
import hashlib
import html
from io import BytesIO
import json
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stand
import reports


RATING_CRITERIA = (
    (
        'completeness', 'Полнота',
        'Насколько полностью собран комплект. Сравните его с перечнем обязательных позиций исходного задания; дополнительные вещи учитываются как необязательные.',
        'Представлено менее половины обязательных позиций либо образ отсутствует.',
        'Представлена как минимум половина обязательных позиций, но комплект неполный.',
        'Все обязательные позиции присутствуют.',
    ),
    (
        'context', 'Уместность',
        'Насколько образ соответствует заданному поводу, обстановке и уровню формальности. Оцените применимость к ситуации, указанной в исходном задании.',
        'Образ явно не подходит для заданной ситуации.',
        'Образ в целом применим, однако отдельные элементы снижают его уместность.',
        'Образ полностью уместен для заданной ситуации.',
    ),
    (
        'preferences', 'Пожелания и ограничения',
        'Насколько соблюдены заданные пользователем индивидуальные предпочтения и ограничения, включая стиль, цвета, фасоны, материалы, исключения, бюджет и размер при наличии подтверждённых данных. Обязательные позиции учитывайте в критерии «Полнота».',
        'Подтверждено нарушение хотя бы одного обязательного условия либо большинство индивидуальных пожеланий не выполнено.',
        'Соблюдение обязательных условий подтверждено, но часть индивидуальных пожеланий выполнена лишь частично.',
        'Все заданные пожелания выполнены и соблюдение всех обязательных ограничений подтверждено.',
    ),
    (
        'matching', 'Сочетаемость',
        'Насколько предметы образа гармонируют друг с другом по цвету, фактуре, стилю и соотношению силуэтов.',
        'Вещи заметно конфликтуют друг с другом.',
        'Сочетание в целом приемлемо, но один или несколько элементов выбиваются.',
        'Все предметы гармонично сочетаются между собой.',
    ),
    (
        'appearance', 'Визуальная привлекательность',
        'Эстетическое качество итогового образа по фотографиям. Оцените общее визуальное впечатление, качество стилизации и продуманность композиции в рамках эстетики задания.',
        'Образ визуально непривлекателен или выглядит стилистически непродуманным.',
        'Образ эстетически приемлем, но его визуальную композицию можно заметно улучшить.',
        'Образ выглядит эстетически привлекательным и продуманным в рамках заданной эстетики.',
    ),
)


def esc(value):
    return html.escape(str(value if value is not None else 'Неизвестно'), quote=True)


def j(value):
    return esc(json.dumps(value, ensure_ascii=False, indent=2))


def t(value):
    return datetime.fromisoformat(value)


def duration(seconds):
    if seconds is None:
        return 'Не измерено'
    if seconds < 60:
        return f'{seconds:.2f} с'.replace('.', ',')
    return f'{int(seconds // 60)} мин {seconds % 60:.1f} с'.replace('.', ',')


def span(first, last):
    return (t(last['at']) - t(first['at'])).total_seconds() if first and last else None


def money(v):
    return reports.money(v)


def table(headers, rows):
    return '<div class="scroll"><table><thead><tr>' + ''.join(f'<th>{esc(h)}</th>' for h in headers) + '</tr></thead><tbody>' + ''.join('<tr>' + ''.join(f'<td>{x}</td>' for x in r) + '</tr>' for r in rows) + '</tbody></table></div>'


def det(title, value):
    return f'<details><summary>{esc(title)}</summary><pre>{j(value)}</pre></details>'


def load_events(private):
    return [json.loads(line) for line in (private/'trace.jsonl').read_text(encoding='utf8').splitlines() if line]


def relevant_facts(product):
    return (product.get('raw_data') or {}).get('office_facts', [])


def collect_cards(events):
    rows = {}
    def ensure(event):
        key = (event.get('search_attempt'),event.get('sku') or event.get('url'))
        return rows.setdefault(key, {'attempt':event.get('search_attempt'), 'role':event.get('role'), 'sku':event.get('sku'), 'url':event.get('url'), 'provider_decision':None, 'guard_state':None})
    for e in events:
        if e['event']=='card_parsed':
            row = ensure(e); row['product'] = e['product']; row['attributes'] = e.get('attributes'); row['checked_at'] = e['at']
        if e['event']=='card_decision':
            row = ensure(e); row['provider_decision'] = e.get('decision'); row['provider_reason'] = e.get('reason')
            if e.get('product'):
                row['product'] = e['product']
        if e['event']=='season_card_decision':
            row = ensure(e)
            row['season_evidence'] = {key:e[key] for key in ('status','reason','target_seasons','declared_seasons','evidence')}
        if e['event']=='gender_unknown_retained':
            row = ensure(e); row['gender_unknown_retained'] = True; row['gender_evidence'] = e.get('evidence')
        if e['event']=='guard_decisions':
            for check in e['checks']:
                row = ensure({**e,'sku':check['sku']}); assessment = check.get('assessment') or check
                row['guard_state'] = assessment.get('state'); row['guard_reason'] = check.get('reason')
                row['gates'] = [{'id':g['key']['constraint_id'],'status':g['status'],'reason':g.get('reason_code'),'required':g['required']}
                                for g in assessment.get('gates',[])]
                row['guard_facts'] = check.get('facts')
    return list(rows.values())


def image_source(run,item):
    paths=reports.snapshots(run,item.get('image_url'))
    valid=[(p,reports.validated_extension(p)) for p in paths]
    valid=[(p,ext) for p,ext in valid if ext]
    if len(valid)!=1:
        return None, None
    p,ext=valid[0]
    mime={'jpg':'jpeg','png':'png','webp':'webp','gif':'gif'}[ext]
    return f'data:image/{mime};base64,{base64.b64encode(p.read_bytes()).decode()}',hashlib.sha256(p.read_bytes()).hexdigest()


def candidate_thumbnail(run, url):
    from PIL import Image, ImageOps

    valid = [p for p in reports.snapshots(run, url) if reports.validated_extension(p)]
    if len(valid) != 1:
        return None, None
    with Image.open(valid[0]) as original:
        preview = ImageOps.exif_transpose(original).convert('RGB')
        preview.thumbnail((240, 280))
        buffer = BytesIO()
        preview.save(buffer, format='JPEG', quality=82)
    return 'data:image/jpeg;base64,' + base64.b64encode(buffer.getvalue()).decode(), hashlib.sha256(valid[0].read_bytes()).hexdigest()


def candidate_flow(events, cards, ranking, outfits, run):
    storage = {str(row['product_id']): str(row['sku']) for event in events if event['event'] == 'storage_saved' for row in event['products']}
    product_ids = {sku: product_id for product_id, sku in storage.items()}
    backend = next((e['payload']['products'] for e in events if e['event'] == 'backend_request'), [])
    ml_input = next((e['payload']['products'] for e in events if e['event'] == 'http_request' and e['stage'] == 'fashionclip'), [])
    positions = {str(row['product_id']): position for position, row in enumerate(ml_input, 1)}
    ranking_by_id = {str(row['product_id']): row for row in (ranking or {}).get('products', [])}
    categories = {}
    for product in ml_input:
        product_id = str(product['product_id'])
        evaluation = ranking_by_id.get(product_id, {})
        if evaluation.get('score') is not None:
            categories.setdefault(product['category'], []).append((product_id, evaluation['score']))
    full_ranks = {product_id: rank for category in categories.values()
                  for rank,(product_id,_) in enumerate(sorted(category,key=lambda row:row[1],reverse=True),1)}
    combinations = (ranking or {}).get('ranked_combinations', [])
    final = {str(item['sku']): [outfit['rank'] for outfit in outfits if any(str(i['sku']) == str(item['sku']) for i in outfit['items'])] for outfit in outfits for item in outfit['items']}
    pictures = {}
    flow = []
    for initial_position, card in enumerate(cards, 1):
        sku = str(card.get('sku'))
        product = card.get('product') or {}
        url = product.get('image_url')
        picture, sha = candidate_thumbnail(run, url)
        pictures[initial_position] = picture
        product_id = product_ids.get(sku)
        ml = ranking_by_id.get(product_id, {})
        best = next((combo for combo in combinations if product_id in combo['product_ids']), None)
        flow.append({'initial_position': initial_position, 'search_attempt': card['attempt'], 'sku': sku,
                     'name': product.get('name'), 'category': product.get('category'), 'price': product.get('price'),
                     'url': card.get('url'), 'image_url': url, 'image_sha256': sha,
                     'provider_status': card.get('provider_decision'), 'backend_status': card.get('guard_state') or 'NOT_RUN',
                     'season_evidence': card.get('season_evidence'),
                     'model_identity': (product.get('raw_data') or {}).get('model_identity'),
                     'product_id': product_id, 'ml_input_position': positions.get(product_id),
                     'ml_category': ml.get('category'), 'ml_score': ml.get('score'), 'ml_category_rank': ml.get('category_rank'),
                     'ml_full_category_rank_reconstructed': full_ranks.get(product_id),
                     'ml_reason': ml.get('reason'), 'best_ranked_combination': best, 'final_outfits': final.get(sku, [])})
    return {'backend_order_matches_http': [x['product_id'] for x in backend] == [x['product_id'] for x in ml_input],
            'ml_input_count': len(ml_input), 'cards': flow}, pictures


def render_candidate_flow(cards, flow, pictures, ranking):
    records = flow['cards']
    counts = Counter(row['backend_status'] for row in records)
    photo_count = sum(row['image_sha256'] is not None for row in records)
    content = '<h2>Карточки и причины исключения</h2><p>Порядок соответствует разбору полных карточек в сохранённой трассировке. В столбце «Маркет» указано решение адаптера StyleLink после получения карточки. Backend выполняет следующую проверку кандидатов.</p>'
    content += table(['Статус','Что означает','Карточек'], [
        ['ELIGIBLE','Кандидат допущен текущими правилами к дальнейшему отбору и формированию образа. Допуск может учитывать явно разрешённые неизвестные атрибуты и соседний размер.',esc(counts['ELIGIBLE'])],
        ['REJECTED','Установлено нарушение обязательной проверки или товар относится к категории вне поискового плана.',esc(counts['REJECTED'])],
        ['UNVERIFIED','Доказательств для допуска недостаточно либо проверка соответствия поисковому плану не пройдена. Карточка дальше не передаётся.',esc(counts['UNVERIFIED'])],
        ['NOT_RUN','Backend не проверял карточку, например адаптер исключил её раньше.',esc(counts['NOT_RUN'])],
    ])
    content += '<p>retained — адаптер сохранил карточку, excluded — исключил. PASS — проверка пройдена, FAIL — проверка не пройдена, UNKNOWN — атрибут или доказательство неизвестны, NA — проверка неприменима. RETRIEVAL_MISMATCH — категория вне плана либо тип/категория не подтверждены. В этом эксперименте неизвестный состав единицы продажи и неизвестный пол при подтверждённом структурированном фильтре разрешены.</p>'
    content += f'<p>Фотографии доступны для {photo_count} из {len(records)} разобранных карточек из локального архива ML и отдельной загрузки изображений полученных товаров. Для остальных указаны ссылки и отметка об отсутствии фото.</p>'
    def photo(row, identify=False):
        src = pictures.get(row['initial_position'])
        identifier = f' id="candidate-photo-{row["initial_position"]}"' if identify else ''
        return f'<img class="candidate-photo"{identifier} src="{src}" alt="{esc(row.get("name"))}">' if src else '<span class="small">Фото не сохранено</span>'
    def link(row):
        return f'<a href="{esc(row["url"])}" target="_blank" rel="noopener">{esc(row["sku"])}</a><br>{esc(row["name"])}' if row.get('url') else esc(row['sku'])
    content += table(['№ / запрос','Фото','SKU / товар','Размеры, цена','Маркет','Backend','Проверки и причины'], [[f'{row["initial_position"]} / {esc(row["search_attempt"])}',photo(row,identify=True),link(row),esc(card.get('product',{}).get('sizes'))+'<br>'+esc(money(row['price'])),esc(row['provider_status']),esc(row['backend_status']),esc(card.get('provider_reason') or card.get('guard_reason') or ', '.join(g['id']+'='+g['status'] for g in card.get('gates',[]) if g['status'] in {'FAIL','UNKNOWN'}) or '—')+(det('Сезон: '+row['season_evidence']['status'],row['season_evidence']) if row['season_evidence'] else '')+(det('Модель / вариант',row['model_identity']) if row.get('model_identity') else '')+det('Характеристики и проверки',{'brand':(card.get('product') or {}).get('brand'),'attributes':card.get('attributes'),'guard_facts':card.get('guard_facts'),'gates':card.get('gates')})] for card,row in zip(cards,records)])
    if not ranking:
        return content
    reasons = {'category_limit':'За пределами лимита своей категории по оценке релевантности',
               'selected_for_combinations':'Допущен к перебору сочетаний', 'vector_unavailable':'Вектор изображения/текста недоступен', 'not_encoded':'ML не закодировал товар'}
    def selection(value):
        return f'Итоговый образ {value}' if isinstance(value,int) else {'shared_product':'Комбинация повторяет товар уже выбранного образа','outfit_count_limit':'Лимит числа образов достигнут до этой комбинации','quality_or_diversity_selection':'Не вошло в итоговый отбор с ограничениями качества и разнообразия','equal_score_diversity':'При равной оценке выбрана другая комбинация'}.get(value,str(value))
    ml_rows = sorted((row for row in records if row['ml_input_position'] is not None), key=lambda row:row['ml_input_position'])
    ml_reasons = Counter(row['ml_reason'] for row in ml_rows)
    content += f'<h2>Что поступило в FashionCLIP и почему выбраны эти вещи</h2><p>Фактическая последовательность HTTP-запроса к ML: {flow["ml_input_count"]} товаров. Совпадение порядка с Backend — {"да" if flow["backend_order_matches_http"] else "нет"}. Из них {ml_reasons["selected_for_combinations"]} вошли в перебор, {ml_reasons["category_limit"]} остались за пределами лимита категории. Балл товара — нормализованная близость его вектора к контексту запроса. Балл сочетания учитывает среднюю релевантность товаров и попарную сочетаемость (80% и 20%).</p>'
    if ranking.get('category_limits'):
        content += det('Лимиты по категориям и контрольные оценки',{'category_limits':ranking['category_limits'],'reference_scores':ranking.get('reference_scores',[])})
    content += '<p>Полный ранг восстановлен сортировкой сохранённых оценок с исходным порядком при равных значениях. Ранг допуска к сочетаниям взят непосредственно из ML-трассировки.</p>'
    content += table(['Позиция HTTP','Фото','SKU / товар','Категория','Оценка','Полный ранг / ранг допуска','Решение ML','Лучшее сочетание с товаром','Итоговый образ'], [[esc(row['ml_input_position']),photo(row),link(row),esc(row['ml_category']),esc(round(row['ml_score'],4) if row['ml_score'] is not None else None),esc(row['ml_full_category_rank_reconstructed'])+' / '+esc(row['ml_category_rank']),esc(reasons.get(row['ml_reason'],row['ml_reason'])),esc(f'№{row["best_ranked_combination"]["rank"]} · {selection(row["best_ranked_combination"]["selection"])}' if row['best_ranked_combination'] else 'Нет в сохранённом ранжировании'),esc(', '.join(map(str,row['final_outfits'])) or '—')] for row in ml_rows])
    products_by_id={row['product_id']:row for row in ml_rows}
    combos=ranking.get('ranked_combinations',[])
    content += f'<p>Ранжировано {len(combos)} сочетаний, исключено по бюджету {ranking.get("rejected_budget",0)}, по отсутствию векторов {ranking.get("rejected_vectors",0)}. Для бюджетных исключений сохранён общий счётчик. Для каждого прошедшего сочетания доступны ранг, оценка, SKU и фактическое решение отбора. Индивидуальное объяснение семантической оценки модели отсутствует; его можно исследовать по изображениям, запросу и сравнительным баллам.</p>'
    def combination_products(combo):
        parts=[]
        for pid in combo['product_ids']:
            row=products_by_id[pid]
            picture=(f'<img class="candidate-photo" loading="lazy" data-photo-ref="candidate-photo-{row["initial_position"]}" alt="{esc(row["name"])}">'
                     if pictures.get(row['initial_position']) else '<span class="small">Фото не сохранено</span>')
            parts.append(f'<div class="combination-item">{picture}<br>{link(row)}<br>{esc(money(row["price"]))}</div>')
        return '<div class="combination-items">'+''.join(parts)+'</div>'
    content += '<style>.combination-items{display:flex;flex-wrap:wrap;gap:10px}.combination-item{width:130px;font-size:12px}</style>'
    headers=['Ранг','Фотографии товаров','Оценка','Стоимость','Решение']
    page_size=50
    pages=[combos[index:index+page_size] for index in range(0,len(combos),page_size)] or [[]]
    content += '<details id="ranked-combinations"><summary>Все ранжированные сочетания FashionCLIP</summary>'
    content += '<p>Используйте страницы для просмотра всего ранжированного пула в порядке оценок.</p>'
    content += '<div class="combination-navigation"><button id="combination-prev" type="button">Предыдущая</button> <span id="combination-page"></span> <button id="combination-next" type="button">Следующая</button></div><div id="combination-view"></div>'
    for page_index, page in enumerate(pages):
        content += f'<template id="combination-template-{page_index}">'+table(headers,[
            [esc(c['rank']),combination_products(c),esc(round(c['score'],4)),esc(money(sum(products_by_id[pid]['price'] for pid in c['product_ids']))),esc(selection(c['selection']))]
            for c in page])+'</template>'
    content += '</details>'
    content += f'<script>const combinations=document.getElementById("ranked-combinations");const pageCount={len(pages)};let pageIndex=0;'
    content += """function renderCombinations(){if(!combinations.open)return;const view=document.getElementById("combination-view");view.replaceChildren(document.getElementById("combination-template-"+pageIndex).content.cloneNode(true));for(const img of view.querySelectorAll("[data-photo-ref]")){const source=document.getElementById(img.dataset.photoRef);if(source)img.src=source.src;}document.getElementById("combination-page").textContent=(pageIndex+1)+"/"+pageCount;document.getElementById("combination-prev").disabled=pageIndex===0;document.getElementById("combination-next").disabled=pageIndex===pageCount-1;}document.getElementById("combination-prev").onclick=()=>{if(pageIndex>0){pageIndex--;renderCombinations();}};document.getElementById("combination-next").onclick=()=>{if(pageIndex<pageCount-1){pageIndex++;renderCombinations();}};combinations.addEventListener("toggle",renderCombinations);renderCombinations();</script>"""
    return content


def make_report(run, *, download_final=False, download_candidate_images=False, visual_notes=None, ratings=None):
    private=run/'private'
    events=load_events(private)
    result=stand.read(private/'result.json') if (private/'result.json').is_file() else {'backend_status':'running','outfits':[]}
    manifest=stand.read(private/'manifest.json'); case=stand.read(private/'input.json'); budget=stand.read(private/'market_budget.json')
    outfits=result.get('outfits',[])
    specification=manifest.get('methodology_spec',{}).get('version','v0.1.3')
    scenario_id=case['id']
    rating_filename=f'{scenario_id}-ratings-v3.json' if specification=='v0.1.4' else f'{scenario_id}-ratings-v2.json'
    if manifest['settings'].get('alternative_search_enabled'):
        rating_filename=f'{scenario_id}-ratings-alternatives-v1.json'
    title='Повседневный образ для прогулки' if scenario_id=='P1-02' else 'Офисный smart casual'
    if manifest['settings'].get('alternative_search_enabled'):
        title += ' · альтернативные запросы'
    profile=case['profile']
    profile_text=(f"Женщина · {profile['height']} см · {profile['weight']} кг · {profile['chest']}/{profile['waist']}/{profile['hips']} см · "
                  f"{case['size_reference']} · обувь {profile['shoe_size']} · {profile['city']} · весна–осень · до {case['generation']['budget']:,} ₽. "
                  + ('Верх + брюки/джинсы + закрытая обувь. Верхняя одежда не требуется.' if scenario_id=='P1-02' else 'Верх + брюки + обувь.'))
    profile_text=profile_text.replace(',', ' ')
    ratings = ratings or {}
    expected_rating_fields = {f'{outfit["rank"]}-{key}' for outfit in outfits for key in [*(criterion[0] for criterion in RATING_CRITERIA), 'comment']}
    if ratings and (set(ratings) != expected_rating_fields or any(not isinstance(value, str) or (not key.endswith('-comment') and value not in {'', '0', '1', '2'}) for key, value in ratings.items())):
        raise ValueError('Rating file does not match the current rubric and outfits')
    if download_final and outfits:
        urls=sorted({i['image_url'] for o in outfits for i in o['items'] if i.get('image_url') and not reports.snapshots(run,i['image_url'])})
        reports.archive_images(run,len(urls),urls=urls)
    cards=collect_cards(events)
    if download_candidate_images:
        urls=sorted({row['product']['image_url'] for row in cards if row.get('product',{}).get('image_url')
                     and not reports.snapshots(run,row['product']['image_url'])})
        if urls:
            log=private/'image_http.json'
            previous=stand.read(log).get('count',0) if log.is_file() else 0
            reports.archive_images(run,previous+len(urls),urls=urls)
    by_sku={str(row['sku']):row for row in cards if row.get('sku') and row.get('guard_state')=='ELIGIBLE'}
    searches=[e for e in events if e['event']=='search_request']
    brand_pools=[e for e in events if e['event']=='brand_pool_selected']
    http=[e for e in events if e['stage']=='market' and e['event']=='http_request']
    http_replays=[e for e in events if e['stage']=='market' and e['event']=='http_replay']
    responses={e['http_attempt']:e for e in events if e['stage']=='market' and e['event']=='http_response'}
    gqs=[e for e in events if e['stage']=='gigachat' and e['event'] in {'request','repair_request','review_request','alternatives_request'}]
    grs=[e for e in events if e['stage']=='gigachat' and e['event'] in {'response','repair_response','review_response','error','repair_error','review_error','alternatives_response','alternatives_error'}]
    replay=[e for e in events if e['stage']=='gigachat' and e['event']=='response_replay']
    guard=[e for e in events if e['event'] in {'guard_decisions','search_error'}]
    fq=[e for e in events if e['stage']=='fashionclip' and e['event']=='http_request']
    fr=[e for e in events if e['stage']=='fashionclip' and e['event'] in {'http_response','http_error'}]
    completed=next((e for e in reversed(events) if e['event']=='generation_completed'),None)
    error=next((e for e in reversed(events) if e['event']=='pipeline_error'),None)
    last_market=guard[-1] if guard else list(responses.values())[-1] if responses else None
    elapsed=result.get('elapsed_ms')
    ready=(t(completed['at'])-t(result['started_at'])).total_seconds() if completed and result.get('started_at') else None
    ml_file=private/'ml_trace'/f"{result.get('generation_id')}.json"
    ranking=stand.read(ml_file) if ml_file.is_file() else None
    ml_by_id={x['product_id']:x for x in ranking.get('products',[])} if ranking else {}
    flow,pictures=candidate_flow(events,cards,ranking,outfits,run)
    status='COMPLETED' if result['backend_status']=='completed' else 'RUNNING' if result['backend_status']=='running' else 'BLOCKED'
    reason=(result.get('contract') or {}).get('outcome',{}).get('reason_code') or result.get('error_code') or budget.get('stop_reason')
    metrics={'backend_elapsed_ms':elapsed,'ready_to_display_seconds':ready,'gigachat_seconds':span(gqs[0] if gqs else None,grs[-1] if grs else None),'search_and_filter_seconds':span(searches[0] if searches else None,last_market),'fashionclip_seconds':span(fq[0] if fq else None,fr[-1] if fr else None),'post_fashionclip_until_ready_seconds':span(fr[-1] if fr else None,completed),'http_attempts':budget['http_count'],'http_statuses':dict(Counter(e['status'] for e in responses.values())),'card_rows':len(cards),'outfits':len(outfits),'backend_status':result['backend_status'],'stop_reason':reason,'time_zone':'Europe/Moscow'}
    continuation=manifest.get('continuation') or {}
    metrics['replayed_http_responses']=len(http_replays)
    metrics['prior_http_attempts']=continuation.get('prior_http_count',0)
    metrics['cumulative_http_attempts']=metrics['prior_http_attempts']+budget['http_count']
    metrics['prior_elapsed_ms']=continuation.get('prior_elapsed_ms',0)
    metrics['cumulative_active_seconds']=(metrics['prior_elapsed_ms']+elapsed)/1000 if elapsed is not None else None
    metrics['cumulative_ready_to_display_seconds']=metrics['prior_elapsed_ms']/1000+ready if ready is not None else None
    if continuation and result.get('finished_at'):
        prior_result=stand.read(Path(continuation['source_path'])/'private/result.json')
        metrics['wall_clock_seconds_including_interruption']=(t(result['finished_at'])-t(continuation.get('original_started_at',prior_result['started_at']))).total_seconds()
    report_start=datetime.now(timezone.utc)
    rows=[]
    for s in searches:
        a=s.get('search_attempt'); items=[c for c in cards if c['attempt']==a]
        reqs=[e for e in http if e.get('search_attempt')==a]
        old_reqs=[e for e in http_replays if e.get('search_attempt')==a]
        ends=[e for e in guard if e.get('search_attempt')==a]
        pages=[e for e in reqs+old_reqs if urlsplit(e['url']).path=='/search']
        rows.append({'attempt':a,'role':s['role'],'query':s['query'],'options':s['options'],'pages':len(pages),'http':len(reqs),'replayed_http':len(old_reqs),'parsed_cards':sum('product'in c for c in items),'provider_retained':sum(c.get('provider_decision')=='retained' for c in items),'guard_evaluated':any(e['event']=='guard_decisions' for e in ends),'guard_eligible':sum(c.get('guard_state')=='ELIGIBLE' for c in items),'guard_excluded':sum(c.get('guard_state')in {'UNVERIFIED','REJECTED'} for c in items),'seconds':span(s,ends[-1] if ends else None)})
    metrics['searches']=rows
    metrics['brand_pools']=[{k:e.get(k) for k in ('search_attempt','context','version','category','brand_count','glfilter')} for e in brand_pools]
    gaps=[span(a,b) for a,b in zip(http,http[1:])]
    metrics['requested_interval_seconds']=manifest['settings'].get('interval_min')
    metrics['http_start_gaps_seconds']={'count':len(gaps),'min':min(gaps) if gaps else None,'median':median(gaps) if gaps else None,'max':max(gaps) if gaps else None}
    metrics['plan_replayed']=bool(replay)
    metrics['gigachat_new_calls']=len(gqs)
    recorded_plan=private/'recorded_plan.json'
    if replay and recorded_plan.is_file():
        recorded=stand.read(recorded_plan)
        if recorded.get('source_request_at') and recorded.get('source_response_at'):
            metrics['gigachat_seconds']=(t(recorded['source_response_at'])-t(recorded['source_request_at'])).total_seconds()
    metrics['deferred_retries']=[]
    by_attempt={e['http_attempt']:e for e in http}
    for event in events:
        if event['event']!='deferred_retry_delegated':
            continue
        attempt=event['http_attempt']
        request=by_attempt.get(attempt)
        next_request=by_attempt.get(attempt+1)
        next_response=responses.get(attempt+1)
        metrics['deferred_retries'].append({
            'attempt':attempt,'status':event['status'],'reason':event['reason'],
            'next_attempt':next_request.get('http_attempt') if next_request else None,
            'actual_wait_after_response_seconds':span(event,next_request),
            'same_request':request['url']==next_request['url'] if request and next_request else None,
            'next_status':next_response.get('status') if next_response else None})

    metrics['brand_filter_enabled']=manifest['settings'].get('brand_filter',True)
    metrics['methodology_spec']=manifest.get('methodology_spec')
    metrics['photo_archive']=stand.read(private/'image_http.json') if (private/'image_http.json').is_file() else None
    stand.write(run/'technical_summary.json',metrics)
    stand.write(run/'actual_searches.json',rows)
    stand.write(run/'card_evidence.json',cards)
    stand.write(run/'candidate_flow.json',flow)
    stand.write(run/'http_evidence.json',[{'request':e,'response':responses.get(e['http_attempt'])} for e in http])
    if http_replays:stand.write(run/'replayed_http_evidence.json',http_replays)
    content=f'''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>StyleLink {esc(scenario_id)} · техническая диагностика</title><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#f8f7f3;color:#27322c;font:15px/1.55 system-ui,sans-serif}}main{{max-width:1230px;margin:auto;padding:38px 25px 70px}}h1{{font:clamp(34px,5vw,56px)/1.1 Georgia,serif;margin:10px 0 18px}}h2{{font:28px Georgia,serif;border-bottom:1px solid #d5d9d2;margin-top:40px;padding-bottom:9px}}h3{{margin:0;font-size:22px}}a{{color:#235840}}.small{{font-size:13px;color:#53615a}}.eyebrow{{text-transform:uppercase;letter-spacing:1.2px;font-size:12px;color:#235840;font-weight:bold}}.banner{{background:#e9efe8;border-left:5px solid #315d44;padding:15px;border-radius:4px}}.blocked{{border-color:#a94738;background:#f5e6e0}}.metrics{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:18px 0}}.metric,.look{{background:white;border:1px solid #d5d9d2;border-radius:8px;padding:18px}}.metric b{{display:block;font-size:26px}}.metric span{{font-size:13px;color:#53615a}}.brief{{font-size:18px;padding:20px;background:#fff;border:1px solid #d5d9d2;border-radius:8px}}.look{{margin:20px 0}}.lookhead{{display:flex;justify-content:space-between;align-items:center;gap:12px}}.total{{font-size:20px;font-weight:bold}}.products{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin-top:16px}}.product{{border:1px solid #e1e4dd;border-radius:7px;padding:10px;overflow:hidden}}.product img,.placeholder{{width:100%;height:255px;object-fit:contain;background:#f4f4f0;display:grid;place-items:center;text-align:center}}.name{{font-size:16px;font-weight:600;margin:9px 0}}.notes{{background:#f2f3ec;padding:13px;border-radius:6px;margin-top:15px}}.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;background:white;font-size:13px}}th,td{{padding:9px 10px;text-align:left;vertical-align:top;border-bottom:1px solid #d5d9d2;overflow-wrap:anywhere}}th{{background:#e8eee6}}details{{border:1px solid #dadfd7;background:white;border-radius:6px;padding:12px;margin:9px 0}}summary{{cursor:pointer;font-weight:600}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;max-height:520px;overflow:auto;font:12px Consolas,monospace}}.rating{{display:grid;grid-template-columns:2fr 1fr;gap:7px;max-width:700px}}button,input,textarea,select{{font:inherit}}select,textarea{{border:1px solid #cbd0c7;border-radius:4px;padding:6px}}button{{background:#28533d;color:white;border:0;border-radius:4px;padding:10px 15px;cursor:pointer}}@media(max-width:740px){{main{{padding:20px 12px}}.metrics{{grid-template-columns:1fr 1fr}}.products{{grid-template-columns:1fr 1fr}}.product img{{height:180px}}}}
    .rating{{grid-template-columns:minmax(0,1fr) minmax(155px,210px);gap:0 18px;max-width:none}}.rating-intro{{grid-column:1/-1;background:#f2f3ec;padding:12px;border-radius:6px;margin:6px 0 12px}}.rating-criterion{{padding:14px 0;border-bottom:1px solid #e1e4dd}}.rating-criterion label{{font-weight:600;font-size:16px}}.rating-criterion p{{margin:5px 0 8px}}.rating-scale{{margin:0;padding-left:20px;font-size:14px}}.rating-scale li{{margin:3px 0}}.rating select{{align-self:start;margin-top:14px;width:100%}}.rating textarea{{margin-top:12px;min-height:80px}}.rating-comment{{padding-top:12px;font-weight:600}}.candidate-photo{{width:100px;height:116px;object-fit:contain;background:#f4f4f0}}@media(max-width:600px){{.rating{{grid-template-columns:1fr}}.rating select{{margin:3px 0 14px}}.rating-criterion{{padding-bottom:8px}}}}
    </style></head><body><main><div class="eyebrow">StyleLink · {esc(scenario_id)} · техническая диагностика</div><h1>{esc(title)}</h1><div class="banner {'blocked' if status=='BLOCKED' else ''}"><b>{status}</b> · {esc(reason or 'Штатная обработка')} · спецификация {esc(specification)}, код {esc(manifest['commit'][:7])}. Интерпретация пожеланий передана GigaChat.</div><div class="metrics"><div class="metric"><b>{len(outfits)} / 3</b><span>итоговых образов</span></div><div class="metric"><b>{metrics['cumulative_http_attempts']}</b><span>HTTP Маркета</span></div><div class="metric"><b>{duration(metrics['cumulative_active_seconds'])}</b><span>полное время Backend</span></div><div class="metric"><b>{duration(metrics['cumulative_ready_to_display_seconds'])}</b><span>готовность к отображению</span></div></div><div class="brief">«{esc(case['prompt'])}»</div><p>{esc(profile_text)}</p><h2>Образы из реальной выдачи</h2>'''
    if (visual_notes or {}).get('summary'):
        content+=f'<div class="banner blocked"><b>Диагностический результат</b> · {esc(visual_notes["summary"])}</div>'
    manifest_images=[]
    if not outfits:
        content += '<div class="look">Образы не сформированы. Фотографии и итоговые стоимости отсутствуют.</div>'
    for outfit in outfits:
        content+=f'<article class="look"><div class="lookhead"><h3>Образ {outfit["rank"]}</h3><div class="total">{money(outfit["price"])}</div></div><div class="small">Оценка FashionCLIP {esc(outfit.get("score"))} · {len(outfit["items"])} позиций</div><div class="products">'
        for item in outfit['items']:
            source,digest=image_source(run,item); rec=by_sku.get(str(item['sku']),{}); facts=rec.get('guard_facts') or relevant_facts(rec.get('product',{})); ml=ml_by_id.get(item['product_id'],{})
            fvals={f['field']:f['value'] for f in facts}
            manifest_images.append({'sku':item['sku'],'image_url':item.get('image_url'),'sha256':digest,'status':'archived' if digest else 'unavailable'})
            picture=f'<img src="{source}" alt="{esc(item["name"])}">' if source else '<div class="placeholder">Фотография недоступна</div>'
            link=item.get('product_url'); title=f'<a href="{esc(link)}" target="_blank" rel="noopener">{esc(item["name"])}</a>' if link and urlsplit(link).scheme=='https' and urlsplit(link).hostname=='market.yandex.ru' else esc(item['name'])
            content+=f'<section class="product">{picture}<div class="name">{title}</div><div>{esc(item.get("brand"))} · {esc(item.get("category"))} · SKU {esc(item["sku"])}</div><b>{money(item["price"])}</b><div>Рекомендованный размер: {esc(item.get("recommended_size"))}</div><div>Доступные размеры: {esc(", ".join(map(str,item.get("available_sizes") or [])) or None)}</div><div>Наличие: {"подтверждено" if fvals.get("stock") is True else "неизвестно"}</div><div>Пол карточки: {esc(fvals.get("product_line"))}</div><div>Посадка: {esc(item.get("fit_status"))}</div><div class="small">Категорийный балл ML: {esc(ml.get("score",item.get("score")))} · место {esc(ml.get("category_rank"))}</div>'
            size_match=fvals.get('size_match')
            if isinstance(size_match,dict) and size_match.get('scope')=='card_variant':
                content+=f'<div class="notes">Подходящий размер есть в этой карточке: {esc(size_match.get("selected_size"))}. Размер исходного SKU: {esc(size_match.get("source_sizes"))}. Выберите необходимый вариант в карточке. Цена и наличие выбранного размерного варианта отдельно не подтверждены.</div>'
            content+=det('Факты и основания отбора',{'gates':rec.get('gates'),'facts':facts,'attributes':rec.get('attributes'),'ML':ml})+'</section>'
        content+='</div>'
        note=(visual_notes or {}).get(str(outfit['rank']))
        if note:content+=f'<div class="notes"><b>Техническая визуальная оценка</b><p>{esc(note)}</p></div>'
        else:content+='<div class="notes">Фактический комфорт и пропорции на фигуре требуют данных о посадке или примерки.</div>'
        content+=f'<details{" open" if outfit["rank"] == 1 else ""}><summary>Ручная оценка образа {outfit["rank"]} · критерии и шкала</summary><div class="rating">'
        content+='<div class="rating-intro"><b>Как оценивать · единая шкала</b><p>Ориентируйтесь на исходное задание и профиль пользователя. Для каждого критерия выберите 0, 1 или 2 (максимум 10 баллов за образ). Недостающие позиции учитывайте в критерии «Полнота». При подтверждённом нарушении обязательного пользовательского ограничения выставьте 0 в критерии «Пожелания и ограничения». Если сведений недостаточно для обоснованного балла, оставьте «Не оценено» и поясните причину в комментарии. Неизвестные размер или другой обязательный атрибут фиксируйте как неподтверждённые. Соответствие размера проверяется по товарным данным и меркам, фактическая посадка — посредством примерки.</p></div>'
        if ratings:
            values=[ratings[f'{outfit["rank"]}-{criterion[0]}'] for criterion in RATING_CRITERIA]
            total=sum(map(int,values)) if all(values) else None
            content+=f'<div class="rating-intro"><b>Сохранённая оценка Валерии от 23.12.2026</b> — {esc(str(total)+" / 10" if total is not None else "не все критерии оценены")}. Значения и комментарий перенесены из предоставленного JSON.</div>'
        for key,label,description,zero,one,two in RATING_CRITERIA:
            field=f'r{outfit["rank"]}-{key}'
            anchors=''.join(f'<li><b>{score}</b> — {esc(text)}</li>' for score,text in enumerate((zero,one,two)))
            score=ratings.get(f'{outfit["rank"]}-{key}','')
            options=''.join(f'<option value="{value}"{" selected" if value==score else ""}>{esc(title)}</option>' for value,title in [('', 'Не оценено'),('0','0 — не соответствует'),('1','1 — частично'),('2','2 — соответствует')])
            content+=f'<div class="rating-criterion" id="{field}-guide"><label for="{field}">{esc(label)}</label><p>{esc(description)}</p><ul class="rating-scale">{anchors}</ul></div><select id="{field}" aria-describedby="{field}-guide" data-rating="{outfit["rank"]}-{key}">{options}</select>'
        content+=f'<label class="rating-comment" for="r{outfit["rank"]}-comment">Комментарий</label><textarea id="r{outfit["rank"]}-comment" data-rating="{outfit["rank"]}-comment">{esc(ratings.get(f"{outfit['rank']}-comment", ""))}</textarea></div></details></article>'
    if outfits:content+='<button onclick="exportRatings()">Скачать оценки JSON</button><script>const key="stylelink-p101-'+run.name+'-rubric-v2";const fields=[...document.querySelectorAll("[data-rating]")];let saved={};try{saved=JSON.parse(localStorage.getItem(key)||"{}")}catch(e){};for(const f of fields){if(saved[f.dataset.rating]!==undefined)f.value=saved[f.dataset.rating];f.addEventListener("change",()=>{saved[f.dataset.rating]=f.value;try{localStorage.setItem(key,JSON.stringify(saved))}catch(e){}})}function exportRatings(){const data=Object.fromEntries(fields.map(f=>[f.dataset.rating,f.value]));const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));a.download="'+rating_filename+'";a.click();URL.revokeObjectURL(a.href)}</script>'
    content+='<h2>Время обработки</h2>'+table(['Этап','Измеренное время'],[[esc(a),esc(duration(b))] for a,b in [('Генерация, проверка и дополнение плана GigaChat',metrics['gigachat_seconds']),('Поиск Маркета и отбор Backend',metrics['search_and_filter_seconds']),('FashionCLIP',metrics['fashionclip_seconds']),('После FashionCLIP до готовности Backend',metrics['post_fashionclip_until_ready_seconds']),('Полная обработка Backend',elapsed/1000 if elapsed is not None else None),('Готовность к отображению',ready)]])
    content+='<p class="small">Отсчёт от начала локальной обработки Generation. Время готовности измерено по событию generation_completed; фактическая отрисовка frontend пользователя не измерялась. HTTP загрузки изображений в FashionCLIP входят во время ML. Паузы поиска входят в время поиска.</p>'
    if replay:content+='<p>Использован ранее записанный реальный ответ GigaChat. Новый вызов модели отсутствовал; запросы сохранены дословно.</p>'
    if continuation:
        content+=f'<p>Продолжение предыдущей попытки: {metrics["replayed_http_responses"]} успешных ответов восстановлено из сохранённых HTML; новых HTTP {budget["http_count"]}, всего за обе попытки {metrics["cumulative_http_attempts"]}. Суммарное активное время Backend {duration(metrics["cumulative_active_seconds"])}. Время от начала первой попытки с учётом перерыва {duration(metrics.get("wall_clock_seconds_including_interruption"))}.</p>'
    content+=det('Фактические интервалы между стартами HTTP',{'configured_seconds':metrics['requested_interval_seconds'],'measured':metrics['http_start_gaps_seconds']})
    if grs:
        stages={'request':'Первичная генерация','review_request':'Самопроверка','repair_request':'Дополнение плана','alternatives_request':'Дополнение альтернатив'}
        responses_by_type={'request':'response','review_request':'review_response','repair_request':'repair_response','alternatives_request':'alternatives_response'}
        call_details=[]
        for req in gqs:
            response=next((e for e in grs if e['event']==responses_by_type[req['event']] and t(e['at'])>=t(req['at'])),None)
            if not response:
                continue
            data={}
            try:
                data=json.loads(response.get('raw_content') or '{}')
            except (TypeError,ValueError):
                pass
            call_details.append({'stage':stages[req['event']],'seconds':span(req,response),
                'model':(response.get('sdk_response') or {}).get('model',req.get('model')),
                'verdict':data.get('verdict'),'items':data.get('items',[]),'requirements':data.get('requirements'),
                'findings':data.get('findings'),'usage':(response.get('sdk_response') or {}).get('usage')})
        metrics['gigachat_call_details']=call_details
        content+='<h2>Генерация и самопроверка GigaChat</h2>'+table(
            ['Этап','Модель','Время','Результат','Поисковые фразы'],
            [[esc(c['stage']),esc(c['model']),esc(duration(c['seconds'])),esc(c['verdict'] or 'План сформирован'),
              '<br>'.join(esc(i.get('category'))+' · '+esc(i.get('search_query')) for i in c['items'])+
              (det('Выделенные требования и найденные противоречия',{'requirements':c['requirements'],'findings':c['findings']}) if c['requirements'] is not None else '')] for c in call_details])
    content+='<h2>Поисковый план GigaChat</h2>'+table(['Категория','Тип','Сформированная фраза','Поиск'],[[esc(i['category']),esc(i['item_type']),esc(i['search_query']),esc('Выполнена попытка' if any(r['role']==i['category'] for r in rows) else 'NOT_RUN')] for i in result.get('search_items',[])])
    season_corrections = [c for event in events if event['event']=='plan_validation'
                          for c in event.get('validation',{}).get('season_corrections',[])]
    season_corrections += [event for event in events if event['event']=='yandex_season_query' and event['original']!=event['query']]
    if season_corrections:
        content+='<h2>Корректировки сезонности</h2>'+table(['Категория','До','После','Сезон пользователя','Причина'],
            [[esc(c['category']),esc(c['original']),esc(c['query']),esc(c['target']),esc(c['reason'])] for c in season_corrections])
    if brand_pools:
        content+='<h2>Применённые брендовые фильтры</h2>'+table(['Попытка','Повод / стиль','Категория','Число брендов','Версия'],[[esc(e.get('search_attempt')),esc(e.get('context')),esc(e.get('category')),esc(e.get('brand_count')),esc(e.get('version'))] for e in brand_pools])
        content+='<p class="small">Выбор основан на разметке кандидатов реестра, с проверенными ID Маркета. Соответствие конкретного товара стилю и посадке оценивается отдельно.</p>'
    elif not metrics['brand_filter_enabled']:
        content+='<h2>Брендовый фильтр</h2><p>Отключён. Брендовый ID не передавался в glfilter. Полученные карточки не исключались по списку разрешённых брендов.</p>'
    if metrics['deferred_retries']:
        content+='<h2>Ожидание доступности каталога</h2>'+table(
            ['HTTP ответа','Статус','Причина','Фактическая пауза','Повтор того же запроса','Статус повтора'],
            [[esc(r['attempt']),esc(r['status']),esc(r['reason']),esc(duration(r['actual_wait_after_response_seconds'])),
              esc(r['same_request']),esc(r['next_status'])] for r in metrics['deferred_retries']])
    content+='<h2>Фразы и результаты поиска</h2>'+table(['№','Роль','Фактическая фраза Backend','Страницы / новых / повтор ответа','Карточки / принятые Backend','Время'],[[esc(r['attempt']),esc(r['role']),esc(r['query']),esc(f"{r['pages']} / {r['http']} / {r['replayed_http']}"),esc(f"{r['parsed_cards']} / {r['guard_eligible'] if r['guard_evaluated'] else 'NOT_RUN'}"),esc(duration(r['seconds']))] for r in rows])
    for e in http:
        if e['path']=='/search':content+=det(f"Реальный HTTP-запрос №{e['http_attempt']} · {e.get('role')}",{'url':e['url'],'parameters':e['query'],'response':responses.get(e['http_attempt'])})
    content+=render_candidate_flow(cards,flow,pictures,ranking)
    if not outfits and by_sku:
        content+='<h2>Принятые товары до блокировки</h2><p>Это частичный пул кандидатов, который Backend успел принять. Комплекты из него не формировались. Ссылки открывают исходные карточки; доступные фотографии приведены в таблице кандидатов.</p>'
        content+=table(['SKU / товар','Бренд','Цена','Размер конкретного SKU','Состав по карточке','Фото на Маркете'], [[f'<a href="{esc(r["url"])}" target="_blank" rel="noopener">{esc(r["sku"])} · {esc(r["product"]["name"])}</a>',esc(r['product'].get('brand')),esc(money(r['product'].get('price'))),esc(next((f['value'] for f in r.get('guard_facts',[]) if f['field']=='variant_sizes'),None)),esc(next((f['value'] for f in r.get('guard_facts',[]) if f['field']=='material_include'),None)),f'<a href="{esc(r["product"]["image_url"])}" target="_blank" rel="noopener">Открыть фото</a>' if r['product'].get('image_url') and reports.image_allowed(r['product']['image_url']) else 'Недоступно'] for r in by_sku.values()])
    if visual_notes and 'diagnostic' in visual_notes:
        content+='<h2>Диагностические наблюдения</h2>'+''.join(f'<article class="look"><h3>{esc(n["title"])}</h3><p>{esc(n["proof"])}</p><p><b>Компонент</b> — {esc(n["component"])}</p><p><b>Правила</b> — {esc(n["rules"])}</p><p><b>Предложение</b> — {esc(n["fix"])}</p><p><b>Регрессия</b> — {esc(n["test"])}</p></article>' for n in visual_notes['diagnostic'])
    content+='<h2>Технические доказательства</h2>'
    for e in gqs:content+=det('Проверочный промпт GigaChat' if e['event']=='review_request' else 'Промпт дополнения альтернатив' if e['event']=='alternatives_request' else 'Фактический промпт, отправленный GigaChat',e.get('prompt'))
    for e in grs:content+=det('Ответ GigaChat на самопроверку' if e['event'] in {'review_response','review_error'} else 'Исходный ответ GigaChat',e.get('raw_content') or e)
    for e in replay:content+=det('Повторно использованный исходный ответ GigaChat',e)
    content+=det('Версии и конфигурация',{k:manifest.get(k) for k in ('commit','model','settings','methodology_spec','system_prompt_sha256')})+det('Итоговый статус Backend',{'status':result['backend_status'],'error':result.get('error_code'),'outcome':(result.get('contract')or{}).get('outcome'),'last_error':error})+det('FashionCLIP · ранжирование',ranking)+det('Контрольные суммы фотографий',manifest_images)
    content+=f'<p class="small">Источник товаров и фотографий — реальные карточки Яндекс Маркета, дата фиксации в журнале. Фотографии встроены из сохранённых ML-ответов или отдельной загрузки уже полученных карточек. При отсутствии фото отображается явная отметка. Техническая диагностика {esc(scenario_id)}. Снимки экранов каталога отсутствуют, HTTP и исходный HTML сохранены в журнале.</p></main></body></html>'
    (run/'report.html').write_text(content,encoding='utf8')
    stand.write(run/'image_evidence.json',manifest_images)
    metrics['report_rendered_at']=datetime.now(timezone.utc).isoformat()
    metrics['html_render_seconds']=(datetime.now(timezone.utc)-report_start).total_seconds()
    stand.write(run/'technical_summary.json',metrics)
    print('HTML',run/'report.html', 'outfits',len(outfits),'backend',status,'HTTP',budget['http_count'])

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--run',type=Path,required=True);p.add_argument('--download-final',action='store_true');p.add_argument('--download-candidate-images',action='store_true',help='Request missing photos only for already collected cards when authorized');p.add_argument('--visual-notes',type=Path);p.add_argument('--ratings',type=Path)
    a=p.parse_args();make_report(a.run.resolve(),download_final=a.download_final,download_candidate_images=a.download_candidate_images,visual_notes=stand.read(a.visual_notes) if a.visual_notes else None,ratings=stand.read(a.ratings) if a.ratings else None)
