"""Markdown renderer with optional semantic line breaks (--sembr) and source map."""

from __future__ import annotations

from dataclasses import dataclass

from sowhat.load import dumps_yaml_rt
from sowhat.model import Document, Paragraph, ParagraphKind, Section
from sowhat.render.sourcemap import SourceMap, SourceSpan


@dataclass(slots=True)
class RenderedOutput:
    text: str
    sourcemap: SourceMap


def _normalize_sentence(text: str) -> str:
    """Collapse internal line wraps in a single sentence to single spaces."""
    return " ".join(text.strip().split())


def render_markdown(
    document: Document,
    *,
    sembr: bool = False,
    include_planned: bool = False,
    base_heading_level: int = 1,
) -> RenderedOutput:
    """Render a Document to Markdown and produce a line/column source map."""
    lines: list[str] = []
    spans: list[SourceSpan] = []

    if document.frontmatter:
        fm_yaml = dumps_yaml_rt(document.frontmatter).rstrip("\n")
        lines.append("---")
        lines.extend(fm_yaml.splitlines())
        lines.append("---")
        lines.append("")

    def _render_paragraph(paragraph: Paragraph) -> None:
        if paragraph.kind != ParagraphKind.PROSE:
            body = (paragraph.content or "").rstrip("\n")
            if not body:
                if include_planned:
                    body = f"<!-- PLANNED [{paragraph.id}]: {paragraph.claim} -->"
                else:
                    return
            p_start = len(lines) + 1
            body_lines = body.splitlines()
            lines.extend(body_lines)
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
            raw = paragraph.text.strip()
            if not raw:
                return
            p_start = len(lines) + 1
            body_lines = raw.splitlines()
            lines.extend(body_lines)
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

        rendered_sentences: list[tuple[str, str]] = []
        for sent in paragraph.sentences:
            if sent.text and sent.text.strip():
                rendered_sentences.append((sent.id, _normalize_sentence(sent.text)))
            elif include_planned:
                rendered_sentences.append((sent.id, f"[PLANNED: {sent.claim}]"))

        if not rendered_sentences:
            return

        p_start = len(lines) + 1
        if sembr:
            for sent_id, sent_text in rendered_sentences:
                line_no = len(lines) + 1
                lines.append(sent_text)
                spans.append(
                    SourceSpan(
                        node_id=sent_id,
                        level="sentence",
                        start_line=line_no,
                        end_line=line_no,
                        start_col=1,
                        end_col=len(sent_text),
                    )
                )
            p_end = len(lines)
        else:
            line_no = len(lines) + 1
            parts: list[str] = []
            col = 1
            for idx, (sent_id, sent_text) in enumerate(rendered_sentences):
                if idx > 0:
                    parts.append(" ")
                    col += 1
                start_col = col
                parts.append(sent_text)
                end_col = start_col + len(sent_text) - 1
                col = end_col + 1
                spans.append(
                    SourceSpan(
                        node_id=sent_id,
                        level="sentence",
                        start_line=line_no,
                        end_line=line_no,
                        start_col=start_col,
                        end_col=end_col,
                    )
                )
            lines.append("".join(parts))
            p_end = line_no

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
        hashes = "#" * min(depth, 6)
        lines.append(f"{hashes} {section.heading}")
        lines.append("")

        first_block = True
        for paragraph in section.paragraphs:
            before = len(lines)
            if not first_block:
                lines.append("")
            _render_paragraph(paragraph)
            if len(lines) == before + (0 if first_block else 1):
                # Paragraph produced nothing; roll back blank separator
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

    # Trim trailing blank lines, always end with single newline if non-empty
    while lines and lines[-1] == "":
        lines.pop()

    text = ("\n".join(lines) + "\n") if lines else ""
    return RenderedOutput(text=text, sourcemap=SourceMap(format="markdown", spans=spans))
