"""Link graph exporters: Mermaid flowchart, Graphviz DOT, and Argdown."""

from __future__ import annotations

import re
from dataclasses import dataclass

from sowhat.model import Document, Link, Paragraph, Relation, Section, Sentence

_LEVEL_ORDER: dict[str, int] = {"section": 1, "paragraph": 2, "sentence": 3}

_ARGDOWN_SUPPORT_RELS: frozenset[Relation] = frozenset({Relation.SUPPORTS, Relation.RESULTS})
_ARGDOWN_ATTACK_RELS: frozenset[Relation] = frozenset({Relation.CONTRASTS, Relation.LIMITS})


@dataclass(frozen=True, slots=True)
class _GraphNode:
    id: str
    level: str
    claim: str
    parent_id: str | None
    link: Link | None
    also: tuple[Link, ...] = ()


def _collect_nodes(document: Document, level: str) -> list[_GraphNode]:
    if level not in _LEVEL_ORDER:
        raise ValueError(f"Invalid level {level!r}: choose 'section', 'paragraph', or 'sentence'.")
    max_depth = _LEVEL_ORDER[level]

    nodes: list[_GraphNode] = [
        _GraphNode(
            id=document.id,
            level="document",
            claim=document.takeaway,
            parent_id=None,
            link=None,
        )
    ]

    def _visit_sentence(sent: Sentence, parent_id: str) -> None:
        nodes.append(
            _GraphNode(
                id=sent.id,
                level="sentence",
                claim=sent.claim,
                parent_id=parent_id,
                link=sent.link,
                also=tuple(sent.also),
            )
        )

    def _visit_paragraph(para: Paragraph, parent_id: str) -> None:
        nodes.append(
            _GraphNode(
                id=para.id,
                level="paragraph",
                claim=para.claim,
                parent_id=parent_id,
                link=para.link,
                also=tuple(para.also),
            )
        )
        if max_depth >= _LEVEL_ORDER["sentence"]:
            for sent in para.sentences:
                _visit_sentence(sent, para.id)

    def _visit_section(sec: Section, parent_id: str) -> None:
        nodes.append(
            _GraphNode(
                id=sec.id,
                level="section",
                claim=sec.claim,
                parent_id=parent_id,
                link=sec.link,
                also=tuple(sec.also),
            )
        )
        if max_depth >= _LEVEL_ORDER["paragraph"]:
            for para in sec.paragraphs:
                _visit_paragraph(para, sec.id)
        for sub in sec.sections:
            _visit_section(sub, sec.id)

    for sec in document.sections:
        _visit_section(sec, document.id)

    return nodes


def _resolve_target(link: Link, parent_id: str | None) -> str:
    if link.to == "parent" and parent_id is not None:
        return parent_id
    return link.to


def _truncate(text: str, limit: int = 72) -> str:
    collapsed = " ".join(text.strip().split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 3].rstrip() + "..."


def _mermaid_id(node_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", node_id)


def _mermaid_label(node: _GraphNode) -> str:
    raw = f"{node.id}: {_truncate(node.claim)}"
    return raw.replace('"', "'")


def export_mermaid(document: Document, *, level: str = "sentence") -> str:
    """Export the document's claim-and-link graph as a Mermaid flowchart TD."""
    nodes = _collect_nodes(document, level)
    lines: list[str] = ["flowchart TD"]

    for node in nodes:
        mid = _mermaid_id(node.id)
        label = _mermaid_label(node)
        lines.append(f'    {mid}["{label}"]')

    for node in nodes:
        dst = _mermaid_id(node.id)
        if node.link is not None:
            src = _mermaid_id(_resolve_target(node.link, node.parent_id))
            lines.append(f"    {src} -->|{node.link.rel.value}| {dst}")
        for extra in node.also:
            src = _mermaid_id(_resolve_target(extra, node.parent_id))
            lines.append(f"    {src} -.->|{extra.rel.value}| {dst}")

    return "\n".join(lines) + "\n"


def _dot_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def export_dot(document: Document, *, level: str = "sentence") -> str:
    """Export the document's claim-and-link graph as a Graphviz DOT digraph."""
    nodes = _collect_nodes(document, level)
    lines: list[str] = [
        "digraph sowhat {",
        "    rankdir=TB;",
        '    node [shape=box, fontname="Helvetica"];',
    ]

    for node in nodes:
        label = _dot_escape(f"{node.id}\n{_truncate(node.claim)}")
        lines.append(f'    "{_dot_escape(node.id)}" [label="{label}"];')

    for node in nodes:
        dst = _dot_escape(node.id)
        if node.link is not None:
            src = _dot_escape(_resolve_target(node.link, node.parent_id))
            lines.append(f'    "{src}" -> "{dst}" [label="{node.link.rel.value}"];')
        for extra in node.also:
            src = _dot_escape(_resolve_target(extra, node.parent_id))
            lines.append(f'    "{src}" -> "{dst}" [label="{extra.rel.value}", style=dashed];')

    lines.append("}")
    return "\n".join(lines) + "\n"


def export_argdown(document: Document) -> str:
    """Export claims and supports/contrasts/results/limits links as an Argdown map."""
    lines: list[str] = [
        f"// Argdown argument map for {document.id}",
        f"[{document.id}]: {' '.join(document.takeaway.strip().split())}",
    ]

    def _emit_relations(node_id: str, parent_id: str, primary: Link, also: list[Link]) -> None:
        for link in [primary, *also]:
            target = _resolve_target(link, parent_id)
            if link.rel in _ARGDOWN_SUPPORT_RELS:
                lines.append(f"  +> [{target}] // {link.rel.value}: {link.why}")
            elif link.rel in _ARGDOWN_ATTACK_RELS:
                lines.append(f"  -> [{target}] // {link.rel.value}: {link.why}")

    def _visit_section(sec: Section, parent_id: str, depth: int) -> None:
        hashes = "#" * min(depth, 6)
        lines.append("")
        lines.append(f"{hashes} {sec.heading}")
        lines.append("")
        lines.append(f"[{sec.id}]: {' '.join(sec.claim.strip().split())}")
        _emit_relations(sec.id, parent_id, sec.link, sec.also)

        for para in sec.paragraphs:
            lines.append("")
            lines.append(f"[{para.id}]: {' '.join(para.claim.strip().split())}")
            _emit_relations(para.id, sec.id, para.link, para.also)
            for sent in para.sentences:
                lines.append("")
                lines.append(f"[{sent.id}]: {' '.join(sent.claim.strip().split())}")
                _emit_relations(sent.id, para.id, sent.link, sent.also)

        for sub in sec.sections:
            _visit_section(sub, sec.id, depth + 1)

    for sec in document.sections:
        _visit_section(sec, document.id, 1)

    return "\n".join(lines) + "\n"
