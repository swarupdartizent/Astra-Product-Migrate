"""Digital Workers in production (E20.F2.S3): what the worker reports, measured against its outcome contract.

Workers report each decision to the telemetry endpoint. Over the most recent window the platform measures each
contract measure against its target and tolerance, and the override, error and escalation rates. Findings become
alerts to the worker's named owner. A breach of a hard guardrail is never averaged: one report is enough, and the
worker is rolled back to its fallback level at once.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

WINDOW = 200          # most recent reports measured
MIN_REPORTS = 20      # fewer reports than this are too few to call drift
POLL_SECONDS = 60     # how often a worker must read its control endpoint
MAX_BATCH = 1000


class Report(BaseModel):
    model_config = {"extra": "forbid"}
    occurred_at: datetime
    case_ref: str | None = Field(default=None, max_length=200)
    decision: str | None = Field(default=None, max_length=200)
    escalated: bool = False
    overridden: bool = Field(default=False, description="A person reversed the worker's decision")
    error: bool = False
    guardrail: str | None = Field(default=None, max_length=40, description="A guardrail the worker breached")
    measures: dict[str, float] = Field(default_factory=dict)


def measure(contract: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Window figures and findings. `rows` are the most recent reports, newest first."""
    rows = rows[:WINDOW]
    n = len(rows)
    out: dict[str, Any] = {"reports": n, "enough": n >= MIN_REPORTS, "min_reports": MIN_REPORTS,
                           "measures": [], "findings": []}
    if not n:
        out.update(override_rate=None, error_rate=None, escalation_rate=None)
        return out
    rate = {k: round(sum(1 for r in rows if r[k]) / n, 4) for k in ("overridden", "error", "escalated")}
    out.update(override_rate=rate["overridden"], error_rate=rate["error"], escalation_rate=rate["escalated"],
               max_override_rate=contract.get("max_override_rate", 0.10),
               max_error_rate=contract.get("max_error_rate", 0.05))
    for m in contract.get("measures") or []:
        vals = [float(r["measures"][m["name"]]) for r in rows if m["name"] in (r.get("measures") or {})]
        mean = round(sum(vals) / len(vals), 4) if vals else None
        lower = m["direction"] == "lower_is_better"
        drift = mean is not None and len(vals) >= MIN_REPORTS and (
            mean > m["target"] + m["tolerance"] if lower else mean < m["target"] - m["tolerance"])
        out["measures"].append({**m, "mean": mean, "reports": len(vals), "drift": drift})
        if drift:
            out["findings"].append({"kind": "drift", "key": m["name"],
                                    "message": f"{m['title']} is {mean:g} {m['unit']} over the last {len(vals)} "
                                               f"reports; the target is {m['target']:g} with a tolerance of "
                                               f"{m['tolerance']:g}.",
                                    "detail": {"mean": mean, "target": m["target"], "tolerance": m["tolerance"],
                                               "reports": len(vals)}})
    if out["enough"]:
        for kind, key, limit, title in (("override_rate", "overridden", out["max_override_rate"], "reversed by people"),
                                        ("error_rate", "error", out["max_error_rate"], "in error")):
            if rate[key] > limit:
                out["findings"].append({"kind": kind, "key": kind,
                                        "message": f"{rate[key]:.0%} of the last {n} decisions were {title}; the "
                                                   f"limit is {limit:.0%}.",
                                        "detail": {"rate": rate[key], "limit": limit, "reports": n}})
    return out
