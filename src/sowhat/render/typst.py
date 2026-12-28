"""Typst renderer with #sowhat-node metadata wrappers and source map."""

from __future__ import annotations

import re

from sowhat.model import Document, Paragraph, ParagraphKind, Section
from sowhat.render.markdown import RenderedOutput
from sowhat.render.sourcemap import SourceMap, SourceSpan

TYPST_PREAMBLE = (
    "#let sowhat-node(id, claim, rel, body) = "
    "[#metadata((id: id, claim: claim, rel: rel)) <sowhat-node>#body]"
)


# Markup that must reach Typst unchanged, then comment openers and brackets in the prose around it
_PROSE_TOKEN_RE = re.compile(
    r"""(?P<keep>
        \\. | `{3,}.*?`{3,} | `[^`]*` | \$(?:\\.|[^$\\])*\$
        | https?://[^\s\[\]]+
        | \#[A-Za-z_][\w.-]*
          (?:\((?:"(?:\\.|[^"\\])*"|[^()"]|\((?:"(?:\\.|[^"\\])*"|[^()"])*\))*\))?
    ) | (?P<comment>//|/\*) | (?P<bracket>[\[\]])""",
    re.VERBOSE | re.DOTALL,
)


def _escape_prose(text: str) -> str:
    """Escape comment openers and unmatched square brackets outside markup, math, and URLs."""
    escaped: set[int] = set()
    opened: list[int] = []
    for match in _PROSE_TOKEN_RE.finditer(text):
        if match["comment"]:
            escaped.update((match.start(), match.start() + 1))
        elif match["bracket"] == "[":
            opened.append(match.start())
        elif match["bracket"] and opened:
            opened.pop()
        elif match["bracket"]:
            escaped.add(match.start())
    escaped.update(opened)
    return "".join(f"\\{ch}" if i in escaped else ch for i, ch in enumerate(text))


def _escape_typst_string(value: str) -> str:
    """Escape a Python string for use inside Typst double quotes."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def _normalize_sentence(text: str) -> str:
    """Collapse internal line wraps in a single sentence to single spaces."""
    return " ".join(text.strip().split())


def _format_node_call(node_id: str, claim: str, rel: str, body: str) -> str:
    esc_id = _escape_typst_string(node_id)
    esc_claim = _escape_typst_string(claim)
    esc_rel = _escape_typst_string(rel)
    return f'#sowhat-node("{esc_id}", "{esc_claim}", "{esc_rel}", [{_escape_prose(body)}])'


def render_typst(
    document: Document,
    *,
    include_planned: bool = False,
    base_heading_level: int = 1,
) -> RenderedOutput:
    """Render a Document to Typst (.typ) with #sowhat-node introspection wrappers."""
    lines: list[str] = [TYPST_PREAMBLE]
    spans: list[SourceSpan] = []

    if document.title:
        lines.append(f'#set document(title: "{_escape_typst_string(document.title)}")')

    def _render_paragraph(paragraph: Paragraph) -> None:
        if paragraph.kind != ParagraphKind.PROSE:
            body = (paragraph.content or "").rstrip("\n")
            if not body:
                if include_planned:
                    body = f"// PLANNED [{paragraph.id}]: {paragraph.claim}"
                else:
                    return
            p_start = len(lines) + 1
            lines.append(f"// sowhat:node:{paragraph.id} ({paragraph.kind.value})")
            lines.extend(body.splitlines())
            p_end = len(lines)
            spans.append(
                SourceSpan(
                    node_id=paragraph.id,
                    level="paragraph",
                    start_line=p_start,
                    end_line=p_end,
                )
            )
            return

        if paragraph.text is not None:
            raw = _normalize_sentence(paragraph.text)
            if not raw:
                return
            line_no = len(lines) + 1
            rendered_line = _format_node_call(
                paragraph.id, paragraph.claim, paragraph.link.rel.value, raw
            )
            lines.append(rendered_line)
            spans.append(
                SourceSpan(
                    node_id=paragraph.id,
                    level="paragraph",
                    start_line=line_no,
                    end_line=line_no,
                    start_col=1,
                    end_col=len(rendered_line),
                )
            )
            return

        rendered_sentences: list[tuple[str, str, str, str]] = []
        for sent in paragraph.sentences:
            if sent.text and sent.text.strip():
                rendered_sentences.append(
                    (sent.id, sent.claim, sent.link.rel.value, _normalize_sentence(sent.text))
                )
            elif include_planned:
                rendered_sentences.append(
                    (sent.id, sent.claim, sent.link.rel.value, f"[PLANNED: {sent.claim}]")
                )

        if not rendered_sentences:
            return

        p_start = len(lines) + 1
        for sent_id, sent_claim, sent_rel, sent_body in rendered_sentences:
            line_no = len(lines) + 1
            rendered_line = _format_node_call(sent_id, sent_claim, sent_rel, sent_body)
            lines.append(rendered_line)
            spans.append(
                SourceSpan(
                    node_id=sent_id,
                    level="sentence",
                    start_line=line_no,
                    end_line=line_no,
                    start_col=1,
                    end_col=len(rendered_line),
                )
            )
        p_end = len(lines)

        spans.append(
            SourceSpan(
                node_id=paragraph.id,
                level="paragraph",
                start_line=p_start,
                end_line=p_end,
            )
        )

    def _render_section(section: Section, depth: int) -> None:
        if lines and lines[-1] != "":
            lines.append("")
        sec_start = len(lines) + 1
        equals = "=" * max(depth, 1)
        lines.append(f"{equals} {_escape_prose(section.heading)}")
        lines.append("")

        first_block = True
        for paragraph in section.paragraphs:
            before = len(lines)
            if not first_block:
                lines.append("")
            _render_paragraph(paragraph)
            if len(lines) == before + (0 if first_block else 1):
                if not first_block and lines and lines[-1] == "":
                    lines.pop()
            else:
                first_block = False

        for sub in section.sections:
            _render_section(sub, depth + 1)

        sec_end = len(lines)
        spans.append(
            SourceSpan(
                node_id=section.id,
                level="section",
                start_line=sec_start,
                end_line=sec_end,
            )
        )

    for section in document.sections:
        _render_section(section, base_heading_level)

    while lines and lines[-1] == "":
        lines.pop()

    text = ("\n".join(lines) + "\n") if lines else ""
    return RenderedOutput(text=text, sourcemap=SourceMap(format="typst", spans=spans))
