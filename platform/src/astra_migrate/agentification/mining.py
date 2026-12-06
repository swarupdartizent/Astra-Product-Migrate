"""Process logs and workflow mining (E08.F2.S4).

Customers export workflow history, task or ticket logs and import them in the platform's process-log format, one
event per line (JSON Lines) or per row (CSV with a header):

    process      the workflow's name, required
    case         the case (claim, policy, ticket) the event belongs to, required
    activity     the step, required
    timestamp    ISO 8601, required
    lifecycle    start | complete (default complete)
    actor        who did it (a person's id or a system's name)
    actor_type   human | system
    outcome      the case's or step's result
    data         JSON object of the fields the step used (CSV: one `data.<field>` column per field)

Mining is pure and deterministic, so the same log always gives the same workflows.
"""

from __future__ import annotations

import csv
import io
import json
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

MAX_EVENTS = 1_000_000
TOP_VARIANTS = 10


class ProcessLogError(ValueError):
    pass


@dataclass
class ProcessEvent:
    process: str
    case: str
    activity: str
    ts: datetime
    lifecycle: str = "complete"
    actor: str | None = None
    actor_type: str | None = None
    outcome: str | None = None
    data: dict[str, Any] = field(default_factory=dict)


def _ts(v: Any, line: int) -> datetime:
    try:
        ts = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError as e:
        raise ProcessLogError(f"Line {line}: timestamp {v!r} is not ISO 8601.") from e
    return ts if ts.tzinfo is None else ts.astimezone(UTC).replace(tzinfo=None)


def _event(r: dict[str, Any], line: int) -> ProcessEvent:
    def text(k: str, required: bool = False, limit: int = 300) -> str | None:
        v = r.get(k)
        v = None if v is None else str(v).strip()
        if required and not v:
            raise ProcessLogError(f"Line {line}: '{k}' is required.")
        if v and len(v) > limit:
            raise ProcessLogError(f"Line {line}: '{k}' is longer than {limit} characters.")
        return v or None

    lifecycle = (text("lifecycle") or "complete").lower()
    if lifecycle not in ("start", "complete"):
        raise ProcessLogError(f"Line {line}: lifecycle must be start or complete, not {lifecycle!r}.")
    actor_type = text("actor_type")
    if actor_type is not None and actor_type.lower() not in ("human", "system"):
        raise ProcessLogError(f"Line {line}: actor_type must be human or system, not {actor_type!r}.")
    data = r.get("data") or {}
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as e:
            raise ProcessLogError(f"Line {line}: data is not a JSON object.") from e
    if not isinstance(data, dict):
        raise ProcessLogError(f"Line {line}: data must be an object of fields.")
    data = {**data, **{k[5:]: (v if v != "" else None) for k, v in r.items() if k.startswith("data.")}}
    if "timestamp" not in r or r["timestamp"] in (None, ""):
        raise ProcessLogError(f"Line {line}: 'timestamp' is required.")
    return ProcessEvent(str(text("process", True)), str(text("case", True)), str(text("activity", True)),
                        _ts(r["timestamp"], line), lifecycle, text("actor"),
                        actor_type.lower() if actor_type else None, text("outcome"), data)


def parse_file(data: bytes, filename: str) -> list[ProcessEvent]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise ProcessLogError("The file is not UTF-8 text.") from e
    rows: list[tuple[int, dict[str, Any]]] = []
    if filename.lower().endswith(".csv"):
        reader = csv.DictReader(io.StringIO(text))
        missing = {"process", "case", "activity", "timestamp"} - set(reader.fieldnames or [])
        if missing:
            raise ProcessLogError(f"The CSV header lacks: {', '.join(sorted(missing))}.")
        rows = [(i + 2, dict(r)) for i, r in enumerate(reader)]
    else:
        for i, raw in enumerate(text.splitlines(), start=1):
            if not raw.strip():
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError as e:
                raise ProcessLogError(f"Line {i}: not valid JSON.") from e
            if not isinstance(obj, dict):
                raise ProcessLogError(f"Line {i}: each line must be a JSON object.")
            rows.append((i, obj))
    if len(rows) > MAX_EVENTS:
        raise ProcessLogError(f"A file may hold at most {MAX_EVENTS:,} events; split larger logs.")
    return [_event(r, line) for line, r in rows]


# ------------------------------------------------------------------ mining

def _minutes(a: datetime, b: datetime) -> float:
    return max(0.0, (b - a).total_seconds() / 60)


def _stats(xs: list[float]) -> dict[str, float | None]:
    if not xs:
        return {"median": None, "p90": None}
    s = sorted(xs)
    return {"median": round(statistics.median(s), 2), "p90": round(s[min(len(s) - 1, int(0.9 * len(s)))], 2)}


@dataclass
class _Step:
    executions: int = 0
    cases: set[str] = field(default_factory=set)
    work: list[float] = field(default_factory=list)
    wait: list[float] = field(default_factory=list)
    human: int = 0
    system: int = 0
    actors: set[str] = field(default_factory=set)
    rework_cases: set[str] = field(default_factory=set)


def mine(events: list[ProcessEvent]) -> list[dict[str, Any]]:
    """One workflow per process: volumes, variants, steps with times, hand-offs, rework and data completeness."""
    by_process: dict[str, dict[str, list[ProcessEvent]]] = defaultdict(lambda: defaultdict(list))
    for e in events:
        by_process[e.process][e.case].append(e)
    return [_workflow(p, cases) for p, cases in sorted(by_process.items())]


def _workflow(process: str, cases: dict[str, list[ProcessEvent]]) -> dict[str, Any]:
    steps: dict[str, _Step] = defaultdict(_Step)
    variants: Counter[tuple[str, ...]] = Counter()
    variant_hours: dict[tuple[str, ...], list[float]] = defaultdict(list)
    edges: Counter[tuple[str, str]] = Counter()
    outcomes: Counter[str] = Counter()
    durations: list[float] = []
    case_work: list[float] = []
    rework_cases = 0
    has_start = False
    fields: set[str] = set()
    filled = slots = 0
    first: datetime | None = None
    last: datetime | None = None
    for case, evs in cases.items():
        evs.sort(key=lambda x: (x.ts, 0 if x.lifecycle == "start" else 1))
        first = min(first, evs[0].ts) if first else evs[0].ts
        last = max(last, evs[-1].ts) if last else evs[-1].ts
        open_: dict[str, datetime] = {}
        seq: list[str] = []
        prev_done: datetime | None = None
        work_total = 0.0
        measured = False
        outcome = None
        for e in evs:
            st = steps[e.activity]
            if e.data:
                fields |= set(e.data)
            if e.lifecycle == "start":
                has_start = True
                open_[e.activity] = e.ts
                if prev_done is not None:
                    st.wait.append(_minutes(prev_done, e.ts))
                continue
            st.executions += 1
            if case in st.cases:
                st.rework_cases.add(case)
            st.cases.add(case)
            if e.actor:
                st.actors.add(e.actor)
            if e.actor_type == "human":
                st.human += 1
            elif e.actor_type == "system":
                st.system += 1
            started = open_.pop(e.activity, None)
            if started is not None:
                w = _minutes(started, e.ts)
                st.work.append(w)
                if e.actor_type != "system":
                    work_total += w
                measured = True
            elif prev_done is not None:
                st.wait.append(_minutes(prev_done, e.ts))
            if seq:
                edges[(seq[-1], e.activity)] += 1
            seq.append(e.activity)
            prev_done = e.ts
            outcome = e.outcome or outcome
        if len(set(seq)) < len(seq):
            rework_cases += 1
        if seq:
            variants[tuple(seq)] += 1
            hours = (evs[-1].ts - evs[0].ts).total_seconds() / 3600
            durations.append(hours)
            variant_hours[tuple(seq)].append(hours)
        if measured:
            case_work.append(work_total)
        if outcome:
            outcomes[outcome] += 1
    for evs in cases.values():
        for e in evs:
            if e.lifecycle == "complete":
                for f in fields:
                    slots += 1
                    filled += 1 if e.data.get(f) not in (None, "") else 0
    n = len(cases)
    days =max(1, (last - first).days + 1) if first and last else 0
    top = variants.most_common(TOP_VARIANTS)
    top3 = sum(c for _, c in variants.most_common(3))
    human = sum(s.human for s in steps.values())
    system = sum(s.system for s in steps.values())
    return {
        "process": process, "cases": n, "events": sum(len(v) for v in cases.values()),
        "first_at": first.isoformat() if first else None, "last_at": last.isoformat() if last else None,
        "days": days, "cases_per_month": round(n / days * 30, 1) if days else 0.0,
        "case_hours": _stats(durations),
        "work_measured": has_start,
        "human_work_minutes_per_case": _stats(case_work) if case_work else {"median": None, "p90": None},
        "variants": [{"steps": list(v), "cases": c, "share": round(c / n, 4),
                      "case_hours": _stats(variant_hours[v])} for v, c in top],
        "variant_count": len(variants), "top3_share": round(top3 / n, 4) if n else 0.0,
        "steps": [{"activity": a, "executions": s.executions, "cases": len(s.cases),
                   "work_minutes": _stats(s.work), "wait_minutes": _stats(s.wait),
                   "human_share": round(s.human / (s.human + s.system), 4) if s.human + s.system else None,
                   "actors": len(s.actors), "rework_cases": len(s.rework_cases)}
                  for a, s in sorted(steps.items(), key=lambda kv: -kv[1].executions)],
        "handoffs": [{"from": a, "to": b, "cases": c} for (a, b), c in edges.most_common()],
        "rework_rate": round(rework_cases / n, 4) if n else 0.0,
        "outcomes": dict(outcomes.most_common()),
        "human_share": round(human / (human + system), 4) if human + system else None,
        "data_fields": sorted(fields),
        "data_completeness": round(filled / slots, 4) if slots else None,
    }
