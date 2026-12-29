"""LaTeX renderer with % sowhat:node:<id> markers and source map."""

from __future__ import annotations

import re

from sowhat.model import Document, Paragraph, ParagraphKind, Section
from sowhat.render.markdown import RenderedOutput
from sowhat.render.sourcemap import SourceMap, SourceSpan

# Markup that must reach LaTeX unchanged, then the characters to escape in the prose around it.
# Text-style commands keep only their name, so the prose in their argument is still escaped.
# Links and colored text also keep the argument before the prose.
_PROSE_TOKEN_RE = re.compile(
    r"""(?P<keep>
        \\begin\{(?P<env>[^}]+)\}.*?\\end\{(?P=env)\}
        | \\\(.*?\\\) | \\\[.*?\\\]
        | \\verb\*?(?P<delim>[^\sA-Za-z*]).*?(?P=delim)
        | \\(?:emph|footnote|underline|text(?:bf|it|tt|sc|sf|rm|superscript|subscript))(?=\{)
        | \\(?:href(?:\[[^\]]*\])?|textcolor(?:\[[^\]]*\])?)
          \{(?:[^{}\\]|\\.|\{(?:[^{}\\]|\\.)*\})*\}(?=\{)
        | \\hyperref\[[^\]]*\](?=\{)
        | \\[A-Za-z@]+\*?(?:\[[^\]]*\]|\{(?:[^{}\\]|\\.|\{(?:[^{}\\]|\\.)*\})*\})*
        | \\.
        | \$\$.+?\$\$ | \$(?=\S)(?:\\.|[^$\\])+?(?<=\S)\$(?!\d)
        | \[@[^\]]+\] | (?<!\w)@\w[\w:.-]*
    ) | [%&#_]""",
    re.VERBOSE | re.DOTALL,
)


def _escape_prose(text: str) -> str:
    """Escape %, &, #, and _ outside commands, math, and citations."""
    return _PROSE_TOKEN_RE.sub(lambda m: m[0] if m["keep"] else f"\\{m[0]}", text)


def _normalize_sentence(text: str) -> str:
    """Collapse internal line wraps in a single sentence to single spaces."""
    return " ".join(text.strip().split())


def _heading_command(depth: int) -> str:
    if depth <= 1:
        return r"\section"
    if depth == 2:
        return r"\subsection"
    if depth == 3:
        return r"\subsubsection"
    return r"\paragraph"


def render_latex(
    document: Document,
    *,
    include_planned: bool = False,
    base_heading_level: int = 1,
) -> RenderedOutput:
    """Render a Document to LaTeX with % sowhat:node:<id> markers and a source map."""
    lines: list[str] = []
    spans: list[SourceSpan] = []

    def _render_paragraph(paragraph: Paragraph) -> None:
        if paragraph.kind != ParagraphKind.PROSE:
            body = (paragraph.content or "").rstrip("\n")
            if not body:
                if include_planned:
                    body = f"% PLANNED [{paragraph.id}]: {paragraph.claim}"
                else:
                    return
            p_start = len(lines) + 1
            lines.append(f"% sowhat:node:{paragraph.id}")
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
            raw = _escape_prose(paragraph.text.strip())
            if not raw:
                return
            p_start = len(lines) + 1
            lines.append(f"% sowhat:node:{paragraph.id}")
            lines.extend(raw.splitlines())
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
                rendered_sentences.append((sent.id, _escape_prose(_normalize_sentence(sent.text))))
            elif include_planned:
                rendered_sentences.append((sent.id, f"% PLANNED: {sent.claim}"))

        if not rendered_sentences:
            return

        p_start = len(lines) + 1
        lines.append(f"% sowhat:node:{paragraph.id}")
        for sent_id, sent_text in rendered_sentences:
            lines.append(f"% sowhat:node:{sent_id}")
            text_line = len(lines) + 1
            lines.append(sent_text)
            spans.append(
                SourceSpan(
                    node_id=sent_id,
                    level="sentence",
                    start_line=text_line,
                    end_line=text_line,
                    start_col=1,
                    end_col=len(sent_text),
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
        cmd = _heading_command(depth)
        lines.append(f"% sowhat:node:{section.id}")
        lines.append(f"{cmd}{{{_escape_prose(section.heading)}}}")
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
    return RenderedOutput(text=text, sourcemap=SourceMap(format="latex", spans=spans))
