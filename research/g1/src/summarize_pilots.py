#!/usr/bin/env python3
"""Recalculate G1 development results using standard library only; no API."""
import csv
import json
from collections import Counter
from math import comb
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
RUNS = ("results_wide.csv", "results_quality_v2.csv", "results_short.csv")

def read_csv(name):
    with (ROOT / 'outputs/pilots' / name).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))

def exact_mcnemar(wins, losses):
    n = wins + losses
    return min(1., 2 * sum(comb(n,k) for k in range(min(wins,losses)+1)) / 2**n)

def analyze(name):
    rows = read_csv(name)
    pairs = {}
    for r in rows:
        assert r['mode'] in ('fixed', 'adaptive')
        pair = pairs.setdefault(int(r['scenario']), {})
        assert r['mode'] not in pair, 'duplicate arm'
        pair[r['mode']] = r
    assert len(rows) == 96 and set(pairs) == set(range(1,49))
    keys = ('budget','gender','chest','waist','hips','shoe_size','season','style','categories','oracle_feasible','oracle_minima')
    for p in pairs.values():
        assert set(p) == {'fixed','adaptive'}
        for k in keys:
            assert p['fixed'][k] == p['adaptive'][k], f'pair mismatch: {k}'
    assert all(int(r['infra_error']) == 0 and int(r['review_calls']) == 0 for r in rows)
    assert all(r['success'] in ('0','1') and r['oracle_feasible'] in ('0','1') for r in rows)
    n=len(pairs)
    counts = Counter((int(p['fixed']['success']),int(p['adaptive']['success'])) for p in pairs.values())
    w,l=counts[(0,1)],counts[(1,0)]
    result={'pairs':n,'both_success':counts[(1,1)],'adaptive_only':w,'fixed_only':l,'neither_success':counts[(0,0)],'delta_pp':100*(w-l)/n,'mcnemar_nominal_p':exact_mcnemar(w,l),'oracle_feasible':sum(int(p['fixed']['oracle_feasible']) for p in pairs.values()),'arms':{},'by_budget':{},'by_plan':{}}
    for mode in ('fixed','adaptive'):
        group=[r for r in rows if r['mode']==mode]
        ok=[r for r in group if int(r['success'])]
        assert all(float(r['price'])<=float(r['budget']) for r in ok)
        result['arms'][mode]=dict(success=len(ok),success_pct=100*len(ok)/n,logical_calls=sum(int(r['calls']) for r in group),mean_seconds=mean(float(r['seconds']) for r in group),mean_success_score=mean(float(r['score']) for r in ok) if ok else None,probes=sum(int(r['probes']) for r in group),transfer_events=sum(int(r['transfers']) for r in group),infeasible_probes=sum(int(r['probes']) for r in group if not int(r['oracle_feasible'])))
    for budget in sorted({int(float(r['budget'])) for r in rows}):
        group=[p for p in pairs.values() if float(p['fixed']['budget'])==budget]
        result['by_budget'][budget]={'n':len(group),**{m:sum(int(p[m]['success']) for p in group) for m in ('fixed','adaptive')}}
    for i in range(1,7):
        group=[pairs[j] for j in range((i-1)*8+1,i*8+1)]
        result['by_plan'][i]={'n':len(group),**{m:sum(int(p[m]['success']) for p in group) for m in ('fixed','adaptive')}}
    result['both_success_same_price_and_score']=sum(p['fixed']['price']==p['adaptive']['price'] and p['fixed']['score']==p['adaptive']['score'] for p in pairs.values() if p['fixed']['success']==p['adaptive']['success']=='1')
    return result

def main():
    data={'scope':'development; dependent variations within six plans; p-values nominal', 'runs':{name:analyze(name) for name in RUNS}}
    q=read_csv('query_comparison.csv')
    assert len(q)==40
    fields=('sampled','normalized','category_gender','usable_profile_1','usable_profile_2')
    data['query_comparison']={m:{k:sum(int(r[k]) for r in q if r['mode']==m) for k in fields} for m in ('long','short')}
    data['captures']={}
    for mode in ('long','short'):
        with (ROOT/'data/raw'/mode/'catalog_wide.jsonl').open(encoding='utf-8') as f:
            records=[json.loads(line) for line in f if line.strip()]
        data['captures'][mode]={'requests':len(records),'methods':dict(Counter(r['method'] for r in records)),'with_body':sum('body' in r for r in records)}
    print(json.dumps(data,ensure_ascii=False,indent=2))

if __name__=='__main__':
    main()
