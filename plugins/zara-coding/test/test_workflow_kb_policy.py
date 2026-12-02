from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from zara_coding.domain import CodingError
from zara_coding.workflow_policy import load_kb_policy


def write_kb(root: Path, name: str, content: str) -> None:
    kb = root / ".prolog" / "kb"
    kb.mkdir(parents=True, exist_ok=True)
    (kb / name).write_text(content, encoding="utf-8")


class KbPolicyTest(unittest.TestCase):
    def test_defaults_when_no_project_kb_exists(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(load_kb_policy(Path(temporary)), {})

    def test_git_policy_facts_are_extracted_from_project_kb(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_kb(
                root,
                "git.pl",
                "\n".join(
                    [
                        "% durable repo knowledge",
                        "some_other_predicate(foo).",
                        "git_policy(auto_sync, true).",
                        "git_policy(worktrees_required, true).",
                        "git_policy(protected_branch, 'main').",
                        "git_policy(protected_branch, 'master').",
                        "git_policy(branch_prefix, 'agentic15/').",
                        "git_policy(worktree_root, '.worktrees').",
                        "git_policy(sync_remotes, ['origin', 'github']).",
                        "",
                    ]
                ),
            )
            self.assertEqual(
                load_kb_policy(root),
                {
                    "auto_sync": True,
                    "worktrees_required": True,
                    "protected_branches": ["main", "master"],
                    "branch_prefix": "agentic15/",
                    "worktree_root": ".worktrees",
                    "sync_remotes": ["origin", "github"],
                },
            )

    def test_unknown_policy_key_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_kb(root, "git.pl", "git_policy(teleport, true).\n")
            with self.assertRaises(CodingError):
                load_kb_policy(root)

    def test_malformed_policy_line_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_kb(root, "git.pl", "git_policy(auto_sync true).\n")
            with self.assertRaises(CodingError):
                load_kb_policy(root)

    def test_conflicting_scalar_policy_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_kb(root, "git.pl", "git_policy(auto_sync, true).\ngit_policy(auto_sync, false).\n")
            with self.assertRaises(CodingError):
                load_kb_policy(root)

    def test_invalid_boolean_value_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_kb(root, "git.pl", "git_policy(auto_sync, maybe).\n")
            with self.assertRaises(CodingError):
                load_kb_policy(root)

    def test_absolute_worktree_root_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_kb(root, "git.pl", "git_policy(worktree_root, '/tmp/worktrees').\n")
            with self.assertRaises(CodingError):
                load_kb_policy(root)

    def test_worktree_root_parent_traversal_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_kb(root, "git.pl", "git_policy(worktree_root, '../worktrees').\n")
            with self.assertRaises(CodingError):
                load_kb_policy(root)

    def test_duplicate_protected_branches_deduplicate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_kb(
                root,
                "git.pl",
                "git_policy(protected_branch, 'main').\ngit_policy(protected_branch, 'main').\n",
            )
            self.assertEqual(load_kb_policy(root), {"protected_branches": ["main"]})

    def test_unrelated_prolog_content_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_kb(
                root,
                "other.pl",
                "handoff(goal, 'drive the workflow slice').\n"
                "architecture(actor_based, 'runtime detail').\n"
                ":- use_module(library(lists)).\n",
            )
            self.assertEqual(load_kb_policy(root), {})

    def test_kb_file_exceeding_size_limit_fails_closed(self) -> None:
        from zara_coding.workflow_policy import MAX_KB_FILE_CHARS

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            kb = root / ".prolog" / "kb"
            kb.mkdir(parents=True)
            (kb / "big.pl").write_text("%" * (MAX_KB_FILE_CHARS + 1), encoding="utf-8")
            with self.assertRaises(CodingError):
                load_kb_policy(root)

    def test_kb_directory_exceeding_file_limit_fails_closed(self) -> None:
        from zara_coding.workflow_policy import MAX_KB_FILES

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            kb = root / ".prolog" / "kb"
            kb.mkdir(parents=True)
            for index in range(MAX_KB_FILES + 1):
                (kb / f"kb{index}.pl").write_text("git_policy(auto_sync, true).\n", encoding="utf-8")
            with self.assertRaises(CodingError):
                load_kb_policy(root)


if __name__ == "__main__":
    unittest.main()
