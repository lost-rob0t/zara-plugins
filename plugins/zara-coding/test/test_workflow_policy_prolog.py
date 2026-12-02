from __future__ import annotations

import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from zara_coding.workflow_backend import PolicyBackend


HEAD = "a" * 40


def base_context(**overrides):
    context = {
        "op": "work",
        "root": "/projects/demo",
        "primary_root": "/projects/demo",
        "head": HEAD,
        "branch": "agentic15/demo",
        "dirty": False,
        "worktree_role": "primary",
        "remotes": [{"name": "origin", "host": "tea"}, {"name": "github", "host": "gh"}],
        "upstream_remote": "",
        "upstream_branch": "",
        "existing_branches": ["main", "master", "agentic15/demo"],
        "checked_out_branches": ["main", "agentic15/demo"],
        "config_policy": {
            "worktrees_required": True,
            "protected_branches": ["main", "master"],
            "branch_prefix": "",
            "auto_sync": False,
            "worktree_root": ".worktrees",
        },
        "kb_policy": {},
        "request": {"force": False, "host": "", "name": ""},
    }
    context.update(overrides)
    return context


@unittest.skipUnless(shutil.which("swipl"), "SWI-Prolog is not installed")
class NativePolicyVerdictTest(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = PolicyBackend(mode="native", plugin_root=ROOT)
        self.assertEqual(self.backend.status()["status"], "ready")

    def verdict(self, **overrides) -> dict:
        return self.backend.evaluate(base_context(**overrides))

    def test_work_in_primary_worktree_is_denied_when_worktrees_required(self) -> None:
        verdict = self.verdict()
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("worktree-required", verdict["reasons"])

    def test_work_in_linked_worktree_on_feature_branch_is_allowed(self) -> None:
        verdict = self.verdict(worktree_role="linked")
        self.assertEqual(verdict["decision"], "allow")
        self.assertEqual(verdict["reasons"], [])

    def test_work_on_protected_branch_is_denied(self) -> None:
        verdict = self.verdict(worktree_role="linked", branch="main")
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("protected-branch", verdict["reasons"])

    def test_worktrees_required_kb_override_allows_primary_work(self) -> None:
        verdict = self.verdict(kb_policy={"worktrees_required": False})
        self.assertEqual(verdict["decision"], "allow")

    def test_detached_head_work_is_denied(self) -> None:
        verdict = self.verdict(worktree_role="linked", branch="DETACHED")
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("detached-head", verdict["reasons"])

    def test_sync_targets_every_classified_host_remote(self) -> None:
        verdict = self.verdict(op="sync")
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("auto-sync-disabled", verdict["reasons"])
        self.assertEqual(verdict["plan"]["targets"], ["origin", "github"])

    def test_forced_sync_bypasses_the_auto_gate_only(self) -> None:
        verdict = self.verdict(op="sync", request={"force": True, "host": "", "name": ""})
        self.assertEqual(verdict["decision"], "allow")

    def test_auto_sync_kb_override_enables_unforced_sync(self) -> None:
        verdict = self.verdict(op="sync", kb_policy={"auto_sync": True})
        self.assertEqual(verdict["decision"], "allow")

    def test_dirty_repository_sync_is_denied(self) -> None:
        verdict = self.verdict(op="sync", kb_policy={"auto_sync": True}, dirty=True)
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("uncommitted-changes", verdict["reasons"])

    def test_sync_without_host_remotes_is_denied(self) -> None:
        verdict = self.verdict(op="sync", kb_policy={"auto_sync": True}, remotes=[{"name": "blob", "host": "unclassified"}])
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("no-sync-remote", verdict["reasons"])

    def test_sync_remotes_kb_filter_narrows_targets(self) -> None:
        verdict = self.verdict(op="sync", kb_policy={"auto_sync": True, "sync_remotes": ["github"]})
        self.assertEqual(verdict["plan"]["targets"], ["github"])

    def test_sync_remotes_kb_filter_can_empty_targets(self) -> None:
        verdict = self.verdict(op="sync", kb_policy={"auto_sync": True, "sync_remotes": ["missing"]})
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("no-sync-remote", verdict["reasons"])

    def test_pr_from_primary_worktree_is_denied(self) -> None:
        verdict = self.verdict(op="pr")
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("worktree-required", verdict["reasons"])

    def test_pr_without_upstream_is_denied(self) -> None:
        verdict = self.verdict(op="pr", worktree_role="linked")
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("branch-not-pushed", verdict["reasons"])

    def test_pr_routes_tea_only_repository_to_tea(self) -> None:
        verdict = self.verdict(
            op="pr",
            worktree_role="linked",
            remotes=[{"name": "origin", "host": "tea"}],
            upstream_remote="origin",
            upstream_branch="agentic15/demo",
        )
        self.assertEqual(verdict["decision"], "allow")
        self.assertEqual(verdict["plan"]["cli"], "tea")
        self.assertEqual(verdict["plan"]["remote"], "origin")

    def test_pr_routes_github_only_repository_to_gh(self) -> None:
        verdict = self.verdict(
            op="pr",
            worktree_role="linked",
            remotes=[{"name": "origin", "host": "gh"}],
            upstream_remote="origin",
            upstream_branch="agentic15/demo",
        )
        self.assertEqual(verdict["decision"], "allow")
        self.assertEqual(verdict["plan"]["cli"], "gh")

    def test_pr_on_dual_host_repository_without_choice_is_ambiguous(self) -> None:
        verdict = self.verdict(
            op="pr",
            worktree_role="linked",
            upstream_remote="origin",
            upstream_branch="agentic15/demo",
        )
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("ambiguous-host", verdict["reasons"])

    def test_pr_on_dual_host_repository_with_explicit_gh_routes_to_gh(self) -> None:
        verdict = self.verdict(
            op="pr",
            worktree_role="linked",
            upstream_remote="github",
            upstream_branch="agentic15/demo",
            request={"force": False, "host": "gh", "name": ""},
        )
        self.assertEqual(verdict["decision"], "allow")
        self.assertEqual(verdict["plan"]["cli"], "gh")
        self.assertEqual(verdict["plan"]["remote"], "github")

    def test_pr_with_absent_explicit_host_is_denied(self) -> None:
        verdict = self.verdict(
            op="pr",
            worktree_role="linked",
            upstream_remote="origin",
            upstream_branch="agentic15/demo",
            request={"force": False, "host": "gh", "name": ""},
            remotes=[{"name": "origin", "host": "tea"}],
        )
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("host-not-present", verdict["reasons"])

    def test_pr_with_unpushed_routed_remote_is_denied(self) -> None:
        verdict = self.verdict(
            op="pr",
            worktree_role="linked",
            upstream_remote="origin",
            upstream_branch="agentic15/demo",
            request={"force": False, "host": "gh", "name": ""},
        )
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("branch-not-pushed", verdict["reasons"])

    def test_ensure_plans_prefixed_branch_under_worktree_root(self) -> None:
        verdict = self.verdict(
            op="worktree_ensure",
            kb_policy={"branch_prefix": "agentic15/"},
            request={"force": False, "host": "", "name": "demo-fix"},
        )
        self.assertEqual(verdict["decision"], "allow")
        self.assertEqual(verdict["plan"]["branch"], "agentic15/demo-fix")
        self.assertEqual(verdict["plan"]["target"], "/projects/demo/.worktrees/demo-fix")

    def test_ensure_rejects_existing_branch(self) -> None:
        verdict = self.verdict(
            op="worktree_ensure",
            existing_branches=["main", "demo"],
            request={"force": False, "host": "", "name": "demo"},
        )
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("branch-exists", verdict["reasons"])

    def test_ensure_rejects_branch_checked_out_elsewhere(self) -> None:
        verdict = self.verdict(
            op="worktree_ensure",
            checked_out_branches=["main", "demo"],
            request={"force": False, "host": "", "name": "demo"},
        )
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("branch-checked-out", verdict["reasons"])

    def test_ensure_rejects_protected_target_name(self) -> None:
        verdict = self.verdict(
            op="worktree_ensure",
            request={"force": False, "host": "", "name": "main"},
        )
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn("protected-branch", verdict["reasons"])

    def test_ensure_from_linked_worktree_targets_primary_root(self) -> None:
        verdict = self.verdict(
            op="worktree_ensure",
            worktree_role="linked",
            root="/projects/demo/.worktrees/demo",
            request={"force": False, "host": "", "name": "demo-two"},
        )
        self.assertEqual(verdict["decision"], "allow")
        self.assertEqual(verdict["plan"]["target"], "/projects/demo/.worktrees/demo-two")


@unittest.skipUnless(
    shutil.which("swipl") and Path("~/Documents/Projects/prolog-rlm/prolog/rlm.pl").expanduser().is_file(),
    "canonical Prolog-RLM checkout is unavailable",
)
class CanonicalRlmPolicyVerdictTest(NativePolicyVerdictTest):
    def setUp(self) -> None:
        self.backend = PolicyBackend(
            mode="rlm",
            checkout=Path("~/Documents/Projects/prolog-rlm").expanduser(),
            plugin_root=ROOT,
        )
        status = self.backend.status()
        self.assertEqual(status["status"], "ready", status)
        self.assertEqual(status["backend"], "rlm")


if __name__ == "__main__":
    unittest.main()
