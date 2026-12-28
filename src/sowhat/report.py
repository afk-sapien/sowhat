"""Structured finding and report models."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from sowhat.faults import Severity

_MAX_UNCHECKED_LISTED = 10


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
    # Judge tasks without a valid verdict: task id -> reason.
    unchecked: dict[str, str] = Field(default_factory=dict)

    @property
    def active_findings(self) -> list[Finding]:
        return [f for f in self.findings if not f.waived]

    @property
    def has_errors(self) -> bool:
        return any(f.severity == Severity.ERROR for f in self.active_findings)

    @property
    def unchecked_note(self) -> str:
        """Say how many judge tasks were not checked and why, or '' for a complete report."""
        if not self.unchecked:
            return ""
        lines = [f"INCOMPLETE: {len(self.unchecked)} judge task(s) were not checked."]
        lines.extend(
            f"  {task_id}: {reason}"
            for task_id, reason in list(self.unchecked.items())[:_MAX_UNCHECKED_LISTED]
        )
        if len(self.unchecked) > _MAX_UNCHECKED_LISTED:
            lines.append(f"  ... and {len(self.unchecked) - _MAX_UNCHECKED_LISTED} more")
        return "\n".join(lines)

    def to_json(self, indent: int = 2) -> str:
        """Return a JSON list of findings, or an object with `unchecked` for an incomplete report."""
        findings: list[dict[str, Any]] = [
            f.model_dump(mode="json", exclude_none=True) for f in self.findings
        ]
        payload = (
            {"findings": findings, "unchecked": self.unchecked} if self.unchecked else findings
        )
        return json.dumps(payload, indent=indent)

    def to_text(self) -> str:
        if not self.findings and not self.unchecked:
            return "No findings."
        lines: list[str] = []
        for f in self.findings:
            prefix = "[WAIVED] " if f.waived else ""
            ev = f" (evidence: {', '.join(f.evidence)})" if f.evidence else ""
            lines.append(
                f"{prefix}{f.severity.value.upper()} {f.code} [{f.node}] ({f.source}): "
                f"{f.message}{ev}"
            )
        if self.unchecked:
            lines.append(self.unchecked_note)
        return "\n".join(lines)
