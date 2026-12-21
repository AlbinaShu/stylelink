"""Bounded P0-P2 evidence acquisition using the unchanged Market provider.

Use --check for an offline preflight, --self-test for transport counters,
and --live only after authorization. Raw HTML stays in a fresh local directory.
"""
import argparse
import asyncio
import hashlib
import html
import json
import re
import subprocess
import time
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import requests

from app.services.marketplaces.brand_registry import load_yandex_brand_allowlist
from app.services.marketplaces.yandex_gender_registry import (
    card_gender_evidence, evaluate_gender_evidence, gender_filter_snapshots,
    load_yandex_gender_registry,
)
from app.services.marketplaces.yandex_market import YandexMarketMarketplace, normalize_brand
from app.services.marketplaces.yandex_size_registry import build_yandex_size_filter, load_yandex_size_registry
from app.services.office.context import build_task
from app.services.office.guard import assess_candidate, budget_gate
from app.services.office.market_evidence import _json_ld, _specs, candidate_from_product, capture_card_facts
from app.services.office.plan import validate_plan
from app.services.size_recommendation_service import SizeRecommendationService as B2


APP = Path(__file__).resolve().parents[1]
POOL_SHA = '4b6285ecd50295215d4de00cf4de4986409f691ac3faa6ae748e285367b9c092'
REGION = 35
TOTAL_LIMIT = 18
STAGE_LIMIT = 9
ROLE_LIMIT = 3
CAPTCHA_MARKERS = ('Вы не робот?', 'Are you not a robot?', 'Please confirm that you are not a robot')


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str)+'\n', encoding='utf-8')


def public_url(url):
    parsed = urlsplit(url or '')
    return f'{parsed.scheme}://{parsed.netloc}{parsed.path}' if parsed.netloc else parsed.path


def object_after(document, key):
    for match in re.finditer(r'"'+re.escape(key)+r'"\s*:\s*(\{)', document):
        try:
            value, _ = json.JSONDecoder().raw_decode(document, match.start(1))
            if isinstance(value, dict):
                yield value
        except ValueError:
            continue


def region_context(document):
    rows = list(object_after(document, 'GLOBAL_DELIVERY_POINT'))
    region_ids = sorted({str(row['regionId']) for row in rows if row.get('regionId') is not None})
    return {'region_ids':region_ids, 'region_id':REGION if region_ids==[str(REGION)] else None,
            'region_names':sorted({str(row['regionName']) for row in rows if row.get('regionName')}),
            'delivery_modes':sorted({str(row['selectedDeliveryType']) for row in rows if row.get('selectedDeliveryType')}),
            'address_prompt_present':'Укажите адрес' in document}


class RunStop(RuntimeError):
    """Stop all network activity, including further cases."""


class RoleLimit(RuntimeError):
    pass


class TransportCounter:
    def __init__(self, raw_dir):
        self.raw_dir = raw_dir
        self.rows = []
        self.active = None
        self.stop_reason = None

    def begin(self, case):
        self.active = case

    def counts(self):
        return {stage:sum(row['stage']==stage for row in self.rows) for stage in ('P1','P2')}

    def stop(self, reason):
        self.stop_reason = reason
        raise RunStop(reason)

    def flush(self):
        write(self.raw_dir/'http_attempts.json', {'attempt_count':len(self.rows),'stop_reason':self.stop_reason,'rows':self.rows})

    def wrap(self, original):
        def send(session, request, **kwargs):
            if self.stop_reason:
                raise RunStop(self.stop_reason)
            case = self.active
            if case is None:
                self.stop('no_active_case')
            url = urlsplit(request.url)
            if request.method!='GET' or url.scheme!='https' or url.hostname!='market.yandex.ru' or not (url.path=='/search' or url.path.startswith('/card/')):
                self.stop('unapproved_transport_target')
            if kwargs.get('verify') is False or session.get_adapter(request.url).max_retries.total!=0:
                self.stop('unverified_tls_or_hidden_http_retries')
            if len(self.rows)>=TOTAL_LIMIT:
                self.stop('global_http_limit')
            if self.counts()[case['stage']]>=STAGE_LIMIT or sum(row['case_id']==case['case_id'] for row in self.rows)>=ROLE_LIMIT:
                raise RoleLimit('stage_or_role_http_limit')
            # requests.get normally follows redirects. Disable them here, before
            # dispatch, so every attempted HTTP is counted, and any redirect stops.
            kwargs['allow_redirects'] = False
            row = {'attempt':len(self.rows)+1,'stage':case['stage'],'case_id':case['case_id'],
                   'at':utc(),'method':'GET','url':public_url(request.url),
                   'params':parse_qs(url.query) if url.path=='/search' else None,'status':None}
            self.rows.append(row)
            self.flush()  # Record the attempt before network I/O, even on a crash.
            started = time.monotonic()
            try:
                response = original(session,request,**kwargs)
                row['status'] = response.status_code
                body = response.content
                row['sha256'] = sha256(body)
                file = f'{row["attempt"]:02d}_{case["case_id"]}_{"search" if url.path=="/search" else "card"}.html'
                (self.raw_dir/file).write_bytes(body)
                row['raw_file'] = file
                document = body.decode('utf-8',errors='replace')
                if 300<=response.status_code<400:
                    row['redirect_target'] = public_url(response.headers.get('Location',''))
                    self.stop('access_or_other_redirect_http_'+str(response.status_code))
                if response.status_code in (401,403,407,429,451):
                    self.stop('access_denied_http_'+str(response.status_code))
                if any(marker in document[:10000] for marker in CAPTCHA_MARKERS) or re.search(r'<title>[^<]*(?:CAPTCHA|Капча|Проверка безопасности)[^<]*</title>',document[:10000],re.I):
                    self.stop('captcha_challenge')
                if response.status_code==200:
                    row['region'] = region_context(document)
                    if row['region']['region_id']!=REGION:
                        self.stop('krasnodar_region_unverified_or_mismatch')
                return response
            except Exception as exc:
                row['error_type'] = type(exc).__name__
                if isinstance(exc,(RunStop,RoleLimit)):
                    row['reason'] = str(exc)
                raise
            finally:
                row['elapsed_ms'] = round((time.monotonic()-started)*1000,2)
                self.flush()
        return send


def facet_observations(document, filter_id):
    if not filter_id:
        return []
    found=[]
    for match in re.finditer(r'\{\s*"id"\s*:\s*"'+re.escape(filter_id)+r'"',document):
        try:
            obj,_=json.JSONDecoder().raw_decode(document,match.start())
        except ValueError:
            continue
        values=obj.get('Values')
        if not isinstance(values,list):
            continue
        row={'name':obj.get('name'),'available':[str(v['id']) for v in values if isinstance(v,dict) and 'id' in v],
             'checked':[str(v['id']) for v in values if isinstance(v,dict) and 'id' in v and v.get('isChecked') is True]}
        if row not in found:
            found.append(row)
    return found


def card_observation(document, product_data, target, registry, checked, allowed, role, generation, task):
    sku=str(product_data['external_id']) if product_data.get('external_id') is not None else None
    gender=card_gender_evidence(document,sku)
    line_status=evaluate_gender_evidence(gender,target)
    copy=deepcopy(product_data)
    if checked and line_status=='PASS':
        copy['raw_data']['gender_evidence']={**gender,'status':'PASS','mapping_version':registry.version}
    facts=capture_card_facts(document,copy)
    copy['raw_data']['office_facts']=facts
    candidate=candidate_from_product(copy,task,generation,role)
    offers=[]
    for obj in _json_ld(document):
        if obj.get('@type')!='Product':continue
        entries=obj.get('offers');entries=entries if isinstance(entries,list) else [entries]
        for offer in entries:
            if isinstance(offer,dict):
                offers.append({'product_sku':obj.get('sku'),'offer_url':public_url(offer.get('url')), 'price':offer.get('price'),
                               'currency':offer.get('priceCurrency'),'availability':offer.get('availability'),'shippingDetails_present':'shippingDetails' in offer})
    # Keep product attributes, omit unrelated certificate/address/tracking data.
    selected=[]
    for name,value,display in _specs(document,sku):
        if name in {'Артикул Маркета','Бренд','Пол','Состав материала','Материал подкладки','Состав подкладки','GTIN','Размер','Цвет товара','Комплектация','Единица продажи','Количество в упаковке','Тип','Длина','Силуэт','Крой','Посадка','Стиль','Тип каблука','Высота каблука','Принт','Рисунок'}:
            row={'name':name,'value':value,'display':display}
            if row not in selected:selected.append(row)
    quotes=[]
    for options in object_after(document,'deliveryInfoOption'):
        for option in options.values():
            if not isinstance(option,dict):continue
            price=option.get('deliveryPrice') or {};model=option.get('baobabModel') or {}
            row={'type':option.get('deliveryType'),'display_price':price.get('value'),'currency':price.get('currency'),
                 'selected':model.get('selected'),'precise':model.get('precise')}
            if row not in quotes:quotes.append(row)
    brand=product_data.get('brand');brand_source=product_data.get('raw_data',{}).get('brand_source')
    fields={name:candidate.value(name) for name in ('variant_identity','product_line','category','item_type','stock','size_eligibility','price','currency','unit_contents','fee','variant_sizes')}
    return {'sku':sku,'name':product_data.get('name'),'url':public_url(product_data.get('product_url')),'brand':brand,
            'brand_source':brand_source,'brand_allowed':brand_source=='json_ld' and isinstance(brand,str) and normalize_brand(brand) in allowed,
            'gender_evidence':gender,'line_status':line_status,'jsonld_offers':offers,
            'observed_size_variants':product_data.get('raw_data',{}).get('variants',[]),'structured_attributes':selected,
            'delivery_display_quotes':quotes,'facts':facts,'verified_values':fields,
            'missing_core_fields':[field for field,value in fields.items() if value is None]}


class ObservedMarket(YandexMarketMarketplace):
    def configure_observation(self, case, generation, task, counter):
        self.case=case;self.generation=generation;self.task=task;self.counter=counter
        self.pages=[];self.cards=[];self.gender_checked=False

    async def _get_html(self,url,params=None):
        body=await super()._get_html(url,params)
        if url==self.SEARCH_URL:
            snapshots=gender_filter_snapshots(body,self._gender_registry.filter_id)
            desired=self._gender_registry.filter_for(self.case['role'],self.case['line'])
            ids=set(desired.split(':',1)[1].split(','));required=self._gender_registry.values[self.case['line']]
            self.gender_checked=bool(snapshots) and all(required in s['checked'] and set(s['checked'])==ids.intersection(s['available']) for s in snapshots)
            self.pages.append({'attempt':self.counter.rows[-1]['attempt'],'pagination':self._search_page_info(body),
                               'gender_snapshots':snapshots,'gender_checked_verified':self.gender_checked,
                               'brand_snapshots':facet_observations(body,self.BRAND_FILTER_ID),
                               'size_snapshots':facet_observations(body,self.case['size_filter'].split(':',1)[0])})
        return body

    def _parse_product_card(self,body):
        try:
            data=super()._parse_product_card(body)
            observation=card_observation(body,data,self.case['line'],self._gender_registry,self.gender_checked,
                                         self._allowed_brands,self.case['role'],self.generation,self.task)
            self.cards.append({'attempt':self.counter.rows[-1]['attempt'],**observation})
            return data
        except Exception as exc:
            self.cards.append({'attempt':self.counter.rows[-1]['attempt'],'parse_error':type(exc).__name__})
            raise


def preflight(archive):
    pools_path=archive/'brand_pools.json';pools=read(pools_path)['brand_pools']
    if sha256(pools_path.read_bytes())!=POOL_SHA:
        raise ValueError('Frozen H0 brand pools hash mismatch')
    registry=load_yandex_brand_allowlist(APP/'app/data/brand_registry.json')
    for pool in ('apparel','shoes'):
        if any(registry.get(row['label'])!=row['id'] for row in pools[pool]):
            raise ValueError('Frozen brand pool differs from verified registry')
    size_registry=load_yandex_size_registry(APP/'app/data/yandex_size_registry.json')
    gender_registry=load_yandex_gender_registry(APP/'app/data/yandex_gender_registry.json')
    private=archive/'runs/office-ab-final-resume-20261220/private'
    inputs={sid:read(private/sid/'A/input.json')['generation'] for sid in ('O01','O02','O03','O04')}
    generations={sid:SimpleNamespace(id='p0-p2-'+sid,**value) for sid,value in inputs.items()}
    tasks={sid:build_task(generation) for sid,generation in generations.items()}
    raw=read(private/'O01/A/queries_raw.json')
    validation=validate_plan(raw,tasks['O01'])
    if not validation.allow_http:
        raise ValueError('Frozen O01 A plan failed approved adapter')
    cases=[]
    for stage,name,sid,role,query in [('P1','male_top','O04','top','офисная рубашка'),('P1','female_dress','O02','dress','деловое платье'),('P1','female_outerwear','O03','outerwear','офисный пиджак'),
        *[('P2','O01_'+role,'O01',role,next(s.source_query for s in validation.manifest.slots if s.category==role)) for role in ('top','bottom','shoes')]]:
        g=generations[sid];target=B2.target_size_for_category(category=role,gender=g.gender,chest=g.chest,waist=g.waist,hips=g.hips,shoe_size=g.shoe_size)
        size_filter=build_yandex_size_filter(size_registry,role,target)
        if not size_filter:raise ValueError('B2 size filter unavailable for '+name)
        pool='shoes' if role=='shoes' else 'apparel'
        cases.append({'stage':stage,'case_id':name,'scenario':sid,'role':role,'query':query,'line':tasks[sid].target_line,
                      'target_size':target,'search_sizes':B2.search_sizes(target,role),'size_filter':size_filter,
                      'gender_filter':gender_registry.filter_for(role,tasks[sid].target_line),'brand_pool':pool,
                      'brand_count':len(pools[pool]),'price_to':g.budget if stage=='P2' else None})
    metadata={'app_sha':subprocess.check_output(['git','rev-parse','HEAD'],cwd=APP,text=True).strip(),
              'registry_version':gender_registry.version,'brand_pools_sha256':POOL_SHA,'region_id':REGION,'intended_delivery':'pickup',
              'exact_pickup_point':None,'region_policy':'verify GLOBAL_DELIVERY_POINT on every successful search/card; stop mismatch/unknown',
              'provider':'unchanged YandexMarketMarketplace.search_products','transport_limit':TOTAL_LIMIT,'stage_limit':STAGE_LIMIT,'role_limit':ROLE_LIMIT,
              'search_limit':2,'max_search_pages':1,'interval_seconds':[5,10],'price_policy':'P2 total budget as per-item upper bound, no extra price fallback',
              'source':'H0 frozen inputs and archived O01 A raw plan, no model calls','source_hashes':{'brand_pools':POOL_SHA,
              **{str(f.relative_to(private)).replace('\\','/'):sha256(f.read_bytes()) for f in (private/'O01/A/queries_raw.json',*[private/sid/'A/input.json' for sid in inputs])},
              **{name:sha256((APP/'app/data'/name).read_bytes()) for name in ('brand_registry.json','yandex_size_registry.json','yandex_gender_registry.json')}},
              'o01_plan':validation.manifest.record(),'cases':cases}
    return metadata,pools,size_registry,gender_registry,generations,tasks,validation.manifest


async def execute(prepared,raw_dir,output):
    meta,pools,size_registry,gender_registry,generations,tasks,o01_plan=prepared
    raw_dir.mkdir(parents=True,exist_ok=False)
    if output.exists():raise FileExistsError(output)
    counter=TransportCounter(raw_dir)
    result={'P0':meta,'started_at':utc(),'cases':[],'attempt_count':0,'stop_reason':None}
    o01_candidates={role:[] for role in ('top','bottom','shoes')}
    def persist():
        result.update(attempt_count=len(counter.rows),stop_reason=counter.stop_reason,http=counter.rows,stage_counts=counter.counts())
        write(output,result)
    persist()
    with patch.object(requests.sessions.Session,'send',counter.wrap(requests.sessions.Session.send)):
        for case in meta['cases']:
            entry={'case_id':case['case_id'],'stage':case['stage'],'role':case['role'],'status':'NOT_RUN'}
            result['cases'].append(entry)
            if counter.stop_reason:
                entry['reason']=counter.stop_reason;persist();continue
            counter.begin(case)
            market=ObservedMarket(allowed_brands={item['label']:item['id'] for item in pools[case['brand_pool']]},
                size_registry=size_registry,gender_registry=gender_registry,office_contract_enabled=True,
                min_request_interval_seconds=5,max_request_interval_seconds=10,search_limit=2,max_search_pages=1)
            task=tasks[case['scenario']];g=generations[case['scenario']]
            market.configure_observation(case,g,task,counter)
            start_count=len(counter.rows)
            retained=[]
            try:
                retained=await market.search_products(case['query'],fallback_category=case['role'],target_size=case['target_size'],
                    target_gender=case['line'],gender_source=task.line_source,price_to=case['price_to'])
                entry['status']='COMPLETED'
            except Exception as exc:
                entry.update(status='BLOCKED',reason=str(exc) if isinstance(exc,(RunStop,RoleLimit)) or str(exc).startswith('yandex_') else type(exc).__name__)
            entry.update(attempt_count=len(counter.rows)-start_count,pages=market.pages,cards=market.cards,
                         retained_skus=[str(p['external_id']) for p in retained],coverage=market.last_search_coverage)
            # Scope PASS is independent of complete offer/budget eligibility.
            entry['line_scope']='PASS' if market.gender_checked and any(card.get('line_status')=='PASS' for card in market.cards) else 'BLOCKED'
            if entry['status']=='COMPLETED' and not retained:entry.update(status='BLOCKED',reason='no_retained_card_within_limit')
            if case['stage']=='P2':
                slot=next(s for s in o01_plan.slots if s.category==case['role']);assessments=[]
                for p in retained:
                    candidate=candidate_from_product(p,task,g,case['role'],case['case_id'])
                    assessed=assess_candidate(task,o01_plan,slot,candidate)
                    assessments.append({'sku':candidate.sku,'variant':candidate.variant,'category':candidate.category,'actual_type':candidate.actual_type,
                                        'assessment':assessed.record(),'facts':[asdict(f) for f in candidate.facts]})
                    o01_candidates[case['role']].append((candidate,assessed.state))
                entry['candidate_assessments']=assessments
            persist()
    config=[]
    if all(o01_candidates.values()):
        for chosen in product(*(o01_candidates[role] for role in ('top','bottom','shoes'))):
            candidates=[c for c,_ in chosen];states=[state for _,state in chosen];status,reason,total=budget_gate(tasks['O01'],candidates)
            config.append({'skus':[c.sku for c in candidates],'candidate_states':states,'budget_status':status,'budget_reason':reason,
                           'budget_total_minor':total,'verified_complete':all(state=='ELIGIBLE' for state in states) and status=='PASS' and len({c.variant for c in candidates})==3})
    result['O01']={'returned_role_counts':{role:len(rows) for role,rows in o01_candidates.items()},'configurations':config,
                   'real_complete_configuration_verified':any(c['verified_complete'] for c in config),'status':'PASS' if any(c['verified_complete'] for c in config) else 'BLOCKED'}
    result['finished_at']=utc();persist()


def self_test():
    # No real transport. Verify cap, pre-dispatch accounting, explicit no redirect
    # and immediate global stop using requests.Response fixtures.
    from tempfile import TemporaryDirectory
    class Adapter:
        max_retries=SimpleNamespace(total=0)
    session=SimpleNamespace(get_adapter=lambda _:Adapter())
    request=requests.Request('GET','https://market.yandex.ru/search').prepare()
    with TemporaryDirectory() as tmp:
        counter=TransportCounter(Path(tmp));calls=[]
        def fake(session,request,**kw):
            calls.append(kw);assert kw['allow_redirects'] is False
            response=requests.Response();response.status_code=200;response._content=b'"GLOBAL_DELIVERY_POINT":{"regionId":35}'
            return response
        send=counter.wrap(fake)
        for stage in ('P1','P2'):
            for idx in range(3):
                counter.begin({'stage':stage,'case_id':stage+str(idx)})
                for _ in range(3):send(session,request,allow_redirects=True,verify=True)
                if len(calls)<18:
                    try:send(session,request,verify=True)
                    except RoleLimit:pass
                    else:raise AssertionError('role/stage limit not enforced')
        try:send(session,request,verify=True)
        except RunStop:pass
        else:raise AssertionError('global limit not enforced')
        assert len(calls)==18==len(counter.rows)
    for code,body in [(302,b''),(403,b''),(429,b''),(200,b'Are you not a robot?'),(200,b'"GLOBAL_DELIVERY_POINT":{"regionId":213}')]:
        with TemporaryDirectory() as tmp:
            counter=TransportCounter(Path(tmp));counter.begin({'stage':'P1','case_id':'test'});calls=[]
            def fake(session,request,**kw):
                calls.append(kw);response=requests.Response();response.status_code=code;response._content=body;response.headers['Location']='/showcaptcha';return response
            send=counter.wrap(fake)
            for _ in range(2):
                try:send(session,request,verify=True)
                except RunStop:pass
                else:raise AssertionError('access/region stop not enforced')
            assert len(calls)==1==len(counter.rows)
    print('Transport self-test PASS: 18 cap; per-role/stage cap; 302/403/429/CAPTCHA/region stop')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    actions=parser.add_mutually_exclusive_group(required=True)
    actions.add_argument('--check',action='store_true')
    actions.add_argument('--self-test',action='store_true')
    actions.add_argument('--live',action='store_true')
    parser.add_argument('--archive',type=Path)
    parser.add_argument('--raw-dir',type=Path)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if args.self_test:self_test()
    else:
        if not args.archive or not args.output:parser.error('--archive and --output are required')
        prepared=preflight(args.archive)
        if args.check:
            if args.output.exists():raise FileExistsError(args.output)
            write(args.output,prepared[0]);print('P0 offline checks PASS; 0 HTTP')
        else:
            if not args.raw_dir:parser.error('--raw-dir required for live')
            asyncio.run(execute(prepared,args.raw_dir,args.output))
