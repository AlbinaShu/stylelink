"""P3a: inspect stored card responses and the saved brand registry, without HTTP."""

import argparse
import hashlib
import html
import json
import re
from pathlib import Path

from app.services.office.market_evidence import _json_ld


DECODER = json.JSONDecoder()
UNIT_TEXT = re.compile(
    r"комплектаци[яи]|в комплект\w*|(?:1|одна)\s+пар[аы]|(?:1|одна)\s+шт\b|"
    r"количество в упаковке|единица продажи|количество предметов", re.I
)


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def widgets(document, name):
    for match in re.finditer(r'"' + re.escape(name) + r'"\s*:\s*\{', document):
        block, _ = DECODER.raw_decode(document, match.end() - 1)
        for value in block.values():
            if isinstance(value, dict):
                yield value


def distinct(values):
    result = []
    for value in values:
        if value not in result:
            result.append(value)
    return result


def offer_objects(document, sku):
    """Find decoded offer objects with both exact SKU keys, not nearby text matches."""
    for match in re.finditer(r'"shopSku"\s*:', document):
        start = max(0, match.start() - 24000)
        for brace in reversed(list(re.finditer(r'\{', document[start:match.start()]))):
            try:
                obj, end = DECODER.raw_decode(document, start + brace.start())
            except ValueError:
                continue
            if end <= match.end() or "shopSku" not in obj:
                continue
            if str(obj.get("skuId")) == sku and str(obj.get("oskuId")) == sku:
                if obj.get("wareId") and obj.get("businessId"):
                    yield obj
            break


def inspect_card(card, audit, document):
    sku = card["sku"]
    ld = list(_json_ld(document))
    products = [obj for obj in ld if obj.get("@type") == "Product" and str(obj.get("sku")) == sku]
    breadcrumbs = [
        [entry.get("item", {}).get("name") for entry in obj.get("itemListElement", [])]
        for obj in ld if obj.get("@type") == "BreadcrumbList"
    ]
    description_texts = [{"source": "JSON-LD Product.description", "text": str(obj.get("description", ""))} for obj in products]
    for key in ("@card/AboutDescriptionV2", "@card/DescriptionBlockV2"):
        for obj in widgets(document, key):
            for field in ("shortDescription", "fullDescription", "description"):
                if isinstance(obj.get(field), str):
                    description_texts.append({"source": f"{key}.{field}", "text": obj[field]})
    unit_mentions = distinct({"source": value["source"], "excerpt": value["text"][max(0, hit.start()-55):hit.end()+65]}
                             for value in description_texts for hit in UNIT_TEXT.finditer(value["text"]))
    line_mentions = distinct({"source": value["source"], "excerpt": value["text"][max(0, hit.start()-40):hit.end()+60]}
                             for value in description_texts for hit in re.finditer(r"женск\w*|мужск\w*|для женщин|для мужчин", value["text"], re.I))
    attrs = []
    for widget in widgets(document, "@card/AboutFullSpecsListV2"):
        for section in widget.get("specs", []):
            for display in ("full", "compact"):
                block = section.get("specs", {}).get(display, {}) or {}
                for source, values in (
                    ("groups", [a for g in block.get("groups", []) for a in g.get("specs", [])]),
                    ("list", block.get("list", [])),
                ):
                    values = [a for a in values if isinstance(a, dict)]
                    if {str(a.get("value")) for a in values if a.get("name") == "Артикул Маркета"} != {sku}:
                        continue
                    attrs.extend({"source": f"{display}.{source}", "name": a["name"], "value": a.get("value")}
                                 for a in values if a.get("name"))
    attrs = distinct(attrs)
    # ShopInfoBlock identifies merchant business. The logistics shopId in the
    # offer object is a different identifier, so preserve both independently.
    offers = distinct({
        **{key: obj.get(key) for key in ("skuId", "oskuId", "wareId", "shopSku", "businessId", "shopId", "availableCount")},
        "delivery_options": [{key: opt.get(key) for key in ("type", "partnerType", "price")}
                             for opt in obj.get("allDeliveryOptions", [])],
        "matches_shop_info_business": str(obj["businessId"]) in {str(row["businessId"]) for row in audit["sku_matched_shop_info"]},
    } for obj in offer_objects(document, sku))
    selected = []
    for tag in re.findall(r'<[^<>]+filterId="74155816"[^<>]*>', html.unescape(document)):
        fields = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
        href = fields.get("pageHref", "")
        if href == "#" or re.search(r"/" + re.escape(sku) + r"(?:\?|$)", href):
            selected.append({key: fields.get(key) for key in ("valueId", "filterName", "value", "composeId", "pageHref")})
    selected = distinct(selected)
    return {
        "case_id": audit["case_id"], "sku": sku, "name": card["name"], "brand": card["brand"],
        "url": card["url"], "attempt": card["attempt"], "raw_sha256": audit["raw_sha256"],
        "previous_missing_core_fields": card["missing_core_fields"],
        "product_keys": distinct(sorted(obj) for obj in products),
        "offer_keys": distinct(sorted(o) for obj in products for o in ([obj.get("offers")] if isinstance(obj.get("offers"), dict) else obj.get("offers", [])) if isinstance(o, dict)),
        "breadcrumbs": breadcrumbs,
        "sku_bound_attribute_names": sorted({a["name"] for a in attrs}),
        "line_attributes": [a for a in attrs if a["name"] == "Пол"],
        "line_description_candidates": line_mentions if "product_line" in card["missing_core_fields"] else [],
        "model_and_certificate_candidates": [a for a in attrs if a["name"] in {"Группа продукции", "Объект сертификации", "Серия/линейка", "Код ТН ВЭД"}],
        "unit_attribute_candidates": [a for a in attrs if re.search(r"комплект|единиц|количеств|упаков", a["name"], re.I)],
        "unit_description_mentions": unit_mentions,
        "merchant_mapping_candidates": offers,
        "sku_matched_shop_info": audit["sku_matched_shop_info"],
        "gtin": audit["sku_bound_gtin_values"],
        "color": distinct(a["value"] for a in attrs if a["name"] == "Цвет товара"),
        "size_selector": selected,
        "size_tables": audit["size_tables"],
        "prior_exact_variant_sizes": [v["size"] for v in card["observed_size_variants"] if str(v["osku_id"]) == sku],
        "price_compose_ids": audit["observed_price_compose_ids"],
        "historical_offer": card["jsonld_offers"],
        "displayed_delivery_options": audit["displayed_delivery_options"],
        "user_has_address_values": distinct(re.findall(r'"userHasAddress"\s*:\s*(true|false)', document)),
        "new_guard_facts": [],
    }


def audit(result, previous, raw_dir, registry):
    by_attempt = {row["attempt"]: row for row in result["http"]}
    for row in by_attempt.values():
        raw = (raw_dir / row["raw_file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError(f"Raw hash mismatch: {row['raw_file']}")
    prior_cards = {row["sku"]: row for row in previous["cards"]}
    cards = []
    for case in result["cases"]:
        for card in case["cards"]:
            row = by_attempt[card["attempt"]]
            document = (raw_dir / row["raw_file"]).read_text(encoding="utf-8")
            cards.append(inspect_card(card, prior_cards[card["sku"]], document))
    brands = next(value for value in registry.values() if isinstance(value, list) and len(value) == registry["count"]
                  and all(isinstance(row, dict) and "brand_key" in row for row in value))
    source_rows = []
    for brand in brands:
        if brand["brand_key"] not in {"baon", "ostin", "respect", "thomas_munz"}:
            continue
        integration = brand["integration"]
        source_rows.append({"brand_key": brand["brand_key"], "name": brand["canonical_name"],
                            "direct_store": brand["direct_store"],
                            "integration": {key: integration[key] for key in ("direct_feed_status", "direct_api_status", "affiliate_feed_status", "affiliate_feed_evidence_url", "cpa_status", "cpa_urls", "commercial_acceptance")},
                            "size_reference_urls": brand["size_fit"]["table_urls_from_registry"],
                            "specific_size_live_stock_verified": brand["size_fit"]["specific_size_live_stock_verified"]})
    return {
        "scope": "P3a offline evidence; no new HTTP requests or guard facts",
        "verified_raw_hashes": len(by_attempt), "cards": cards,
        "brand_registry_date": registry["date"], "brand_registry_total": len(brands),
        "brand_registry_confirmed_direct_feed_or_api_count": sum(
            b["integration"]["direct_feed_status"] != "unconfirmed" or b["integration"]["direct_api_status"] != "unconfirmed" for b in brands),
        "affiliate_feed_candidates": [{"brand": b["canonical_name"], "status": b["integration"]["affiliate_feed_status"], "url": b["integration"]["affiliate_feed_evidence_url"]}
                                      for b in brands if b["integration"]["affiliate_feed_status"] != "unconfirmed"],
        "brand_source_candidates": source_rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("result", "previous", "raw-dir", "registry", "output"):
        parser.add_argument(f"--{argument}", required=True, type=Path)
    args = parser.parse_args()
    result = audit(load(args.result), load(args.previous), args.raw_dir, load(args.registry))
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
        output.write("\n")
