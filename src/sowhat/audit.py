"""Lightweight in-memory audit for plain Markdown files (no YAML project required)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sowhat.checks import run_deterministic_checks
from sowhat.importer import import_markdown
from sowhat.model import Document, Project, Section
from sowhat.report import Report


@dataclass(slots=True)
class AuditResult:
    source_path: Path
    project: Project
    report: Report
    line_map: dict[str, int]

    def format_text(self) -> str:
        if not self.report.findings:
            return f"{self.source_path}: No findings."
        lines: list[str] = []
        for f in self.report.findings:
            line_no = self.line_map.get(f.node)
            loc = f"{self.source_path}:{line_no}" if line_no else f"{self.source_path} [{f.node}]"
            ev = f" (evidence: {', '.join(f.evidence)})" if f.evidence else ""
            lines.append(
                f"{loc}: {f.severity.value.upper()} {f.code} ({f.source}): {f.message}{ev}"
            )
        return "\n".join(lines)


def _build_line_map(md_text: str, document: Document) -> dict[str, int]:
    """Map imported node IDs back to 1-indexed line numbers in the source Markdown file."""
    raw_lines = md_text.splitlines()
    norm_lines = [" ".join(line.split()) for line in raw_lines]
    line_map: dict[str, int] = {document.id: 1}

    def _find_line(needle: str, start_idx: int) -> int:
        probe = " ".join(needle.split())[:48]
        if not probe:
            return start_idx + 1
        for i in range(start_idx, len(norm_lines)):
            if probe in norm_lines[i]:
                return i + 1
        # Fallback: first 24 chars across full file
        short = probe[:24]
        for i, line in enumerate(norm_lines):
            if short and short in line:
                return i + 1
        return start_idx + 1

    cursor = 0

    def _walk(sec: Section) -> None:
        nonlocal cursor
        sec_line = _find_line(sec.heading, cursor)
        line_map[sec.id] = sec_line
        cursor = max(cursor, sec_line - 1)
        for para in sec.paragraphs:
            para_line = None
            for sent in para.sentences:
                s_line = _find_line(sent.text or "", cursor)
                line_map[sent.id] = s_line
                if para_line is None:
                    para_line = s_line
                cursor = max(cursor, s_line - 1)
            if para_line is None:
                body = para.text or para.content or ""
                para_line = _find_line(body.splitlines()[0] if body else "", cursor)
            line_map[para.id] = para_line
        for sub in sec.sections:
            _walk(sub)

    for sec in document.sections:
        _walk(sec)
    return line_map


def audit_markdown(
    md_path: Path,
    *,
    schema_name: str | None = None,
    audience: str = "Technical readers.",
    takeaway: str = "Document takeaway.",
) -> AuditResult:
    """Run prose, budget, repetition, term, and style checks directly on a Markdown file."""
    md_text = md_path.read_text(encoding="utf-8")
    doc = import_markdown(
        md_text,
        doc_id=md_path.stem,
        audience=audience,
        takeaway=takeaway,
    )
    if schema_name:
        doc.schema_name = schema_name
    project = Project(document=doc)
    line_map = _build_line_map(md_text, doc)
    report = run_deterministic_checks(project)
    return AuditResult(source_path=md_path, project=project, report=report, line_map=line_map)
