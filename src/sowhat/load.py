"""YAML loading and comment-preserving round-trip saving with ruamel.yaml."""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import FoldedScalarString

from sowhat.facts import Fact, GlossaryEntry, VerificationRecord, Waiver
from sowhat.model import (
    Document,
    DocumentManifest,
    Paragraph,
    Project,
    Section,
    Sentence,
    export_json_schemas,
)


def make_yaml() -> YAML:
    """Create a configured round-trip ruamel.yaml instance."""
    yaml = YAML(typ="rt")
    yaml.preserve_quotes = True
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.width = 100
    return yaml


def load_yaml_rt(path: Path) -> Any:
    """Load raw ruamel.yaml round-trip data (preserving comments and key order)."""
    yaml = make_yaml()
    with path.open("r", encoding="utf-8") as fh:
        return yaml.load(fh)


def loads_yaml_rt(text: str) -> Any:
    """Load raw ruamel.yaml round-trip data from a string."""
    yaml = make_yaml()
    return yaml.load(text)


def dumps_yaml_rt(data: Any) -> str:
    """Dump ruamel.yaml data to a string."""
    yaml = make_yaml()
    buf = StringIO()
    yaml.dump(data, buf)
    return buf.getvalue()


def dump_yaml_rt(data: Any, path: Path) -> None:
    """Write ruamel.yaml data to a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    yaml = make_yaml()
    with path.open("w", encoding="utf-8") as fh:
        yaml.dump(data, fh)


def _flow_map(mapping: dict[str, Any]) -> CommentedMap:
    cm = CommentedMap(mapping)
    cm.fa.set_flow_style()
    return cm


def _flow_seq(items: list[Any]) -> CommentedSeq:
    cs = CommentedSeq(items)
    cs.fa.set_flow_style()
    return cs


def _sentence_to_rt(sentence: Sentence) -> CommentedMap:
    cm = CommentedMap()
    cm["id"] = sentence.id
    if sentence.text is not None:
        if len(sentence.text) > 70 or "\n" in sentence.text:
            cm["text"] = FoldedScalarString(sentence.text)
        else:
            cm["text"] = sentence.text
    cm["claim"] = sentence.claim
    cm["adds"] = sentence.adds
    cm["link"] = _flow_map(sentence.link.model_dump(mode="json"))
    if sentence.also:
        cm["also"] = [_flow_map(lk.model_dump(mode="json")) for lk in sentence.also]
    if sentence.facts:
        cm["facts"] = _flow_seq(list(sentence.facts))
    if sentence.cites:
        cm["cites"] = _flow_seq(list(sentence.cites))
    if sentence.defines:
        cm["defines"] = _flow_seq(list(sentence.defines))
    if sentence.status is not None:
        cm["status"] = sentence.status.value
    if sentence.author is not None:
        cm["author"] = sentence.author.value
    return cm


def _paragraph_to_rt(paragraph: Paragraph) -> CommentedMap:
    cm = CommentedMap()
    cm["id"] = paragraph.id
    if paragraph.role is not None:
        cm["role"] = paragraph.role
    if paragraph.kind.value != "prose":
        cm["kind"] = paragraph.kind.value
    cm["claim"] = paragraph.claim
    cm["link"] = _flow_map(paragraph.link.model_dump(mode="json"))
    if paragraph.also:
        cm["also"] = [_flow_map(lk.model_dump(mode="json")) for lk in paragraph.also]
    if paragraph.budget is not None:
        cm["budget"] = _flow_map(paragraph.budget.model_dump(mode="json", exclude_none=True))
    if paragraph.sentences:
        cm["sentences"] = [_sentence_to_rt(s) for s in paragraph.sentences]
    elif paragraph.text is not None:
        cm["text"] = FoldedScalarString(paragraph.text)
    elif paragraph.content is not None:
        cm["content"] = FoldedScalarString(paragraph.content)
    if paragraph.status is not None:
        cm["status"] = paragraph.status.value
    if paragraph.author is not None:
        cm["author"] = paragraph.author.value
    return cm


def section_to_rt(section: Section) -> CommentedMap:
    """Convert a Section model into a formatted ruamel.yaml CommentedMap."""
    cm = CommentedMap()
    cm["id"] = section.id
    cm["heading"] = section.heading
    cm["claim"] = section.claim
    cm["link"] = _flow_map(section.link.model_dump(mode="json"))
    if section.also:
        cm["also"] = [_flow_map(lk.model_dump(mode="json")) for lk in section.also]
    if section.budget is not None:
        cm["budget"] = _flow_map(section.budget.model_dump(mode="json", exclude_none=True))
    if section.paragraphs:
        cm["paragraphs"] = [_paragraph_to_rt(p) for p in section.paragraphs]
    if section.sections:
        cm["sections"] = [section_to_rt(sub) for sub in section.sections]
    if section.status is not None:
        cm["status"] = section.status.value
    if section.author is not None:
        cm["author"] = section.author.value
    return cm


def _patch_mapping(target: CommentedMap, source: CommentedMap) -> CommentedMap:
    """Patch values from source into target while preserving comments and key order."""
    # Update existing keys and insert new keys
    for key, val in source.items():
        if (
            key in target
            and isinstance(target[key], CommentedMap)
            and isinstance(val, CommentedMap)
        ):
            _patch_mapping(target[key], val)
        elif (
            key in target
            and isinstance(target[key], list)
            and isinstance(val, list)
            and key in ("paragraphs", "sentences", "sections")
        ):
            _patch_node_list(target[key], val)
        else:
            target[key] = val
    # Remove keys dropped by the model
    for key in list(target.keys()):
        if key not in source:
            del target[key]
    return target


def _patch_node_list(target: list[Any], source: list[CommentedMap]) -> None:
    """Patch an ordered list of node mappings by ID, preserving comments on unchanged nodes."""
    existing_by_id: dict[str, CommentedMap] = {}
    for item in target:
        if isinstance(item, CommentedMap) and "id" in item:
            existing_by_id[str(item["id"])] = item

    new_items: list[CommentedMap] = []
    for src_item in source:
        node_id = str(src_item.get("id", ""))
        if node_id in existing_by_id:
            new_items.append(_patch_mapping(existing_by_id[node_id], src_item))
        else:
            new_items.append(src_item)

    target[:] = new_items


def load_section_rt(path: Path) -> tuple[Section, CommentedMap]:
    """Load and validate a Section YAML file along with its round-trip CommentedMap."""
    raw = load_yaml_rt(path)
    if not isinstance(raw, dict):
        raise ValueError(f"Expected YAML mapping in section file {path}")
    section = Section.model_validate(raw)
    return section, raw


def load_section(path: Path) -> Section:
    """Load and validate a Section YAML file."""
    section, _ = load_section_rt(path)
    return section


def save_section(
    section: Section,
    path: Path,
    *,
    existing_rt: CommentedMap | None = None,
) -> None:
    """Save a Section to YAML, preserving comments and key order if existing_rt is given."""
    fresh = section_to_rt(section)
    data = _patch_mapping(existing_rt, fresh) if existing_rt is not None else fresh
    dump_yaml_rt(data, path)


def _load_list_file[T](path: Path, model_cls: type[T]) -> list[T]:
    if not path.exists():
        return []
    raw = load_yaml_rt(path)
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"Expected YAML list in {path}")
    return [model_cls.model_validate(item) for item in raw]  # type: ignore[attr-defined]


def load_facts(path: Path) -> list[Fact]:
    return _load_list_file(path, Fact)


def load_glossary(path: Path) -> list[GlossaryEntry]:
    return _load_list_file(path, GlossaryEntry)


def load_waivers(path: Path) -> list[Waiver]:
    return _load_list_file(path, Waiver)


def load_verified(path: Path) -> list[VerificationRecord]:
    return _load_list_file(path, VerificationRecord)


def load_project(path: Path) -> Project:
    """Load a sowhat project from a directory, a doc.yaml file, or a standalone section YAML."""
    target = path.resolve()
    if target.is_dir():
        doc_path = target / "doc.yaml"
        if not doc_path.exists():
            raise FileNotFoundError(f"No doc.yaml found in {target}")
        root_dir = target
    else:
        doc_path = target
        root_dir = target.parent

    raw = load_yaml_rt(doc_path)
    if not isinstance(raw, dict):
        raise ValueError(f"Expected YAML mapping in {doc_path}")

    section_paths: dict[str, Path] = {}

    # Support loading a standalone section YAML directly for convenience
    if "heading" in raw and "audience" not in raw and "takeaway" not in raw:
        section = Section.model_validate(raw)
        section_paths[section.id] = doc_path
        document = Document(
            id=f"doc-{section.id}",
            title=section.heading,
            audience="unspecified",
            takeaway=section.claim,
            sections=[section],
        )
    else:
        manifest = DocumentManifest.model_validate(raw)
        resolved_sections: list[Section] = []
        for entry in manifest.sections:
            if isinstance(entry, str):
                sec_path = (root_dir / entry).resolve()
                sec = load_section(sec_path)
                section_paths[sec.id] = sec_path
                resolved_sections.append(sec)
            else:
                resolved_sections.append(entry)

        document = Document(
            id=manifest.id,
            title=manifest.title,
            schema=manifest.schema_name,
            audience=manifest.audience,
            takeaway=manifest.takeaway,
            budget=manifest.budget,
            bibliography=manifest.bibliography,
            exemplar=manifest.exemplar,
            frontmatter=manifest.frontmatter,
            sections=resolved_sections,
        )

    return Project(
        document=document,
        facts=load_facts(root_dir / "facts.yaml"),
        glossary=load_glossary(root_dir / "glossary.yaml"),
        waivers=load_waivers(root_dir / "waivers.yaml"),
        verified=load_verified(root_dir / "verified.yaml"),
        root_dir=root_dir,
        section_paths=section_paths,
    )


def write_json_schemas(output_dir: Path) -> list[Path]:
    """Write JSON Schema files for all sowhat YAML models into output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, schema in export_json_schemas().items():
        out_path = output_dir / f"{name}.schema.json"
        out_path.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
        written.append(out_path)
    return written
