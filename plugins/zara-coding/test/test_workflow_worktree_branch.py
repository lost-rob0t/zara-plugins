from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from zara_coding.domain import CodingError, RepositoryInspector
from zara_coding.worktree import add_branch_worktree


HEAD = "a" * 40
BRANCH = "agentic15/demo"


class AddBranchWorktreeTest(unittest.TestCase):
    def happy_runner(self, repo, target, *, worktree_record=None):
        def run(argv, **kwargs):
            args = tuple(argv[3:])
            if args == ("rev-parse", "--show-toplevel"):
                return subprocess.CompletedProcess(argv, 0, stdout=f"{repo.resolve()}\n", stderr="")
            if args == ("check-ref-format", f"refs/heads/{BRANCH}"):
                return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
            if args == ("rev-parse", "--verify", f"{HEAD}^{{commit}}"):
                return subprocess.CompletedProcess(argv, 0, stdout=f"{HEAD}\n", stderr="")
            if args == ("worktree", "add", "-b", BRANCH, str(target.resolve()), HEAD):
                return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
            if args == ("worktree", "list", "--porcelain", "-z"):
                if worktree_record is None:
                    return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
                return subprocess.CompletedProcess(argv, 0, stdout=worktree_record, stderr="")
            if args == ("worktree", "remove", "--force", str(target.resolve())):
                return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
            if args == ("update-ref", "-d", f"refs/heads/{BRANCH}", HEAD):
                return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
            if args == ("worktree", "prune"):
                return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
            raise AssertionError(f"unexpected git invocation: {args}")

        return run

    def test_adds_linked_worktree_with_new_branch_at_expected_commit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            target = root / "worktrees" / "demo"
            target.parent.mkdir()
            record = (
                f"worktree {repo.resolve()}\x00HEAD {HEAD}\x00branch refs/heads/main\x00\x00"
                f"worktree {target.resolve()}\x00HEAD {HEAD}\x00branch refs/heads/{BRANCH}\x00\x00"
            )
            inspector = RepositoryInspector((root,), runner=self.happy_runner(repo, target, worktree_record=record))
            evidence = add_branch_worktree(inspector, repo, target, BRANCH, HEAD)
            self.assertEqual(evidence, {"path": str(target.resolve()), "head": HEAD, "branch": BRANCH})

    def test_identity_mismatch_rolls_back_worktree_and_branch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            target = root / "worktrees" / "demo"
            target.parent.mkdir()
            calls = []
            removed = [False]

            def run(argv, **kwargs):
                args = tuple(argv[3:])
                calls.append(args)
                if args == ("worktree", "remove", "--force", str(target.resolve())):
                    removed[0] = True
                    return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
                if args == ("worktree", "list", "--porcelain", "-z"):
                    if removed[0]:
                        return subprocess.CompletedProcess(
                            argv, 0, stdout=f"worktree {repo.resolve()}\x00HEAD {HEAD}\x00branch refs/heads/main\x00\x00", stderr=""
                        )
                    wrong = (
                        f"worktree {repo.resolve()}\x00HEAD {HEAD}\x00branch refs/heads/main\x00\x00"
                        f"worktree {target.resolve()}\x00HEAD {HEAD}\x00detached\x00\x00"
                    )
                    return subprocess.CompletedProcess(argv, 0, stdout=wrong, stderr="")
                base = self.happy_runner(repo, target)
                return base(argv, **kwargs)

            inspector = RepositoryInspector((root,), runner=run)
            with self.assertRaisesRegex(CodingError, "rolled back"):
                add_branch_worktree(inspector, repo, target, BRANCH, HEAD)
            self.assertIn(("worktree", "remove", "--force", str(target.resolve())), calls)
            self.assertIn(("update-ref", "-d", f"refs/heads/{BRANCH}", HEAD), calls)
            self.assertIn(("worktree", "prune",), calls)

    def test_rejects_existing_target_before_any_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            target = root / "worktrees" / "demo"
            target.mkdir(parents=True)
            mutations = []

            def run(argv, **kwargs):
                args = tuple(argv[3:])
                if args[:1] == ("worktree",) or args[:1] == ("update-ref",):
                    mutations.append(args)
                base = self.happy_runner(repo, target)
                return base(argv, **kwargs)

            inspector = RepositoryInspector((root,), runner=run)
            with self.assertRaisesRegex(CodingError, "worktree target already exists"):
                add_branch_worktree(inspector, repo, target, BRANCH, HEAD)
            self.assertEqual(mutations, [])

    def test_rejects_out_of_boundary_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            inspector = RepositoryInspector((root,), runner=self.happy_runner(repo, root / "demo"))
            with self.assertRaisesRegex(CodingError, "outside allowed roots"):
                add_branch_worktree(inspector, repo, root.parent / "outside", BRANCH, HEAD)

    def test_rejects_invalid_object_id(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            inspector = RepositoryInspector((root,), runner=self.happy_runner(repo, root / "demo"))
            with self.assertRaises(ValueError):
                add_branch_worktree(inspector, repo, root / "demo", BRANCH, "short")


if __name__ == "__main__":
    unittest.main()
