"""Configuration loading from sowhat.toml."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sowhat.faults import Severity, get_fault


class SowhatConfig(BaseModel):
    """Project-level thresholds, severity overrides, and external checker toggles."""

    model_config = ConfigDict(extra="forbid")

    max_reach: int = Field(default=4, ge=1)
    max_weak_chain: int = Field(default=2, ge=1)
    max_list_items: int = Field(default=5, ge=2)
    max_sentence_share: float = Field(default=0.55, gt=0.0, le=1.0)
    min_paragraph_sentences_for_share: int = Field(default=3, ge=2)
    feature_tour_min_run: int = Field(default=4, ge=2)
    severity_overrides: dict[str, Severity] = Field(default_factory=dict)
    banned_punctuation: list[str] = Field(default_factory=list)
    external_vale: bool = True
    external_slopguard: bool = True

    @field_validator("severity_overrides", mode="before")
    @classmethod
    def normalize_severity_keys(cls, value: Any) -> dict[str, Any]:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise TypeError("severity_overrides must be a mapping of fault code to severity")
        normalized: dict[str, Any] = {}
        for key, sev in value.items():
            code = str(key).strip().upper()
            # Validate code exists in catalog
            get_fault(code)
            normalized[code] = sev
        return normalized

    def severity_for(self, code: str) -> Severity:
        """Return effective severity for a fault code, applying overrides if configured."""
        normalized = code.strip().upper()
        if normalized in self.severity_overrides:
            return self.severity_overrides[normalized]
        return get_fault(normalized).default_severity


_TABLES = frozenset({"checks", "style", "severity", "severity_overrides", "external"})


def _extract_config_data(raw: dict[str, Any]) -> dict[str, Any]:
    """Flatten the optional [sowhat], [checks], [style], [severity], and [external] tables."""
    data: dict[str, Any] = {}
    known_fields = set(SowhatConfig.model_fields)

    # Support nested [sowhat] root table if used
    base = raw.get("sowhat") if isinstance(raw.get("sowhat"), dict) else raw

    unknown = sorted(k for k, v in base.items() if isinstance(v, dict) and k not in _TABLES)
    if unknown:
        raise ValueError(
            f"Unknown table [{unknown[0]}] in sowhat.toml. Known tables: "
            f"{', '.join(sorted(_TABLES))}."
        )

    for key, val in base.items():
        if key in known_fields:
            data[key] = val

    # Optional grouped subtables for ergonomics in sowhat.toml
    for table_name in ("checks", "style"):
        table = base.get(table_name)
        if isinstance(table, dict):
            for key, val in table.items():
                if key in known_fields:
                    data[key] = val

    severity_tbl = base.get("severity")
    if isinstance(severity_tbl, dict):
        merged = dict(data.get("severity_overrides") or {})
        merged.update(severity_tbl)
        data["severity_overrides"] = merged

    external_tbl = base.get("external")
    if isinstance(external_tbl, dict):
        if "vale" in external_tbl:
            data["external_vale"] = external_tbl["vale"]
        if "slopguard" in external_tbl:
            data["external_slopguard"] = external_tbl["slopguard"]
        if "slop_guard" in external_tbl:
            data["external_slopguard"] = external_tbl["slop_guard"]
        for key in ("external_vale", "external_slopguard"):
            if key in external_tbl:
                data[key] = external_tbl[key]

    return data


def load_config(root_dir: Path | None = None) -> SowhatConfig:
    """Load sowhat.toml from root_dir if present, otherwise return default SowhatConfig."""
    if root_dir is None:
        return SowhatConfig()

    config_path = root_dir / "sowhat.toml"
    if not config_path.is_file():
        return SowhatConfig()

    raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return SowhatConfig()

    return SowhatConfig.model_validate(_extract_config_data(raw))
