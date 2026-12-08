"""Exports to Jira, Azure DevOps and Microsoft Project, and actual effort flowing back (E11.F5.S2, E11.F5.S3).

The Jira and Azure DevOps exports are the tools' own CSV import formats. Every row carries the platform's stable
task key, so a re-export updates the same work items and an export of logged time from either tool maps back to the
tasks.

The Microsoft Project export is Project's XML interchange format (MSPDI). Each wave is a summary task, its tasks sit
under it with their dependencies as finish-to-start links, and dates come from a deterministic forward pass on a
stated calendar (see ``msproject_xml``). Tasks whose scope item is in no wave carry no dates.
"""

from __future__ import annotations

import csv
import heapq
import io
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, time, timedelta
from typing import Any

ID_COLUMNS = ("Astra ID", "astra_id", "External ID", "Custom field (Astra ID)", "task_key")
HOURS_COLUMNS = (("Completed Work", 1.0), ("hours", 1.0), ("Hours", 1.0), ("Time Spent", 1 / 3600),
                 ("Σ Time Spent", 1 / 3600))
MAX_IMPORT_ROWS = 200_000


class ImportError_(ValueError):
    pass


def _deps(t: dict[str, Any]) -> str:
    return " ".join(t.get("depends_on") or [])


def jira_csv(tasks: dict[str, dict[str, Any]], project_key: str) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["Issue Type", "Summary", "Description", "Original Estimate", "Labels", "Labels", "Astra ID",
                "Astra Depends On", "Project Key"])
    for k in sorted(tasks):
        t = tasks[k]
        desc = (f"{t['activity']} for {t['element']} ({t['stream']}, {t['disposition']}). Owner role: {t['role']}. "
                f"Estimate {t.get('low')}-{t.get('high')} h (likely {t.get('likely')} h).")
        w.writerow(["Task", t["title"][:250], desc, int(round(float(t.get("likely") or 0) * 3600)),
                    f"astra-{t['stream']}", f"astra-{t['disposition']}", k, _deps(t), project_key])
    return buf.getvalue()


def ado_csv(tasks: dict[str, dict[str, Any]], area_path: str) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["Work Item Type", "Title", "Description", "Original Estimate", "Remaining Work", "Tags",
                "Area Path", "Astra ID", "Astra Depends On"])
    for k in sorted(tasks):
        t = tasks[k]
        likely = float(t.get("likely") or 0)
        w.writerow(["Task", t["title"][:255], f"{t['activity']} for {t['element']}. Owner role: {t['role']}. "
                    f"Range {t.get('low')}-{t.get('high')} h.", likely, likely,
                    f"astra; {t['stream']}; {t['disposition']}; {t['role']}", area_path, k, _deps(t)])
    return buf.getvalue()


def parse_actuals(data: bytes) -> list[tuple[str, float]]:
    """Rows of (task key, hours) from a Jira or Azure DevOps CSV export (or a plain key,hours file)."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise ImportError_("The file is not UTF-8 text.") from e
    reader = csv.DictReader(io.StringIO(text))
    cols = reader.fieldnames or []
    idc = next((c for c in ID_COLUMNS if c in cols), None)
    hc = next(((c, f) for c, f in HOURS_COLUMNS if c in cols), None)
    if idc is None or hc is None:
        raise ImportError_(f"The file needs a task id column ({', '.join(ID_COLUMNS)}) and an effort column "
                           f"({', '.join(c for c, _ in HOURS_COLUMNS)}). Found: {', '.join(cols)[:300]}")
    out: dict[str, float] = {}
    for n, row in enumerate(reader):
        if n >= MAX_IMPORT_ROWS:
            raise ImportError_(f"Imports are limited to {MAX_IMPORT_ROWS} rows.")
        key = (row.get(idc) or "").strip()
        raw = (row.get(hc[0]) or "").strip()
        if not key or not raw:
            continue
        try:
            hours = float(raw) * hc[1]
        except ValueError as e:
            raise ImportError_(f"Row {n + 2}: '{raw}' is not a number.") from e
        if hours < 0:
            raise ImportError_(f"Row {n + 2}: effort cannot be negative.")
        out[key] = out.get(key, 0.0) + hours
    return sorted(out.items())


# ------------------------------------------------------------------ Microsoft Project (E11.F5.S3)

MSP_NS = "http://schemas.microsoft.com/project"
MINUTES_PER_DAY = 480
CALENDAR_NOTE = ("Dates were computed by Astra Migrate with a forward pass on this calendar: Monday to Friday, "
                 "08:00-12:00 and 13:00-17:00 (8 working hours a day), no public holidays. Each wave's tasks start "
                 "no earlier than the wave start and follow their finish-to-start dependencies; resource capacity "
                 "is not levelled. Tasks whose scope item is in no wave have no dates.")
UNASSIGNED = "Unassigned"
_BAD_XML_CHARS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff￾￿]")
_DAY_START = (time(8), time(13))  # morning and afternoon blocks of 240 minutes each
ET.register_namespace("", MSP_NS)


class ExportError(ValueError):
    pass


def _clean(text: Any) -> str:
    return _BAD_XML_CHARS.sub("", str(text))


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


class _Calendar:
    """Working time as minutes counted from 08:00 on ``epoch`` (a Monday): 480 minutes a day, Monday to Friday."""

    def __init__(self, epoch: date) -> None:
        self.epoch = epoch

    def day_index(self, d: date) -> int:
        """The working day ``d`` is, or the next one when ``d`` falls on a weekend."""
        weeks, rem = divmod((d - self.epoch).days, 7)
        return weeks * 5 + min(rem, 5)

    def day(self, n: int) -> date:
        weeks, rem = divmod(n, 5)
        return self.epoch + timedelta(days=weeks * 7 + rem)

    def _at(self, day: int, minute: int) -> datetime:
        block, rest = divmod(minute, 240)  # minute 240 is 13:00: work resumes after the break
        return datetime.combine(self.day(day), _DAY_START[block]) + timedelta(minutes=rest)

    def start(self, m: int) -> datetime:
        """The moment work starts at working minute ``m`` (the next working time)."""
        day, minute = divmod(m, MINUTES_PER_DAY)
        return self._at(day, minute)

    def finish(self, m: int) -> datetime:
        """The moment work ending at working minute ``m`` finishes (the end of the last working period)."""
        day, minute = divmod(m, MINUTES_PER_DAY)
        if minute == 0 and m > 0:
            return datetime.combine(self.day(day - 1), time(17))
        if minute == 240:
            return datetime.combine(self.day(day), time(12))
        return self._at(day, minute)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _duration(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    return f"PT{h}H{m}M0S"


def _parse_day(v: Any) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _topological(tasks: dict[str, dict[str, Any]]) -> list[str]:
    """Task keys with every predecessor first; ties by key, so the order is deterministic."""
    preds = {k: sorted({d for d in (t.get("depends_on") or []) if d in tasks and d != k}) for k, t in tasks.items()}
    succ: dict[str, list[str]] = {k: [] for k in tasks}
    for k, ps in preds.items():
        for p in ps:
            succ[p].append(k)
    waiting = {k: len(ps) for k, ps in preds.items()}
    ready = [k for k, n in waiting.items() if n == 0]
    heapq.heapify(ready)
    out: list[str] = []
    while ready:
        k = heapq.heappop(ready)
        out.append(k)
        for s in succ[k]:
            waiting[s] -= 1
            if waiting[s] == 0:
                heapq.heappush(ready, s)
    if len(out) != len(tasks):
        stuck = sorted(k for k, n in waiting.items() if n > 0)
        raise ExportError(f"Task dependencies form a cycle, so no schedule can be computed: {', '.join(stuck[:10])}")
    return out


def _sub(parent: ET.Element, tag: str, text: Any = None) -> ET.Element:
    el = ET.SubElement(parent, f"{{{MSP_NS}}}{tag}")
    if text is not None:
        el.text = _clean(text)
    return el


def _calendar(parent: ET.Element) -> None:
    cal = _sub(_sub(parent, "Calendars"), "Calendar")
    _sub(cal, "UID", 1)
    _sub(cal, "Name", "Standard")
    _sub(cal, "IsBaseCalendar", 1)
    days = _sub(cal, "WeekDays")
    for day_type in range(1, 8):  # 1 = Sunday ... 7 = Saturday
        wd = _sub(days, "WeekDay")
        _sub(wd, "DayType", day_type)
        working = day_type not in (1, 7)
        _sub(wd, "DayWorking", int(working))
        if working:
            times = _sub(wd, "WorkingTimes")
            for a, b in (("08:00:00", "12:00:00"), ("13:00:00", "17:00:00")):
                wt = _sub(times, "WorkingTime")
                _sub(wt, "FromTime", a)
                _sub(wt, "ToTime", b)


def msproject_xml(tasks: dict[str, dict[str, Any]], waves: list[tuple[str, dict[str, Any]]],
                  assignments: dict[str, str], name: str) -> str:
    """The plan as Microsoft Project XML (MSPDI).

    ``waves`` are (key, body) in plan order, ``assignments`` maps scope keys to wave keys. A task is scheduled in its
    scope's wave: it starts no earlier than the wave start (a "Start No Earlier Than" constraint) and no earlier than
    the finish of each scheduled predecessor, lasts its likely estimate in working hours, and carries the wave end
    as its deadline. Dates follow ``CALENDAR_NOTE``. Tasks whose scope is in no wave, or whose wave has no valid
    start date, are exported without dates or constraints and with a note saying so: no date is invented.
    """
    if not tasks:
        raise ExportError("There are no tasks to export.")
    order = _topological(tasks)
    wave_body = dict(waves)
    starts = {k: _parse_day(b.get("start")) for k, b in waves}
    ends = {k: _parse_day(b.get("end")) for k, b in waves}
    dated_starts = [d for d in starts.values() if d is not None]
    cal = _Calendar(_monday(min(dated_starts))) if dated_starts else None

    def wave_of(t: dict[str, Any]) -> str | None:
        w = assignments.get(str(t.get("scope")))
        return w if w in wave_body else None

    # forward pass: working-minute start and finish per scheduled task
    sched: dict[str, tuple[int, int]] = {}
    for k in order:
        t = tasks[k]
        w = wave_of(t)
        ws = starts.get(w) if w else None
        if cal is None or ws is None:
            continue
        es = cal.day_index(ws) * MINUTES_PER_DAY
        for p in t.get("depends_on") or []:
            if p in sched:
                es = max(es, sched[p][1])
        minutes = int(round(float(t["likely"]) * 60)) if t.get("likely") is not None else 0
        sched[k] = (es, es + minutes)

    root = ET.Element(f"{{{MSP_NS}}}Project")
    root.append(ET.Comment(f" {CALENDAR_NOTE} "))
    _sub(root, "SaveVersion", 14)
    _sub(root, "Name", f"{name[:200]}.xml")
    _sub(root, "Title", name[:200])
    _sub(root, "ScheduleFromStart", 1)
    if cal is not None:
        _sub(root, "StartDate", _iso(cal.start(cal.day_index(min(dated_starts)) * MINUTES_PER_DAY)))
        if sched:
            _sub(root, "FinishDate", _iso(cal.finish(max(f for _, f in sched.values()))))
    _sub(root, "CalendarUID", 1)
    _sub(root, "DefaultStartTime", "08:00:00")
    _sub(root, "DefaultFinishTime", "17:00:00")
    _sub(root, "MinutesPerDay", MINUTES_PER_DAY)
    _sub(root, "MinutesPerWeek", MINUTES_PER_DAY * 5)
    _sub(root, "DaysPerMonth", 20)
    _sub(root, "DurationFormat", 5)  # hours, as the estimates are
    _sub(root, "WorkFormat", 2)  # hours
    _sub(root, "HonorConstraints", 1)
    _calendar(root)

    groups: list[tuple[str | None, str]] = [(w, wave_body[w].get("name") or w) for w, _ in waves]
    groups.append((None, UNASSIGNED))
    members: dict[str | None, list[str]] = {g: [] for g, _ in groups}
    for k in order:
        members[wave_of(tasks[k])].append(k)

    roles = sorted({str(t["role"]) for t in tasks.values() if t.get("role")})
    role_uid = {r: n for n, r in enumerate(roles, start=1)}
    uid_of: dict[str, int] = {}
    nxt = 1
    for g, _ in groups:
        if members[g]:
            nxt += 1
            for k in members[g]:
                uid_of[k] = nxt
                nxt += 1

    xt = _sub(root, "Tasks")
    assigns: list[tuple[str, int]] = []
    uid, outline = 1, 0
    for g, label in groups:
        keys = members[g]
        if not keys:
            continue
        outline += 1
        st = _sub(xt, "Task")
        _sub(st, "UID", uid)
        _sub(st, "ID", uid)
        _sub(st, "Name", label)
        _sub(st, "OutlineNumber", outline)
        _sub(st, "OutlineLevel", 1)
        ws, we = (starts.get(g), ends.get(g)) if g else (None, None)
        if g is not None and cal is not None and ws is not None:
            _sub(st, "Start", _iso(cal.start(cal.day_index(ws) * MINUTES_PER_DAY)))
            if we is not None:
                _sub(st, "Finish", _iso(datetime.combine(we, time(17))))
        _sub(st, "Summary", 1)
        if g is None:
            _sub(st, "Notes", "These tasks belong to scope items that are in no wave (for example control tasks or "
                              "items the wave solver did not place), so they have no dates. Place them in a wave "
                              "in Astra Migrate and export again.")
        elif ws is None:
            _sub(st, "Notes", "This wave has no valid start date, so its tasks have no dates.")
        else:
            _sub(st, "Notes", f"Wave {g}: {wave_body[g].get('start')} to {wave_body[g].get('end')}, "
                              f"cutover {wave_body[g].get('cutover') or 'not set'}.")
        uid += 1
        for n, k in enumerate(keys, start=1):
            t = tasks[k]
            el = _sub(xt, "Task")
            _sub(el, "UID", uid_of[k])
            _sub(el, "ID", uid_of[k])
            _sub(el, "Name", str(t.get("title") or k)[:255])
            _sub(el, "Type", 0)  # fixed units: one role at 100 %, so work equals duration
            _sub(el, "OutlineNumber", f"{outline}.{n}")
            _sub(el, "OutlineLevel", 2)
            s = sched.get(k)
            est_min = int(round(float(t["likely"]) * 60)) if t.get("likely") is not None else None
            if s is not None and cal is not None:
                _sub(el, "Start", _iso(cal.start(s[0])))
                if est_min is not None:  # an unestimated task gets no invented finish
                    _sub(el, "Finish", _iso(cal.finish(s[1]) if s[1] > s[0] else cal.start(s[0])))
            if est_min is not None:
                _sub(el, "Duration", _duration(est_min))
                _sub(el, "DurationFormat", 5)
                _sub(el, "Work", _duration(est_min))
            _sub(el, "EffortDriven", 0)
            _sub(el, "Estimated", int(est_min is None))
            _sub(el, "Milestone", 0)
            _sub(el, "Summary", 0)
            if s is not None and cal is not None and ws is not None:
                _sub(el, "ConstraintType", 4)  # Start No Earlier Than
                _sub(el, "ConstraintDate", _iso(cal.start(cal.day_index(ws) * MINUTES_PER_DAY)))
                if we is not None:
                    _sub(el, "Deadline", _iso(datetime.combine(we, time(17))))
            else:
                _sub(el, "ConstraintType", 0)  # As Soon As Possible
            note = [f"Astra ID: {k}", f"{t.get('activity')} for {t.get('element')} ({t.get('stream')}).",
                    f"Owner role: {t.get('role')}."]
            if est_min is None:
                note.append("No estimate in the plan: the duration is Microsoft Project's default estimate.")
            else:
                note.append(f"Estimate {t.get('low')}-{t.get('high')} h (likely {t.get('likely')} h).")
            if s is None:
                note.append("No dates: the task's scope item is in no wave with a start date.")
            _sub(el, "Notes", " ".join(note))
            for p in sorted(set(t.get("depends_on") or [])):
                if p not in uid_of or p == k:
                    continue
                link = _sub(el, "PredecessorLink")
                _sub(link, "PredecessorUID", uid_of[p])
                _sub(link, "Type", 1)  # finish-to-start
                _sub(link, "CrossProject", 0)
                _sub(link, "LinkLag", 0)
                _sub(link, "LagFormat", 7)
            if t.get("role") and est_min is not None:
                assigns.append((k, role_uid[str(t["role"])]))
            uid += 1

    xr = _sub(root, "Resources")
    for r, ruid in role_uid.items():
        res = _sub(xr, "Resource")
        _sub(res, "UID", ruid)
        _sub(res, "ID", ruid)
        _sub(res, "Name", r)
        _sub(res, "Type", 1)  # work
        _sub(res, "Group", "Role")
    xa = _sub(root, "Assignments")
    for n, (k, ruid) in enumerate(assigns, start=1):
        a = _sub(xa, "Assignment")
        _sub(a, "UID", n)
        _sub(a, "TaskUID", uid_of[k])
        _sub(a, "ResourceUID", ruid)
        s = sched.get(k)
        work = _duration(int(round(float(tasks[k]["likely"]) * 60)))
        if s is not None and cal is not None:
            _sub(a, "Finish", _iso(cal.finish(s[1]) if s[1] > s[0] else cal.start(s[0])))
            _sub(a, "Start", _iso(cal.start(s[0])))
        _sub(a, "Units", 1)
        _sub(a, "Work", work)

    body = ET.tostring(root, encoding="unicode", xml_declaration=False)
    return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + body + "\n"
