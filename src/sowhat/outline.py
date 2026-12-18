"""Human review outline: claims and links without prose."""

from __future__ import annotations

from typing import Literal

from sowhat.model import Document, Link, Paragraph, Section, Sentence

OutlineLevel = Literal["section", "paragraph", "sentence"]
_LEVEL_ORDER: dict[OutlineLevel, int] = {"section": 1, "paragraph": 2, "sentence": 3}


def _fmt_link(link: Link) -> str:
    return f"{link.rel.value} -> {link.to} | {link.why}"


def render_outline(document: Document, *, level: OutlineLevel = "sentence") -> str:
    """Render claims and links of a Document for rapid human review."""
    max_depth = _LEVEL_ORDER[level]
    lines: list[str] = []

    title = document.title or document.id
    schema_tag = f" [schema: {document.schema_name}]" if document.schema_name else ""
    lines.append(f"DOCUMENT: {title}{schema_tag}")
    lines.append(f"  audience: {document.audience}")
    lines.append(f"  takeaway: {document.takeaway}")
    if document.budget:
        parts = []
        if document.budget.min_words is not None:
            parts.append(f"min={document.budget.min_words}")
        if document.budget.max_words is not None:
            parts.append(f"max={document.budget.max_words}")
        lines.append(f"  budget:   {', '.join(parts)} words")

    def _emit_sentence(sent: Sentence, indent: str) -> None:
        status = f" [{sent.status.value}]" if sent.status else ""
        lines.append(f"{indent}- {sent.id}{status}")
        lines.append(f"{indent}  claim: {sent.claim}")
        lines.append(f"{indent}  adds:  {sent.adds}")
        lines.append(f"{indent}  link:  {_fmt_link(sent.link)}")
        for extra in sent.also:
            lines.append(f"{indent}  also:  {_fmt_link(extra)}")
        meta: list[str] = []
        if sent.facts:
            meta.append(f"facts=[{', '.join(sent.facts)}]")
        if sent.cites:
            meta.append(f"cites=[{', '.join(sent.cites)}]")
        if sent.defines:
            meta.append(f"defines=[{', '.join(sent.defines)}]")
        if meta:
            lines.append(f"{indent}  refs:  {' '.join(meta)}")

    def _emit_paragraph(para: Paragraph, indent: str) -> None:
        tags: list[str] = []
        if para.role:
            tags.append(f"role={para.role}")
        if para.kind.value != "prose":
            tags.append(f"kind={para.kind.value}")
        if para.status:
            tags.append(para.status.value)
        tag_str = f" [{', '.join(tags)}]" if tags else ""
        lines.append(f"{indent}* {para.id}{tag_str}")
        lines.append(f"{indent}  claim: {para.claim}")
        lines.append(f"{indent}  link:  {_fmt_link(para.link)}")
        for extra in para.also:
            lines.append(f"{indent}  also:  {_fmt_link(extra)}")
        if max_depth >= _LEVEL_ORDER["sentence"]:
            for sent in para.sentences:
                _emit_sentence(sent, indent + "  ")

    def _emit_section(sec: Section, depth: int) -> None:
        indent = "  " * depth
        lines.append("")
        status = f" [{sec.status.value}]" if sec.status else ""
        lines.append(f"{indent}## {sec.heading} ({sec.id}){status}")
        lines.append(f"{indent}   claim: {sec.claim}")
        lines.append(f"{indent}   link:  {_fmt_link(sec.link)}")
        for extra in sec.also:
            lines.append(f"{indent}   also:  {_fmt_link(extra)}")
        if max_depth >= _LEVEL_ORDER["paragraph"]:
            for para in sec.paragraphs:
                _emit_paragraph(para, indent + "  ")
        for sub in sec.sections:
            _emit_section(sub, depth + 1)

    for section in document.sections:
        _emit_section(section, 0)

    return "\n".join(lines) + "\n"
