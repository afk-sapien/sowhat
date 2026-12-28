"""Core pydantic data model for sowhat documents and nodes."""

from __future__ import annotations

import re
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sowhat.facts import Fact, GlossaryEntry, VerificationRecord, Waiver

SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")


class Relation(StrEnum):
    OPENS = "opens"
    RAISES = "raises"
    ANSWERS = "answers"
    SUPPORTS = "supports"
    ELABORATES = "elaborates"
    EXEMPLIFIES = "exemplifies"
    RESULTS = "results"
    CONTRASTS = "contrasts"
    LIMITS = "limits"
    CONTINUES = "continues"


WEAK_RELATIONS: frozenset[Relation] = frozenset({Relation.ELABORATES, Relation.CONTINUES})


class NodeStatus(StrEnum):
    PLANNED = "planned"
    DRAFTED = "drafted"
    CHECKED = "checked"
    APPROVED = "approved"


class AuthorKind(StrEnum):
    HUMAN = "human"
    AGENT = "agent"


class ParagraphKind(StrEnum):
    PROSE = "prose"
    FIGURE = "figure"
    TABLE = "table"
    EQUATION = "equation"
    CODE = "code"
    LIST = "list"


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_words: int | None = Field(default=None, ge=0)
    max_words: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def check_bounds(self) -> Budget:
        if (
            self.min_words is not None
            and self.max_words is not None
            and self.min_words > self.max_words
        ):
            raise ValueError("min_words must be <= max_words")
        return self


class Link(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: str = Field(..., min_length=1)
    rel: Relation
    why: str = Field(..., min_length=1)


class NodeBase(BaseModel):
    """Fields shared by Sentence, Paragraph, and Section."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1)
    claim: str = Field(..., min_length=1)
    link: Link
    also: list[Link] = Field(default_factory=list)
    status: NodeStatus | None = None
    author: AuthorKind | None = None

    @field_validator("id")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        if not SLUG_RE.match(value):
            raise ValueError(
                f"Invalid node id {value!r}: must start with alphanumeric and contain only "
                "alphanumerics, '.', '_', or '-'."
            )
        return value


class Sentence(NodeBase):
    """Smallest prose unit with explicit intent and link."""

    text: str | None = None
    adds: str = Field(..., min_length=1)
    facts: list[str] = Field(default_factory=list)
    cites: list[str] = Field(default_factory=list)
    defines: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_text_required(self) -> Sentence:
        if self.status != NodeStatus.PLANNED and (self.text is None or not self.text.strip()):
            raise ValueError(
                f"Sentence {self.id!r} requires non-empty text unless status='planned'"
            )
        return self


class Paragraph(NodeBase):
    """A paragraph of sentences, lightweight raw prose, or a non-prose block."""

    role: str | None = None
    kind: ParagraphKind = ParagraphKind.PROSE
    budget: Budget | None = None
    sentences: list[Sentence] = Field(default_factory=list)
    text: str | None = None
    content: str | None = None

    @model_validator(mode="after")
    def check_kind_contents(self) -> Paragraph:
        if self.kind == ParagraphKind.PROSE:
            if self.content is not None:
                raise ValueError(
                    f"Prose paragraph {self.id!r} must use 'sentences' or 'text', not 'content'"
                )
            if self.sentences and self.text is not None:
                raise ValueError(
                    f"Prose paragraph {self.id!r} cannot define both 'sentences' and raw 'text'"
                )
            if (
                self.status != NodeStatus.PLANNED
                and not self.sentences
                and (self.text is None or not self.text.strip())
            ):
                raise ValueError(
                    f"Prose paragraph {self.id!r} requires 'sentences' or 'text' "
                    "unless status='planned'"
                )
        else:
            if self.sentences or self.text is not None:
                raise ValueError(
                    f"Non-prose block {self.id!r} (kind={self.kind.value}) must use 'content'"
                )
            if self.status != NodeStatus.PLANNED and (
                self.content is None or not self.content.strip()
            ):
                raise ValueError(
                    f"Non-prose block {self.id!r} requires 'content' unless status='planned'"
                )
        return self


class Section(NodeBase):
    """A section containing paragraphs and optional nested sections."""

    heading: str = Field(..., min_length=1)
    budget: Budget | None = None
    paragraphs: list[Paragraph] = Field(default_factory=list)
    sections: list[Section] = Field(default_factory=list)


class DocumentManifest(BaseModel):
    """Schema for doc.yaml, where sections may be file paths or inline Section objects."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str = Field(default="doc", min_length=1)
    title: str | None = None
    schema_name: str | None = Field(default=None, alias="schema")
    audience: str = Field(..., min_length=1)
    takeaway: str = Field(..., min_length=1)
    budget: Budget | None = None
    bibliography: str | None = None
    exemplar: str | None = Field(default=None, min_length=1)
    frontmatter: dict[str, Any] | None = None
    sections: list[str | Section] = Field(default_factory=list)


class Document(BaseModel):
    """A fully resolved document with inline Section objects."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str = Field(default="doc", min_length=1)
    title: str | None = None
    schema_name: str | None = Field(default=None, alias="schema")
    audience: str = Field(..., min_length=1)
    takeaway: str = Field(..., min_length=1)
    budget: Budget | None = None
    bibliography: str | None = None
    exemplar: str | None = Field(default=None, min_length=1)
    frontmatter: dict[str, Any] | None = None
    sections: list[Section] = Field(default_factory=list)


class Project(BaseModel):
    """A loaded sowhat project directory (document + auxiliary files)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    document: Document
    facts: list[Fact] = Field(default_factory=list)
    glossary: list[GlossaryEntry] = Field(default_factory=list)
    waivers: list[Waiver] = Field(default_factory=list)
    verified: list[VerificationRecord] = Field(default_factory=list)
    root_dir: Path | None = None
    section_paths: dict[str, Path] = Field(default_factory=dict)


def export_json_schemas() -> dict[str, dict[str, Any]]:
    """Return JSON Schema dicts for core YAML file types."""
    return {
        "doc": DocumentManifest.model_json_schema(by_alias=True),
        "section": Section.model_json_schema(by_alias=True),
        "document": Document.model_json_schema(by_alias=True),
        "fact": Fact.model_json_schema(by_alias=True),
        "glossary_entry": GlossaryEntry.model_json_schema(by_alias=True),
        "waiver": Waiver.model_json_schema(by_alias=True),
        "verification": VerificationRecord.model_json_schema(by_alias=True),
    }
