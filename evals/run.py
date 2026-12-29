"""Evaluation harness for sowhat (M0+): validates cases, runs checkers, scores metrics."""

from __future__ import annotations

import argparse
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sowhat.checks import apply_waivers, run_deterministic_checks
from sowhat.facts import Fact, GlossaryEntry
from sowhat.faults import CATALOG, get_fault
from sowhat.judge.client import create_client, detect_available_cli_providers
from sowhat.judge.passes import run_baseline, run_judge
from sowhat.load import load_facts, load_glossary, load_yaml_rt
from sowhat.model import Document, Project
from sowhat.render.markdown import render_markdown
from sowhat.report import Finding, Report

EVALS_DIR = Path(__file__).resolve().parent
SHARED_FACTS_PATH = EVALS_DIR / "shared" / "facts.yaml"
SHARED_GLOSSARY_PATH = EVALS_DIR / "shared" / "glossary.yaml"


class ExpectedFault(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    accept: list[str] = Field(default_factory=list)
    sentence: int | None = None
    node: str | None = None

    @field_validator("code")
    @classmethod
    def check_code(cls, value: str) -> str:
        code = value.strip().upper()
        if code not in CATALOG:
            raise ValueError(f"Unknown expected fault code: {value!r}")
        return code

    @field_validator("accept")
    @classmethod
    def check_accept(cls, values: list[str]) -> list[str]:
        out: list[str] = []
        for v in values:
            code = v.strip().upper()
            if code not in CATALOG:
                raise ValueError(f"Unknown acceptable fault code: {v!r}")
            out.append(code)
        return out


class EvalCase(BaseModel):
    """Unified eval case supporting both raw-prose and structured-document checks."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1)
    kind: Literal["fault", "clean"] = "fault"
    mode: Literal["raw", "structured"] = "structured"
    note: str = Field(..., min_length=1)
    facts: list[str] = Field(default_factory=list)
    inline_facts: list[Fact] = Field(default_factory=list)
    glossary: list[str] = Field(default_factory=list)
    inline_glossary: list[GlossaryEntry] = Field(default_factory=list)
    text: str | None = None
    document: Document | None = None
    expect: list[ExpectedFault] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_case(self) -> EvalCase:
        if self.text is None and self.document is None:
            raise ValueError(f"Eval case {self.id!r} must provide 'text', 'document', or both")
        if self.mode == "structured" and self.document is None:
            raise ValueError(f"Structured eval case {self.id!r} must include a 'document'")
        if self.kind == "clean" and self.expect:
            raise ValueError(f"Clean eval case {self.id!r} must have empty 'expect'")
        if self.kind == "fault" and not self.expect:
            raise ValueError(f"Fault eval case {self.id!r} must expect at least one fault")
        return self

    def sentence_count(self) -> int:
        if self.document is not None:
            count = 0
            for sec in self.document.sections:
                count += _count_section_sentences(sec)
            if count > 0:
                return count
        if self.text:
            parts = [p.strip() for p in self.text.replace("\n", " ").split(".") if p.strip()]
            return max(1, len(parts))
        return 0

    def word_count(self) -> int:
        if self.text:
            return len(self.text.split())
        if self.document is not None:
            words = 0
            for sec in self.document.sections:
                words += _count_section_words(sec)
            return words
        return 0


def _count_section_sentences(sec) -> int:
    total = 0
    for para in sec.paragraphs:
        if para.sentences:
            total += len(para.sentences)
        elif para.text:
            total += max(1, len([p for p in para.text.split(".") if p.strip()]))
    for sub in sec.sections:
        total += _count_section_sentences(sub)
    return total


def _count_section_words(sec) -> int:
    total = 0
    for para in sec.paragraphs:
        if para.sentences:
            total += sum(len((s.text or "").split()) for s in para.sentences)
        elif para.text:
            total += len(para.text.split())
        elif para.content:
            total += len(para.content.split())
    for sub in sec.sections:
        total += _count_section_words(sub)
    return total


@dataclass
class ResolvedCase:
    case: EvalCase
    path: Path
    project: Project | None
    facts: list[Fact]
    glossary: list[GlossaryEntry]


def load_eval_cases(evals_dir: Path = EVALS_DIR) -> tuple[list[ResolvedCase], list[ResolvedCase]]:
    """Load and validate all fault cases and clean cases."""
    shared_facts = {f.id: f for f in load_facts(evals_dir / "shared" / "facts.yaml")}
    shared_glossary = {g.term: g for g in load_glossary(evals_dir / "shared" / "glossary.yaml")}

    def _load_dir(subdir: Path, expected_kind: Literal["fault", "clean"]) -> list[ResolvedCase]:
        cases: list[ResolvedCase] = []
        for path in sorted(subdir.glob("*.yaml")):
            raw = load_yaml_rt(path)
            case = EvalCase.model_validate(raw)
            if case.kind != expected_kind:
                raise ValueError(
                    f"Case {path.name} has kind={case.kind!r}, expected {expected_kind!r}"
                )
            resolved_facts: list[Fact] = []
            for fid in case.facts:
                if fid not in shared_facts:
                    raise ValueError(f"Case {case.id!r} references unknown shared fact {fid!r}")
                resolved_facts.append(shared_facts[fid])
            resolved_facts.extend(case.inline_facts)

            resolved_glossary: list[GlossaryEntry] = []
            for term in case.glossary:
                if term not in shared_glossary:
                    raise ValueError(f"Case {case.id!r} references unknown glossary term {term!r}")
                resolved_glossary.append(shared_glossary[term])
            resolved_glossary.extend(case.inline_glossary)

            project = (
                Project(
                    document=case.document,
                    facts=resolved_facts,
                    glossary=resolved_glossary,
                )
                if case.document is not None
                else None
            )
            cases.append(
                ResolvedCase(
                    case=case,
                    path=path,
                    project=project,
                    facts=resolved_facts,
                    glossary=resolved_glossary,
                )
            )
        return cases

    fault_cases = _load_dir(evals_dir / "cases", "fault")
    clean_cases = _load_dir(evals_dir / "clean", "clean")
    return fault_cases, clean_cases


RunnerFn = Callable[[ResolvedCase], Report]


def noop_runner(_resolved: ResolvedCase) -> Report:
    """M0 placeholder runner (emits no findings; validates harness & metrics)."""
    return Report(findings=[])


def deterministic_runner(resolved: ResolvedCase) -> Report:
    """M1 deterministic runner."""
    if resolved.project is None:
        return Report(findings=[])
    return run_deterministic_checks(resolved.project)


def make_judge_runner(
    *,
    provider: str,
    model: str | None = None,
    base_url: str | None = None,
    agree: int = 1,
) -> RunnerFn:
    """M2/M3 runner combining deterministic checks with LLM judge passes."""
    client = create_client(provider, model=model, base_url=base_url)

    def _run(resolved: ResolvedCase) -> Report:
        if resolved.project is None:
            return Report(findings=[])
        det = run_deterministic_checks(resolved.project)
        judged = run_judge(resolved.project, client, agree=agree)
        if judged.unchecked:
            raise RuntimeError(judged.unchecked_note)
        return apply_waivers(
            Report(findings=[*det.findings, *judged.findings]),
            resolved.project.waivers,
        )

    return _run


def make_baseline_runner(
    *,
    provider: str,
    model: str | None = None,
    base_url: str | None = None,
) -> RunnerFn:
    """Strong single-prompt baseline runner for the M2 comparison gate."""
    client = create_client(provider, model=model, base_url=base_url)

    def _run(resolved: ResolvedCase) -> Report:
        text = resolved.case.text
        if not text and resolved.project is not None:
            text = render_markdown(resolved.project.document).text
        report = run_baseline(
            text or "",
            resolved.facts,
            resolved.glossary,
            client,
            audience=resolved.project.document.audience if resolved.project else None,
            takeaway=resolved.project.document.takeaway if resolved.project else None,
        )
        # The prompt asks for 1-based sentence numbers and shows no node ids, but the expected
        # faults use 0-based numbers and real ids. Match on the converted number alone.
        return Report(
            findings=[
                f.model_copy(
                    update={
                        "node": "document",
                        "sentence": None if f.sentence is None else max(0, f.sentence - 1),
                    }
                )
                for f in report.findings
            ]
        )

    return _run


RUNNERS: dict[str, RunnerFn] = {
    "noop": noop_runner,
    "deterministic": deterministic_runner,
}


@dataclass
class EvalSummary:
    runner_name: str
    fault_case_count: int
    clean_case_count: int
    total_expected: int
    exact_hits: int
    family_hits: int
    per_code_expected: dict[str, int] = field(default_factory=dict)
    per_code_hits: dict[str, int] = field(default_factory=dict)
    clean_sentences: int = 0
    clean_false_findings: int = 0
    total_words: int = 0
    elapsed_seconds: float = 0.0

    @property
    def exact_recall(self) -> float:
        return (self.exact_hits / self.total_expected) if self.total_expected else 0.0

    @property
    def family_recall(self) -> float:
        return (self.family_hits / self.total_expected) if self.total_expected else 0.0

    @property
    def fp_per_100_sentences(self) -> float:
        return (
            (self.clean_false_findings / self.clean_sentences * 100.0)
            if self.clean_sentences
            else 0.0
        )

    @property
    def seconds_per_1k_words(self) -> float:
        return (self.elapsed_seconds / self.total_words * 1000.0) if self.total_words else 0.0


def _finding_matches(finding: Finding, expected: ExpectedFault, *, allow_family: bool) -> bool:
    if expected.node is not None and finding.node not in (expected.node, "document"):
        return False
    if (
        expected.sentence is not None
        and finding.sentence is not None
        and finding.sentence != expected.sentence
    ):
        return False
    if finding.code == expected.code:
        return True
    if not allow_family:
        return False
    if finding.code in expected.accept:
        return True
    return get_fault(finding.code).family == get_fault(expected.code).family


def evaluate(
    runner_name: str = "deterministic",
    *,
    runner_fn: RunnerFn | None = None,
    evals_dir: Path = EVALS_DIR,
) -> EvalSummary:
    if runner_fn is None:
        if runner_name not in RUNNERS:
            raise ValueError(f"Unknown runner {runner_name!r}. Available: {', '.join(RUNNERS)}")
        runner = RUNNERS[runner_name]
    else:
        runner = runner_fn

    fault_cases, clean_cases = load_eval_cases(evals_dir)

    per_code_expected: dict[str, int] = defaultdict(int)
    per_code_hits: dict[str, int] = defaultdict(int)
    exact_hits = 0
    family_hits = 0
    total_expected = 0
    total_words = 0

    t0 = time.perf_counter()

    for rc in fault_cases:
        total_words += rc.case.word_count()
        report = runner(rc)
        active = report.active_findings
        for exp in rc.case.expect:
            total_expected += 1
            per_code_expected[exp.code] += 1
            if any(_finding_matches(f, exp, allow_family=False) for f in active):
                exact_hits += 1
                per_code_hits[exp.code] += 1
                family_hits += 1
            elif any(_finding_matches(f, exp, allow_family=True) for f in active):
                family_hits += 1

    clean_sentences = 0
    clean_false_findings = 0
    for rc in clean_cases:
        total_words += rc.case.word_count()
        clean_sentences += rc.case.sentence_count()
        report = runner(rc)
        clean_false_findings += len(report.active_findings)

    elapsed = time.perf_counter() - t0

    return EvalSummary(
        runner_name=runner_name,
        fault_case_count=len(fault_cases),
        clean_case_count=len(clean_cases),
        total_expected=total_expected,
        exact_hits=exact_hits,
        family_hits=family_hits,
        per_code_expected=dict(sorted(per_code_expected.items())),
        per_code_hits=dict(sorted(per_code_hits.items())),
        clean_sentences=clean_sentences,
        clean_false_findings=clean_false_findings,
        total_words=total_words,
        elapsed_seconds=elapsed,
    )


def format_summary(summary: EvalSummary) -> str:
    lines = [
        f"Runner:               {summary.runner_name}",
        f"Fault cases:          {summary.fault_case_count} ({summary.total_expected} expected faults)",
        f"Clean cases:          {summary.clean_case_count} ({summary.clean_sentences} sentences)",
        f"Exact recall:         {summary.exact_hits}/{summary.total_expected} ({summary.exact_recall:.1%})",
        f"Family recall:        {summary.family_hits}/{summary.total_expected} ({summary.family_recall:.1%})",
        f"Clean FP / 100 sents: {summary.fp_per_100_sentences:.2f} ({summary.clean_false_findings} total)",
        f"Wall time / 1k words: {summary.seconds_per_1k_words:.3f}s ({summary.total_words} words in {summary.elapsed_seconds:.3f}s)",
        "",
        "Per-code recall:",
    ]
    for code, total in summary.per_code_expected.items():
        hits = summary.per_code_hits.get(code, 0)
        lines.append(f"  {code} ({get_fault(code).name:<20}): {hits}/{total} ({hits / total:.0%})")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run sowhat evaluation suite.")
    parser.add_argument(
        "--runner",
        default="deterministic",
        choices=["noop", "deterministic", "judge", "baseline"],
        help="Checker runner.",
    )
    parser.add_argument(
        "--provider",
        default=None,
        help="Provider for judge/baseline (claude, codex, gemini, ollama, openai).",
    )
    parser.add_argument("--model", default=None, help="Optional model override.")
    parser.add_argument("--base-url", default=None, help="Optional OpenAI-compatible base URL.")
    parser.add_argument("--agree", type=int, default=1, help="Consensus threshold for judge.")
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate all eval YAML cases without scoring.",
    )
    args = parser.parse_args(argv)

    fault_cases, clean_cases = load_eval_cases()
    if args.validate_only:
        print(f"Validated {len(fault_cases)} fault case(s) and {len(clean_cases)} clean case(s).")
        return 0

    runner_fn: RunnerFn | None = None
    runner_label = args.runner
    if args.runner in ("judge", "baseline"):
        provider = args.provider
        if provider is None:
            available = detect_available_cli_providers()
            if not available:
                print(
                    "No local CLI provider detected (claude, codex, gemini). Pass --provider.",
                    file=sys.stderr,
                )
                return 2
            provider = available[0]
        runner_label = f"{args.runner}:{provider}"
        if args.runner == "judge":
            runner_fn = make_judge_runner(
                provider=provider, model=args.model, base_url=args.base_url, agree=args.agree
            )
        else:
            runner_fn = make_baseline_runner(
                provider=provider, model=args.model, base_url=args.base_url
            )

    summary = evaluate(runner_name=runner_label, runner_fn=runner_fn)
    print(format_summary(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
