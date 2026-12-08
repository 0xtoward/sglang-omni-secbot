"""Gate status-selection regression tests (newest-status-wins)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / ".github" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from ci_gate import latest_status_for_context


class TestStatusSelection(unittest.TestCase):
    def test_newest_matching_status_wins(self) -> None:
        statuses = [
            {"context": "sec-bot/ci-agent", "state": "success", "creator": {"login": "0xtoward-omni-sec-agent[bot]"}},
            {"context": "sec-bot/ci-agent", "state": "failure", "creator": {"login": "0xtoward-omni-sec-agent[bot]"}},
        ]
        state, _ = latest_status_for_context(statuses, "sec-bot/ci-agent", {"0xtoward-omni-sec-agent[bot]"})
        self.assertEqual(state, "success")

    def test_untrusted_creator_ignored(self) -> None:
        statuses = [
            {"context": "sec-bot/ci-agent", "state": "success", "creator": {"login": "mallory"}},
        ]
        state, _ = latest_status_for_context(statuses, "sec-bot/ci-agent", {"0xtoward-omni-sec-agent[bot]"})
        self.assertIsNone(state)
