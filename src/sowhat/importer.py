"""Markdown importer: convert existing Markdown prose into a sowhat project."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ruamel.yaml.comments import CommentedMap

from sowhat.load import dump_yaml_rt, loads_yaml_rt, save_section
from sowhat.model import (
    Document,
    Link,
    NodeStatus,
    Paragraph,
    ParagraphKind,
    Relation,
    Section,
    Sentence,
)

# Private-use sentinels for placeholder masking during sentence splitting.
_PH_START = "\ue000"
_PH_END = "\ue001"
_SPLIT_MARK = "\ue002"

_INLINE_CODE_RE = re.compile(r"`[^`]+`")
_INLINE_MATH_RE = re.compile(r"(?<!\$)\$[^$\n]+\$(?!\$)")
_LATEX_CMD_RE = re.compile(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?\{[^}]*\}")
_PANDOC_CITE_RE = re.compile(r"\[@[^\]]+\]")
_URL_RE = re.compile(r"https?://[^\s)\]>]+")
_ELLIPSIS_RE = re.compile(r"\.{3,}")
_MULTI_DOT_ABBREV_RE = re.compile(
    r"\b(?:e\.g\.|i\.e\.|Ph\.D\.|U\.S\.|U\.K\.|a\.m\.|p\.m\.)",
    re.IGNORECASE,
)
_ET_AL_RE = re.compile(r"\bet\s+al\.", re.IGNORECASE)
_ABBREV_RE = re.compile(
    r"\b(?:Figs?|Eqs?|vs|Dr|Prof|Mr|Mrs|Ms|Jr|Sr|St|Nos?|Vols?|Refs?|Secs?|Chs?|Tabs?|"
    r"App|cf|ca|approx|etc|pp?|eds?|ver|rev|Inc|Ltd|Co|Corp)\.",
    re.IGNORECASE,
)
_DECIMAL_DOT_RE = re.compile(r"(?<=\d)\.(?=\d)")
_SENTENCE_BOUNDARY_RE = re.compile(r"""([.!?]["'”’\)\]]*)\s+""")

_FRONTMATTER_RE = re.compile(
    r"\A---[ \t]*\r?\n(.*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z)", re.DOTALL
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE_OPEN_RE = re.compile(r"^([ \t]*)(`{3,}|~{3,})(.*)$")
_FIGURE_RE = re.compile(r"^\s*!\[[^\]]*\]\([^)]+\)\s*(?:\{[^}]*\})?\s*$")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")
_CITE_KEY_RE = re.compile(r"@([a-zA-Z0-9_.:-]+)")

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "these",
        "this",
        "those",
        "to",
        "was",
        "were",
        "which",
        "with",
    }
)


def split_sentences(text: str) -> list[str]:
    """Split prose into sentences while protecting scientific notation and markup.

    Protects abbreviations (e.g., i.e., et al., Fig., Eq., vs., Dr., Prof.),
    decimals (2.1, 0.05), m/z, inline citations ([@angel-2012]), LaTeX refs
    (\\autoref{fig:workflow}), inline code, and URLs.
    """
    normalized = " ".join(text.strip().split())
    if not normalized:
        return []

    placeholders: list[str] = []

    def _mask(match: re.Match[str]) -> str:
        idx = len(placeholders)
        placeholders.append(match.group(0))
        return f"{_PH_START}{idx}{_PH_END}"

    def _mask_url(match: re.Match[str]) -> str:
        raw = match.group(0)
        trailing = ""
        while raw and raw[-1] in ".,;:!?":
            trailing = raw[-1] + trailing
            raw = raw[:-1]
        idx = len(placeholders)
        placeholders.append(raw)
        return f"{_PH_START}{idx}{_PH_END}{trailing}"

    masked = normalized
    masked = _INLINE_CODE_RE.sub(_mask, masked)
    masked = _INLINE_MATH_RE.sub(_mask, masked)
    masked = _LATEX_CMD_RE.sub(_mask, masked)
    masked = _PANDOC_CITE_RE.sub(_mask, masked)
    masked = _URL_RE.sub(_mask_url, masked)
    masked = _ELLIPSIS_RE.sub(_mask, masked)
    masked = _MULTI_DOT_ABBREV_RE.sub(_mask, masked)
    masked = _ET_AL_RE.sub(_mask, masked)
    masked = _ABBREV_RE.sub(_mask, masked)
    masked = _DECIMAL_DOT_RE.sub(_mask, masked)

    marked = _SENTENCE_BOUNDARY_RE.sub(rf"\1{_SPLIT_MARK}", masked)
    parts = marked.split(_SPLIT_MARK)

    placeholder_re = re.compile(rf"{_PH_START}(\d+){_PH_END}")

    def _restore(segment: str) -> str:
        prev = segment
        while True:
            restored = placeholder_re.sub(lambda m: placeholders[int(m.group(1))], prev)
            if restored == prev:
                return restored
            prev = restored

    return [cleaned for part in parts if (cleaned := _restore(part).strip())]


def _to_plain(value: Any) -> Any:
    """Recursively convert ruamel.yaml containers to plain Python types."""
    if isinstance(value, dict):
        return {str(k): _to_plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_plain(v) for v in value]
    return value


def _slugify(text: str, *, max_words: int = 4, fallback: str = "node") -> str:
    """Convert text into a valid sowhat slug containing only [a-z0-9-]."""
    cleaned = _LATEX_CMD_RE.sub(" ", text)
    cleaned = _PANDOC_CITE_RE.sub(" ", cleaned)
    tokens = re.findall(r"[a-zA-Z0-9]+", cleaned.lower())
    if not tokens:
        return fallback
    content_tokens = [t for t in tokens if t not in _STOPWORDS and len(t) > 1]
    chosen = (content_tokens or tokens)[:max_words]
    slug = "-".join(chosen)
    if not slug or not slug[0].isalnum():
        return fallback
    return slug[:48].rstrip("-") or fallback


def _unique_id(base: str, used: set[str]) -> str:
    """Guarantee a unique node ID across the document."""
    candidate = base
    counter = 2
    while candidate in used:
        candidate = f"{base}-{counter}"
        counter += 1
    used.add(candidate)
    return candidate


def _extract_cites(text: str) -> list[str]:
    """Extract Pandoc citation keys from [@key] brackets."""
    keys: list[str] = []
    for bracket in _PANDOC_CITE_RE.findall(text):
        for key in _CITE_KEY_RE.findall(bracket):
            if key not in keys:
                keys.append(key)
    return keys


@dataclass
class _RawBlock:
    kind: ParagraphKind
    text: str


@dataclass
class _SectionDraft:
    level: int
    heading: str
    blocks: list[_RawBlock] = field(default_factory=list)
    children: list[_SectionDraft] = field(default_factory=list)


def _is_table_start(lines: list[str], idx: int) -> bool:
    """Return True if lines[idx] begins a Markdown pipe table."""
    line = lines[idx].strip()
    if "|" not in line:
        return False
    if idx + 1 < len(lines) and _TABLE_SEP_RE.match(lines[idx + 1]):
        return True
    return line.startswith("|") and line.endswith("|") and line.count("|") >= 2


def _parse_blocks(lines: list[str]) -> list[_RawBlock]:
    """Parse section body lines into classified prose and non-prose blocks."""
    blocks: list[_RawBlock] = []
    n = len(lines)
    i = 0

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Fenced code block
        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            fence_chars = fence_match.group(2)
            fence_char = fence_chars[0]
            fence_len = len(fence_chars)
            buf = [line]
            i += 1
            close_re = re.compile(rf"^[ \t]*{re.escape(fence_char)}{{{fence_len},}}[ \t]*$")
            while i < n:
                buf.append(lines[i])
                if close_re.match(lines[i]):
                    i += 1
                    break
                i += 1
            blocks.append(_RawBlock(kind=ParagraphKind.CODE, text="\n".join(buf)))
            continue

        # Display equation block ($$ ... $$)
        if stripped.startswith("$$"):
            buf = [line]
            if stripped != "$$" and stripped.endswith("$$") and len(stripped) >= 4:
                i += 1
            else:
                i += 1
                while i < n:
                    buf.append(lines[i])
                    if lines[i].strip().endswith("$$"):
                        i += 1
                        break
                    i += 1
            blocks.append(_RawBlock(kind=ParagraphKind.EQUATION, text="\n".join(buf)))
            continue

        # Standalone figure
        if _FIGURE_RE.match(line):
            blocks.append(_RawBlock(kind=ParagraphKind.FIGURE, text=stripped))
            i += 1
            continue

        # Markdown pipe table
        if _is_table_start(lines, i):
            buf = [line]
            i += 1
            while i < n and lines[i].strip() and "|" in lines[i]:
                buf.append(lines[i])
                i += 1
            blocks.append(_RawBlock(kind=ParagraphKind.TABLE, text="\n".join(buf)))
            continue

        # Bullet or numbered list
        if _LIST_ITEM_RE.match(line):
            buf = [line]
            i += 1
            while i < n:
                nxt = lines[i]
                if not nxt.strip():
                    break
                if _LIST_ITEM_RE.match(nxt) or nxt.startswith(("  ", "\t")):
                    buf.append(nxt)
                    i += 1
                else:
                    break
            blocks.append(_RawBlock(kind=ParagraphKind.LIST, text="\n".join(buf)))
            continue

        # Regular prose paragraph
        buf = [line]
        i += 1
        while i < n:
            nxt = lines[i]
            nxt_stripped = nxt.strip()
            if (
                not nxt_stripped
                or _FENCE_OPEN_RE.match(nxt)
                or nxt_stripped.startswith("$$")
                or _FIGURE_RE.match(nxt)
                or _LIST_ITEM_RE.match(nxt)
                or _is_table_start(lines, i)
            ):
                break
            buf.append(nxt)
            i += 1
        blocks.append(_RawBlock(kind=ParagraphKind.PROSE, text="\n".join(buf)))

    return blocks


def _split_frontmatter(md_text: str) -> tuple[dict[str, Any] | None, str]:
    """Extract optional leading YAML frontmatter from Markdown text."""
    match = _FRONTMATTER_RE.match(md_text)
    if not match:
        return None, md_text
    raw = loads_yaml_rt(match.group(1))
    frontmatter = _to_plain(raw) if isinstance(raw, dict) else None
    return frontmatter, md_text[match.end() :]


def _parse_section_tree(body: str, default_heading: str) -> list[_SectionDraft]:
    """Split Markdown body by headings (outside code fences) into a tree of _SectionDraft."""
    lines = body.splitlines()
    roots: list[_SectionDraft] = []
    stack: list[_SectionDraft] = []
    current_lines: list[str] = []
    active_fence: tuple[str, int] | None = None

    def _flush_lines() -> None:
        nonlocal current_lines
        if not current_lines:
            return
        has_content = any(ln.strip() for ln in current_lines)
        if not has_content:
            current_lines = []
            return
        if not stack:
            preamble = _SectionDraft(level=1, heading=default_heading)
            roots.append(preamble)
            stack.append(preamble)
        stack[-1].blocks.extend(_parse_blocks(current_lines))
        current_lines = []

    for line in lines:
        if active_fence is not None:
            current_lines.append(line)
            fence_char, fence_len = active_fence
            if re.match(rf"^[ \t]*{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", line):
                active_fence = None
            continue

        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            fence_chars = fence_match.group(2)
            active_fence = (fence_chars[0], len(fence_chars))
            current_lines.append(line)
            continue

        heading_match = _HEADING_RE.match(line)
        if heading_match:
            _flush_lines()
            level = len(heading_match.group(1))
            heading_text = heading_match.group(2).strip() or "Untitled"
            draft = _SectionDraft(level=level, heading=heading_text)
            while stack and stack[-1].level >= level:
                stack.pop()
            if stack:
                stack[-1].children.append(draft)
            else:
                roots.append(draft)
            stack.append(draft)
            continue

        current_lines.append(line)

    _flush_lines()
    return roots


def _make_seq_link(prev_id: str | None) -> Link:
    if prev_id is None:
        return Link(to="parent", rel=Relation.OPENS, why="TODO: specify rhetorical link")
    return Link(to=prev_id, rel=Relation.CONTINUES, why="TODO: specify rhetorical link")


def import_markdown(
    md_text: str,
    *,
    doc_id: str = "imported",
    audience: str = "TODO: declare audience",
    takeaway: str = "TODO: declare takeaway",
) -> Document:
    """Import Markdown text into a structured sowhat Document."""
    frontmatter, body = _split_frontmatter(md_text)
    doc_title: str | None = None
    if frontmatter and isinstance(frontmatter.get("title"), str):
        doc_title = frontmatter["title"].strip() or None

    used_ids: set[str] = {doc_id}
    draft_roots = _parse_section_tree(body, default_heading=doc_title or "Document")

    def _build_section(draft: _SectionDraft, prev_sec_id: str | None) -> Section:
        sec_slug = _slugify(draft.heading, max_words=3, fallback="section")
        sec_id = _unique_id(sec_slug, used_ids)

        paragraphs: list[Paragraph] = []
        prev_para_id: str | None = None

        for block in draft.blocks:
            if block.kind == ParagraphKind.PROSE:
                raw_sentences = split_sentences(block.text)
                if not raw_sentences:
                    continue

                para_kw = _slugify(raw_sentences[0], max_words=2, fallback="prose")
                para_id = _unique_id(f"{sec_slug}-{para_kw}", used_ids)

                sentences: list[Sentence] = []
                prev_sent_id: str | None = None
                for sent_text in raw_sentences:
                    sent_kw = _slugify(sent_text, max_words=3, fallback="point")
                    sent_id = _unique_id(f"{sec_slug}-{sent_kw}", used_ids)
                    sentences.append(
                        Sentence(
                            id=sent_id,
                            text=sent_text,
                            claim=f"TODO: state claim for {sent_id}",
                            adds=f"TODO: state what {sent_id} adds",
                            link=_make_seq_link(prev_sent_id),
                            cites=_extract_cites(sent_text),
                            status=NodeStatus.DRAFTED,
                        )
                    )
                    prev_sent_id = sent_id

                paragraphs.append(
                    Paragraph(
                        id=para_id,
                        kind=ParagraphKind.PROSE,
                        claim=f"TODO: state claim for {para_id}",
                        link=_make_seq_link(prev_para_id),
                        sentences=sentences,
                        status=NodeStatus.DRAFTED,
                    )
                )
                prev_para_id = para_id
            else:
                block_kw = _slugify(block.text, max_words=2, fallback=block.kind.value)
                base_id = (
                    f"{sec_slug}-{block.kind.value}-{block_kw}"
                    if block_kw != block.kind.value
                    else f"{sec_slug}-{block.kind.value}"
                )
                para_id = _unique_id(base_id, used_ids)
                paragraphs.append(
                    Paragraph(
                        id=para_id,
                        kind=block.kind,
                        claim=f"TODO: state claim for {para_id}",
                        link=_make_seq_link(prev_para_id),
                        content=block.text,
                        status=NodeStatus.DRAFTED,
                    )
                )
                prev_para_id = para_id

        child_sections: list[Section] = []
        prev_child_id: str | None = None
        for child_draft in draft.children:
            child = _build_section(child_draft, prev_child_id)
            child_sections.append(child)
            prev_child_id = child.id

        return Section(
            id=sec_id,
            heading=draft.heading,
            claim=f"TODO: state claim for {draft.heading}",
            link=_make_seq_link(prev_sec_id),
            paragraphs=paragraphs,
            sections=child_sections,
            status=NodeStatus.DRAFTED,
        )

    sections: list[Section] = []
    prev_root_id: str | None = None
    for root_draft in draft_roots:
        sec = _build_section(root_draft, prev_root_id)
        sections.append(sec)
        prev_root_id = sec.id

    return Document(
        id=doc_id,
        title=doc_title,
        audience=audience,
        takeaway=takeaway,
        frontmatter=frontmatter,
        sections=sections,
    )


def import_markdown_to_dir(md_path: Path, output_dir: Path) -> Path:
    """Import a Markdown file into a ready-to-load sowhat project directory.

    Writes doc.yaml, one YAML file per top-level section, and empty
    facts.yaml, glossary.yaml, and waivers.yaml files. Returns the path
    to the written doc.yaml.
    """
    md_text = md_path.read_text(encoding="utf-8")
    doc_id = _slugify(md_path.stem, max_words=4, fallback="imported")
    document = import_markdown(md_text, doc_id=doc_id)

    output_dir.mkdir(parents=True, exist_ok=True)

    section_files: list[str] = []
    for section in document.sections:
        sec_filename = f"{section.id}.yaml"
        save_section(section, output_dir / sec_filename)
        section_files.append(sec_filename)

    manifest = CommentedMap()
    manifest["id"] = document.id
    if document.title is not None:
        manifest["title"] = document.title
    manifest["audience"] = document.audience
    manifest["takeaway"] = document.takeaway
    if document.frontmatter is not None:
        manifest["frontmatter"] = document.frontmatter
    manifest["sections"] = section_files

    doc_yaml_path = output_dir / "doc.yaml"
    dump_yaml_rt(manifest, doc_yaml_path)

    for aux_name in ("facts.yaml", "glossary.yaml", "waivers.yaml"):
        aux_path = output_dir / aux_name
        if not aux_path.exists():
            aux_path.write_text("[]\n", encoding="utf-8")

    return doc_yaml_path
