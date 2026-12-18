"""slop-guard subprocess adapter mapping JSON findings to sowhat Y01-Y10 codes."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from sowhat.config import SowhatConfig
from sowhat.graph import DocumentGraph
from sowhat.model import Project
from sowhat.render.markdown import render_markdown
from sowhat.render.sourcemap import SourceMap
from sowhat.report import Finding

SLOPGUARD_RULE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Y02", ("punctuation", "em-dash", "em_dash", "emdash", "semicolon")),
    ("Y03", ("contrast", "not-but", "not_but", "antithesis")),
    ("Y04", ("triple", "tricolon", "rule_of_three", "rule-of-three")),
    ("Y05", ("signpost", "worth-noting", "importantly", "filler-intro")),
    ("Y06", ("intensifier", "sincerity", "booster", "adverb", "hyperbole")),
    ("Y07", ("rhythm", "uniform", "variance", "monotony", "cadence")),
    ("Y08", ("summary-closer", "summary_closer", "closer", "recap")),
    ("Y09", ("promotional", "sales", "hype", "marketing")),
    ("Y10", ("meta", "meta-commentary", "meta_commentary", "self-reference")),
    ("Y01", ("stock", "slop", "phrase", "cliche", "vocab", "buzzword", "filler")),
)


def map_slopguard_rule(rule: str, message: str = "") -> str:
    """Map a slop-guard rule/category name to a sowhat style fault code (Y01-Y10)."""
    haystack = f"{rule} {message}".lower()
    for code, keywords in SLOPGUARD_RULE_KEYWORDS:
        if any(kw in haystack for kw in keywords):
            return code
    return "Y01"


def _extract_items(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("findings", "issues", "matches", "results", "alerts"):
            val = payload.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
    return []


def parse_slopguard_json(
    raw_json: str,
    sourcemap: SourceMap,
    graph: DocumentGraph,
    config: SowhatConfig,
) -> list[Finding]:
    """Parse slop-guard JSON output into sowhat Findings mapped via SourceMap."""
    if not raw_json.strip():
        return []
    try:
        payload: Any = json.loads(raw_json)
    except json.JSONDecodeError:
        return []

    findings: list[Finding] = []
    for item in _extract_items(payload):
        rule = str(item.get("rule") or item.get("category") or item.get("id") or "slop-guard")
        message = str(item.get("message") or item.get("reason") or rule)
        line = item.get("line")
        col = item.get("column") if isinstance(item.get("column"), int) else item.get("col")
        if not isinstance(col, int):
            col = None

        node_id = graph.document.id
        if isinstance(line, int) and line >= 1:
            mapped = sourcemap.deepest_node_at(line, col)
            if mapped is not None:
                node_id = mapped.node_id

        code = map_slopguard_rule(rule, message)
        evidence = [f"rule={rule}"]
        match_text = item.get("match") or item.get("text")
        if isinstance(match_text, str) and match_text.strip():
            evidence.append(f"match={match_text.strip()}")

        findings.append(
            Finding(
                code=code,
                node=node_id,
                severity=config.severity_for(code),
                message=message,
                evidence=evidence,
                source="slop-guard",
                sentence=graph.sentence_index(node_id),
            )
        )
    return findings


def run_slopguard(
    project: Project,
    config: SowhatConfig,
    graph: DocumentGraph | None = None,
) -> list[Finding]:
    """Run slop-guard against rendered Markdown if enabled and available on PATH."""
    if not config.external_slopguard:
        return []
    binary = shutil.which("slop-guard")
    if binary is None:
        return []

    doc_graph = graph or DocumentGraph(project.document)
    rendered = render_markdown(project.document, sembr=True)
    if not rendered.text.strip():
        return []

    with tempfile.TemporaryDirectory(prefix="sowhat-slopguard-") as tmpdir:
        md_path = Path(tmpdir) / "document.md"
        md_path.write_text(rendered.text, encoding="utf-8")
        proc = subprocess.run(
            [binary, "--format", "json", str(md_path)],
            capture_output=True,
            text=True,
            check=False,
        )

    return parse_slopguard_json(proc.stdout, rendered.sourcemap, doc_graph, config)
