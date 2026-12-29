"""Semantic diff of sowhat projects by stable node ID."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from sowhat.model import Document, Link, NodeBase, Paragraph, Project, Section, Sentence

ChangeType = Literal["added", "removed", "modified"]
_NodeMap = dict[str, tuple[NodeBase, str]]
_PROSE_ONLY_FIELDS: frozenset[str] = frozenset({"text", "content"})
_CHILD_FIELDS = ("sections", "paragraphs", "sentences")


@dataclass
class NodeChange:
    """A single node-level change between two project snapshots."""

    node_id: str
    level: str
    change_type: ChangeType
    fields_changed: dict[str, tuple[Any, Any]] = field(default_factory=dict)

    @property
    def is_prose_only(self) -> bool:
        """True if this modification only touched prose text/content (no claim/link/metadata change)."""
        return (
            self.change_type == "modified"
            and bool(self.fields_changed)
            and set(self.fields_changed) <= _PROSE_ONLY_FIELDS
        )


@dataclass
class DocumentDiff:
    """Structured diff grouped by hierarchy level."""

    document_changes: list[NodeChange] = field(default_factory=list)
    section_changes: list[NodeChange] = field(default_factory=list)
    paragraph_changes: list[NodeChange] = field(default_factory=list)
    sentence_changes: list[NodeChange] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (
            self.document_changes
            or self.section_changes
            or self.paragraph_changes
            or self.sentence_changes
        )

    @property
    def all_changes(self) -> list[NodeChange]:
        return [
            *self.document_changes,
            *self.section_changes,
            *self.paragraph_changes,
            *self.sentence_changes,
        ]


def _serialize_also(also: list[Link]) -> list[dict[str, str]]:
    return [{"to": lk.to, "rel": lk.rel.value, "why": lk.why} for lk in also]


def _serialize_budget(budget: Any) -> dict[str, int] | None:
    if budget is None:
        return None
    return budget.model_dump(mode="json", exclude_none=True)


def _node_snapshot(node: NodeBase, parent: str) -> dict[str, Any]:
    snap: dict[str, Any] = {
        "parent": parent,
        "claim": node.claim,
        "link.to": node.link.to,
        "link.rel": node.link.rel.value,
        "link.why": node.link.why,
        "also": _serialize_also(node.also),
        "status": node.status.value if node.status is not None else None,
    }
    if isinstance(node, Section):
        snap["heading"] = node.heading
        snap["budget"] = _serialize_budget(node.budget)
    elif isinstance(node, Paragraph):
        snap["role"] = node.role
        snap["kind"] = node.kind.value
        snap["budget"] = _serialize_budget(node.budget)
        snap["text"] = node.text
        snap["content"] = node.content
    elif isinstance(node, Sentence):
        snap["adds"] = node.adds
        snap["facts"] = list(node.facts)
        snap["cites"] = list(node.cites)
        snap["defines"] = list(node.defines)
        snap["text"] = node.text
    return snap


def _document_snapshot(doc: Document) -> dict[str, Any]:
    return {
        "title": doc.title,
        "schema": doc.schema_name,
        "audience": doc.audience,
        "takeaway": doc.takeaway,
        "budget": _serialize_budget(doc.budget),
        "bibliography": doc.bibliography,
        "exemplar": doc.exemplar,
        "frontmatter": doc.frontmatter,
    }


def _order_changes(
    node_a: Document | NodeBase, node_b: Document | NodeBase
) -> dict[str, tuple[list[str], list[str]]]:
    """Return old and new order for children that both versions share but arrange differently."""
    changes: dict[str, tuple[list[str], list[str]]] = {}
    for name in _CHILD_FIELDS:
        ids_a = [child.id for child in getattr(node_a, name, [])]
        ids_b = [child.id for child in getattr(node_b, name, [])]
        old = [i for i in ids_a if i in ids_b]
        new = [i for i in ids_b if i in ids_a]
        if old != new:
            changes[f"order.{name}"] = (old, new)
    return changes


def _collect_nodes(
    doc: Document,
) -> tuple[_NodeMap, _NodeMap, _NodeMap]:
    """Map section, paragraph, and sentence IDs to each node and its parent ID."""
    sections: _NodeMap = {}
    paragraphs: _NodeMap = {}
    sentences: _NodeMap = {}

    def _walk(sec: Section, parent: str) -> None:
        sections[sec.id] = (sec, parent)
        for para in sec.paragraphs:
            paragraphs[para.id] = (para, sec.id)
            for sent in para.sentences:
                sentences[sent.id] = (sent, para.id)
        for sub in sec.sections:
            _walk(sub, sec.id)

    for top_sec in doc.sections:
        _walk(top_sec, "document")

    return sections, paragraphs, sentences


def _non_empty_value(val: Any) -> bool:
    if val is None:
        return False
    return not (isinstance(val, (list, dict, str)) and len(val) == 0)


def _diff_node_maps(
    map_a: _NodeMap,
    map_b: _NodeMap,
    *,
    level: str,
) -> list[NodeChange]:
    changes: list[NodeChange] = []

    for node_id, (node_a, parent_a) in map_a.items():
        if node_id not in map_b:
            snap_a = _node_snapshot(node_a, parent_a)
            fields = {k: (v, None) for k, v in snap_a.items() if _non_empty_value(v)}
            changes.append(
                NodeChange(
                    node_id=node_id,
                    level=level,
                    change_type="removed",
                    fields_changed=fields,
                )
            )
            continue

        node_b, parent_b = map_b[node_id]
        snap_a = _node_snapshot(node_a, parent_a)
        snap_b = _node_snapshot(node_b, parent_b)
        changed: dict[str, tuple[Any, Any]] = {}
        for key in snap_a:
            if snap_a[key] != snap_b[key]:
                changed[key] = (snap_a[key], snap_b[key])
        changed.update(_order_changes(node_a, node_b))
        if changed:
            changes.append(
                NodeChange(
                    node_id=node_id,
                    level=level,
                    change_type="modified",
                    fields_changed=changed,
                )
            )

    for node_id, (node_b, parent_b) in map_b.items():
        if node_id not in map_a:
            snap_b = _node_snapshot(node_b, parent_b)
            fields = {k: (None, v) for k, v in snap_b.items() if _non_empty_value(v)}
            changes.append(
                NodeChange(
                    node_id=node_id,
                    level=level,
                    change_type="added",
                    fields_changed=fields,
                )
            )

    return changes


def diff_projects(proj_a: Project, proj_b: Project) -> DocumentDiff:
    """Compare two loaded Projects by stable node ID across all hierarchy levels."""
    doc_changes: list[NodeChange] = []
    snap_doc_a = _document_snapshot(proj_a.document)
    snap_doc_b = _document_snapshot(proj_b.document)
    doc_fields = {
        k: (snap_doc_a[k], snap_doc_b[k]) for k in snap_doc_a if snap_doc_a[k] != snap_doc_b[k]
    }
    doc_fields.update(_order_changes(proj_a.document, proj_b.document))
    if doc_fields:
        doc_changes.append(
            NodeChange(
                node_id=proj_b.document.id,
                level="document",
                change_type="modified",
                fields_changed=doc_fields,
            )
        )

    sec_a, para_a, sent_a = _collect_nodes(proj_a.document)
    sec_b, para_b, sent_b = _collect_nodes(proj_b.document)

    return DocumentDiff(
        document_changes=doc_changes,
        section_changes=_diff_node_maps(sec_a, sec_b, level="section"),
        paragraph_changes=_diff_node_maps(para_a, para_b, level="paragraph"),
        sentence_changes=_diff_node_maps(sent_a, sent_b, level="sentence"),
    )


def _fmt_value(val: Any) -> str:
    if isinstance(val, list):
        if val and isinstance(val[0], dict):
            parts = [f"{item['rel']} -> {item['to']} ({item['why']})" for item in val]
            return "[" + "; ".join(parts) + "]"
        return "[" + ", ".join(str(x) for x in val) + "]"
    if isinstance(val, dict):
        return "{" + ", ".join(f"{k}: {v}" for k, v in val.items()) + "}"
    if isinstance(val, str):
        return " ".join(val.split())
    return str(val)


def _format_change_block(change: NodeChange) -> list[str]:
    symbol = {"added": "+", "removed": "-", "modified": "~"}[change.change_type]
    tag = "prose-only" if change.is_prose_only else change.change_type
    lines = [f"{symbol} [{change.level}] {change.node_id} ({tag})"]

    # Order structural/intent fields first, prose fields last
    ordered_keys = sorted(
        change.fields_changed.keys(),
        key=lambda k: (1 if k in _PROSE_ONLY_FIELDS else 0, k),
    )

    for key in ordered_keys:
        old_val, new_val = change.fields_changed[key]
        if change.change_type == "added":
            lines.append(f"  + {key}: {_fmt_value(new_val)}")
        elif change.change_type == "removed":
            lines.append(f"  - {key}: {_fmt_value(old_val)}")
        else:
            if old_val is not None:
                lines.append(f"  - {key}: {_fmt_value(old_val)}")
            if new_val is not None:
                lines.append(f"  + {key}: {_fmt_value(new_val)}")

    return lines


def format_diff(diff: DocumentDiff) -> str:
    """Format a DocumentDiff as a readable git-like diff separating claims/links from prose edits."""
    if diff.is_empty:
        return "No changes.\n"

    structural: list[NodeChange] = []
    prose_only: list[NodeChange] = []

    for change in diff.all_changes:
        if change.is_prose_only:
            prose_only.append(change)
        else:
            structural.append(change)

    lines: list[str] = []

    if structural:
        lines.append("=== Claims, Links & Structure ===")
        for change in structural:
            lines.extend(_format_change_block(change))
            lines.append("")

    if prose_only:
        lines.append("=== Prose-Only Edits (Claims & Links Unchanged) ===")
        for change in prose_only:
            lines.extend(_format_change_block(change))
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"
