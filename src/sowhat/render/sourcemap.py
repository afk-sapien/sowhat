"""Source map linking rendered output lines/columns back to sowhat node IDs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SourceSpan(BaseModel):
    """Maps a span in rendered text to a node ID."""

    model_config = ConfigDict(extra="forbid")

    node_id: str
    level: Literal["section", "paragraph", "sentence"]
    start_line: int = Field(..., ge=1)
    end_line: int = Field(..., ge=1)
    start_col: int = Field(default=1, ge=1)
    end_col: int | None = Field(default=None, ge=1)


class SourceMap(BaseModel):
    """Collection of spans for a rendered output file."""

    model_config = ConfigDict(extra="forbid")

    format: str = "markdown"
    spans: list[SourceSpan] = Field(default_factory=list)

    def nodes_at_line(self, line: int) -> list[SourceSpan]:
        """Return all spans covering a 1-indexed line number."""
        return [s for s in self.spans if s.start_line <= line <= s.end_line]

    def deepest_node_at(self, line: int, col: int | None = None) -> SourceSpan | None:
        """Return the most specific node (sentence > paragraph > section) at line/col."""
        priority = {"sentence": 3, "paragraph": 2, "section": 1}
        candidates = self.nodes_at_line(line)
        if col is not None:
            col_matches = [
                s
                for s in candidates
                if s.start_line == s.end_line
                and s.start_col <= col
                and (s.end_col is None or col <= s.end_col)
            ]
            if col_matches:
                candidates = col_matches
        if not candidates:
            return None
        return max(candidates, key=lambda s: priority[s.level])

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.model_dump(mode="json", exclude_none=True), indent=indent) + "\n"

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_json(), encoding="utf-8")
