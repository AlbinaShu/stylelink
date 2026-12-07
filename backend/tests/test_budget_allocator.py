from app.services.budget_allocator import BudgetAllocator


def candidates(*prices):
    return {i: {"price": price} for i, price in enumerate(prices)}


def test_fixed_does_not_transfer():
    a = BudgetAllocator(15000, ["top", "bottom", "shoes"], "fixed")
    assert a.redistribute({"top": candidates(1000, 2000, 3000),
                           "bottom": candidates(4000, 4500, 5000),
                           "shoes": {}}) == []
    assert a.limit("shoes") == 5000


def test_adaptive_preserves_one_candidate_and_total():
    a = BudgetAllocator(15000, ["top", "bottom", "shoes"], "adaptive")
    pool = {"top": candidates(1000, 2000, 3000, 4000),
            "bottom": candidates(4000, 4500, 5000), "shoes": {}}
    assert a.redistribute(pool) == [("top", "shoes", 4000), ("bottom", "shoes", 1000)]
    assert [a.limit(c) for c in pool] == [1000, 4000, 10000]
    assert sum(a.caps.values()) == 1500000
    assert sum(a.allows("top", p["price"]) for p in pool["top"].values()) == 1


def test_no_donor():
    a = BudgetAllocator(15000, ["top", "bottom", "shoes"], "adaptive")
    assert a.redistribute({"top": {}, "bottom": {}, "shoes": {}}) == []


def test_rounding_and_multiple_recipients():
    a = BudgetAllocator("100.01", ["top", "bottom", "shoes"], "adaptive")
    a.redistribute({"top": candidates(3.001, 4, 5), "bottom": {}, "shoes": {}})
    assert sum(a.caps.values()) == 10001
    assert a.allows("top", 3.001)
    assert a.limit("top") == 3.01


def test_unlimited_budget():
    a = BudgetAllocator(None, ["top", "shoes"], "adaptive")
    assert a.allows("top", 100000)
    assert a.redistribute({"top": {}, "shoes": {}}) == []


def test_second_round_recovers_remaining_empty_category():
    a = BudgetAllocator(6000, ["top", "bottom", "shoes"], "adaptive")
    pool = {"top": candidates(800), "bottom": {}, "shoes": {}}
    a.redistribute(pool)
    assert a.limit("bottom") == 2600
    pool["bottom"] = candidates(1500)
    a.redistribute(pool)
    assert a.limit("shoes") == 3700
    assert sum(a.caps.values()) == 600000
    pool["shoes"] = candidates(2800)
    assert a.redistribute(pool) == []
