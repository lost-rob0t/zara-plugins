from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Callable

from .domain import CodingError
from .hosts import HostClassifier, repo_slug
from .workflow_policy import load_kb_policy
from .worktree import add_branch_worktree


Runner = Callable[..., subprocess.CompletedProcess[str]]

DEFAULT_CONFIG_POLICY: dict[str, object] = {
    "worktrees_required": True,
    "protected_branches": ["main", "master"],
    "branch_prefix": "",
    "auto_sync": False,
    "worktree_root": ".worktrees",
}
OPERATIONS = ("work", "sync", "pr", "worktree_ensure")
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
MAX_TITLE_CHARS = 256
MAX_BODY_CHARS = 4096
MAX_OUTPUT_CHARS = 4096
PUSH_TIMEOUT_SECONDS = 15.0
COMMAND_TIMEOUT_SECONDS = 60.0


class WorkflowEngine:
    def __init__(
        self,
        inspector,
        backend,
        *,
        classifier: HostClassifier | None = None,
        kb_policy_loader=load_kb_policy,
        config_policy: dict[str, object] | None = None,
        git_bin: str = "git",
        tea_bin: str = "tea",
        gh_bin: str = "gh",
        runner: Runner | None = None,
    ) -> None:
        self._inspector = inspector
        self._backend = backend
        self._classifier = classifier or HostClassifier()
        self._kb_policy_loader = kb_policy_loader
        self._config_policy = dict(config_policy) if config_policy is not None else dict(DEFAULT_CONFIG_POLICY)
        self._git_bin = git_bin
        self._tea_bin = tea_bin
        self._gh_bin = gh_bin
        self._runner = runner or subprocess.run

    def status(self, repository) -> dict[str, object]:
        context, _ = self._observe(repository)
        return {
            "status": "ok",
            "observed": _public_observed(context),
            "policy": {"config": self._config_policy, "kb": context["kb_policy"]},
        }

    def check(self, repository, operation: str, *, force: bool = False, host: str = "", name: str = "") -> dict[str, object]:
        if operation not in OPERATIONS:
            raise ValueError(f"operation must be one of: {', '.join(OPERATIONS)}")
        context, _ = self._observe(repository)
        context["op"] = operation
        context["request"] = {"force": bool(force), "host": host or "", "name": name or ""}
        verdict = self._backend.evaluate(context)
        return {
            "status": "ok",
            "operation": operation,
            "verdict": verdict,
            "observed": _public_observed(context),
        }

    def ensure_worktree(self, repository, name: str) -> dict[str, object]:
        if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
            raise ValueError("name must match [a-z0-9][a-z0-9._-]{0,63}")
        context, _ = self._observe(repository)
        context["op"] = "worktree_ensure"
        context["request"] = {"force": False, "host": "", "name": name}
        verdict = self._backend.evaluate(context)
        if verdict["decision"] == "deny":
            return {"status": "denied", "verdict": verdict}
        branch, target = _plan_fields(verdict, "branch", "target")
        created = add_branch_worktree(
            self._inspector,
            Path(repository).expanduser(),
            Path(target),
            branch,
            str(context["head"]),
        )
        return {"status": "ok", "worktree": created, "verdict": verdict}

    def sync(self, repository, *, force: bool = False) -> dict[str, object]:
        context, remotes = self._observe(repository)
        context["op"] = "sync"
        context["request"] = {"force": bool(force), "host": "", "name": ""}
        verdict = self._backend.evaluate(context)
        if verdict["decision"] == "deny":
            return {"status": "denied", "verdict": verdict}
        targets = _plan_list(verdict, "targets")
        root = Path(context["root"])
        branch = str(context["branch"])
        head = str(context["head"])
        entries = []
        for remote_name in targets:
            remote = next((entry for entry in remotes if entry["name"] == remote_name), None)
            if remote is None:
                entries.append({"remote": remote_name, "host": "unclassified", "status": "failed", "reason": "remote-not-classified"})
                continue
            refspec = f"refs/heads/{branch}:refs/heads/{branch}"
            try:
                self._run(
                    [self._git_bin, "-C", str(root), "push", remote["name"], refspec],
                    timeout=PUSH_TIMEOUT_SECONDS,
                )
            except CodingError as error:
                entries.append({"remote": remote["name"], "host": remote["host"], "status": "failed", "reason": str(error)})
                continue
            entries.append({"remote": remote["name"], "host": remote["host"], "status": "pushed"})
        fresh = self._inspector.inspect(Path(repository).expanduser())
        stale = fresh["head"] != head or fresh["branch"] != branch
        result: dict[str, object] = {
            "status": "ok" if not stale and all(entry["status"] == "pushed" for entry in entries) else "failed",
            "branch": branch,
            "head": head,
            "pushed": entries,
            "verdict": verdict,
        }
        if stale:
            result["reason"] = "repository-changed-during-sync"
        return result

    def create_pr(self, repository, title: str, body: str, *, host: str = "") -> dict[str, object]:
        _require_text(title, "title", MAX_TITLE_CHARS, multiline=False)
        _require_text(body, "body", MAX_BODY_CHARS, multiline=True)
        context, remotes = self._observe(repository)
        context["op"] = "pr"
        context["request"] = {"force": False, "host": host or "", "name": ""}
        verdict = self._backend.evaluate(context)
        if verdict["decision"] == "deny":
            return {"status": "denied", "verdict": verdict}
        cli, remote_name = _plan_fields(verdict, "cli", "remote")
        if cli not in ("tea", "gh"):
            raise CodingError("workflow policy returned an unsupported CLI")
        remote = next((entry for entry in remotes if entry["name"] == remote_name), None)
        if remote is None:
            raise CodingError("workflow policy returned an unknown remote")
        slug = repo_slug(remote["url"])
        argv = [
            self._tea_bin if cli == "tea" else self._gh_bin,
            "pr",
            "create",
            "--repo",
            slug,
            "--title",
            title,
            "--body",
            body,
            "--head",
            str(context["branch"]),
        ]
        output = self._run(argv, cwd=str(context["root"]), timeout=COMMAND_TIMEOUT_SECONDS)
        return {"status": "ok", "cli": cli, "remote": remote_name, "output": output[:MAX_OUTPUT_CHARS]}

    def _observe(self, repository) -> tuple[dict[str, object], list[dict[str, str]]]:
        path = Path(repository).expanduser()
        observed = self._inspector.inspect(path)
        root = Path(observed["root"])
        common = self._inspector.common_dir(root).strip()
        common_path = Path(common) if Path(common).is_absolute() else root / common
        primary_root = common_path.parent.resolve()
        role = "primary" if root.resolve() == primary_root else "linked"
        remotes = self._classifier.classify_remotes(self._inspector.remotes(root))
        branches = self._inspector.branches(root, limit=100)
        worktrees = self._inspector.worktrees(root, limit=100)
        upstream_remote = ""
        upstream_branch = ""
        for branch in branches:
            if branch["name"] == observed["branch"] and branch["upstream"]:
                remote, separator, name = branch["upstream"].partition("/")
                if separator:
                    upstream_remote = remote
                    upstream_branch = name
        context: dict[str, object] = {
            "root": str(root),
            "primary_root": str(primary_root),
            "head": observed["head"],
            "branch": observed["branch"],
            "dirty": observed["dirty"],
            "worktree_role": role,
            "remotes": [{"name": remote["name"], "host": remote["host"]} for remote in remotes],
            "upstream_remote": upstream_remote,
            "upstream_branch": upstream_branch,
            "existing_branches": [branch["name"] for branch in branches],
            "checked_out_branches": sorted({str(worktree["branch"]) for worktree in worktrees if worktree["branch"]}),
            "config_policy": self._config_policy,
            "kb_policy": self._kb_policy_loader(root),
        }
        return context, remotes

    def _run(self, argv: list[str], *, timeout: float, cwd: str | None = None) -> str:
        kwargs: dict[str, object] = {
            "check": True,
            "capture_output": True,
            "text": True,
            "timeout": timeout,
            "shell": False,
        }
        if cwd is not None:
            kwargs["cwd"] = cwd
        try:
            result = self._runner(argv, **kwargs)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as exc:
            detail = ""
            stderr = getattr(exc, "stderr", None)
            if isinstance(stderr, str) and stderr.strip():
                detail = " ".join(stderr.split())[:512]
            raise CodingError(f"command failed: {argv[0]}: {detail}".rstrip()) from exc
        return result.stdout


def _public_observed(context: dict[str, object]) -> dict[str, object]:
    keys = ("root", "head", "branch", "dirty", "worktree_role", "remotes", "upstream_remote", "upstream_branch")
    return {key: context[key] for key in keys}


def _plan_fields(verdict: dict[str, object], *fields: str) -> tuple[str, ...]:
    plan = verdict["plan"]
    values = []
    for field in fields:
        value = plan.get(field)
        if not isinstance(value, str) or not value:
            raise CodingError(f"workflow policy plan lacks {field}")
        values.append(value)
    return tuple(values)


def _plan_list(verdict: dict[str, object], field: str) -> list[str]:
    value = verdict["plan"].get(field)
    if not isinstance(value, list) or not value or any(not isinstance(item, str) or not item for item in value):
        raise CodingError(f"workflow policy plan lacks {field}")
    return value


def _require_text(value: str, field: str, maximum: int, *, multiline: bool) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    if len(value) > maximum:
        raise ValueError(f"{field} must contain at most {maximum} characters")
    if "\x00" in value or (not multiline and ("\n" in value or "\r" in value)):
        raise ValueError(f"{field} contains unsupported control characters")
