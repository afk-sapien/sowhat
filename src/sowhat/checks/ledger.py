"""Fact-ledger and verification checks: F07, F05, F06, and prefilter F02."""

from __future__ import annotations

import re
from typing import Any

from sowhat.config import SowhatConfig
from sowhat.facts import FactValueRange, Verifier, hash_text
from sowhat.graph import DocumentGraph
from sowhat.model import Project, Sentence
from sowhat.report import Finding

_RANGE_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d[\d,]*(?:\.\d+)?)\s*(?:to|–|—|-)\s*(\d[\d,]*(?:\.\d+)?)(?![A-Za-z0-9]|\.\d)",
    re.IGNORECASE,
)

# Standalone numbers (excluding version numbers like "ProForma 2.1", identifiers like "1D", or citations)
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9.-])(\d[\d,]*(?:\.\d+)?)(?![A-Za-z0-9]|\.\d)")

_QUANT_CLAIM_RE = re.compile(
    r"\b(?:\d+(?:\.\d+)?\s*(?:x|%|percent|times|fold|gb|mb|kb|tb|ms|hz|seconds?|minutes?|"
    r"hours?|orders? of magnitude)|outperforms?|faster|slower|reduces?|eliminates?|"
    r"benchmark|speedup)\b",
    re.IGNORECASE,
)


def _parse_number(raw: str) -> float:
    return float(raw.replace(",", ""))


def _extract_bounds(value: Any) -> tuple[float | None, float | None, float | None]:
    """Return (exact, min_val, max_val) from a Fact.value field."""
    if isinstance(value, bool) or value is None:
        return (None, None, None)
    if isinstance(value, (int, float)):
        return (float(value), None, None)
    if isinstance(value, FactValueRange):
        return (
            float(value.exact) if value.exact is not None else None,
            float(value.min) if value.min is not None else None,
            float(value.max) if value.max is not None else None,
        )
    if isinstance(value, dict):
        exact = value.get("exact")
        min_v = value.get("min")
        max_v = value.get("max")
        return (
            float(exact)
            if isinstance(exact, (int, float)) and not isinstance(exact, bool)
            else None,
            float(min_v)
            if isinstance(min_v, (int, float)) and not isinstance(min_v, bool)
            else None,
            float(max_v)
            if isinstance(max_v, (int, float)) and not isinstance(max_v, bool)
            else None,
        )
    return (None, None, None)


def _agrees(stated: tuple[float, float], value: Any) -> bool:
    """Whether a stated range, or a number given as (n, n), agrees with a Fact.value field."""
    exact, min_v, max_v = _extract_bounds(value)
    low, high = stated
    if exact is not None:
        return abs(low - exact) <= 1e-6 and abs(high - exact) <= 1e-6
    if min_v is None and max_v is None:
        return False
    if low == high:
        return (min_v is None or low >= min_v - 1e-6) and (max_v is None or low <= max_v + 1e-6)
    return (min_v is None or abs(low - min_v) <= 1e-6) and (
        max_v is None or abs(high - max_v) <= 1e-6
    )


def _strip_citations_and_versions(text: str) -> str:
    cleaned = re.sub(r"\[@[^\]]+\]", " ", text)
    # Remove version tags like "ProForma 2.1" or "Python 3.12"
    cleaned = re.sub(r"\b[A-Z][A-Za-z0-9_-]+\s+\d+\.\d+(?:\.\d+)?\b", " ", cleaned)
    return cleaned


def _make_finding(
    code: str,
    node: str,
    message: str,
    config: SowhatConfig,
    *,
    source: str = "deterministic:ledger",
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


def check_ledger(
    project: Project,
    graph: DocumentGraph,
    config: SowhatConfig,
    *,
    include_prefilters: bool = False,
) -> list[Finding]:
    """Run F07, F05, F06 deterministic checks and optional F02 prefilter."""
    findings: list[Finding] = []
    facts_by_id = {f.id: f for f in project.facts}
    verified_by_node = {v.node: v for v in project.verified}

    for sent_entry in graph.sentences:
        if not isinstance(sent_entry.node, Sentence):
            continue
        sent = sent_entry.node
        text = sent.text or ""

        # F07: unverified or missing fact
        for fid in sent.facts:
            fact = facts_by_id.get(fid)
            if fact is None:
                findings.append(
                    _make_finding(
                        "F07",
                        sent.id,
                        f"Sentence cites fact {fid!r}, which does not exist in facts.yaml.",
                        config,
                        evidence=[f"missing_fact={fid}"],
                        sentence=sent_entry.sentence_index_in_doc,
                    )
                )
            elif fact.verified_by == Verifier.AGENT:
                findings.append(
                    _make_finding(
                        "F07",
                        sent.id,
                        f"Sentence relies on fact {fid!r}, which is verified only by an agent.",
                        config,
                        evidence=[f"fact={fid}", "verified_by=agent"],
                        sentence=sent_entry.sentence_index_in_doc,
                    )
                )
            elif fact.value is not None:
                # F06: stale-number against numeric fact value/range
                exact, min_v, max_v = _extract_bounds(fact.value)
                cleaned = _strip_citations_and_versions(text)
                ranges = [
                    (_parse_number(m.group(1)), _parse_number(m.group(2)))
                    for m in _RANGE_RE.finditer(cleaned)
                ]
                numbers = [_parse_number(m.group(1)) for m in _NUMBER_RE.finditer(cleaned)]

                if exact is not None and numbers:
                    if not any(abs(n - exact) <= 1e-6 for n in numbers):
                        findings.append(
                            _make_finding(
                                "F06",
                                sent.id,
                                f"Numbers in sentence ({numbers}) do not match fact {fid!r} "
                                f"exact value ({exact}).",
                                config,
                                evidence=[f"fact={fid}", f"expected={exact}", f"found={numbers}"],
                                sentence=sent_entry.sentence_index_in_doc,
                            )
                        )
                elif (min_v is not None or max_v is not None) and (ranges or numbers):
                    # One matching value is enough, and values of other cited facts do not count
                    single = _NUMBER_RE.findall(_RANGE_RE.sub(" ", cleaned))
                    stated = ranges + [(_parse_number(n), _parse_number(n)) for n in single]
                    others = [
                        facts_by_id[o].value for o in sent.facts if o != fid and o in facts_by_id
                    ]
                    unexplained = [s for s in stated if not any(_agrees(s, v) for v in others)]
                    if unexplained and not any(_agrees(s, fact.value) for s in stated):
                        findings.append(
                            _make_finding(
                                "F06",
                                sent.id,
                                f"Numeric values in sentence ({numbers}) conflict with fact "
                                f"{fid!r} range ({min_v}..{max_v}).",
                                config,
                                evidence=[
                                    f"fact={fid}",
                                    f"expected_range={min_v}..{max_v}",
                                    f"found={numbers}",
                                ],
                                sentence=sent_entry.sentence_index_in_doc,
                            )
                        )

        # F05: citation-unverified (verified.yaml has record whose text_hash is now stale)
        if sent.cites and sent.id in verified_by_node:
            record = verified_by_node[sent.id]
            current_hash = hash_text(text)
            if record.text_hash != current_hash:
                findings.append(
                    _make_finding(
                        "F05",
                        sent.id,
                        f"Sentence text changed after citation verification by {record.by!r} "
                        f"(recorded hash {record.text_hash}, current {current_hash}).",
                        config,
                        evidence=[
                            f"recorded={record.text_hash}",
                            f"current={current_hash}",
                            *sent.cites,
                        ],
                        sentence=sent_entry.sentence_index_in_doc,
                    )
                )

        # F02 prefilter: quantitative/strong factual claim with no facts and no cites
        if include_prefilters and not sent.facts and not sent.cites:
            match = _QUANT_CLAIM_RE.search(_strip_citations_and_versions(text))
            if match:
                findings.append(
                    _make_finding(
                        "F02",
                        sent.id,
                        f"Sentence makes quantitative or comparative claim ({match.group(0)!r}) "
                        "without citing a fact or reference.",
                        config,
                        source="prefilter:ledger",
                        evidence=[f"signal={match.group(0)}"],
                        sentence=sent_entry.sentence_index_in_doc,
                    )
                )

    return findings
