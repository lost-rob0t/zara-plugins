"""Core import-manifest, masking, preview, and routing logic (stdlib only)."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test"))
from chat_import_test_support import ensure_lib_on_path, make_record

ensure_lib_on_path()

from zara_chat_import_service.core import (
    ImportManifest,
    build_preview,
    mask_email,
    route_records,
)


class MaskEmailTest(unittest.TestCase):
    def test_local_and_domain_are_masked_but_recognizable_in_shape(self):
        self.assertEqual(mask_email("person@example.com"), "p***@e***")

    def test_single_character_parts_stay_masked(self):
        self.assertEqual(mask_email("a@b.c"), "a***@b***")

    def test_value_without_at_is_masked_whole(self):
        self.assertEqual(mask_email("not-an-email"), "n***")

    def test_empty_and_non_string_render_empty(self):
        self.assertEqual(mask_email(""), "")
        self.assertEqual(mask_email(None), "")
        self.assertEqual(mask_email(42), "")


class RouteRecordsTest(unittest.TestCase):
    def test_records_route_by_memory_scope(self):
        personal = make_record(conversation_id="p1", memory_scope="personal")
        social = make_record(conversation_id="s1", memory_scope="social")
        routed = route_records([personal, social])
        self.assertEqual(routed["personal"], [personal])
        self.assertEqual(routed["social"], [social])

    def test_unknown_scope_fails_closed(self):
        weird = make_record(conversation_id="w1", memory_scope="workspace")
        with self.assertRaises(ValueError):
            route_records([weird])

    def test_empty_input_routes_to_empty(self):
        self.assertEqual(route_records([]), {"personal": [], "social": []})


class BuildPreviewTest(unittest.TestCase):
    def test_preview_shape_counts_windows_and_scopes(self):
        early = make_record(
            conversation_id="p1",
            title="Early",
            effective_time=datetime(2024, 11, 15, tzinfo=timezone.utc),
            model_era="gpt-4o",
        )
        late = make_record(
            conversation_id="p2",
            title="Late",
            effective_time=datetime(2026, 1, 2, tzinfo=timezone.utc),
            model_era="gpt-5",
        )
        undated = make_record(conversation_id="p3", title="Undated")
        flagged = make_record(
            conversation_id="p4",
            title="Flagged",
            is_do_not_remember=True,
        )
        social = make_record(conversation_id="s1", memory_scope="social")

        preview = build_preview(
            [early, late, undated, flagged, social],
            provider_id="fakechat",
            path="/tmp/export.fakechat",
            export_sha="abc123",
            masked_email="p***@e***",
            exclude_conversation_ids=["p2"],
        )

        self.assertEqual(preview["status"], "preview")
        self.assertEqual(preview["provider"], "fakechat")
        self.assertEqual(preview["export_sha"], "abc123")
        self.assertEqual(preview["conversation_count"], 5)
        self.assertEqual(preview["date_window"]["earliest"], "2024-11-15T00:00:00+00:00")
        self.assertEqual(preview["date_window"]["latest"], "2026-01-02T00:00:00+00:00")
        self.assertEqual(preview["date_window"]["undated"], 3)
        self.assertEqual(preview["model_eras"], {"gpt-4o": 1, "gpt-5": 1})
        self.assertEqual(preview["scopes"], {"personal": 4, "social": 1})
        self.assertEqual(preview["account_email_masked"], "p***@e***")
        self.assertEqual(preview["excluded_conversation_ids"], ["p2"])
        self.assertEqual(preview["do_not_remember"], ["p4"])
        rows = {row["conversation_id"]: row for row in preview["conversations"]}
        self.assertTrue(rows["p1"]["dated"])
        self.assertFalse(rows["p3"]["dated"])
        self.assertTrue(rows["p4"]["is_do_not_remember"])
        self.assertTrue(rows["p2"]["excluded"])
        self.assertEqual(rows["s1"]["memory_scope"], "social")

    def test_preview_without_email_renders_none(self):
        preview = build_preview(
            [make_record()],
            provider_id="fakechat",
            path="/tmp/x.fakechat",
            export_sha="sha",
        )
        self.assertIsNone(preview["account_email_masked"])

    def test_conversation_rows_are_bounded_with_truncation_flag(self):
        records = [
            make_record(conversation_id=f"c{index}") for index in range(10)
        ]
        preview = build_preview(
            records,
            provider_id="fakechat",
            path="/x",
            export_sha="sha",
            max_conversations=4,
        )
        self.assertEqual(len(preview["conversations"]), 4)
        self.assertTrue(preview["conversations_truncated"])
        self.assertEqual(preview["conversation_count"], 10)


class ImportManifestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_dir = Path(self.tmp.name) / "state" / "nested"
        self.manifest_path = self.state_dir / "manifest.json"

    def test_fresh_manifest_shape(self):
        manifest = ImportManifest(self.manifest_path)
        data = manifest.load()
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["imports"], [])
        self.assertEqual(data["archives"], {})
        self.assertEqual(data["partial_purges"], [])

    def test_record_import_appends_and_persists(self):
        manifest = ImportManifest(self.manifest_path)
        manifest.record_import(
            {
                "source": "fakechat",
                "export_sha": "sha-1",
                "stored": 3,
            }
        )
        manifest.save()
        reloaded = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(len(reloaded["imports"]), 1)
        self.assertEqual(reloaded["imports"][0]["source"], "fakechat")
        self.assertIn("recorded_at", reloaded["imports"][0])

    def test_state_directory_is_owner_only(self):
        manifest = ImportManifest(self.manifest_path)
        manifest.record_import({"source": "fakechat"})
        manifest.save()
        mode = stat.S_IMODE(self.state_dir.stat().st_mode)
        self.assertEqual(mode, 0o700, oct(mode))

    def test_manifest_file_is_owner_only(self):
        manifest = ImportManifest(self.manifest_path)
        manifest.record_import({"source": "fakechat"})
        manifest.save()
        mode = stat.S_IMODE(self.manifest_path.stat().st_mode)
        self.assertEqual(mode & 0o077, 0, oct(mode))

    def test_register_archive_is_latest_wins_per_source(self):
        manifest = ImportManifest(self.manifest_path)
        manifest.register_archive("fakechat", "/old.fakechat", "sha-old", "fakechat")
        manifest.register_archive("fakechat", "/new.fakechat", "sha-new", "fakechat")
        archive = manifest.archive_for("fakechat")
        self.assertEqual(archive["path"], "/new.fakechat")
        self.assertEqual(archive["export_sha"], "sha-new")
        self.assertIsNone(manifest.archive_for("other"))

    def test_forget_source_removes_imports_archive_and_partial_purges(self):
        manifest = ImportManifest(self.manifest_path)
        manifest.record_import({"source": "fakechat", "export_sha": "sha"})
        manifest.register_archive("fakechat", "/x.fakechat", "sha", "fakechat")
        manifest.record_partial_purge("fakechat", "chan-1", 2)
        self.assertTrue(manifest.forget_source("fakechat"))
        data = manifest.load()
        self.assertEqual(data["imports"], [])
        self.assertEqual(data["archives"], {})
        self.assertEqual(data["partial_purges"], [])
        self.assertFalse(manifest.forget_source("fakechat"))

    def test_save_is_atomic_no_partial_file_left(self):
        manifest = ImportManifest(self.manifest_path)
        manifest.record_import({"source": "fakechat"})
        manifest.save()
        leftovers = [
            name
            for name in os.listdir(self.manifest_path.parent)
            if name != "manifest.json"
        ]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
