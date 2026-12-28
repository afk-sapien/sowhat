"""YAML loading and comment-preserving round-trip saving with ruamel.yaml."""

from __future__ import annotations

import json
import re
from io import StringIO
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import FoldedScalarString, LiteralScalarString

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

_RESERVED_STEMS = frozenset({"doc", "facts", "glossary", "waivers", "verified"})
_INDENTED_LINE_RE = re.compile(r"^[ \t]", re.MULTILINE)


def section_filename(section_id: str) -> str:
    """Return the YAML filename for a section, avoiding the project's own file names.

    Generated section IDs never contain an underscore, so the renamed file cannot
    collide with another section.
    """
    if section_id in _RESERVED_STEMS:
        return f"{section_id}_section.yaml"
    return f"{section_id}.yaml"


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


def _block_scalar(text: str, *, verbatim: bool = False) -> LiteralScalarString | FoldedScalarString:
    """Return a folded block scalar, or a literal one when folding would change the text.

    YAML keeps every line break around an indented line, so wrapping one splits it.
    """
    if verbatim or _INDENTED_LINE_RE.search(text):
        return LiteralScalarString(text)
    return FoldedScalarString(text)


def _sentence_to_rt(sentence: Sentence) -> CommentedMap:
    cm = CommentedMap()
    cm["id"] = sentence.id
    if sentence.text is not None:
        if len(sentence.text) > 70 or "\n" in sentence.text:
            cm["text"] = _block_scalar(sentence.text)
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
        cm["text"] = _block_scalar(paragraph.text)
    elif paragraph.content is not None:
        cm["content"] = _block_scalar(paragraph.content, verbatim="\n" in paragraph.content)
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
        old = target.get(key)
        if isinstance(old, CommentedMap) and isinstance(val, CommentedMap):
            _patch_mapping(old, val)
        elif isinstance(old, CommentedSeq) and isinstance(val, list):
            _patch_list(old, val)
        elif old != val or (
            isinstance(old, FoldedScalarString) and isinstance(val, LiteralScalarString)
        ):
            target[key] = val
    # Remove keys dropped by the model, but keep defaults the author spelled out
    for key in list(target.keys()):
        if key not in source and target[key] and (key, target[key]) != ("kind", "prose"):
            del target[key]
    return target


def _item_key(item: Any) -> str:
    """Identify a list item by node ID, or by value when it has none."""
    return str(item["id"]) if isinstance(item, dict) and "id" in item else str(item)


def _patch_list(target: CommentedSeq, source: list[Any]) -> None:
    """Patch an ordered list in place, keeping the comments of items that remain."""
    existing = {_item_key(item): item for item in target}
    comments = {
        _item_key(item): target.ca.items[idx]
        for idx, item in enumerate(target)
        if idx in target.ca.items
    }

    new_items: list[Any] = []
    for src_item in source:
        old = existing.get(_item_key(src_item))
        if isinstance(old, CommentedMap) and isinstance(src_item, CommentedMap):
            new_items.append(_patch_mapping(old, src_item))
        else:
            new_items.append(src_item)

    target[:] = new_items
    for idx, item in enumerate(target):
        if _item_key(item) in comments:
            target.ca.items[idx] = comments[_item_key(item)]


def update_section_rt(existing_rt: CommentedMap, section: Section) -> CommentedMap:
    """Patch a Section into its round-trip YAML data, preserving comments and key order."""
    return _patch_mapping(existing_rt, section_to_rt(section))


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
    if existing_rt is not None:
        dump_yaml_rt(update_section_rt(existing_rt, section), path)
    else:
        dump_yaml_rt(section_to_rt(section), path)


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
