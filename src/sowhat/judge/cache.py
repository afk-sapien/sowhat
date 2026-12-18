"""Hash-keyed disk cache for judge verdicts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

DEFAULT_CACHE_PATH = Path(".sowhat/judge_cache.json")


def compute_cache_key(
    pass_name: str,
    prompt_version: str,
    model: str,
    payload_dict: dict[str, Any],
) -> str:
    """Compute a stable SHA-256 hex digest for a judge task invocation."""
    envelope = {
        "pass": pass_name.strip().upper(),
        "prompt_version": prompt_version,
        "model": model,
        "payload": payload_dict,
    }
    canonical = json.dumps(envelope, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class JudgeCache:
    """Persistent JSON cache of judge verdicts keyed by SHA-256 task hashes."""

    def __init__(
        self,
        path: Path | str = DEFAULT_CACHE_PATH,
        *,
        auto_load: bool = True,
    ) -> None:
        self.path = Path(path)
        self._entries: dict[str, dict[str, Any]] = {}
        if auto_load:
            self.load()

    def get(self, key: str) -> dict[str, Any] | None:
        """Return the cached verdict dict for key, or None on cache miss."""
        entry = self._entries.get(key)
        return dict(entry) if entry is not None else None

    def set(self, key: str, verdict_dict: dict[str, Any]) -> None:
        """Store a verdict dict in memory under key."""
        self._entries[key] = dict(verdict_dict)

    def save(self) -> None:
        """Persist all cached entries to disk as JSON."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp_path.write_text(
            json.dumps(self._entries, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        tmp_path.replace(self.path)

    def load(self) -> None:
        """Load cached entries from disk if the cache file exists."""
        if not self.path.exists():
            self._entries = {}
            return
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            self._entries = {}
            return
        self._entries = {str(k): v for k, v in raw.items() if isinstance(v, dict)}

    def clear(self) -> None:
        """Clear all entries in memory and remove the cache file on disk if present."""
        self._entries.clear()
        if self.path.exists():
            self.path.unlink()

    def __contains__(self, key: object) -> bool:
        return key in self._entries

    def __len__(self) -> int:
        return len(self._entries)
