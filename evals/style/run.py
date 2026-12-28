"""Score the style examples: texts with a fault and close ones without it.

Usage: uv run python -m evals.style.run --provider claude

S01 examples go through J2 and J9. Every other example goes through all of J8-J11, so a pass that
fires on another fault's text shows up.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from sowhat.faults import get_fault
from sowhat.importer import import_markdown
from sowhat.judge.client import JudgeClient, create_client
from sowhat.judge.passes import run_judge
from sowhat.load import load_yaml_rt
from sowhat.model import Project
from sowhat.report import Report

EXAMPLES_PATH = Path(__file__).resolve().parent / "examples.yaml"
PASSES = ["J8", "J9", "J10", "J11"]
NO_JOB_PASSES = ["J2", "J9"]


class StyleExample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    code: str
    flag: bool
    target: int
    why: str
    audience: str
    takeaway: str
    exemplar: str | None = None
    claim: str | None = None
    sentences: list[str]

    @property
    def passes(self) -> list[str]:
        return NO_JOB_PASSES if self.code == "S01" else PASSES

    def project(self) -> Project:
        document = import_markdown(
            " ".join(self.sentences), audience=self.audience, takeaway=self.takeaway
        )
        document.exemplar = self.exemplar
        if self.claim is not None:
            document.sections[0].paragraphs[0].claim = self.claim
        return Project(document=document)

    def hit(self, report: Report) -> bool:
        return any(f.code == self.code and f.sentence == self.target for f in report.findings)


def load_examples(path: Path = EXAMPLES_PATH) -> list[StyleExample]:
    return [StyleExample.model_validate(raw) for raw in load_yaml_rt(path)]


def format_results(results: Iterable[tuple[StyleExample, Report]]) -> str:
    results = list(results)
    lines = []
    for code in sorted({ex.code for ex, _ in results}):
        rows = [(ex, ex.hit(report)) for ex, report in results if ex.code == code]
        caught = [hit for ex, hit in rows if ex.flag]
        wrong = [hit for ex, hit in rows if not ex.flag]
        lines.append(
            f"{code} ({get_fault(code).name}): caught {sum(caught)}/{len(caught)}, "
            f"flagged {sum(wrong)}/{len(wrong)} near misses"
        )
    for ex, report in results:
        mark = "ok" if ex.hit(report) == ex.flag else "WRONG"
        found = ", ".join(f"{f.code}@{f.sentence}" for f in report.findings) or "nothing"
        lines.append(f"  {mark:<5} {ex.id}: {found}")
    return "\n".join(lines)


def run(client: JudgeClient) -> list[tuple[StyleExample, Report]]:
    results = [(ex, run_judge(ex.project(), client, passes=ex.passes)) for ex in load_examples()]
    for ex, report in results:
        if report.unchecked:
            raise RuntimeError(f"{ex.id}: {report.unchecked_note}")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", default="claude")
    parser.add_argument("--model", default=None)
    args = parser.parse_args()
    print(format_results(run(create_client(args.provider, model=args.model))))


if __name__ == "__main__":
    main()
