"""Built-in zero-dependency style pattern checks (Y01, Y03, Y05, Y06, Y07, Y09, Y10)."""

from __future__ import annotations

import math
import re

from sowhat.config import SowhatConfig
from sowhat.graph import DocumentGraph
from sowhat.model import Paragraph, Project, Sentence
from sowhat.report import Finding

_Y01_STOCK_RE = re.compile(
    r"\b("
    r"delve into|delving into|tapestry of|serves as a testament|pivotal role|"
    r"myriad of|in today['’]s fast-paced|unlock the potential|game-changer|"
    r"holistic approach|rich ecosystem|landscape of|ever-evolving|foster innovation|"
    r"bridge the gap between|pave the way for|underscores the importance"
    r")\b",
    re.IGNORECASE,
)

_Y03_CONTRAST_FRAME_RE = re.compile(
    r"\bnot\s+(?:just|merely|simply|only)\b[^.?!;]{1,80},\s*(?:but(?:\s+also)?|rather)\b",
    re.IGNORECASE,
)

_Y05_SIGNPOSTING_RE = re.compile(
    r"(?:^|[.;:]\s+)(it is worth noting|it should be noted|importantly,|crucially,|"
    r"notably,|significantly,|interestingly,|needless to say)",
    re.IGNORECASE,
)

_Y06_INTENSIFIER_RE = re.compile(
    r"\b(truly|incredibly|remarkably|tremendously|profoundly|deeply|vastly|utterly)\b",
    re.IGNORECASE,
)

_Y09_PROMOTIONAL_RE = re.compile(
    r"\b("
    r"seamless|seamlessly|cutting-edge|best-in-class|empowers? (?:researchers|users|scientists)|"
    r"revolutioniz(?:e|es|ing)|unparalleled|effortless|effortlessly|"
    r"robust and scalable|powerful and intuitive|groundbreaking|transformative"
    r")\b",
    re.IGNORECASE,
)

_Y10_META_COMMENTARY_RE = re.compile(
    r"\b("
    r"in this section,\s*we|this section (?:describes|presents|discusses|outlines|introduces)|"
    r"as (?:discussed|mentioned|noted) (?:above|earlier|below)|"
    r"the remainder of this (?:paper|article|manuscript)"
    r")\b",
    re.IGNORECASE,
)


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
        source="deterministic:style",
        sentence=sentence,
    )


def check_style(
    project: Project,
    graph: DocumentGraph,
    config: SowhatConfig,
) -> list[Finding]:
    """Run built-in pure-Python LLM-speak & style checks (Y01, Y03, Y05, Y06, Y07, Y09, Y10)."""
    del project
    findings: list[Finding] = []

    for sent_entry in graph.sentences:
        if not isinstance(sent_entry.node, Sentence):
            continue
        text = sent_entry.node.text or ""
        if not text.strip():
            continue

        patterns: tuple[tuple[str, re.Pattern[str], str], ...] = (
            ("Y01", _Y01_STOCK_RE, "Stock AI/filler phrase"),
            ("Y03", _Y03_CONTRAST_FRAME_RE, "Reflex 'not X, but Y' contrast frame"),
            ("Y05", _Y05_SIGNPOSTING_RE, "Empty signposting phrase"),
            ("Y06", _Y06_INTENSIFIER_RE, "Hollow intensifier"),
            ("Y09", _Y09_PROMOTIONAL_RE, "Promotional tone in technical prose"),
            ("Y10", _Y10_META_COMMENTARY_RE, "Meta-commentary about the text"),
        )
        for code, regex, label in patterns:
            m = regex.search(text)
            if m:
                snippet = m.group(0).strip()
                findings.append(
                    _make_finding(
                        code,
                        sent_entry.id,
                        f"{label}: {snippet!r}.",
                        config,
                        evidence=[snippet],
                        sentence=sent_entry.sentence_index_in_doc,
                    )
                )

    # Y07: uniform-rhythm (low word-count variance across >= 5 prose sentences in a paragraph)
    for para_entry in graph.paragraphs:
        if not isinstance(para_entry.node, Paragraph):
            continue
        lengths = [
            len((s.text or "").split())
            for s in para_entry.node.sentences
            if s.text and s.text.strip()
        ]
        if len(lengths) >= 6:
            mean = sum(lengths) / len(lengths)
            variance = sum((n - mean) ** 2 for n in lengths) / len(lengths)
            std = math.sqrt(variance)
            if std < 1.8:
                findings.append(
                    _make_finding(
                        "Y07",
                        para_entry.id,
                        f"Uniform sentence rhythm across {len(lengths)} sentences "
                        f"(mean {mean:.1f} words, std {std:.2f}).",
                        config,
                        evidence=[f"lengths={lengths}"],
                    )
                )

    return findings
