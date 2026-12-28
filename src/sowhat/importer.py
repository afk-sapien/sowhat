"""Markdown importer: convert existing Markdown prose into a sowhat project."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ruamel.yaml.comments import CommentedMap

from sowhat.load import dump_yaml_rt, loads_yaml_rt, save_section, section_filename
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
_SETEXT_RE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_QUOTE_RE = re.compile(r"^ {0,3}>")
_INDENTED_CODE_RE = re.compile(r"^(?: {4}| {0,3}\t)")
_LINK_DEF_RE = re.compile(
    r"""^ {0,3}\[(?!\^)[^\]]+\]:[ \t]*(?:<[^>]*>|\S+)(?:[ \t]+(?:"[^"]*"|'[^']*'|\([^)]*\)))?[ \t]*$"""
)
_HTML_RAW_RE = re.compile(
    r"^ {0,3}<(?:(!--)|(script|pre|style|textarea)(?=[\s>]|$))", re.IGNORECASE
)
_HTML_BLOCK_RE = re.compile(
    r"^ {0,3}</?(?:address|article|aside|blockquote|body|caption|center|col|colgroup|dd|details|"
    r"dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|h[1-6]|head|header|hr|html|"
    r"iframe|legend|li|link|main|menu|nav|ol|optgroup|option|p|param|section|summary|table|"
    r"tbody|td|tfoot|th|thead|title|tr|track|ul)(?=[\s/>]|$)",
    re.IGNORECASE,
)
_HTML_LONE_TAG_RE = re.compile(r"^ {0,3}</?[a-zA-Z][a-zA-Z0-9-]*(?:\s[^<>]*)?/?>\s*$")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
# Only a numbered list that starts with 1 can follow prose directly, so a wrapped "2019." is prose.
_LIST_AFTER_PROSE_RE = re.compile(r"^\s*(?:[-*+]|1[.)])\s+")
_THEMATIC_BREAK_RE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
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
    """A classified block. Quotes, HTML, breaks, and link definitions use CODE to stay verbatim."""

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


def _verbatim_end(line: str) -> re.Pattern[str] | None:
    """Return the closing pattern if line opens a fence or raw HTML that may hold blank lines."""
    if fence := _FENCE_OPEN_RE.match(line):
        marks = fence.group(2)
        return re.compile(rf"^[ \t]*{re.escape(marks[0])}{{{len(marks)},}}[ \t]*$")
    if html := _HTML_RAW_RE.match(line):
        end = re.compile("-->" if html.group(1) else rf"</{html.group(2)}>", re.IGNORECASE)
        return None if end.search(line, html.end()) else end
    return None


def _interrupts_prose(lines: list[str], idx: int) -> bool:
    """Return True if lines[idx] ends a prose paragraph without a blank line before it."""
    line = lines[idx]
    return bool(
        not line.strip()
        or _FENCE_OPEN_RE.match(line)
        or line.strip().startswith("$$")
        or _FIGURE_RE.match(line)
        or _LIST_AFTER_PROSE_RE.match(line)
        or _THEMATIC_BREAK_RE.match(line)
        or _QUOTE_RE.match(line)
        or _HTML_RAW_RE.match(line)
        or _HTML_BLOCK_RE.match(line)
        or _is_table_start(lines, idx)
    )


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

        # Fenced code block, or raw HTML that runs to its closing tag
        end_re = _verbatim_end(line)
        if end_re is not None or _HTML_RAW_RE.match(line):
            buf = [line]
            i += 1
            while end_re is not None and i < n:
                buf.append(lines[i])
                i += 1
                if end_re.search(buf[-1]):
                    break
            blocks.append(_RawBlock(kind=ParagraphKind.CODE, text="\n".join(buf)))
            continue

        # Thematic break
        if _THEMATIC_BREAK_RE.match(line):
            blocks.append(_RawBlock(kind=ParagraphKind.CODE, text=line))
            i += 1
            continue

        # HTML block, which runs to the next blank line
        if _HTML_BLOCK_RE.match(line) or _HTML_LONE_TAG_RE.match(line):
            buf = []
            while i < n and lines[i].strip():
                buf.append(lines[i])
                i += 1
            blocks.append(_RawBlock(kind=ParagraphKind.CODE, text="\n".join(buf)))
            continue

        # Blockquote, including unmarked continuation lines
        if _QUOTE_RE.match(line):
            buf = []
            while i < n and (_QUOTE_RE.match(lines[i]) or not _interrupts_prose(lines, i)):
                buf.append(lines[i])
                i += 1
            blocks.append(_RawBlock(kind=ParagraphKind.CODE, text="\n".join(buf)))
            continue

        # Link definitions
        if _LINK_DEF_RE.match(line):
            buf = []
            while i < n and _LINK_DEF_RE.match(lines[i]):
                buf.append(lines[i])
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

        # Indented code, or the indented continuation of a list item
        if _INDENTED_CODE_RE.match(line):
            buf = []
            while i < n and (not lines[i].strip() or _INDENTED_CODE_RE.match(lines[i])):
                buf.append(lines[i])
                i += 1
            after_list = bool(blocks) and blocks[-1].kind == ParagraphKind.LIST
            kind = ParagraphKind.LIST if after_list else ParagraphKind.CODE
            blocks.append(_RawBlock(kind=kind, text="\n".join(buf).rstrip()))
            continue

        # Regular prose paragraph
        buf = [line]
        i += 1
        while i < n and not _interrupts_prose(lines, i):
            buf.append(lines[i])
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
    """Split Markdown body by headings (outside code and raw HTML) into a _SectionDraft tree."""
    lines = body.splitlines()
    roots: list[_SectionDraft] = []
    stack: list[_SectionDraft] = []
    current_lines: list[str] = []
    verbatim_end: re.Pattern[str] | None = None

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

    def _open_section(level: int, heading: str) -> None:
        _flush_lines()
        draft = _SectionDraft(level=level, heading=heading)
        while stack and stack[-1].level >= level:
            stack.pop()
        if stack:
            stack[-1].children.append(draft)
        else:
            roots.append(draft)
        stack.append(draft)

    for line in lines:
        if verbatim_end is not None:
            current_lines.append(line)
            if verbatim_end.search(line):
                verbatim_end = None
            continue

        verbatim_end = _verbatim_end(line)
        if verbatim_end is not None:
            current_lines.append(line)
            continue

        heading_match = _HEADING_RE.match(line)
        if heading_match:
            _open_section(len(heading_match.group(1)), heading_match.group(2).strip() or "Untitled")
            continue

        # An underline turns the prose paragraph right above it into a heading
        underline = _SETEXT_RE.match(line)
        if underline and current_lines and current_lines[-1].strip():
            above = _parse_blocks(current_lines)[-1]
            if above.kind == ParagraphKind.PROSE:
                del current_lines[-len(above.text.splitlines()) :]
                _open_section(
                    1 if underline.group(1)[0] == "=" else 2, " ".join(above.text.split())
                )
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


def import_markdown_to_dir(md_path: Path, output_dir: Path, *, force: bool = False) -> Path:
    """Import a Markdown file into a ready-to-load sowhat project directory.

    Writes doc.yaml, one YAML file per top-level section, and empty
    facts.yaml, glossary.yaml, and waivers.yaml files. Returns the path
    to the written doc.yaml. Raises `FileExistsError` before writing anything when
    doc.yaml or a section file exists, unless `force` is set.
    """
    md_text = md_path.read_text(encoding="utf-8")
    doc_id = _slugify(md_path.stem, max_words=4, fallback="imported")
    document = import_markdown(md_text, doc_id=doc_id)

    section_files = [section_filename(section.id) for section in document.sections]
    if not force:
        for filename in ("doc.yaml", *section_files):
            if (output_dir / filename).exists():
                raise FileExistsError(
                    f"{output_dir / filename} already exists. Nothing was written. "
                    "Use --force to overwrite the existing project."
                )

    output_dir.mkdir(parents=True, exist_ok=True)
    for section, filename in zip(document.sections, section_files, strict=True):
        save_section(section, output_dir / filename)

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
