from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from pathlib import Path

from langchain_core.tools import StructuredTool

from .hosts import DEFAULT_GH_HOSTS, DEFAULT_TEA_HOSTS, HostClassifier
from .task_plugin import TaskStateCodingPlugin
from .workflow import DEFAULT_CONFIG_POLICY, WorkflowEngine
from .workflow_backend import PolicyBackend


WORKFLOW_BACKEND_MODES = ("auto", "rlm", "native")
APPROVAL_METADATA = {"zara_requires_approval": True}


class WorkflowCodingPlugin(TaskStateCodingPlugin):
    def __init__(self, *, plugin_root: Path | None = None) -> None:
        super().__init__(plugin_root=plugin_root)
        self.workflow: WorkflowEngine | None = None
        self.workflow_reason = "not-started"
        self.workflow_backend_state: dict[str, str] = {"status": "unavailable", "reason": "not-started"}
        self.tea_hosts: tuple[str, ...] = DEFAULT_TEA_HOSTS
        self.gh_hosts: tuple[str, ...] = DEFAULT_GH_HOSTS
        self.config_policy: dict[str, object] = dict(DEFAULT_CONFIG_POLICY)

    def start(self, runtime) -> None:
        super().start(runtime)
        section = self._section(runtime.configuration)
        mode = section.get("workflow_backend", "auto")
        if not isinstance(mode, str) or mode not in WORKFLOW_BACKEND_MODES:
            raise ValueError(f"workflow_backend must be one of: {', '.join(WORKFLOW_BACKEND_MODES)}")
        self.tea_hosts = _host_tuple(section.get("tea_hosts", list(DEFAULT_TEA_HOSTS)), "tea_hosts")
        self.gh_hosts = _host_tuple(section.get("gh_hosts", list(DEFAULT_GH_HOSTS)), "gh_hosts")
        self.config_policy = _config_policy(section)
        if self.inspector is None:
            self._workflow_unavailable(str(self.repository_reason))
            return
        executable = section.get("swipl", "swipl")
        if not isinstance(executable, str) or not executable:
            raise ValueError("swipl must be a non-empty string")
        if shutil.which(executable) is None:
            self._workflow_unavailable("swipl-executable-not-found")
            return
        checkout = section.get("prolog_rlm_checkout")
        if checkout is not None and not isinstance(checkout, str):
            raise ValueError("prolog_rlm_checkout must be a string")
        backend = PolicyBackend(
            executable=executable,
            checkout=Path(checkout).expanduser() if checkout else None,
            mode=mode,
            plugin_root=self.plugin_root,
        )
        backend_state = backend.status()
        self.workflow_backend_state = backend_state
        if backend_state["status"] != "ready":
            self._workflow_unavailable(str(backend_state["reason"]))
            return
        self.workflow = WorkflowEngine(
            self.inspector,
            backend,
            classifier=HostClassifier(tea_hosts=self.tea_hosts, gh_hosts=self.gh_hosts),
            config_policy=self.config_policy,
            git_bin=self._text_option(section, "git", "git"),
            tea_bin=self._text_option(section, "tea", "tea"),
            gh_bin=self._text_option(section, "gh", "gh"),
        )
        self.workflow_reason = "ready"

    def stop(self) -> None:
        self.workflow = None
        self.workflow_reason = "stopped"
        self.workflow_backend_state = {"status": "unavailable", "reason": "stopped"}
        super().stop()

    def tools(self) -> Sequence[StructuredTool]:
        return (
            *super().tools(),
            StructuredTool.from_function(
                func=self.workflow_status,
                name="coding.workflow.status",
                description="Report observed git workflow state, host routing, and effective policy for one repository.",
            ),
            StructuredTool.from_function(
                func=self.workflow_check,
                name="coding.workflow.check",
                description="Evaluate one git workflow operation (work, sync, pr) against the Prolog policy without mutating state.",
            ),
            StructuredTool.from_function(
                func=self.workflow_worktree_ensure,
                name="coding.workflow.worktree.ensure",
                description="Create the policy-approved linked worktree and branch for one named task.",
                metadata=APPROVAL_METADATA,
            ),
            StructuredTool.from_function(
                func=self.workflow_sync,
                name="coding.workflow.sync",
                description="Push the current branch to every classified host remote (tea and gh), gated by the Prolog policy.",
                metadata=APPROVAL_METADATA,
            ),
            StructuredTool.from_function(
                func=self.workflow_pr,
                name="coding.workflow.pr",
                description="Create a pull request through tea or gh as routed by the Prolog policy for the repository hosts.",
                metadata=APPROVAL_METADATA,
            ),
        )

    def status(self) -> str:
        state = json.loads(super().status())
        if self.workflow is None:
            state["workflow"] = {"status": "unavailable", "reason": self.workflow_reason}
            state["status"] = "degraded"
        else:
            state["workflow"] = dict(self.workflow_backend_state)
        return json.dumps(state, sort_keys=True)

    def workflow_status(self, repository: str) -> str:
        return json.dumps(self._require_workflow().status(repository), sort_keys=True)

    def workflow_check(self, repository: str, operation: str, force: bool = False, host: str = "") -> str:
        return json.dumps(
            self._require_workflow().check(repository, operation, force=force, host=host),
            sort_keys=True,
        )

    def workflow_worktree_ensure(self, repository: str, name: str) -> str:
        return json.dumps(self._require_workflow().ensure_worktree(repository, name), sort_keys=True)

    def workflow_sync(self, repository: str, force: bool = False) -> str:
        return json.dumps(self._require_workflow().sync(repository, force=force), sort_keys=True)

    def workflow_pr(self, repository: str, title: str, body: str, host: str = "") -> str:
        return json.dumps(self._require_workflow().create_pr(repository, title, body, host=host), sort_keys=True)

    def _require_workflow(self) -> WorkflowEngine:
        if self.workflow is None:
            raise RuntimeError(f"zara-coding workflow unavailable: {self.workflow_reason}")
        return self.workflow

    def _workflow_unavailable(self, reason: str) -> None:
        self.workflow = None
        self.workflow_reason = reason
        self.workflow_backend_state = {"status": "unavailable", "reason": reason}

    @staticmethod
    def _text_option(section, key: str, default: str) -> str:
        value = section.get(key, default)
        if not isinstance(value, str) or not value:
            raise ValueError(f"{key} must be a non-empty string")
        return value


def _host_tuple(value: object, field: str) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, list):
        raise ValueError(f"{field} must be a list of host names")
    hosts = []
    for host in value:
        if not isinstance(host, str) or not host or host != host.strip():
            raise ValueError(f"{field} entries must be non-empty clean host names")
        if any(character in host for character in ("\x00", "\n", "\r", " ", "/")):
            raise ValueError(f"{field} entries must be plain host names")
        if host.lower() in hosts:
            raise ValueError(f"{field} entries must be unique")
        hosts.append(host.lower())
    return tuple(hosts)


def _config_policy(section) -> dict[str, object]:
    worktrees_required = section.get("workflow_worktrees_required", True)
    if not isinstance(worktrees_required, bool):
        raise ValueError("workflow_worktrees_required must be a boolean")
    auto_sync = section.get("workflow_auto_sync", False)
    if not isinstance(auto_sync, bool):
        raise ValueError("workflow_auto_sync must be a boolean")
    protected = section.get("workflow_protected_branches", ["main", "master"])
    if isinstance(protected, str) or not isinstance(protected, list):
        raise ValueError("workflow_protected_branches must be a list of branch names")
    if not protected or any(not isinstance(name, str) or not name for name in protected):
        raise ValueError("workflow_protected_branches entries must be non-empty branch names")
    prefix = section.get("workflow_branch_prefix", "")
    if not isinstance(prefix, str):
        raise ValueError("workflow_branch_prefix must be a string")
    worktree_root = section.get("workflow_worktree_root", ".worktrees")
    if not isinstance(worktree_root, str) or not worktree_root:
        raise ValueError("workflow_worktree_root must be a non-empty string")
    return {
        "worktrees_required": worktrees_required,
        "protected_branches": list(protected),
        "branch_prefix": prefix,
        "auto_sync": auto_sync,
        "worktree_root": worktree_root,
    }


def create_plugin(*, plugin_root: Path | None = None) -> WorkflowCodingPlugin:
    return WorkflowCodingPlugin(plugin_root=plugin_root)
