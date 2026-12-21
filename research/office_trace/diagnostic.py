"""Separate, explicitly UNVERIFIED prompt pilot on a frozen historical catalog."""
import argparse
import hashlib
import math
import os
import re
import shutil
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid5

import stand


CATALOG_SHA = "dd3db0ee03340f8d13080d5d3d48c02693c3d8440006a129ed1a1c945983b3dd"
METHOD = "fixed-catalog-title-type-char-trigram-v1"


def init(run, catalog, research):
    if stand.sha(catalog) != CATALOG_SHA:
        raise ValueError("Unexpected fixed catalog hash")
    stand.initialize(run)
    private = run / "private"
    shutil.copyfile(catalog, private / "catalog.json")
    manifest = stand.read(private / "manifest.json")
    manifest["protocol"] = "office-v0.1.3 diagnostic fixed catalog; conditional outfits UNVERIFIED; separate from H4"
    manifest["catalog_sha256"] = CATALOG_SHA
    manifest["catalog_method"] = METHOD
    manifest["settings"].update(catalog="fixed_historical_snapshot", market_http_limit=0,
                                local_photo_only=True, purchase_guard="record strict assessment; provisional visual selection only")
    stand.write(private / "manifest.json", manifest)
    products = stand.read(private / "catalog.json")["products"]
    photo_map = {}
    for p in products:
        for image in p["local_images"]:
            src = (research / image["path"]).resolve()
            if not src.is_relative_to(research.resolve()) or stand.sha(src) != image["sha256"]:
                raise ValueError("Archived photo source mismatch")
            url_hash = hashlib.sha256(image["url"].encode()).hexdigest()
            path = private / "ml_trace/images" / url_hash / f'{image["sha256"]}.image'
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                shutil.copyfile(src, path)
            photo_map[image["url"]] = {"file": path.relative_to(private).as_posix(), "sha256": image["sha256"]}
    stand.write(private / "photo_map.json", photo_map)


def frozen(run):
    private = run / "private"
    manifest = stand.read(private / "manifest.json")
    if manifest["hashes"] != stand.source_hashes() or stand.sha(private / "catalog.json") != CATALOG_SHA:
        raise RuntimeError("Frozen experiment files changed")
    return manifest, stand.read(private / "catalog.json")["products"]


def trigrams(text):
    words = re.findall(r"[а-яёa-z0-9]+", (text or "").casefold().replace("ё", "е"))
    return Counter(word[i:i+3] for word in words for i in range(max(1, len(word)-2)))


def cosine(left, right):
    denom = math.sqrt(sum(v*v for v in left.values()) * sum(v*v for v in right.values()))
    return sum(v*right.get(k, 0) for k, v in left.items()) / denom if denom else 0.0


def observed_text(product):
    # Search only product observations. Previous A/B query and arm labels are
    # provenance and are deliberately excluded from the retrieval text.
    fields = [product.get("name"), product.get("brand")]
    for obs in product["observations"]:
        fields.append((obs.get("description") or "").split("– купить", 1)[0])
        attributes = obs.get("attributes")
        if isinstance(attributes, list):
            fields.extend(str(a.get("value")) for a in attributes if a.get("name") not in ("Артикул Маркета", "GTIN"))
        elif isinstance(attributes, dict):
            fields.extend(str(v) for v in attributes.values() if v is not None)
    return " ".join(dict.fromkeys(str(x) for x in fields if x))


def select_for_query(products, query, slot, generation, task, count):
    from app.services.office.context import types_in
    from app.services.size_recommendation_service import SizeRecommendationService as B2

    role = slot.category
    target = B2.target_size_for_category(role, generation.gender, generation.chest, generation.waist, generation.hips, generation.shoe_size)
    query_vector = trigrams(query)
    checks, candidates = [], []
    for p in products:
        row = {"sku": p["sku"], "category": p["category"], "decision": "excluded", "reason": None}
        checks.append(row)
        if p["category"] != role:
            row["reason"] = "category_mismatch"
            continue
        if not p["h0_brand_allowed"]:
            row["reason"] = "brand_outside_h0"
            continue
        line = p["guard_fact_values"]["product_line"]
        if line and task.target_line not in line and "unisex" not in line:
            row["reason"] = "verified_line_mismatch"
            continue
        if not line and task.target_line not in p["target_line_observations"] and role != "accessory":
            row["reason"] = "no_matching_historical_search_context"
            continue
        row["line_evidence"] = "verified_historical" if line else "search_context_only"
        size = B2.select_search_candidate_size(target, p["size_labels_exact_sku_observed"], role)
        if role != "accessory" and (p["size_label_conflict"] or size is None):
            row["reason"] = "ambiguous_or_no_numeric_size_candidate"
            continue
        row["observed_size"] = size
        if p["price_rub"] is None or not p["image_urls"] or not p["name"]:
            row["reason"] = "missing_or_conflicting_price_name_or_image_url"
            continue
        verified_type = p["guard_fact_values"]["item_type"]
        title_types = set(types_in(p["name"]))
        compatible = set(slot.compatible_types)
        if verified_type and not set(verified_type) & compatible:
            row["reason"] = "verified_type_mismatch"
            continue
        if not verified_type and title_types and not title_types & compatible:
            row["reason"] = "observed_title_type_mismatch"
            continue
        row["type_evidence"] = "verified" if verified_type else "title_hint" if title_types else "unknown"
        row["score"] = cosine(query_vector, trigrams(observed_text(p)))
        row["decision"] = "local_candidate"
        row["reason"] = "unverified_visual_candidate"
        candidates.append((p, row))
    # Reuse the previous price fallback schedule and per-query count (20).
    target_price = float(generation.budget) / count if generation.budget is not None else None
    price_ranges = [(target_price * factor, target_price * 1.20) for factor in (.55, .35, .20)] if target_price is not None else []
    price_ranges.append((None, None))
    selected, attempts = [], []
    for low, high in price_ranges:
        scoped = [(p, row) for p, row in candidates if (low is None or p["price_rub"] >= low) and (high is None or p["price_rub"] <= high)]
        scoped.sort(key=lambda pair: (-{"verified": 2, "title_hint": 1, "unknown": 0}[pair[1]["type_evidence"]], -pair[1]["score"], pair[0]["sku"]))
        attempts.append({"price_from": low, "price_to": high, "candidate_count": len(scoped)})
        if scoped:
            selected = scoped[:20]
            break
    selected_ids = {p["sku"] for p, _ in selected}
    for p, row in candidates:
        row["decision"] = "selected" if p["sku"] in selected_ids else "excluded"
        row["reason"] = "provisional_selection" if p["sku"] in selected_ids else "price_window_or_rank_limit"
    return selected, {"query": query, "role": role, "type": slot.proposed_type, "target_size": target,
                      "numeric_search_sizes": B2.search_sizes(target, role), "price_attempts": attempts,
                      "candidate_checks": checks, "selected_skus": [p["sku"] for p, _ in selected]}


def product_adapter(p, selection):
    photos = p["local_images"]
    image = photos[0]["url"] if photos else p["image_urls"][0]
    description = next((o["description"] for o in p["observations"] if o.get("description")), None)
    colors = next((o["colors"] for o in p["observations"] if o.get("colors")), None)
    return SimpleNamespace(id=uuid5(NAMESPACE_URL, "stylelink-fixed-catalog:" + p["sku"]), external_id=p["sku"], name=p["name"],
                           category=p["category"], brand=p["brand"], price=float(p["price_rub"]), image_url=image,
                           description=description, colors=colors, product_url=p["product_url"], sizes=p["size_labels_exact_sku_observed"],
                           recommended_size=selection["observed_size"], rating=None, review_rating=None, feedbacks=None)


def prepare(run):
    manifest, products = frozen(run)
    stand.configure(manifest)
    from app.services.office.context import build_task
    from app.services.office.plan import validate_plan
    from app.services.generation_pipeline import GenerationPipeline, _stylelink_rank_products
    from app.schemas.fashion_clip import FashionClipRequest, FashionClipContext, FashionClipProduct

    for entry in manifest["execution_order"]:
        trial = run / "private" / entry["scenario"] / entry["variant"]
        state = stand.read(trial / "state.json")
        if state["market"]["status"] != "not_run":
            continue
        if state["plans"]["status"] != "ready_for_next_stage":
            state["market"] = {"status": "not_run", "reason": "plan_not_accepted"}
            stand.write(trial / "state.json", state)
            continue
        result = stand.read(trial / "plans_result.json")
        case = stand.read(trial / "input.json")
        generation = SimpleNamespace(id=UUID(result["generation_id"]), **case["generation"])
        task = build_task(generation)
        validated = validate_plan(result["contract"]["plan"]["effective"], task)
        if not validated.allow_http:
            raise RuntimeError("Persisted plan cannot reproduce")
        all_selected, retrieval = {}, []
        for slot in validated.manifest.slots:
            selected, record = select_for_query(products, slot.source_query, slot, generation, task, len(validated.manifest.slots))
            retrieval.append(record)
            for p, selection in selected:
                all_selected.setdefault(p["sku"], product_adapter(p, selection))
        ranked = _stylelink_rank_products(list(all_selected.values()), generation, GenerationPipeline.MAX_FASHION_CLIP_PRODUCTS)
        selected_ids = {str(p.external_id) for p in ranked}
        backend = [{"sku": sku, "decision": "submitted" if sku in selected_ids else "excluded", "reason": "provisional" if sku in selected_ids else "existing_quality_filter_or_limit"} for sku in all_selected]
        stand.write(trial / "local_retrieval.json", {"method": METHOD, "new_market_http": 0, "catalog_sha256": CATALOG_SHA,
                                                  "queries": retrieval, "backend_quality_decisions": backend})
        required = {slot.category for slot in validated.manifest.slots}
        found = {p.category for p in ranked}
        if required - found:
            state["market"] = {"status": "failed", "reason": "local_role_pool_missing", "missing_roles": sorted(required-found)}
        else:
            request = FashionClipRequest(generation_id=generation.id, context=FashionClipContext(prompt=generation.prompt, style=generation.style, occasion=generation.occasion, budget=generation.budget),
                                         outfit_count=3, required_categories=sorted(required), products=[FashionClipProduct(product_id=p.id, name=p.name, category=p.category, price=p.price, image_url=p.image_url, description=p.description, colors=p.colors) for p in ranked])
            # Exactly the exclusions made by the existing Yandex ML client.
            payload = request.model_dump(mode="json", exclude_none=True, exclude={"outfit_count", "required_categories"})
            stand.write(trial / "fashionclip_backend_request.json", request.model_dump(mode="json"))
            stand.write(trial / "fashionclip_http_payload.json", payload)
            stand.write(trial / "submitted_products.json", [p.__dict__ | {"id": str(p.id)} for p in ranked])
            state["market"] = {"status": "ready_for_next_stage", "mode": "local_catalog", "count": len(ranked)}
        stand.write(trial / "state.json", state)


def finalize(run):
    manifest, products = frozen(run)
    stand.configure(manifest)
    from app.services.office.context import build_task
    from app.services.office.plan import validate_plan
    from app.services.office.market_evidence import candidate_from_product
    from app.services.office.guard import check_final
    from app.schemas.fashion_clip import FashionClipResponse
    from app.services.generation_pipeline import _stylelink_deduplicate_outfits

    by_sku = {p["sku"]: p for p in products}
    for entry in manifest["execution_order"]:
        trial = run / "private" / entry["scenario"] / entry["variant"]
        state = stand.read(trial / "state.json")
        response_path = trial / "fashionclip_response.json"
        if not response_path.exists():
            continue
        response = FashionClipResponse.model_validate(stand.read(response_path))
        submitted_rows = stand.read(trial / "submitted_products.json")
        submitted = {p["id"]: p for p in submitted_rows}
        result = stand.read(trial / "plans_result.json")
        g = SimpleNamespace(id=UUID(result["generation_id"]), **stand.read(trial / "input.json")["generation"])
        task = build_task(g)
        validation = validate_plan(result["contract"]["plan"]["effective"], task)
        evidence = {}
        for row in submitted_rows:
            sku = row["external_id"]
            source = by_sku[sku]
            facts = [fact for obs in source["observations"] for fact in obs["guard_facts"] if fact["field"] not in {"size_eligibility", "variant_sizes"}]
            source_id = next((i["id"] for i in result["search_items"] if i["category"] == row["category"]), None)
            evidence[row["id"]] = candidate_from_product({"external_id": sku, "raw_data": {"office_facts": facts}, "price": row["price"]}, task, g, row["category"], source_id, row["id"])
        outfits = []
        from dataclasses import asdict
        for outfit in _stylelink_deduplicate_outfits(response.outfits)[:3]:
            items = []
            for item in outfit.items:
                p = submitted[str(item.product_id)]
                items.append({"sku": p["external_id"], "product_id": p["id"], "name": p["name"], "brand": p["brand"], "category": p["category"],
                              "price": p["price"], "image_url": p["image_url"], "product_url": p["product_url"], "available_sizes": p["sizes"],
                              "recommended_size": None, "observed_size_candidate": p["recommended_size"], "fit_status": "UNVERIFIED", "score": item.score})
            check = check_final(task, validation.manifest, evidence, response.generation_id, outfit.items, evidence, str(outfit.rank))
            outfits.append({"rank": outfit.rank, "items": items, "price": sum(p["price"] for p in items), "confirmed_total_minor": None,
                            "score": outfit.score, "diagnostic_state": "UNVERIFIED", "strict_check": asdict(check)})
        stand.write(trial / "outfits_result.json", {"status": "completed", "backend_status": "completed", "diagnostic_only": True,
                                                  "outfits": outfits, "reason": "conditional_visual_output" if outfits else "empty_fashionclip_response"})
        state["outfits"] = {"status": "completed", "diagnostic_only": True}
        stand.write(trial / "state.json", state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("init", "plans", "prepare", "finalize", "report"))
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--research", type=Path)
    parser.add_argument("--approve", action="store_true")
    args = parser.parse_args()
    run = args.run.resolve()
    if args.stage == "init":
        init(run, args.catalog.resolve(), args.research.resolve())
    elif args.stage == "plans":
        if not args.approve:
            parser.error("GigaChat stage requires explicit approval")
        stand.run_stage(run, "plans", None)
    elif args.stage == "prepare":
        prepare(run)
    elif args.stage == "finalize":
        finalize(run)
    else:
        from diagnostic_report import render
        render(run)


if __name__ == "__main__":
    main()
