"""Plugin-module contract: metadata, tool names, signatures (stubbed framework).

The stub framework is installed only when the real langchain_core/zara.plugins
modules are absent, is removed again at import completion, and the assertions
are written to hold under both the stub and the real frameworks so this file
runs with plain stdlib Python and inside a full Zara environment alike.
"""

from __future__ import annotations

import inspect
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test"))
from chat_import_test_support import (
    ensure_lib_on_path,
    install_stub_framework,
    pop_service_modules,
    uninstall_stub_framework,
)

ensure_lib_on_path()

_INSERTED = install_stub_framework()
pop_service_modules()
from zara_chat_import_service.plugin import (
    PLUGIN_DESCRIPTION,
    PLUGIN_NAME,
    PLUGIN_VERSION,
    TOOL_DESCRIPTIONS,
    TOOL_NAMES,
    ZaraChatImportPlugin,
    create_plugin,
)

pop_service_modules()
uninstall_stub_framework(_INSERTED)


def tool_field(tool, field):
    if isinstance(tool, dict):
        return tool[field]
    return getattr(tool, field)


class PluginMetadataContractTest(unittest.TestCase):
    def test_registry_entry_agrees_with_metadata_exactly(self):
        import json
        from pathlib import Path

        registry_path = Path(__file__).resolve().parents[3] / "plugins.json"
        if not registry_path.is_file():
            self.skipTest("plugins.json not found beside the plugin tree")
        entry = next(
            item
            for item in json.loads(registry_path.read_text(encoding="utf-8"))[
                "plugins"
            ]
            if item["name"] == PLUGIN_NAME
        )
        metadata = ZaraChatImportPlugin().metadata
        self.assertEqual(entry["name"], metadata.name)
        self.assertEqual(entry["version"], metadata.version)
        self.assertEqual(entry["api_version"], metadata.api_version)
        self.assertEqual(entry["plugin_type"], metadata.plugin_type)
        self.assertEqual(entry["description"], metadata.description)

    def test_metadata_matches_registry_publication_values(self):
        plugin = ZaraChatImportPlugin()
        metadata = plugin.metadata
        self.assertEqual(metadata.name, PLUGIN_NAME)
        self.assertEqual(PLUGIN_NAME, "zara-chat-import")
        self.assertEqual(metadata.version, PLUGIN_VERSION)
        self.assertEqual(PLUGIN_VERSION, "0.1.0")
        self.assertEqual(metadata.api_version, "1")
        self.assertEqual(metadata.plugin_type, "service")
        self.assertEqual(metadata.description, PLUGIN_DESCRIPTION)
        self.assertLessEqual(len(metadata.description), 256)

    def test_enabled_by_default_is_boolean_true(self):
        self.assertIs(ZaraChatImportPlugin.enabled_by_default, True)

    def test_create_plugin_returns_a_plugin_instance(self):
        plugin = create_plugin()
        self.assertIsInstance(plugin, ZaraChatImportPlugin)
        self.assertEqual(plugin.metadata.name, "zara-chat-import")


class ToolSurfaceContractTest(unittest.TestCase):
    def setUp(self):
        self.plugin = ZaraChatImportPlugin()

    def test_exactly_the_five_issue_tools_with_unique_names(self):
        tools = self.plugin.tools()
        self.assertEqual(len(tools), 5)
        names = [tool_field(tool, "name") for tool in tools]
        self.assertEqual(sorted(names), sorted(TOOL_NAMES))
        self.assertEqual(len(set(names)), 5)
        for name in TOOL_NAMES:
            self.assertTrue(name.startswith("chat_import."))

    def test_tool_descriptions_exist_and_are_nonempty(self):
        for name in TOOL_NAMES:
            description = TOOL_DESCRIPTIONS[name]
            self.assertTrue(description.strip())
        for tool in self.plugin.tools():
            description = tool_field(tool, "description")
            self.assertTrue(description.strip())

    def test_import_tool_signature_pins_the_consent_gate(self):
        parameters = inspect.signature(
            ZaraChatImportPlugin.import_chat_export
        ).parameters
        self.assertEqual(
            list(parameters),
            [
                "self",
                "path_or_uri",
                "provider",
                "dry_run",
                "consent",
                "exclude_conversation_ids",
            ],
        )
        self.assertIs(parameters["provider"].default, "auto")
        self.assertIs(parameters["dry_run"].default, True)
        self.assertIs(parameters["consent"].default, False)
        self.assertIs(parameters["exclude_conversation_ids"].default, None)

    def test_search_tool_signature_pins_bounds_and_filters(self):
        parameters = inspect.signature(
            ZaraChatImportPlugin.search_chat_history
        ).parameters
        self.assertEqual(
            list(parameters),
            ["self", "query", "k", "time_start", "time_end", "sort_by_time", "source"],
        )
        self.assertEqual(parameters["k"].default, 5)
        self.assertEqual(parameters["time_start"].default, "")
        self.assertEqual(parameters["time_end"].default, "")
        self.assertIs(parameters["sort_by_time"].default, False)
        self.assertEqual(parameters["source"].default, "")

    def test_fetch_tool_signature_is_cite_then_fetch(self):
        parameters = inspect.signature(
            ZaraChatImportPlugin.fetch_chat_conversation
        ).parameters
        self.assertEqual(list(parameters), ["self", "source", "conversation_id"])

    def test_status_tool_takes_no_arguments(self):
        parameters = inspect.signature(
            ZaraChatImportPlugin.import_status
        ).parameters
        self.assertEqual(list(parameters), ["self"])

    def test_forget_tool_signature_pins_source_and_channel(self):
        parameters = inspect.signature(
            ZaraChatImportPlugin.forget_chat_import
        ).parameters
        self.assertEqual(list(parameters), ["self", "source", "channel_id", "consent"])
        self.assertEqual(parameters["channel_id"].default, "")
        self.assertIs(parameters["consent"].default, False)

    def test_tool_callables_return_json_strings(self):
        self.plugin._service = _ScriptedService({"status": "ok", "value": 1})
        rendered = self.plugin.import_chat_export("/tmp/x")
        self.assertIsInstance(rendered, str)
        self.assertEqual(json.loads(rendered)["value"], 1)


class _ScriptedService:
    def __init__(self, payload):
        self._payload = payload

    def import_export(self, *args, **kwargs):
        return dict(self._payload)


class _FakeRuntime:
    def __init__(self, configuration):
        self.configuration = configuration


class PluginLifecycleTest(unittest.TestCase):
    def test_start_reads_the_plugin_config_section_and_resets_the_service(self):
        plugin = ZaraChatImportPlugin()
        plugin._service = _ScriptedService({})
        plugin.start(_FakeRuntime({"enabled": True, "default_provider": "claude"}))
        self.assertIsNone(plugin._service)
        self.assertEqual(plugin._settings, {"enabled": True, "default_provider": "claude"})

    def test_stop_resets_the_service(self):
        plugin = ZaraChatImportPlugin()
        plugin._service = _ScriptedService({})
        plugin.stop()
        self.assertIsNone(plugin._service)

    def test_non_dict_configuration_is_ignored(self):
        plugin = ZaraChatImportPlugin()
        plugin.start(_FakeRuntime(None))
        self.assertEqual(plugin._settings, {})
        plugin.start(_FakeRuntime("garbage"))
        self.assertEqual(plugin._settings, {})

    def test_missing_configuration_attribute_is_tolerated(self):
        plugin = ZaraChatImportPlugin()
        plugin.start(object())
        self.assertEqual(plugin._settings, {})


if __name__ == "__main__":
    unittest.main()
