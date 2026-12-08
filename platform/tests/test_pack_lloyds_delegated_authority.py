"""Lloyd's delegated authority compliance pack (E07.F2.S2, unit): it is valid, covers coverholder reporting and
binding authority records, needs two people for compliance-critical approvals, and composes with the other
compliance packs without conflicts."""

from __future__ import annotations

from pathlib import Path

import yaml

from astra_migrate.packs.compose import compose
from astra_migrate.packs.schema import ControlType, Manifest

ROOT = Path(__file__).resolve().parents[2]
NAME = "lloyds-delegated-authority"
OTHER_COMPLIANCE = ["sox-itgc", "soc1-ssae18", "naic-data-security", "us-insurance-record-retention",
                    "us-surplus-lines-filing"]


def load(name: str) -> Manifest:
    return Manifest.model_validate(yaml.safe_load((ROOT / "packs" / name / "pack.yaml").read_text(encoding="utf-8")))


def test_pack_is_a_valid_compliance_pack_with_a_review_disclaimer() -> None:
    m = load(NAME)
    assert m.type.value == "compliance" and m.version == "1.0.0"
    d = (m.disclaimer or "").lower()
    assert "does not certify" in d and "not legal" in d and "named compliance specialist" in d
    assert all(c.sources and c.evidence_required for c in m.adds.controls)


def test_covers_coverholder_reporting_and_binding_authority_records() -> None:
    controls = {c.id: c for c in load(NAME).adds.controls}
    # binding authority records: contracts intact, policies linked, registration status, retention
    assert controls["LDA-BA-01"].type == ControlType.DATA_HANDLING
    assert "pc.binding_authority_agreement" in controls["LDA-BA-02"].parameters["applies_to"]
    assert controls["LDA-BA-03"].type == ControlType.EVIDENCE
    assert controls["LDA-BA-04"].type == ControlType.RETENTION
    # coverholder reporting: history, standards fields, reconciliation gates, continuity across cutover
    assert controls["LDA-BDX-01"].type == ControlType.DATA_HANDLING
    assert "Coverholder Reporting Standards" in controls["LDA-BDX-02"].rule
    assert (controls["LDA-BDX-03"].type, controls["LDA-BDX-03"].gate) == (ControlType.GATE, "build_rehearse")
    assert (controls["LDA-BDX-04"].type, controls["LDA-BDX-04"].gate) == (ControlType.GATE, "cutover")
    assert controls["LDA-BDX-05"].type == ControlType.EVIDENCE


def test_compliance_critical_approvals_need_two_people() -> None:
    approvals = [c for c in load(NAME).adds.controls if c.type == ControlType.APPROVAL]
    assert len(approvals) >= 2
    assert all(c.two_person_approval for c in approvals if c.compliance_critical)


def test_sources_name_documents_without_guessed_deep_links() -> None:
    for c in load(NAME).adds.controls:
        for s in c.sources:
            assert s.url in (None, "https://www.lloyds.com", "https://www.lmalloyds.com"), (c.id, s.url)


def test_composes_with_the_other_compliance_packs_without_conflicts() -> None:
    manifests = [load(n) for n in [NAME, *OTHER_COMPLIANCE, "pc-insurance", "core-ontology"]]
    comp = compose(manifests)
    assert [p for p in comp.problems if p.severity == "blocking"] == []
    assert comp.conflicts == []
    keys = [pc.key for pc in comp.controls]
    assert len(keys) == len(set(keys)) and any(k.startswith(f"{NAME}:") for k in keys)
