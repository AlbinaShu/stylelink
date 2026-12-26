"""Independent expected-set, candidate and final configuration checks for office v0.1.3."""
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from itertools import product
import math
from typing import Any

from app.services.office.contracts import CONTRACT_VERSION, GUARD_VERSION, Constraint, Outcome, RequestState, blocked, digest, minor
from app.services.office.context import TYPE_ROLES, compatible_types


VERIFIED_SOURCES = {"structured_variant","structured_card","policy_log","human_verified","system_verified"}


@dataclass(frozen=True)
class GateKey:
    contract_version: str
    task_id: str
    generation_id: str
    plan_id: str
    stage: str
    constraint_id: str
    subject_kind: str
    subject_id: str
    role_id: str | None = None
    sku_id: str | None = None
    variant_id: str | None = None
    outfit_id: str | None = None


@dataclass(frozen=True)
class ExpectedGate:
    key: GateKey
    constraint: Constraint
    allow_na: bool = False
    allow_unknown_without_evidence: bool = False


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    key: GateKey
    value: Any
    source_kind: str
    source_ref: str
    source_version: str | None
    checked_at: str | None
    state: str = "VERIFIED"


@dataclass(frozen=True)
class GateResult:
    key: GateKey
    kind: str
    required: bool
    status: str
    evidence_ids: tuple[str,...] = ()
    reason_code: str | None = None
    na_reason: str | None = None


@dataclass
class Assessment:
    state: str
    gates: list[GateResult]
    integrity_issues: list[str]
    deferred: tuple[str,...]=()
    expected: list[ExpectedGate]=field(default_factory=list)
    evidence: list[Evidence]=field(default_factory=list)

    def record(self):
        return {"state":self.state,"gates":[asdict(g) for g in self.gates],"integrity_issues":self.integrity_issues,"deferred":self.deferred,
                "expected":[asdict(g) for g in self.expected],"evidence":[asdict(e) for e in self.evidence]}


def verify_gate_set(expected: list[ExpectedGate], received: list[GateResult], *, deferred=(), evidence: list[Evidence] | None=None) -> Assessment:
    """Expected gates are authoritative; absence, duplicate and wrong identities cannot pass."""
    if not expected:
        return Assessment("UNVERIFIED",[],["EXPECTED_SET_EMPTY"],tuple(deferred))
    lookup={g.key:g for g in expected}
    integrity=[]
    if len(lookup)!=len(expected):integrity.append("DUPLICATE_EXPECTED_GATE")
    by_key={k:[] for k in lookup}
    for g in received:
        if g.key not in lookup:integrity.append("WRONG_GATE_SCOPE_OR_SUBJECT")
        else:by_key[g.key].append(g)
    evidence_map={e.evidence_id:e for e in evidence or []}
    if len(evidence_map)!=len(evidence or []):integrity.append("DUPLICATE_EVIDENCE_ID")
    blocking_integrity=bool(integrity)
    results=[]
    allowed_unknown=set()
    for key,spec in lookup.items():
        rows=by_key[key]
        c=spec.constraint
        reason=None
        previous_issue_count=len(integrity)
        if not rows:reason="GATE_MISSING"
        elif len(rows)!=1:reason="DUPLICATE_GATE";integrity.append(reason)
        else:
            row=rows[0]
            verified_values=[e.value for e in evidence or [] if verified_evidence(e,key)]
            referenced=[evidence_map.get(i) for i in row.evidence_ids]
            references_valid=bool(referenced) and all(verified_evidence(e,key) for e in referenced)
            if row.required!=c.required or row.kind!=c.kind:
                reason="GATE_METADATA_MISMATCH";integrity.append(reason)
            elif verified_values and any(digest(value)!=digest(verified_values[0]) for value in verified_values):
                reason="EVIDENCE_CONFLICT";integrity.append(reason)
            elif row.status not in {"PASS","FAIL","UNKNOWN","NA"}:
                reason="INVALID_GATE_STATUS";integrity.append(reason)
            elif row.status=="NA" and not justified_na(spec,row,referenced,references_valid):
                reason="UNJUSTIFIED_NA";integrity.append(reason)
            elif row.status in {"PASS","FAIL"} and not references_valid:
                reason="EVIDENCE_IDENTITY_OR_STATE";integrity.append(reason)
            elif row.status in {"PASS","FAIL"} and evaluate_gate_value(spec,referenced[0].value)!=row.status:
                reason="EVIDENCE_STATUS_MISMATCH";integrity.append(reason)
            else:
                results.append(row)
                if (spec.allow_unknown_without_evidence and c.field in {"unit_contents", "product_line"} and
                        row.status == "UNKNOWN" and row.reason_code == "ATTR_UNKNOWN" and
                        not verified_values and not row.evidence_ids):
                    allowed_unknown.add(key)
        if reason:results.append(GateResult(key,c.kind,c.required,"UNKNOWN",reason_code=reason))
        if len(integrity)>previous_issue_count and (c.required or c.kind!="SOFT"):
            blocking_integrity=True
    if any(g.required and g.kind=="HARD" and g.status=="FAIL" for g in results):state="REJECTED"
    elif blocking_integrity or any(g.required and ((g.status=="UNKNOWN" and g.key not in allowed_unknown) or (g.kind in {"POLICY","EVIDENCE"} and g.status=="FAIL")) for g in results):state="UNVERIFIED"
    else:state="ELIGIBLE"
    return Assessment(state,results,integrity,tuple(deferred),expected,evidence or [])


def verified_evidence(evidence: Evidence | None, key: GateKey) -> bool:
    return bool(evidence and evidence.key==key and evidence.state=="VERIFIED" and
                evidence.source_kind in VERIFIED_SOURCES and evidence.source_ref and
                evidence.source_version and evidence.checked_at)


def justified_na(spec: ExpectedGate, row: GateResult, referenced: list, references_valid: bool) -> bool:
    if not spec.allow_na:
        return False
    constraint=spec.constraint
    if constraint.field=="size_eligibility" and row.na_reason=="verified_size_less_item":
        return references_valid and all(e.value=="size_less" for e in referenced)
    return (constraint.field=="material_include" and constraint.applicability=="NA" and not constraint.required
            and row.na_reason=="no_material_requirement" and not referenced)


def evaluate_gate_value(spec: ExpectedGate, value: Any) -> str:
    constraint=spec.constraint
    if constraint.field=="budget":
        return evaluate_budget_evidence(constraint.value,value)[0]
    if spec.key.subject_kind=="outfit" and constraint.field not in {"plan_conformance","complete_roles"}:
        if not isinstance(value,dict) or not isinstance(value.get("values"),list):
            return "UNKNOWN"
        return outfit_attribute_status(constraint,value["values"])
    return compare(constraint,value)


def compare(c: Constraint, value: Any) -> str:
    try:
        return compare_typed_value(c,value)
    except (TypeError, ValueError, AttributeError):
        return "UNKNOWN"


def compare_typed_value(c: Constraint, value: Any) -> str:
    if value is None or c.ambiguity!="NONE":return "UNKNOWN"
    if isinstance(c.value,bool) and type(value) is not bool:return "UNKNOWN"
    if c.field=="price" and c.op=="exists":return "PASS" if minor(value) is not None else "UNKNOWN"
    if c.field in {"material_include","material_exclude"}:
        if not isinstance(value,dict):return "UNKNOWN"
        parts=value.get("parts",[])
        if not isinstance(parts,list) or any(not isinstance(p,dict) or not isinstance(p.get("fibers"),list) or any(not isinstance(f,dict) or not isinstance(f.get("fiber"),str) for f in p["fibers"]) for p in parts):return "UNKNOWN"
        target=c.value.get("fiber") if isinstance(c.value,dict) else c.value
        fibers=[fiber for part in parts if isinstance(part,dict) for fiber in part.get("fibers",[]) if isinstance(fiber,dict)]
        found=[f for f in fibers if f.get("fiber")==target]
        complete=bool(parts) and value.get("complete") is True and all(p.get("complete") is True for p in parts if isinstance(p,dict))
        if c.op=="excludes":return "FAIL" if found else "PASS" if complete else "UNKNOWN"
        if c.op=="contains":return "PASS" if found else "FAIL" if complete else "UNKNOWN"
        if c.op=="eq" and isinstance(c.value,dict):
            if c.value.get("part")=="main":
                main=[p for p in parts if p.get("part")=="main"]
                if len(main)!=1:return "UNKNOWN"
                observed=[f.get("percent") for f in main[0]["fibers"] if f.get("fiber")==target]
                if not observed:
                    if main[0].get("complete") is not True:return "UNKNOWN"
                    return "PASS" if c.value.get("percent")==0 else "FAIL"
                if (any(type(n) not in (int,float) or not math.isfinite(n) or not 0<=n<=100 for n in observed) or
                        any(n!=observed[0] for n in observed)):return "UNKNOWN"
                return "PASS" if observed[0]==c.value.get("percent") else "FAIL"
            if not complete or not fibers:return "UNKNOWN"
            return "PASS" if all(f.get("fiber")==target and f.get("percent")==c.value.get("percent") for f in fibers) else "FAIL"
        return "UNKNOWN"
    if c.field in {"item_type","category","product_line","currency","brand","color","fit_cut","pattern","heel","unit_contents","context"} and (not isinstance(value,str) or not value.strip()):return "UNKNOWN"
    if c.field=="item_type" and value not in TYPE_ROLES:return "UNKNOWN"
    if c.field=="category" and value not in TYPE_ROLES.values():return "UNKNOWN"
    if c.field=="product_line" and value not in {"female","male","unisex","children"}:return "UNKNOWN"
    if c.field=="length" and (type(value) not in {int,float} or not math.isfinite(value) or value<0):return "UNKNOWN"
    if c.field=="product_line" and c.op=="compatible":
        return "PASS" if value in {c.value,"unisex"} else "FAIL"
    if c.field=="item_type" and c.op=="eq":return "PASS" if value in compatible_types(c.value) else "FAIL"
    if c.op=="eq":return "PASS" if (str(value).casefold()==str(c.value).casefold() if isinstance(value,str) and isinstance(c.value,str) else value==c.value) else "FAIL"
    if c.op=="neq":return "PASS" if value!=c.value else "FAIL"
    if c.op=="in":return "PASS" if value in c.value else "FAIL"
    if c.op=="not_in":return "PASS" if value not in c.value else "FAIL"
    if c.op=="exists":return "PASS" if value is not None else "UNKNOWN"
    if c.op=="lte":return "PASS" if value<=c.value else "FAIL"
    if c.op=="gte":return "PASS" if value>=c.value else "FAIL"
    if c.op=="contains":return "PASS" if c.value in value else "FAIL"
    if c.op=="excludes":return "PASS" if c.value not in value else "FAIL"
    return "UNKNOWN"


def gate_key(task,plan,stage,constraint_id,subject_kind,subject_id,role=None,sku=None,variant=None,outfit=None):
    return GateKey(CONTRACT_VERSION,task.task_id,task.generation_id,plan.plan_id,stage,constraint_id,subject_kind,str(subject_id),role,
                   str(sku) if sku is not None else None,str(variant) if variant is not None else None,outfit)


@dataclass(frozen=True)
class Fact:
    field: str
    value: Any
    sku: str
    variant: str | None
    source_kind: str
    source_ref: str
    checked_at: str | None
    source_version: str | None
    state: str="VERIFIED"


@dataclass(frozen=True)
class Candidate:
    sku: str
    variant: str | None
    product_uuid: str | None
    source_role: str
    role: str
    category: str | None
    actual_type: str | None
    facts: tuple[Fact,...]
    source_query_id: str|None = None

    @property
    def fingerprint(self):
        return digest(asdict(self))

    def values(self,name):
        return [f.value for f in self.facts if f.field==name and f.state=="VERIFIED" and f.sku==self.sku and f.variant==self.variant and f.source_kind in VERIFIED_SOURCES and f.source_ref and f.source_version and f.checked_at]

    def value(self,name):
        values=self.values(name)
        return values[0] if values and all(digest(v)==digest(values[0]) for v in values) else None


def core_constraints(task,slot):
    core=[Constraint("identity","variant_identity","eq",True,kind="EVIDENCE"),
          Constraint("policy_filter","policy_filter","eq",True,kind="POLICY"),
          Constraint("line","product_line","compatible",task.target_line),
          Constraint("actual_category","category","eq","top" if slot.category=="outerwear" and slot.compatible_types==("shirt",) else slot.category,kind="POLICY"),
          Constraint("plan_type","item_type","in",slot.compatible_types,kind="POLICY"),
          Constraint("unit_contents","unit_contents","eq","single"),Constraint("stock","stock","eq",True),
          Constraint("size","size_eligibility","eq",True),Constraint("price","price","exists",None),
          Constraint("currency","currency","eq",task.currency)]
    for c in task.constraints:
        if c.scope=="OUTFIT" or c.role and c.role!=slot.category:continue
        if c.field in {"material_include","material_exclude","fit_cut","length"} and slot.category in {"shoes","accessory"} and not c.role:
            # Global wool ban may apply to shoes/accessories too if made of textile;
            # absent evidence is UNKNOWN, rather than automatic NA. Cut/length are garment-scoped.
            if c.field in {"fit_cut","length"}:continue
        core.append(c)
    if not any(c.field in {"material_include","material_exclude"} for c in core):
        core.append(Constraint("material_na","material_include","exists",None,required=False,applicability="NA"))
    return core


def assess_candidate(task,plan,slot,candidate,*,stage="pre_ml",outfit_id=None,allow_unknown_unit_contents=False,allow_unknown_gender_after_filter=False):
    expected=[];results=[];evidence=[];conflicts=[];required_conflict=False
    constraints = core_constraints(task,slot)
    gender_waiver = (allow_unknown_gender_after_filter and candidate.value("gender_filter_verified") is True
                     and candidate.value("policy_filter") is True)
    if gender_waiver:
        constraints.append(Constraint("gender_filter_verified","gender_filter_verified","eq",True,kind="POLICY"))
    for c in constraints:
        key=gate_key(task,plan,stage,c.id,"variant",candidate.variant or candidate.sku,slot.role_id,candidate.sku,candidate.variant,outfit_id)
        allow_na=(c.field=="size_eligibility" and candidate.value("size_applicability")=="size_less") or c.applicability=="NA"
        allow_unknown = ((allow_unknown_unit_contents and c.id=="unit_contents" and c.field=="unit_contents")
                         or (gender_waiver and c.id=="line" and c.field=="product_line"))
        expected.append(ExpectedGate(key,c,allow_na,allow_unknown))
        if allow_na:
            ids=[]
            if c.applicability!="NA":
                for f in candidate.facts:
                    if f.field=="size_applicability" and f.value=="size_less" and f.sku==candidate.sku and f.variant==candidate.variant and f.state=="VERIFIED" and f.source_kind in VERIFIED_SOURCES and f.source_ref and f.source_version and f.checked_at:
                        eid=digest([asdict(key),asdict(f)]);ids.append(eid)
                        evidence.append(Evidence(eid,key,f.value,f.source_kind,f.source_ref,f.source_version,f.checked_at))
            results.append(GateResult(key,c.kind,c.required,"NA",tuple(ids),na_reason="no_material_requirement" if c.applicability=="NA" else "verified_size_less_item"));continue
        facts=[f for f in candidate.facts if f.field==c.field and f.sku==candidate.sku and f.variant==candidate.variant and f.state=="VERIFIED" and f.source_kind in VERIFIED_SOURCES and f.checked_at and f.source_version and f.source_ref]
        val=candidate.value(c.field)
        if c.field=="variant_identity" and candidate.variant is None:val=None
        if len(facts)>1 and val is None:
            conflicts.append("CONFLICT:"+c.id)
            required_conflict=required_conflict or c.required
        status=compare(c,val)
        ids=[]
        for f in facts:
            eid=digest([asdict(key),asdict(f)]);ids.append(eid)
            evidence.append(Evidence(eid,key,f.value,f.source_kind,f.source_ref,f.source_version,f.checked_at))
        results.append(GateResult(key,c.kind,c.required,status,tuple(ids),"ATTR_UNKNOWN" if status=="UNKNOWN" else None))
    assessment=verify_gate_set(expected,results,deferred=("budget","complete_roles") if stage=="pre_ml" else (),evidence=evidence)
    if conflicts:
        assessment.integrity_issues.extend(conflicts)
        if required_conflict and assessment.state!="REJECTED":assessment.state="UNVERIFIED"
    return assessment


def budget_requirement(task, quantity):
    return {"state":task.budget_state,"limit_minor":task.budget_minor,"currency":task.currency,"quantity":quantity}


def budget_evidence(items: list[Candidate]):
    return {"prices_minor":[minor(c.value("price")) for c in items],
            "currencies":[c.value("currency") for c in items],
            "fees_minor":[minor(c.value("fee")) for c in items]}


def evaluate_budget_evidence(requirement, evidence) -> tuple[str,str,int|None]:
    if not isinstance(requirement,dict) or not isinstance(evidence,dict):
        return "UNKNOWN","BUDGET_UNKNOWN",None
    prices=evidence.get("prices_minor");currencies=evidence.get("currencies");fees=evidence.get("fees_minor")
    quantity=requirement.get("quantity")
    if not isinstance(quantity,int) or quantity<=0 or any(not isinstance(v,list) or len(v)!=quantity for v in (prices,currencies,fees)):
        return "UNKNOWN","BUDGET_EVIDENCE_INCOMPLETE",None
    if any(c is not None and c!=requirement.get("currency") for c in currencies):return "FAIL","CURRENCY_POLICY",None
    if any(type(p) is not int or p<0 for p in prices) or any(c is None for c in currencies):return "UNKNOWN","PRICE_OR_CURRENCY_UNKNOWN",None
    if requirement.get("state")=="CONFIRMED_NO_CEILING":return "PASS","NO_CEILING_CONFIRMED",None
    limit=requirement.get("limit_minor")
    if requirement.get("state")!="KNOWN_LIMIT" or type(limit) is not int or limit<=0:return "UNKNOWN","BUDGET_UNKNOWN",None
    # A verified subtotal above the limit is a hard violation even with unknown fees.
    subtotal=sum(prices)
    if subtotal>limit:return "FAIL","BUDGET_EXCEEDED",subtotal
    if any(type(f) is not int or f<0 for f in fees):return "UNKNOWN","MANDATORY_FEES_UNKNOWN",None
    total=subtotal+sum(fees)
    return ("PASS" if total<=limit else "FAIL","VERIFIED_ALL_IN" if total<=limit else "BUDGET_EXCEEDED",total)


def budget_gate(task, items: list[Candidate]) -> tuple[str,str,int|None]:
    return evaluate_budget_evidence(budget_requirement(task,len(items)),budget_evidence(items))


def outfit_attribute_status(constraint, values):
    statuses=[compare(constraint,value) for value in values]
    return "PASS" if "PASS" in statuses else "UNKNOWN" if not statuses or "UNKNOWN" in statuses else "FAIL"


@dataclass
class FinalCheck:
    state: str
    reason_code: str
    gates: list[dict]=field(default_factory=list)
    total_minor: int|None=None
    soft_relevance: int=0


def check_final(task,plan,submitted: dict[str,Candidate], response_generation_id, items, current: dict[str,Candidate]|None=None, outfit_id="1", *, allow_unknown_unit_contents=False, allow_unknown_gender_after_filter=False, legacy_budget=False):
    constraints=[Constraint("plan_conformance","plan_conformance","eq",True,scope="OUTFIT",kind="POLICY"),
                 Constraint("complete_roles","complete_roles","eq",True,scope="OUTFIT"),
                 *(c for c in task.constraints if c.scope=="OUTFIT")]
    if not legacy_budget:
        requirement=budget_requirement(task,len(plan.slots))
        constraints.insert(2,Constraint("budget","budget","lte",requirement,scope="OUTFIT"))
    expected_gates=[ExpectedGate(gate_key(task,plan,"final",c.id,"outfit",outfit_id,outfit=outfit_id),c) for c in constraints]
    results=[];evidence=[]
    def record(constraint_id,status,reason,value,ref):
        spec=next(g for g in expected_gates if g.constraint.id==constraint_id)
        ids=()
        if status in {"PASS","FAIL"}:
            eid=digest([asdict(spec.key),value,ref]);ids=(eid,)
            evidence.append(Evidence(eid,spec.key,value,"system_verified",ref,GUARD_VERSION,datetime.now(timezone.utc).isoformat()))
        results.append(GateResult(spec.key,spec.constraint.kind,spec.constraint.required,status,ids,reason))
    def invalid(reason,*,stale=False,missing_role=False):
        record("complete_roles" if missing_role else "plan_conformance","UNKNOWN" if stale else "FAIL",reason,False,plan.plan_id)
        assessment=verify_gate_set(expected_gates,results,evidence=evidence)
        return FinalCheck("UNVERIFIED" if stale else "INVALID",reason,[assessment.record()])
    if str(response_generation_id)!=task.generation_id:return invalid("PLAN_CONFORMANCE_FAIL")
    ids=[str(i.product_id) if hasattr(i,"product_id") else str(i["product_id"]) for i in items]
    if len(ids)!=len(set(ids)) or any(i not in submitted for i in ids):return invalid("PLAN_CONFORMANCE_FAIL")
    selected=[submitted[i] for i in ids]
    roles=[c.role for c in selected]
    expected={s.role_id for s in plan.slots}
    required_roles={c.role for c in task.constraints if c.required and c.field=="item_type" and c.op=="eq" and c.role}
    if not required_roles.issubset(roles):return invalid("ROLE_MISSING",missing_role=True)
    if set(roles)!=expected or len(roles)!=len(expected):return invalid("ROLE_MISSING" if set(roles)<expected else "PLAN_CONFORMANCE_FAIL",missing_role=True)
    if len({c.sku for c in selected})!=len(selected) or len({c.variant for c in selected})!=len(selected) or any(c.variant is None for c in selected):return invalid("PLAN_CONFORMANCE_FAIL")
    if current is not None and any(i not in current or submitted[i].fingerprint!=current[i].fingerprint for i in ids):return invalid("STALE_VARIANT_OR_PRICE",stale=True)
    for item,c in zip(items,selected):
        category=item.category if hasattr(item,"category") else item["category"]
        if category!=c.role:return invalid("PLAN_CONFORMANCE_FAIL")
    snapshot_ref=digest([plan.plan_id,[c.fingerprint for c in selected]])
    record("plan_conformance","PASS",None,True,snapshot_ref)
    record("complete_roles","PASS",None,True,snapshot_ref)
    checks=[assess_candidate(task,plan,next(s for s in plan.slots if s.role_id==c.role),c,stage="final",outfit_id=outfit_id,allow_unknown_unit_contents=allow_unknown_unit_contents,allow_unknown_gender_after_filter=allow_unknown_gender_after_filter) for c in selected]
    gates=[a.record() for a in checks]
    outcome_constraints=[]
    for c in task.constraints:
        if c.scope!="OUTFIT":continue
        eligible=[x for x in selected if x.category in {"top","bottom","dress","outerwear"}] if c.field in {"color","fit_cut","pattern"} else selected
        values=[x.value(c.field) for x in eligible]
        status=outfit_attribute_status(c,values)
        if c.required:outcome_constraints.append(status)
        record(c.id,status,"ATTR_UNKNOWN" if status=="UNKNOWN" else None,{"values":values},snapshot_ref)
    budget_status=None
    if legacy_budget:
        prices=[minor(c.value("price")) for c in selected]
        total=sum(prices) if all(p is not None for p in prices) and all(c.value("currency")==task.currency for c in selected) else None
    else:
        budget_values=budget_evidence(selected)
        budget_status,reason,total=evaluate_budget_evidence(requirement,budget_values)
        record("budget",budget_status,reason,budget_values,snapshot_ref)
    configuration=verify_gate_set(expected_gates,results,evidence=evidence)
    gates.append(configuration.record())
    if budget_status=="FAIL" or any(a.state=="REJECTED" for a in checks) or "FAIL" in outcome_constraints:return FinalCheck("REJECTED","FINAL_CONSTRAINT_FAIL",gates,total)
    if configuration.state!="ELIGIBLE" or any(a.state!="ELIGIBLE" for a in checks):return FinalCheck("UNVERIFIED","ATTR_UNKNOWN",gates,total)
    # Soft preference evidence affects ordering only among fully valid outfits.
    soft_relevance=sum({"PASS":1,"FAIL":-1}.get(g.status,0) for a in (*checks,configuration) for g in a.gates if g.kind=="SOFT")
    return FinalCheck("READY","VERIFIED_CONFIGURATION",gates,total,soft_relevance)


@dataclass(frozen=True)
class Coverage:
    role: str
    complete: bool
    proof: str|None
    eligible: int
    rejected: int=0
    unknown: int=0
    attempted_pages: int=0
    reason: str|None=None


def exhaustion_proof(task,plan,coverage: list[Coverage],pools: dict[str,list[Candidate]],*,max_combinations=100000,allow_unknown_unit_contents=False,allow_unknown_gender_after_filter=False,legacy_budget=False):
    roles={s.role_id for s in plan.slots}
    if {r.role for r in coverage}!=roles or any(not r.complete or not r.proof or r.unknown for r in coverage):return None
    if any(not pools.get(r) for r in roles):return "EXHAUSTED_EMPTY_ROLE"
    if legacy_budget:return None
    combinations=1
    for r in roles:combinations*=len(pools[r])
    if combinations>max_combinations:return None
    for selected in product(*(pools[r] for r in sorted(roles))):
        # Independent verifier, not the ranker. Unknown viable configuration prevents proof.
        if len({c.sku for c in selected})!=len(selected):continue
        states=[assess_candidate(task,plan,next(s for s in plan.slots if s.role_id==c.role),c,allow_unknown_unit_contents=allow_unknown_unit_contents,allow_unknown_gender_after_filter=allow_unknown_gender_after_filter).state for c in selected]
        budget,_,_=budget_gate(task,list(selected))
        if "REJECTED" in states or budget=="FAIL":continue
        return None
    return "EXHAUSTIVE_CONFIGURATION_PROOF"


def request_outcome(*,precheck=None,final: list[FinalCheck]|None=None,reason=None,stage="final",action=None,proof=None,provider_code=None):
    if precheck:return precheck
    final=final or []
    if any(r.state=="READY" for r in final):return Outcome(RequestState.READY,"VERIFIED_CONFIGURATION",stage)
    if any(r.state=="UNVERIFIED" for r in final):return blocked("ATTR_UNKNOWN",stage,action=action,provider_code=provider_code,origin="catalog")
    if proof:return Outcome(RequestState.NO_MATCH,"PROVEN_EXHAUSTED",stage,(proof,))
    if reason is None:
        reason="FINAL_CONSTRAINT_FAIL" if final else "ASSEMBLER_COVERAGE_LIMIT"
    return blocked(reason,stage,action=action,provider_code=provider_code)
