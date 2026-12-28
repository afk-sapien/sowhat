"""Tests for how project files are created, imported, saved, and configured."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from sowhat.annotate import apply_annotations
from sowhat.checks import run_deterministic_checks
from sowhat.cli import app
from sowhat.config import load_config
from sowhat.importer import import_markdown, import_markdown_to_dir
from sowhat.load import load_project, load_section, load_section_rt, save_section
from sowhat.model import ParagraphKind
from sowhat.render.markdown import render_markdown
from sowhat.scaffold import init_project

LEDGERS = ("facts.yaml", "glossary.yaml", "waivers.yaml", "verified.yaml", "sowhat.toml")

COMMENTED_SECTION = """\
# top of file
id: s
heading: H   # heading note
claim: C.
link: {to: parent, rel: opens, why: w}   # link note
# before paragraphs
paragraphs:
  - id: p1
    kind: prose   # kind note
    claim: C.
    link: {to: parent, rel: opens, why: w}
    # before sentences
    sentences:
      - id: s1
        text: >-
          Hello there.
        # after text
        claim: "C."
        adds: A.
        link: {to: parent, rel: opens, why: w}
      # before s2
      - id: s2
        text: Two.
        claim: C.
        adds: A.
        link:
          to: s1   # to note
          rel: supports
          why: w
        also:
          # also note
          - {to: s1, rel: supports, why: w}
        facts: [f1]   # facts note
        # after facts
        cites:
          - k1   # k1 note
          - k2
      # before s3

      - id: s3
        text: Three.
        claim: C.
        adds: A.
        link: {to: s1, rel: supports, why: w}
        facts: []   # no facts yet
# end of file
"""

INLINE_DOC = """\
id: d
audience: Readers.
takeaway: T.
# section order matters
sections:
  - id: s
    heading: H
    claim: TODO
    link: {to: parent, rel: opens, why: w}
    # keep this note
    paragraphs:
      - id: p
        claim: TODO
        link: {to: parent, rel: opens, why: w}
        text: Hello there.
"""


def _import(tmp_path: Path, markdown: str) -> Path:
    md_path = tmp_path / "draft.md"
    md_path.write_text(markdown, encoding="utf-8")
    return import_markdown_to_dir(md_path, tmp_path / "out").parent


def _snapshot(directory: Path) -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in directory.iterdir()}


# --- init ---


def test_init_refuses_to_overwrite_a_project(tmp_path: Path) -> None:
    init_project(tmp_path)
    (tmp_path / "facts.yaml").write_text("- {id: f1, statement: S., source: x}\n")
    before = _snapshot(tmp_path)

    with pytest.raises(FileExistsError, match=r"doc\.yaml"):
        init_project(tmp_path, schema_name="none")
    assert _snapshot(tmp_path) == before


def test_init_refuses_when_only_a_section_file_exists(tmp_path: Path) -> None:
    (tmp_path / "introduction.yaml").write_text("mine\n")
    with pytest.raises(FileExistsError, match=r"introduction\.yaml"):
        init_project(tmp_path, schema_name="none")
    assert _snapshot(tmp_path) == {"introduction.yaml": "mine\n"}


def test_init_keeps_existing_ledgers_unless_forced(tmp_path: Path) -> None:
    for name in LEDGERS:
        (tmp_path / name).write_text("# mine\n")

    init_project(tmp_path, schema_name="none")
    assert all((tmp_path / name).read_text() == "# mine\n" for name in LEDGERS)

    init_project(tmp_path, schema_name="none", force=True)
    assert all((tmp_path / name).read_text() != "# mine\n" for name in LEDGERS)


# --- section filenames ---


@pytest.mark.parametrize("heading", ["Doc", "Facts", "Glossary", "Waivers", "Verified"])
def test_import_section_named_like_a_project_file(tmp_path: Path, heading: str) -> None:
    out = _import(tmp_path, f"# Intro\n\nFirst one.\n\n# {heading}\n\nSecond one.\n")
    project = load_project(out)
    assert [s.heading for s in project.document.sections] == ["Intro", heading]
    assert (out / "intro.yaml").exists()
    assert "Second one." in render_markdown(project.document).text


def test_init_section_named_like_a_project_file(tmp_path: Path) -> None:
    schema = tmp_path / "custom.yaml"
    schema.write_text("name: custom\nsections:\n  - {heading: Glossary, required: true}\n")
    out = init_project(tmp_path / "paper", schema_name=str(schema))
    assert [s.heading for s in load_project(out).document.sections] == ["Glossary"]


# --- saving ---


@pytest.mark.parametrize("indent", ["    ", "\t"])
def test_import_keeps_long_indented_code_lines(tmp_path: Path, indent: str) -> None:
    line = f'{indent}x = "{"word " * 40}"'
    markdown = f"# A\n\n```python\ndef f():\n{line}\n\n{indent}return x\n```\n"
    assert render_markdown(load_project(_import(tmp_path, markdown)).document).text == markdown


def test_save_keeps_long_indented_lines_in_raw_text(tmp_path: Path) -> None:
    path = tmp_path / "s.yaml"
    path.write_text(COMMENTED_SECTION)
    section = load_section(path)
    section.paragraphs[0].sentences = []
    section.paragraphs[0].text = "Intro:\n    " + "word " * 40 + "end"
    save_section(section, path)
    assert load_section(path) == section


def test_noop_save_leaves_the_file_unchanged(tmp_path: Path) -> None:
    path = tmp_path / "s.yaml"
    path.write_text(COMMENTED_SECTION)
    section, rt = load_section_rt(path)
    save_section(section, path, existing_rt=rt)
    assert path.read_text() == COMMENTED_SECTION


def test_edited_save_keeps_every_comment(tmp_path: Path) -> None:
    path = tmp_path / "s.yaml"
    path.write_text(COMMENTED_SECTION)
    section, rt = load_section_rt(path)
    first, second, _ = section.paragraphs[0].sentences
    first.text = "A new opening."
    first.link.why = "New reason."
    second.link.why = "Another reason."
    second.facts.append("f2")
    second.cites.insert(0, "k0")
    save_section(section, path, existing_rt=rt)

    assert load_section(path) == section
    saved = path.read_text()
    comments = [ln.split("#")[1] for ln in COMMENTED_SECTION.splitlines() if "#" in ln]
    assert [ln.split("#")[1] for ln in saved.splitlines() if "#" in ln] == comments


# --- annotate ---


def test_annotate_saves_inline_sections(tmp_path: Path) -> None:
    doc = tmp_path / "doc.yaml"
    doc.write_text(INLINE_DOC)
    annotations = {
        "document": {"takeaway": "New takeaway."},
        "nodes": {"s": {"claim": "Section claim."}, "p": {"claim": "Paragraph claim."}},
    }
    assert apply_annotations(load_project(tmp_path), annotations) == 2

    expected = INLINE_DOC.replace("takeaway: T.", "takeaway: New takeaway.")
    expected = expected.replace("TODO", "Section claim.", 1).replace("TODO", "Paragraph claim.")
    assert doc.read_text() == expected


def test_annotate_keeps_folded_code_in_inline_sections(tmp_path: Path) -> None:
    code = "        content: >-\n          def f():\n              x = '" + "word " * 40 + "'\n"
    text = INLINE_DOC.replace("        text: Hello there.\n", f"        kind: code\n{code}")
    (tmp_path / "doc.yaml").write_text(text)
    before = load_project(tmp_path).document.sections
    apply_annotations(load_project(tmp_path), {"nodes": {}, "document": {"audience": "New."}})
    after = load_project(tmp_path).document
    assert (after.audience, after.sections) == ("New.", before)


def test_annotate_raises_when_a_section_cannot_be_saved(tmp_path: Path) -> None:
    doc = tmp_path / "other.yaml"
    doc.write_text(INLINE_DOC)
    with pytest.raises(ValueError, match="'s'"):
        apply_annotations(load_project(doc), {"nodes": {"s": {"claim": "New."}}})


# --- Markdown blocks ---


@pytest.mark.parametrize(
    "block",
    [
        "> quote one\n> quote two",
        "> quote one\nlazy line",
        "    x = 1\n\n    y = 2",
        "\tx = 1\n\ty = 2",
        "<div align='center'>\n<p>Hello there.</p>\n</div>",
        "<!-- note one\n\n# not a heading\n\nnote two -->",
        "<pre>\na\n\n# b\n</pre>",
        '[a]: https://x.org\n[b]: <https://y.org> "Title"',
    ],
)
def test_import_keeps_block_verbatim(tmp_path: Path, block: str) -> None:
    markdown = f"# A\n\nBefore it.\n\n{block}\n\nAfter it.\n"
    document = load_project(_import(tmp_path, markdown)).document
    assert [p.kind for p in document.sections[0].paragraphs] == [
        ParagraphKind.PROSE,
        ParagraphKind.CODE,
        ParagraphKind.PROSE,
    ]
    assert render_markdown(document).text == markdown


def test_import_keeps_indented_list_continuation_as_list() -> None:
    document = import_markdown("# A\n\n- item\n\n    more\n    text\n")
    paragraphs = document.sections[0].paragraphs
    assert [p.kind for p in paragraphs] == [ParagraphKind.LIST, ParagraphKind.LIST]
    assert paragraphs[1].content == "    more\n    text"


def test_import_reads_underlined_headings() -> None:
    document = import_markdown(
        "Title\n=====\n\nIntro text.\n\nSub\ntitle\n---\n\nBody text.\n\n---\n\n- item\n---\n"
    )
    assert [s.heading for s in document.sections] == ["Title"]
    assert [s.heading for s in document.sections[0].sections] == ["Sub title"]


@pytest.mark.parametrize(
    "prose",
    [
        "<b>Bold</b> text opens this\nparagraph.",
        "See <https://x.org> for\nmore.",
        "[Note]: this line is\nordinary prose.",
    ],
)
def test_import_still_reads_prose_with_inline_markup(prose: str) -> None:
    paragraphs = import_markdown(f"# A\n\n{prose}\n").sections[0].paragraphs
    assert [p.kind for p in paragraphs] == [ParagraphKind.PROSE]


# --- config ---


def test_banned_punctuation_in_the_generated_config_takes_effect(tmp_path: Path) -> None:
    generated = (init_project(tmp_path / "paper") / "sowhat.toml").read_text()
    out = _import(tmp_path, "# A\n\nOne thing \N{EM DASH} and another.\n")
    (out / "sowhat.toml").write_text(generated.replace("= []", '= ["em-dash"]'))
    assert load_config(out).banned_punctuation == ["em-dash"]
    findings = run_deterministic_checks(load_project(out), only={"Y02"}).findings
    assert [f.code for f in findings] == ["Y02"]


def test_config_rejects_an_unknown_table(tmp_path: Path) -> None:
    (tmp_path / "sowhat.toml").write_text("[stlye]\nbanned_punctuation = []\n")
    with pytest.raises(ValueError, match="stlye"):
        load_config(tmp_path)


def _blocks(markdown: str) -> list[tuple[ParagraphKind, str]]:
    return [
        (
            p.kind,
            p.content if p.content is not None else " ".join(s.text or "" for s in p.sentences),
        )
        for section in import_markdown(markdown).sections
        for p in section.paragraphs
    ]


def test_wrapped_line_that_starts_with_a_number_stays_in_its_sentence() -> None:
    text = "The survey ended in\n2019. The next one starts in 2027."
    assert _blocks(f"# Survey\n\n{text}") == [(ParagraphKind.PROSE, " ".join(text.split()))]


def test_numbered_list_that_starts_with_one_can_follow_prose() -> None:
    assert _blocks("# Steps\n\nDo this:\n1. Read.\n2. Write.") == [
        (ParagraphKind.PROSE, "Do this:"),
        (ParagraphKind.LIST, "1. Read.\n2. Write."),
    ]


@pytest.mark.parametrize("line", ["---", "***", "* * *", "_ _ _"])
def test_thematic_break_is_not_prose(line: str) -> None:
    assert _blocks(f"# A\n\nOne.\n\n{line}\n\nTwo.") == [
        (ParagraphKind.PROSE, "One."),
        (ParagraphKind.CODE, line),
        (ParagraphKind.PROSE, "Two."),
    ]


def test_import_keeps_an_existing_project_unless_forced(tmp_path: Path) -> None:
    source = tmp_path / "new.md"
    source.write_text("# Summary\n\nThe new text.\n", encoding="utf-8")
    out = tmp_path / "paper"
    import_markdown_to_dir(source, out)
    (out / "summary.yaml").write_text("edited by the author", encoding="utf-8")

    result = CliRunner().invoke(app, ["import", str(source), "--out", str(out)])
    assert result.exit_code == 1
    assert (out / "summary.yaml").read_text(encoding="utf-8") == "edited by the author"

    result = CliRunner().invoke(app, ["import", str(source), "--out", str(out), "--force"])
    assert result.exit_code == 0
    assert "The new text." in (out / "summary.yaml").read_text(encoding="utf-8")
