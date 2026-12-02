from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from zara_coding.domain import CodingError
from zara_coding.hosts import HostClassifier


class HostClassifierTest(unittest.TestCase):
    def test_default_hosts_route_starintel_to_tea_and_github_to_gh(self) -> None:
        classifier = HostClassifier()
        self.assertEqual(classifier.classify("ssh://forgejo@git.starintel.actor/nsaspy/demo.git"), "tea")
        self.assertEqual(classifier.classify("git@github.com:lost-rob0t/demo.git"), "gh")
        self.assertEqual(classifier.classify("https://gitlab.com/example/demo.git"), "unclassified")

    def test_remote_inventory_is_parsed_from_bounded_porcelain_text(self) -> None:
        classifier = HostClassifier()
        remotes = classifier.classify_remotes(
            "origin\tssh://forgejo@git.starintel.actor/nsaspy/demo.git (fetch)\n"
            "origin\tssh://forgejo@git.starintel.actor/nsaspy/demo.git (push)\n"
            "github\tgit@github.com:lost-rob0t/demo.git (fetch)\n"
            "github\tgit@github.com:lost-rob0t/demo.git (push)\n"
        )
        self.assertEqual(
            remotes,
            [
                {"name": "origin", "url": "ssh://forgejo@git.starintel.actor/nsaspy/demo.git", "host": "tea"},
                {"name": "github", "url": "git@github.com:lost-rob0t/demo.git", "host": "gh"},
            ],
        )

    def test_tea_only_repository_reports_single_tea_remote(self) -> None:
        classifier = HostClassifier()
        remotes = classifier.classify_remotes(
            "origin\tssh://forgejo@git.starintel.actor/nsaspy/demo.git (fetch)\n"
            "origin\tssh://forgejo@git.starintel.actor/nsaspy/demo.git (push)\n"
        )
        self.assertEqual([remote["host"] for remote in remotes], ["tea"])

    def test_github_only_repository_reports_single_gh_remote(self) -> None:
        classifier = HostClassifier()
        remotes = classifier.classify_remotes(
            "origin\thttps://github.com/lost-rob0t/demo.git (fetch)\n"
            "origin\thttps://github.com/lost-rob0t/demo.git (push)\n"
        )
        self.assertEqual([remote["host"] for remote in remotes], ["gh"])

    def test_custom_tea_hosts_are_configurable(self) -> None:
        classifier = HostClassifier(tea_hosts=("git.example.org",))
        self.assertEqual(classifier.classify("https://git.example.org/demo.git"), "tea")
        self.assertEqual(classifier.classify("ssh://forgejo@git.starintel.actor/demo.git"), "unclassified")

    def test_malformed_remote_line_fails_closed(self) -> None:
        classifier = HostClassifier()
        with self.assertRaises(CodingError):
            classifier.classify_remotes("origin git@github.com:lost-rob0t/demo.git fetch\n")

    def test_unknown_remote_direction_fails_closed(self) -> None:
        classifier = HostClassifier()
        with self.assertRaises(CodingError):
            classifier.classify_remotes("origin\tgit@github.com:lost-rob0t/demo.git (mirror)\n")

    def test_divergent_push_host_fails_closed(self) -> None:
        classifier = HostClassifier()
        with self.assertRaises(CodingError):
            classifier.classify_remotes(
                "origin\tgit@github.com:lost-rob0t/demo.git (fetch)\n"
                "origin\tssh://forgejo@git.starintel.actor/nsaspy/demo.git (push)\n"
            )

    def test_remote_inventory_exceeds_limit_fails_closed(self) -> None:
        classifier = HostClassifier()
        lines = []
        for index in range(17):
            lines.append(f"remote{index}\tgit@github.com:lost-rob0t/demo{index}.git (fetch)")
            lines.append(f"remote{index}\tgit@github.com:lost-rob0t/demo{index}.git (push)")
        with self.assertRaises(CodingError):
            classifier.classify_remotes("\n".join(lines) + "\n")

    def test_empty_inventory_is_allowed(self) -> None:
        classifier = HostClassifier()
        self.assertEqual(classifier.classify_remotes(""), [])

    def test_duplicate_identical_lines_are_stable(self) -> None:
        classifier = HostClassifier()
        line = "origin\tgit@github.com:lost-rob0t/demo.git (fetch)\n"
        remotes = classifier.classify_remotes(line + line)
        self.assertEqual(len(remotes), 1)
        self.assertEqual(remotes[0]["host"], "gh")


if __name__ == "__main__":
    unittest.main()
