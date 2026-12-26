from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from enum import StrEnum
import hashlib
import json
from typing import Any

from app.services.marketplaces.providers import ProviderError


CONTRACT_VERSION = "office-v0.1.3"
CONTEXT_VERSION = "office-context-3"
MODEL_CONTEXT_VERSION = "office-context-4-model"
CLEAN_VERSION = "office-clean-3"
GUARD_VERSION = "office-guard-2"
TYPE_VERSION = "office-types-1"


def digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def minor(value: Any) -> int | None:
    try:
        number = Decimal(str(value)) * 100
        if not number.is_finite() or number < 0 or number != number.to_integral_value():
            return None
        return int(number)
    except (InvalidOperation, TypeError, ValueError):
        return None


class RequestState(StrEnum):
    READY = "READY"
    NEED_INFO = "NEED_INFO"
    SEARCH_CONTINUE = "SEARCH_CONTINUE"
    NO_MATCH = "NO_MATCH"


@dataclass(frozen=True)
class Outcome:
    request_state: str
    reason_code: str
    stage: str
    blocking_refs: tuple[str, ...] = ()
    can_continue: bool = False
    action_ref: str | None = None
    provider_code: str | None = None
    missing_fields: tuple[str, ...] = ()
    origin: str = "system"
    version: str = CONTRACT_VERSION


def blocked(reason: str, stage: str, *, refs=(), action=None, provider_code=None, missing=(), origin="system") -> Outcome:
    return Outcome(RequestState.SEARCH_CONTINUE if action else RequestState.NEED_INFO,
                   reason, stage, tuple(refs), bool(action), action, provider_code, tuple(missing), origin)


class OfficeBlocked(ProviderError):
    def __init__(self, outcome: Outcome):
        self.outcome = outcome
        super().__init__("office_" + outcome.reason_code.casefold())


@dataclass(frozen=True)
class Constraint:
    id: str
    field: str
    op: str
    value: Any
    scope: str = "ALL_APPLICABLE"
    role: str | None = None
    kind: str = "HARD"
    required: bool = True
    unit: str | None = None
    origin: dict = field(default_factory=dict)
    ambiguity: str = "NONE"
    applicability: str = "APPLICABLE"


@dataclass(frozen=True)
class EffectiveTask:
    generation_id: str
    input_ref: str
    context_version: str
    wearer: str
    wearer_gender: str | None
    wearer_profile_ref: str
    size_input_ref: str
    target_line: str | None
    line_source: str
    occasion: str | None
    style: str | None
    season: str | None
    budget_state: str
    budget_minor: int | None
    currency: str
    original_prompt_ref: str
    constraints: tuple[Constraint, ...]
    unresolved_constraints: tuple[str, ...]
    scope: str
    precheck: Outcome | None = None

    @property
    def task_id(self) -> str:
        return digest([self.generation_id, self.input_ref, self.context_version])

    def record(self) -> dict:
        return {**asdict(self), "task_id": self.task_id, "input_version": self.input_ref,
                "size_input_version": "frozen-size-service", "contract_version": CONTRACT_VERSION}


@dataclass(frozen=True)
class Slot:
    role_id: str
    category: str
    proposed_type: str
    compatible_types: tuple[str, ...]
    source_query: str
    required_constraints: tuple[str, ...]


@dataclass(frozen=True)
class PlanManifest:
    plan_id: str
    generation_id: str
    task_id: str
    context_version: str
    clean_version: str
    type_version: str
    scheme: str
    slots: tuple[Slot, ...]

    def record(self) -> dict:
        return asdict(self)
