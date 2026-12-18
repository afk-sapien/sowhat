"""Structured finding and report models."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from sowhat.faults import Severity


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    node: str
    severity: Severity
    message: str
    evidence: list[str] = Field(default_factory=list)
    source: str
    sentence: int | None = None
    waived: bool = False


class Report(BaseModel):
    model_config = ConfigDict(extra="forbid")

    findings: list[Finding] = Field(default_factory=list)

    @property
    def active_findings(self) -> list[Finding]:
        return [f for f in self.findings if not f.waived]

    @property
    def has_errors(self) -> bool:
        return any(f.severity == Severity.ERROR for f in self.active_findings)

    def to_json(self, indent: int = 2) -> str:
        payload: list[dict[str, Any]] = [
            f.model_dump(mode="json", exclude_none=True) for f in self.findings
        ]
        return json.dumps(payload, indent=indent)

    def to_text(self) -> str:
        if not self.findings:
            return "No findings."
        lines: list[str] = []
        for f in self.findings:
            prefix = "[WAIVED] " if f.waived else ""
            ev = f" (evidence: {', '.join(f.evidence)})" if f.evidence else ""
            lines.append(
                f"{prefix}{f.severity.value.upper()} {f.code} [{f.node}] ({f.source}): "
                f"{f.message}{ev}"
            )
        return "\n".join(lines)
