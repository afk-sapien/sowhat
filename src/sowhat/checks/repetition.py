"""Cross-section repetition (X03) and redundancy/coherence prefilters."""

from __future__ import annotations

import re

from sowhat.config import SowhatConfig
from sowhat.graph import DocumentGraph, NodeEntry
from sowhat.model import Paragraph, Project, Sentence
from sowhat.report import Finding

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:/[a-z0-9]+)?")

_STOPWORDS = frozenset(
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
        "has",
        "have",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "so",
        "that",
        "the",
        "their",
        "them",
        "these",
        "they",
        "this",
        "those",
        "to",
        "using",
        "with",
    }
)

_RELATION_WHY_PATTERNS = {
    "opens": re.compile(
        r"^(?:opens?|introduces?|starts?)\s+(?:the\s+)?(?:section|paragraph|doc|document)\.?$", re.I
    ),
    "elaborates": re.compile(r"^elaborat(?:es|ing)\s+(?:on\s+)?[a-z0-9._-]+\.?$", re.I),
    "continues": re.compile(r"^continu(?:es|ing)\s+(?:from\s+)?[a-z0-9._-]+\.?$", re.I),
    "supports": re.compile(r"^support(?:s|ing)\s+[a-z0-9._-]+\.?$", re.I),
    "answers": re.compile(r"^answer(?:s|ing)\s+[a-z0-9._-]+\.?$", re.I),
    "raises": re.compile(r"^rais(?:es|ing)\s+(?:from\s+)?[a-z0-9._-]+\.?$", re.I),
    "results": re.compile(r"^result(?:s|ing)\s+(?:from\s+)?[a-z0-9._-]+\.?$", re.I),
    "contrasts": re.compile(r"^contrast(?:s|ing)\s+(?:with\s+)?[a-z0-9._-]+\.?$", re.I),
    "limits": re.compile(r"^limit(?:s|ing)\s+[a-z0-9._-]+\.?$", re.I),
    "exemplifies": re.compile(r"^exemplif(?:ies|ying)\s+[a-z0-9._-]+\.?$", re.I),
}

_SETUP_LIST_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9/-]*(?:\s+[A-Za-z][A-Za-z0-9/-]*){0,3})"
    r"(?:,\s+[A-Za-z][A-Za-z0-9/-]*(?:\s+[A-Za-z][A-Za-z0-9/-]*){0,3})+"
    r",\s+(?:and|or)\s+"
    r"([A-Za-z][A-Za-z0-9/-]*(?:\s+[A-Za-z][A-Za-z0-9/-]*){0,3})"
)


def content_tokens(text: str | None) -> list[str]:
    """Extract normalized non-stopword tokens from text."""
    if not text:
        return []
    cleaned = re.sub(r"\[@[^\]]+\]", " ", text)
    tokens = _TOKEN_RE.findall(cleaned.lower())
    return [t for t in tokens if t not in _STOPWORDS and (len(t) > 1 or "/" in t)]


def _ngrams(tokens: list[str], n: int = 2) -> set[tuple[str, ...]]:
    if len(tokens) < n:
        return set()
    return {tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def _jaccard(a: set[object], b: set[object]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _make_finding(
    code: str,
    node: str,
    message: str,
    config: SowhatConfig,
    *,
    source: str,
    evidence: list[str] | None = None,
    sentence: int | None = None,
) -> Finding:
    return Finding(
        code=code,
        node=node,
        severity=config.severity_for(code),
        message=message,
        evidence=evidence or [],
        source=source,
        sentence=sentence,
    )


def _check_x03_repeated_content(
    graph: DocumentGraph,
    config: SowhatConfig,
) -> list[Finding]:
    """Detect near-identical long phrases/feature lists repeated across top-level sections."""
    findings: list[Finding] = []
    if len(graph.top_sections) < 2:
        return findings

    # Precompute content bigrams per sentence grouped by top-level section
    sent_bigrams: list[tuple[NodeEntry, set[tuple[str, ...]]]] = []
    for sent_entry in graph.sentences:
        if not isinstance(sent_entry.node, Sentence):
            continue
        toks = content_tokens(sent_entry.node.text)
        bgs = _ngrams(toks, 2)
        if len(bgs) >= 5:
            sent_bigrams.append((sent_entry, bgs))

    flagged_sections: set[str] = set()
    for i, (later_entry, later_bgs) in enumerate(sent_bigrams):
        if later_entry.top_section_id in flagged_sections:
            continue
        for earlier_entry, earlier_bgs in sent_bigrams[:i]:
            if earlier_entry.top_section_id == later_entry.top_section_id:
                continue
            shared = len(earlier_bgs & later_bgs)
            if shared < 5:
                continue
            jacc = shared / len(earlier_bgs | later_bgs)
            overlap = shared / min(len(earlier_bgs), len(later_bgs))
            if jacc >= 0.55 or (overlap >= 0.70 and shared >= 6):
                flagged_sections.add(later_entry.top_section_id)
                findings.append(
                    _make_finding(
                        "X03",
                        later_entry.top_section_id,
                        f"Section {later_entry.top_section_id!r} repeats content from section "
                        f"{earlier_entry.top_section_id!r} ({earlier_entry.id} -> {later_entry.id}, "
                        f"bigram Jaccard {jacc:.2f}).",
                        config,
                        source="deterministic:repetition",
                        evidence=[
                            f"earlier_section={earlier_entry.top_section_id}",
                            f"earlier_sentence={earlier_entry.id}",
                            f"sentence={later_entry.id}",
                            f"jaccard={jacc:.2f}",
                        ],
                    )
                )
                break

    return findings


def _collect_repetition_prefilters(
    graph: DocumentGraph,
    config: SowhatConfig,
) -> list[Finding]:
    """Collect prefilter candidates for S02, P07, L04, L09, X05, and X06."""
    findings: list[Finding] = []

    # S02: restates (within same paragraph, later sentence overlaps heavily with earlier sentence)
    for para_entry in graph.paragraphs:
        if not isinstance(para_entry.node, Paragraph) or len(para_entry.node.sentences) < 2:
            continue
        sent_entries = graph.children_of(para_entry.id, "sentence")
        tok_sets: list[tuple[NodeEntry, set[str]]] = []
        for se in sent_entries:
            if isinstance(se.node, Sentence):
                tok_sets.append((se, set(content_tokens(se.node.text))))
        for idx in range(1, len(tok_sets)):
            cur_entry, cur_toks = tok_sets[idx]
            if len(cur_toks) < 4:
                continue
            for prev_entry, prev_toks in tok_sets[:idx]:
                if len(prev_toks) < 4:
                    continue
                inter = cur_toks & prev_toks
                jacc = len(inter) / len(cur_toks | prev_toks)
                containment = len(inter) / min(len(cur_toks), len(prev_toks))
                if jacc >= 0.40 or (containment >= 0.38 and len(inter) >= 4):
                    findings.append(
                        _make_finding(
                            "S02",
                            cur_entry.id,
                            f"Sentence {cur_entry.id!r} heavily overlaps earlier sentence "
                            f"{prev_entry.id!r} ({len(inter)} shared content terms).",
                            config,
                            source="prefilter:repetition",
                            evidence=[f"earlier={prev_entry.id}", f"shared={len(inter)}"],
                            sentence=cur_entry.sentence_index_in_doc,
                        )
                    )
                    break

    # P07: duplicate-claim (paragraphs with highly overlapping claims)
    para_claims: list[tuple[NodeEntry, set[str]]] = [
        (pe, set(content_tokens(pe.node.claim))) for pe in graph.paragraphs
    ]
    for i in range(1, len(para_claims)):
        cur_p, cur_toks = para_claims[i]
        if len(cur_toks) < 3:
            continue
        for prev_p, prev_toks in para_claims[:i]:
            if len(prev_toks) < 3:
                continue
            jacc = _jaccard(cur_toks, prev_toks)
            if jacc >= 0.55:
                findings.append(
                    _make_finding(
                        "P07",
                        cur_p.id,
                        f"Paragraph {cur_p.id!r} claim closely matches paragraph {prev_p.id!r} "
                        f"(Jaccard {jacc:.2f}).",
                        config,
                        source="prefilter:repetition",
                        evidence=[f"earlier={prev_p.id}", f"jaccard={jacc:.2f}"],
                    )
                )
                break

    # L04: empty-why (why restates relation name or copies node text/claim verbatim)
    for entry in graph.entries:
        rel_name = entry.node.link.rel.value
        why = entry.node.link.why.strip()
        why_pat = _RELATION_WHY_PATTERNS.get(rel_name)
        is_empty = bool(why_pat and why_pat.match(why))
        if not is_empty:
            why_toks = set(content_tokens(why))
            claim_toks = set(content_tokens(entry.node.claim))
            if (why_toks and len(why_toks) <= 3 and rel_name in why.lower()) or (
                len(why_toks) >= 4 and claim_toks and _jaccard(why_toks, claim_toks) >= 0.85
            ):
                is_empty = True
        if is_empty:
            findings.append(
                _make_finding(
                    "L04",
                    entry.id,
                    f"Link reason {why!r} appears to restate the relation or claim.",
                    config,
                    source="prefilter:repetition",
                    evidence=[f"rel={rel_name}", f"why={why}"],
                    sentence=entry.sentence_index_in_doc,
                )
            )

    # L09: unused-setup (sentence enumerates >=3 list items never picked up later in paragraph)
    for para_entry in graph.paragraphs:
        sent_entries = graph.children_of(para_entry.id, "sentence")
        if len(sent_entries) < 3:
            continue
        for idx, se in enumerate(sent_entries[:-1]):
            if not isinstance(se.node, Sentence) or not se.node.text:
                continue
            match = _SETUP_LIST_RE.search(se.node.text)
            if not match:
                continue
            list_span = match.group(0)
            # Split items on comma / and / or
            raw_items = [
                part.strip()
                for part in re.split(r",\s*(?:and|or)\s+|,\s*", list_span)
                if part.strip()
            ]
            if len(raw_items) < 3:
                continue
            item_heads: list[str] = []
            for item in raw_items:
                toks = content_tokens(item)
                if toks:
                    item_heads.append(toks[-1])
            if len(item_heads) < 3:
                continue
            later_text = " ".join(
                (later.node.text or "")
                for later in sent_entries[idx + 1 :]
                if isinstance(later.node, Sentence)
            ).lower()
            reused = sum(1 for head in item_heads if head[:5] in later_text)
            if reused == 0:
                findings.append(
                    _make_finding(
                        "L09",
                        se.id,
                        f"Sentence {se.id!r} introduces list ({', '.join(raw_items)}) "
                        "that later sentences in the paragraph do not reference.",
                        config,
                        source="prefilter:repetition",
                        evidence=raw_items,
                        sentence=se.sentence_index_in_doc,
                    )
                )

    # X05 (broken-promise) & X06 (unannounced) for multi-section documents
    if len(graph.top_sections) >= 2:
        first_sec = graph.top_sections[0]
        first_heading = first_sec.node.heading.strip().lower()  # type: ignore[union-attr]
        if first_heading in {"summary", "introduction", "abstract", "overview"}:
            first_sec_tokens = set(content_tokens(first_sec.node.claim))
            for se in graph.sentences:
                if se.top_section_id == first_sec.id and isinstance(se.node, Sentence):
                    first_sec_tokens.update(content_tokens(se.node.text))

            later_all_tokens: set[str] = set()
            later_by_sec: dict[str, set[str]] = {}
            for sec_entry in graph.top_sections[1:]:
                sec_toks = set(content_tokens(sec_entry.node.claim))
                for se in graph.sentences:
                    if se.top_section_id == sec_entry.id and isinstance(se.node, Sentence):
                        sec_toks.update(content_tokens(se.node.text))
                later_by_sec[sec_entry.id] = sec_toks
                later_all_tokens.update(sec_toks)

            # X05: summary sentence has distinctive terms absent from all later sections
            for se in graph.sentences:
                if se.top_section_id != first_sec.id or not isinstance(se.node, Sentence):
                    continue
                s_toks = set(content_tokens(se.node.claim))
                if len(s_toks) >= 4 and len(s_toks & later_all_tokens) == 0:
                    findings.append(
                        _make_finding(
                            "X05",
                            first_sec.id,
                            f"Opening section sentence {se.id!r} makes a claim whose terms do not "
                            "appear in later sections.",
                            config,
                            source="prefilter:repetition",
                            evidence=[f"sentence={se.id}"],
                        )
                    )

            # X06: later section's claim has zero overlap with opening section
            for sec_entry in graph.top_sections[1:]:
                claim_toks = set(content_tokens(sec_entry.node.claim))
                if len(claim_toks) >= 4 and len(claim_toks & first_sec_tokens) == 0:
                    findings.append(
                        _make_finding(
                            "X06",
                            sec_entry.id,
                            f"Section {sec_entry.id!r} claim has no lexical overlap with "
                            f"{first_sec.id!r}.",
                            config,
                            source="prefilter:repetition",
                            evidence=[f"summary={first_sec.id}"],
                        )
                    )

    return findings


def check_repetition(
    project: Project,
    graph: DocumentGraph,
    config: SowhatConfig,
    *,
    include_prefilters: bool = False,
) -> list[Finding]:
    """Run X03 deterministic cross-section check and optional repetition prefilters."""
    del project
    findings = _check_x03_repeated_content(graph, config)
    if include_prefilters:
        findings.extend(_collect_repetition_prefilters(graph, config))
    return findings
