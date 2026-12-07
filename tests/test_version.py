"""The SDK version has one source and every place that reports it agrees."""

from __future__ import annotations

import importlib.metadata
import re
import unittest

import httpx

import brainengine
from brainengine import BrainEngine
from brainengine._version import __version__


class VersionTests(unittest.TestCase):
    def test_single_version_everywhere(self) -> None:
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")
        self.assertEqual(brainengine.__version__, __version__)
        self.assertEqual(importlib.metadata.version("brainengine-sdk"), __version__)

    def test_user_agent_reports_the_version(self) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.headers["User-Agent"])
            return httpx.Response(200, json={"status": "ok"})

        with BrainEngine(public=True, transport=httpx.MockTransport(handler)) as brain:
            brain.health()
        self.assertEqual(seen, [f"brainengine-sdk-python/{__version__}"])

    def test_changelog_has_an_entry_for_this_version(self) -> None:
        with open("CHANGELOG.md", encoding="utf-8") as fh:
            changelog = fh.read()
        self.assertTrue(re.search(rf"^## \[{re.escape(__version__)}\]", changelog, re.MULTILINE))


if __name__ == "__main__":
    unittest.main()
