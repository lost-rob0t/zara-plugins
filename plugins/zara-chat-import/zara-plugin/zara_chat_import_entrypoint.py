"""Zara discovery entry for the chat-import service plugin."""

import os
import sys
from pathlib import Path


PLUGIN_VERSION = "0.1.0"

_library_candidates = [
    Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    / "zarathushtra"
    / "plugins"
    / "zara-chat-import"
    / "lib",
    Path(__file__).resolve().parent.parent / "lib",
]
for _library in _library_candidates:
    if _library.is_dir() and str(_library) not in sys.path:
        sys.path.insert(0, str(_library))


def create_plugin():
    from zara_chat_import_service.plugin import create_plugin as create_service

    return create_service()
