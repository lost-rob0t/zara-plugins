"""Real MemoryBridge behavior: over-fetch-then-trim source filtering.

The bridge imports zara.memory helpers lazily; a minimal stub module keeps
this file standard-library only while testing the REAL bridge code.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test"))
from chat_import_test_support import ensure_lib_on_path, pop_service_modules

ensure_lib_on_path()

pop_service_modules()
from zara_chat_import_service.bridge import (
    SOURCE_FILTER_OVERFETCH_FACTOR,
    MemoryBridge,
)

_MEMORY_STUB = None


def _install_memory_stub():
    global _MEMORY_STUB
    if "zara.memory" in sys.modules:
        return
    stub = types.ModuleType("zara.memory")
    stub.memory_entry_date_suffix = lambda entry: ""
    stub.social_entry_attribution = lambda entry: ""
    sys.modules["zara.memory"] = stub
    _MEMORY_STUB = stub


class ScriptedManager:
    def __init__(self, entries):
        self._entries = entries
        self.retrieve_calls = []
        self.social_calls = []

    def retrieve(self, query, k=None, time_start=None, time_end=None,
                 sort_by_time=False, **_kwargs):
        self.retrieve_calls.append(k)
        return [dict(entry) for entry in self._entries[:k]]

    def retrieve_social(self, query, k=None):
        self.social_calls.append(k)
        return [dict(entry) for entry in self._entries[:k]]


def _entry(index, source):
    return {
        "text": f"hit {index}",
        "source": source,
        "conversation_id": f"c{index}",
        "export_sha": "sha",
        "kind": "imported-chat-gist",
        "origin": "imported",
        "title": "",
    }


class SourceFilterOverFetchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _install_memory_stub()

    @classmethod
    def tearDownClass(cls):
        if _MEMORY_STUB is not None:
            sys.modules.pop("zara.memory", None)
            pop_service_modules()

    def test_factor_constant_is_bounded_and_documented(self):
        self.assertGreaterEqual(SOURCE_FILTER_OVERFETCH_FACTOR, 2)
        self.assertLessEqual(SOURCE_FILTER_OVERFETCH_FACTOR, 10)

    def test_source_filter_trims_to_k_from_the_overfetched_window(self):
        entries = [_entry(index, "a") for index in range(6)] + [
            _entry(10 + index, "b") for index in range(5)
        ]
        manager = ScriptedManager(entries)
        bridge = MemoryBridge(manager)

        hits = bridge.search("query", k=3, source="b")

        self.assertEqual(len(hits), 3)
        self.assertTrue(
            all(hit["citation"]["source"] == "b" for hit in hits)
        )
        requested = manager.retrieve_calls[-1]
        self.assertEqual(requested, 3 * SOURCE_FILTER_OVERFETCH_FACTOR)

    def test_no_source_filter_requests_exactly_k(self):
        manager = ScriptedManager([_entry(index, "a") for index in range(3)])
        bridge = MemoryBridge(manager)

        hits = bridge.search("query", k=3)

        self.assertEqual(manager.retrieve_calls[-1], 3)
        self.assertEqual(len(hits), 3)

    def test_social_source_filter_overfetches_and_trims(self):
        entries = [_entry(index, "a") for index in range(6)] + [
            _entry(10 + index, "b") for index in range(5)
        ]
        manager = ScriptedManager(entries)
        bridge = MemoryBridge(manager)

        hits = bridge.search_social("query", k=2, source="b")

        self.assertEqual(len(hits), 2)
        self.assertTrue(
            all(hit["citation"]["source"] == "b" for hit in hits)
        )
        self.assertEqual(
            manager.social_calls[-1], 2 * SOURCE_FILTER_OVERFETCH_FACTOR
        )


if __name__ == "__main__":
    unittest.main()
