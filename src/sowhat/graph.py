"""Document node graph, sibling lookup, reach distance, and link adjacency."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from sowhat.model import WEAK_RELATIONS, Document, Link, Paragraph, Relation, Section, Sentence

NodeLevel = Literal["section", "paragraph", "sentence"]


@dataclass(slots=True)
class NodeEntry:
    """Indexed node in a DocumentGraph."""

    id: str
    level: NodeLevel
    node: Section | Paragraph | Sentence
    parent_id: str
    section_id: str
    paragraph_id: str | None
    index_in_parent: int
    sentence_index_in_doc: int | None = None
    top_section_id: str = ""
    order_index: int = 0


@dataclass(slots=True)
class WeakRun:
    """Contiguous run of sibling nodes linked by weak relations."""

    container_id: str
    level: NodeLevel
    entries: list[NodeEntry]


class DocumentGraph:
    """Indexed structural and link graph built from a Document."""

    def __init__(self, document: Document) -> None:
        self.document = document
        self.entries: list[NodeEntry] = []
        self.by_id: dict[str, NodeEntry] = {}
        self.duplicate_entries: list[NodeEntry] = []
        self.duplicate_ids: list[str] = []
        self.sections: list[NodeEntry] = []
        self.top_sections: list[NodeEntry] = []
        self.paragraphs: list[NodeEntry] = []
        self.sentences: list[NodeEntry] = []

        self._children: dict[tuple[str, NodeLevel], list[NodeEntry]] = defaultdict(list)
        self._containers_order: list[tuple[str, NodeLevel]] = []
        self.outgoing: dict[str, list[tuple[str, Link]]] = defaultdict(list)
        self.incoming: dict[str, list[tuple[str, Link]]] = defaultdict(list)

        self._build()

    @classmethod
    def from_document(cls, document: Document) -> DocumentGraph:
        """Build a DocumentGraph from a Document."""
        return cls(document)

    def _register(self, entry: NodeEntry) -> None:
        entry.order_index = len(self.entries)
        self.entries.append(entry)

        key = (entry.parent_id, entry.level)
        if key not in self._children:
            self._containers_order.append(key)
        self._children[key].append(entry)

        if entry.id in self.by_id:
            self.duplicate_entries.append(entry)
            if entry.id not in self.duplicate_ids:
                self.duplicate_ids.append(entry.id)
        else:
            self.by_id[entry.id] = entry

        if entry.level == "section":
            self.sections.append(entry)
        elif entry.level == "paragraph":
            self.paragraphs.append(entry)
        elif entry.level == "sentence":
            self.sentences.append(entry)

    def _build(self) -> None:
        sentence_counter = 0

        def _visit_section(
            section: Section,
            parent_id: str,
            index_in_parent: int,
            top_section_id: str,
        ) -> None:
            nonlocal sentence_counter
            sec_entry = NodeEntry(
                id=section.id,
                level="section",
                node=section,
                parent_id=parent_id,
                section_id=section.id,
                paragraph_id=None,
                index_in_parent=index_in_parent,
                sentence_index_in_doc=None,
                top_section_id=top_section_id,
            )
            self._register(sec_entry)
            if parent_id == self.document.id:
                self.top_sections.append(sec_entry)

            for p_idx, para in enumerate(section.paragraphs):
                para_entry = NodeEntry(
                    id=para.id,
                    level="paragraph",
                    node=para,
                    parent_id=section.id,
                    section_id=section.id,
                    paragraph_id=para.id,
                    index_in_parent=p_idx,
                    sentence_index_in_doc=None,
                    top_section_id=top_section_id,
                )
                self._register(para_entry)

                for s_idx, sent in enumerate(para.sentences):
                    sent_entry = NodeEntry(
                        id=sent.id,
                        level="sentence",
                        node=sent,
                        parent_id=para.id,
                        section_id=section.id,
                        paragraph_id=para.id,
                        index_in_parent=s_idx,
                        sentence_index_in_doc=sentence_counter,
                        top_section_id=top_section_id,
                    )
                    sentence_counter += 1
                    self._register(sent_entry)

            for sub_idx, sub in enumerate(section.sections):
                _visit_section(
                    sub,
                    parent_id=section.id,
                    index_in_parent=sub_idx,
                    top_section_id=top_section_id,
                )

        for idx, sec in enumerate(self.document.sections):
            _visit_section(
                sec,
                parent_id=self.document.id,
                index_in_parent=idx,
                top_section_id=sec.id,
            )

        # Build link adjacency (primary + also)
        for entry in self.entries:
            links: list[Link] = [entry.node.link, *entry.node.also]
            for lk in links:
                target_id = entry.parent_id if lk.to == "parent" else lk.to
                self.outgoing[entry.id].append((target_id, lk))
                self.incoming[target_id].append((entry.id, lk))

    def get(self, node_id: str) -> NodeEntry | None:
        """Return the NodeEntry for node_id, or None if not found."""
        return self.by_id.get(node_id)

    def sentence_index(self, node_id: str) -> int | None:
        """Return 0-based document sentence index if node_id is a sentence, else None."""
        entry = self.by_id.get(node_id)
        return entry.sentence_index_in_doc if entry is not None else None

    def children_of(self, parent_id: str, level: NodeLevel) -> list[NodeEntry]:
        """Return ordered child entries of a given level inside parent_id."""
        return list(self._children.get((parent_id, level), ()))

    def siblings_of(self, entry_or_id: NodeEntry | str) -> list[NodeEntry]:
        """Return ordered siblings (including the node itself) in the same container."""
        entry = self.by_id.get(entry_or_id) if isinstance(entry_or_id, str) else entry_or_id
        if entry is None:
            return []
        return self.children_of(entry.parent_id, entry.level)

    def containers(self) -> list[tuple[str, NodeLevel, list[NodeEntry]]]:
        """Return all sibling containers as (parent_id, level, ordered_entries)."""
        return [
            (parent_id, level, list(self._children[(parent_id, level)]))
            for parent_id, level in self._containers_order
        ]

    def reach_distance(self, entry: NodeEntry, target_id: str) -> int | None:
        """Return sibling distance from entry back to target_id in the same container.

        Positive value means target is an earlier sibling (1 = immediately preceding).
        Zero or negative means self or later sibling. None means target is not a sibling.
        """
        if target_id == "parent":
            return None
        siblings = self._children.get((entry.parent_id, entry.level), ())
        for sib in siblings:
            if sib.id == target_id:
                return entry.index_in_parent - sib.index_in_parent
        return None

    def weak_runs(
        self,
        *,
        min_length: int = 1,
        relations: frozenset[Relation] = WEAK_RELATIONS,
    ) -> list[WeakRun]:
        """Return maximal contiguous runs of sibling nodes with primary link.rel in relations."""
        runs: list[WeakRun] = []
        for parent_id, level, siblings in self.containers():
            current: list[NodeEntry] = []
            for entry in siblings:
                if entry.node.link.rel in relations:
                    current.append(entry)
                else:
                    if len(current) >= min_length:
                        runs.append(WeakRun(container_id=parent_id, level=level, entries=current))
                    current = []
            if len(current) >= min_length:
                runs.append(WeakRun(container_id=parent_id, level=level, entries=current))
        return runs
