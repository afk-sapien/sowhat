"""Word-count budget checks: P10, X07, and D04."""

from __future__ import annotations

from sowhat.config import SowhatConfig
from sowhat.graph import DocumentGraph
from sowhat.model import Budget, Paragraph, Project, Section
from sowhat.report import Finding
from sowhat.schemas.loader import load_schema


def word_count(text: str | None) -> int:
    """Count whitespace-delimited words in text."""
    if not text:
        return 0
    return len(text.split())


def paragraph_word_count(paragraph: Paragraph) -> int:
    """Count words in a paragraph (sentences, raw prose text, or non-prose content)."""
    if paragraph.sentences:
        return sum(word_count(s.text) for s in paragraph.sentences)
    if paragraph.text is not None:
        return word_count(paragraph.text)
    if paragraph.content is not None:
        return word_count(paragraph.content)
    return 0


def section_word_count(section: Section) -> int:
    """Count words in a section recursively, including nested subsections."""
    own = sum(paragraph_word_count(p) for p in section.paragraphs)
    nested = sum(section_word_count(sub) for sub in section.sections)
    return own + nested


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
        source="deterministic:budget",
        sentence=sentence,
    )


def _check_budget_bounds(
    *,
    code: str,
    node_id: str,
    label: str,
    actual: int,
    budget: Budget,
    config: SowhatConfig,
    findings: list[Finding],
) -> None:
    if budget.max_words is not None and actual > budget.max_words:
        findings.append(
            _make_finding(
                code,
                node_id,
                f"{label} word count ({actual}) exceeds budget max ({budget.max_words}).",
                config,
                evidence=[f"words={actual}", f"max_words={budget.max_words}"],
            )
        )
    if budget.min_words is not None and actual < budget.min_words:
        findings.append(
            _make_finding(
                code,
                node_id,
                f"{label} word count ({actual}) is below budget min ({budget.min_words}).",
                config,
                evidence=[f"words={actual}", f"min_words={budget.min_words}"],
            )
        )


def check_budget(
    project: Project,
    graph: DocumentGraph,
    config: SowhatConfig,
) -> list[Finding]:
    """Run P10 (paragraph), X07 (section), and D04 (document) budget checks."""
    findings: list[Finding] = []
    doc = project.document

    schema = None
    if doc.schema_name:
        try:
            schema = load_schema(doc.schema_name)
        except FileNotFoundError:
            schema = None

    # P10: paragraph word budget & dominant-sentence share
    for para_entry in graph.paragraphs:
        if not isinstance(para_entry.node, Paragraph):
            continue
        para = para_entry.node
        wc = paragraph_word_count(para)
        if para.budget is not None:
            _check_budget_bounds(
                code="P10",
                node_id=para.id,
                label=f"Paragraph {para.id!r}",
                actual=wc,
                budget=para.budget,
                config=config,
                findings=findings,
            )

        if len(para.sentences) >= config.min_paragraph_sentences_for_share and wc > 0:
            for sent in para.sentences:
                s_wc = word_count(sent.text)
                share = s_wc / wc
                if share > config.max_sentence_share:
                    findings.append(
                        _make_finding(
                            "P10",
                            para.id,
                            f"Sentence {sent.id!r} holds {share:.0%} of paragraph {para.id!r} "
                            f"words ({s_wc}/{wc}, max {config.max_sentence_share:.0%}).",
                            config,
                            evidence=[
                                f"sentence={sent.id}",
                                f"share={share:.2f}",
                                f"words={s_wc}/{wc}",
                            ],
                        )
                    )

    # X07: section word budget (including nested subsections)
    for sec_entry in graph.sections:
        if not isinstance(sec_entry.node, Section):
            continue
        sec = sec_entry.node
        sec_budget = sec.budget
        if sec_budget is None and schema is not None:
            sec_schema = schema.section_by_heading(sec.heading)
            if sec_schema is not None:
                sec_budget = sec_schema.budget
        if sec_budget is not None:
            wc = section_word_count(sec)
            _check_budget_bounds(
                code="X07",
                node_id=sec.id,
                label=f"Section {sec.id!r}",
                actual=wc,
                budget=sec_budget,
                config=config,
                findings=findings,
            )

    # D04: document word budget (explicit or from schema)
    doc_budget = doc.budget
    if doc_budget is None and schema is not None:
        doc_budget = schema.budget
    if doc_budget is not None:
        total_wc = sum(section_word_count(sec) for sec in doc.sections)
        _check_budget_bounds(
            code="D04",
            node_id=doc.id,
            label=f"Document {doc.id!r}",
            actual=total_wc,
            budget=doc_budget,
            config=config,
            findings=findings,
        )

    return findings
