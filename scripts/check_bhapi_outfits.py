"""Bounded live BHAPI smoke check; never imports or calls a review provider.

Fetch once, then score saved products offline from paid services:
  python scripts/check_bhapi_outfits.py fetch --source-root PATH --pickup-point 305754
  python scripts/check_bhapi_outfits.py score --hf-home PATH
  python scripts/check_bhapi_outfits.py check-model --hf-home PATH
Artifacts stay in ignored .venv/bhapi-outfits-check/.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import ssl
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '.venv/bhapi-outfits-check'


def save(name, value):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


async def fetch(args):
    import httpx
    from dotenv import dotenv_values
    sys.path.insert(0, str(ROOT / 'backend'))
    from app.services.marketplaces.providers import BhapiWbCatalog, CallBudget, PaidTransport, ProviderError

    if (OUT / 'request.json').exists():
        raise SystemExit('Saved candidates already exist; use score to avoid new paid calls.')
    source = Path(args.source_root)
    values = {**dotenv_values(source / 'backend/.env.review'), **dotenv_values(source / 'backend/.env')}
    token = values.get('BHAPI_WB_TOKEN')
    if not token:
        raise SystemExit('BHAPI token missing')
    budget = CallBudget(36)
    requests = []

    async def bhapi_only(request):
        if request.url.host != 'bhapi.ru':
            raise AssertionError('Only BHAPI is allowed during catalog check')
        requests.append({'method': request.method, 'path': request.url.path})

    products = []
    seen = set()
    counts = {}
    queries = [('top', 'футболка женская'), ('bottom', 'джинсы женские'), ('shoes', 'кроссовки женские')]
    class DiagnosticTransport(httpx.AsyncHTTPTransport):
        async def handle_async_request(self, request):
            try:
                return await super().handle_async_request(request)
            except httpx.HTTPError as exc:
                print('BHAPI network failure: ' + type(exc).__name__ + ': ' + str(exc), flush=True)
                raise
    try:
        async with httpx.AsyncClient(timeout=90, follow_redirects=False, trust_env=False,
                                     transport=DiagnosticTransport(verify=ssl.create_default_context()),
                                     event_hooks={'request': [bhapi_only]}) as client:
            catalog = BhapiWbCatalog(PaidTransport(client, budget), token,
                                     limit=20, pickup_point_id=args.pickup_point)
            for category, query in queries:
                counts[category] = 0
                ids = await catalog.search_ids(query, fallback_category=category, price_to=6000)
                for sku in ids:
                    if counts[category] >= 6:
                        break
                    item = await catalog.get_product(sku, category)
                    if not item or item['category'] != category or sku in seen:
                        continue
                    seen.add(sku)
                    products.append({'product_id': str(uuid4()), **item})
                    counts[category] += 1
                print(json.dumps({'category': category, 'usable': counts[category],
                                  'bhapi_calls': budget.used}), flush=True)
    finally:
        save('catalog_summary.json', {'calls': budget.used, 'requests': requests,
                                      'counts': counts, 'apify_calls': 0,
                                      'pickup_point_id': args.pickup_point})
        save('products.json', products)
    allowed = {'product_id', 'name', 'category', 'price', 'image_url', 'description', 'colors'}
    save('request.json', {'generation_id': str(uuid4()),
                          'context': {'prompt': 'Повседневный женский образ для прогулки',
                                      'style': 'casual', 'budget': 15000},
                          'required_categories': [category for category, _ in queries],
                          'products': [{k: v for k, v in p.items() if k in allowed} for p in products],
                          'outfit_count': 3})


def score(args):
    # The ML stage has no paid API credentials and cannot call their hosts.
    # Keep an ASCII junction path intact for SentencePiece on Windows.
    hf_home = os.path.abspath(args.hf_home)
    if os.name == 'nt':
        import ctypes
        buffer = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetShortPathNameW(hf_home, buffer, len(buffer)):
            hf_home = buffer.value
    os.environ.update(HF_HOME=hf_home, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                      APIFY_API_TOKEN='', BHAPI_WB_TOKEN='', MPDOWN_API_KEY='')
    import urllib.request
    from urllib.parse import urlparse
    import httpx
    from unittest.mock import patch

    def deny_paid(*args, **kwargs):
        raise AssertionError('HTTP API calls are disabled during scoring')

    original_open = urllib.request.OpenerDirector.open

    def images_only(opener, fullurl, *a, **kw):
        url = fullurl.full_url if isinstance(fullurl, urllib.request.Request) else fullurl
        host = urlparse(url).hostname or ''
        if not any(host == d or host.endswith('.' + d) for d in ('wbbasket.ru', 'wildberries.ru')):
            raise AssertionError('Only marketplace image downloads are allowed')
        return original_open(opener, fullurl, *a, **kw)

    sys.path.insert(0, str(ROOT / 'ml'))
    with patch.object(httpx.Client, 'send', deny_paid), patch.object(httpx.AsyncClient, 'send', deny_paid), \
            patch.object(urllib.request.OpenerDirector, 'open', images_only):
        from app.model_runtime import get_outfit_models, _fetch_image
        from app.outfits import create_outfits
        from app.schemas import OutfitRequest
        models = get_outfit_models()
        print('Real FashionCLIP and translation model loaded from local cache', flush=True)
        if args.mode == 'check-model':
            return
        request = OutfitRequest.model_validate_json((OUT / 'request.json').read_text(encoding='utf-8'))
        # Run actual inference once; both selection counts share exactly these vectors.
        image_results = []
        def fetch_image(url):
            result = _fetch_image(url)
            image_results.append(result is not None)
            return result
        with patch('app.model_runtime._fetch_image', side_effect=fetch_image):
            vectors, query = models.encode_request(request.products, request.context)
        with patch.object(models, 'encode_request', return_value=(vectors, query)):
            one = create_outfits(request.model_copy(update={'outfit_count': 1}))
            three = create_outfits(request)
        ids = [i.product_id for o in three.outfits for i in o.items]
        assert len(ids) == len(set(ids)), 'Products repeat between outfits'
        by_id = {p.product_id: p for p in request.products}
        summary = {'one_outfit_count': len(one.outfits), 'three_outfit_count': len(three.outfits),
                   'products_encoded': len(vectors), 'images_loaded': sum(image_results),
                   'text_fallbacks': len(vectors) - sum(image_results), 'products_repeat': False,
                   'additional_bhapi_calls_for_three': 0, 'apify_calls': 0, 'outfits': []}
        for outfit in three.outfits:
            assert {i.category for i in outfit.items} == set(request.required_categories)
            price = sum(by_id[i.product_id].price for i in outfit.items)
            assert price <= request.context.budget
            summary['outfits'].append({'rank': outfit.rank, 'score': outfit.score, 'total_price': price,
                                       'items': [by_id[i.product_id].model_dump(mode='json') for i in outfit.items]})
        save('result.json', summary)
        print(json.dumps({**{k: v for k, v in summary.items() if k != 'outfits'},
                          'outfits': [{'rank': o['rank'], 'total_price': o['total_price'],
                                       'score': o['score']} for o in summary['outfits']]},
                         ensure_ascii=True, indent=2), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['fetch', 'score', 'check-model'])
    parser.add_argument('--source-root')
    parser.add_argument('--pickup-point', type=int)
    parser.add_argument('--hf-home')
    args = parser.parse_args()
    if args.mode == 'fetch':
        if not args.source_root or not args.pickup_point:
            parser.error('fetch requires --source-root and --pickup-point')
        asyncio.run(fetch(args))
    else:
        if not args.hf_home:
            parser.error('scoring requires --hf-home')
        score(args)
