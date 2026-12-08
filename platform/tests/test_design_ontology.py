"""E09.F2.S2 mapping through the domain ontology (unit): a source column bound to a concept attribute maps to the
target column bound to the same concept attribute, whatever the two products call them; every mapping carries its
concept link (source element, concept, target element); target adapter bindings are validated like source ones."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from astra_migrate.adapters.contract import TargetDesign
from astra_migrate.design import mapping, register

REF = {"reference": "fixture vendor data model note"}

# The source product: legacy abbreviations. The target product: unrelated, descriptive names.
ENTITY: dict[str, Any] = {"name": "order", "table": "dbo.ORDHDR", "key": ["ORD_ID"], "concept": "fx.order",
                          "attributes": {"order_date": "ORD_DT", "ship_date": "SHP_DT", "total": "TOT_AMT"},
                          "relations": {}}
SRC = [mapping.SourceColumn("dbo.ORDHDR", "ORD_ID", "int", None, False, 1),
       mapping.SourceColumn("dbo.ORDHDR", "ORD_DT", "date", None, True, 2),
       mapping.SourceColumn("dbo.ORDHDR", "SHP_DT", "date", None, True, 3),
       mapping.SourceColumn("dbo.ORDHDR", "TOT_AMT", "decimal", None, True, 4),
       mapping.SourceColumn("dbo.ORDHDR", "NOTE_TXT", "nvarchar", 200, True, 5)]
BINDING = {"name": "sales_document", "table": "sales.SalesDocument", "concept": "fx.order",
           "attributes": {"order_date": "PlacedOn", "ship_date": "DispatchedOn", "total": "GrandTotal"}}


def _targets() -> list[mapping.TargetTable]:
    return [
        mapping.TargetTable("sales", "SalesDocument", [
            {"name": "DocumentNumber", "type": "int", "nullable": False},
            {"name": "PlacedOn", "type": "date"}, {"name": "DispatchedOn", "type": "date"},
            {"name": "GrandTotal", "type": "decimal(12,2)"}, {"name": "Remarks", "type": "nvarchar(400)"}]),
        # same table name as the source, but unbound: in a cross-product migration the shared concept wins
        mapping.TargetTable("legacy", "ORDHDR", [{"name": "ORD_DT", "type": "date"}])]


def _propose(pattern: str | None = "cross_product", **kw: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    targets = kw.pop("targets", None) or _targets()
    problems = mapping.apply_bindings(targets, kw.pop("bindings", [BINDING]))
    assert not problems, problems
    inp = mapping.Inputs(kw.pop("columns", SRC), targets, entities={"dbo.ordhdr": kw.pop("entity", ENTITY)},
                         pattern=pattern)
    items, summary = mapping.propose(inp)
    return {i.key: i for i in items}, summary


def test_source_attribute_maps_through_the_concept_to_the_bound_target_column() -> None:
    by, summary = _propose()
    it = by["dbo.ordhdr.ord_dt"]
    assert it.target is not None and it.target["table"] == "sales.SalesDocument"
    assert it.target["column"] == "PlacedOn"
    assert it.extra["concept"] == {"id": "fx.order", "attribute": "order_date", "via": "ontology",
                                   "source_element": "dbo.ORDHDR.ORD_DT",
                                   "target_element": "sales.SalesDocument.PlacedOn"}
    assert any(e.startswith("Both bound to fx.order.order_date") for e in it.evidence), it.evidence
    assert any("both bound to the concept fx.order" in e for e in it.evidence)
    # an exact match on both sides scores high, and the existing threshold still decides on review
    assert it.confidence is not None and it.confidence >= 0.9 and it.status == "proposed"
    assert not [f for f in it.flags if f.startswith("no concept link")]
    assert by["dbo.ordhdr.shp_dt"].target["column"] == "DispatchedOn"
    assert by["dbo.ordhdr.tot_amt"].target["column"] == "GrandTotal"
    assert summary["concepts"] == {"pattern": "cross_product", "ontology": 3, "source_binding": 0,
                                   "target_binding": 0, "none": 2}
    assert it.body()["concept"]["via"] == "ontology"  # stored in the register body


def test_unbound_columns_are_flagged_in_a_cross_product_migration_only() -> None:
    by, _ = _propose()
    note = by["dbo.ordhdr.note_txt"]
    assert note.extra["concept"] is None
    assert "no concept link: neither column is bound to a concept attribute" in note.flags
    key = by["dbo.ordhdr.ord_id"]
    assert any(f.startswith("no concept link") for f in key.flags)
    same, summary = _propose("same_family_upgrade", targets=[
        mapping.TargetTable("sales", "SalesDocument", list(_targets()[0].columns))])
    assert not any(f.startswith("no concept link") for i in same.values() for f in i.flags)
    assert same["dbo.ordhdr.ord_dt"].extra["concept"]["via"] == "ontology"  # linked whenever both sides are bound
    assert summary["concepts"]["pattern"] == "same_family_upgrade"


def test_same_name_wins_outside_cross_product_and_the_concept_wins_in_it() -> None:
    cross, _ = _propose()
    assert cross["dbo.ordhdr.ord_dt"].target["table"] == "sales.SalesDocument"
    upgrade, _ = _propose("same_family_upgrade")
    assert upgrade["dbo.ordhdr.ord_dt"].target["table"] == "legacy.ORDHDR"
    link = upgrade["dbo.ordhdr.ord_dt"].extra["concept"]
    assert link["via"] == "source_binding" and link["target_element"] is None


def test_name_mismatch_is_resolved_through_the_concept_in_both_directions() -> None:
    # the source column carries the name of an unbound target column; the ontology link still wins
    cols = [mapping.SourceColumn("dbo.ORDHDR", "OrderDate", "date", None, True, 1),
            # an unbound source column carries the name of the bound target column; the bound one takes it
            mapping.SourceColumn("dbo.ORDHDR", "PlacedOn", "date", None, True, 2)]
    ent = {**ENTITY, "attributes": {"order_date": "OrderDate"}}
    targets = [mapping.TargetTable("sales", "SalesDocument", [
        {"name": "OrderDate", "type": "date"}, {"name": "PlacedOn", "type": "date"}])]
    by, _ = _propose(columns=cols, entity=ent, targets=targets,
                     bindings=[{**BINDING, "attributes": {"order_date": "PlacedOn"}}])
    od = by["dbo.ordhdr.orderdate"]
    assert od.target is not None and od.target["column"] == "PlacedOn"
    assert od.extra["concept"]["via"] == "ontology"
    po = by["dbo.ordhdr.placedon"]
    assert po.target is None or po.target["column"] != "PlacedOn"
    assert any("PlacedOn was taken by OrderDate" in e for e in po.evidence), po.evidence
    assert any(f.startswith("no concept link") for f in po.flags)


def test_one_sided_bindings_are_reported_with_the_reason() -> None:
    by, summary = _propose(bindings=[{**BINDING, "attributes": {"order_date": "PlacedOn", "total": "GrandTotal"}}])
    ship = by["dbo.ordhdr.shp_dt"]
    assert ship.extra["concept"] == {"id": "fx.order", "attribute": "ship_date", "via": "source_binding",
                                     "source_element": "dbo.ORDHDR.SHP_DT", "target_element": None}
    assert ("no concept link: the target binds no column of sales.SalesDocument to fx.order.ship_date"
            in ship.flags)
    ent = {**ENTITY, "attributes": {"order_date": "ORD_DT"}}
    by2, _ = _propose(entity=ent, columns=[*SRC[:3], mapping.SourceColumn("dbo.ORDHDR", "GrandTotal", "decimal",
                                                                         None, True, 4)])
    gt = by2["dbo.ordhdr.grandtotal"]
    assert gt.extra["concept"]["via"] == "target_binding"
    assert gt.extra["concept"]["target_element"] == "sales.SalesDocument.GrandTotal"
    assert summary["concepts"]["source_binding"] == 1


def test_apply_bindings_prefers_the_adapter_and_reports_what_the_baseline_lacks() -> None:
    tables = [mapping.TargetTable("sales", "SalesDocument", [{"name": "PlacedOn"}], concept="fx.thing"),
              mapping.TargetTable("sales", "Party", [{"name": "Name"}], concept="fx.customer")]
    problems = mapping.apply_bindings(tables, [
        {**BINDING, "attributes": {"order_date": "placedon", "ship_date": "Nope"}},
        {"name": "ghost", "table": "sales.Ghost", "concept": "fx.order", "attributes": {}}])
    assert tables[0].concept == "fx.order" and tables[0].attributes == {"order_date": "PlacedOn"}
    assert tables[0].bound_by == "adapter:sales_document"
    assert tables[1].concept == "fx.customer" and tables[1].bound_by == "baseline"
    assert any("has no column Nope" in p for p in problems)
    assert any("baseline has no table sales.Ghost" in p for p in problems)
    assert any("the adapter binding to fx.order is used" in p for p in problems)


def test_a_changed_target_keeps_only_the_source_side_of_the_link() -> None:
    link = {"id": "fx.order", "attribute": "order_date", "via": "ontology", "source_element": "dbo.ORDHDR.ORD_DT",
            "target_element": "sales.SalesDocument.PlacedOn"}
    assert register.relink(link, {"table": "sales.SalesDocument", "column": "placedon"}) == link
    moved = register.relink(link, {"table": "sales.SalesDocument", "column": "Remarks"})
    assert moved == {**link, "via": "source_binding", "target_element": None}
    assert (register.relink(link, None) or {}).get("via") == "source_binding"
    tgt_only = {**link, "via": "target_binding", "source_element": None}
    assert register.relink(tgt_only, None) is None
    assert register.relink(None, None) is None


# ------------------------------------------------------------------ contract

def _binding(**over: Any) -> dict[str, Any]:
    return {"name": "sales_document", "table": "sales.SalesDocument", "concept": "fx.order",
            "attributes": {"order_date": "PlacedOn"}, "source": REF, "confidence": "confirmed", **over}


def test_target_bindings_are_part_of_the_target_design_contract() -> None:
    d = TargetDesign.model_validate({"bindings": [_binding()]})
    assert d.bindings[0].concept == "fx.order" and d.bindings[0].attributes == {"order_date": "PlacedOn"}
    assert TargetDesign.model_validate({}).bindings == []


@pytest.mark.parametrize(("over", "needle"), [
    ({"concept": "Order"}, "concept"),
    ({"table": "SalesDocument"}, "table"),
    ({"attributes": {"order_date": "PlacedOn", "ship_date": "placedon"}}, "one concept attribute only"),
    ({"source": None}, "source"),
])
def test_malformed_target_bindings_are_refused(over: dict[str, Any], needle: str) -> None:
    with pytest.raises(ValidationError, match=needle):
        TargetDesign.model_validate({"bindings": [_binding(**over)]})


def test_a_table_and_a_binding_name_are_bound_once() -> None:
    with pytest.raises(ValidationError, match="one concept only"):
        TargetDesign.model_validate({"bindings": [_binding(), _binding(name="other")]})
    with pytest.raises(ValidationError, match="names must be unique"):
        TargetDesign.model_validate({"bindings": [_binding(), _binding(table="sales.Other")]})
