import json
import logging
from itertools import chain, product
from math import prod

from app.model_runtime import get_outfit_models
from app.schemas import Outfit, OutfitItem, OutfitProduct, OutfitRequest, OutfitResponse
from app.office_trace import directory, write_rankings


logger = logging.getLogger(__name__)

MAX_PRODUCTS_PER_CATEGORY = 8


def _similarity(left: list[float], right: list[float]) -> float:
    return max(0.0, min(1.0, (sum(a * b for a, b in zip(left, right)) + 1) / 2))


def category_limits(groups, required):
    limits = {category: min(MAX_PRODUCTS_PER_CATEGORY, len(groups[category])) for category in required}
    bound = max(10000, prod(limits.values()))
    if not all(limits.values()):
        return limits
    while True:
        expandable = [category for category in required if limits[category] < len(groups[category])
                      and prod(limits.values()) // limits[category] * (limits[category] + 1) <= bound]
        if not expandable:
            return limits
        category = min(expandable, key=lambda category: limits[category] / len(groups[category]))
        limits[category] += 1


def diversity_dimensions(candidate):
    return (
        {(item.category, item.model_key) for item in candidate if item.model_key},
        {(item.category, item.silhouette, item.cut) for item in candidate if item.silhouette or item.cut},
        {(item.category, item.verified_color) for item in candidate if item.verified_color},
        {tuple(sorted((item.category, item.verified_color) for item in candidate))}
        if all(item.verified_color for item in candidate) else set(),
        {tuple(sorted(item.category for item in candidate))},
    )


def select_diverse(ranked, count, reference=()):
    selected = []
    used_ids = set()
    seen_dimensions = [set() for _ in range(5)]
    remaining = list(ranked)
    decisions = {}
    while remaining and len(selected) < count:
        disjoint = [entry for entry in remaining if not (used_ids & {item.product_id for item in entry[1]})]
        pool = disjoint or remaining
        best_score = round(pool[0][0], 4)
        equivalent = [entry for entry in pool if round(entry[0], 4) == best_score]
        def diversity(entry):
            return tuple(len(values - seen) for values, seen in zip(diversity_dimensions(entry[1]), seen_dimensions))
        chosen = max(equivalent, key=diversity)
        selected.append(chosen)
        for entry in equivalent:
            if entry != chosen:
                decisions[tuple(item.product_id for item in entry[1])] = "equal_score_diversity"
        decisions[tuple(item.product_id for item in chosen[1])] = len(selected)
        used_ids.update(item.product_id for item in chosen[1])
        for values, seen in zip(diversity_dimensions(chosen[1]), seen_dimensions):
            seen.update(values)
        remaining.remove(chosen)
    if reference:
        # Compare against the existing capped assembler on exactly the same pool.
        # Each ranked result must meet its reference score at API precision.
        floors = sorted((round(score, 4) for score, _ in reference), reverse=True)

        def preserves_quality(entries):
            scores = sorted((round(score, 4) for score, _ in entries), reverse=True)
            return len(scores) >= len(floors) and all(score >= floor for score, floor in zip(scores, floors))

        if not preserves_quality(selected):
            selected = list(reference)
            for entry in ranked:
                if len(selected) == count:
                    break
                if entry not in selected:
                    selected.append(entry)

        def diversity_of_set(entries):
            dimensions = [set() for _ in range(5)]
            for _, candidate in entries:
                for values, total in zip(diversity_dimensions(candidate), dimensions):
                    total.update(values)
            return tuple(len(values) for values in dimensions)

        # Search for a better family/silhouette/color combination while keeping
        # all existing hard checks and the ranked baseline quality floors.
        for position in range(len(selected)):
            other = selected[:position] + selected[position + 1:]
            other_ids = {item.product_id for _, candidate in other for item in candidate}
            original_ids = {item.product_id for item in selected[position][1]}
            allowed_overlap = len(other_ids & original_ids)
            best = selected[position]
            best_diversity = diversity_of_set(selected)
            for entry in ranked:
                if round(entry[0], 4) < floors[-1]:
                    break
                if entry in other:
                    continue
                if len(other_ids & {item.product_id for item in entry[1]}) > allowed_overlap:
                    continue
                proposal = [*other, entry]
                if not preserves_quality(proposal):
                    continue
                diversity = diversity_of_set(proposal)
                if diversity > best_diversity or (diversity == best_diversity and entry[0] > best[0]):
                    best, best_diversity = entry, diversity
            selected[position] = best
        selected.sort(key=lambda entry: entry[0], reverse=True)
        decisions = {tuple(item.product_id for item in candidate): index
                     for index, (_, candidate) in enumerate(selected, 1)}
    return selected, decisions


def create_outfits(request: OutfitRequest) -> OutfitResponse:
    tracing = directory() is not None
    by_category: dict[str, list[OutfitProduct]] = {}
    for item in request.products:
        by_category.setdefault(item.category, []).append(item)

    category_counts = {
        category: len(items)
        for category, items in by_category.items()
    }

    logger.info(json.dumps({
        "event": "fashionclip_input",
        "generation_id": str(request.generation_id),
        "category_counts": category_counts,
    }))

    required = list(dict.fromkeys(request.required_categories or []))
    if (required and any(not by_category.get(category) for category in required)) or (
        not required and (not by_category.get("shoes") or not (
            by_category.get("dress") or (by_category.get("top") and by_category.get("bottom"))
        ))
    ):
        logger.warning(json.dumps({
            "event": "fashionclip_empty",
            "generation_id": str(request.generation_id),
            "reason": "missing_required_category",
            "category_counts": category_counts,
        }))
        if tracing:
            write_rankings(request.generation_id, {
                "status": "empty", "reason": "missing_required_category", "category_counts": category_counts,
                "products": [{"product_id": str(item.product_id), "score": None, "reason": "not_encoded"}
                             for item in request.products], "ranked_combinations": [],
            })
        return OutfitResponse(generation_id=request.generation_id, outfits=[])

    selected = list(chain.from_iterable(by_category.values()))
    vectors, query_vector = get_outfit_models().encode_request(selected, request.context)
    relevance = {
        item_id: _similarity(vector, query_vector)
        for item_id, vector in vectors.items()
    }

    # Rank ALL supplied products before limiting the combinatorial search.
    for category, items in by_category.items():
        by_category[category] = sorted(
            [item for item in items if item.product_id in vectors],
            key=lambda item: relevance[item.product_id], reverse=True,
        )
    reference_ids = {item.product_id for items in by_category.values() for item in items[:MAX_PRODUCTS_PER_CATEGORY]}
    limits = (category_limits(by_category, required) if request.experimental_diversity and required
              else {category: MAX_PRODUCTS_PER_CATEGORY for category in by_category})
    for category, items in by_category.items():
        by_category[category] = items[:limits.get(category, MAX_PRODUCTS_PER_CATEGORY)]

    if tracing:
        category_positions = {item.product_id: index for items in by_category.values()
                              for index, item in enumerate(items, 1)}
        product_trace = [{"product_id": str(item.product_id), "category": item.category,
                          "score": relevance.get(item.product_id), "category_rank": category_positions.get(item.product_id),
                          "reason": "selected_for_combinations" if item.product_id in category_positions else
                          "category_limit" if item.product_id in vectors else "vector_unavailable"}
                         for item in request.products]

    base_candidates = chain(
        product(by_category.get("dress", []), by_category.get("shoes", [])),
        product(
            by_category.get("top", []),
            by_category.get("bottom", []),
            by_category.get("shoes", []),
        ),
    )
    if required:
        base_candidates = product(*(by_category[category] for category in required))
    ranked: list[tuple[float, tuple[OutfitProduct, ...]]] = []
    rejected_budget = 0
    rejected_vectors = 0
    outerwear_options = [None] if required else [None, *by_category.get("outerwear", [])[:2]]
    accessory_options = [None] if required else [None, *by_category.get("accessory", [])[:2]]
    for base in base_candidates:
        for outerwear, accessory in product(outerwear_options, accessory_options):
            candidate = (*base, *(item for item in (outerwear, accessory) if item))
            if any(item.product_id not in vectors for item in candidate):
                rejected_vectors += 1
                continue
            if request.context.budget is not None and sum(
                item.price for item in candidate
            ) > request.context.budget:
                rejected_budget += 1
                continue

            item_score = sum(relevance[item.product_id] for item in candidate) / len(candidate)
            pair_score = sum(
                _similarity(vectors[left.product_id], vectors[right.product_id])
                for left, right in product(candidate, repeat=2)
                if left.product_id != right.product_id
            ) / max(1, len(candidate) * (len(candidate) - 1))
            ranked.append((0.8 * item_score + 0.2 * pair_score, candidate))

    # Select from the entire ranked pool: the top N combinations can all share
    # one product. Prefer fuller outfits when their coherence scores are equal.
    ranked.sort(key=lambda entry: (entry[0], len(entry[1])), reverse=True)
    selected_outfits = []
    used_product_ids = set()
    selection_trace = {} if tracing else None
    for score, candidate in ranked:
        product_ids = {item.product_id for item in candidate}
        if used_product_ids & product_ids:
            if tracing:
                selection_trace[tuple(item.product_id for item in candidate)] = "shared_product"
            continue
        selected_outfits.append((score, candidate))
        if tracing:
            selection_trace[tuple(item.product_id for item in candidate)] = len(selected_outfits)
        used_product_ids.update(product_ids)
        if len(selected_outfits) == request.outfit_count:
            break
    reference = []
    if request.experimental_diversity:
        reference_used = set()
        for entry in ranked:
            ids = {item.product_id for item in entry[1]}
            if not ids.issubset(reference_ids) or ids & reference_used:
                continue
            reference.append(entry)
            reference_used.update(ids)
            if len(reference) == request.outfit_count:
                break
        selected_outfits, decisions = select_diverse(ranked, request.outfit_count, reference)
        if tracing:
            selection_trace = decisions
    outfits = [
        Outfit(
            rank=rank,
            score=round(score, 4),
            items=[
                OutfitItem(
                    product_id=item.product_id,
                    position=position,
                    category=item.category,
                    score=round(relevance[item.product_id], 4),
                )
                for position, item in enumerate(candidate, start=1)
            ],
        )
        for rank, (score, candidate) in enumerate(selected_outfits, start=1)
    ]
    logger.info(json.dumps({
        "event": "fashionclip_completed",
        "generation_id": str(request.generation_id),
        "category_counts": category_counts,
        "rejected_budget": rejected_budget,
        "rejected_vectors": rejected_vectors,
        "valid_candidates": len(ranked),
        "outfits_generated": len(outfits),
    }))
    if tracing:
        write_rankings(request.generation_id, {
            "status": "completed" if outfits else "empty", "category_counts": category_counts,
            "products": product_trace, "category_limits": limits, "experimental_diversity": request.experimental_diversity,
            "reference_scores": [round(score,4) for score,_ in reference], "rejected_budget": rejected_budget, "rejected_vectors": rejected_vectors,
            "ranked_combinations": [{"rank": index, "score": score,
                                     "product_ids": [str(item.product_id) for item in candidate],
                                     "selection": selection_trace.get(tuple(item.product_id for item in candidate), "quality_or_diversity_selection" if request.experimental_diversity else "outfit_count_limit")}
                                    for index, (score, candidate) in enumerate(ranked, 1)],
            "outfits": [outfit.model_dump(mode="json") for outfit in outfits],
        })

    return OutfitResponse(generation_id=request.generation_id, outfits=outfits)
