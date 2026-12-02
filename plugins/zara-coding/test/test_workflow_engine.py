from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from zara_coding.domain import CodingError
from zara_coding.workflow import WorkflowEngine


HEAD = "a" * 40
DUAL_REMOTES = (
    "origin\tssh://forgejo@git.starintel.actor/nsaspy/demo.git (fetch)\n"
    "origin\tssh://forgejo@git.starintel.actor/nsaspy/demo.git (push)\n"
    "github\tgit@github.com:lost-rob0t/demo.git (fetch)\n"
    "github\tgit@github.com:lost-rob0t/demo.git (push)\n"
)
TEA_REMOTES = (
    "origin\tssh://forgejo@git.starintel.actor/nsaspy/demo.git (fetch)\n"
    "origin\tssh://forgejo@git.starintel.actor/nsaspy/demo.git (push)\n"
)


class FakeInspector:
    def __init__(self, *, inspect_results, worktrees, branches, remotes_text, common_dir=".git"):
        self._inspect_results = list(inspect_results)
        self._worktrees = worktrees
        self._branches = branches
        self._remotes_text = remotes_text
        self._common_dir = common_dir

    def inspect(self, path):
        if len(self._inspect_results) > 1:
            return self._inspect_results.pop(0)
        return self._inspect_results[0]

    def worktrees(self, path, limit=50):
        return self._worktrees

    def branches(self, path, limit=100):
        return self._branches

    def remotes(self, path):
        return self._remotes_text

    def common_dir(self, path):
        return self._common_dir


class FakeBackend:
    def __init__(self, verdicts):
        self._verdicts = list(verdicts)
        self.contexts = []

    def evaluate(self, context):
        self.contexts.append(context)
        return self._verdicts.pop(0)


ALLOW = {"decision": "allow", "reasons": [], "plan": {}}
DENY = {"decision": "deny", "reasons": ["worktree-required"], "plan": {}}
SYNC_ALLOW = {
    "decision": "allow",
    "reasons": [],
    "plan": {"targets": ["origin", "github"]},
}
PR_ALLOW = {"decision": "allow", "reasons": [], "plan": {"cli": "gh", "remote": "github"}}
ENSURE_ALLOW = {
    "decision": "allow",
    "reasons": [],
    "plan": {"branch": "agentic15/demo", "target": "/projects/demo/.worktrees/demo"},
}


def make_engine(inspector, backend, **kwargs):
    defaults = {
        "config_policy": {
            "worktrees_required": True,
            "protected_branches": ["main", "master"],
            "branch_prefix": "",
            "auto_sync": False,
            "worktree_root": ".worktrees",
        },
    }
    defaults.update(kwargs)
    return WorkflowEngine(inspector, backend, **defaults)


class WorkflowEngineTest(unittest.TestCase):
    def test_check_builds_observed_context_and_surfaces_verdict(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            kb = repo / ".prolog" / "kb"
            kb.mkdir(parents=True)
            (kb / "git.pl").write_text("git_policy(auto_sync, true).\n", encoding="utf-8")
            inspector = FakeInspector(
                inspect_results=[
                    {
                        "root": str(repo.resolve()),
                        "head": HEAD,
                        "branch": "agentic15/demo",
                        "dirty": False,
                        "changed_paths": [],
                    }
                ],
                worktrees=[
                    {"path": str(repo.resolve()), "head": HEAD, "branch": "main", "detached": False, "locked": None, "prunable": None}
                ],
                branches=[
                    {"name": "main", "commit": HEAD, "upstream": ""},
                    {"name": "agentic15/demo", "commit": HEAD, "upstream": "origin/agentic15/demo"},
                ],
                remotes_text=DUAL_REMOTES,
            )
            backend = FakeBackend([ALLOW])
            engine = make_engine(inspector, backend)

            result = engine.check(repo, "sync")

            context = backend.contexts[0]
            self.assertEqual(context["op"], "sync")
            self.assertEqual(context["worktree_role"], "primary")
            self.assertEqual(context["remotes"], [{"name": "origin", "host": "tea"}, {"name": "github", "host": "gh"}])
            self.assertEqual(context["upstream_remote"], "origin")
            self.assertEqual(context["upstream_branch"], "agentic15/demo")
            self.assertEqual(context["kb_policy"], {"auto_sync": True})
            self.assertEqual(context["request"], {"force": False, "host": "", "name": ""})
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["verdict"], ALLOW)
            self.assertEqual(result["observed"]["branch"], "agentic15/demo")
            self.assertEqual(result["observed"]["worktree_role"], "primary")

    def test_sync_pushes_every_planned_target_with_explicit_refspec(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            inspector = FakeInspector(
                inspect_results=[
                    {"root": str(repo.resolve()), "head": HEAD, "branch": "agentic15/demo", "dirty": False, "changed_paths": []},
                    {"root": str(repo.resolve()), "head": HEAD, "branch": "agentic15/demo", "dirty": False, "changed_paths": []},
                ],
                worktrees=[],
                branches=[{"name": "agentic15/demo", "commit": HEAD, "upstream": ""}],
                remotes_text=DUAL_REMOTES,
            )
            backend = FakeBackend([SYNC_ALLOW])
            calls = []

            def runner(argv, **kwargs):
                calls.append((list(argv), kwargs))
                return type("Completed", (), {"stdout": "", "stderr": "", "returncode": 0})

            engine = make_engine(inspector, backend, runner=runner)
            result = engine.sync(repo)

            self.assertEqual(result["status"], "ok")
            self.assertEqual([entry["remote"] for entry in result["pushed"]], ["origin", "github"])
            self.assertEqual(len(calls), 2)
            self.assertEqual(
                calls[0][0],
                ["git", "-C", str(repo.resolve()), "push", "origin", f"refs/heads/agentic15/demo:refs/heads/agentic15/demo"],
            )
            self.assertFalse(any(call[1].get("shell") for call in calls))

    def test_sync_denied_verdict_performs_no_effect(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            inspector = FakeInspector(
                inspect_results=[{"root": str(repo.resolve()), "head": HEAD, "branch": "main", "dirty": False, "changed_paths": []}],
                worktrees=[],
                branches=[],
                remotes_text=DUAL_REMOTES,
            )
            backend = FakeBackend([DENY])
            engine = make_engine(inspector, backend)
            result = engine.sync(repo)
            self.assertEqual(result["status"], "denied")
            self.assertEqual(result["verdict"], DENY)

    def test_sync_reports_failed_targets_without_abandoning_the_rest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            inspector = FakeInspector(
                inspect_results=[
                    {"root": str(repo.resolve()), "head": HEAD, "branch": "agentic15/demo", "dirty": False, "changed_paths": []},
                    {"root": str(repo.resolve()), "head": HEAD, "branch": "agentic15/demo", "dirty": False, "changed_paths": []},
                ],
                worktrees=[],
                branches=[{"name": "agentic15/demo", "commit": HEAD, "upstream": ""}],
                remotes_text=DUAL_REMOTES,
            )

            def runner(argv, **kwargs):
                if "github" in argv:
                    raise CodingError("git operation failed: push")
                return type("Completed", (), {"stdout": "", "stderr": "", "returncode": 0})

            backend = FakeBackend([SYNC_ALLOW])
            engine = make_engine(inspector, backend, runner=runner)
            result = engine.sync(repo)
            self.assertEqual(result["status"], "failed")
            statuses = {entry["remote"]: entry["status"] for entry in result["pushed"]}
            self.assertEqual(statuses, {"origin": "pushed", "github": "failed"})

    def test_sync_fails_closed_when_repository_moves_during_push(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            moved_head = "b" * 40
            inspector = FakeInspector(
                inspect_results=[
                    {"root": str(repo.resolve()), "head": HEAD, "branch": "agentic15/demo", "dirty": False, "changed_paths": []},
                    {"root": str(repo.resolve()), "head": moved_head, "branch": "agentic15/demo", "dirty": False, "changed_paths": []},
                ],
                worktrees=[],
                branches=[{"name": "agentic15/demo", "commit": HEAD, "upstream": ""}],
                remotes_text=DUAL_REMOTES,
            )
            backend = FakeBackend([SYNC_ALLOW])
            engine = make_engine(inspector, backend, runner=lambda argv, **kwargs: type("Completed", (), {"stdout": "", "stderr": "", "returncode": 0}))
            result = engine.sync(repo)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["reason"], "repository-changed-during-sync")

    def test_pr_executes_routed_cli_inside_repository_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            inspector = FakeInspector(
                inspect_results=[{"root": str(repo.resolve()), "head": HEAD, "branch": "agentic15/demo", "dirty": False, "changed_paths": []}],
                worktrees=[],
                branches=[{"name": "agentic15/demo", "commit": HEAD, "upstream": "github/agentic15/demo"}],
                remotes_text=DUAL_REMOTES,
            )
            backend = FakeBackend([PR_ALLOW])
            calls = []

            def runner(argv, **kwargs):
                calls.append((list(argv), kwargs))
                return type("Completed", (), {"stdout": "https://github.com/lost-rob0t/demo/pull/1\n", "stderr": "", "returncode": 0})

            engine = make_engine(inspector, backend, runner=runner)
            result = engine.create_pr(repo, "demo title", "demo body")
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["cli"], "gh")
            argv, kwargs = calls[0]
            self.assertEqual(
                argv,
                ["gh", "pr", "create", "--repo", "lost-rob0t/demo", "--title", "demo title", "--body", "demo body", "--head", "agentic15/demo"],
            )
            self.assertEqual(kwargs["cwd"], str(repo.resolve()))

    def test_pr_denied_verdict_executes_no_cli(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            inspector = FakeInspector(
                inspect_results=[{"root": str(repo.resolve()), "head": HEAD, "branch": "main", "dirty": False, "changed_paths": []}],
                worktrees=[],
                branches=[],
                remotes_text=DUAL_REMOTES,
            )
            backend = FakeBackend([DENY])
            engine = make_engine(inspector, backend)
            result = engine.create_pr(repo, "demo title", "demo body")
            self.assertEqual(result["status"], "denied")

    def test_pr_rejects_unbounded_or_empty_text(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            inspector = FakeInspector(
                inspect_results=[{"root": str(repo.resolve()), "head": HEAD, "branch": "agentic15/demo", "dirty": False, "changed_paths": []}],
                worktrees=[],
                branches=[],
                remotes_text=DUAL_REMOTES,
            )
            backend = FakeBackend([PR_ALLOW])
            engine = make_engine(inspector, backend)
            with self.assertRaises(ValueError):
                engine.create_pr(repo, "", "body")
            with self.assertRaises(ValueError):
                engine.create_pr(repo, "title\ntitle", "body")
            with self.assertRaises(ValueError):
                engine.create_pr(repo, "title", "x" * 5000)

    def test_ensure_delegates_to_branch_worktree_mechanics_with_policy_plan(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            inspector = FakeInspector(
                inspect_results=[{"root": str(repo.resolve()), "head": HEAD, "branch": "main", "dirty": False, "changed_paths": []}],
                worktrees=[{"path": str(repo.resolve()), "head": HEAD, "branch": "main", "detached": False, "locked": None, "prunable": None}],
                branches=[{"name": "main", "commit": HEAD, "upstream": ""}],
                remotes_text=TEA_REMOTES,
            )
            backend = FakeBackend([ENSURE_ALLOW])
            engine = make_engine(inspector, backend)
            with patch("zara_coding.workflow.add_branch_worktree") as add_worktree:
                add_worktree.return_value = {"path": ENSURE_ALLOW["plan"]["target"], "branch": "agentic15/demo", "head": HEAD}
                result = engine.ensure_worktree(repo, "demo")
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["worktree"]["branch"], "agentic15/demo")
            add_worktree.assert_called_once_with(
                inspector,
                repo,
                Path(ENSURE_ALLOW["plan"]["target"]),
                "agentic15/demo",
                HEAD,
            )

    def test_ensure_rejects_invalid_names_before_policy_evaluation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            inspector = FakeInspector(
                inspect_results=[{"root": str(repo.resolve()), "head": HEAD, "branch": "main", "dirty": False, "changed_paths": []}],
                worktrees=[],
                branches=[],
                remotes_text=TEA_REMOTES,
            )
            backend = FakeBackend([ENSURE_ALLOW])
            engine = make_engine(inspector, backend)
            for bad in ("", "Demo", "has space", "has/slash", "x" * 65, "../escape"):
                with self.assertRaises(ValueError):
                    engine.ensure_worktree(repo, bad)
            self.assertEqual(backend.contexts, [])


if __name__ == "__main__":
    unittest.main()
