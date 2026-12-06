"""Digital Worker designs (E20.F1.S2): an outcome contract, hard guardrails, an autonomy level and an AI risk
record. A draft may lack parts; a design cannot be approved until all four are present and valid."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

PARTS = ("outcome_contract", "guardrails", "autonomy", "risk_record")
PART_TITLES = {"outcome_contract": "Outcome contract", "guardrails": "Hard guardrails", "autonomy": "Autonomy level",
               "risk_record": "AI risk record"}
LEVELS = {0: "Suggests only; a person acts",
          1: "Acts after a person approves each case",
          2: "Acts; a person approves exceptions",
          3: "Acts; a person checks a sample",
          4: "Acts alone within its guardrails"}
HIGH_RISK_MAX_LEVEL = 2
SLUG = r"^[a-z][a-z0-9-]{1,39}$"


class _Strict(BaseModel):
    model_config = {"extra": "forbid"}


class Measure(_Strict):
    name: str = Field(pattern=SLUG)
    title: str = Field(min_length=3, max_length=200)
    unit: str = Field(min_length=1, max_length=40)
    target: float
    direction: Literal["higher_is_better", "lower_is_better"]
    tolerance: float = Field(ge=0, description="How far the measure may move past the target before it is drift")


class OutcomeContract(_Strict):
    outcome: str = Field(min_length=10, max_length=2000)
    measures: list[Measure] = Field(min_length=1, max_length=20)
    out_of_scope: list[str] = Field(default_factory=list, max_length=50)
    max_override_rate: float = Field(default=0.10, ge=0, le=1, description="Share of decisions people may reverse")
    max_error_rate: float = Field(default=0.05, ge=0, le=1)

    @model_validator(mode="after")
    def _unique(self) -> OutcomeContract:
        names = [m.name for m in self.measures]
        if len(set(names)) != len(names):
            raise ValueError("measure names must be unique")
        return self


class Guardrail(_Strict):
    id: str = Field(pattern=SLUG)
    kind: Literal["limit", "forbidden_action", "escalate_when", "data_scope"]
    rule: str = Field(min_length=10, max_length=1000)
    action: str | None = Field(default=None, max_length=100, description="forbidden_action: the action never taken")
    field: str | None = Field(default=None, max_length=100, description="limit: the value that is limited")
    max: float | None = None
    allowed_fields: list[str] | None = Field(default=None, description="data_scope: the only fields it may use")

    @model_validator(mode="after")
    def _shape(self) -> Guardrail:
        if self.kind == "forbidden_action" and not self.action:
            raise ValueError(f"guardrail {self.id}: a forbidden action names the action")
        if self.kind == "limit" and (not self.field or self.max is None):
            raise ValueError(f"guardrail {self.id}: a limit names the field and its maximum")
        if self.kind == "data_scope" and not self.allowed_fields:
            raise ValueError(f"guardrail {self.id}: a data scope lists the allowed fields")
        return self


class Autonomy(_Strict):
    level: int = Field(ge=0, le=4)
    fallback_level: int = Field(ge=0, le=4)
    human_oversight: str = Field(min_length=10, max_length=2000)

    @model_validator(mode="after")
    def _fallback(self) -> Autonomy:
        if self.fallback_level > self.level or (self.level > 0 and self.fallback_level == self.level):
            raise ValueError("the fallback level must be below the autonomy level")
        return self


class Harm(_Strict):
    harm: str = Field(min_length=5, max_length=500)
    likelihood: Literal["low", "medium", "high"]
    impact: Literal["low", "medium", "high"]
    mitigation: str = Field(min_length=5, max_length=1000)


class RiskRecord(_Strict):
    intended_use: str = Field(min_length=10, max_length=2000)
    risk_class: Literal["minimal", "limited", "high"]
    affected_parties: list[str] = Field(min_length=1, max_length=20)
    harms: list[Harm] = Field(min_length=1, max_length=50)
    human_oversight: str = Field(min_length=10, max_length=2000)
    data_used: list[str] = Field(min_length=1, max_length=100)


MODELS: dict[str, Any] = {"outcome_contract": OutcomeContract, "risk_record": RiskRecord, "autonomy": Autonomy}


def _errors(e: ValidationError) -> list[str]:
    return [f"{'.'.join(str(x) for x in err['loc']) or 'value'}: {err['msg']}" for err in e.errors()]


def check(parts: dict[str, Any]) -> dict[str, list[str]]:
    """Problems per part; a part with no problems is complete. Missing parts say so."""
    out: dict[str, list[str]] = {}
    for p in PARTS:
        v = parts.get(p)
        if v in (None, [], {}):
            out[p] = ["Missing."]
            continue
        try:
            if p == "guardrails":
                gs = [Guardrail.model_validate(g) for g in (v or [])]
                ids = [g.id for g in gs]
                out[p] = ["Guardrail ids must be unique."] if len(set(ids)) != len(ids) else []
            else:
                MODELS[p].model_validate(v)
                out[p] = []
        except ValidationError as e:
            out[p] = _errors(e)
        except TypeError:
            out[p] = ["Must be a list of guardrails."]
    au, rr = parts.get("autonomy") or {}, parts.get("risk_record") or {}
    if not out["autonomy"] and not out["risk_record"] and rr.get("risk_class") == "high" \
            and int(au.get("level", 0)) > HIGH_RISK_MAX_LEVEL:
        out["autonomy"].append(f"A high-risk worker may not exceed level {HIGH_RISK_MAX_LEVEL}.")
    return out


def complete(parts: dict[str, Any]) -> bool:
    return not any(check(parts).values())


def digest(parts: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps({p: parts.get(p) for p in PARTS}, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()
