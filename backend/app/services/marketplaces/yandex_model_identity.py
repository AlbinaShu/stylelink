"""Conservative model and variant identity from SKU-bound Market data."""
import json
import re


def _normalized(value):
    return " ".join(value.strip().casefold().split()).strip(",") if isinstance(value,str) else ""


def _single(values):
    clean = {_normalized(v) for v in values if _normalized(v)}
    return next(iter(clean)) if len(clean)==1 else None


def model_identity(document, sku, attributes, variants=()):
    """The manufacturer model number can span different Market parent IDs.

    Never infer a common model from a title, shared category, colour or price.
    The supplied attributes are already bound to the precise article by _specs.
    """
    sku=str(sku)
    attrs={}
    for name,value,_ in attributes:
        attrs.setdefault(name.strip().casefold(),[]).append(value)
    brand=_single(attrs.get("бренд",[]))
    number=_single(attrs.get("номер модели",[]))
    parent_ids=set()
    decoder=json.JSONDecoder()
    for match in re.finditer(r'"(?:wishlistButton|asyncAttrs)"\s*:\s*\{',document):
        try:
            obj,_=decoder.raw_decode(document,match.end()-1)
        except ValueError:
            continue
        osku=obj.get("oskuId") or obj.get("mskuId") or obj.get("msku")
        parent=obj.get("modelId")
        if str(osku)==sku and isinstance(parent,(str,int)) and str(parent).isdigit():
            parent_ids.add(str(parent))
    parent=next(iter(parent_ids)) if len(parent_ids)==1 else None
    if brand and number and number not in {"нет","не указан","-","0"}:
        key=json.dumps(["manufacturer",brand,number],ensure_ascii=False,separators=(",",":"))
        identity_source="sku_bound_brand_and_model_number"
    elif parent:
        key=f"market-parent:{parent}"
        identity_source="sku_bound_market_model_id"
    else:
        key=None
        identity_source="unknown"
    silhouette=_single(attrs.get("силуэт",[]))
    cut=_single(attrs.get("крой",[])) or _single(attrs.get("фасон",[]))
    return {"family_key":key,"identity_source":identity_source,"parent_id":parent,
            "brand":brand,"model_number":number,"color":_single(attrs.get("цвет товара",[])),
            "silhouette":silhouette,"cut":cut,
            "variant_sizes":list(dict.fromkeys(str(v['size']) for v in variants if str(v.get('osku_id'))==sku and v.get('size') is not None))}


def family_key(product):
    raw=product.get("raw_data") if isinstance(product,dict) else getattr(product,"raw_data",None)
    return ((raw or {}).get("model_identity") or {}).get("family_key")


def model_distribution(products):
    counts={}
    unknown=0
    for product in products:
        key=family_key(product)
        if key is None:unknown+=1
        else:counts[key]=counts.get(key,0)+1
    dominant=max(counts.values(),default=0)
    return {"known_model_count":len(counts),"unknown_model_skus":unknown,
            "dominant_model_skus":dominant,"dominant":dominant*2>len(products),"sku_count":len(products)}
