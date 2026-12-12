"""Static guarantees: the plugin never touches the network or chromadb."""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]

NETWORK_MODULES = {
    "socket",
    "ssl",
    "select",
    "selectors",
    "asyncio",
    "urllib",
    "urllib.request",
    "urllib.parse",
    "http",
    "http.client",
    "ftplib",
    "telnetlib",
    "smtplib",
    "poplib",
    "imaplib",
    "nntplib",
    "xmpp",
    "xmlrpc",
    "xmlrpc.client",
    "webbrowser",
    "requests",
    "httpx",
    "aiohttp",
    "http.server",
    "socketserver",
    "asyncore",
    "asynchat",
}

BANNED_MODULES = {
    "chromadb",
    "urllib3",
}


class NoNetworkTest(unittest.TestCase):
    def test_every_plugin_source_file_exists(self):
        sources = sorted(PLUGIN_ROOT.rglob("*.py"))
        self.assertGreaterEqual(len(sources), 8)

    def test_no_network_imports_anywhere_in_the_plugin(self):
        offenders = []
        for path in sorted(PLUGIN_ROOT.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                for name in names:
                    root = name.split(".")[0]
                    if name in NETWORK_MODULES or root in NETWORK_MODULES or root in BANNED_MODULES:
                        offenders.append(f"{path.name}: import {name}")
        self.assertEqual(offenders, [])

    def test_no_socket_level_calls_anywhere_in_the_plugin(self):
        offenders = []
        for path in sorted(PLUGIN_ROOT.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    target = node.func
                    parts = []
                    while isinstance(target, ast.Attribute):
                        parts.append(target.attr)
                        target = target.value
                    if isinstance(target, ast.Name):
                        parts.append(target.id)
                    joined = ".".join(reversed(parts))
                    if joined in {
                        "socket.socket",
                        "socket.create_connection",
                        "urllib.request.urlopen",
                        "http.client.HTTPConnection",
                        "http.client.HTTPSConnection",
                    }:
                        offenders.append(f"{path.name}: {joined}()")
        self.assertEqual(offenders, [])

    def test_memory_writes_go_through_the_bridge_seam_only(self):
        bridge = (PLUGIN_ROOT / "lib" / "zara_chat_import_service" / "bridge.py")
        source = bridge.read_text(encoding="utf-8")
        self.assertIn("zara.memory", source)
        for path in (PLUGIN_ROOT / "lib" / "zara_chat_import_service").glob("*.py"):
            if path.name == "bridge.py":
                continue
            body = path.read_text(encoding="utf-8")
            self.assertNotIn("zara.memory", body, path.name)
            self.assertNotIn("chroma", body.lower(), path.name)


if __name__ == "__main__":
    unittest.main()
