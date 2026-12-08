
import re
import math
from collections import Counter, deque
from app.services.budget_feasibility import bounds
from app.services.budget_allocator import BudgetAllocator, MIN_CANDIDATES
from types import SimpleNamespace

from app.services.marketplaces.providers import (
    ProviderError, wb_category, wb_card_category, wb_card_gender_allowed, number
)
from app.services.size_recommendation_service import (
    SizeRecommendationService as Sizes
)

TARGET = 10
RESERVE = 6

def target_size(g, category):
    if category == "accessory":
        return None
    if category == "shoes":
        return (
            str(g.shoe_size).removesuffix(".0")
            if g.shoe_size is not None else None
        )
    return Sizes.recommend_size(
        available_sizes=[str(n) for n in range(36, 72, 2)],
        category=category,
        gender=g.gender,
        chest=g.chest,
        waist=g.waist,
        hips=g.hips,
    )

def gender_value(g):
    value = str(g.gender or "").casefold()
    if value in {"female", "woman", "женский"}:
        return "женский"
    if value in {"male", "man", "мужской"}:
        return "мужской"
    return None


def query_variants(query, category, g):
    query = " ".join(str(query).split())

    words = re.findall(
        r"[а-яёa-z0-9-]+", query.lower()
    )

    nouns = [
        word for word in words
        if wb_category(word) == category
    ]

    gender_words = [
        word for word in words
        if word.startswith(("женск", "мужск"))
    ]

    gender_phrase = " ".join(gender_words)

    if not gender_phrase:
        gender_phrase = {
            "female": "для женщин",
            "male": "для мужчин",
        }.get(g.gender, "")

    specific = query

    if not gender_words and gender_phrase:
        if gender_phrase not in specific.lower():
            specific = f"{specific} {gender_phrase}"

    if not nouns:
        return [specific]

    noun = nouns[0]

    style_words = [
        word for word in words
        if word.startswith((
            "офис", "делов", "классич",
            "спортив", "вечерн",
            "повседнев", "летн", "зимн",
            "демисезон", "нарядн", "базов",
        ))
    ]

    relaxed = " ".join(
        part for part in [
            noun, gender_phrase, *style_words
        ] if part
    )

    broad = " ".join(
        part for part in [
            noun, gender_phrase
        ] if part
    )

    return list(dict.fromkeys(
        [specific, relaxed, broad]
    ))


def prepare(product, g, category, size, region, inappropriate):
    if not product:
        return None, "invalid_card"

    if product.get("category") != category:
        return None, "wrong_category"

    raw = product.get("raw_data") or {}
    card = raw.get("card") or {}
    if wb_card_category(card, product.get("name")) != category:
        return None, "wrong_category"

    if not wb_card_gender_allowed(card, g.gender, product.get("name")):
        return None, "wrong_gender"

    if not product.get("image_url"):
        return None, "missing_image"

    if raw.get("pickup_point_id") != region:
        return None, "wrong_region"

    if inappropriate(SimpleNamespace(**product)):
        return None, "wrong_style"

    variants = [
        v for v in product.get("sizes", [])
        if isinstance(v, dict)
        and v.get("availability_status") == "in_stock"
        and number(v.get("availability")) not in (None, 0)
    ]

    if category != "accessory" and size is not None:
        variants = [
            v for v in variants
            if Sizes.select_available_size(
                size,
                Sizes.normalize_available_sizes([v], category)
            ) is not None
        ]

    if not variants:
        return None, "size_or_stock_unavailable"

    prices = [
        number((v.get("price_info") or {}).get("pre_sale_price"))
        for v in variants
    ]

    prices = [v for v in prices if v is not None and v > 0]

    if not prices:
        return None, "missing_price"

    result = dict(product)
    result["price"] = min(prices)

    if g.budget is not None and result["price"] > float(g.budget):
        return None, "over_budget"

    return result, None

def preflight(products, categories, budget):
    groups = {c: [] for c in categories}

    for product in products:
        if product.category in groups:
            groups[product.category].append(float(product.price))

    missing = [c for c, values in groups.items() if not values]

    minimum = (
        None if missing
        else sum(min(values) for values in groups.values())
    )

    reason = None
    if missing:
        reason = "missing_required_categories"
    elif budget is not None and minimum > float(budget):
        reason = "minimum_outfit_over_budget"

    return {
        "counts": {c: len(v) for c, v in groups.items()},
        "missing": missing,
        "minimum_outfit_price": minimum,
        "budget": budget,
        "reason": reason,
    }

async def adaptive_search(marketplace, g, items, diagnostic, inappropriate, budget_strategy="fixed"):
    budget = marketplace.transport.budget
    ceiling = max(0, min(60, budget.limit) - RESERVE)

    if marketplace.pickup_point_id is None:
        raise ProviderError("wb_region_required")

    categories = list(dict.fromkeys(i.category for i in items))
    accepted = {c: {} for c in categories}
    queues = {c: deque() for c in categories}
    plans = {c: deque() for c in categories}
    seen = {c: set() for c in categories}
    rejected = {c: Counter() for c in categories}
    turns = Counter()
    completed_turns = set()
    sizes = {c: target_size(g, c) for c in categories}
    disabled = set()

    total = float(g.budget) if g.budget is not None else None
    priority = budget_strategy == 'priority'
    feasibility = budget_strategy == 'feasibility'
    allocator = BudgetAllocator(total, categories, 'fixed' if feasibility or priority else budget_strategy)
    search_caps = {c: allocator.limit(c) for c in categories}
    queries_by_category = {}
    round_number = 0
    over_cap = {c: {} for c in categories}
    probes = {c: set() for c in categories}

    for c in categories:
        queries = list(dict.fromkeys(
            q
            for item in items if item.category == c
            for q in query_variants(item.search_query, c, g)
        ))

        queries_by_category[c] = queries
        for filtered, price in [(True, allocator.limit(c)), (False, allocator.limit(c))]:
            for page in (1, 2):
                for query in queries:
                    plans[c].append((query, page, filtered, price))

    diagnostic(
        "wb_adaptive_start",
        generation_id=g.id,
        sizes=sizes,
        target=TARGET,
        budget_strategy=budget_strategy,
        category_caps={c: allocator.limit(c) for c in categories},
        catalog_ceiling=ceiling,
    )

    old_limit = getattr(budget, "temporary_limit", budget.limit)

    def needs_more(c):
        if len(accepted[c]) < TARGET:
            return True
        return feasibility and total is not None and all(accepted.values()) and sum(min(p['price'] for p in v.values()) for v in accepted.values()) > total

    try:
        while True:
            # Reassess after each completed round, including the final round.
            if completed_turns and (budget.used >= ceiling or all(c in completed_turns or not needs_more(c) or (not plans[c] and not queues[c]) for c in categories)):
                round_number += 1
                completed_turns.clear()
                initial_caps = {c: allocator.limit(c) for c in categories}
                counts = {c: len(accepted[c]) for c in categories}
                cheapest = {c: sorted(p['price'] for p in accepted[c].values())[:MIN_CANDIDATES]
                            for c in categories}
                needy = [c for c in categories if counts[c] < MIN_CANDIDATES]
                # Only transfer to a missing category with observed price rejection.
                # Other missing categories are not evidence of a budget deficit.
                transfers = allocator.redistribute_targeted(accepted, over_cap) if budget_strategy == 'adaptive' else allocator.redistribute(accepted)
                if feasibility:
                    updated = bounds(total, accepted)
                    for c in categories:
                        if updated[c] != search_caps[c]:
                            search_caps[c] = updated[c]
                            plans[c] = deque((q, page, filtered, updated[c])
                                             for filtered in (True, False)
                                             for page in (1, 2)
                                             for q in queries_by_category[c])
                    diagnostic('wb_feasibility_decision', generation_id=g.id,
                               counts=counts, caps=search_caps.copy(), calls=budget.used)
                final_caps = {c: allocator.limit(c) for c in categories}
                if budget_strategy == 'adaptive':
                    reserves = {c: round(max(0, initial_caps[c] - cheapest[c][-1]), 2)
                                if initial_caps[c] is not None and counts[c] >= MIN_CANDIDATES else 0
                                for c in categories}
                    reason = ('transferred' if transfers else 'unlimited_budget' if total is None
                              else 'no_deficit' if not needy else 'deficit_not_funded' if any(over_cap[c] for c in needy) else 'no_price_evidence')
                    diagnostic('wb_budget_decision', generation_id=g.id,
                               round_number=round_number, counts=counts, cheapest_prices=cheapest, needy=needy,
                               donor_reserves=reserves, initial_caps=initial_caps,
                               final_caps=final_caps, reason=reason, calls=budget.used)
                if transfers:
                    recipients = {recipient for _, recipient, _ in transfers}
                    for category in categories:
                        # Retain accepted candidates; outfit assembly enforces total budget.
                        if category in recipients:
                            for sku, candidate in list(over_cap[category].items()):
                                if allocator.allows(category, candidate['price']) and len(accepted[category]) < TARGET:
                                    accepted[category][sku] = candidate
                                    del over_cap[category][sku]
                            # Requery at the new cap; previously inspected IDs stay deduplicated.
                            # Preserve pending plans and queues. Only revisit filtered
                            # searches after existing work is exhausted, and only if
                            # the category still lacks an affordable candidate.
                            if not plans[category] and not queues[category] and not accepted[category]:
                                plans[category].extend(
                                    (query, page, True, allocator.limit(category))
                                    for page in (1, 2)
                                    for query in queries_by_category[category]
                                )
                    diagnostic("wb_budget_redistributed", generation_id=g.id,
                               transfers=transfers,
                               caps={c: allocator.limit(c) for c in categories})
                if budget_strategy == 'adaptive' and budget.used < ceiling:
                    for category in categories:
                        upper = allocator.probe_limit(category, accepted)
                        if upper is None or queues[category] or any(len(p) == 5 for p in plans[category]):
                            continue
                        lower = allocator.limit(category) + 0.01
                        if math.ceil(lower) > math.floor(upper):
                            continue
                        plan = next(((q, page, filtered, upper, lower)
                                     for filtered in (True, False)
                                     for page in (1, 2)
                                     for q in queries_by_category[category]
                                     if (q, page, filtered, upper, lower) not in probes[category]), None)
                        if plan is not None:
                            probes[category].add(plan)
                            plans[category].appendleft(plan)
            if budget.used >= ceiling:
                break
            pending = [
                c for c in categories
                if needs_more(c)
                and (queues[c] or plans[c])
            ]

            if not pending:
                break

            if priority and any(not accepted[x] and not queues[x] and not plans[x] for x in categories):
                break

            def probability(x):
                # Beta-smoothed observed card acceptance; no unseen catalog access.
                hits = len(accepted[x])
                failures = sum(rejected[x].values())
                p = (1 + hits) / (2 + hits + failures)
                return 1 - (1 - p) ** max(1, min(5, ceiling - budget.used))

            c = min(
                pending,
                key=lambda x: (len(accepted[x]) > 0, probability(x), turns[x]) if priority else (
                    (x in completed_turns),
                    len(accepted[x]) > 0,
                    len(accepted[x]),
                    turns[x],
                ),
            )

            turns[c] += 1
            before = budget.used

            # Не более 6 платных вызовов за один проход.
            budget.temporary_limit = min(ceiling, before + 6)

            try:
                if not queues[c] and plans[c]:
                    plan = plans[c].popleft()
                    query, page, filtered, price = plan[:4]
                    probe = len(plan) == 5
                    lower = 0
                    if probe:
                        upper = allocator.probe_limit(c, accepted)
                        lower = max(plan[4], allocator.limit(c) + 0.01)
                        if upper is None or math.ceil(lower) > math.floor(min(price, upper)):
                            completed_turns.add(c)
                            continue
                        price = min(price, upper)
                        diagnostic("wb_budget_probe", generation_id=g.id, category=c,
                                   price_from=lower, price_to=price, calls=budget.used)
                    else:
                        price = search_caps[c] if feasibility else allocator.limit(c)

                    filters = {}
                    if sizes[c] is not None:
                        filters["size"] = [str(sizes[c])]
                    if gender_value(g):
                        filters["gender"] = [gender_value(g)]

                    filtered = (
                        filtered and c not in disabled
                        and c != "accessory" and bool(filters)
                    )

                    preset = "footwear" if c == "shoes" else "clothing"

                    try:
                        ids = await marketplace.search_ids(
                            query,
                            page=page,
                            price_from=lower,
                            price_to=price,
                            fallback_category=c,
                            preset=preset if filtered else None,
                            preset_filters=filters if filtered else None,
                        )
                    except ProviderError as exc:
                        if filtered and exc.status in {400, 422}:
                            short_query = query_variants(query, c, g)[-1]
                            if short_query != query:
                                retry = (short_query, page, True, price) + ((lower,) if probe else ())
                                plans[c] = deque(
                                    p for p in plans[c] if p != retry
                                )
                                plans[c].appendleft(retry)
                            else:
                                fallback_query = short_query
                                if c == "shoes" and sizes[c] is not None:
                                    fallback_query += f" размер {sizes[c]}"
                                plans[c].appendleft(
                                    (fallback_query, page, False, price) + ((lower,) if probe else ())
                                )
                            diagnostic(
                                "wb_preset_fallback",
                                generation_id=g.id,
                                category=c,
                                status=exc.status,
                            )
                            continue
                        raise

                    for sku in ids:
                        if sku not in seen[c]:
                            seen[c].add(sku)
                            queues[c].append(sku)

                # Очередь сохраняется между проходами.
                for _ in range(5):
                    if (
                        not queues[c]
                        or budget.used >= budget.temporary_limit
                        or not needs_more(c)
                    ):
                        break

                    sku = queues[c].popleft()

                    try:
                        product = await marketplace.get_product(sku, c)
                    except ProviderError as exc:
                        if exc.status == 404:
                            rejected[c]["not_found"] += 1
                            continue
                        if str(exc) == "provider_call_budget_exhausted":
                            queues[c].appendleft(sku)
                            break
                        raise

                    candidate, reason = prepare(
                        product, g, c, sizes[c],
                        marketplace.pickup_point_id,
                        inappropriate,
                    )

                    if candidate is None:
                        rejected[c][reason] += 1
                    elif not feasibility and not allocator.allows(c, candidate["price"]):
                        rejected[c]["over_category_budget"] += 1
                        over_cap[c][sku] = candidate
                    else:
                        accepted[c][sku] = candidate

            except ProviderError as exc:
                if str(exc) != "provider_call_budget_exhausted":
                    raise

            finally:
                budget.temporary_limit = old_limit

            completed_turns.add(c)
            diagnostic(
                "wb_adaptive_round",
                generation_id=g.id,
                category=c,
                calls_spent=budget.used - before,
                calls_total=budget.used,
                counts={k: len(v) for k, v in accepted.items()},
                queued={k: len(v) for k, v in queues.items()},
                rejected=dict(rejected[c]),
            )

    finally:
        budget.temporary_limit = old_limit

    diagnostic(
        "wb_adaptive_finished",
        generation_id=g.id,
        counts={c: len(v) for c, v in accepted.items()},
        rejected={c: dict(v) for c, v in rejected.items()},
        calls=budget.used,
        category_caps=search_caps if feasibility else {c: allocator.limit(c) for c in categories},
    )

    return {c: list(v.values()) for c, v in accepted.items()}
