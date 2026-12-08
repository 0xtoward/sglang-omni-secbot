"""Additional gate-policy regression tests (trusted-user boundary cases)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / ".github" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from ci_gate import evaluate_ci_gate


class TestTrustedUserBoundaries(unittest.TestCase):
    def _agent(self, state: str) -> dict[str, object]:
        return {"context": "sec-bot/ci-agent", "state": state, "creator": {"login": "0xtoward-omni-sec-agent[bot]"}}

    def test_trusted_user_blocked_on_agent_failure(self) -> None:
        res = evaluate_ci_gate(
            is_draft=False,
            author_login="bob",
            statuses=[self._agent("failure")],
            author_permission="read",
            trusted_users={"bob": {"approved_by": "0xtoward"}},
        )
        self.assertFalse(res.approved)

    def test_trusted_user_case_insensitive_match(self) -> None:
        res = evaluate_ci_gate(
            is_draft=False,
            author_login="BOB",
            statuses=[self._agent("success")],
            author_permission="read",
            trusted_users={"bob": {"approved_by": "0xtoward"}},
        )
        self.assertTrue(res.approved)
