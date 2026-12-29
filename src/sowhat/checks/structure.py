"""Structural, link-integrity, reach, audience/takeaway, and document-schema checks."""

from __future__ import annotations

from sowhat.config import SowhatConfig
from sowhat.graph import DocumentGraph, NodeEntry
from sowhat.model import Project
from sowhat.report import Finding
from sowhat.schemas.loader import load_schema

_PLACEHOLDER_VALUES = frozenset({"unspecified", "tbd", "todo", "none", "n/a"})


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
        source="deterministic:structure",
        sentence=sentence,
    )


def _standalone_section_id(project: Project) -> str | None:
    """Return the root section ID when load_project wrapped a single section file."""
    doc = project.document
    if len(doc.sections) != 1:
        return None
    section = doc.sections[0]
    wrapped = (f"doc-{section.id}", "unspecified", section.claim)
    return section.id if (doc.id, doc.audience, doc.takeaway) == wrapped else None


def _check_link_target(
    entry: NodeEntry,
    target_id: str,
    *,
    is_primary: bool,
    graph: DocumentGraph,
    config: SowhatConfig,
    findings: list[Finding],
) -> None:
    if target_id == "parent":
        if is_primary and entry.index_in_parent > 0:
            findings.append(
                _make_finding(
                    "L01",
                    entry.id,
                    f"Non-opening {entry.level} links to 'parent' instead of an earlier sibling.",
                    config,
                    evidence=[f"index={entry.index_in_parent}", "to=parent"],
                    sentence=entry.sentence_index_in_doc,
                )
            )
        return

    if is_primary and entry.index_in_parent == 0:
        findings.append(
            _make_finding(
                "L01",
                entry.id,
                f"First {entry.level} in container {entry.parent_id!r} must link to 'parent', "
                f"got {target_id!r}.",
                config,
                evidence=[f"to={target_id}"],
                sentence=entry.sentence_index_in_doc,
            )
        )
        return

    target = graph.get(target_id)
    if target is None:
        findings.append(
            _make_finding(
                "L01",
                entry.id,
                f"Link target {target_id!r} does not exist in the document.",
                config,
                evidence=[f"to={target_id}"],
                sentence=entry.sentence_index_in_doc,
            )
        )
        return

    if target.level != entry.level or target_id == entry.parent_id:
        findings.append(
            _make_finding(
                "L01",
                entry.id,
                f"Link target {target_id!r} is a containing or different-level node "
                f"({target.level}), not an earlier {entry.level}.",
                config,
                evidence=[f"to={target_id}", f"level={target.level}"],
                sentence=entry.sentence_index_in_doc,
            )
        )
        return

    dist = graph.reach_distance(entry, target_id)
    if dist is not None:
        if dist <= 0:
            findings.append(
                _make_finding(
                    "L01",
                    entry.id,
                    f"Link target {target_id!r} is not an earlier sibling "
                    f"(index {target.index_in_parent} vs {entry.index_in_parent}).",
                    config,
                    evidence=[f"to={target_id}"],
                    sentence=entry.sentence_index_in_doc,
                )
            )
            return
        if dist > config.max_reach:
            findings.append(
                _make_finding(
                    "L10",
                    entry.id,
                    f"Link target {target_id!r} is {dist} nodes back (max {config.max_reach}).",
                    config,
                    evidence=[f"to={target_id}", f"reach={dist}", f"max={config.max_reach}"],
                    sentence=entry.sentence_index_in_doc,
                )
            )
    else:
        # Cross-container target: must still appear strictly earlier in document order
        if target.order_index >= entry.order_index:
            findings.append(
                _make_finding(
                    "L01",
                    entry.id,
                    f"Link target {target_id!r} does not precede {entry.id!r} in the document.",
                    config,
                    evidence=[f"to={target_id}"],
                    sentence=entry.sentence_index_in_doc,
                )
            )


def check_structure(
    project: Project,
    graph: DocumentGraph,
    config: SowhatConfig,
) -> list[Finding]:
    """Run L01, L10, D01, X01, and D03 deterministic checks."""
    findings: list[Finding] = []
    doc = project.document

    # L01: duplicate node IDs
    for dup in graph.duplicate_entries:
        findings.append(
            _make_finding(
                "L01",
                dup.id,
                f"Duplicate node ID {dup.id!r} at {dup.level} level in {dup.parent_id!r}.",
                config,
                evidence=[f"duplicate_id={dup.id}"],
                sentence=dup.sentence_index_in_doc,
            )
        )

    # L01 & L10: primary and secondary link validation
    # A standalone section file links to sections that are not loaded, so its root is skipped
    standalone_id = _standalone_section_id(project)
    for entry in graph.entries:
        if entry.id == standalone_id:
            continue
        _check_link_target(
            entry,
            entry.node.link.to,
            is_primary=True,
            graph=graph,
            config=config,
            findings=findings,
        )
        for also_link in entry.node.also:
            _check_link_target(
                entry,
                also_link.to,
                is_primary=False,
                graph=graph,
                config=config,
                findings=findings,
            )

    # D01: missing or blank audience / takeaway
    missing_fields: list[str] = []
    if not doc.audience.strip() or doc.audience.strip().lower() in _PLACEHOLDER_VALUES:
        missing_fields.append("audience")
    if not doc.takeaway.strip() or doc.takeaway.strip().lower() in _PLACEHOLDER_VALUES:
        missing_fields.append("takeaway")
    if missing_fields:
        findings.append(
            _make_finding(
                "D01",
                doc.id,
                f"Document is missing a meaningful {', '.join(missing_fields)}.",
                config,
                evidence=missing_fields,
            )
        )

    # X01 & D03: schema checks (only when document.schema_name is declared)
    if doc.schema_name:
        try:
            schema = load_schema(doc.schema_name)
        except FileNotFoundError as exc:
            findings.append(
                _make_finding(
                    "D03",
                    doc.id,
                    str(exc),
                    config,
                    evidence=[f"schema={doc.schema_name}"],
                )
            )
            return findings

        schema_index_by_heading = {
            sec_schema.heading.strip().lower(): idx
            for idx, sec_schema in enumerate(schema.sections)
        }
        present_headings = {sec.heading.strip().lower() for sec in doc.sections}

        # X01: required sections missing
        for sec_schema in schema.sections:
            if sec_schema.required and sec_schema.heading.strip().lower() not in present_headings:
                findings.append(
                    _make_finding(
                        "X01",
                        doc.id,
                        f"Schema {schema.name!r} requires section {sec_schema.heading!r}, "
                        "which is absent.",
                        config,
                        evidence=[f"schema={schema.name}", f"missing={sec_schema.heading}"],
                    )
                )

        # D03: section ordering and paragraph role checks
        last_schema_idx = -1
        for sec in doc.sections:
            norm_heading = sec.heading.strip().lower()
            sec_schema = schema.section_by_heading(sec.heading)
            if norm_heading in schema_index_by_heading:
                idx = schema_index_by_heading[norm_heading]
                if idx < last_schema_idx:
                    findings.append(
                        _make_finding(
                            "D03",
                            sec.id,
                            f"Section {sec.heading!r} appears out of order for schema "
                            f"{schema.name!r}.",
                            config,
                            evidence=[f"schema={schema.name}", f"heading={sec.heading}"],
                        )
                    )
                else:
                    last_schema_idx = idx

            if sec_schema is not None and sec_schema.roles:
                allowed_roles = set(sec_schema.roles)
                for para in sec.paragraphs:
                    if para.role is not None and para.role not in allowed_roles:
                        findings.append(
                            _make_finding(
                                "D03",
                                para.id,
                                f"Paragraph role {para.role!r} is not allowed in "
                                f"{sec.heading!r} (allowed: {', '.join(sec_schema.roles)}).",
                                config,
                                evidence=[f"role={para.role}", f"section={sec.heading}"],
                            )
                        )

    return findings
