from app.services.budget_allocator import BudgetAllocator


def candidates(*prices):
    return {i: {"price": price} for i, price in enumerate(prices)}


def test_fixed_does_not_transfer():
    a = BudgetAllocator(15000, ["top", "bottom", "shoes"], "fixed")
    assert a.redistribute({"top": candidates(1000, 2000, 3000),
                           "bottom": candidates(4000, 4500, 5000),
                           "shoes": {}}) == []
    assert a.limit("shoes") == 5000


def test_adaptive_preserves_three_candidates_and_total():
    a = BudgetAllocator(15000, ["top", "bottom", "shoes"], "adaptive")
    pool = {"top": candidates(1000, 2000, 3000, 4000),
            "bottom": candidates(4000, 4500, 5000), "shoes": {}}
    assert a.redistribute(pool) == [("top", "shoes", 2000)]
    assert [a.limit(c) for c in pool] == [3000, 5000, 7000]
    assert sum(a.caps.values()) == 1500000
    assert sum(a.allows("top", p["price"]) for p in pool["top"].values()) == 3


def test_no_donor():
    a = BudgetAllocator(15000, ["top", "bottom", "shoes"], "adaptive")
    assert a.redistribute({"top": candidates(1000), "bottom": {}, "shoes": {}}) == []


def test_rounding_and_multiple_recipients():
    a = BudgetAllocator("100.01", ["top", "bottom", "shoes"], "adaptive")
    a.redistribute({"top": candidates(1, 2, 3.001), "bottom": {}, "shoes": {}})
    assert sum(a.caps.values()) == 10001
    assert a.allows("top", 3.001)
    assert a.limit("top") == 3.01


def test_unlimited_budget():
    a = BudgetAllocator(None, ["top", "shoes"], "adaptive")
    assert a.allows("top", 100000)
    assert a.redistribute({"top": {}, "shoes": {}}) == []
