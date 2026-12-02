from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from zara_coding.domain import CodingError, PrologRLMBridge
from zara_coding.workflow_backend import PolicyBackend


PLUGIN_ROOT = ROOT
VERDICT_LINE = json.dumps(
    {"decision": "deny", "reasons": ["worktree-required"], "plan": {}},
    separators=(",", ":"),
)


def make_runner(*, rlm_ready=True, native_ready=True, verdict=VERDICT_LINE):
    def run(argv, **kwargs):
        joined = " ".join(str(part) for part in argv)
        if "rlm.pl" in joined and "rlm_ready" in joined:
            if not rlm_ready:
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="no rlm")
            return subprocess.CompletedProcess(argv, 0, stdout="ready\ttest-rlm\n", stderr="")
        if "zara_coding_workflow_shim" in joined and "shim_ready" in joined:
            if not native_ready:
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="no shim")
            return subprocess.CompletedProcess(argv, 0, stdout="ready\tnative-shim-1\n", stderr="")
        if "workflow_verdict" in joined:
            return subprocess.CompletedProcess(argv, 0, stdout=f"{verdict}\n", stderr="")
        raise AssertionError(f"unexpected runner invocation: {joined}")

    return run


class PolicyBackendTest(unittest.TestCase):
    def test_native_mode_loads_shim_and_policy_without_rlm(self) -> None:
        calls = []
        fake = make_runner()

        def capturing(argv, **kwargs):
            calls.append([str(part) for part in argv])
            return fake(argv, **kwargs)

        backend = PolicyBackend(
            mode="native",
            plugin_root=PLUGIN_ROOT,
            runner=capturing,
        )

        self.assertEqual(
            backend.status(),
            {"status": "ready", "backend": "native", "version": "native-shim-1"},
        )
        backend.evaluate({"op": "work"})
        joined = " ".join(calls[-1])
        self.assertIn("zara_coding_workflow_shim.pl", joined)
        self.assertIn("zara_coding_workflow.pl", joined)
        self.assertNotIn("rlm.pl", joined)

    def test_rlm_mode_loads_canonical_checkout_modules(self) -> None:
        checkout = Path("/tmp/opencode/fake-rlm-checkout")
        calls = []
        fake = make_runner()

        def capturing(argv, **kwargs):
            calls.append([str(part) for part in argv])
            return fake(argv, **kwargs)

        backend = PolicyBackend(
            mode="rlm",
            checkout=checkout,
            plugin_root=PLUGIN_ROOT,
            runner=capturing,
        )

        self.assertEqual(
            backend.status(),
            {"status": "ready", "backend": "rlm", "version": "test-rlm"},
        )
        backend.evaluate({"op": "work"})
        joined = " ".join(calls[-1])
        self.assertIn(str(checkout / "prolog" / "rlm.pl"), joined)
        self.assertIn("zara_coding_workflow.pl", joined)
        self.assertNotIn("zara_coding_workflow_shim.pl", joined)

    def test_rlm_mode_without_checkout_is_unavailable(self) -> None:
        backend = PolicyBackend(mode="rlm", plugin_root=PLUGIN_ROOT, runner=make_runner())
        self.assertEqual(
            backend.status(),
            {"status": "unavailable", "reason": "prolog-rlm-checkout-not-configured"},
        )

    def test_rlm_mode_with_unready_checkout_is_unavailable(self) -> None:
        backend = PolicyBackend(
            mode="rlm",
            checkout=Path("/tmp/opencode/fake-rlm-checkout"),
            plugin_root=PLUGIN_ROOT,
            runner=make_runner(rlm_ready=False),
        )
        self.assertEqual(
            backend.status(),
            {"status": "unavailable", "reason": "prolog-rlm-not-ready"},
        )

    def test_auto_mode_falls_back_to_native_when_rlm_unavailable(self) -> None:
        backend = PolicyBackend(
            mode="auto",
            checkout=Path("/tmp/opencode/fake-rlm-checkout"),
            plugin_root=PLUGIN_ROOT,
            runner=make_runner(rlm_ready=False),
        )
        self.assertEqual(
            backend.status(),
            {"status": "ready", "backend": "native", "version": "native-shim-1"},
        )

    def test_auto_mode_prefers_ready_canonical_rlm(self) -> None:
        backend = PolicyBackend(
            mode="auto",
            checkout=Path("/tmp/opencode/fake-rlm-checkout"),
            plugin_root=PLUGIN_ROOT,
            runner=make_runner(),
        )
        self.assertEqual(
            backend.status(),
            {"status": "ready", "backend": "rlm", "version": "test-rlm"},
        )

    def test_auto_mode_without_checkout_uses_native(self) -> None:
        backend = PolicyBackend(mode="auto", plugin_root=PLUGIN_ROOT, runner=make_runner())
        self.assertEqual(
            backend.status(),
            {"status": "ready", "backend": "native", "version": "native-shim-1"},
        )

    def test_invalid_mode_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            PolicyBackend(mode="yolo", plugin_root=PLUGIN_ROOT, runner=make_runner())

    def test_evaluate_returns_parsed_verdict(self) -> None:
        backend = PolicyBackend(mode="native", plugin_root=PLUGIN_ROOT, runner=make_runner())
        verdict = backend.evaluate({"op": "work", "worktree_role": "primary"})
        self.assertEqual(verdict, {"decision": "deny", "reasons": ["worktree-required"], "plan": {}})

    def test_evaluate_fails_closed_on_malformed_output(self) -> None:
        backend = PolicyBackend(
            mode="native",
            plugin_root=PLUGIN_ROOT,
            runner=make_runner(verdict="not json at all"),
        )
        with self.assertRaises(CodingError):
            backend.evaluate({"op": "work"})

    def test_evaluate_fails_closed_on_invalid_decision(self) -> None:
        bad = json.dumps({"decision": "maybe", "reasons": [], "plan": {}})
        backend = PolicyBackend(mode="native", plugin_root=PLUGIN_ROOT, runner=make_runner(verdict=bad))
        with self.assertRaises(CodingError):
            backend.evaluate({"op": "work"})

    def test_evaluate_fails_closed_on_oversized_reasons(self) -> None:
        bad = json.dumps({"decision": "deny", "reasons": [f"r{index}" for index in range(17)], "plan": {}})
        backend = PolicyBackend(mode="native", plugin_root=PLUGIN_ROOT, runner=make_runner(verdict=bad))
        with self.assertRaises(CodingError):
            backend.evaluate({"op": "work"})

    def test_evaluate_rejects_unbounded_context(self) -> None:
        backend = PolicyBackend(mode="native", plugin_root=PLUGIN_ROOT, runner=make_runner())
        with self.assertRaises(CodingError):
            backend.evaluate({"op": "work", "blob": "x" * 100_000})

    def test_rlm_probe_shares_canonical_bridge_semantics(self) -> None:
        backend = PolicyBackend(
            mode="rlm",
            checkout=Path("/tmp/opencode/fake-rlm-checkout"),
            plugin_root=PLUGIN_ROOT,
            runner=make_runner(),
        )
        probe = PrologRLMBridge(Path("/tmp/opencode/fake-rlm-checkout"), runner=make_runner())
        self.assertEqual(backend.status()["version"], probe.status()["version"])


if __name__ == "__main__":
    unittest.main()
