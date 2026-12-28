"""High-level orchestration for running judge passes J1-J11 and the single-prompt baseline."""

from __future__ import annotations

import json
import logging
import subprocess
from itertools import product
from pathlib import Path

from sowhat.facts import Fact, GlossaryEntry
from sowhat.faults import CATALOG
from sowhat.judge.cache import JudgeCache
from sowhat.judge.client import JudgeClient
from sowhat.judge.prompts.templates import build_baseline_prompt
from sowhat.judge.protocol import (
    JudgeVerdict,
    apply_judge_verdicts,
    check_reply,
    prepare_judge_tasks,
)
from sowhat.model import Project
from sowhat.report import Finding, Report

logger = logging.getLogger(__name__)

# A judge that fails this often in a row is down, so waiting for the other tasks is pointless.
MAX_FAILURES_IN_A_ROW = 5


def _failure_reason(exc: Exception) -> str:
    # The message of TimeoutExpired holds the whole command, prompt included.
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"timed out after {exc.timeout:g} s"
    return " ".join(str(exc).split())[:300] or type(exc).__name__


def run_judge(
    project: Project,
    client: JudgeClient,
    *,
    passes: list[str] | None = None,
    cache_path: Path | None = None,
    agree: int = 1,
    runs: int | None = None,
) -> Report:
    """Run judge passes on a Project using a JudgeClient, with optional caching and consensus.

    A failed call or invalid reply does not stop the run. Its task is listed in `Report.unchecked`.
    """
    if agree < 1:
        raise ValueError(f"agree must be >= 1, got {agree}")
    total_runs = max(runs if runs is not None else agree, agree)

    cache = JudgeCache(cache_path) if cache_path is not None and total_runs == 1 else None
    bundle = prepare_judge_tasks(
        project,
        passes=passes,
        model=client.model_name,
        cache=cache,
    )

    verdicts: list[JudgeVerdict] = []
    failures: dict[str, str] = {}
    failures_in_a_row = 0
    for _, task in product(range(total_runs), bundle.tasks):
        schema = json.dumps(task.expected_json_schema)
        try:
            data = client.complete_json(
                task.system_prompt, f"{task.user_prompt}\n\nExpected JSON schema:\n{schema}"
            )
            verdict = JudgeVerdict.from_raw_dict(
                task, data, raw_response=json.dumps(data, ensure_ascii=False)
            )
        except Exception as exc:
            failures[task.task_id] = _failure_reason(exc)
            logger.warning("Judge task %s failed: %s", task.task_id, failures[task.task_id])
            failures_in_a_row += 1
            if failures_in_a_row == MAX_FAILURES_IN_A_ROW:
                stopped = f"not run, the judge failed {MAX_FAILURES_IN_A_ROW} times in a row"
                failures = {t.task_id: stopped for t in bundle.tasks} | failures
                break
            continue
        failures_in_a_row = 0
        verdicts.append(verdict)
        if cache is not None:
            cache.set(task.cache_key, verdict.model_dump(mode="json"))
            cache.save()

    return apply_judge_verdicts(project, bundle, verdicts, agree_min=agree, failures=failures)


def run_baseline(
    text: str,
    facts: list[Fact],
    glossary: list[GlossaryEntry],
    client: JudgeClient,
    *,
    node_id: str = "document",
    audience: str | None = None,
    takeaway: str | None = None,
) -> Report:
    """Run the strong single-prompt baseline reviewer on raw prose with facts and glossary."""
    prompt = build_baseline_prompt(
        text=text,
        facts=facts,
        glossary=glossary,
        audience=audience,
        takeaway=takeaway,
    )
    data = client.complete_json(prompt.system_prompt, prompt.user_prompt)
    check_reply(prompt.expected_json_schema, data)

    raw_findings = data.get("findings", [])
    findings: list[Finding] = []
    seen: set[tuple[str, str, int | None]] = set()

    if isinstance(raw_findings, list):
        for entry in raw_findings:
            if not isinstance(entry, dict):
                continue
            code_raw = entry.get("code")
            message_raw = entry.get("message")
            if not isinstance(code_raw, str) or not isinstance(message_raw, str):
                continue
            code = code_raw.strip().upper()
            if code not in CATALOG:
                continue
            spec = CATALOG[code]

            node_raw = entry.get("node")
            resolved_node = (
                node_raw.strip() if isinstance(node_raw, str) and node_raw.strip() else node_id
            )
            sent_raw = entry.get("sentence")
            sentence = sent_raw if isinstance(sent_raw, int) else None

            ev_raw = entry.get("evidence", [])
            if isinstance(ev_raw, str):
                evidence = [ev_raw]
            elif isinstance(ev_raw, list):
                evidence = [str(x) for x in ev_raw if x is not None]
            else:
                evidence = []

            dedupe_key = (code, resolved_node, sentence)
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)

            findings.append(
                Finding(
                    code=code,
                    node=resolved_node,
                    severity=spec.default_severity,
                    message=message_raw.strip(),
                    evidence=evidence,
                    source="judge:baseline",
                    sentence=sentence,
                )
            )

    return Report(findings=findings)
