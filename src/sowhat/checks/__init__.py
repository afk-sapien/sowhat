"""Deterministic check orchestration, prefilter collection, and waiver application."""

from __future__ import annotations

from sowhat.checks.budget import check_budget
from sowhat.checks.graphchecks import check_graph
from sowhat.checks.ledger import check_ledger
from sowhat.checks.repetition import check_repetition
from sowhat.checks.structure import check_structure
from sowhat.checks.style import check_style
from sowhat.checks.surface import check_surface
from sowhat.checks.terms import check_terms
from sowhat.config import SowhatConfig, load_config
from sowhat.external import run_external_checks
from sowhat.facts import Waiver
from sowhat.faults import get_fault
from sowhat.graph import DocumentGraph
from sowhat.model import Project
from sowhat.report import Finding, Report


def apply_waivers(report: Report, waivers: list[Waiver]) -> Report:
    """Return a copy of report with findings matching any (node, code) waiver marked waived=True."""
    if not waivers:
        return Report(findings=list(report.findings))

    waived_keys = {(w.node, w.code.strip().upper()) for w in waivers}
    updated: list[Finding] = []
    for finding in report.findings:
        if (finding.node, finding.code.strip().upper()) in waived_keys:
            updated.append(finding.model_copy(update={"waived": True}))
        else:
            updated.append(finding)
    return Report(findings=updated)


def _dedupe_findings(findings: list[Finding]) -> list[Finding]:
    seen: set[tuple[str, str, str, str]] = set()
    out: list[Finding] = []
    for f in findings:
        key = (f.code, f.node, f.source, f.message)
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def _filter_findings(
    findings: list[Finding],
    *,
    levels: set[str] | None = None,
    only: set[str] | None = None,
) -> list[Finding]:
    norm_levels = {lv.strip().upper() for lv in levels} if levels else None
    norm_only = {code.strip().upper() for code in only} if only else None

    result: list[Finding] = []
    for f in findings:
        code = f.code.strip().upper()
        if norm_only is not None and code not in norm_only:
            continue
        if norm_levels is not None and get_fault(code).level.value not in norm_levels:
            continue
        result.append(f)
    return result


def collect_prefilter_candidates(
    project: Project,
    *,
    config: SowhatConfig | None = None,
) -> list[Finding]:
    """Collect prefilter candidate findings across hybrid checks for downstream judge passes."""
    cfg = config or load_config(project.root_dir)
    graph = DocumentGraph(project.document)

    all_findings: list[Finding] = []
    all_findings.extend(check_terms(project, graph, cfg, include_prefilters=True))
    all_findings.extend(check_repetition(project, graph, cfg, include_prefilters=True))
    all_findings.extend(check_surface(project, graph, cfg, include_prefilters=True))
    all_findings.extend(check_ledger(project, graph, cfg, include_prefilters=True))

    prefilters = [f for f in all_findings if f.source.startswith("prefilter:")]
    return _dedupe_findings(prefilters)


def run_deterministic_checks(
    project: Project,
    *,
    config: SowhatConfig | None = None,
    levels: set[str] | None = None,
    only: set[str] | None = None,
    include_prefilters: bool = False,
    run_external: bool = False,
) -> Report:
    """Run all deterministic checks (plus optional prefilters and external adapters) with waivers."""
    cfg = config or load_config(project.root_dir)
    graph = DocumentGraph(project.document)

    findings: list[Finding] = []
    findings.extend(check_structure(project, graph, cfg))
    findings.extend(check_graph(project, graph, cfg))
    findings.extend(check_budget(project, graph, cfg))
    findings.extend(check_terms(project, graph, cfg, include_prefilters=include_prefilters))
    findings.extend(check_repetition(project, graph, cfg, include_prefilters=include_prefilters))
    findings.extend(check_surface(project, graph, cfg, include_prefilters=include_prefilters))
    findings.extend(check_style(project, graph, cfg))
    findings.extend(check_ledger(project, graph, cfg, include_prefilters=include_prefilters))

    if run_external:
        findings.extend(run_external_checks(project, cfg, graph))

    findings = _dedupe_findings(findings)
    findings = _filter_findings(findings, levels=levels, only=only)

    report = Report(findings=findings)
    return apply_waivers(report, project.waivers)


__all__ = [
    "apply_waivers",
    "collect_prefilter_candidates",
    "run_deterministic_checks",
]
