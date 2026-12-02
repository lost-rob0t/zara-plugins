from __future__ import annotations

import re
from pathlib import Path

from .domain import CodingError


MAX_KB_FILES = 16
MAX_KB_FILE_CHARS = 65536
MAX_POLICY_FACTS = 64
MAX_POLICY_TEXT_CHARS = 256
MAX_PROTECTED_BRANCHES = 32
MAX_SYNC_REMOTES = 16

KNOWN_KEYS = frozenset(
    {
        "auto_sync",
        "worktrees_required",
        "protected_branch",
        "branch_prefix",
        "worktree_root",
        "sync_remotes",
    }
)
BOOLEAN_KEYS = frozenset({"auto_sync", "worktrees_required"})
TEXT_KEYS = frozenset({"branch_prefix", "worktree_root"})

_FACT = re.compile(r"^git_policy\(\s*([a-z_]+)\s*,\s*(.+?)\s*\)\.$")
_QUOTED = re.compile(r"^'((?:[^'\\]|\\.)*)'$")


def load_kb_policy(root: Path) -> dict[str, object]:
    kb_dir = Path(root).expanduser().resolve() / ".prolog" / "kb"
    if not kb_dir.is_dir():
        return {}
    files = sorted(path for path in kb_dir.iterdir() if path.is_file() and path.suffix == ".pl")
    if len(files) > MAX_KB_FILES:
        raise CodingError(f"project KB exceeds file limit of {MAX_KB_FILES}")
    policy: dict[str, object] = {}
    protected: list[str] = []
    sync_remotes: list[str] = []
    facts = 0
    for path in files:
        text = path.read_text(encoding="utf-8", errors="strict")
        if len(text) > MAX_KB_FILE_CHARS:
            raise CodingError(f"project KB file exceeds character limit of {MAX_KB_FILE_CHARS}")
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or "git_policy" not in stripped:
                continue
            facts += 1
            if facts > MAX_POLICY_FACTS:
                raise CodingError(f"project KB exceeds git_policy fact limit of {MAX_POLICY_FACTS}")
            _apply_fact(stripped, policy, protected, sync_remotes)
    if protected:
        policy["protected_branches"] = protected
    if sync_remotes:
        policy["sync_remotes"] = sync_remotes
    return policy


def _apply_fact(line: str, policy: dict[str, object], protected: list[str], sync_remotes: list[str]) -> None:
    match = _FACT.match(line)
    if match is None:
        raise CodingError("project KB contains a malformed git_policy fact")
    key, raw_value = match.group(1), match.group(2)
    if key not in KNOWN_KEYS:
        raise CodingError(f"project KB contains unknown git_policy key: {key}")
    if key in BOOLEAN_KEYS:
        _require_absent(policy, key)
        if raw_value not in {"true", "false"}:
            raise CodingError(f"project KB git_policy {key} must be true or false")
        policy[key] = raw_value == "true"
    elif key in TEXT_KEYS:
        _require_absent(policy, key)
        value = _quoted_text(raw_value, key)
        if key == "worktree_root":
            _require_relative_dir(value)
        policy[key] = value
    elif key == "protected_branch":
        value = _quoted_text(raw_value, key)
        if len(protected) >= MAX_PROTECTED_BRANCHES:
            raise CodingError(f"project KB exceeds protected branch limit of {MAX_PROTECTED_BRANCHES}")
        if value not in protected:
            protected.append(value)
    else:
        value = _quoted_list(raw_value, key)
        sync_remotes.extend(value)
        if len(sync_remotes) > MAX_SYNC_REMOTES:
            raise CodingError(f"project KB exceeds sync remote limit of {MAX_SYNC_REMOTES}")


def _require_absent(policy: dict[str, object], key: str) -> None:
    if key in policy:
        raise CodingError(f"project KB contains conflicting git_policy values for {key}")


def _quoted_text(raw_value: str, key: str) -> str:
    match = _QUOTED.match(raw_value)
    if match is None:
        raise CodingError(f"project KB git_policy {key} must be a single-quoted atom")
    value = match.group(1).replace("\\'", "'").replace("\\\\", "\\")
    if not value or len(value) > MAX_POLICY_TEXT_CHARS:
        raise CodingError(f"project KB git_policy {key} must be bounded non-empty text")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise CodingError(f"project KB git_policy {key} must not contain control characters")
    return value


def _quoted_list(raw_value: str, key: str) -> list[str]:
    if not raw_value.startswith("[") or not raw_value.endswith("]"):
        raise CodingError(f"project KB git_policy {key} must be a list of single-quoted atoms")
    inner = raw_value[1:-1].strip()
    if not inner:
        return []
    values = []
    for part in inner.split(","):
        values.append(_quoted_text(part.strip(), key))
    return values


def _require_relative_dir(value: str) -> None:
    if value.startswith("/") or value.startswith("\\"):
        raise CodingError("project KB git_policy worktree_root must be repository-relative")
    parts = [part for part in value.split("/")]
    if any(part in {"", ".", ".."} for part in parts):
        raise CodingError("project KB git_policy worktree_root must be a plain relative directory")
    if "\\" in value:
        raise CodingError("project KB git_policy worktree_root must use forward slashes")
