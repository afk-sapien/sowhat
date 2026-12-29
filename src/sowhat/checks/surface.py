"""Surface-level deterministic checks (S11, F03, S08, Y02) and prefilter nominations."""

from __future__ import annotations

import re

from sowhat.config import SowhatConfig
from sowhat.facts import Fact
from sowhat.graph import DocumentGraph
from sowhat.model import Paragraph, Project, Relation, Sentence
from sowhat.report import Finding

_HEDGE_PATCH_RE = re.compile(
    r"\b(most often|in general|for the most part|typically by|generally speaking|"
    r"in most cases|as a rule|by and large)\b",
    re.IGNORECASE,
)

_UNIVERSAL_ALL_RE = re.compile(r"\b(every|always|never|all)\b", re.IGNORECASE)
_UNIVERSAL_STRICT_RE = re.compile(r"\b(every|always|never)\b", re.IGNORECASE)

_UNIVERSAL_SCOPE_RE = re.compile(r"\b(every|each|all|any|always|never|universal)\b", re.IGNORECASE)
_NARROW_SCOPE_RE = re.compile(
    r"\b(only|except|excluding|unless|without|not (?:every|all|always))\b", re.IGNORECASE
)

_VAGUE_RE = re.compile(
    r"\b(plays a (?:key|crucial|vital|important|central) role|wide range of|"
    r"various aspects|in modern workflows|essential tool|powerful and flexible|"
    r"numerous benefits)\b",
    re.IGNORECASE,
)

_DEMONSTRATIVE_NP_RE = re.compile(
    r"\b(this|these|those)\s+([a-z][a-z-]{2,})(?:\s+([a-z][a-z-]{2,}))?",
    re.IGNORECASE,
)

_PASSIVE_RE = re.compile(
    r"\b(?:is|are|was|were|be|been|being)\s+(?:[a-z]+ly\s+)?([a-z]{3,}(?:ed|en|wn|ht|pt|nt|ld))\b",
    re.IGNORECASE,
)
_PASSIVE_ADJECTIVES = frozenset(
    {
        "based",
        "bounded",
        "connected",
        "defined",
        "derived",
        "fixed",
        "limited",
        "modified",
        "named",
        "related",
        "required",
        "shared",
        "unified",
        "valid",
    }
)

_CONNECTIVE_RE = re.compile(
    r"\b(so|then|thus|therefore|hence|consequently)\b",
    re.IGNORECASE,
)

_SIGNAL_MARKERS: dict[Relation, re.Pattern[str]] = {
    Relation.CONTRASTS: re.compile(
        r"\b(but|however|unlike|whereas|while|instead|rather than|although|yet|in contrast|"
        r"on the other hand|conversely|despite)\b",
        re.IGNORECASE,
    ),
    Relation.RESULTS: re.compile(
        r"\b(so|then|thus|therefore|hence|because|as a result|consequently|leading to|causing|"
        r"enabling|allows?|lets?|prevents?|yields?|produces?)\b",
        re.IGNORECASE,
    ),
    Relation.LIMITS: re.compile(
        r"\b(only|except|however|unless|requires?|cannot|does not|do not|restricted|"
        r"limited|fall back|falls back|outside|bound|precondition|caveat|not supported)\b",
        re.IGNORECASE,
    ),
}

_FINITE_VERB_HINT_RE = re.compile(
    r"\b(?:is|are|was|were|be|has|have|had|can|could|may|might|must|shall|should|will|would|"
    r"do|does|did|[a-z]{3,}(?:s|es|ed|ize|ise|ate))\b",
    re.IGNORECASE,
)

_BANNED_PUNCT_ALIASES: dict[str, str] = {
    "em-dash": "—",
    "em_dash": "—",
    "emdash": "—",
    "en-dash": "–",
    "en_dash": "–",
    "semicolon": ";",
    "exclamation": "!",
}

_LEADING_VERB_SPLIT_RE = re.compile(
    r"\b(?:is|are|was|were|has|have|had|can|will|must|should|performs?|computes?|calculates?|"
    r"carries?|reads?|writes?|returns?|uses?|provides?|identifies?|requires?|applies?|"
    r"removes?|detects?|solves?|encodes?|stores?|imputes?|flags?|partitions?|fuses?)\b",
    re.IGNORECASE,
)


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


def _has_narrow_scope(fact: Fact) -> bool:
    """Whether a fact declares a scope and neither the scope nor the statement is universal."""
    scope = (fact.scope or "").strip()
    if not scope:
        return False
    if _NARROW_SCOPE_RE.search(scope):
        return True
    return not (_UNIVERSAL_SCOPE_RE.search(scope) or _UNIVERSAL_ALL_RE.search(fact.statement))


def _strip_parentheticals(text: str) -> str:
    cleaned = re.sub(r"\[@[^\]]+\]", "", text)
    cleaned = re.sub(r"\([^)]*\)", "", cleaned)
    return cleaned


def extract_longest_inline_list(text: str) -> list[str]:
    """Return items of the longest comma/conjunction inline list in a sentence."""
    cleaned = _strip_parentheticals(text).strip().rstrip(".!?")
    best: list[str] = []

    for clause in re.split(r"[;:]", cleaned):
        parts = [p.strip() for p in clause.split(",") if p.strip()]
        if len(parts) < 3:
            continue

        # Walk comma segments to build contiguous short-item list runs
        run: list[str] = []
        for idx, part in enumerate(parts):
            words = part.split()
            has_conj_prefix = bool(re.match(r"^(?:and|or)\s+", part, re.IGNORECASE))
            if has_conj_prefix:
                item_text = re.sub(r"^(?:and|or)\s+", "", part, flags=re.IGNORECASE).strip()
                item_words = item_text.split()
                if 1 <= len(item_words) <= 8:
                    run.append(item_text)
                    if len(run) > len(best):
                        best = list(run)
                # Continue accumulating if nested list follows (e.g. "...and calculates mass, m/z, ...")
                continue

            if idx == 0:
                # First segment may contain a lead-in clause ("It computes mass") before first comma
                run = [part]
            elif 1 <= len(words) <= 7:
                # Check for non-Oxford final item "X and Y"
                if idx == len(parts) - 1 and re.search(r"\s+(?:and|or)\s+", part, re.IGNORECASE):
                    sub = re.split(r"\s+(?:and|or)\s+", part, maxsplit=1, flags=re.IGNORECASE)
                    run.extend(s.strip() for s in sub if s.strip())
                    if len(run) > len(best):
                        best = list(run)
                    run = []
                else:
                    run.append(part)
            else:
                # Long non-list clause breaks any current run
                run = [part] if len(words) <= 10 else []

    return best


def _leading_subject_tokens(text: str) -> set[str]:
    match = _LEADING_VERB_SPLIT_RE.search(text)
    prefix = text[: match.start()] if match else text[:40]
    stops = {"the", "a", "an", "in", "on", "for", "of", "to", "with", "that", "this", "it"}
    return {
        tok for tok in re.findall(r"[a-z0-9]+", prefix.lower()) if tok not in stops and len(tok) > 1
    }


def _check_surface_deterministic(
    project: Project,
    graph: DocumentGraph,
    config: SowhatConfig,
) -> list[Finding]:
    findings: list[Finding] = []
    facts_by_id = {f.id: f for f in project.facts}

    banned_chars: list[tuple[str, str]] = []
    for item in config.banned_punctuation:
        needle = _BANNED_PUNCT_ALIASES.get(item.strip().lower(), item)
        if needle:
            banned_chars.append((item, needle))

    for sent_entry in graph.sentences:
        if not isinstance(sent_entry.node, Sentence):
            continue
        sent = sent_entry.node
        text = sent.text or ""

        # S08: hedge-patch (explicit bolted-on hedge phrases)
        hedge_match = _HEDGE_PATCH_RE.search(text)
        if hedge_match:
            phrase = hedge_match.group(1)
            findings.append(
                _make_finding(
                    "S08",
                    sent.id,
                    f"Sentence uses bolted-on hedge qualifier {phrase!r}.",
                    config,
                    source="deterministic:surface",
                    evidence=[f"hedge={phrase}"],
                    sentence=sent_entry.sentence_index_in_doc,
                )
            )

        # F03: universal quantifier when a cited fact has a narrower scope
        univ_match = _UNIVERSAL_ALL_RE.search(text) or _UNIVERSAL_ALL_RE.search(sent.claim)
        if univ_match:
            scoped_facts = [
                facts_by_id[fid]
                for fid in sent.facts
                if fid in facts_by_id and _has_narrow_scope(facts_by_id[fid])
            ]
            if scoped_facts:
                scopes = [f"{f.id} ({f.scope})" for f in scoped_facts]
                findings.append(
                    _make_finding(
                        "F03",
                        sent.id,
                        f"Universal quantifier {univ_match.group(1)!r} conflicts with narrower "
                        f"fact scope: {', '.join(scopes)}.",
                        config,
                        source="deterministic:surface",
                        evidence=[f"quantifier={univ_match.group(1)}", *scopes],
                        sentence=sent_entry.sentence_index_in_doc,
                    )
                )

        # Y02: configurable banned punctuation
        for label, needle in banned_chars:
            if needle in text:
                findings.append(
                    _make_finding(
                        "Y02",
                        sent.id,
                        f"Sentence uses banned punctuation {label!r}.",
                        config,
                        source="deterministic:surface",
                        evidence=[f"banned={label}"],
                        sentence=sent_entry.sentence_index_in_doc,
                    )
                )

    return findings


def _collect_surface_prefilters(
    project: Project,
    graph: DocumentGraph,
    config: SowhatConfig,
) -> list[Finding]:
    """Collect prefilter candidates for S05, S06, S09, S14, L07, L08, P01, and F03."""
    findings: list[Finding] = []
    facts_by_id = {f.id: f for f in project.facts}

    for para_entry in graph.paragraphs:
        if not isinstance(para_entry.node, Paragraph):
            continue
        para = para_entry.node

        # P01: paragraph claim looks like a topic with no finite verb
        claim_words = para.claim.strip().split()
        if len(claim_words) <= 6 and not _FINITE_VERB_HINT_RE.search(para.claim):
            findings.append(
                _make_finding(
                    "P01",
                    para.id,
                    f"Paragraph claim {para.claim!r} appears to be a topic rather than a proposition.",
                    config,
                    source="prefilter:surface",
                    evidence=[f"claim={para.claim}"],
                )
            )

        sent_entries = graph.children_of(para.id, "sentence")
        for idx, se in enumerate(sent_entries):
            if not isinstance(se.node, Sentence):
                continue
            sent = se.node
            text = sent.text or ""

            # S11 prefilter: inline list exceeding max_list_items (confirmed by J5)
            items = extract_longest_inline_list(text)
            if len(items) > config.max_list_items:
                findings.append(
                    _make_finding(
                        "S11",
                        sent.id,
                        f"Sentence contains an inline list with {len(items)} items "
                        f"(max {config.max_list_items}); verify with J5 whether overloaded.",
                        config,
                        source="prefilter:surface",
                        evidence=[f"items={len(items)}", *items[:8]],
                        sentence=se.sentence_index_in_doc,
                    )
                )
            prev_text = (
                (sent_entries[idx - 1].node.text or "")
                if idx > 0 and isinstance(sent_entries[idx - 1].node, Sentence)
                else ""
            )

            # S05: vague filler phrases
            vague_match = _VAGUE_RE.search(text)
            if vague_match:
                findings.append(
                    _make_finding(
                        "S05",
                        sent.id,
                        f"Sentence contains vague phrase {vague_match.group(1)!r}.",
                        config,
                        source="prefilter:surface",
                        evidence=[f"phrase={vague_match.group(1)}"],
                        sentence=se.sentence_index_in_doc,
                    )
                )

            # S06: wrong-subject heuristic (leading NP of text vs leading NP of claim)
            text_subj = _leading_subject_tokens(text)
            claim_subj = _leading_subject_tokens(sent.claim)
            if text_subj and claim_subj and not (text_subj & claim_subj):
                # Avoid nominating pronoun subjects ("It ...") that refer to the claim subject
                first_word = text.lstrip().split(" ", 1)[0].lower()
                if first_word not in {
                    "it",
                    "they",
                    "this",
                    "these",
                    "each",
                    "by",
                    "in",
                    "on",
                    "when",
                    "for",
                    "because",
                    "unlike",
                    "left",
                }:
                    findings.append(
                        _make_finding(
                            "S06",
                            sent.id,
                            f"Opening subject of text ({', '.join(sorted(text_subj))}) differs "
                            f"from claim subject ({', '.join(sorted(claim_subj))}).",
                            config,
                            source="prefilter:surface",
                            evidence=[
                                f"text_subject={' '.join(sorted(text_subj))}",
                                f"claim_subject={' '.join(sorted(claim_subj))}",
                            ],
                            sentence=se.sentence_index_in_doc,
                        )
                    )

            # S09: dangling demonstrative noun phrase ("this bookkeeping")
            for dm in _DEMONSTRATIVE_NP_RE.finditer(text):
                head1 = dm.group(2).lower()
                head2 = (dm.group(3) or "").lower()
                prior_window = (prev_text + " " + text[: dm.start()]).lower()
                # Check whether head noun stem appeared earlier
                stem1 = head1[:5]
                stem2 = head2[:5] if head2 else ""
                found = stem1 in prior_window or (bool(stem2) and stem2 in prior_window)
                if not found and head1 not in {
                    "way",
                    "case",
                    "step",
                    "approach",
                    "method",
                    "format",
                    "result",
                    "system",
                    "model",
                    "score",
                    "value",
                    "values",
                }:
                    phrase = f"{dm.group(1)} {dm.group(2)}"
                    findings.append(
                        _make_finding(
                            "S09",
                            sent.id,
                            f"Demonstrative phrase {phrase!r} has no lexical antecedent in the "
                            "preceding sentence.",
                            config,
                            source="prefilter:surface",
                            evidence=[f"demonstrative={phrase}"],
                            sentence=se.sentence_index_in_doc,
                        )
                    )
                    break

            # S14: passive voice without explicit "by" agent
            passive_match = _PASSIVE_RE.search(text)
            if passive_match:
                participle = passive_match.group(1).lower()
                after = text[passive_match.end() : passive_match.end() + 25].lower()
                if participle not in _PASSIVE_ADJECTIVES and not re.search(r"\bby\b", after):
                    findings.append(
                        _make_finding(
                            "S14",
                            sent.id,
                            f"Passive construction {passive_match.group(0)!r} may hide the actor.",
                            config,
                            source="prefilter:surface",
                            evidence=[f"passive={passive_match.group(0)}"],
                            sentence=se.sentence_index_in_doc,
                        )
                    )

            # L07: causal connective candidate
            conn_match = _CONNECTIVE_RE.search(text)
            if conn_match:
                findings.append(
                    _make_finding(
                        "L07",
                        sent.id,
                        f"Sentence uses causal connective {conn_match.group(1)!r} "
                        f"(declared relation: {sent.link.rel.value}).",
                        config,
                        source="prefilter:surface",
                        evidence=[
                            f"connective={conn_match.group(1)}",
                            f"rel={sent.link.rel.value}",
                        ],
                        sentence=se.sentence_index_in_doc,
                    )
                )

            # L08: missing discourse signal for contrasts / results / limits
            signal_pat = _SIGNAL_MARKERS.get(sent.link.rel)
            if signal_pat is not None and not signal_pat.search(text):
                findings.append(
                    _make_finding(
                        "L08",
                        sent.id,
                        f"Sentence links with {sent.link.rel.value!r} but has no explicit "
                        "discourse marker.",
                        config,
                        source="prefilter:surface",
                        evidence=[f"rel={sent.link.rel.value}"],
                        sentence=se.sentence_index_in_doc,
                    )
                )

            # F03 prefilter: universal quantifier without clear fact coverage
            univ_match = _UNIVERSAL_STRICT_RE.search(text) or _UNIVERSAL_STRICT_RE.search(
                sent.claim
            )
            if univ_match:
                if not sent.facts and not sent.cites:
                    findings.append(
                        _make_finding(
                            "F03",
                            sent.id,
                            f"Universal quantifier {univ_match.group(1)!r} has no supporting "
                            "fact or citation.",
                            config,
                            source="prefilter:surface",
                            evidence=[f"quantifier={univ_match.group(1)}"],
                            sentence=se.sentence_index_in_doc,
                        )
                    )
                elif sent.facts:
                    cited = [facts_by_id[fid] for fid in sent.facts if fid in facts_by_id]
                    if cited and not any(
                        _has_narrow_scope(f)
                        or (_UNIVERSAL_ALL_RE.search(f.statement) and not (f.scope or "").strip())
                        for f in cited
                    ):
                        findings.append(
                            _make_finding(
                                "F03",
                                sent.id,
                                f"Sentence uses universal quantifier {univ_match.group(1)!r}; "
                                "verify cited facts cover universal scope.",
                                config,
                                source="prefilter:surface",
                                evidence=[f"quantifier={univ_match.group(1)}", *sent.facts],
                                sentence=se.sentence_index_in_doc,
                            )
                        )

    return findings


def check_surface(
    project: Project,
    graph: DocumentGraph,
    config: SowhatConfig,
    *,
    include_prefilters: bool = False,
) -> list[Finding]:
    """Run deterministic surface checks (S11, S08, F03, Y02) and optional prefilters."""
    findings = _check_surface_deterministic(project, graph, config)
    if include_prefilters:
        findings.extend(_collect_surface_prefilters(project, graph, config))
    return findings
