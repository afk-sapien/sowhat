"""Vale subprocess adapter mapping Vale JSON alerts to sowhat Y01-Y10 findings."""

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

VALE_RULE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Y02", ("punctuation", "emdash", "em-dash", "semicolon", "dash")),
    ("Y03", ("contrast", "not-but", "antithesis")),
    ("Y04", ("triple", "tricolon", "rule-of-three")),
    ("Y05", ("signpost", "filler-intro", "metadiscourse", "worth-noting")),
    ("Y06", ("intensifier", "adverb", "booster", "superlative", "hyperbole")),
    ("Y07", ("rhythm", "cadence", "sentence-length", "monotony")),
    ("Y08", ("summary-closer", "recap", "conclusion")),
    ("Y09", ("promotional", "marketing", "sales", "hype", "unsubstantiated")),
    ("Y10", ("meta", "self-reference", "roadmap")),
    ("Y01", ("weasel", "cliche", "cliché", "stock", "jargon", "buzzword", "wordiness", "filler")),
)


def map_vale_rule(check_name: str, message: str = "") -> str:
    """Map a Vale rule name/message to a sowhat style fault code (Y01-Y10)."""
    haystack = f"{check_name} {message}".lower()
    for code, keywords in VALE_RULE_KEYWORDS:
        if any(kw in haystack for kw in keywords):
            return code
    return "Y01"


def parse_vale_json(
    raw_json: str,
    sourcemap: SourceMap,
    graph: DocumentGraph,
    config: SowhatConfig,
) -> list[Finding]:
    """Parse Vale `--output=JSON` stdout into sowhat Findings mapped via SourceMap."""
    if not raw_json.strip():
        return []
    try:
        payload: Any = json.loads(raw_json)
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, dict):
        return []

    findings: list[Finding] = []
    for alerts in payload.values():
        if not isinstance(alerts, list):
            continue
        for alert in alerts:
            if not isinstance(alert, dict):
                continue
            check_name = str(alert.get("Check") or "Vale.Rule")
            message = str(alert.get("Message") or check_name)
            line = alert.get("Line")
            span = alert.get("Span")
            col: int | None = None
            if isinstance(span, list) and span and isinstance(span[0], int):
                col = span[0]

            node_id = graph.document.id
            if isinstance(line, int) and line >= 1:
                mapped = sourcemap.deepest_node_at(line, col)
                if mapped is not None:
                    node_id = mapped.node_id

            code = map_vale_rule(check_name, message)
            evidence = [f"rule={check_name}"]
            match_text = alert.get("Match")
            if isinstance(match_text, str) and match_text.strip():
                evidence.append(f"match={match_text.strip()}")

            findings.append(
                Finding(
                    code=code,
                    node=node_id,
                    severity=config.severity_for(code),
                    message=message,
                    evidence=evidence,
                    source="vale",
                    sentence=graph.sentence_index(node_id),
                )
            )
    return findings


def run_vale(
    project: Project,
    config: SowhatConfig,
    graph: DocumentGraph | None = None,
) -> list[Finding]:
    """Run Vale against rendered Markdown if enabled and available on PATH."""
    if not config.external_vale:
        return []
    binary = shutil.which("vale")
    if binary is None:
        return []

    doc_graph = graph or DocumentGraph(project.document)
    rendered = render_markdown(project.document, sembr=True)
    if not rendered.text.strip():
        return []

    with tempfile.TemporaryDirectory(prefix="sowhat-vale-") as tmpdir:
        md_path = Path(tmpdir) / "document.md"
        md_path.write_text(rendered.text, encoding="utf-8")
        proc = subprocess.run(
            [binary, "--output=JSON", str(md_path)],
            capture_output=True,
            text=True,
            check=False,
        )

    return parse_vale_json(proc.stdout, rendered.sourcemap, doc_graph, config)
