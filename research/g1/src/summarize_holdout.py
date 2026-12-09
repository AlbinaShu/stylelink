#!/usr/bin/env python3
"""Offline G1 holdout statistics; exact binomial bounds, conditional on iid pairs."""
import argparse
import csv
import json
from collections import Counter
from math import comb
from pathlib import Path

def cdf(k,n,p):
    return sum(comb(n,j)*p**j*(1-p)**(n-j) for j in range(k+1))

def inverse_cdf(k,n,target):
    lo,hi=0.,1.
    for _ in range(70):
        mid=(lo+hi)/2
        if cdf(k,n,mid)>target:
            lo=mid
        else:
            hi=mid
    return (lo+hi)/2

def cp(k,n,alpha=.025):
    # 97.5% two-sided marginal interval, Bonferroni for two marginals.
    return (0. if k==0 else inverse_cdf(k-1,n,1-alpha/2),
            1. if k==n else inverse_cdf(k,n,alpha/2))

def summary(pairs):
    n=len(pairs)
    if n!=60:
        raise ValueError("Require all 60 prespecified pairs")
    counts=Counter(pairs)
    wins,losses=counts[(0,1)],counts[(1,0)]
    a,b=wins+losses,min(wins,losses)
    p=min(1.,2*sum(comb(a,k) for k in range(b+1))/2**a)
    lw,uw=cp(wins,n)
    ll,ul=cp(losses,n)
    low,high=lw-ul,uw-ll
    return dict(n=n, fixed_success=counts[(1,0)]+counts[(1,1)],
        adaptive_success=counts[(0,1)]+counts[(1,1)],
        wins=wins,losses=losses,both_success=counts[(1,1)],
        neither=counts[(0,0)],delta_pp=100*(wins-losses)/n,
        mcnemar_p_nominal=p,ci95_conservative_pp=[100*low,100*high],
        observed_target_met=(wins-losses)/n>=.10,
        superiority_nominal=(p<.05 and wins>losses),
        minimum_effect_nominal=low>=.10,
        assumption="iid pairs; shared catalogs or queries may invalidate inference; synthetic distribution only")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("results",type=Path,help="CSV with case, mode, success, infra_error; include invalid-plan failures")
    args=parser.parse_args()
    pairs={}
    with args.results.open(encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            case=int(r["case"])
            mode=r["mode"]
            if int(r["infra_error"]):
                raise ValueError("Infrastructure failure; no confirmatory conclusion")
            if mode not in {"fixed","adaptive"} or r["success"] not in {"0","1"}:
                raise ValueError("Invalid arm or success")
            pair=pairs.setdefault(case,{})
            if mode in pair:
                raise ValueError("Duplicate arm")
            pair[mode]=int(r["success"])
    if set(pairs)!=set(range(1,61)) or any(set(p)!={"fixed","adaptive"} for p in pairs.values()):
        raise ValueError("Incomplete prespecified pairs")
    print(json.dumps(summary([(p["fixed"],p["adaptive"]) for p in pairs.values()]),indent=2))

if __name__=="__main__":
    main()
