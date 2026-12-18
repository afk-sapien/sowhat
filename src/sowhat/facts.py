"""Facts ledger, glossary, waivers, and verification records."""

from __future__ import annotations

import hashlib
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Verifier(StrEnum):
    HUMAN = "human"
    AGENT = "agent"


class FactValueRange(BaseModel):
    model_config = ConfigDict(extra="allow")

    min: float | int | None = None
    max: float | int | None = None
    exact: float | int | None = None
    unit: str | None = None


class Fact(BaseModel):
    """A single verifiable statement in facts.yaml."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1)
    statement: str = Field(..., min_length=1)
    source: str = Field(..., min_length=1)
    scope: str | None = None
    value: FactValueRange | float | int | str | dict[str, Any] | None = None
    verified_by: Verifier = Verifier.HUMAN
    check: str | None = None


class GlossaryEntry(BaseModel):
    """A controlled term in glossary.yaml."""

    model_config = ConfigDict(extra="forbid")

    term: str = Field(..., min_length=1)
    definition: str = Field(..., min_length=1)
    must_not_reduce_to: list[str] = Field(default_factory=list)
    aliases_allowed: list[str] = Field(default_factory=list)
    not_the_same_as: list[str] = Field(default_factory=list)


class Waiver(BaseModel):
    """Human-only fault waiver in waivers.yaml."""

    model_config = ConfigDict(extra="forbid")

    node: str = Field(..., min_length=1)
    code: str = Field(..., min_length=1)
    why: str = Field(..., min_length=1)
    by: str = Field(..., min_length=1)

    @field_validator("code")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        return value.strip().upper()


class VerificationRecord(BaseModel):
    """Human-only verification snapshot in verified.yaml (supports F05 and status checks)."""

    model_config = ConfigDict(extra="forbid")

    node: str = Field(..., min_length=1)
    text_hash: str = Field(..., min_length=8)
    cites: list[str] = Field(default_factory=list)
    by: str = Field(..., min_length=1)


def hash_text(text: str) -> str:
    """Stable SHA-256 prefix hash of normalized prose text."""
    normalized = " ".join(text.split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
