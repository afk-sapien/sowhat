"""External style-checker adapters (Vale and slop-guard)."""

from __future__ import annotations

from sowhat.config import SowhatConfig
from sowhat.external.slopguard import parse_slopguard_json, run_slopguard
from sowhat.external.vale import parse_vale_json, run_vale
from sowhat.graph import DocumentGraph
from sowhat.model import Project
from sowhat.report import Finding


def run_external_checks(
    project: Project,
    config: SowhatConfig,
    graph: DocumentGraph | None = None,
) -> list[Finding]:
    """Run all enabled external style adapters that are installed on PATH."""
    doc_graph = graph or DocumentGraph(project.document)
    findings: list[Finding] = []
    findings.extend(run_vale(project, config, doc_graph))
    findings.extend(run_slopguard(project, config, doc_graph))
    return findings


__all__ = [
    "parse_slopguard_json",
    "parse_vale_json",
    "run_external_checks",
    "run_slopguard",
    "run_vale",
]
