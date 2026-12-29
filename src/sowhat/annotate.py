"""Zero-API-key prepare/apply annotation workflow for imported sowhat documents."""

from __future__ import annotations

import json
from typing import Any

from sowhat.load import (
    dump_yaml_rt,
    load_section_rt,
    load_yaml_rt,
    save_section,
    update_section_rt,
)
from sowhat.model import Link, Paragraph, Project, Relation, Section, Sentence

RELATION_GUIDE: dict[str, str] = {
    "opens": "First unit in container (use to: parent). Sets topic or context parent needs.",
    "raises": "States a problem, need, or question created by the target.",
    "answers": "Resolves a problem, need, or question raised by the target.",
    "supports": "Gives evidence or a reason to believe the target.",
    "elaborates": "Adds detail to something the target already said (weak relation).",
    "exemplifies": "Gives a concrete instance of the target.",
    "results": "States a consequence of the target.",
    "contrasts": "Opposes or qualifies the target.",
    "limits": "States where the target stops being true.",
    "continues": "Next item in a series started by the target (weak relation).",
}


def _is_todo(text: str | None) -> bool:
    if not text:
        return True
    return text.strip().upper().startswith("TODO")


def _node_needs_annotation(claim: str, link: Link, adds: str | None = None) -> bool:
    return _is_todo(claim) or _is_todo(link.why) or (adds is not None and _is_todo(adds))


def _serialize_section(
    sec: Section, earlier_siblings: list[str], only_todo: bool
) -> dict[str, Any]:
    para_items: list[dict[str, Any]] = []
    seen_paras: list[str] = []
    for para in sec.paragraphs:
        sent_items: list[dict[str, Any]] = []
        seen_sents: list[str] = []
        for sent in para.sentences:
            needs = (not only_todo) or _node_needs_annotation(sent.claim, sent.link, sent.adds)
            sent_items.append(
                {
                    "id": sent.id,
                    "text": sent.text or "",
                    "valid_targets": ["parent"] if not seen_sents else list(seen_sents),
                    "needs_annotation": needs,
                }
            )
            seen_sents.append(sent.id)

        para_needs = (not only_todo) or _node_needs_annotation(para.claim, para.link)
        para_items.append(
            {
                "id": para.id,
                "kind": para.kind.value,
                "role": para.role,
                "valid_targets": ["parent"] if not seen_paras else list(seen_paras),
                "needs_annotation": para_needs,
                "text": para.text if para.text is not None else None,
                "content": para.content if para.content is not None else None,
                "sentences": sent_items,
            }
        )
        seen_paras.append(para.id)

    sub_items: list[dict[str, Any]] = []
    seen_subs: list[str] = []
    for sub in sec.sections:
        sub_items.append(_serialize_section(sub, list(seen_subs), only_todo))
        seen_subs.append(sub.id)

    sec_needs = (not only_todo) or _node_needs_annotation(sec.claim, sec.link)
    return {
        "id": sec.id,
        "heading": sec.heading,
        "valid_targets": ["parent"] if not earlier_siblings else list(earlier_siblings),
        "needs_annotation": sec_needs,
        "paragraphs": para_items,
        "sections": sub_items,
    }


def prepare_annotate_tasks(project: Project, *, only_todo: bool = True) -> dict[str, Any]:
    """Build a compact annotation task payload for a subagent to infer claims, adds, and links."""
    doc = project.document
    sections_payload: list[dict[str, Any]] = []
    seen_sections: list[str] = []
    for sec in doc.sections:
        sections_payload.append(_serialize_section(sec, list(seen_sections), only_todo))
        seen_sections.append(sec.id)

    return {
        "instructions": (
            "Infer honest, faithful sowhat metadata for every node where needs_annotation=true. "
            "Rules: (1) claim must be ONE plain proposition (subject + verb), never a topic label; "
            "(2) adds (sentences only) states what the sentence contributes that earlier nodes did not; "
            "(3) link.to MUST be one of valid_targets (first node in a container MUST use 'parent' with rel='opens'); "
            "(4) link.rel MUST be one of allowed_relations; "
            "(5) link.why must explain the rhetorical connection without merely repeating the relation name; "
            "(6) Be honest about weak relations (continues/elaborates) when text really is a feature list — "
            "do NOT fabricate strong links where none exist in the prose."
        ),
        "allowed_relations": RELATION_GUIDE,
        "output_schema": {
            "document": {"audience": "string", "takeaway": "string"},
            "nodes": {
                "<node_id>": {
                    "claim": "string (required)",
                    "adds": "string (required for sentences)",
                    "role": "optional string (paragraphs only)",
                    "link": {"to": "string", "rel": "Relation", "why": "string"},
                }
            },
        },
        "document": {
            "id": doc.id,
            "title": doc.title,
            "schema": doc.schema_name,
            "audience": doc.audience,
            "takeaway": doc.takeaway,
            "needs_document_frame": _is_todo(doc.audience) or _is_todo(doc.takeaway),
        },
        "sections": sections_payload,
    }


def prepare_annotate_json(project: Project, *, only_todo: bool = True, indent: int = 2) -> str:
    return json.dumps(
        prepare_annotate_tasks(project, only_todo=only_todo), indent=indent, ensure_ascii=False
    )


def _apply_node_patch(
    node: Section | Paragraph | Sentence,
    patch: dict[str, Any],
    valid_targets: set[str],
) -> bool:
    changed = False
    claim = patch.get("claim")
    if isinstance(claim, str) and claim.strip():
        node.claim = claim.strip()
        changed = True

    if isinstance(node, Sentence):
        adds = patch.get("adds")
        if isinstance(adds, str) and adds.strip():
            node.adds = adds.strip()
            changed = True

    if isinstance(node, Paragraph):
        role = patch.get("role")
        if isinstance(role, str) and role.strip():
            node.role = role.strip()
            changed = True

    link_data = patch.get("link")
    if isinstance(link_data, dict):
        to = str(link_data.get("to", "")).strip()
        rel_raw = str(link_data.get("rel", "")).strip().lower()
        why = str(link_data.get("why", "")).strip()
        if to in valid_targets and rel_raw in {r.value for r in Relation} and why:
            node.link = Link(to=to, rel=Relation(rel_raw), why=why)
            changed = True
    return changed


def _patch_section_tree(
    sec: Section,
    nodes_map: dict[str, Any],
    valid_targets: set[str],
) -> int:
    updated = 0
    if (
        sec.id in nodes_map
        and isinstance(nodes_map[sec.id], dict)
        and _apply_node_patch(sec, nodes_map[sec.id], valid_targets)
    ):
        updated += 1

    seen_paras: list[str] = []
    for para in sec.paragraphs:
        para_targets = {"parent"} if not seen_paras else set(seen_paras)
        if (
            para.id in nodes_map
            and isinstance(nodes_map[para.id], dict)
            and _apply_node_patch(para, nodes_map[para.id], para_targets)
        ):
            updated += 1
        seen_paras.append(para.id)

        seen_sents: list[str] = []
        for sent in para.sentences:
            sent_targets = {"parent"} if not seen_sents else set(seen_sents)
            if (
                sent.id in nodes_map
                and isinstance(nodes_map[sent.id], dict)
                and _apply_node_patch(sent, nodes_map[sent.id], sent_targets)
            ):
                updated += 1
            seen_sents.append(sent.id)

    seen_subs: list[str] = []
    for sub in sec.sections:
        sub_targets = {"parent"} if not seen_subs else set(seen_subs)
        updated += _patch_section_tree(sub, nodes_map, sub_targets)
        seen_subs.append(sub.id)

    return updated


def apply_annotations(project: Project, annotations: dict[str, Any]) -> int:
    """Apply subagent-inferred claims/adds/links onto project YAML files, preserving comments."""
    nodes_map = annotations.get("nodes", {})
    if not isinstance(nodes_map, dict):
        raise ValueError("Annotations JSON must contain a 'nodes' mapping.")

    updated_count = 0

    doc_path = project.root_dir / "doc.yaml" if project.root_dir is not None else None
    raw_doc = load_yaml_rt(doc_path) if doc_path is not None and doc_path.exists() else None
    if not isinstance(raw_doc, dict):
        raw_doc = {}
    inline_sections = {
        str(entry.get("id")): entry
        for entry in raw_doc.get("sections") or []
        if isinstance(entry, dict)
    }
    doc_changed = False

    # Patch doc.yaml audience/takeaway if present
    doc_patch = annotations.get("document")
    if isinstance(doc_patch, dict):
        audience = doc_patch.get("audience")
        takeaway = doc_patch.get("takeaway")
        if isinstance(audience, str) and audience.strip():
            project.document.audience = raw_doc["audience"] = audience.strip()
            doc_changed = True
        if isinstance(takeaway, str) and takeaway.strip():
            project.document.takeaway = raw_doc["takeaway"] = takeaway.strip()
            doc_changed = True

    seen_top: list[str] = []
    for sec in project.document.sections:
        valid_targets = {"parent"} if not seen_top else set(seen_top)
        sec_path = project.section_paths.get(sec.id)
        if sec_path is not None and sec_path.exists():
            loaded_sec, rt = load_section_rt(sec_path)
            sec_updates = _patch_section_tree(loaded_sec, nodes_map, valid_targets)
            if sec_updates > 0:
                save_section(loaded_sec, sec_path, existing_rt=rt)
                updated_count += sec_updates
            # Also mirror onto in-memory project
            _patch_section_tree(sec, nodes_map, valid_targets)
        else:
            sec_updates = _patch_section_tree(sec, nodes_map, valid_targets)
            if sec.id in inline_sections:
                update_section_rt(inline_sections[sec.id], sec)
                doc_changed = doc_changed or sec_updates > 0
            elif sec_updates > 0 and project.root_dir is not None:
                raise ValueError(f"Cannot save annotations: section {sec.id!r} has no file.")
            updated_count += sec_updates
        seen_top.append(sec.id)

    if doc_changed and doc_path is not None and doc_path.exists():
        dump_yaml_rt(raw_doc, doc_path)

    return updated_count
