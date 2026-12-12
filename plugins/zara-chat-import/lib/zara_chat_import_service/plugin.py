"""Zara service plugin wiring for the chat-history importer.

Tool construction needs only langchain_core; everything Zara-specific
(memory manager, chat-import providers) resolves lazily on first tool use,
so the entrypoint constructs cleanly under the registry compatibility
runtime and the plugin stays inert until an operator asks for an import.
"""

from __future__ import annotations

import json
from typing import Any, List, Optional

from langchain_core.tools import StructuredTool
from zara.plugins import PluginMetadata, ServicePlugin

from .service import ChatImportService

PLUGIN_NAME = "zara-chat-import"
PLUGIN_VERSION = "0.1.0"
PLUGIN_DESCRIPTION = (
    "Import chat exports into memory with explicit consent, then search, "
    "fetch, and revoke them: cited dated hits, archive-faithful "
    "conversation fetches, manifest status, and source-level forget"
)

TOOL_NAMES = (
    "chat_import.fetch",
    "chat_import.forget",
    "chat_import.import",
    "chat_import.search",
    "chat_import.status",
)

TOOL_DESCRIPTIONS = {
    "chat_import.import": (
        "Preview or import a chat export archive (ChatGPT/Claude/Discord/"
        "opencode). Runs a dry-run preview by default: conversation count, "
        "date window, model eras, masked account email, and per-conversation "
        "do-not-remember marks. Real ingestion requires dry_run=false AND "
        "consent=true; without both, nothing is ever stored. Personal "
        "records land in imported memory, social records in the consented "
        "social corpus. exclude_conversation_ids skips listed conversations."
    ),
    "chat_import.search": (
        "Search imported chat history (personal and imported kinds) and the "
        "social corpus with dates and citations. Each hit carries source, "
        "conversation_id and export_sha so you can cite-then-fetch the full "
        "conversation; social hits are always speaker-attributed. A source "
        "filter over-fetches a bounded window (k times 4) and trims to k so "
        "matches beyond the naive first window still fill the result."
    ),
    "chat_import.fetch": (
        "Fetch one imported conversation's record straight from the "
        "registered archive (cite-then-fetch): the export is re-parsed, so "
        "the text is archive-faithful, never paraphrased from memory."
    ),
    "chat_import.status": (
        "Summarize what has been imported: per-source store summaries "
        "(records, kinds, conversations, date windows, export hashes) plus "
        "the plugin's own import manifest and registered archives."
    ),
    "chat_import.forget": (
        "Revoke imported data: purge every imported and social record of "
        "one source (or one channel within it) via the memory delete API "
        "and clean the plugin manifest. Previews what would be deleted "
        "until consent=true. Live memories are never touched."
    ),
}


class ZaraChatImportPlugin(ServicePlugin):
    enabled_by_default = True

    metadata = PluginMetadata(
        name=PLUGIN_NAME,
        version=PLUGIN_VERSION,
        api_version="1",
        plugin_type="service",
        description=PLUGIN_DESCRIPTION,
    )

    def __init__(self, *, service: Optional[ChatImportService] = None) -> None:
        self._service = service
        self._settings: dict = {}

    def start(self, runtime) -> None:
        configuration = getattr(runtime, "configuration", None)
        self._settings = dict(configuration) if isinstance(configuration, dict) else {}
        self._service = None

    def stop(self) -> None:
        self._service = None

    def _ensure_service(self) -> ChatImportService:
        if self._service is None:
            self._service = ChatImportService(settings=self._settings)
        return self._service

    def import_chat_export(
        self,
        path_or_uri: str,
        provider: str = "auto",
        dry_run: bool = True,
        consent: bool = False,
        exclude_conversation_ids: Optional[List[str]] = None,
    ) -> str:
        return self._render(
            self._ensure_service().import_export(
                path_or_uri,
                provider=provider,
                dry_run=dry_run,
                consent=consent,
                exclude_conversation_ids=exclude_conversation_ids,
            )
        )

    def search_chat_history(
        self,
        query: str,
        k: int = 5,
        time_start: str = "",
        time_end: str = "",
        sort_by_time: bool = False,
        source: str = "",
    ) -> str:
        return self._render(
            self._ensure_service().search(
                query,
                k=k,
                time_start=time_start,
                time_end=time_end,
                sort_by_time=sort_by_time,
                source=source,
            )
        )

    def fetch_chat_conversation(self, source: str, conversation_id: str) -> str:
        return self._render(
            self._ensure_service().fetch(source, conversation_id)
        )

    def import_status(self) -> str:
        return self._render(self._ensure_service().status())

    def forget_chat_import(
        self, source: str, channel_id: str = "", consent: bool = False
    ) -> str:
        return self._render(
            self._ensure_service().forget(
                source, channel_id=channel_id, consent=consent
            )
        )

    @staticmethod
    def _render(result: Any) -> str:
        return json.dumps(result, ensure_ascii=False, sort_keys=True, default=str)

    def tools(self):
        return (
            StructuredTool.from_function(
                func=self.import_chat_export,
                name="chat_import.import",
                description=TOOL_DESCRIPTIONS["chat_import.import"],
            ),
            StructuredTool.from_function(
                func=self.search_chat_history,
                name="chat_import.search",
                description=TOOL_DESCRIPTIONS["chat_import.search"],
            ),
            StructuredTool.from_function(
                func=self.fetch_chat_conversation,
                name="chat_import.fetch",
                description=TOOL_DESCRIPTIONS["chat_import.fetch"],
            ),
            StructuredTool.from_function(
                func=self.import_status,
                name="chat_import.status",
                description=TOOL_DESCRIPTIONS["chat_import.status"],
            ),
            StructuredTool.from_function(
                func=self.forget_chat_import,
                name="chat_import.forget",
                description=TOOL_DESCRIPTIONS["chat_import.forget"],
            ),
        )


def create_plugin() -> ZaraChatImportPlugin:
    return ZaraChatImportPlugin()
