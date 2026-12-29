"""Regression tests for ledger, scope, term, link, renderer, and diff bugs."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from sowhat.checks import collect_prefilter_candidates, run_deterministic_checks
from sowhat.diff import diff_projects, format_diff
from sowhat.facts import Fact, FactValueRange, GlossaryEntry, Verifier
from sowhat.load import load_project
from sowhat.model import Document, Link, Paragraph, Project, Relation, Section, Sentence
from sowhat.render.latex import render_latex
from sowhat.render.typst import render_typst
from sowhat.scaffold import init_project


def _link(to: str = "parent") -> Link:
    return Link(to=to, rel=Relation.SUPPORTS, why="States the reason plainly.")


def _sentence(
    sid: str,
    text: str,
    *,
    to: str = "parent",
    facts: list[str] | None = None,
    also: list[Link] | None = None,
) -> Sentence:
    return Sentence(
        id=sid,
        text=text,
        claim=text,
        adds="Adds one point.",
        link=_link(to),
        facts=facts or [],
        also=also or [],
    )


def _paragraph(pid: str, sentences: list[Sentence], *, to: str = "parent") -> Paragraph:
    return Paragraph(
        id=pid, claim="The paragraph claims this.", link=_link(to), sentences=sentences
    )


def _section(
    sid: str,
    paragraphs: list[Paragraph],
    *,
    to: str = "parent",
    heading: str = "Heading",
    sections: list[Section] | None = None,
) -> Section:
    return Section(
        id=sid,
        heading=heading,
        claim="The section claims this.",
        link=_link(to),
        paragraphs=paragraphs,
        sections=sections or [],
    )


def _document(sections: list[Section], **fields: object) -> Document:
    return Document(audience="Engineers.", takeaway="It works.", sections=sections, **fields)


def _one_sentence(text: str, facts: list[Fact] | None = None) -> Project:
    facts = facts or []
    sentence = _sentence("s0", text, facts=[f.id for f in facts])
    return Project(
        document=_document([_section("sec", [_paragraph("p", [sentence])])]), facts=facts
    )


def _fact(fid: str, **fields: object) -> Fact:
    fields.setdefault("statement", "The tool was measured.")
    return Fact(id=fid, source="docs", verified_by=Verifier.HUMAN, **fields)


def _nodes_with(code: str, project: Project) -> set[str]:
    return {f.node for f in run_deterministic_checks(project).findings if f.code == code}


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        ("The median was 41.", True),
        ("The median was 42.", False),
        ("In 3 tests the median was 42.", False),
        ("The median was 42.5.", True),
        ("Release 1.42.7 shipped the median.", False),
    ],
)
def test_f06_reads_a_number_that_ends_the_sentence(text: str, flagged: bool) -> None:
    project = _one_sentence(text, [_fact("median", value=42)])
    assert bool(_nodes_with("F06", project)) is flagged


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        ("Error was 7 ppm over 100 runs here.", False),
        ("Error is 5 to 10 ppm at pH 2 to 8 here.", False),
        ("Error is 5 to 10.", False),
        ("Error stayed low over 100 runs here.", False),
        ("Error was 40 ppm over 100 runs here.", True),
        ("Error is 5 to 20 ppm.", True),
        ("Error is 8 to 20 ppm over 100 runs here.", True),
    ],
)
def test_f06_range_fact_ignores_unrelated_numbers(text: str, flagged: bool) -> None:
    facts = [_fact("error", value=FactValueRange(min=5, max=10)), _fact("runs", value=100)]
    findings = run_deterministic_checks(_one_sentence(text, facts)).findings
    assert any(f.code == "F06" and "fact=error" in f.evidence for f in findings) is flagged


@pytest.mark.parametrize(
    ("statement", "scope", "flagged"),
    [
        ("Every operation keeps the annotation.", "every operation in the library", False),
        ("Operations keep the annotation.", "any operation", False),
        ("Every operation keeps the annotation.", "library operations", False),
        ("Digestion keeps the annotation.", "digestion", True),
        ("Every operation keeps the annotation.", "digestion only", True),
        ("Operations keep the annotation.", "all operations except digestion", True),
        ("Operations keep the annotation.", "not all operations", True),
    ],
)
def test_f03_allows_a_universal_fact(statement: str, scope: str, flagged: bool) -> None:
    fact = _fact("keeps", statement=statement, scope=scope)
    project = _one_sentence("Every operation keeps the annotation.", [fact])
    assert bool(_nodes_with("F03", project)) is flagged
    nominated = any(f.code == "F03" for f in collect_prefilter_candidates(project))
    assert nominated is not flagged


@pytest.mark.parametrize(
    ("texts", "expected"),
    [
        (["The isotope is heavy.", "We add isotope labels later."], {"s1"}),
        (["We add isotope labels later.", "We add isotope tags too."], set()),
        (["The isotope is heavy.", "The isotope carries isotope labels."], set()),
    ],
)
def test_s15_when_the_phrase_contains_the_term(texts: list[str], expected: set[str]) -> None:
    sentences = [
        _sentence(f"s{i}", text, to="parent" if i == 0 else f"s{i - 1}")
        for i, text in enumerate(texts)
    ]
    entry = GlossaryEntry(
        term="isotope",
        definition="A variant of an element.",
        not_the_same_as=["isotope labels", "isotope tags"],
    )
    document = _document([_section("sec", [_paragraph("p", sentences)])])
    assert _nodes_with("S15", Project(document=document, glossary=[entry])) == expected


def test_s15_skips_a_term_that_contains_the_phrase() -> None:
    entry = GlossaryEntry(
        term="isotope composition", definition="Natural spread.", not_the_same_as=["isotope"]
    )
    project = _one_sentence("It predicts isotope composition.")
    project.glossary = [entry]
    assert _nodes_with("S15", project) == set()


def test_l01_link_to_another_level() -> None:
    first = _paragraph(
        "p",
        [
            _sentence("s0", "It starts here."),
            _sentence("s1", "It links to its paragraph.", to="p"),
            _sentence("s2", "It links to its section.", to="sec"),
            _sentence("s3", "It links to a sentence.", to="s2"),
            _sentence("s4", "It also links to a paragraph.", to="s3", also=[_link("p")]),
        ],
    )
    second = _paragraph(
        "q",
        [_sentence("t0", "It starts again."), _sentence("t1", "It looks back.", to="s0")],
        to="p",
    )
    nested = [
        _section("sub-a", [_paragraph("pa", [_sentence("a0", "It nests.")])]),
        _section("sub-b", [_paragraph("pb", [_sentence("b0", "It nests again.")])], to="sec"),
    ]
    project = Project(document=_document([_section("sec", [first, second], sections=nested)]))
    assert _nodes_with("L01", project) == {"s1", "s2", "s4", "sub-b"}


def test_l01_standalone_section_file(tmp_path: Path) -> None:
    init_project(tmp_path / "paper", schema_name="joss-paper")
    paper = load_project(tmp_path / "paper")
    assert len(paper.document.sections) > 1
    for path in paper.section_paths.values():
        assert _nodes_with("L01", load_project(path)) == set()

    only_section = paper.document.sections[1]
    paper.document.sections = [only_section]
    assert _nodes_with("L01", paper) == {only_section.id}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("It cuts cost by 50% in R&D #1 for a_b.", r"It cuts cost by 50\% in R\&D \#1 for a\_b."),
        (r"It is 50\% of \autoref{fig:a_b} \& more.", r"It is 50\% of \autoref{fig:a_b} \& more."),
        ("Let $x_1$ and \\(y_2\\) be 5%.", "Let $x_1$ and \\(y_2\\) be 5\\%."),
        (
            "See [@a_b] at https://x.org/a_b#c now_then.",
            "See [@a_b] at https://x.org/a\\_b\\#c now\\_then.",
        ),
        ("See https://x.org/a%20b?c=1&d=2 for it.", r"See https://x.org/a\%20b?c=1\&d=2 for it."),
        (r"See \url{https://x.org/a%20b_c} for it.", r"See \url{https://x.org/a%20b_c} for it."),
        (r"It is \textbf{50% off} here.", r"It is \textbf{50\% off} here."),
        ("It costs $5 or 50% of $10.", r"It costs $5 or 50\% of $10."),
        (
            r"A \href{https://x.org/a%20b_{c}}{link_{a}} is 5%.",
            r"A \href{https://x.org/a%20b_{c}}{link\_{a}} is 5\%.",
        ),
        (
            r"The \href{https://x.org/a%20b}{50% \textbf{R&D}, 5\% and $x_1$} cut stays.",
            r"The \href{https://x.org/a%20b}{50\% \textbf{R\&D}, 5\% and $x_1$} cut stays.",
        ),
        (r"A \textcolor{red}{50% cut} here.", r"A \textcolor{red}{50\% cut} here."),
        (r"See \hyperref[sec:a_b]{the 50% cut}.", r"See \hyperref[sec:a_b]{the 50\% cut}."),
    ],
)
def test_latex_escapes_prose(text: str, expected: str) -> None:
    section = _section("sec", [_paragraph("p", [_sentence("s0", text)])], heading=text)
    raw = Paragraph(id="raw", claim="Raw text.", link=_link("p"), text=text)
    section.paragraphs.append(raw)
    rendered = render_latex(_document([section]))
    lines = rendered.text.splitlines()
    assert lines.count(expected) == 2
    assert f"\\section{{{expected}}}" in lines
    span = next(s for s in rendered.sourcemap.spans if s.node_id == "s0")
    assert span.end_col == len(expected)


TYPST_CASES = [
    ("The interval [0, 1) is half open.", r"The interval \[0, 1) is half open."),
    ("The interval (0, 1] is half open.", r"The interval (0, 1\] is half open."),
    ("Use a // b for floor.", r"Use a \/\/ b for floor."),
    ("Open with /* and close.", r"Open with \/\* and close."),
    ("See https://x.org/a//b and [a note].", "See https://x.org/a//b and [a note]."),
    ("Let $[0, 1)$ and `a[0 // b` stay.", "Let $[0, 1)$ and `a[0 // b` stay."),
    (r"It is \[ escaped.", r"It is \[ escaped."),
    ('A #link("https://x.org/[")[site] stays.', 'A #link("https://x.org/[")[site] stays.'),
]


@pytest.mark.parametrize(("text", "expected"), TYPST_CASES)
def test_typst_escapes_prose(text: str, expected: str) -> None:
    section = _section("sec", [_paragraph("p", [_sentence("s0", text)])], heading=text)
    section.paragraphs.append(Paragraph(id="raw", claim="Raw.", link=_link("p"), text=text))
    lines = render_typst(_document([section])).text.splitlines()
    assert f"= {expected}" in lines
    assert sum(line.endswith(f"[{expected}])") for line in lines) == 2


@pytest.mark.skipif(shutil.which("typst") is None, reason="typst is not installed")
def test_typst_output_compiles(tmp_path: Path) -> None:
    sections = [
        _section(
            f"sec{i}", [_paragraph(f"p{i}", [_sentence(f"s{i}", text)])], heading=text, to="parent"
        )
        for i, (text, _) in enumerate(TYPST_CASES)
    ]
    source = tmp_path / "paper.typ"
    source.write_text(render_typst(_document(sections)).text, encoding="utf-8")
    result = subprocess.run(
        ["typst", "compile", str(source)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def _two_section_project() -> Project:
    alpha = _section(
        "alpha",
        [
            _paragraph("a1", [_sentence("a1s", "One."), _sentence("a1t", "Two.", to="a1s")]),
            _paragraph("a2", [_sentence("a2s", "Three.")], to="a1"),
        ],
    )
    beta = _section("beta", [_paragraph("b1", [_sentence("b1s", "Four.")])], to="alpha")
    return Project(document=_document([alpha, beta], frontmatter={"tags": ["Python"]}))


def test_diff_reports_reordered_and_moved_nodes() -> None:
    before, after = _two_section_project(), _two_section_project()
    alpha, beta = after.document.sections
    after.document.sections = [beta, alpha]
    beta.paragraphs.append(alpha.paragraphs.pop())
    alpha.paragraphs[0].sentences.reverse()
    after.document.frontmatter = {"tags": ["Rust"]}

    diff = diff_projects(before, after)
    changed = {c.node_id: c.fields_changed for c in diff.all_changes}
    assert changed == {
        "doc": {
            "order.sections": (["alpha", "beta"], ["beta", "alpha"]),
            "frontmatter": ({"tags": ["Python"]}, {"tags": ["Rust"]}),
        },
        "a1": {"order.sentences": (["a1s", "a1t"], ["a1t", "a1s"])},
        "a2": {"parent": ("alpha", "beta")},
    }
    text = format_diff(diff)
    assert "Prose-Only" not in text
    assert "  + order.sections: [beta, alpha]" in text
    assert "  + parent: beta" in text


def test_diff_does_not_report_siblings_of_an_inserted_node() -> None:
    before, after = _two_section_project(), _two_section_project()
    after.document.sections[0].paragraphs.insert(0, _paragraph("a0", [_sentence("a0s", "Zero.")]))
    after.document.id = "renamed"
    diff = diff_projects(before, after)
    assert {(c.node_id, c.change_type) for c in diff.all_changes} == {
        ("a0", "added"),
        ("a0s", "added"),
    }
