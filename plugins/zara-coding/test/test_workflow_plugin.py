from __future__ import annotations

import json
import sys
import types
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))


@dataclass(frozen=True)
class PluginMetadata:
    name: str
    version: str = ""
    api_version: str = "1"
    description: str = ""


class ServicePlugin:
    pass


zara = types.ModuleType("zara")
zara_plugins = types.ModuleType("zara.plugins")
zara_plugins.PluginMetadata = PluginMetadata
zara_plugins.ServicePlugin = ServicePlugin
sys.modules.setdefault("zara", zara)
sys.modules.setdefault("zara.plugins", zara_plugins)

from zara_coding.workflow_plugin import WorkflowCodingPlugin


class Runtime:
    def __init__(self, configuration):
        self.configuration = configuration


class FakeEngine:
    def __init__(self):
        self.calls = []

    def status(self, repository):
        self.calls.append(("status", repository))
        return {"status": "ok", "observed": {"branch": "main"}, "policy": {"auto_sync": False}}

    def check(self, repository, operation, *, force=False, host=""):
        self.calls.append(("check", repository, operation, force, host))
        return {"status": "ok", "operation": operation, "verdict": {"decision": "allow", "reasons": [], "plan": {}}, "observed": {}}

    def sync(self, repository, *, force=False):
        self.calls.append(("sync", repository, force))
        return {"status": "ok", "pushed": []}

    def create_pr(self, repository, title, body, *, host=""):
        self.calls.append(("pr", repository, title, body, host))
        return {"status": "ok", "cli": "gh"}

    def ensure_worktree(self, repository, name):
        self.calls.append(("ensure", repository, name))
        return {"status": "ok", "worktree": {"branch": name}}


class WorkflowPluginTest(unittest.TestCase):
    def config(self, **overrides):
        section = {"allowed_roots": ["/projects"], "workflow_backend": "native"}
        section.update(overrides)
        return Runtime({"plugins": {"zara-coding": section}})

    def start_ready(self, **overrides):
        with patch("zara_coding.workflow_plugin.shutil.which", return_value="/usr/bin/swipl"):
            plugin = WorkflowCodingPlugin()
            plugin.start(self.config(**overrides))
        self.addCleanup(plugin.stop)
        return plugin

    def test_workflow_tools_join_the_service_surface_with_approval_on_mutations(self) -> None:
        plugin = self.start_ready()
        tools = {tool.name: tool for tool in plugin.tools()}
        self.assertTrue(
            {
                "coding.workflow.status",
                "coding.workflow.check",
                "coding.workflow.worktree.ensure",
                "coding.workflow.sync",
                "coding.workflow.pr",
            }.issubset(tools)
        )
        for name in ("coding.workflow.worktree.ensure", "coding.workflow.sync", "coding.workflow.pr"):
            self.assertTrue(bool((tools[name].metadata or {}).get("zara_requires_approval", False)))
        for name in ("coding.workflow.status", "coding.workflow.check"):
            self.assertFalse(bool((tools[name].metadata or {}).get("zara_requires_approval", False)))

    def test_status_reports_ready_workflow_backend(self) -> None:
        plugin = self.start_ready()
        status = json.loads(plugin.status())
        self.assertEqual(status["workflow"], {"status": "ready", "backend": "native", "version": "native-shim-1"})

    def test_status_stays_degraded_when_policy_backend_is_unavailable(self) -> None:
        plugin = WorkflowCodingPlugin()

        def which(program):
            return "/usr/bin/git" if program == "git" else None

        with patch("zara_coding.workflow_plugin.shutil.which", side_effect=which):
            plugin.start(self.config())
        status = json.loads(plugin.status())
        self.assertEqual(status["workflow"], {"status": "unavailable", "reason": "swipl-executable-not-found"})
        self.assertEqual(status["status"], "degraded")
        with self.assertRaisesRegex(RuntimeError, "swipl-executable-not-found"):
            plugin.workflow_check("/projects/demo", "work")

    def test_workflow_without_allowed_roots_stays_unavailable(self) -> None:
        plugin = WorkflowCodingPlugin()
        plugin.start(Runtime({"plugins": {"zara-coding": {}}}))
        status = json.loads(plugin.status())
        self.assertEqual(status["workflow"], {"status": "unavailable", "reason": "allowed-roots-not-configured"})

    def test_invalid_backend_mode_is_rejected(self) -> None:
        plugin = WorkflowCodingPlugin()
        with self.assertRaisesRegex(ValueError, "workflow_backend"):
            with patch("zara_coding.workflow_plugin.shutil.which", return_value="/usr/bin/swipl"):
                plugin.start(self.config(workflow_backend="sometimes"))

    def test_invalid_tea_hosts_configuration_is_rejected(self) -> None:
        plugin = WorkflowCodingPlugin()
        with self.assertRaisesRegex(ValueError, "tea_hosts"):
            with patch("zara_coding.workflow_plugin.shutil.which", return_value="/usr/bin/swipl"):
                plugin.start(self.config(tea_hosts=["git.starintel.actor", 7]))

    def test_check_delegates_to_engine(self) -> None:
        plugin = self.start_ready()
        engine = FakeEngine()
        plugin.workflow = engine
        result = json.loads(plugin.workflow_check("/projects/demo", "sync", force=True))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(engine.calls, [("check", "/projects/demo", "sync", True, "")])

    def test_sync_and_pr_and_ensure_delegate_to_engine(self) -> None:
        plugin = self.start_ready()
        engine = FakeEngine()
        plugin.workflow = engine
        self.assertEqual(json.loads(plugin.workflow_sync("/projects/demo", force=True))["status"], "ok")
        self.assertEqual(json.loads(plugin.workflow_pr("/projects/demo", "title", "body", host="gh"))["status"], "ok")
        self.assertEqual(json.loads(plugin.workflow_worktree_ensure("/projects/demo", "demo"))["status"], "ok")
        self.assertEqual(
            engine.calls,
            [
                ("sync", "/projects/demo", True),
                ("pr", "/projects/demo", "title", "body", "gh"),
                ("ensure", "/projects/demo", "demo"),
            ],
        )

    def test_workflow_status_reports_observed_state_and_policy(self) -> None:
        plugin = self.start_ready()
        engine = FakeEngine()
        plugin.workflow = engine
        result = json.loads(plugin.workflow_status("/projects/demo"))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(engine.calls, [("status", "/projects/demo")])

    def test_stop_clears_workflow_engine(self) -> None:
        plugin = self.start_ready()
        plugin.stop()
        self.assertIsNone(plugin.workflow)
        self.assertEqual(plugin.workflow_reason, "stopped")

    def test_default_config_carries_house_host_routing(self) -> None:
        plugin = self.start_ready()
        self.assertEqual(plugin.tea_hosts, ("git.starintel.actor",))
        self.assertEqual(plugin.gh_hosts, ("github.com",))
        self.assertEqual(plugin.config_policy["auto_sync"], False)
        self.assertEqual(plugin.config_policy["protected_branches"], ["main", "master"])
        self.assertEqual(plugin.config_policy["worktree_root"], ".worktrees")
        self.assertEqual(plugin.config_policy["worktrees_required"], True)


if __name__ == "__main__":
    unittest.main()
