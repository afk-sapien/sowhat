"""Tests for Markdown rendering, source maps, and outline views."""

from pathlib import Path

from sowhat.load import load_project
from sowhat.model import (
    Document,
    Link,
    NodeStatus,
    Paragraph,
    ParagraphKind,
    Relation,
    Section,
    Sentence,
)
from sowhat.outline import render_outline
from sowhat.render.markdown import render_markdown

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_DIR = REPO_ROOT / "tests" / "fixtures" / "peptacular"


def test_render_worked_example_markdown_and_sourcemap() -> None:
    project = load_project(EXAMPLE_DIR)
    rendered = render_markdown(project.document)

    assert rendered.text.startswith("# Summary\n\n")
    # Markup passes through untouched
    assert "[@angel-2012]" in rendered.text
    assert r"(\autoref{fig:workflow})" in rendered.text
    # All 5 sentences joined on line 3
    lines = rendered.text.splitlines()
    assert len(lines) == 3
    assert lines[0] == "# Summary"
    assert lines[1] == ""

    # Source map resolves column positions back to distinct sentences
    first_span = rendered.sourcemap.deepest_node_at(3, col=1)
    assert first_span is not None
    assert first_span.node_id == "field-measures"
    assert first_span.level == "sentence"

    last_span = rendered.sourcemap.deepest_node_at(3, col=len(lines[2]))
    assert last_span is not None
    assert last_span.node_id == "one-representation"


def test_render_sembr_mode() -> None:
    project = load_project(EXAMPLE_DIR)
    rendered = render_markdown(project.document, sembr=True)
    lines = rendered.text.splitlines()
    # Heading + blank + 5 sentences = 7 lines
    assert len(lines) == 7
    assert rendered.sourcemap.deepest_node_at(3).node_id == "field-measures"  # type: ignore[union-attr]
    assert rendered.sourcemap.deepest_node_at(4).node_id == "need-calcs"  # type: ignore[union-attr]
    assert rendered.sourcemap.deepest_node_at(7).node_id == "one-representation"  # type: ignore[union-attr]


def test_render_frontmatter_nonprose_and_planned() -> None:
    link = Link(to="parent", rel=Relation.OPENS, why="Opens node.")
    doc = Document(
        id="mini",
        title="Mini Paper",
        audience="Developers",
        takeaway="Testing render features.",
        frontmatter={"title": "Mini Paper", "tags": ["Python"]},
        sections=[
            Section(
                id="sec1",
                heading="Overview",
                claim="Overview claim.",
                link=link,
                paragraphs=[
                    Paragraph(
                        id="p-raw",
                        claim="Raw text paragraph.",
                        link=link,
                        text="A lightweight raw paragraph.",
                    ),
                    Paragraph(
                        id="p-fig",
                        kind=ParagraphKind.FIGURE,
                        claim="Figure claim.",
                        link=Link(to="p-raw", rel=Relation.EXEMPLIFIES, why="Shows example."),
                        content="![Fig](fig.png)",
                    ),
                    Paragraph(
                        id="p-plan",
                        claim="Planned paragraph.",
                        link=Link(to="p-fig", rel=Relation.RESULTS, why="Follows."),
                        sentences=[
                            Sentence(
                                id="s-plan",
                                claim="Future claim.",
                                adds="Future point.",
                                link=link,
                                status=NodeStatus.PLANNED,
                            )
                        ],
                    ),
                ],
            )
        ],
    )

    out_default = render_markdown(doc)
    assert out_default.text.startswith("---\ntitle: Mini Paper")
    assert "A lightweight raw paragraph." in out_default.text
    assert "![Fig](fig.png)" in out_default.text
    assert "[PLANNED:" not in out_default.text

    out_planned = render_markdown(doc, include_planned=True)
    assert "[PLANNED: Future claim.]" in out_planned.text


def test_outline_levels() -> None:
    project = load_project(EXAMPLE_DIR)
    sec_only = render_outline(project.document, level="section")
    para_level = render_outline(project.document, level="paragraph")
    sent_level = render_outline(project.document, level="sentence")

    assert "## Summary (summary)" in sec_only
    assert "summary-p1" not in sec_only
    assert "summary-p1" in para_level
    assert "field-measures" not in para_level
    assert "field-measures" in sent_level
    assert "also:  results -> what-it-is" in sent_level
