"""Terminology and glossary checks: S16, X09, S15, and prefilter S17."""

from __future__ import annotations

import re

from sowhat.config import SowhatConfig
from sowhat.graph import DocumentGraph
from sowhat.model import Project, Sentence
from sowhat.report import Finding

# Matches an expansion phrase followed by a parenthetical abbreviation, e.g.
# "mass-to-charge ratio (m/z)", "Markov chain Monte Carlo (MCMC)",
# "short-term/long-term average (STA/LTA)".
_PAREN_DEF_RE = re.compile(
    r"\b([A-Za-z][A-Za-z0-9/-]*(?:[\s-]+[A-Za-z][A-Za-z0-9/-]*){1,6})\s*"
    r"\(([A-Za-z][A-Za-z0-9/.-]{1,12})\)"
)

_IGNORE_PAREN_TOKENS = frozenset({"e.g.", "i.e.", "etc.", "vs.", "cf.", "fig.", "eq."})

_CONTRAST_PREFIX_RE = re.compile(
    r"(?:\bnot|\bunlike|\brather than|\bdistinct from|\binstead of|\bversus|\bvs\.?)\s+$",
    re.IGNORECASE,
)


def _normalize_term(term: str) -> str:
    return " ".join(term.strip().lower().split())


def _is_plausible_abbreviation(token: str) -> bool:
    low = token.lower()
    if low in _IGNORE_PAREN_TOKENS:
        return False
    if token.isdigit():
        return False
    # Accept tokens with at least one uppercase letter (RFI, MCMC, BIDS, PCG) or slash (m/z, STA/LTA)
    return any(ch.isupper() for ch in token) or "/" in token


def _term_pattern(phrase: str) -> re.Pattern[str]:
    escaped = re.escape(phrase.strip())
    # Use non-alphanumeric boundaries so tokens like "m/z" or "STA/LTA" match cleanly
    return re.compile(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", re.IGNORECASE)


def _uses_term(text: str, own: list[re.Pattern[str]], forbidden: list[re.Pattern[str]]) -> bool:
    """Whether text uses a term on its own, not only inside a forbidden phrase."""
    taken = [m.span() for p in forbidden for m in p.finditer(text)]
    return any(
        not any(start <= m.start() and m.end() <= end for start, end in taken)
        for p in own
        for m in p.finditer(text)
    )


def _make_finding(
    code: str,
    node: str,
    message: str,
    config: SowhatConfig,
    *,
    source: str = "deterministic:terms",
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


def check_terms(
    project: Project,
    graph: DocumentGraph,
    config: SowhatConfig,
    *,
    include_prefilters: bool = False,
) -> list[Finding]:
    """Run S16, X09, S15 deterministic checks and optional S17 prefilter."""
    findings: list[Finding] = []

    # --- S16: double-definition (via defines: metadata or parenthetical abbreviation pattern) ---
    first_defined_by_term: dict[str, str] = {}
    emitted_s16: set[tuple[str, str]] = set()

    for sent_entry in graph.sentences:
        if not isinstance(sent_entry.node, Sentence):
            continue
        sent = sent_entry.node

        # 1. Explicit defines: entries
        for term in sent.defines:
            norm = _normalize_term(term)
            if norm in first_defined_by_term:
                key = (sent.id, norm)
                if key not in emitted_s16:
                    emitted_s16.add(key)
                    findings.append(
                        _make_finding(
                            "S16",
                            sent.id,
                            f"Term {term!r} is defined again in {sent.id!r} "
                            f"(already defined in {first_defined_by_term[norm]!r}).",
                            config,
                            evidence=[f"term={term}", f"first={first_defined_by_term[norm]}"],
                            sentence=sent_entry.sentence_index_in_doc,
                        )
                    )
            else:
                first_defined_by_term[norm] = sent.id

        # 2. Parenthetical abbreviation expansions in text
        text = sent.text or ""
        for match in _PAREN_DEF_RE.finditer(text):
            expansion, abbr = match.group(1), match.group(2)
            if not _is_plausible_abbreviation(abbr):
                continue
            norm = _normalize_term(abbr)
            if norm in first_defined_by_term and first_defined_by_term[norm] != sent.id:
                key = (sent.id, norm)
                if key not in emitted_s16:
                    emitted_s16.add(key)
                    findings.append(
                        _make_finding(
                            "S16",
                            sent.id,
                            f"Abbreviation {abbr!r} ({expansion}) is defined again in {sent.id!r} "
                            f"(already defined in {first_defined_by_term[norm]!r}).",
                            config,
                            evidence=[f"abbr={abbr}", f"first={first_defined_by_term[norm]}"],
                            sentence=sent_entry.sentence_index_in_doc,
                        )
                    )
            elif norm not in first_defined_by_term:
                first_defined_by_term[norm] = sent.id

    # Build top-level section ordering for X09
    top_sec_order = {sec.id: idx for idx, sec in enumerate(graph.top_sections)}

    # --- X09: late-definition & S17 prefilter: undefined-term ---
    for entry in project.glossary:
        norm_term = _normalize_term(entry.term)
        variants = [entry.term, *entry.aliases_allowed]
        patterns = [_term_pattern(v) for v in variants if v.strip()]

        # Find first sentence listing this term in defines:
        def_sent_entry = None
        for sent_entry in graph.sentences:
            if not isinstance(sent_entry.node, Sentence):
                continue
            defined_norms = {_normalize_term(t) for t in sent_entry.node.defines}
            if norm_term in defined_norms:
                def_sent_entry = sent_entry
                break

        if def_sent_entry is not None:
            def_sec_order = top_sec_order.get(def_sent_entry.top_section_id, 0)
            flagged_sections: set[str] = set()
            for sent_entry in graph.sentences:
                if not isinstance(sent_entry.node, Sentence):
                    continue
                sec_ord = top_sec_order.get(sent_entry.top_section_id, 0)
                if sec_ord >= def_sec_order:
                    break
                text = sent_entry.node.text or ""
                if any(pat.search(text) for pat in patterns):
                    sec_id = sent_entry.top_section_id
                    if sec_id not in flagged_sections:
                        flagged_sections.add(sec_id)
                        findings.append(
                            _make_finding(
                                "X09",
                                sec_id,
                                f"Glossary term {entry.term!r} is used in section {sec_id!r} "
                                f"({sent_entry.id}) before being defined in section "
                                f"{def_sent_entry.top_section_id!r} ({def_sent_entry.id}).",
                                config,
                                evidence=[
                                    f"term={entry.term}",
                                    f"used_in={sent_entry.id}",
                                    f"defined_in={def_sent_entry.id}",
                                ],
                            )
                        )
        elif include_prefilters:
            # S17 prefilter: term appears in text with no defines: anywhere before/at first use
            for sent_entry in graph.sentences:
                if not isinstance(sent_entry.node, Sentence):
                    continue
                text = sent_entry.node.text or ""
                if any(pat.search(text) for pat in patterns):
                    # Skip if inline parenthetical definition introduces it
                    inline_abbrs = {
                        _normalize_term(m.group(2))
                        for m in _PAREN_DEF_RE.finditer(text)
                        if _is_plausible_abbreviation(m.group(2))
                    }
                    if norm_term not in inline_abbrs:
                        findings.append(
                            _make_finding(
                                "S17",
                                sent_entry.id,
                                f"Glossary term {entry.term!r} is used without an earlier definition.",
                                config,
                                source="prefilter:terms",
                                evidence=[f"term={entry.term}"],
                                sentence=sent_entry.sentence_index_in_doc,
                            )
                        )
                    break

    # --- S15: term-drift (text moves from a glossary term to a phrase that means something else) ---
    # A confusable phrase is correct when it means itself. Drift needs both names in the document,
    # and a sentence that uses both is telling them apart. J5 judges the remaining cases.
    for entry in project.glossary:
        own_patterns = [_term_pattern(t) for t in (entry.term, *entry.aliases_allowed) if t.strip()]
        forbidden_patterns = {f: _term_pattern(f) for f in entry.not_the_same_as if f.strip()}
        all_forbidden = list(forbidden_patterns.values())
        texts = [s.node.text or "" for s in graph.sentences if isinstance(s.node, Sentence)]
        if not any(_uses_term(t, own_patterns, all_forbidden) for t in texts):
            continue
        for forbidden, pat in forbidden_patterns.items():
            for sent_entry in graph.sentences:
                if not isinstance(sent_entry.node, Sentence):
                    continue
                text = sent_entry.node.text or ""
                if _uses_term(text, own_patterns, all_forbidden):
                    continue
                for match in pat.finditer(text):
                    prefix = text[max(0, match.start() - 25) : match.start()]
                    if _CONTRAST_PREFIX_RE.search(prefix):
                        continue
                    findings.append(
                        _make_finding(
                            "S15",
                            sent_entry.id,
                            f"Sentence uses {forbidden!r}, which the glossary marks as "
                            f"not_the_same_as {entry.term!r}.",
                            config,
                            evidence=[f"term={entry.term}", f"forbidden={forbidden}"],
                            sentence=sent_entry.sentence_index_in_doc,
                        )
                    )
                    break

    return findings
