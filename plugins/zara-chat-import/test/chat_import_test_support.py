"""Shared deterministic fakes and helpers for the zara-chat-import tests.

Everything here is standard-library only: no Zara, no langchain, no network.
"""

from __future__ import annotations

import json
import sys
import types
import zipfile
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "lib"


def ensure_lib_on_path() -> None:
    if str(LIB) not in sys.path:
        sys.path.insert(0, str(LIB))


def make_record(
    conversation_id="conv-1",
    source="fakechat",
    title="A conversation",
    created=None,
    updated=None,
    effective_time=None,
    gist="user: hello there",
    model_era=None,
    msg_counts=None,
    memory_scope="personal",
    is_do_not_remember=False,
    confidence=1.0,
    provenance=None,
):
    return SimpleNamespace(
        conversation_id=conversation_id,
        source=source,
        title=title,
        created=created,
        updated=updated,
        effective_time=effective_time,
        gist=gist,
        model_era=model_era,
        msg_counts=msg_counts or {"user": 1, "assistant": 1},
        memory_scope=memory_scope,
        is_do_not_remember=is_do_not_remember,
        confidence=confidence,
        provenance=provenance if provenance is not None else {"export_sha": "sha-x"},
    )


class FakeBridge:
    """Records every memory-surface call; never touches real memory."""

    def __init__(self):
        self.calls = []
        self.personal_calls = []
        self.social_calls = []
        self.delete_calls = []
        self.search_calls = []
        self.social_search_calls = []
        self.summaries = []
        self.personal_hits = []
        self.social_hits = []
        self.purge_result = {
            "source": "",
            "deleted": 0,
            "by_kind": {},
            "by_collection": {},
        }
        self.personal_error = None
        self.social_error = None

    def apply_personal(self, records, *, source, exclude_conversation_ids=None):
        self.calls.append("personal")
        if self.personal_error is not None:
            raise self.personal_error
        excluded = set(exclude_conversation_ids or [])
        kept = [
            record
            for record in records
            if getattr(record, "conversation_id", "") not in excluded
        ]
        self.personal_calls.append(
            {
                "records": list(records),
                "source": source,
                "exclude_conversation_ids": list(exclude_conversation_ids or []),
            }
        )
        stored = len(kept)
        return {
            "source": source,
            "stored": stored,
            "record_ids": [f"p-{index}" for index in range(stored)],
            "skipped_excluded": sorted(
                getattr(record, "conversation_id", "")
                for record in records
                if getattr(record, "conversation_id", "") in excluded
            ),
            "skipped_do_not_remember": [],
        }

    def apply_social(self, records, *, source, author_ids_by_conversation=None,
                     exclude_conversation_ids=None):
        self.calls.append("social")
        if self.social_error is not None:
            raise self.social_error
        self.social_calls.append(
            {
                "records": list(records),
                "source": source,
                "author_ids_by_conversation": dict(author_ids_by_conversation or {}),
                "exclude_conversation_ids": list(exclude_conversation_ids or []),
            }
        )
        stored = len(self.social_calls[-1]["records"])
        return {
            "source": source,
            "stored": stored,
            "record_ids": [f"s-{index}" for index in range(stored)],
            "skipped_excluded": [],
            "skipped_do_not_remember": [],
        }

    def delete_source(self, source, conversation_id=None):
        self.delete_calls.append({"source": source, "conversation_id": conversation_id})
        result = dict(self.purge_result)
        result["source"] = source
        return result

    def source_summaries(self):
        return list(self.summaries)

    def search(self, query, k, time_start=None, time_end=None,
               sort_by_time=False, source=None):
        self.search_calls.append(
            {
                "query": query,
                "k": k,
                "time_start": time_start,
                "time_end": time_end,
                "sort_by_time": sort_by_time,
                "source": source,
            }
        )
        return list(self.personal_hits)

    def search_social(self, query, k, source=None):
        self.social_search_calls.append({"query": query, "k": k, "source": source})
        return list(self.social_hits)


class FakeProvider:
    """A duck-typed ChatProvider over a tiny line-based 'archive' format."""

    provider_id = "fakechat"
    export_format_version = "1"

    def __init__(self, confidence=0.9):
        self._confidence = confidence
        self.parse_log = []

    def detect(self, path: str) -> float:
        if str(path).endswith(".fakechat"):
            return self._confidence
        return 0.0

    def parse(self, path: str):
        lines = Path(path).read_text(encoding="utf-8").splitlines()
        conversations = [json.loads(line) for line in lines if line.strip()]
        self.parse_log.append({"path": path, "total": len(conversations)})

        def iterator():
            for entry in conversations:
                consumed = self.parse_log[-1].setdefault("consumed", 0)
                self.parse_log[-1]["consumed"] = consumed + 1
                yield make_record(
                    conversation_id=entry["conversation_id"],
                    source=self.provider_id,
                    title=entry.get("title", ""),
                    gist=entry.get("gist", ""),
                    memory_scope=entry.get("memory_scope", "personal"),
                    is_do_not_remember=entry.get("is_do_not_remember", False),
                    model_era=entry.get("model_era"),
                    effective_time=entry.get("effective_time"),
                )

        return iterator()


class FakeRegistry:
    def __init__(self, providers):
        self._providers = list(providers)

    def providers(self):
        return list(self._providers)

    def by_id(self, provider_id):
        for provider in self._providers:
            if provider.provider_id == provider_id:
                return provider
        raise LookupError(f"no provider {provider_id!r}")

    def detect(self, path, provider="auto"):
        if provider != "auto":
            return self.by_id(provider), 1.0
        best = None
        best_confidence = 0.0
        for candidate in self._providers:
            confidence = candidate.detect(path)
            if confidence > best_confidence:
                best, best_confidence = candidate, confidence
        if best is None:
            raise LookupError("no provider recognizes the export")
        return best, best_confidence


_STUBBED_MODULES = (
    "langchain_core",
    "langchain_core.tools",
    "zara",
    "zara.plugins",
)


def install_stub_framework():
    """Install minimal langchain_core + zara.plugins stubs for plugin tests.

    Returns the list of module names that were newly inserted so tests can
    remove them again; modules that already existed (e.g. the real ones) are
    left untouched.
    """

    inserted = []
    if "langchain_core.tools" not in sys.modules:
        core = types.ModuleType("langchain_core")
        tools = types.ModuleType("langchain_core.tools")

        class StructuredTool:
            @classmethod
            def from_function(cls, **kwargs):
                return kwargs

        tools.StructuredTool = StructuredTool
        core.tools = tools
        sys.modules["langchain_core"] = core
        sys.modules["langchain_core.tools"] = tools
        inserted.extend(["langchain_core", "langchain_core.tools"])

    if "zara.plugins" not in sys.modules:
        zara = types.ModuleType("zara")
        plugins = types.ModuleType("zara.plugins")

        class PluginMetadata:
            def __init__(self, **kwargs):
                self.__dict__.update(kwargs)

        class ServicePlugin:
            pass

        plugins.PluginMetadata = PluginMetadata
        plugins.ServicePlugin = ServicePlugin
        zara.plugins = plugins
        sys.modules["zara"] = zara
        sys.modules["zara.plugins"] = plugins
        inserted.extend(["zara", "zara.plugins"])

    return inserted


def uninstall_stub_framework(inserted):
    for name in reversed(inserted):
        sys.modules.pop(name, None)


def pop_service_modules():
    for name in [
        "zara_chat_import_service.plugin",
        "zara_chat_import_service.service",
        "zara_chat_import_service.bridge",
        "zara_chat_import_service.providers",
        "zara_chat_import_service.core",
        "zara_chat_import_service",
    ]:
        sys.modules.pop(name, None)


def write_fake_archive(path: Path, conversations) -> Path:
    lines = [json.dumps(entry) for entry in conversations]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def build_chatgpt_style_zip(path: Path, conversations, extra=None) -> Path:
    entries = {"conversations.json": conversations}
    entries.update(extra or {})
    with zipfile.ZipFile(path, "w") as archive:
        for name, payload in entries.items():
            if isinstance(payload, bytes):
                data = payload
            else:
                data = json.dumps(payload).encode("utf-8")
            archive.writestr(name, data)
    return path
