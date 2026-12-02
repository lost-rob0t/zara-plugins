from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from typing import Callable

from .domain import CodingError, PrologRLMBridge


Runner = Callable[..., subprocess.CompletedProcess[str]]

MODES = ("auto", "rlm", "native")
EVALUATE_GOAL = (
    "read_string(user_input,_,S),"
    "atom_json_dict(S,C,[]),"
    "zara_coding_workflow:workflow_verdict(C,V),"
    "json_write_dict(current_output,V,[width(0)]),nl"
)
SHIM_VERSION_GOAL = (
    "zara_coding_workflow_shim:shim_ready,"
    "zara_coding_workflow_shim:shim_version(V),"
    "format('ready\\t~w~n',[V]),halt"
)
MAX_CONTEXT_CHARS = 65536
MAX_OUTPUT_CHARS = 65536
MAX_REASONS = 16
MAX_REASON_CHARS = 256
MAX_PLAN_KEYS = 8
MAX_PLAN_LIST_ITEMS = 16
RLM_FACADE = Path("prolog") / "rlm.pl"


class PolicyBackend:
    def __init__(
        self,
        *,
        executable: str = "swipl",
        checkout: Path | None = None,
        mode: str = "auto",
        plugin_root: Path,
        timeout_seconds: float = 5.0,
        runner: Runner | None = None,
    ) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of: {', '.join(MODES)}")
        if not isinstance(executable, str) or not executable or executable != executable.strip():
            raise ValueError("executable must be a non-empty clean string")
        if any(ord(character) < 32 or ord(character) == 127 for character in executable):
            raise ValueError("executable must be a non-empty clean string")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be a finite positive number")
        if checkout is not None and not isinstance(checkout, Path):
            raise ValueError("checkout must be a Path when provided")
        self.executable = executable
        self.mode = mode
        self.checkout = checkout
        self.timeout_seconds = float(timeout_seconds)
        self._plugin_root = Path(plugin_root)
        self._policy_kb = self._plugin_root / "prolog" / "zara_coding_workflow.pl"
        self._shim = self._plugin_root / "prolog" / "zara_coding_workflow_shim.pl"
        self._bridge = (
            PrologRLMBridge(
                checkout,
                executable=executable,
                timeout_seconds=timeout_seconds,
                runner=runner,
            )
            if checkout is not None
            else None
        )
        self._runner = runner or subprocess.run
        self._validate_sources = runner is None
        self._resolved: dict[str, str] | None = None

    def status(self) -> dict[str, str]:
        try:
            environment = self._resolve()
        except CodingError as error:
            return {"status": "unavailable", "reason": str(error)}
        return {
            "status": "ready",
            "backend": environment["kind"],
            "version": environment["version"],
        }

    def evaluate(self, context: dict[str, object]) -> dict[str, object]:
        environment = self._resolve()
        wire = json.dumps(context, separators=(",", ":"), sort_keys=True)
        if len(wire) > MAX_CONTEXT_CHARS:
            raise CodingError(f"workflow context exceeds {MAX_CONTEXT_CHARS} character limit")
        argv = self._evaluate_argv(environment)
        try:
            result = self._runner(
                argv,
                check=True,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                shell=False,
                input=wire,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as exc:
            raise CodingError("workflow policy evaluation failed") from exc
        return _validate_verdict(_last_output(result.stdout))

    def _resolve(self) -> dict[str, str]:
        if self._resolved is not None:
            return self._resolved
        if self.mode in ("rlm", "auto"):
            canonical = self._resolve_rlm()
            if canonical is not None:
                self._resolved = canonical
                return self._resolved
            if self.mode == "rlm":
                raise CodingError("prolog-rlm-not-ready")
        native = self._resolve_native()
        self._resolved = native
        return self._resolved

    def _resolve_rlm(self) -> dict[str, str] | None:
        if self._bridge is None:
            if self.mode == "rlm":
                raise CodingError("prolog-rlm-checkout-not-configured")
            return None
        status = self._bridge.status()
        if status["status"] != "ready":
            if self.mode == "rlm":
                raise CodingError("prolog-rlm-not-ready")
            return None
        return {"kind": "rlm", "version": status["version"]}

    def _resolve_native(self) -> dict[str, str]:
        if self._validate_sources and not self._shim.is_file():
            raise CodingError("native policy shim is missing")
        argv = [
            self.executable,
            "-q",
            "-f",
            "none",
            "-s",
            str(self._shim),
            "-g",
            SHIM_VERSION_GOAL,
            "-t",
            "halt",
        ]
        try:
            result = self._runner(
                argv,
                check=True,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                shell=False,
            )
        except FileNotFoundError as exc:
            raise CodingError("swipl-executable-not-found") from exc
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise CodingError("policy-backend-not-ready") from exc
        line = _last_output(result.stdout)
        prefix = "ready\t"
        if not line.startswith(prefix) or not line[len(prefix):].strip():
            raise CodingError("policy-backend-not-ready")
        return {"kind": "native", "version": line[len(prefix):].strip()}

    def _evaluate_argv(self, environment: dict[str, str]) -> list[str]:
        if self._validate_sources and not self._policy_kb.is_file():
            raise CodingError("workflow policy module is missing")
        argv = [self.executable, "-q", "-f", "none"]
        if environment["kind"] == "rlm":
            argv.extend(["-s", str(self.checkout / RLM_FACADE)])
        else:
            argv.extend(["-s", str(self._shim)])
        argv.extend(["-s", str(self._policy_kb), "-g", EVALUATE_GOAL, "-t", "halt"])
        return argv


def _last_output(stdout: str) -> str:
    lines = [line for line in stdout.splitlines() if line.strip()]
    if not lines:
        raise CodingError("workflow policy returned no output")
    line = lines[-1].strip()
    if len(line) > MAX_OUTPUT_CHARS:
        raise CodingError("workflow policy output exceeds size limit")
    return line


def _validate_verdict(line: str) -> dict[str, object]:
    try:
        payload = json.loads(line)
    except json.JSONDecodeError as exc:
        raise CodingError("workflow policy returned malformed verdict") from exc
    if not isinstance(payload, dict) or payload.get("decision") not in {"allow", "deny"}:
        raise CodingError("workflow policy returned an invalid verdict")
    reasons = payload.get("reasons")
    if (
        not isinstance(reasons, list)
        or len(reasons) > MAX_REASONS
        or any(
            not isinstance(reason, str)
            or not reason
            or len(reason) > MAX_REASON_CHARS
            or reason != reason.strip()
            for reason in reasons
        )
    ):
        raise CodingError("workflow policy returned invalid reasons")
    plan = payload.get("plan")
    if not isinstance(plan, dict) or len(plan) > MAX_PLAN_KEYS:
        raise CodingError("workflow policy returned an invalid plan")
    for key, value in plan.items():
        if not isinstance(key, str) or len(key) > MAX_REASON_CHARS:
            raise CodingError("workflow policy returned an invalid plan key")
        _validate_plan_value(value)
    return {"decision": payload["decision"], "reasons": reasons, "plan": plan}


def _validate_plan_value(value: object) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, str):
        if not value or len(value) > MAX_REASON_CHARS:
            raise CodingError("workflow policy returned an invalid plan value")
        return
    if isinstance(value, list):
        if len(value) > MAX_PLAN_LIST_ITEMS or any(not isinstance(item, str) or not item for item in value):
            raise CodingError("workflow policy returned an invalid plan list")
        return
    if isinstance(value, dict):
        if len(value) > MAX_PLAN_KEYS:
            raise CodingError("workflow policy returned an invalid plan object")
        for inner_key, inner_value in value.items():
            if not isinstance(inner_key, str) or not isinstance(inner_value, str):
                raise CodingError("workflow policy returned an invalid plan object")
            if len(inner_value) > MAX_REASON_CHARS:
                raise CodingError("workflow policy returned an invalid plan object")
        return
    raise CodingError("workflow policy returned an unsupported plan value")
