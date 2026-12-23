"""Generation-pipeline integration for one immutable office plan and its evidence ledger."""
from copy import deepcopy
from dataclasses import asdict, replace
from types import SimpleNamespace

from app.services.office.contracts import OfficeBlocked, blocked, CONTRACT_VERSION, GUARD_VERSION
from app.services.office.context import build_task
from app.services.office.guard import Coverage, assess_candidate, check_final, exhaustion_proof, request_outcome
from app.services.office.market_evidence import candidate_available_sizes, candidate_from_product
from app.services.office import trace


def provider_outcome(error,stage):
    code=str(error)
    reasons={
        "yandex_gender_target_unknown":"TARGET_UNKNOWN", "yandex_gender_target_conflict":"TARGET_CONFLICT",
        "yandex_gender_mapping_unavailable":"INTEGRATION_BLOCKED", "yandex_gender_filter_unverified":"FILTER_UNVERIFIED",
        "yandex_gender_evidence_unknown":"ATTR_UNKNOWN", "yandex_gender_search_incomplete":"SEARCH_LIMIT_BLOCKED",
    }
    if code in reasons:return blocked(reasons[code],stage,provider_code=code)
    if type(error).__name__ in {"YandexMarketAccessBlocked","TimeoutError","TimeoutException","ReadTimeout","ConnectTimeout","RequestException","HTTPError","ConnectionError","SSLError"}:
        return blocked("TRANSPORT_BLOCKED",stage,provider_code=type(error).__name__)
    return blocked("FINAL_CONSTRAINT_FAIL" if stage=="forming_outfits" else "TRANSPORT_BLOCKED",stage,provider_code=code if code.startswith("provider_") else type(error).__name__)


class OfficeRuntime:
    def __init__(self,generation,profile,settings):
        self.generation=generation
        self.legacy_budget=settings.office_experiment_legacy_budget
        self.diagnostic_constraint_transfer=settings.office_experiment_diagnostic_constraint_transfer
        self.clean_service_tokens=settings.office_experiment_clean_service_tokens
        self.open_query_types=settings.office_experiment_open_query_types
        self.optional_cotton_fraction=settings.office_experiment_optional_cotton_fraction
        self.repair_missing_categories=settings.office_experiment_repair_missing_categories
        self.localize_season=settings.office_experiment_localize_season
        self.localize_style=settings.office_experiment_localize_style
        self.model_interprets_request=settings.office_experiment_model_interprets_request
        self.walk_enabled=getattr(settings,"office_experiment_walk_enabled",False)
        self.task=build_task(generation,profile,legacy_budget=self.legacy_budget,optional_cotton_fraction=self.optional_cotton_fraction,
                             model_interprets_request=self.model_interprets_request,walk_enabled=self.walk_enabled)
        self.variant=settings.office_v013_prompt_variant
        self.iteration3_enabled=getattr(settings,"office_experiment_iteration3_enabled",False)
        self.allow_card_sizes=getattr(settings,"office_experiment_card_sizes_enabled",False)
        self.standalone_shirt_blouse_enabled=getattr(settings,"office_experiment_standalone_shirt_blouse_enabled",False)
        self.alternative_search_enabled=getattr(settings,"office_experiment_alternative_search_enabled",False)
        prior_contract = getattr(generation, "office_contract", None) or {}
        if (prior_contract.get("plan") or {}).get("manifest"):
            self.alternative_search_enabled = prior_contract.get("experiment_policy", {}).get("alternative_search_enabled", False)
        self.allow_unknown_unit_contents=settings.office_experiment_allow_unknown_unit_contents
        self.allow_unknown_gender_after_filter=settings.office_experiment_allow_unknown_gender_after_filter
        self.plan=None
        self.ledger={"version":CONTRACT_VERSION,"guard_version":GUARD_VERSION,"task":self.task.record(),"prompt_variant":self.variant,"retrieval":[],"candidate_checks":[],"edges":[],"submitted":[],"final_checks":[]}
        self.ledger["experiment_policy"]={"model_interprets_request":self.model_interprets_request,"brand_filter_enabled":settings.yandex_brand_filter_enabled,"allow_unknown_unit_contents":self.allow_unknown_unit_contents,"allow_unknown_gender_after_filter":self.allow_unknown_gender_after_filter,"legacy_budget":self.legacy_budget,"diagnostic_constraint_transfer":self.diagnostic_constraint_transfer,"clean_service_tokens":self.clean_service_tokens,"open_query_types":self.open_query_types,"optional_cotton_fraction":self.optional_cotton_fraction,"repair_missing_categories":self.repair_missing_categories,"localize_season":self.localize_season,"localize_style":self.localize_style}
        self.ledger["experiment_policy"]["season_relevance_enabled"] = getattr(settings,"yandex_season_relevance_enabled",False)
        self.ledger["experiment_policy"]["iteration3_enabled"]=self.iteration3_enabled
        self.ledger["experiment_policy"]["plan_review_enabled"]=getattr(settings,"office_experiment_plan_review_enabled",False)
        self.ledger["experiment_policy"]["walk_enabled"]=self.walk_enabled
        self.ledger["experiment_policy"]["card_sizes_enabled"]=self.allow_card_sizes
        self.ledger["experiment_policy"]["standalone_shirt_blouse_enabled"]=self.standalone_shirt_blouse_enabled
        self.ledger["experiment_policy"]["alternative_search_enabled"]=self.alternative_search_enabled
        self.pending={}
        self.candidates={}
        self.conflicting_ids=set()
        self.snapshots={}
        self.submitted={}
        self.precheck=self.task.precheck
        catalog_ready = (settings.catalog_provider == "yandex_market"
                         and settings.yandex_size_filter_enabled and settings.yandex_gender_filter_enabled)
        if not self.model_interprets_request:
            catalog_ready = catalog_ready and settings.yandex_brand_filter_enabled
        if self.precheck is None and not catalog_ready:
            self.precheck=blocked("INTEGRATION_BLOCKED","precheck",refs=("common_catalog_configuration",))

    def save(self):
        self.generation.office_contract=deepcopy(self.ledger)

    def stop(self,outcome):
        self.ledger["outcome"]=asdict(outcome)
        self.save()
        raise OfficeBlocked(outcome)

    def accept_plan(self,validation):
        self.ledger["plan"]=validation.record()
        trace.record("backend", "plan_validation", validation=self.ledger["plan"])
        if not validation.allow_http:self.stop(blocked(validation.reason_code or "PLAN_INVALID","plan",refs=validation.issues))
        self.plan=validation.manifest
        self.save()

    def inspect_card(self, search_item, item):
        source_role=search_item.category
        candidate=candidate_from_product(item,self.task,self.generation,source_role,search_item.id,allow_card_sizes=self.allow_card_sizes)
        slot=next((s for s in self.plan.slots if s.category==candidate.category),None)
        if self.iteration3_enabled and source_role=="outerwear" and (candidate.actual_type=="shirt" or self.standalone_shirt_blouse_enabled):
            layer=next((s for s in self.plan.slots if s.category=="outerwear" and s.compatible_types==("shirt",)),None)
            if layer is not None:
                slot=layer
        if slot is None or not candidate.actual_type:
            return candidate, None, None
        candidate=replace(candidate,role=slot.role_id)
        assessment=assess_candidate(self.task,self.plan,slot,candidate,allow_unknown_unit_contents=self.allow_unknown_unit_contents,allow_unknown_gender_after_filter=self.allow_unknown_gender_after_filter)
        return candidate, slot, assessment

    def select_cards(self,search_item,products,coverage,search_options):
        source_role=search_item.category
        observation={"role":source_role,"source_query_id":str(search_item.id),"coverage":deepcopy(coverage),"price_from":search_options.get("price_from"),"price_to":search_options.get("price_to"),"retained_by_provider":len(products),"eligible":0,"rejected":0,"unknown":0}
        self.ledger["retrieval"].append(observation)
        if coverage and coverage.get("reason")=="size_mapping_unavailable":
            self.stop(blocked("INTEGRATION_BLOCKED","retrieval",refs=("size_mapping_unavailable",)))
        self.pending={}
        accepted=[]
        for item in products:
            candidate,slot,assessment=self.inspect_card(search_item,item)
            if assessment is None:
                observation["unknown" if not candidate.category or not candidate.actual_type else "rejected"]+=1
                self.ledger["candidate_checks"].append({"sku":candidate.sku,"source_role":source_role,"actual_category":candidate.category,"state":"UNVERIFIED" if not candidate.category or not candidate.actual_type else "REJECTED","reason":"RETRIEVAL_MISMATCH"})
                continue
            self.ledger["candidate_checks"].append({"sku":candidate.sku,"variant":candidate.variant,"source_role":source_role,"role":slot.role_id,"assessment":assessment.record(),"facts":[asdict(f) for f in candidate.facts]})
            if assessment.state!="ELIGIBLE":
                observation["rejected" if assessment.state=="REJECTED" else "unknown"]+=1
                continue
            observation["eligible"]+=1
            row=deepcopy(item)
            row["category"]=candidate.category
            # Keep the proven selectable card sizes in the experimental mode.
            sizes=candidate_available_sizes(candidate,allow_card_sizes=self.allow_card_sizes)
            if sizes is not None:
                row["sizes"]=sizes
            if self.allow_card_sizes and candidate.value("size_match") is not None:
                row.setdefault("raw_data", {})["size_match"]=candidate.value("size_match")
            self.pending[candidate.sku]=candidate
            accepted.append(row)
        self.save()
        return accepted

    async def search(self, marketplace, search_item, options, *, query=None):
        with trace.scope(source_query_id=str(search_item.id), role=search_item.category,
                         search_attempt=len(self.ledger["retrieval"])+1):
            return await self._search_observed(marketplace, search_item, options, query=query)

    async def _search_observed(self, marketplace, search_item, options, *, query=None):
        effective_query = search_item.search_query if query is None else query
        if effective_query != search_item.search_query:
            correction={"source_query_id":str(search_item.id),"role":search_item.category,
                        "original":search_item.search_query,"effective":effective_query,"target_season":options.get("target_season")}
            if correction not in self.ledger.setdefault("season_query_corrections",[]):
                self.ledger["season_query_corrections"].append(correction)
                self.save()
        trace.record("backend", "search_request", query=effective_query, options=options)
        try:
            market_options=dict(options)
            if options.get("diversity_enabled"):
                seen = {c.sku for c in self.candidates.values()} if options.get("candidate_limit") else set()
                def eligible(item):
                    candidate,slot,assessment=self.inspect_card(search_item,item)
                    return candidate.sku not in seen and assessment is not None and assessment.state=="ELIGIBLE" and slot.role_id==search_item.category
                market_options["diversity_eligibility"]=eligible
            products=await marketplace.search_products(effective_query,**market_options)
        except Exception as error:
            trace.record("backend", "search_error", error_type=type(error).__name__,
                         outcome=asdict(provider_outcome(error,"retrieval")))
            self.ledger["retrieval"].append({"role":search_item.category,"source_query_id":str(search_item.id),
                "coverage":deepcopy(getattr(marketplace,"last_search_coverage",None)),"price_from":options.get("price_from"),
                "price_to":options.get("price_to"),"retained_by_provider":0,"eligible":0,"rejected":0,"unknown":1,
                "error":asdict(provider_outcome(error,"retrieval"))})
            self.save()
            if options.get("candidate_limit") and str(error) in {"yandex_gender_evidence_unknown", "yandex_gender_search_incomplete"}:
                # This alternative was inconclusive; the remaining queries for the role may still supply candidates.
                return []
            raise
        offset=len(self.ledger["candidate_checks"])
        selected=self.select_cards(search_item,products,getattr(marketplace,"last_search_coverage",None),options)
        trace.record("backend", "guard_decisions", checks=self.ledger["candidate_checks"][offset:],
                     accepted_skus=[str(p["external_id"]) for p in selected],
                     coverage=self.ledger["retrieval"][-1])
        return selected

    def bind_saved(self,saved_products):
        for p in saved_products:
            candidate=self.pending.get(str(p.external_id))
            if candidate is None:continue
            candidate=replace(candidate,product_uuid=str(p.id))
            previous=self.candidates.get(str(p.id))
            # Duplicate source edges are different provenance, not different physical variants.
            fields={fact.field for fact in candidate.facts} | ({fact.field for fact in previous.facts} if previous else set())
            if previous and (previous.variant!=candidate.variant or previous.role!=candidate.role or any(previous.value(name)!=candidate.value(name) for name in fields)):
                self.conflicting_ids.add(str(p.id))
                self.ledger.setdefault("duplicate_conflicts",[]).append({"uuid":str(p.id),"first":previous.fingerprint,"second":candidate.fingerprint})
            if not previous:self.candidates[str(p.id)]=candidate
            edge={"generation_id":self.task.generation_id,"plan_id":self.plan.plan_id,"role_id":candidate.role,"source_query_id":candidate.source_query_id,"product_uuid":str(p.id),"sku":candidate.sku,"variant_id":candidate.variant,"category":candidate.category,"type":candidate.actual_type,"eligibility_ref":candidate.fingerprint}
            if edge not in self.ledger["edges"]:self.ledger["edges"].append(edge)
            if str(p.id) not in self.snapshots:
                self.snapshots[str(p.id)]=SimpleNamespace(**{column.key:deepcopy(getattr(p,column.key)) for column in p.__table__.columns})
        self.save()

    def products(self):
        return [p for key,p in self.snapshots.items() if key not in self.conflicting_ids]

    def coverage(self):
        rows=[]
        for slot in self.plan.slots:
            attempts=[a for a in self.ledger["retrieval"] if a["role"]==slot.role_id]
            full=next((a for a in reversed(attempts) if a["price_from"] is None and a["price_to"] is None),None)
            complete=bool(full and full["coverage"] and full["coverage"].get("complete"))
            if self.alternative_search_enabled:
                full_by_query = {a["source_query_id"]: a for a in attempts if a["price_from"] is None and a["price_to"] is None}
                expected = sum(i["category"] == slot.role_id for i in self.ledger["plan"]["effective"]["items"])
                complete = len(full_by_query) == expected and all(a["coverage"] and a["coverage"].get("complete") for a in full_by_query.values())
            unknown=sum(a["unknown"]+(a["coverage"] or {}).get("unknown",0) for a in attempts)
            rows.append(Coverage(slot.role_id,complete,(full["coverage"].get("proof") if complete else None),
                sum(c.role==slot.role_id for key,c in self.candidates.items() if key not in self.conflicting_ids),
                sum(a["rejected"]+(a["coverage"] or {}).get("rejected",0) for a in attempts),unknown,
                sum(len((a["coverage"] or {}).get("pages",[])) for a in attempts),"verified_zero_total" if complete else "bounded_or_unverified"))
        return rows

    def no_candidates(self, reason="ROLE_MISSING",*,assembler=False):
        coverage=self.coverage()
        pools={s.role_id:[c for k,c in self.candidates.items() if c.role==s.role_id and k not in self.conflicting_ids] for s in self.plan.slots}
        proof=exhaustion_proof(self.task,self.plan,coverage,pools,allow_unknown_unit_contents=self.allow_unknown_unit_contents,allow_unknown_gender_after_filter=self.allow_unknown_gender_after_filter,legacy_budget=self.legacy_budget)
        self.ledger["coverage"]=[asdict(r) for r in coverage]
        if any(r.unknown for r in coverage) or self.conflicting_ids:reason="ATTR_UNKNOWN"
        elif not assembler and not proof:reason="SEARCH_LIMIT_BLOCKED"
        self.stop(request_outcome(reason=reason,stage="assembler" if assembler else "retrieval",proof=proof))

    def prepare_submission(self,products):
        self.submitted={str(p.id):self.candidates[str(p.id)] for p in products if str(p.id) in self.candidates and str(p.id) not in self.conflicting_ids}
        self.ledger["submitted"]=[{"uuid":key,**asdict(c),"fingerprint":c.fingerprint} for key,c in self.submitted.items()]
        self.ledger["assembler"]={"input_count":len(self.submitted),"examined_subset":"unavailable", "coverage":[asdict(r) for r in self.coverage()]}
        if {c.role for c in self.submitted.values()}!={s.role_id for s in self.plan.slots}:self.no_candidates()
        self.save()

    def validate_response(self,response,current_products):
        current={}
        for p in current_products:
            key=str(p.id);original=self.submitted.get(key)
            if original is None:continue
            data={"external_id":p.external_id,"raw_data":p.raw_data,"price":p.price}
            fresh=candidate_from_product(data,self.task,self.generation,original.source_role,original.source_query_id,p.id,allow_card_sizes=self.allow_card_sizes)
            current[key]=replace(fresh,role=original.role)
        results=[];ready=[]
        for outfit in response.outfits:
            result=check_final(self.task,self.plan,self.submitted,response.generation_id,outfit.items,current,str(outfit.rank),allow_unknown_unit_contents=self.allow_unknown_unit_contents,allow_unknown_gender_after_filter=self.allow_unknown_gender_after_filter,legacy_budget=self.legacy_budget)
            results.append(result)
            if result.state=="READY":ready.append((outfit,result.soft_relevance))
        self.ledger["final_checks"]=[asdict(r) for r in results]
        self.ledger["assembler"]["response_generation_id"]=str(response.generation_id)
        self.ledger["assembler"]["response_count"]=len(response.outfits)
        self.ledger["assembler"]["response"]=response.model_dump(mode="json")
        ordered=sorted(ready,key=lambda entry:entry[1],reverse=True)
        if ordered!=ready:
            self.ledger["assembler"]["preference_order"]=[{"original_rank":outfit.rank,"output_rank":index,"soft_relevance":score}
                for index,(outfit,score) in enumerate(ordered,1)]
            ready_outfits=[outfit.model_copy(update={"rank":index}) for index,(outfit,_) in enumerate(ordered,1)]
        else:
            ready_outfits=[outfit for outfit,_ in ready]
        if not response.outfits:self.no_candidates("ASSEMBLER_COVERAGE_LIMIT",assembler=True)
        outcome=request_outcome(final=results,reason="FINAL_CONSTRAINT_FAIL")
        self.ledger["outcome"]=asdict(outcome)
        self.save()
        if not ready:self.stop(outcome)
        return response.model_copy(update={"outfits":ready_outfits})
