"""Agentification candidates (E20.F1.S1): mined workflows ranked by volume, effort, rule clarity, data, risk and
value. Each factor is scored 1 to 5 from fixed thresholds, and each score carries the evidence it came from. A
factor without evidence is not scored and does not count towards the total."""

from __future__ import annotations

from typing import Any

FACTORS = ("volume", "effort", "rule_clarity", "data", "risk", "value")
TITLES = {"volume": "Volume", "effort": "Effort", "rule_clarity": "Rule clarity", "data": "Data", "risk": "Risk",
          "value": "Value"}
MIN_SCORED = 4

# (lower bound, score), highest first; a value at or above the bound gets the score.
VOLUME = ((2000, 5), (500, 4), (100, 3), (20, 2), (0.001, 1))          # cases per month
HOURS = ((400, 5), (100, 4), (25, 3), (5, 2), (0.001, 1))              # human hours per month
CLARITY = ((0.9, 5), (0.75, 4), (0.6, 3), (0.4, 2), (0.0, 1))          # share of cases in the top 3 variants
DATA = ((0.98, 5), (0.9, 4), (0.75, 3), (0.5, 2), (0.0, 1))            # data field completeness
RISK = ((0.02, 5), (0.05, 4), (0.10, 3), (0.20, 2))                    # rework rate at or below the bound


def _band(v: float, table: tuple[tuple[float, int], ...]) -> int:
    return next((s for bound, s in table if v >= bound), 0)


def thresholds() -> dict[str, Any]:
    return {"volume": VOLUME, "effort": HOURS, "rule_clarity": CLARITY, "data": DATA, "risk": RISK,
            "value": HOURS, "min_scored": MIN_SCORED}


def score(w: dict[str, Any]) -> dict[str, Any]:
    f: dict[str, dict[str, Any]] = {}
    cpm = float(w["cases_per_month"])
    f["volume"] = {"score": _band(cpm, VOLUME) or None, "value": cpm, "unit": "cases a month",
                   "evidence": f"{w['cases']} cases over {w['days']} days ({cpm:g} a month)."}
    minutes = w["human_work_minutes_per_case"]["median"]
    hours = round(cpm * minutes / 60, 1) if minutes is not None else None
    f["effort"] = ({"score": _band(hours, HOURS) or 1, "value": hours, "unit": "person-hours a month",
                    "evidence": f"Median {minutes:g} minutes of human work per case × {cpm:g} cases a month."}
                   if hours is not None else
                   {"score": None, "value": None, "unit": "person-hours a month",
                    "evidence": "Not scored: the log has no start events, so work time is not measured."})
    share = float(w["top3_share"])
    f["rule_clarity"] = {"score": _band(share, CLARITY), "value": share, "unit": "share of cases",
                         "evidence": f"The 3 most common paths cover {share:.0%} of cases "
                                     f"({w['variant_count']} paths in all)."}
    comp = w.get("data_completeness")
    f["data"] = ({"score": _band(comp, DATA), "value": comp, "unit": "share of fields filled",
                  "evidence": f"{comp:.0%} of the {len(w['data_fields'])} data fields the steps use are filled."}
                 if comp is not None else
                 {"score": None, "value": None, "unit": "share of fields filled",
                  "evidence": "Not scored: the log carries no data fields."})
    rr = float(w["rework_rate"])
    f["risk"] = {"score": next((s for bound, s in RISK if rr <= bound), 1), "value": rr, "unit": "rework rate",
                 "evidence": f"{rr:.0%} of cases repeat a step. A higher score means lower risk; the design's AI "
                             "risk record sets the risk class."}
    value = round(hours * share, 1) if hours is not None else None
    f["value"] = ({"score": _band(value, HOURS) or 1, "value": value, "unit": "person-hours a month",
                   "evidence": f"{hours:g} person-hours a month × {share:.0%} of cases on the 3 most common paths."}
                  if value is not None else
                  {"score": None, "value": None, "unit": "person-hours a month",
                   "evidence": "Not scored: effort is not measured."})
    scored = [x["score"] for x in f.values() if x["score"] is not None]
    total = round(sum(scored) / len(scored) * 20) if scored else 0
    return {"process": w["process"], "total": total, "scored": len(scored), "partial": len(scored) < MIN_SCORED,
            "factors": [{"factor": k, "title": TITLES[k], **f[k]} for k in FACTORS],
            "cases": w["cases"], "cases_per_month": cpm}


def rank(workflows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Partial evidence ranks after full evidence: a mean over fewer factors is not comparable.
    out = sorted((score(w) for w in workflows),
                 key=lambda c: (c["partial"], -c["total"], -c["cases_per_month"], c["process"]))
    for i, c in enumerate(out, start=1):
        c["rank"] = i
    return out
