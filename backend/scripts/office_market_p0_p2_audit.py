"""Offline audit of captured P0-P2 evidence. Performs no HTTP requests."""
import argparse
import json
import re
from pathlib import Path

from app.services.office.market_evidence import _specs
from scripts.office_market_p0_p2 import object_after, read, sha256, write


def widget_objects(document,key):
    for block in object_after(document,key):
        for value in block.values():
            if isinstance(value,dict):
                yield value


def audit(result, raw_dir):
    http={row['attempt']:row for row in result['http']}
    for row in http.values():
        if 'raw_file' in row and sha256((raw_dir/row['raw_file']).read_bytes())!=row['sha256']:
            raise ValueError('Raw response hash mismatch: '+row['raw_file'])
    cases=[];cards=[]
    for case in result['cases']:
        request=next((h for h in http.values() if h['case_id']==case['case_id'] and h.get('params')),None)
        if request and case.get('pages'):
            requested={s.split(':',1)[0]:set(s.split(':',1)[1].split(',')) for s in request['params']['glfilter']}
            page=case['pages'][0];size_id='73979751' if case['role']=='shoes' else '73979747'
            brand=page['brand_snapshots'];sizes=page['size_snapshots']
            cases.append({'case_id':case['case_id'],'search_attempt':request['attempt'],
                          'brand_checked_equals_requested':bool(brand) and all(set(s['checked'])==requested['7893318'] for s in brand),
                          'size_checked_equals_requested':bool(sizes) and all(set(s['checked'])==requested[size_id] for s in sizes),
                          'gender_checked_verified':page['gender_checked_verified']})
        for card in case.get('cards',[]):
            if not card.get('sku'):continue
            row=http[card['attempt']];document=(raw_dir/row['raw_file']).read_bytes().decode('utf-8',errors='replace');sku=card['sku']
            shops=[]
            for obj in widget_objects(document,'@card/ShopInfoBlock'):
                if str(obj.get('oskuId'))==sku:
                    value={key:obj.get(key) for key in ('oskuId','shopId','businessId','name')}
                    if value not in shops:shops.append(value)
            compose_ids=sorted({str(obj['composeId']) for obj in widget_objects(document,'@card/PriceOffer') if obj.get('composeId')})
            tables=[]
            for obj in widget_objects(document,'@card/SizeTableButtonV2'):
                data=obj.get('sizeTableV3DrawerData') or {};compose=(data.get('offerPlaces',{}).get('mainDefaultOffer') or {}).get('composeId')
                table=(data.get('sizeTableV3') or {}).get(str(compose)) or data.get('sizeTable') or {}
                value={'composeId':compose,'matches_price_composeId':str(compose) in compose_ids,'row_count':len(table.get('items',[])),
                       'header_cells':[cell.get('value') for item in table.get('header',[]) for cell in item.get('supplierData',[])],
                       'supplier_rows':[[cell.get('value') for cell in item.get('supplierData',[])] for item in table.get('items',[])]}
                if value not in tables:tables.append(value)
            unit=[]
            for name,value,display in _specs(document,sku):
                if re.search(r'комплект|единица продажи|количество|упаков',name,re.I):
                    item={'name':name,'value':value,'display':display}
                    if item not in unit:unit.append(item)
            gtin=list(dict.fromkeys(value for name,value,_ in _specs(document,sku) if name=='GTIN'))
            cards.append({'case_id':case['case_id'],'sku':sku,'attempt':row['attempt'],'raw_sha256':row['sha256'],
                          'sku_matched_shop_info':shops,'observed_price_compose_ids':compose_ids,'size_tables':tables,
                          'sku_bound_gtin_values':gtin,'unit_attribute_candidates':unit,
                          'displayed_delivery_options':card['delivery_display_quotes'],
                          'source_note':'Observed independent fields; no new guard facts, exact checkout offer binding and mandatory fees not inferred.'})
    return {'scope':'offline audit only','verified_raw_response_hashes':sum('raw_file' in row for row in http.values()),'facets':cases,'cards':cards}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--result',type=Path,required=True)
    parser.add_argument('--raw-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():raise FileExistsError(args.output)
    write(args.output,audit(read(args.result),args.raw_dir))
