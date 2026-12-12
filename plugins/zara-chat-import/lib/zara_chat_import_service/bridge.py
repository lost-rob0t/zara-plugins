"""Memory bridge: the ONLY surface through which the plugin touches memory.

Every read and write goes through a MemoryManager-shaped object; the plugin
never imports chromadb and never reads or writes collections directly. The
default manager is built with the house constructor (build_memory_manager)
over the global [memory] configuration section, imported lazily.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional


MAX_SEARCH_K = 20
DEFAULT_SEARCH_K = 5


SOURCE_FILTER_OVERFETCH_FACTOR = 4


def clamp_k(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return DEFAULT_SEARCH_K
    return max(1, min(MAX_SEARCH_K, value))


def _filter_window(k: int, source: Optional[str]) -> int:
    if not source:
        return k
    return k * SOURCE_FILTER_OVERFETCH_FACTOR


def _entry_field(entry: Mapping[str, Any], name: str) -> Any:
    if name in entry:
        return entry[name]
    metadata = entry.get("metadata")
    return metadata.get(name) if isinstance(metadata, Mapping) else None


def _render_citation(entry: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "source": _entry_field(entry, "source") or "",
        "conversation_id": _entry_field(entry, "conversation_id") or "",
        "export_sha": _entry_field(entry, "export_sha") or "",
        "kind": _entry_field(entry, "kind") or "",
        "origin": _entry_field(entry, "origin") or "",
        "title": _entry_field(entry, "title") or "",
    }


def _render_social_citation(entry: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "source": _entry_field(entry, "source") or "",
        "conversation_id": _entry_field(entry, "conversation_id") or "",
        "channel_id": _entry_field(entry, "channel_id") or "",
        "author": _entry_field(entry, "author_id") or "",
        "own": bool(_entry_field(entry, "own")),
        "export_sha": _entry_field(entry, "export_sha") or "",
    }


class MemoryBridge:
    """Thin, honest wrapper over one MemoryManager instance."""

    def __init__(self, manager: Any) -> None:
        self._manager = manager

    @classmethod
    def from_config(cls, memory_section: Optional[Mapping[str, Any]] = None):
        section = memory_section
        if section is None:
            from zara.config import get_config

            section = get_config().get_section("memory")
        from zara.memory import build_memory_manager

        return cls(build_memory_manager(dict(section)))

    @property
    def manager(self) -> Any:
        return self._manager

    def apply_personal(
        self,
        records: Iterable[Any],
        *,
        source: str,
        exclude_conversation_ids: Optional[Iterable[str]] = None,
    ) -> Dict[str, Any]:
        from dataclasses import asdict

        result = self._manager.apply_imported_records(
            list(records),
            source=source,
            exclude_conversation_ids=list(exclude_conversation_ids or []),
        )
        return asdict(result)

    def apply_social(
        self,
        records: Iterable[Any],
        *,
        source: str,
        author_ids_by_conversation: Optional[Mapping[str, Iterable[str]]] = None,
        exclude_conversation_ids: Optional[Iterable[str]] = None,
    ) -> Dict[str, Any]:
        from dataclasses import asdict

        result = self._manager.apply_social_records(
            list(records),
            source=source,
            author_ids_by_conversation=dict(author_ids_by_conversation or {}),
            exclude_conversation_ids=list(exclude_conversation_ids or []),
        )
        return asdict(result)

    def delete_source(
        self, source: str, conversation_id: Optional[str] = None
    ) -> Dict[str, Any]:
        from dataclasses import asdict

        result = self._manager.delete_by_source(
            source, conversation_id=conversation_id
        )
        return asdict(result)

    def source_summaries(self) -> List[Dict[str, Any]]:
        return list(self._manager.import_source_summaries())

    def search(
        self,
        query: str,
        k: int = DEFAULT_SEARCH_K,
        time_start: Optional[str] = None,
        time_end: Optional[str] = None,
        sort_by_time: bool = False,
        source: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        from zara.memory import memory_entry_date_suffix

        limit = clamp_k(k)
        window = _filter_window(limit, source)
        entries = self._manager.retrieve(
            query,
            k=window,
            time_start=time_start,
            time_end=time_end,
            sort_by_time=sort_by_time,
        )
        rendered = []
        for entry in entries:
            entry_source = _entry_field(entry, "source") or ""
            if source and entry_source != source:
                continue
            rendered.append(
                {
                    "text": entry.get("text", "")
                    + memory_entry_date_suffix(entry),
                    "citation": _render_citation(entry),
                }
            )
            if len(rendered) >= limit:
                break
        return rendered[:limit]

    def search_social(
        self,
        query: str,
        k: int = DEFAULT_SEARCH_K,
        source: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        from zara.memory import (
            memory_entry_date_suffix,
            social_entry_attribution,
        )

        limit = clamp_k(k)
        window = _filter_window(limit, source)
        entries = self._manager.retrieve_social(query, k=window)
        rendered = []
        for entry in entries:
            entry_source = _entry_field(entry, "source") or ""
            if source and entry_source != source:
                continue
            rendered.append(
                {
                    "text": entry.get("text", "")
                    + memory_entry_date_suffix(entry)
                    + social_entry_attribution(entry),
                    "citation": _render_social_citation(entry),
                }
            )
            if len(rendered) >= limit:
                break
        return rendered[:limit]
