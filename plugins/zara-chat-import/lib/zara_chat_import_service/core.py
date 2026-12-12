"""Pure chat-import plugin logic: masking, previews, routing, manifest state.

This module is deliberately free of Zara and langchain imports so the
deterministic test suite runs on the standard library alone.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

MANIFEST_VERSION = 1
MANIFEST_FILENAME = "manifest.json"
DEFAULT_PREVIEW_MAX_CONVERSATIONS = 200

_PERSONAL_SCOPE = "personal"
_SOCIAL_SCOPE = "social"


def mask_email(value: Any) -> str:
    """Mask an account email so previews never leak the address.

    The first character of the local part and of the domain survive so a
    human can tell which account a preview belongs to; everything else is
    replaced with "***". Non-strings render empty.
    """

    if not isinstance(value, str) or not value:
        return ""
    if "@" in value:
        local, domain = value.split("@", 1)
        return f"{local[:1]}***@{domain[:1]}***"
    return f"{value[:1]}***"


def route_records(records: Iterable[Any]) -> Dict[str, List[Any]]:
    """Split records into personal and social application batches.

    Any other memory_scope value fails closed: the caller decides explicitly,
    records are never silently dropped.
    """

    routed: Dict[str, List[Any]] = {"personal": [], "social": []}
    for record in records:
        scope = getattr(record, "memory_scope", _PERSONAL_SCOPE)
        if scope == _PERSONAL_SCOPE:
            routed["personal"].append(record)
        elif scope == _SOCIAL_SCOPE:
            routed["social"].append(record)
        else:
            raise ValueError(
                f"conversation {getattr(record, 'conversation_id', '?')!r} has "
                f"unknown memory_scope {scope!r}"
            )
    return routed


def _record_timestamp(record: Any) -> Optional[datetime]:
    for field in ("effective_time", "created", "updated"):
        value = getattr(record, field, None)
        if value is not None:
            return value
    return None


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value is not None else None


def build_preview(
    records: Iterable[Any],
    *,
    provider_id: str,
    path: str,
    export_sha: str,
    masked_email: Optional[str] = None,
    exclude_conversation_ids: Iterable[str] = (),
    max_conversations: int = DEFAULT_PREVIEW_MAX_CONVERSATIONS,
) -> Dict[str, Any]:
    """Build the consent/preview report for one parsed export.

    The report enumerates what WOULD be stored: conversation count, real
    date window, model eras, per-scope counts, the masked account email
    when the archive carries one, and bounded per-conversation rows that
    mark do-not-remember flags and user exclusions. Nothing is stored.
    """

    records = list(records)
    excluded = list(exclude_conversation_ids)
    dated: List[datetime] = []
    model_eras: Dict[str, int] = {}
    scopes = {_PERSONAL_SCOPE: 0, _SOCIAL_SCOPE: 0}
    do_not_remember: List[str] = []
    rows: List[Dict[str, Any]] = []
    for record in records:
        scope = getattr(record, "memory_scope", _PERSONAL_SCOPE)
        if scope in scopes:
            scopes[scope] += 1
        timestamp = _record_timestamp(record)
        if timestamp is not None:
            dated.append(timestamp)
        era = getattr(record, "model_era", None)
        if era:
            model_eras[era] = model_eras.get(era, 0) + 1
        flagged = bool(getattr(record, "is_do_not_remember", False))
        conversation_id = getattr(record, "conversation_id", "")
        if flagged:
            do_not_remember.append(conversation_id)
        if len(rows) < max_conversations:
            rows.append(
                {
                    "conversation_id": conversation_id,
                    "title": getattr(record, "title", ""),
                    "memory_scope": scope,
                    "dated": timestamp is not None,
                    "is_do_not_remember": flagged,
                    "excluded": conversation_id in excluded,
                    "msg_counts": dict(getattr(record, "msg_counts", {}) or {}),
                }
            )
    return {
        "status": "preview",
        "provider": provider_id,
        "path": path,
        "export_sha": export_sha,
        "conversation_count": len(records),
        "date_window": {
            "earliest": _iso(min(dated)) if dated else None,
            "latest": _iso(max(dated)) if dated else None,
            "undated": len(records) - len(dated),
        },
        "model_eras": dict(sorted(model_eras.items())),
        "scopes": scopes,
        "account_email_masked": masked_email or None,
        "excluded_conversation_ids": excluded,
        "do_not_remember": do_not_remember,
        "conversations_truncated": len(records) > len(rows),
        "conversations": rows,
    }


class ImportManifest:
    """XDG-private plugin state: import runs, archive registry, purges.

    Every mutation persists atomically (temp file + os.replace) with
    owner-only permissions so a crash never leaves a partial manifest and
    other users never read import history.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    def load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return self._empty()
        if not isinstance(data, dict) or data.get("version") != MANIFEST_VERSION:
            return self._empty()
        data.setdefault("imports", [])
        data.setdefault("archives", {})
        data.setdefault("partial_purges", [])
        return data

    @staticmethod
    def _empty() -> Dict[str, Any]:
        return {
            "version": MANIFEST_VERSION,
            "imports": [],
            "archives": {},
            "partial_purges": [],
        }

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _persist(self, data: Dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp_path = self._path.with_name(f"{self._path.name}.tmp")
        descriptor = os.open(
            temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
        )
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
        os.replace(temp_path, self._path)

    def save(self) -> None:
        self._persist(self.load())

    def record_import(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        data = self.load()
        recorded = {"recorded_at": self._now(), **entry}
        data["imports"].append(recorded)
        self._persist(data)
        return recorded

    def register_archive(
        self, source: str, path: str, export_sha: str, provider_id: str
    ) -> Dict[str, Any]:
        data = self.load()
        archive = data["archives"].setdefault(
            source,
            {"imports": []},
        )
        archive.update(
            {
                "path": path,
                "export_sha": export_sha,
                "provider_id": provider_id,
                "registered_at": self._now(),
            }
        )
        archive["imports"].append(self._now())
        self._persist(data)
        return archive

    def archive_for(self, source: str) -> Optional[Dict[str, Any]]:
        archive = self.load()["archives"].get(source)
        return dict(archive) if archive else None

    def record_partial_purge(
        self, source: str, channel_id: str, deleted: int
    ) -> None:
        data = self.load()
        data["partial_purges"].append(
            {
                "source": source,
                "channel_id": channel_id,
                "deleted": deleted,
                "recorded_at": self._now(),
            }
        )
        self._persist(data)

    def forget_source(self, source: str) -> bool:
        data = self.load()
        before_imports = len(data["imports"])
        before_purges = len(data["partial_purges"])
        data["imports"] = [
            entry for entry in data["imports"] if entry.get("source") != source
        ]
        data["partial_purges"] = [
            entry
            for entry in data["partial_purges"]
            if entry.get("source") != source
        ]
        removed_archive = data["archives"].pop(source, None) is not None
        removed = (
            len(data["imports"]) < before_imports
            or len(data["partial_purges"]) < before_purges
            or removed_archive
        )
        if removed:
            self._persist(data)
        return removed
