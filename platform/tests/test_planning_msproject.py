"""Microsoft Project export (E11.F5.S3, unit): the XML parses back with its tasks, durations, dependencies and
dates, a dependency chain's dates follow the dependency, and tasks outside any wave carry no dates."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

import pytest

from astra_migrate.planning import exports

NS = {"p": exports.MSP_NS}


def _task(scope: str, n: int, likely: float | None, deps: list[str] | None = None, role: str = "data_sme",
          title: str | None = None) -> tuple[str, dict[str, Any]]:
    key = f"{scope}|map|{n}"
    return key, {"scope": scope, "element": scope.split(":", 1)[1], "stream": "data", "segment": None,
                 "title": title or f"Map {scope} part {n}", "activity": "Map", "role": role,
                 "disposition": "migrate", "low": likely and likely / 2, "likely": likely,
                 "high": likely and likely * 2, "depends_on": deps or []}


WAVES: list[tuple[str, dict[str, Any]]] = [
    ("W1", {"name": "Wave 1", "start": "2027-01-04", "end": "2027-01-29", "cutover": "2027-01-30", "capacity": {}}),
    ("W2", {"name": "Wave 2", "start": "2027-02-06", "end": "2027-02-26", "cutover": None, "capacity": {}})]


def _parse(xml: str) -> tuple[ET.Element, dict[str, ET.Element]]:
    root = ET.fromstring(xml.encode("utf-8"))  # noqa: S314 - our own output, not untrusted input
    by_name = {t.findtext("p:Name", namespaces=NS) or "": t for t in root.iterfind("p:Tasks/p:Task", NS)}
    return root, by_name


def _f(t: ET.Element, tag: str) -> str | None:
    return t.findtext(f"p:{tag}", namespaces=NS)


def _sample() -> dict[str, dict[str, Any]]:
    a1 = _task("table:a", 1, 6)  # Monday 08:00-15:00 (with the lunch break)
    a2 = _task("table:a", 2, 4, [a1[0]])  # follows a1: 15:00-17:00 and 08:00-10:00 next day
    b1 = _task("table:b", 1, 8, [a2[0]], role="test_engineer", title="Load <b> & check \"totals\"")
    c1 = _task("table:c", 1, 3)  # wave 2 starts on a Saturday: rolls to Monday
    ctl = _task("control:FX-1", 1, 2, [a1[0]])  # no wave
    unest = _task("table:c", 2, None, [c1[0]])
    return dict([a1, a2, b1, c1, ctl, unest])


def test_waves_are_summary_tasks_with_their_tasks_and_dates() -> None:
    tasks = _sample()
    xml = exports.msproject_xml(tasks, WAVES, {"table:a": "W1", "table:b": "W1", "table:c": "W2"}, "Plan & co")
    assert xml.startswith('<?xml version="1.0" encoding="UTF-8"')
    root, t = _parse(xml)
    assert root.tag == f"{{{exports.MSP_NS}}}Project"
    assert _f(root, "Title") == "Plan & co" and _f(root, "MinutesPerDay") == "480" and _f(root, "CalendarUID") == "1"
    assert _f(root, "StartDate") == "2027-01-04T08:00:00"
    assert "Monday to Friday" in xml and "no public holidays" in xml  # the calendar assumption is stated

    w1, w2, un = t["Wave 1"], t["Wave 2"], t[exports.UNASSIGNED]
    for s in (w1, w2, un):
        assert _f(s, "OutlineLevel") == "1" and _f(s, "Summary") == "1"
    assert _f(w1, "Start") == "2027-01-04T08:00:00" and _f(w1, "Finish") == "2027-01-29T17:00:00"
    assert _f(w2, "Start") == "2027-02-08T08:00:00"  # the Saturday start rolls to the next working day

    a1, a2 = t["Map table:a part 1"], t["Map table:a part 2"]
    b1 = t['Load <b> & check "totals"']  # escaped in the file, intact when read back
    assert _f(a1, "OutlineLevel") == "2" and _f(a1, "Duration") == "PT6H0M0S" and _f(a1, "Work") == "PT6H0M0S"
    assert (_f(a1, "Start"), _f(a1, "Finish")) == ("2027-01-04T08:00:00", "2027-01-04T15:00:00")
    assert (_f(a2, "Start"), _f(a2, "Finish")) == ("2027-01-04T15:00:00", "2027-01-05T10:00:00")
    assert (_f(b1, "Start"), _f(b1, "Finish")) == ("2027-01-05T10:00:00", "2027-01-06T10:00:00")
    for x in (a1, a2, b1):
        assert _f(x, "ConstraintType") == "4" and _f(x, "ConstraintDate") == "2027-01-04T08:00:00"
        assert _f(x, "Deadline") == "2027-01-29T17:00:00"
    assert "Astra ID: table:a|map|1" in (_f(a1, "Notes") or "")

    c1 = t["Map table:c part 1"]
    assert (_f(c1, "Start"), _f(c1, "Finish")) == ("2027-02-08T08:00:00", "2027-02-08T11:00:00")


def test_dependencies_become_finish_to_start_links() -> None:
    tasks = _sample()
    _, t = _parse(exports.msproject_xml(tasks, WAVES, {"table:a": "W1", "table:b": "W1", "table:c": "W2"}, "P"))
    uid = {name: _f(el, "UID") for name, el in t.items()}
    links = {name: [(_f(lk, "PredecessorUID"), _f(lk, "Type")) for lk in el.iterfind("p:PredecessorLink", NS)]
             for name, el in t.items()}
    assert links["Map table:a part 2"] == [(uid["Map table:a part 1"], "1")]
    assert links['Load <b> & check "totals"'] == [(uid["Map table:a part 2"], "1")]
    assert links["Map control:FX-1 part 1"] == [(uid["Map table:a part 1"], "1")]  # kept across groups
    n_links = sum(len(v) for v in links.values())
    assert n_links == sum(len(b["depends_on"]) for b in tasks.values())
    uids = [_f(el, "UID") for el in t.values()]
    assert len(uids) == len(set(uids))


def test_tasks_in_no_wave_have_no_dates() -> None:
    tasks = _sample()
    _, t = _parse(exports.msproject_xml(tasks, WAVES, {"table:a": "W1", "table:b": "W1", "table:c": "W2"}, "P"))
    ctl = t["Map control:FX-1 part 1"]
    assert _f(ctl, "Start") is None and _f(ctl, "Finish") is None and _f(ctl, "Deadline") is None
    assert _f(ctl, "ConstraintType") == "0" and "No dates" in (_f(ctl, "Notes") or "")
    assert _f(ctl, "Duration") == "PT2H0M0S"
    un = t[exports.UNASSIGNED]
    assert _f(un, "Start") is None and "no dates" in (_f(un, "Notes") or "")
    # an unestimated task gets no invented duration and is flagged as estimated
    ue = t["Map table:c part 2"]
    assert _f(ue, "Duration") is None and _f(ue, "Finish") is None and _f(ue, "Estimated") == "1"
    assert "No estimate" in (_f(ue, "Notes") or "")


def test_without_waves_nothing_is_dated() -> None:
    tasks = _sample()
    root, t = _parse(exports.msproject_xml(tasks, [], {}, "P"))
    assert _f(root, "StartDate") is None
    assert all(_f(el, "Start") is None for el in t.values())
    assert set(t) - {exports.UNASSIGNED} == {b["title"] for b in tasks.values()}


def test_roles_are_resources_with_assignments() -> None:
    tasks = _sample()
    root, t = _parse(exports.msproject_xml(tasks, WAVES, {"table:a": "W1", "table:b": "W1", "table:c": "W2"}, "P"))
    res = {_f(r, "Name"): _f(r, "UID") for r in root.iterfind("p:Resources/p:Resource", NS)}
    assert set(res) == {"data_sme", "test_engineer"}
    asg = [(_f(a, "TaskUID"), _f(a, "ResourceUID"), _f(a, "Work")) for a in root.iterfind("p:Assignments/p:Assignment",
                                                                                           NS)]
    b1 = t['Load <b> & check "totals"']
    assert (_f(b1, "UID"), res["test_engineer"], "PT8H0M0S") in asg
    assert len(asg) == sum(1 for b in tasks.values() if b["likely"] is not None)


def test_output_is_deterministic_and_rejects_cycles_and_empty_plans() -> None:
    tasks = _sample()
    args = (WAVES, {"table:a": "W1", "table:b": "W1", "table:c": "W2"}, "P")
    assert exports.msproject_xml(tasks, *args) == exports.msproject_xml(dict(reversed(tasks.items())), *args)
    x, y = _task("table:x", 1, 1, ["table:y|map|1"]), _task("table:y", 1, 1, ["table:x|map|1"])
    with pytest.raises(exports.ExportError, match="cycle"):
        exports.msproject_xml(dict([x, y]), *args)
    with pytest.raises(exports.ExportError):
        exports.msproject_xml({}, *args)


def test_fractional_hours_and_control_characters() -> None:
    k, b = _task("table:a", 1, 2.5, title="Bad\x01name")
    _, t = _parse(exports.msproject_xml({k: b}, WAVES, {"table:a": "W1"}, "P\x02"))
    el = t["Badname"]
    assert _f(el, "Duration") == "PT2H30M0S" and _f(el, "Finish") == "2027-01-04T10:30:00"
