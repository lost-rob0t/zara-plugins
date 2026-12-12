"""Optional integration: zara-chat-import against a real Zara checkout.

Discovers a local Zarathushtra checkout through the ZARA_REPO environment
variable or conventional repository locations; never hardcodes a username.
Skips cleanly when Zara is not available so the rest of the suite runs
anywhere. When Zara carries the chat_import surface (epic branch or later),
the real provider parse + real MemoryManager round trip runs through the
plugin's own service module.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).parents[1]

sys.path.insert(0, str(REPO / "test"))
from chat_import_test_support import (
    build_chatgpt_style_zip,
    ensure_lib_on_path,
    pop_service_modules,
)


def _zara_repo_candidates() -> list:
    env = os.environ.get("ZARA_REPO")
    home = Path.home()
    return [
        *([Path(env).expanduser()] if env else []),
        home / "Documents" / "Projects" / "Zarathushtra",
        home / "Documents" / "Projects" / "zara",
    ]


ZARA_ROOT = None
for _candidate in _zara_repo_candidates():
    if (_candidate / "zara" / "plugins" / "api.py").is_file():
        ZARA_ROOT = _candidate
        break


def _zara_has_chat_import() -> bool:
    return ZARA_ROOT is not None and (ZARA_ROOT / "zara" / "chat_import").is_dir()


@unittest.skipIf(ZARA_ROOT is None, "Zara source not available locally")
class RealZaraCompatibilityTest(unittest.TestCase):
    """Load the real entrypoint with the real zara.plugins API."""

    @classmethod
    def setUpClass(cls) -> None:
        root = str(ZARA_ROOT)
        if root not in sys.path:
            sys.path.insert(0, root)
        try:
            import zara.plugins.api  # noqa: F401
        except ImportError as error:
            raise unittest.SkipTest(
                f"Zara dependencies unavailable ({error}); skipping integration"
            ) from error
        pop_service_modules()
        ensure_lib_on_path()

    def test_service_plugin_contract(self) -> None:
        from zara.plugins import PluginMetadata, ServicePlugin
        from zara.plugins.api import PLUGIN_API_VERSION
        from zara.plugins.loader import load_plugin_module

        module = load_plugin_module(
            REPO / "zara-plugin" / "zara_chat_import_entrypoint.py"
        )
        plugin = module.create_plugin()
        self.assertIsInstance(plugin.metadata, PluginMetadata)
        self.assertIsInstance(plugin, ServicePlugin)
        self.assertEqual(plugin.metadata.name, "zara-chat-import")
        self.assertEqual(plugin.metadata.api_version, PLUGIN_API_VERSION)
        self.assertEqual(plugin.metadata.version, "0.1.0")

    def test_tools_are_langchain_base_tools_with_deterministic_schemas(self) -> None:
        from langchain_core.tools import BaseTool

        from zara_chat_import_service.plugin import TOOL_NAMES, ZaraChatImportPlugin

        plugin = ZaraChatImportPlugin()
        tools = plugin.tools()
        self.assertEqual(
            sorted(tool.name for tool in tools), sorted(TOOL_NAMES)
        )
        for tool in tools:
            self.assertIsInstance(tool, BaseTool)

        schemas = {tool.name: tool.args for tool in tools}
        import_schema = schemas["chat_import.import"]
        self.assertEqual(
            sorted(import_schema),
            [
                "consent",
                "dry_run",
                "exclude_conversation_ids",
                "path_or_uri",
                "provider",
            ],
        )
        self.assertEqual(import_schema["consent"]["type"], "boolean")
        self.assertEqual(import_schema["dry_run"]["type"], "boolean")
        self.assertEqual(import_schema["dry_run"]["default"], True)
        self.assertEqual(import_schema["path_or_uri"]["type"], "string")
        self.assertEqual(import_schema["provider"]["type"], "string")
        self.assertEqual(import_schema["provider"]["default"], "auto")

        def assert_string_array(schema):
            declared = set()
            if "type" in schema:
                declared.add(schema["type"])
            for branch in schema.get("anyOf", []):
                declared.add(branch.get("type"))
            self.assertIn("array", declared)
            items = schema.get("items") or {}
            if not items:
                for branch in schema.get("anyOf", []):
                    if branch.get("type") == "array":
                        items = branch.get("items") or {}
            self.assertEqual(items.get("type"), "string")

        assert_string_array(import_schema["exclude_conversation_ids"])

        forget_schema = schemas["chat_import.forget"]
        self.assertEqual(
            sorted(forget_schema), ["channel_id", "consent", "source"]
        )
        self.assertEqual(forget_schema["channel_id"]["default"], "")
        self.assertEqual(forget_schema["consent"]["default"], False)

        search_schema = schemas["chat_import.search"]
        self.assertEqual(
            sorted(search_schema),
            ["k", "query", "sort_by_time", "source", "time_end", "time_start"],
        )
        self.assertEqual(search_schema["k"]["type"], "integer")
        self.assertEqual(search_schema["k"]["default"], 5)


@unittest.skipUnless(
    _zara_has_chat_import(), "Zara chat_import surface not available locally"
)
class RealImportRoundTripTest(unittest.TestCase):
    """Real provider parse + real MemoryManager through the plugin service."""

    @classmethod
    def setUpClass(cls) -> None:
        root = str(ZARA_ROOT)
        if root not in sys.path:
            sys.path.insert(0, root)
        try:
            import zara.memory  # noqa: F401
            import zara.chat_import.providers  # noqa: F401
        except ImportError as error:
            raise unittest.SkipTest(
                f"Zara memory/chat_import unavailable ({error}); skipping"
            ) from error
        pop_service_modules()
        ensure_lib_on_path()

    def _conversation(self, conversation_id, title, epoch):
        return {
            "title": title,
            "create_time": epoch,
            "update_time": epoch + 60.0,
            "conversation_id": conversation_id,
            "is_read_only": False,
            "mapping": {
                "root": {
                    "id": "root",
                    "message": None,
                    "parent": None,
                    "children": ["u1"],
                },
                "u1": {
                    "id": "u1",
                    "message": {
                        "id": "u1",
                        "author": {"role": "user", "name": None},
                        "create_time": epoch,
                        "content": {
                            "content_type": "text",
                            "parts": [f"Synthetic question for {title}."],
                        },
                        "metadata": {},
                    },
                    "parent": "root",
                    "children": ["a1"],
                },
                "a1": {
                    "id": "a1",
                    "message": {
                        "id": "a1",
                        "author": {"role": "assistant", "name": None},
                        "create_time": epoch + 1,
                        "content": {
                            "content_type": "text",
                            "parts": [f"Synthetic answer about {title}."],
                        },
                        "metadata": {"model_slug": "synthetic-model"},
                    },
                    "parent": "u1",
                    "children": [],
                },
            },
        }

    def test_full_import_search_fetch_status_forget_cycle(self) -> None:
        import zara.memory as memory_module
        from zara.memory import MemoryManager

        from zara_chat_import_service.bridge import MemoryBridge
        from zara_chat_import_service.service import ChatImportService

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive_path = build_chatgpt_style_zip(
                tmp_path / "export.zip",
                [
                    self._conversation(
                        "00000000-0000-4000-8000-000000000001",
                        "Wake word tuning",
                        1735689600.0,
                    ),
                    self._conversation(
                        "00000000-0000-4000-8000-000000000002",
                        "Embedding cache layout",
                        1767225600.0,
                    ),
                ],
                extra={"user.json": {"email": "person@example.com"}},
            )
            previous_chromadb_available = memory_module._CHROMADB_AVAILABLE
            memory_module._CHROMADB_AVAILABLE = False
            try:
                manager = MemoryManager(
                    embedding_function=lambda texts: [[1.0] for _ in texts]
                )
            finally:
                memory_module._CHROMADB_AVAILABLE = previous_chromadb_available
            bridge = MemoryBridge(manager)
            state_dir = tmp_path / "state"
            service = ChatImportService(
                state_dir=state_dir, bridge=bridge, settings={}
            )

            consent = service.import_export(str(archive_path), dry_run=False, consent=True)
            self.assertEqual(consent["status"], "imported", consent)
            self.assertEqual(consent["source"], "chatgpt")
            self.assertEqual(consent["personal"]["stored"], 2)

            preview = service.import_export(str(archive_path))
            self.assertEqual(preview["status"], "preview")
            self.assertEqual(preview["account_email_masked"], "p***@e***")

            found = service.search("wake word tuning")
            self.assertEqual(found["status"], "ok", found)
            self.assertTrue(found["personal"], "imported gist must be retrievable")
            hit = found["personal"][0]
            self.assertEqual(hit["citation"]["source"], "chatgpt")
            self.assertEqual(
                hit["citation"]["conversation_id"],
                "00000000-0000-4000-8000-000000000001",
            )

            fetched = service.fetch("chatgpt", "00000000-0000-4000-8000-000000000001")
            self.assertEqual(fetched["status"], "ok", fetched)
            self.assertIn("Wake word tuning", fetched["title"])
            self.assertEqual(fetched["export_sha"], consent["export_sha"])

            status = service.status()
            self.assertEqual(status["sources"][0]["source"], "chatgpt")
            self.assertEqual(status["sources"][0]["records"], 2)

            purged = service.forget("chatgpt", consent=True)
            self.assertEqual(purged["status"], "purged")
            self.assertGreaterEqual(purged["deleted"], 2)
            self.assertEqual(service.manifest().load()["imports"], [])
            self.assertEqual(service.search("wake word tuning")["personal"], [])


if __name__ == "__main__":
    unittest.main()
