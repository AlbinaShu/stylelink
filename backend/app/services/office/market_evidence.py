"""Translate only SKU-bound structured card facts into the office evidence contract."""
import html
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from app.services.office.context import TYPE_ROLES, types_in
from app.services.office.contracts import CONTRACT_VERSION, minor
from app.services.office.guard import Candidate, Fact
from app.services.size_recommendation_service import SizeRecommendationService


def _json_ld(document):
    for match in re.finditer(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', html.unescape(document), re.S):
        try:
            value=json.loads(match.group(1))
        except ValueError:
            continue
        for obj in value if isinstance(value,list) else [value]:
            if isinstance(obj,dict):yield obj


def _specs(document,sku):
    decoder=json.JSONDecoder()
    for match in re.finditer(r'"@card/AboutFullSpecsListV2"\s*:\s*\{',document):
        try:widgets,_=decoder.raw_decode(document,document.index("{",match.start()))
        except ValueError:continue
        for widget in widgets.values():
            if not isinstance(widget,dict):continue
            for section in widget.get("specs",[]) or []:
                if not isinstance(section,dict):continue
                block=section.get("specs",{})
                if not isinstance(block,dict):continue
                for display in ("full","compact"):
                    groups=(block.get(display) or {}).get("groups",[])
                    attrs=[a for g in groups if isinstance(g,dict) for a in g.get("specs",[]) if isinstance(a,dict)]
                    if {str(a.get("value")) for a in attrs if a.get("name")=="Артикул Маркета"}!={sku}:continue
                    for a in attrs:
                        if a.get("name") and isinstance(a.get("value"),str):yield a["name"],a["value"],display


FIBERS={"хлопок":"cotton","хлопка":"cotton","шерсть":"wool","шерсти":"wool","полиэстер":"polyester","вискоза":"viscose","эластан":"elastane","лен":"linen","лён":"linen","акрил":"acrylic","полиамид":"polyamide","нейлон":"nylon","шелк":"silk","шёлк":"silk"}


def _composition(main,lining):
    parts=[]
    for name,text in (("main",main),("lining",lining)):
        if text is None:continue
        if name=="lining" and "без подкладки" in text.casefold():
            parts.append({"part":name,"fibers":[],"complete":True});continue
        found=[]
        for label,fiber in FIBERS.items():
            match=re.search(r"\b"+label+r"\s*(\d+(?:[.,]\d+)?)\s*%|\b(\d+(?:[.,]\d+)?)\s*%\s*"+label+r"\b",text,re.I)
            if match:found.append({"fiber":fiber,"percent":float((match.group(1) or match.group(2)).replace(",","."))})
            elif re.search(r"\b"+label+r"\b",text,re.I):found.append({"fiber":fiber,"percent":None})
        unique=list({x["fiber"]:x for x in found}.values())
        complete=bool(unique) and all(x["percent"] is not None for x in unique) and sum(x["percent"] for x in unique)==100
        parts.append({"part":name,"fibers":unique,"complete":complete})
    return {"parts":parts,"complete":len(parts)==2 and all(p["complete"] for p in parts)} if parts else None


def bound_card_size_variants(raw, sku, variant_sizes):
    """Sizes exposed by the same card selector, bound through the current SKU."""
    grouped = {}
    for row in raw.get("variants") or []:
        if not isinstance(row, dict):
            continue
        variant_id = str(row.get("osku_id"))
        size = str(row.get("size") or "").strip()
        if not variant_id.isdigit() or int(variant_id) <= 0 or not size:
            continue
        grouped.setdefault(variant_id, set()).add(size)
    # Require the source SKU and its proven size labels in the selector.
    if not variant_sizes or grouped.get(str(sku)) != set(variant_sizes):
        return []
    # Ambiguous size labels for any alternate article are not a usable choice.
    return [{"osku_id": variant_id, "size": next(iter(labels))}
            for variant_id, labels in grouped.items() if len(labels) == 1]


def candidate_available_sizes(candidate, *, allow_card_sizes=False):
    if allow_card_sizes:
        variants = candidate.value("card_size_variants")
        if variants:
            return list(dict.fromkeys([*(candidate.value("variant_sizes") or []), *(row["size"] for row in variants)]))
    return candidate.value("variant_sizes")


def capture_card_facts(document, product):
    """No title/slug guesses, grouped variant prices or unknown delivery fees are promoted to verified facts."""
    sku=str(product.get("external_id"))
    url=product.get("product_url") or ""
    now=datetime.now(timezone.utc).isoformat()
    facts=[]
    def add(name,value,source,ref=url):
        if value is None:return
        fact=Fact(name,value,sku,sku,source,ref,now,CONTRACT_VERSION)
        if fact not in facts:facts.append(fact)
    objects=list(_json_ld(document))
    raw=product.get("raw_data") or {}
    attrs=list(_specs(document,sku))
    variants=[v for v in raw.get("variants",[]) if str(v.get("osku_id"))==sku]
    # Market may serialize a different Product.sku while its Offer.url, the
    # selected card's article and its variant table identify the requested SKU.
    article_bound=any(name=="Артикул Маркета" and value==sku for name,value,_ in attrs)
    matched=[o for o in objects if o.get("@type")=="Product" and (str(o.get("sku"))==sku or (article_bound and variants))]
    offers=[]
    for obj in matched:
        values=obj.get("offers")
        for offer in values if isinstance(values,list) else [values]:
            if not isinstance(offer,dict) or offer.get("@type")!="Offer":continue
            offer_url=urlsplit(offer.get("url") or "")
            if offer_url.scheme!="https" or offer_url.hostname!="market.yandex.ru" or offer_url.path.rsplit("/",1)[-1]!=sku:continue
            offers.append(offer)
            add("variant_identity",True,"structured_variant")
            if minor(offer.get("price")) is not None:add("price",offer["price"],"structured_variant")
            if isinstance(offer.get("priceCurrency"),str):add("currency",offer["priceCurrency"],"structured_variant")
            availability=offer.get("availability")
            if availability in {"https://schema.org/InStock","http://schema.org/InStock"}:add("stock",True,"structured_variant")
            elif availability in {"https://schema.org/OutOfStock","http://schema.org/OutOfStock"}:add("stock",False,"structured_variant")
            # The current provider does not establish binding mandatory delivery charges for the user's region.
            if product.get("brand") and (product.get("raw_data") or {}).get("brand_source")=="json_ld":
                add("brand",product["brand"],"structured_variant")
    # Independent taxonomy from structured breadcrumb, only on the matching product page.
    if offers:
        for obj in objects:
            if obj.get("@type")!="BreadcrumbList":continue
            for crumb in reversed(obj.get("itemListElement",[])):
                name=(crumb.get("item") or {}).get("name","")
                types=types_in(name)
                if len(types)==1:
                    typ=types[0];add("category",TYPE_ROLES[typ],"structured_card");add("item_type",typ,"structured_card");break
    proof=raw.get("gender_evidence") or {}
    if proof.get("status")=="PASS" and proof.get("line") and proof.get("mapping_version") and any(str(e.get("sku"))==sku for e in proof.get("evidence",[])):
        add("product_line",proof["line"],"structured_card")
        add("policy_filter",True,"policy_log")
    elif (proof.get("status") == "UNVERIFIED" and proof.get("admitted_via_filter") is True
          and proof.get("filter_verified") is True and not proof.get("evidence")
          and proof.get("mapping_version") and proof.get("requested_filter")):
        add("policy_filter",True,"policy_log")
        add("gender_filter_verified",True,"policy_log")
    for name,value,display in attrs:
        normalized=value.strip().casefold()
        if name=="Бренд":add("brand",value,"structured_card")
        if name=="Цвет товара":
            add("color",{"красный":"red","яркий":"bright"}.get(normalized,normalized),"structured_card")
        if name in {"Силуэт","Крой","Посадка"}:
            cut={"прилегающий":"fitted","приталенный":"fitted","облегающий":"fitted","свободный":"loose","оверсайз":"loose"}.get(normalized)
            add("fit_cut",cut,"structured_card")
        if name in {"Принт","Рисунок"} and re.search(r"ч[её]рно[- ]бел\w*\s+клет",normalized):add("pattern","black_white_check","structured_card")
        if name=="Длина" and re.fullmatch(r"\d+(?:[.,]\d+)?\s*см",normalized):add("length",float(re.sub(r"\s*см", "",normalized).replace(",",".")),"structured_card")
        if name in {"Тип каблука","Каблук"}:
            if normalized in {"без каблука","плоская подошва"}:add("heel","flat","structured_card")
            elif normalized in {"низкий","высокий","шпилька","танкетка","устойчивый"}:add("heel","constructive_heel","structured_card")
        if name=="Высота каблука" and re.fullmatch(r"\d+(?:[.,]\d+)?\s*см",normalized):
            height=float(normalized.replace(",",".").split()[0]);add("heel","flat" if height==0 else "constructive_heel","structured_card")
        if name in {"Комплектация","Единица продажи"}:
            if normalized in {"1 шт.","1 шт","1 предмет"}:add("unit_contents","single","structured_card")
            elif "комплект" in normalized or "набор" in normalized:add("unit_contents","set","structured_card")
        if name=="Тип" and normalized in {"костюм","комплект"}:add("unit_contents","set","structured_card")
    main={v for n,v,_ in attrs if n=="Состав материала"};lining={v for n,v,_ in attrs if n in {"Материал подкладки","Состав подкладки"}}
    if len(main)<=1 and len(lining)<=1:
        material=_composition(next(iter(main),None),next(iter(lining),None))
        if material:
            add("material_include",material,"structured_card");add("material_exclude",material,"structured_card")
    matched_sizes=list(dict.fromkeys(str(v["size"]) for v in variants if v.get("size") is not None))
    if matched_sizes and offers:
        add("variant_sizes",matched_sizes,"structured_variant")
    return [f.__dict__ for f in facts]


def candidate_from_product(data, task, generation, source_role, source_query_id=None, product_uuid=None, *, allow_card_sizes=False):
    raw=data.get("raw_data") or {};sku=str(data.get("external_id"))
    try:
        facts=tuple(Fact(**f) for f in raw.get("office_facts",[]))
    except (TypeError, ValueError):
        facts=()
    if any(f.field=="price" and minor(f.value)!=minor(data.get("price")) for f in facts):
        facts=tuple(f for f in facts if f.field!="price")
    variant=sku if any(f.field=="variant_identity" and f.value is True and f.sku==sku and f.variant==sku for f in facts) else None
    candidate=Candidate(sku,variant,str(product_uuid) if product_uuid else None,source_role,source_role,None,None,facts,str(source_query_id) if source_query_id else None)
    category=candidate.value("category");typ=candidate.value("item_type")
    if category and variant and category!="accessory":
        source_sizes=candidate.value("variant_sizes")
        if allow_card_sizes and source_sizes and not candidate.values("card_size_variants"):
            # Existing snapshots already store the selector and a SKU-bound size fact.
            # Recover evidence for the selector without promoting unknown size mappings.
            card_variants=bound_card_size_variants(raw,sku,source_sizes)
            ref=next(f for f in facts if f.field=="variant_sizes")
            if card_variants:
                facts=(*facts,Fact("card_size_variants",card_variants,sku,variant,"structured_card",ref.source_ref,ref.checked_at,CONTRACT_VERSION))
                candidate=Candidate(sku,variant,candidate.product_uuid,source_role,source_role,None,None,facts,candidate.source_query_id)
        sizes=candidate_available_sizes(candidate,allow_card_sizes=allow_card_sizes)
        target=SizeRecommendationService.target_size_for_category(category=category,gender=generation.gender,chest=generation.chest,waist=generation.waist,hips=generation.hips,shoe_size=generation.shoe_size)
        if target is not None and sizes:
            selected=SizeRecommendationService.select_search_candidate_size(target,sizes,category)
            card_variants=candidate.value("card_size_variants") if allow_card_sizes else None
            ref=next(f for f in facts if f.field==("card_size_variants" if card_variants else "variant_sizes"))
            facts=(*facts,Fact("size_eligibility",selected is not None,sku,variant,"system_verified",ref.source_ref,ref.checked_at,"frozen-size-service"))
            if allow_card_sizes:
                selected_ids=[row["osku_id"] for row in card_variants or [] if row["size"]==selected]
                on_source=selected is not None and selected in (source_sizes or [])
                match={"target":target,"selected_size":selected,"source_sizes":source_sizes or [],
                       "card_sizes":sizes,"matching_skus":selected_ids,
                       "scope":"source_sku" if on_source else "card_variant" if selected is not None else "no_match",
                       "alternate_price_stock_confirmed":False}
                facts=(*facts,Fact("size_match",match,sku,variant,"system_verified",ref.source_ref,ref.checked_at,"card-size-selection-v1"))
    return Candidate(sku,variant,str(product_uuid) if product_uuid else None,source_role,category or source_role,category,typ,facts,str(source_query_id) if source_query_id else None)
