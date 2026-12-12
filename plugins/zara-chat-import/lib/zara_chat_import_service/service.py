"""ChatImportService: consent-gated import, cited search, fetch, status, forget.

The service returns JSON-safe dicts and never raises for expected failure
modes: recognition, parsing, validation, and gate refusals come back as
structured {"status": "error"} results. All plugin state lives in the
XDG-private manifest directory; memory access goes through the bridge only.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

from .bridge import DEFAULT_SEARCH_K, MAX_SEARCH_K, MemoryBridge, clamp_k
from .core import ImportManifest, MANIFEST_FILENAME, build_preview, mask_email, route_records
from .providers import ProviderRegistry


def _default_state_dir() -> Path:
    import os

    xdg = os.environ.get("XDG_CONFIG_HOME") or str(
        Path.home() / ".config"
    )
    return Path(xdg) / "zarathushtra" / "plugins" / "chat-import"


def social_author_mapping(
    settings: Mapping[str, Any], records: Iterable[Any]
) -> Dict[str, List[str]]:
    """Resolve the configured author identity mapping for social records.

    Per-conversation entries win over the default list; conversations with
    no identity at all are omitted so the memory-side consent gate refuses
    them (fail closed).
    """

    by_conversation = settings.get("social_author_ids_by_conversation")
    default_ids = settings.get("default_social_author_ids")
    default_list = (
        list(default_ids)
        if isinstance(default_ids, list) and default_ids
        else []
    )
    mapping: Dict[str, List[str]] = {}
    for record in records:
        conversation_id = getattr(record, "conversation_id", "")
        if not conversation_id:
            continue
        specific = None
        if isinstance(by_conversation, Mapping):
            candidate = by_conversation.get(conversation_id)
            if isinstance(candidate, list) and candidate:
                specific = list(candidate)
        if specific:
            mapping[conversation_id] = specific
        elif default_list:
            mapping[conversation_id] = list(default_list)
    return mapping


def account_email_from_archive(path: str) -> Optional[str]:
    """Read the account email from an export's user.json, when present.

    Bounded read of a single zip entry (ChatGPT exports carry user.json);
    anything unreadable renders None. The value is masked before it ever
    reaches a preview.
    """

    try:
        with zipfile.ZipFile(path) as archive:
            if "user.json" not in archive.namelist():
                return None
            payload = json.loads(archive.read("user.json").decode("utf-8"))
    except (OSError, ValueError, zipfile.BadZipFile):
        return None
    if not isinstance(payload, dict):
        return None
    email = payload.get("email")
    return email if isinstance(email, str) else None


def _error(message: str) -> Dict[str, Any]:
    return {"status": "error", "error": message}


class ChatImportService:
    def __init__(
        self,
        *,
        state_dir: Optional[Path] = None,
        bridge: Optional[MemoryBridge] = None,
        bridge_factory: Optional[Any] = None,
        registry: Optional[ProviderRegistry] = None,
        settings: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self._state_dir = Path(state_dir) if state_dir else _default_state_dir()
        self._bridge = bridge
        self._bridge_factory = bridge_factory or MemoryBridge.from_config
        self._registry = registry
        self.settings = dict(settings or {})
        self._manifest = ImportManifest(self._state_dir / MANIFEST_FILENAME)

    @property
    def bridge(self) -> MemoryBridge:
        if self._bridge is None:
            self._bridge = self._bridge_factory()
        return self._bridge

    @property
    def registry(self) -> ProviderRegistry:
        if self._registry is None:
            self._registry = ProviderRegistry()
        return self._registry

    def manifest(self) -> ImportManifest:
        return self._manifest

    def import_export(
        self,
        path_or_uri: str,
        provider: str = "auto",
        dry_run: bool = True,
        consent: bool = False,
        exclude_conversation_ids: Optional[Iterable[str]] = None,
    ) -> Dict[str, Any]:
        if not isinstance(path_or_uri, str) or not path_or_uri.strip():
            return _error("path_or_uri must be a non-empty path or uri")
        exclude = exclude_conversation_ids
        if isinstance(exclude, str):
            return _error(
                "exclude_conversation_ids must be an iterable of conversation "
                "ids, not a single string"
            )
        exclude_list = [str(item) for item in (exclude or [])]
        try:
            detected, _confidence = self.registry.detect(str(path_or_uri), provider)
        except LookupError as error:
            return _error(str(error))
        try:
            records = list(detected.parse(str(path_or_uri)))
        except (OSError, ValueError) as error:
            return _error(f"export could not be parsed: {error}")
        provider_id = detected.provider_id
        export_sha = ""
        if records:
            provenance = getattr(records[0], "provenance", {}) or {}
            export_sha = str(provenance.get("export_sha", ""))
        masked_email = mask_email(account_email_from_archive(str(path_or_uri)))

        preview = build_preview(
            records,
            provider_id=provider_id,
            path=str(path_or_uri),
            export_sha=export_sha,
            masked_email=masked_email,
            exclude_conversation_ids=exclude_list,
        )
        if dry_run or not consent:
            preview["consent_hint"] = (
                "dry-run preview: nothing was stored. Pass dry_run=false AND "
                "consent=true to import for real."
            )
            return preview

        routed = route_records(records)
        social_mapping = social_author_mapping(self.settings, routed["social"])
        missing = [
            getattr(record, "conversation_id", "?")
            for record in routed["social"]
            if getattr(record, "conversation_id", "") not in social_mapping
        ]
        if missing:
            return _error(
                "social conversations have no configured author identity "
                f"{missing}; add social_author_ids_by_conversation or "
                "default_social_author_ids to [plugins.zara-chat-import] and "
                "make sure the authors are opted in under [memory]"
            )

        social_result = None
        personal_result = None
        try:
            if routed["social"]:
                social_result = self.bridge.apply_social(
                    routed["social"],
                    source=provider_id,
                    author_ids_by_conversation=social_mapping,
                    exclude_conversation_ids=exclude_list,
                )
            personal_result = self.bridge.apply_personal(
                routed["personal"],
                source=provider_id,
                exclude_conversation_ids=exclude_list,
            )
        except (ValueError, RuntimeError) as error:
            return self._partial_failure_result(
                provider_id,
                str(path_or_uri),
                str(error),
                social_result,
                personal_result,
            )

        manifest_entry = {
            "source": provider_id,
            "path": str(path_or_uri),
            "export_sha": export_sha,
            "personal_stored": personal_result["stored"],
            "social_stored": social_result["stored"] if social_result else 0,
            "skipped_excluded": personal_result["skipped_excluded"],
            "skipped_do_not_remember": personal_result["skipped_do_not_remember"],
        }
        self._manifest.record_import(manifest_entry)
        self._manifest.register_archive(
            provider_id, str(path_or_uri), export_sha, provider_id
        )
        return {
            "status": "imported",
            "source": provider_id,
            "path": str(path_or_uri),
            "export_sha": export_sha,
            "personal": personal_result,
            "social": social_result,
            "manifest_updated": True,
            "forget_hint": f"forget_chat_import(source='{provider_id}')",
        }

    @staticmethod
    def _partial_failure_result(
        provider_id,
        path,
        error,
        social_result,
        personal_result,
    ) -> Dict[str, Any]:
        partial = {"social": social_result, "personal": personal_result}
        stored_bits = []
        if social_result is not None:
            stored_bits.append(
                f"{social_result['stored']} social records stored"
            )
        if personal_result is not None:
            stored_bits.append(
                f"{personal_result['stored']} personal records stored"
            )
        state = (
            "; ".join(stored_bits) if stored_bits else "nothing was stored"
        )
        return {
            "status": "error",
            "error": f"import failed before completion: {error} ({state})",
            "source": provider_id,
            "path": path,
            "partial_state": partial,
            "recovery_hint": (
                "If any records were stored, "
                f"forget_chat_import(source='{provider_id}') removes them; "
                "fix the refusal or failure and re-run the import."
            ),
        }

    def search(
        self,
        query: str,
        k: int = DEFAULT_SEARCH_K,
        time_start: str = "",
        time_end: str = "",
        sort_by_time: bool = False,
        source: str = "",
    ) -> Dict[str, Any]:
        if not isinstance(query, str) or not query.strip():
            return _error("query must be a non-empty string")
        limit = clamp_k(k)
        personal = self.bridge.search(
            query.strip(),
            k=limit,
            time_start=time_start or None,
            time_end=time_end or None,
            sort_by_time=bool(sort_by_time),
            source=source or None,
        )
        social = self.bridge.search_social(query.strip(), k=limit, source=source or None)
        return {
            "status": "ok",
            "query": query.strip(),
            "k": limit,
            "source_filter": source or None,
            "personal": personal,
            "social": social,
            "hint": (
                "Cite a hit with fetch_chat_conversation(source, "
                "conversation_id) to read the archived conversation."
            ),
        }

    def fetch(self, source: str, conversation_id: str) -> Dict[str, Any]:
        if not isinstance(source, str) or not source.strip():
            return _error("source must be a non-empty provider id")
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            return _error("conversation_id must be a non-empty string")
        archive = self._manifest.archive_for(source.strip())
        if archive is None:
            return _error(
                f"no archive registered for source {source.strip()!r}; "
                "import the export again to register it"
            )
        try:
            provider = self.registry.by_id(archive["provider_id"])
        except LookupError as error:
            return _error(str(error))
        scanned = 0
        try:
            for record in provider.parse(archive["path"]):
                scanned += 1
                if (
                    record.conversation_id == conversation_id.strip()
                    and record.source == source.strip()
                ):
                    return self._render_fetched(record, archive)
        except (OSError, ValueError) as error:
            return _error(f"registered archive could not be re-read: {error}")
        return _error(
            f"conversation {conversation_id.strip()!r} not found in the "
            f"registered archive ({scanned} conversations scanned); the "
            "archive may have been replaced since the import"
        )

    @staticmethod
    def _render_fetched(record: Any, archive: Mapping[str, Any]) -> Dict[str, Any]:
        provenance = getattr(record, "provenance", {}) or {}
        return {
            "status": "ok",
            "source": record.source,
            "conversation_id": record.conversation_id,
            "archive_path": archive["path"],
            "export_sha": provenance.get("export_sha", ""),
            "title": record.title,
            "text": record.gist,
            "msg_counts": dict(getattr(record, "msg_counts", {}) or {}),
            "memory_scope": record.memory_scope,
            "model_era": record.model_era,
            "created": record.created.isoformat() if record.created else None,
            "updated": record.updated.isoformat() if record.updated else None,
            "effective_time": (
                record.effective_time.isoformat() if record.effective_time else None
            ),
        }

    def status(self) -> Dict[str, Any]:
        data = self._manifest.load()
        return {
            "status": "ok",
            "sources": self.bridge.source_summaries(),
            "imports": data["imports"],
            "archives": data["archives"],
            "partial_purges": data["partial_purges"],
        }

    def forget(
        self, source: str, channel_id: str = "", consent: bool = False
    ) -> Dict[str, Any]:
        if not isinstance(source, str) or not source.strip():
            return _error("source must be a non-empty provider id")
        source = source.strip()
        channel = channel_id.strip() if isinstance(channel_id, str) else ""
        if not consent:
            summary = next(
                (
                    entry
                    for entry in self.bridge.source_summaries()
                    if entry.get("source") == source
                ),
                None,
            )
            return {
                "status": "preview",
                "would_purge": summary or {"source": source, "records": 0},
                "archive": self._manifest.archive_for(source),
                "consent_hint": (
                    "pass consent=true to purge. delete_by_source spans the "
                    "imported-history store AND the social corpus; live "
                    "memories are untouched. Purges are idempotent."
                ),
            }
        result = self.bridge.delete_source(source, conversation_id=channel or None)
        if channel:
            self._manifest.record_partial_purge(source, channel, result["deleted"])
        else:
            self._manifest.forget_source(source)
        return {
            "status": "purged",
            "source": result["source"],
            "deleted": result["deleted"],
            "by_kind": result["by_kind"],
            "by_collection": result["by_collection"],
            "manifest_updated": True,
        }
