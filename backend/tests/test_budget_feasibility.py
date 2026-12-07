from copy import deepcopy
from app.services.budget_feasibility import bounds

def pool(**prices):
    return {c: {i: {"price": p} for i, p in enumerate(ps)}
            for c, ps in prices.items()}

def test_missing_category():
    assert bounds(10000, pool(top=[1200], bottom=[1800], outerwear=[2200], shoes=[]))["shoes"] == 4800

def test_multiple_missing():
    b = bounds(10000, pool(top=[2000], bottom=[2000], shoes=[], outerwear=[]))
    assert b["shoes"] == b["outerwear"] == 3000

def test_feasible():
    assert bounds(5000, pool(top=[1000], bottom=[1500], shoes=[2000])) == {"top":1500, "bottom":2000, "shoes":2500}

def test_over_budget():
    b = bounds(10000, pool(top=[2000], bottom=[2500], shoes=[4000], outerwear=[3000]))
    assert b["shoes"] == 2500
    assert b["top"] == 1000

def test_no_mutation():
    p = pool(top=[1000, 3000], bottom=[], shoes=[2000])
    before = deepcopy(p)
    bounds(5000, p)
    assert p == before

def test_unlimited():
    assert bounds(None, pool(top=[], shoes=[2000])) == {"top":None, "shoes":None}

def test_exhausted_residual():
    assert bounds(5000, pool(top=[4000], bottom=[3000], shoes=[]))["shoes"] == 0
