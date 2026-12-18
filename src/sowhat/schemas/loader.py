"""Load document schemas (e.g. joss-paper) from YAML definitions."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from sowhat.load import load_yaml_rt
from sowhat.model import Budget

SCHEMAS_DIR = Path(__file__).resolve().parent


class SectionSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    heading: str = Field(..., min_length=1)
    required: bool = True
    roles: list[str] = Field(default_factory=list)
    excludes: list[str] = Field(default_factory=list)
    budget: Budget | None = None


class DocumentSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1)
    description: str = ""
    budget: Budget | None = None
    sections: list[SectionSchema] = Field(default_factory=list)

    def section_by_heading(self, heading: str) -> SectionSchema | None:
        target = heading.strip().lower()
        for sec in self.sections:
            if sec.heading.strip().lower() == target:
                return sec
        return None


def list_schemas() -> list[str]:
    """Return names of all bundled document schemas."""
    return sorted(p.stem for p in SCHEMAS_DIR.glob("*.yaml"))


def load_schema(name_or_path: str | Path) -> DocumentSchema:
    """Load a bundled schema by name (e.g. 'joss-paper') or from a YAML path."""
    p = Path(name_or_path)
    if p.suffix in (".yaml", ".yml") and p.exists():
        raw = load_yaml_rt(p)
        return DocumentSchema.model_validate(raw)

    bundled = SCHEMAS_DIR / f"{name_or_path}.yaml"
    if not bundled.exists():
        available = ", ".join(list_schemas())
        raise FileNotFoundError(f"Unknown document schema {name_or_path!r}. Available: {available}")
    raw = load_yaml_rt(bundled)
    return DocumentSchema.model_validate(raw)
