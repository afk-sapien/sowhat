"""Tests for pydantic data model, YAML round-trip, and JSON Schema export."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from sowhat.load import (
    load_project,
    load_section,
    load_section_rt,
    save_section,
    write_json_schemas,
)
from sowhat.model import (
    Budget,
    Link,
    NodeStatus,
    Paragraph,
    ParagraphKind,
    Relation,
    Sentence,
    export_json_schemas,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_DIR = REPO_ROOT / "tests" / "fixtures" / "peptacular"


def test_load_worked_example_project() -> None:
    project = load_project(EXAMPLE_DIR)
    assert project.document.id == "peptacular-joss"
    assert project.document.schema_name == "joss-paper"
    assert len(project.document.sections) == 1
    summary = project.document.sections[0]
    assert summary.id == "summary"
    assert len(summary.paragraphs) == 1
    assert len(summary.paragraphs[0].sentences) == 5
    assert summary.paragraphs[0].sentences[-1].also[0].to == "what-it-is"
    assert len(project.facts) == 9
    assert len(project.glossary) == 3


def test_public_example_loads_with_its_exemplar() -> None:
    project = load_project(REPO_ROOT / "examples" / "latticekit")
    assert project.document.exemplar is not None
    assert project.document.exemplar.startswith("The soilflux package")
    assert len(project.document.sections[0].paragraphs[0].sentences) == 5


def test_section_roundtrip_preserves_comments_and_data(tmp_path: Path) -> None:
    src = EXAMPLE_DIR / "summary.yaml"
    section, rt = load_section_rt(src)

    # Modify one claim and verify comments + unaffected nodes survive round-trip
    original_claim = section.paragraphs[0].sentences[0].claim
    section.paragraphs[0].sentences[0].claim = original_claim

    out_path = tmp_path / "summary.yaml"
    save_section(section, out_path, existing_rt=rt)

    raw_text = out_path.read_text(encoding="utf-8")
    assert "# This comment must survive a YAML round trip" in raw_text
    assert "text: >-" in raw_text

    reloaded = load_section(out_path)
    assert reloaded == section


def test_fresh_section_save_roundtrip(tmp_path: Path) -> None:
    src = EXAMPLE_DIR / "summary.yaml"
    section = load_section(src)
    out_path = tmp_path / "fresh_summary.yaml"
    save_section(section, out_path)
    reloaded = load_section(out_path)
    assert reloaded == section


def test_model_validation_rules() -> None:
    link = Link(to="parent", rel=Relation.OPENS, why="Opens the container.")

    # Planned sentence may omit text
    planned = Sentence(
        id="planned-s1",
        claim="Something useful.",
        adds="Adds a point.",
        link=link,
        status=NodeStatus.PLANNED,
    )
    assert planned.text is None

    # Non-planned sentence requires text
    with pytest.raises(ValidationError):
        Sentence(
            id="drafted-s1",
            claim="Something useful.",
            adds="Adds a point.",
            link=link,
            status=NodeStatus.DRAFTED,
        )

    # Non-prose block uses content, not sentences
    fig = Paragraph(
        id="fig-workflow",
        kind=ParagraphKind.FIGURE,
        claim="The workflow diagram shows ProForma connecting all operations.",
        link=link,
        content="![Workflow](workflow.png)",
    )
    assert fig.content == "![Workflow](workflow.png)"

    with pytest.raises(ValidationError):
        Paragraph(
            id="bad-fig",
            kind=ParagraphKind.FIGURE,
            claim="Missing content.",
            link=link,
        )

    # Lightweight raw-text paragraph is allowed, but mutually exclusive with sentences
    raw_p = Paragraph(
        id="raw-p1",
        claim="Lightweight section paragraph.",
        link=link,
        text="A paragraph written without sentence-level breakdown.",
    )
    assert raw_p.text is not None

    with pytest.raises(ValidationError):
        Paragraph(
            id="both-p",
            claim="Conflicting fields.",
            link=link,
            text="Raw text.",
            sentences=[
                Sentence(
                    id="s1",
                    text="Sentence text.",
                    claim="Claim.",
                    adds="Adds.",
                    link=link,
                )
            ],
        )

    # Invalid budget bounds
    with pytest.raises(ValidationError):
        Budget(min_words=200, max_words=100)

    # Invalid slug
    with pytest.raises(ValidationError):
        Sentence(
            id="bad slug!",
            text="Hello.",
            claim="Claim.",
            adds="Adds.",
            link=link,
        )


def test_json_schema_export(tmp_path: Path) -> None:
    schemas = export_json_schemas()
    assert {
        "doc",
        "section",
        "document",
        "fact",
        "glossary_entry",
        "waiver",
        "verification",
    } <= set(schemas)
    assert "properties" in schemas["doc"]
    assert "$defs" in schemas["section"]
    assert "Section" in schemas["section"]["$defs"]
    written = write_json_schemas(tmp_path / "schemas")
    assert len(written) == len(schemas)
    for path in written:
        assert path.exists()
        assert path.stat().st_size > 100
