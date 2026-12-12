"""ChatImportService orchestration: consent gate, routing, fetch, forget."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test"))
from chat_import_test_support import (
    FakeBridge,
    FakeProvider,
    FakeRegistry,
    ensure_lib_on_path,
    make_record,
    write_fake_archive,
)

ensure_lib_on_path()

from zara_chat_import_service.service import (
    ChatImportService,
    social_author_mapping,
)


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_dir = Path(self.tmp.name) / "state"
        self.bridge = FakeBridge()
        self.provider = FakeProvider()
        self.registry = FakeRegistry([self.provider])
        self.service = ChatImportService(
            state_dir=self.state_dir,
            bridge=self.bridge,
            registry=self.registry,
            settings={},
        )

    def archive(self, conversations):
        return write_fake_archive(
            Path(self.tmp.name) / "export.fakechat", conversations
        )

    def social_settings(self):
        return {
            "social_author_ids_by_conversation": {"guild-chan": ["111"]},
            "default_social_author_ids": ["222"],
        }


class ConsentGateTest(Harness):
    def test_dry_run_is_the_default_and_stores_nothing(self):
        path = self.archive(
            [
                {"conversation_id": "c1", "title": "One", "gist": "user: hi"},
                {"conversation_id": "c2", "title": "Two", "gist": "user: ho"},
            ]
        )
        result = self.service.import_export(str(path))

        self.assertEqual(result["status"], "preview")
        self.assertEqual(result["provider"], "fakechat")
        self.assertEqual(result["conversation_count"], 2)
        self.assertEqual(self.bridge.personal_calls, [])
        self.assertEqual(self.bridge.social_calls, [])
        self.assertFalse((self.state_dir / "manifest.json").exists())

    def test_real_run_without_consent_returns_preview_and_stores_nothing(self):
        path = self.archive([{"conversation_id": "c1", "title": "One"}])
        result = self.service.import_export(str(path), dry_run=False, consent=False)
        self.assertEqual(result["status"], "preview")
        self.assertEqual(self.bridge.personal_calls, [])
        self.assertFalse((self.state_dir / "manifest.json").exists())

    def test_consent_without_dry_run_false_still_previews(self):
        path = self.archive([{"conversation_id": "c1", "title": "One"}])
        result = self.service.import_export(str(path), dry_run=True, consent=True)
        self.assertEqual(result["status"], "preview")
        self.assertEqual(self.bridge.personal_calls, [])

    def test_consent_gate_reports_do_not_remember_and_exclusions_in_preview(self):
        path = self.archive(
            [
                {"conversation_id": "c1", "title": "Keep"},
                {
                    "conversation_id": "c2",
                    "title": "Flagged",
                    "is_do_not_remember": True,
                },
                {"conversation_id": "c3", "title": "Excluded"},
            ]
        )
        result = self.service.import_export(
            str(path), exclude_conversation_ids=["c3"]
        )
        self.assertEqual(result["status"], "preview")
        self.assertEqual(result["do_not_remember"], ["c2"])
        self.assertEqual(result["excluded_conversation_ids"], ["c3"])
        rows = {row["conversation_id"]: row for row in result["conversations"]}
        self.assertTrue(rows["c2"]["is_do_not_remember"])
        self.assertTrue(rows["c3"]["excluded"])

    def test_unrecognized_export_is_a_structured_error(self):
        result = self.service.import_export("/nowhere/export.unknown")
        self.assertEqual(result["status"], "error")
        self.assertIn("no provider", result["error"])


class RealIngestTest(Harness):
    def test_real_run_routes_personal_records_and_updates_manifest(self):
        path = self.archive(
            [
                {"conversation_id": "c1", "title": "One", "gist": "user: hi"},
                {"conversation_id": "c2", "title": "Two", "gist": "user: ho"},
            ]
        )
        result = self.service.import_export(
            str(path), dry_run=False, consent=True, exclude_conversation_ids=["c2"]
        )

        self.assertEqual(result["status"], "imported")
        self.assertEqual(result["source"], "fakechat")
        self.assertEqual(len(self.bridge.personal_calls), 1)
        call = self.bridge.personal_calls[0]
        self.assertEqual(call["source"], "fakechat")
        self.assertEqual(call["exclude_conversation_ids"], ["c2"])
        self.assertEqual(
            [record.conversation_id for record in call["records"]], ["c1", "c2"]
        )
        self.assertEqual(result["personal"]["stored"], 1)
        self.assertEqual(result["personal"]["skipped_excluded"], ["c2"])
        self.assertEqual(result["social"], None)
        manifest = (self.state_dir / "manifest.json").read_text(encoding="utf-8")
        self.assertIn("fakechat", manifest)
        self.assertEqual(result["forget_hint"], "forget_chat_import(source='fakechat')")

    def test_real_run_routes_social_records_with_identity_mapping(self):
        self.service.settings = self.social_settings()
        path = self.archive(
            [
                {
                    "conversation_id": "guild-chan",
                    "title": "Channel",
                    "memory_scope": "social",
                },
                {"conversation_id": "dm", "title": "DM", "memory_scope": "social"},
            ]
        )
        result = self.service.import_export(str(path), dry_run=False, consent=True)

        self.assertEqual(result["status"], "imported")
        self.assertEqual(len(self.bridge.social_calls), 1)
        mapping = self.bridge.social_calls[0]["author_ids_by_conversation"]
        self.assertEqual(mapping, {"guild-chan": ["111"], "dm": ["222"]})

    def test_social_conversation_without_identity_is_a_structured_error(self):
        path = self.archive(
            [{"conversation_id": "orphan", "title": "Orphan", "memory_scope": "social"}]
        )
        result = self.service.import_export(str(path), dry_run=False, consent=True)
        self.assertEqual(result["status"], "error")
        self.assertIn("orphan", result["error"])
        self.assertEqual(self.bridge.social_calls, [])
        self.assertFalse((self.state_dir / "manifest.json").exists())

    def test_bare_string_exclusion_is_refused_before_any_store(self):
        path = self.archive([{"conversation_id": "c1", "title": "One"}])
        result = self.service.import_export(
            str(path), dry_run=False, consent=True, exclude_conversation_ids="c1"
        )
        self.assertEqual(result["status"], "error")
        self.assertIn("iterable", result["error"])
        self.assertEqual(self.bridge.personal_calls, [])

    def test_mixed_scope_run_routes_both_surfaces(self):
        self.service.settings = self.social_settings()
        path = self.archive(
            [
                {"conversation_id": "c1", "title": "Personal"},
                {
                    "conversation_id": "guild-chan",
                    "title": "Channel",
                    "memory_scope": "social",
                },
            ]
        )
        result = self.service.import_export(str(path), dry_run=False, consent=True)
        self.assertEqual(len(self.bridge.personal_calls), 1)
        self.assertEqual(len(self.bridge.social_calls), 1)
        self.assertEqual(result["personal"]["stored"], 1)
        self.assertEqual(result["social"]["stored"], 1)

    def test_reimport_same_archive_registers_latest_export_sha(self):
        path = self.archive([{"conversation_id": "c1", "title": "One"}])
        self.service.import_export(str(path), dry_run=False, consent=True)
        second = self.service.import_export(str(path), dry_run=False, consent=True)
        self.assertEqual(second["status"], "imported")
        archives = self.service.manifest().load()["archives"]
        self.assertEqual(len(archives["fakechat"]["imports"]), 2)


class SearchTest(Harness):
    def test_search_clamps_k_and_returns_cited_hits(self):
        self.bridge.personal_hits = [
            {
                "text": "Wake word tuning notes (2024-11-15)",
                "citation": {
                    "source": "fakechat",
                    "conversation_id": "c1",
                    "export_sha": "sha",
                    "kind": "imported-chat-gist",
                    "origin": "imported",
                    "title": "Tuning",
                },
            }
        ]
        result = self.service.search("wake word", k=999)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["k"], 20)
        hit = result["personal"][0]
        self.assertEqual(hit["text"], "Wake word tuning notes (2024-11-15)")
        self.assertEqual(hit["citation"]["conversation_id"], "c1")
        self.assertIn("fetch_chat_conversation", result["hint"])

    def test_search_passes_time_bounds_and_source_filter(self):
        self.service.search(
            "q",
            time_start="2024-01-01T00:00:00+00:00",
            time_end="2024-12-31T23:59:59+00:00",
            sort_by_time=True,
            source="fakechat",
        )
        call = self.bridge.search_calls[0]
        self.assertEqual(call["time_start"], "2024-01-01T00:00:00+00:00")
        self.assertEqual(call["time_end"], "2024-12-31T23:59:59+00:00")
        self.assertTrue(call["sort_by_time"])
        self.assertEqual(call["source"], "fakechat")

    def test_search_renders_social_hits_with_attribution(self):
        self.bridge.social_hits = [
            {
                "text": "You: hello (2024-11-15) (speakers: You, alice)",
                "citation": {
                    "source": "fakechat",
                    "conversation_id": "guild-chan",
                    "channel_id": "guild-chan",
                    "author": "111",
                    "own": True,
                    "export_sha": "sha",
                },
            }
        ]
        result = self.service.search("hello")
        self.assertEqual(result["social"][0]["text"], "You: hello (2024-11-15) (speakers: You, alice)")
        self.assertEqual(result["social"][0]["citation"]["conversation_id"], "guild-chan")

    def test_search_without_query_is_an_error(self):
        result = self.service.search("   ")
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.bridge.search_calls, [])


class FetchTest(Harness):
    def test_fetch_without_registered_archive_fails_closed(self):
        result = self.service.fetch("fakechat", "c1")
        self.assertEqual(result["status"], "error")
        self.assertIn("no archive registered", result["error"])

    def test_fetch_renders_record_from_archive_and_stops_parsing_at_match(self):
        path = self.archive(
            [
                {"conversation_id": "c0", "title": "Zero"},
                {"conversation_id": "c1", "title": "Target", "gist": "user: target gist"},
                {"conversation_id": "c2", "title": "Two"},
                {"conversation_id": "c3", "title": "Three"},
            ]
        )
        imported = self.service.import_export(str(path), dry_run=False, consent=True)
        self.assertEqual(imported["status"], "imported")

        result = self.service.fetch("fakechat", "c1")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["text"], "user: target gist")
        self.assertEqual(result["title"], "Target")
        self.assertEqual(result["conversation_id"], "c1")
        self.assertEqual(result["export_sha"], imported["export_sha"])
        self.assertEqual(result["archive_path"], str(path))
        consumed = self.provider.parse_log[-1]["consumed"]
        self.assertEqual(consumed, 2, "fetch must stop parsing at the match")

    def test_fetch_unknown_conversation_lists_available_count(self):
        path = self.archive([{"conversation_id": "c1", "title": "One"}])
        self.service.import_export(str(path), dry_run=False, consent=True)
        result = self.service.fetch("fakechat", "missing")
        self.assertEqual(result["status"], "error")
        self.assertIn("missing", result["error"])
        self.assertIn("1 conversation", result["error"])


class StatusTest(Harness):
    def test_status_reports_store_summaries_and_plugin_manifest(self):
        self.bridge.summaries = [
            {
                "source": "fakechat",
                "records": 2,
                "kinds": {"imported-chat-gist": 2},
                "conversations": 2,
                "earliest": "2024-11-15T00:00:00+00:00",
                "latest": "2024-11-15T01:00:00+00:00",
                "undated": 0,
                "export_shas": ["sha"],
            }
        ]
        path = self.archive([{"conversation_id": "c1", "title": "One"}])
        self.service.import_export(str(path), dry_run=False, consent=True)

        result = self.service.status()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["sources"][0]["source"], "fakechat")
        self.assertEqual(result["imports"][0]["source"], "fakechat")
        self.assertEqual(result["archives"]["fakechat"]["path"], str(path))


class ForgetTest(Harness):
    def test_forget_without_consent_previews_and_purges_nothing(self):
        path = self.archive([{"conversation_id": "c1", "title": "One"}])
        self.service.import_export(str(path), dry_run=False, consent=True)
        self.bridge.summaries = [
            {"source": "fakechat", "records": 1, "conversations": 1}
        ]

        result = self.service.forget("fakechat")
        self.assertEqual(result["status"], "preview")
        self.assertEqual(result["would_purge"]["source"], "fakechat")
        self.assertEqual(self.bridge.delete_calls, [])
        self.assertIsNotNone(self.service.manifest().archive_for("fakechat"))

    def test_forget_with_consent_purges_and_updates_manifest(self):
        path = self.archive([{"conversation_id": "c1", "title": "One"}])
        self.service.import_export(str(path), dry_run=False, consent=True)
        self.bridge.purge_result = {
            "source": "fakechat",
            "deleted": 1,
            "by_kind": {"imported-chat-gist": 1},
            "by_collection": {"zara_ai_history": 1},
        }

        result = self.service.forget("fakechat", consent=True)
        self.assertEqual(result["status"], "purged")
        self.assertEqual(result["deleted"], 1)
        self.assertEqual(result["by_kind"], {"imported-chat-gist": 1})
        self.assertEqual(result["by_collection"], {"zara_ai_history": 1})
        self.assertEqual(self.bridge.delete_calls[0]["conversation_id"], None)
        self.assertIsNone(self.service.manifest().archive_for("fakechat"))
        self.assertEqual(self.service.manifest().load()["imports"], [])

    def test_forget_single_channel_passes_conversation_id_and_records_partial(self):
        path = self.archive([{"conversation_id": "c1", "title": "One"}])
        self.service.import_export(str(path), dry_run=False, consent=True)
        self.bridge.purge_result = {
            "source": "fakechat",
            "deleted": 1,
            "by_kind": {},
            "by_collection": {},
        }

        result = self.service.forget("fakechat", channel_id="c1", consent=True)
        self.assertEqual(result["status"], "purged")
        self.assertEqual(self.bridge.delete_calls[0]["conversation_id"], "c1")
        partials = self.service.manifest().load()["partial_purges"]
        self.assertEqual(partials[0]["channel_id"], "c1")
        self.assertEqual(partials[0]["deleted"], 1)
        self.assertIsNotNone(self.service.manifest().archive_for("fakechat"))

    def test_forget_unknown_source_purges_zero_without_error(self):
        result = self.service.forget("ghost", consent=True)
        self.assertEqual(result["status"], "purged")
        self.assertEqual(result["deleted"], 0)


class MixedExportFailureTest(Harness):
    def _refusal(self):
        return ValueError(
            "refusing to store social conversation 'guild-chan': author "
            "'333' is not opted in"
        )

    def test_social_refusal_stores_no_personal_records_and_is_structured(self):
        self.service.settings = self.social_settings()
        path = self.archive(
            [
                {"conversation_id": "c1", "title": "Personal"},
                {
                    "conversation_id": "guild-chan",
                    "title": "Channel",
                    "memory_scope": "social",
                },
            ]
        )
        self.service.bridge.social_error = self._refusal()

        result = self.service.import_export(str(path), dry_run=False, consent=True)

        self.assertEqual(result["status"], "error")
        self.assertIn("not opted in", result["error"])
        self.assertEqual(result["partial_state"]["social"], None)
        self.assertEqual(result["partial_state"]["personal"], None)
        self.assertEqual(self.service.bridge.calls, ["social"])
        self.assertEqual(self.service.bridge.personal_calls, [])
        self.assertFalse((self.state_dir / "manifest.json").exists())

    def test_personal_failure_after_social_stores_reports_partial_state(self):
        self.service.settings = self.social_settings()
        path = self.archive(
            [
                {"conversation_id": "c1", "title": "Personal"},
                {
                    "conversation_id": "guild-chan",
                    "title": "Channel",
                    "memory_scope": "social",
                },
            ]
        )
        self.service.bridge.personal_error = RuntimeError(
            "Imported memory could not be stored: disk full"
        )

        result = self.service.import_export(str(path), dry_run=False, consent=True)

        self.assertEqual(result["status"], "error")
        self.assertIn("disk full", result["error"])
        self.assertEqual(self.service.bridge.calls, ["social", "personal"])
        self.assertEqual(result["partial_state"]["social"]["stored"], 1)
        self.assertEqual(result["partial_state"]["personal"], None)
        self.assertIn(
            "forget_chat_import(source='fakechat')", result["recovery_hint"]
        )
        self.assertFalse((self.state_dir / "manifest.json").exists())

    def test_success_path_applies_social_before_personal(self):
        self.service.settings = self.social_settings()
        path = self.archive(
            [
                {"conversation_id": "c1", "title": "Personal"},
                {
                    "conversation_id": "guild-chan",
                    "title": "Channel",
                    "memory_scope": "social",
                },
            ]
        )
        result = self.service.import_export(str(path), dry_run=False, consent=True)
        self.assertEqual(result["status"], "imported")
        self.assertEqual(self.service.bridge.calls, ["social", "personal"])


class DefaultStateDirTest(unittest.TestCase):
    def _state_dir_for(self, environ, monkeypatch_home=None):
        from unittest import mock

        import zara_chat_import_service.service as service_module

        with mock.patch.dict("os.environ", environ, clear=False):
            if monkeypatch_home is not None:
                with mock.patch.object(
                    service_module.Path, "home", return_value=Path(monkeypatch_home)
                ):
                    return service_module._default_state_dir()
            return service_module._default_state_dir()

    def test_xdg_config_home_wins(self):
        state = self._state_dir_for({"XDG_CONFIG_HOME": "/xdg/config"})
        self.assertEqual(
            state, Path("/xdg/config") / "zarathushtra" / "plugins" / "chat-import"
        )

    def test_home_fallback_when_xdg_unset_or_empty(self):
        state = self._state_dir_for({"XDG_CONFIG_HOME": ""}, "/fake/home")
        self.assertEqual(
            state,
            Path("/fake/home/.config") / "zarathushtra" / "plugins" / "chat-import",
        )


class SocialAuthorMappingTest(unittest.TestCase):
    def test_specific_mapping_wins_over_default(self):
        records = [
            make_record(conversation_id="a", memory_scope="social"),
            make_record(conversation_id="b", memory_scope="social"),
        ]
        mapping = social_author_mapping(
            {
                "social_author_ids_by_conversation": {"a": ["111"]},
                "default_social_author_ids": ["222"],
            },
            records,
        )
        self.assertEqual(mapping, {"a": ["111"], "b": ["222"]})

    def test_conversation_without_any_identity_is_omitted(self):
        records = [make_record(conversation_id="a", memory_scope="social")]
        mapping = social_author_mapping({}, records)
        self.assertEqual(mapping, {})

    def test_malformed_config_entries_are_dropped(self):
        records = [make_record(conversation_id="a", memory_scope="social")]
        mapping = social_author_mapping(
            {
                "social_author_ids_by_conversation": {"a": "not-a-list"},
                "default_social_author_ids": "",
            },
            records,
        )
        self.assertEqual(mapping, {})


if __name__ == "__main__":
    unittest.main()
