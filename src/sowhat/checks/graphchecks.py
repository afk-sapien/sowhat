"""Graph-level deterministic checks: L05, L11, P05, and X02."""

from __future__ import annotations

from sowhat.config import SowhatConfig
from sowhat.graph import DocumentGraph, NodeEntry
from sowhat.model import WEAK_RELATIONS, Paragraph, Project, Relation, Section
from sowhat.report import Finding

STRONG_RELATIONS: frozenset[Relation] = frozenset(
    {
        Relation.RAISES,
        Relation.ANSWERS,
        Relation.SUPPORTS,
        Relation.EXEMPLIFIES,
        Relation.RESULTS,
        Relation.CONTRASTS,
        Relation.LIMITS,
    }
)


def _make_finding(
    code: str,
    node: str,
    message: str,
    config: SowhatConfig,
    *,
    evidence: list[str] | None = None,
    sentence: int | None = None,
) -> Finding:
    return Finding(
        code=code,
        node=node,
        severity=config.severity_for(code),
        message=message,
        evidence=evidence or [],
        source="deterministic:graph",
        sentence=sentence,
    )


def _node_has_relation(entry: NodeEntry, rel: Relation) -> bool:
    if entry.node.link.rel == rel:
        return True
    return any(lk.rel == rel for lk in entry.node.also)


def _raise_is_answered(entry: NodeEntry, graph: DocumentGraph) -> bool:
    """Check whether a `raises` node is answered by a later sibling or following paragraph/section."""
    siblings = graph.siblings_of(entry)
    for later in siblings[entry.index_in_parent + 1 :]:
        if _node_has_relation(later, Relation.ANSWERS):
            return True

    if entry.level == "sentence" and entry.paragraph_id is not None:
        para_entry = graph.get(entry.paragraph_id)
        if para_entry is not None:
            para_siblings = graph.siblings_of(para_entry)
            for next_para in para_siblings[para_entry.index_in_parent + 1 :]:
                if _node_has_relation(next_para, Relation.ANSWERS):
                    return True
                if isinstance(next_para.node, Paragraph):
                    for sent in next_para.node.sentences:
                        sent_entry = graph.get(sent.id)
                        if sent_entry is not None and _node_has_relation(
                            sent_entry, Relation.ANSWERS
                        ):
                            return True
                    # Only inspect the immediately following paragraph unless it directly answers
                    break

    if entry.level in ("sentence", "paragraph"):
        sec_entry = graph.get(entry.section_id)
        if sec_entry is not None:
            sec_siblings = graph.siblings_of(sec_entry)
            for later_sec in sec_siblings[sec_entry.index_in_parent + 1 :]:
                if _node_has_relation(later_sec, Relation.ANSWERS):
                    return True

    return False


def _is_todo_link(why: str) -> bool:
    return why.strip().upper().startswith("TODO")


def _max_continues_run(entries: list[NodeEntry]) -> list[NodeEntry]:
    best: list[NodeEntry] = []
    current: list[NodeEntry] = []
    for entry in entries:
        if entry.node.link.rel == Relation.CONTINUES and not _is_todo_link(entry.node.link.why):
            current.append(entry)
            if len(current) > len(best):
                best = list(current)
        else:
            current = []
    return best


def check_graph(
    project: Project,
    graph: DocumentGraph,
    config: SowhatConfig,
) -> list[Finding]:
    """Run L05, L11, P05, and X02 deterministic graph checks."""
    del project  # graph already holds the document structure
    findings: list[Finding] = []

    # L05: unanswered-raise
    for entry in graph.entries:
        if _node_has_relation(entry, Relation.RAISES) and not _raise_is_answered(entry, graph):
            findings.append(
                _make_finding(
                    "L05",
                    entry.id,
                    f"Node {entry.id!r} links with 'raises' but no later node answers it.",
                    config,
                    evidence=["rel=raises", f"to={entry.node.link.to}"],
                    sentence=entry.sentence_index_in_doc,
                )
            )

    # L11: weak-chain (> config.max_weak_chain consecutive weak relations in a container)
    for run in graph.weak_runs(min_length=config.max_weak_chain + 1):
        annotated = [e for e in run.entries if not _is_todo_link(e.node.link.why)]
        if len(annotated) <= config.max_weak_chain:
            continue
        target = annotated[-1]
        findings.append(
            _make_finding(
                "L11",
                target.id,
                f"Chain of {len(annotated)} consecutive weak relations in {run.container_id!r} "
                f"(max {config.max_weak_chain}).",
                config,
                evidence=[e.id for e in annotated],
                sentence=target.sentence_index_in_doc,
            )
        )

    # P05: mode-switch (argument starts with strong relation(s) then drops to >=2 trailing weak)
    for para_entry in graph.paragraphs:
        if not isinstance(para_entry.node, Paragraph):
            continue
        sents = para_entry.node.sentences
        if len(sents) < 4:
            continue
        last_strong_idx = -1
        for idx, sent in enumerate(sents):
            if sent.link.rel in STRONG_RELATIONS:
                last_strong_idx = idx
        if last_strong_idx < 0:
            continue
        trailing = sents[last_strong_idx + 1 :]
        if (
            len(trailing) >= 2
            and all(s.link.rel in WEAK_RELATIONS for s in trailing)
            and not all(_is_todo_link(s.link.why) for s in trailing)
        ):
            findings.append(
                _make_finding(
                    "P05",
                    para_entry.id,
                    f"Paragraph {para_entry.id!r} switches from argument to a trailing chain of "
                    f"{len(trailing)} weak relations ({', '.join(s.link.rel.value for s in trailing)}).",
                    config,
                    evidence=[s.id for s in trailing],
                )
            )

    # X02: feature-tour (>= feature_tour_min_run consecutive continues paragraphs or subsections)
    for sec_entry in graph.sections:
        if not isinstance(sec_entry.node, Section):
            continue
        para_run = _max_continues_run(graph.children_of(sec_entry.id, "paragraph"))
        sub_run = _max_continues_run(graph.children_of(sec_entry.id, "section"))
        longest = sub_run if len(sub_run) >= len(para_run) else para_run
        if len(longest) >= config.feature_tour_min_run:
            child_kind = "subsections" if longest is sub_run else "paragraphs"
            findings.append(
                _make_finding(
                    "X02",
                    sec_entry.id,
                    f"Section {sec_entry.id!r} has {len(longest)} consecutive {child_kind} "
                    "linked by 'continues' (feature tour).",
                    config,
                    evidence=[e.id for e in longest],
                )
            )

    return findings
