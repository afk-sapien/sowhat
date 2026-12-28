"""Revision brief generator and last-report persistence for authoring agents."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from sowhat.faults import CATALOG, Severity
from sowhat.model import Document, NodeBase, Paragraph, Project, Section, Sentence
from sowhat.report import Finding, Report

LAST_REPORT_RELPATH = Path(".sowhat") / "last_report.json"

_SEVERITY_RANK: dict[Severity, int] = {
    Severity.ERROR: 0,
    Severity.WARN: 1,
    Severity.INFO: 2,
}

_TIER_TITLES: dict[int, str] = {
    1: "Priority 1: Fact Errors & Missing Links (Fix First)",
    2: "Priority 2: Structural & Claim Faults",
    3: "Priority 3: Prose, Surface & Style Faults",
}

_TIER_GUIDANCE: dict[int, str] = {
    1: (
        "Verify against `facts.yaml` and citations before changing prose. "
        "For missing links (L01), restore an explicit primary link with a substantive `why`."
    ),
    2: (
        "Rebuild the node's `claim`, `adds`, and `link` first so the argument structure holds, "
        "then rewrite `text` to match the updated claim."
    ),
    3: (
        "Refine the prose without altering the node's declared `claim` or breaking its links. "
        "Skip any item already eliminated by Priority 1-2 rewrites."
    ),
}


@dataclass(frozen=True, slots=True)
class _IndexedNode:
    node_id: str
    level: str
    order: int
    node: NodeBase


@dataclass(frozen=True, slots=True)
class _DependentRef:
    dependent_id: str
    level: str
    rel: str
    via_also: bool


def fault_priority(code: str) -> int:
    """Return revision priority tier (1 = highest, 3 = lowest) for a fault code.

    Tier 1: Fact errors (F*) and missing links (L01).
    Tier 2: Structural & claim faults (D*, X*, P*, L* except L01, S03, S04).
    Tier 3: Prose, surface & style faults (remaining S*, Y*).
    """
    normalized = code.strip().upper()
    if normalized.startswith("F") or normalized == "L01":
        return 1
    if normalized.startswith(("D", "X", "P", "L")) or normalized in ("S03", "S04"):
        return 2
    return 3


def _index_document(
    document: Document,
) -> tuple[dict[str, _IndexedNode], dict[str, list[_DependentRef]]]:
    """Index all document nodes in traversal order and map each node ID to its later dependents."""
    nodes_by_id: dict[str, _IndexedNode] = {}
    ordered_nodes: list[_IndexedNode] = []

    def _add(node: NodeBase, level: str) -> None:
        idx = _IndexedNode(node_id=node.id, level=level, order=len(ordered_nodes), node=node)
        nodes_by_id[node.id] = idx
        ordered_nodes.append(idx)

    def _walk_section(section: Section) -> None:
        _add(section, "section")
        for para in section.paragraphs:
            _add(para, "paragraph")
            for sent in para.sentences:
                _add(sent, "sentence")
        for sub in section.sections:
            _walk_section(sub)

    for sec in document.sections:
        _walk_section(sec)

    dependents: dict[str, list[_DependentRef]] = {}
    seen_edges: set[tuple[str, str, str, bool]] = set()

    for indexed in ordered_nodes:
        node = indexed.node
        links = [(node.link, False), *((extra, True) for extra in node.also)]
        for link, via_also in links:
            target_id = link.to
            if target_id == "parent":
                continue
            target_indexed = nodes_by_id.get(target_id)
            if target_indexed is not None and indexed.order <= target_indexed.order:
                continue
            edge_key = (target_id, indexed.node_id, link.rel.value, via_also)
            if edge_key in seen_edges:
                continue
            seen_edges.add(edge_key)
            dependents.setdefault(target_id, []).append(
                _DependentRef(
                    dependent_id=indexed.node_id,
                    level=indexed.level,
                    rel=link.rel.value,
                    via_also=via_also,
                )
            )

    return nodes_by_id, dependents


def find_dependents(project: Project, node_id: str) -> list[str]:
    """Return IDs of later nodes whose `link.to` or `also[].to` references `node_id`."""
    _, dependents = _index_document(project.document)
    seen: list[str] = []
    for ref in dependents.get(node_id, []):
        if ref.dependent_id not in seen:
            seen.append(ref.dependent_id)
    return seen


def _node_snippet(indexed: _IndexedNode) -> list[str]:
    node = indexed.node
    lines = [
        f"  - Node: `{node.id}` ({indexed.level})",
        f"  - Current claim: {node.claim}",
        f"  - Current link: `{node.link.rel.value} -> {node.link.to}` ({node.link.why})",
    ]
    if isinstance(node, (Sentence, Paragraph)) and node.text:
        snippet = " ".join(node.text.split())
        if len(snippet) > 160:
            snippet = snippet[:157] + "..."
        lines.append(f"  - Current text: {snippet}")
    return lines


def generate_brief(report: Report, project: Project) -> str:
    """Turn active (non-waived) findings into prioritized revision instructions for an agent."""
    active = report.active_findings
    waived_count = len(report.findings) - len(active)
    nodes_by_id, dependents_map = _index_document(project.document)

    title = project.document.title or project.document.id
    lines: list[str] = [
        f"# Revision Brief: {title}",
        "",
        "## Authoring Rules (Read Before Editing)",
        "- **Rebuild claim first, then text:** When fixing a claim or structural fault, update `claim`, `adds`, and `link` before rewriting `text`.",
        "- **Claim faults outrank text faults:** Work strictly in priority order (Priority 1 -> Priority 2 -> Priority 3); fixing higher tiers often eliminates downstream prose faults.",
        "- **Never edit `waivers.yaml` or `verified.yaml`:** Both files are human-only. Do not add waivers or forge verification hashes.",
        "- **Never weaken a claim silently:** Do not hedge or narrow a claim just to clear a check without explicitly noting the scope change for human review.",
        "- **Rebuild after a second rejection:** If the same paragraph is rejected twice, do not patch the last flagged sentence. Rebuild the paragraph's claims from scratch, then write new `text`.",
        "- **Re-check dependents after every edit:** Whenever you revise a node, inspect every later node that links to it (`link.to` or `also[].to`) to ensure its relation and `why` still hold.",
        "",
    ]

    if not active:
        summary = "No active findings to address."
        if waived_count:
            summary += f" ({waived_count} waived finding(s) omitted.)"
        lines.append(summary)
        return "\n".join(lines) + "\n"

    summary_line = f"Active findings: {len(active)}"
    if waived_count:
        summary_line += f" ({waived_count} waived finding(s) omitted)"
    lines.append(summary_line)
    lines.append("")

    def _sort_key(f: Finding) -> tuple[int, int, int, str, str]:
        tier = fault_priority(f.code)
        sev = _SEVERITY_RANK.get(f.severity, 9)
        order = nodes_by_id[f.node].order if f.node in nodes_by_id else 10**9
        return (tier, sev, order, f.code.upper(), f.node)

    sorted_findings = sorted(active, key=_sort_key)

    for tier in (1, 2, 3):
        tier_items = [f for f in sorted_findings if fault_priority(f.code) == tier]
        if not tier_items:
            continue

        lines.append(f"## {_TIER_TITLES[tier]}")
        lines.append(f"_{_TIER_GUIDANCE[tier]}_")
        lines.append("")

        for idx, finding in enumerate(tier_items, start=1):
            code = finding.code.upper()
            spec = CATALOG.get(code)
            fault_label = f"{code} ({spec.name})" if spec is not None else code
            lines.append(
                f"{idx}. **{fault_label}** [{finding.severity.value.upper()}] on `{finding.node}` "
                f"(source: `{finding.source}`)"
            )
            lines.append(f"  - Problem: {finding.message}")
            if spec is not None:
                lines.append(f"  - Rule: {spec.definition}")
            if finding.evidence:
                lines.append(f"  - Evidence: {'; '.join(finding.evidence)}")

            indexed = nodes_by_id.get(finding.node)
            if indexed is not None:
                lines.extend(_node_snippet(indexed))

            dep_refs = dependents_map.get(finding.node, [])
            if dep_refs:
                dep_desc = ", ".join(
                    f"`{d.dependent_id}` ({d.rel}{' via also' if d.via_also else ''})"
                    for d in dep_refs
                )
                lines.append(
                    f"  - **Blast radius — re-check dependent nodes after revising:** {dep_desc}"
                )
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def save_last_report(root_dir: Path, report: Report) -> Path:
    """Persist a Report to `<root_dir>/.sowhat/last_report.json`."""
    out_path = Path(root_dir) / LAST_REPORT_RELPATH
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report.to_json() + "\n", encoding="utf-8")
    return out_path


def load_last_report(root_dir: Path) -> Report:
    """Load the persisted Report from `<root_dir>/.sowhat/last_report.json`."""
    in_path = Path(root_dir) / LAST_REPORT_RELPATH
    if not in_path.exists():
        raise FileNotFoundError(f"No saved report found at {in_path}")
    raw = json.loads(in_path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return Report(findings=[Finding.model_validate(item) for item in raw])
    if isinstance(raw, dict):
        return Report.model_validate(raw)
    raise ValueError(f"Unexpected JSON structure in {in_path}")
