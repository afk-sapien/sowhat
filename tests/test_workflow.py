"""Tests for M4 agent workflow modules: scaffold, brief, diff, and status."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from sowhat.brief import (
    LAST_REPORT_RELPATH,
    fault_priority,
    find_dependents,
    generate_brief,
    load_last_report,
    save_last_report,
)
from sowhat.diff import diff_projects, format_diff
from sowhat.facts import VerificationRecord, hash_text
from sowhat.faults import Severity
from sowhat.load import load_project, load_section, load_verified, save_section
from sowhat.model import Link, NodeStatus, Relation, Sentence
from sowhat.report import Finding, Report
from sowhat.scaffold import init_project
from sowhat.schemas.loader import load_schema
from sowhat.status import inspect_status, record_verification, reset_stale_statuses

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_DIR = REPO_ROOT / "tests" / "fixtures" / "peptacular"


# ---------------------------------------------------------------------------
# 1. scaffold.init_project
# ---------------------------------------------------------------------------


def test_init_project_joss_schema(tmp_path: Path) -> None:
    target = tmp_path / "my-joss-paper"
    created = init_project(
        target,
        schema_name="joss-paper",
        title="Example Tool Paper",
        audience="Scientific Python developers",
        takeaway="Example Tool unifies array transforms behind one checked interface.",
    )
    assert created == target

    # All required project files exist
    for filename in (
        "doc.yaml",
        "facts.yaml",
        "glossary.yaml",
        "waivers.yaml",
        "verified.yaml",
        "sowhat.toml",
    ):
        assert (target / filename).exists(), f"Missing {filename}"

    # Human-only warning comments present
    waivers_text = (target / "waivers.yaml").read_text(encoding="utf-8")
    assert "HUMAN-ONLY" in waivers_text
    assert "DO NOT EDIT" in waivers_text

    verified_text = (target / "verified.yaml").read_text(encoding="utf-8")
    assert "HUMAN-ONLY" in verified_text

    # Loads and validates cleanly via load_project
    project = load_project(target)
    doc = project.document
    assert doc.title == "Example Tool Paper"
    assert doc.schema_name == "joss-paper"
    assert doc.audience == "Scientific Python developers"
    assert doc.takeaway == "Example Tool unifies array transforms behind one checked interface."
    assert doc.budget is not None
    assert doc.budget.min_words == 750
    assert doc.budget.max_words == 1750

    joss = load_schema("joss-paper")
    assert len(doc.sections) == 6
    assert [s.heading for s in doc.sections] == [s.heading for s in joss.sections]

    for sec, spec in zip(doc.sections, joss.sections, strict=True):
        assert sec.status == NodeStatus.PLANNED
        assert [p.role for p in sec.paragraphs] == spec.roles
        assert all(p.status == NodeStatus.PLANNED for p in sec.paragraphs)

    assert project.facts == []
    assert project.glossary == []
    assert project.waivers == []
    assert project.verified == []


def test_init_project_none_schema(tmp_path: Path) -> None:
    target = tmp_path / "freeform-doc"
    init_project(target, schema_name="none")
    project = load_project(target)
    assert project.document.schema_name is None
    assert len(project.document.sections) == 1
    assert project.document.sections[0].status == NodeStatus.PLANNED
    assert project.document.sections[0].paragraphs[0].status == NodeStatus.PLANNED


# ---------------------------------------------------------------------------
# 2. brief.generate_brief & last_report persistence
# ---------------------------------------------------------------------------


def test_generate_brief_priority_dependents_and_waivers() -> None:
    project = load_project(EXAMPLE_DIR)

    # Check priority helper tiers directly
    assert fault_priority("F01") == 1
    assert fault_priority("L01") == 1
    assert fault_priority("S03") == 2
    assert fault_priority("P05") == 2
    assert fault_priority("L03") == 2
    assert fault_priority("S08") == 3
    assert fault_priority("Y01") == 3

    # Verify dependents on worked example:
    # `transforms` links to `what-it-is` via primary link;
    # `one-representation` links to `what-it-is` via `also`.
    assert find_dependents(project, "what-it-is") == ["transforms", "one-representation"]

    # Feed findings in deliberately scrambled order (prose -> structural -> fact -> waived)
    report = Report(
        findings=[
            Finding(
                code="Y01",
                node="transforms",
                severity=Severity.WARN,
                message="Stock phrase detected.",
                source="style",
            ),
            Finding(
                code="S03",
                node="what-it-is",
                severity=Severity.WARN,
                message="Text mentions extra outputs not in declared claim.",
                evidence=["isotope envelope"],
                source="judge:J2",
            ),
            Finding(
                code="F01",
                node="need-calcs",
                severity=Severity.ERROR,
                message="Contradicts ms-measures-mz fact.",
                evidence=["ms-measures-mz"],
                source="judge:J5",
            ),
            Finding(
                code="L01",
                node="field-measures",
                severity=Severity.ERROR,
                message="Missing primary link.",
                source="det:links",
            ),
            Finding(
                code="S08",
                node="one-representation",
                severity=Severity.WARN,
                message="Waived hedge finding that must not appear.",
                source="judge:J4",
                waived=True,
            ),
        ]
    )

    brief = generate_brief(report, project)

    # Guardrails embedded
    assert "Rebuild claim first, then text" in brief
    assert "waivers.yaml" in brief
    assert "verified.yaml" in brief
    assert "Never weaken a claim silently" in brief
    assert "Claim faults outrank text faults" in brief

    # Priority order: F01 and L01 appear before S03, which appears before Y01
    pos_f01 = brief.index("F01")
    pos_l01 = brief.index("L01")
    pos_s03 = brief.index("S03")
    pos_y01 = brief.index("Y01")
    assert pos_f01 < pos_s03 < pos_y01
    assert pos_l01 < pos_s03 < pos_y01

    # Dependents listed for `what-it-is` (both primary link and `also` link)
    assert "Blast radius" in brief
    assert "`transforms`" in brief
    assert "`one-representation` (results via also)" in brief
    # Dependents listed for `need-calcs` (`what-it-is` links to `need-calcs`)
    assert "`what-it-is` (answers)" in brief

    # Waived finding omitted from instructions
    assert "Waived hedge finding that must not appear." not in brief
    assert "1 waived finding(s) omitted" in brief


def test_generate_brief_all_waived() -> None:
    project = load_project(EXAMPLE_DIR)
    report = Report(
        findings=[
            Finding(
                code="Y01",
                node="transforms",
                severity=Severity.WARN,
                message="Waived stock phrase.",
                source="style",
                waived=True,
            )
        ]
    )
    brief = generate_brief(report, project)
    assert "No active findings to address." in brief
    assert "Waived stock phrase." not in brief


def test_last_report_roundtrip(tmp_path: Path) -> None:
    report = Report(
        findings=[
            Finding(
                code="F05",
                node="need-calcs",
                severity=Severity.ERROR,
                message="Citation unverified after text change.",
                evidence=["angel-2012"],
                source="det:verify",
                sentence=2,
                waived=False,
            ),
            Finding(
                code="S02",
                node="transforms",
                severity=Severity.WARN,
                message="Restates earlier claim.",
                source="judge:J3",
                waived=True,
            ),
        ]
    )

    saved_path = save_last_report(tmp_path, report)
    assert saved_path == tmp_path / LAST_REPORT_RELPATH
    assert saved_path.exists()

    loaded = load_last_report(tmp_path)
    assert loaded == report

    with pytest.raises(FileNotFoundError):
        load_last_report(tmp_path / "nonexistent")


# ---------------------------------------------------------------------------
# 3. diff.diff_projects & format_diff
# ---------------------------------------------------------------------------


def test_diff_projects_and_format_diff(tmp_path: Path) -> None:
    dir_a = tmp_path / "v1"
    dir_b = tmp_path / "v2"
    shutil.copytree(EXAMPLE_DIR, dir_a)
    shutil.copytree(EXAMPLE_DIR, dir_b)

    proj_a = load_project(dir_a)
    proj_same = load_project(dir_b)
    empty_diff = diff_projects(proj_a, proj_same)
    assert empty_diff.is_empty
    assert format_diff(empty_diff) == "No changes.\n"

    # Mutate proj_b on disk and reload
    sec_b = load_section(dir_b / "summary.yaml")
    sents = sec_b.paragraphs[0].sentences

    # 1) Prose-only edit on `field-measures`
    sents[0].text = (
        "Mass spectrometry proteomics identifies peptides and proteins "
        "from the mass-to-charge ratios (m/z) of their ions and fragments."
    )
    # 2) Claim + link change on `need-calcs`
    sents[
        1
    ].claim = "Relating m/z values to sequences requires accounting for three chemical properties."
    sents[1].link = Link(
        to="field-measures",
        rel=Relation.RESULTS,
        why="Measured m/z values directly force sequence-level calculations.",
    )
    # 3) Remove `transforms`
    removed_id = sents[3].id
    assert removed_id == "transforms"
    del sents[3]
    # 4) Add a brand-new sentence
    sents.append(
        Sentence(
            id="open-source-pkg",
            text="peptacular is distributed as an open-source Python package.",
            claim="peptacular is openly distributed as a Python package.",
            adds="States distribution and availability.",
            link=Link(
                to="one-representation",
                rel=Relation.ELABORATES,
                why="Adds packaging context after the core design claim.",
            ),
        )
    )
    save_section(sec_b, dir_b / "summary.yaml")

    proj_b = load_project(dir_b)
    diff = diff_projects(proj_a, proj_b)
    assert not diff.is_empty
    assert diff.document_changes == []
    assert diff.section_changes == []
    assert diff.paragraph_changes == []

    by_id = {c.node_id: c for c in diff.sentence_changes}
    assert set(by_id) == {"field-measures", "need-calcs", "transforms", "open-source-pkg"}

    assert by_id["field-measures"].change_type == "modified"
    assert by_id["field-measures"].is_prose_only is True
    assert set(by_id["field-measures"].fields_changed) == {"text"}

    assert by_id["need-calcs"].change_type == "modified"
    assert by_id["need-calcs"].is_prose_only is False
    assert "claim" in by_id["need-calcs"].fields_changed
    assert by_id["need-calcs"].fields_changed["link.rel"] == ("raises", "results")
    assert "link.why" in by_id["need-calcs"].fields_changed

    assert by_id["transforms"].change_type == "removed"
    assert by_id["open-source-pkg"].change_type == "added"

    rendered = format_diff(diff)
    assert "=== Claims, Links & Structure ===" in rendered
    assert "=== Prose-Only Edits (Claims & Links Unchanged) ===" in rendered
    assert rendered.index("need-calcs") < rendered.index("=== Prose-Only Edits")
    assert rendered.index("transforms") < rendered.index("=== Prose-Only Edits")
    assert rendered.index("open-source-pkg") < rendered.index("=== Prose-Only Edits")
    assert rendered.index("field-measures (prose-only)") > rendered.index("=== Prose-Only Edits")


# ---------------------------------------------------------------------------
# 4. status.inspect_status, record_verification, reset_stale_statuses
# ---------------------------------------------------------------------------


def test_status_inspect_verify_and_reset_preserves_comments(tmp_path: Path) -> None:
    proj_dir = tmp_path / "paper"
    shutil.copytree(EXAMPLE_DIR, proj_dir)
    sec_path = proj_dir / "summary.yaml"

    # Inject extra inline/node comments and statuses into summary.yaml
    raw_yaml = sec_path.read_text(encoding="utf-8")
    raw_yaml = raw_yaml.replace(
        "      - id: field-measures\n",
        "      # Reviewer note: keep this opening concise\n"
        "      - id: field-measures\n"
        "        status: approved  # approved by human\n",
    )
    raw_yaml = raw_yaml.replace(
        "      - id: need-calcs\n",
        "      - id: need-calcs\n        status: checked\n",
    )
    raw_yaml = raw_yaml.replace(
        "      - id: what-it-is\n",
        "      - id: what-it-is\n        status: approved\n",
    )
    # Add a planned sentence at the end
    raw_yaml += (
        "      - id: future-point\n"
        "        claim: Planned closing claim.\n"
        "        adds: Future addition.\n"
        '        link: {to: one-representation, rel: elaborates, why: "Placeholder for upcoming benchmark."}\n'
        "        status: planned\n"
    )
    sec_path.write_text(raw_yaml, encoding="utf-8")

    # Initial inspection: `need-calcs` has cite `angel-2012` but no verified.yaml yet
    project = load_project(proj_dir)
    initial = inspect_status(project)
    assert initial.stale_nodes == []
    assert initial.unverified_cites == ["need-calcs"]
    assert initial.planned_nodes == ["future-point"]
    assert set(initial.approved_nodes) == {"field-measures", "what-it-is"}

    # Human verifies `field-measures`, `need-calcs`, and `what-it-is`
    records = record_verification(
        project,
        ["field-measures", "need-calcs", "what-it-is"],
        by="alice",
    )
    assert len(records) == 3
    verified_file = proj_dir / "verified.yaml"
    assert verified_file.exists()
    assert "HUMAN-ONLY" in verified_file.read_text(encoding="utf-8")

    reloaded_verified = load_verified(verified_file)
    assert reloaded_verified == records
    rec_by_node = {r.node: r for r in reloaded_verified}
    assert rec_by_node["need-calcs"].cites == ["angel-2012"]
    assert rec_by_node["need-calcs"].by == "alice"

    # After verification, inspect_status is completely clean on cites and staleness
    project_verified = load_project(proj_dir)
    clean_status = inspect_status(project_verified)
    assert clean_status.stale_nodes == []
    assert clean_status.unverified_cites == []
    assert set(clean_status.approved_nodes) == {"field-measures", "what-it-is"}

    # Now simulate an agent editing text of `field-measures` and `need-calcs`, leaving `what-it-is` untouched
    edited_yaml = sec_path.read_text(encoding="utf-8")
    edited_yaml = edited_yaml.replace(
        "Mass spectrometry-based proteomics identifies peptides and proteins",
        "Mass spectrometry proteomics rapidly identifies peptides and proteins",
    )
    edited_yaml = edited_yaml.replace(
        "Relating those values to an amino acid sequence requires calculations",
        "Connecting those values to an amino acid sequence requires calculations",
    )
    sec_path.write_text(edited_yaml, encoding="utf-8")

    project_edited = load_project(proj_dir)
    stale_status = inspect_status(project_edited)
    assert stale_status.stale_nodes == ["field-measures", "need-calcs"]
    assert stale_status.unverified_cites == ["need-calcs"]
    # `field-measures` is stale, so only untouched `what-it-is` remains cleanly approved
    assert stale_status.approved_nodes == ["what-it-is"]

    # Reset stale statuses and check comment preservation
    reset_ids = reset_stale_statuses(sec_path, project_edited.verified)
    assert reset_ids == ["field-measures", "need-calcs"]

    after_reset_raw = sec_path.read_text(encoding="utf-8")
    assert "# This comment must survive a YAML round trip" in after_reset_raw
    assert "# Reviewer note: keep this opening concise" in after_reset_raw

    after_reset_sec = load_section(sec_path)
    statuses = {s.id: s.status for s in after_reset_sec.paragraphs[0].sentences}
    assert statuses["field-measures"] == NodeStatus.DRAFTED
    assert statuses["need-calcs"] == NodeStatus.DRAFTED
    assert statuses["what-it-is"] == NodeStatus.APPROVED
    assert statuses["future-point"] == NodeStatus.PLANNED

    # Re-verifying `need-calcs` updates only its record and preserves others
    updated_records = record_verification(project_edited, ["need-calcs"], by="bob")
    assert len(updated_records) == 3
    updated_by_node = {r.node: r for r in updated_records}
    need_sent = next(
        s
        for s in project_edited.document.sections[0].paragraphs[0].sentences
        if s.id == "need-calcs"
    )
    assert need_sent.text is not None
    assert updated_by_node["need-calcs"].text_hash == hash_text(need_sent.text)
    assert updated_by_node["need-calcs"].by == "bob"
    # Previous verifier for untouched node preserved
    assert updated_by_node["what-it-is"].by == "alice"

    # Explicit output_path works too
    custom_out = tmp_path / "custom_verified.yaml"
    custom_recs = record_verification(
        project_edited,
        ["what-it-is"],
        by="carol",
        output_path=custom_out,
    )
    assert custom_out.exists()
    assert any(r.node == "what-it-is" and r.by == "carol" for r in custom_recs)
    assert isinstance(custom_recs[0], VerificationRecord)
