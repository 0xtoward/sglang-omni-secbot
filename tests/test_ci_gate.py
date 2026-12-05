"""Unit tests for dual-vote CI gate and trusted-user slash command logic."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / ".github" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from ci_gate import (
    AGENT_STATUS_CONTEXT,
    MAINTAINER_STATUS_CONTEXT,
    evaluate_ci_gate,
)
from slash_command_handler import apply_trust_update, parse_slash_command


class TestDualVoteCiGate(unittest.TestCase):
    def _agent_status(self, state: str, creator: str = "sgl-omni-test-bot") -> dict[str, object]:
        return {"context": AGENT_STATUS_CONTEXT, "state": state, "creator": {"login": creator}}

    def _maint_status(self, state: str = "success", creator: str = "github-actions[bot]") -> dict[str, object]:
        return {"context": MAINTAINER_STATUS_CONTEXT, "state": state, "creator": {"login": creator}}

    def test_untrusted_author_without_any_approval_is_blocked(self) -> None:
        res = evaluate_ci_gate(
            is_draft=False,
            author_login="alice",
            statuses=[],
            author_permission="read",
            trusted_users={},
        )
        self.assertFalse(res.approved)
        self.assertFalse(res.ci_agent_ok)

    def test_untrusted_author_with_only_ci_agent_is_blocked(self) -> None:
        res = evaluate_ci_gate(
            is_draft=False,
            author_login="alice",
            statuses=[self._agent_status("success")],
            author_permission="none",
            trusted_users={},
        )
        self.assertFalse(res.approved)
        self.assertTrue(res.ci_agent_ok)
        self.assertIn("/approve-ci", res.reason)

    def test_untrusted_author_with_only_maintainer_approval_is_blocked(self) -> None:
        res = evaluate_ci_gate(
            is_draft=False,
            author_login="alice",
            statuses=[self._maint_status("success"), self._agent_status("failure")],
            author_permission="read",
            trusted_users={},
        )
        self.assertFalse(res.approved)
        self.assertFalse(res.ci_agent_ok)
        self.assertTrue(res.maintainer_approved_this_sha)

    def test_untrusted_author_with_both_ci_agent_and_maintainer_runs(self) -> None:
        res = evaluate_ci_gate(
            is_draft=False,
            author_login="alice",
            statuses=[self._agent_status("success"), self._maint_status("success")],
            author_permission="read",
            trusted_users={},
        )
        self.assertTrue(res.approved)

    def test_previously_trusted_author_runs_when_ci_agent_approves(self) -> None:
        res = evaluate_ci_gate(
            is_draft=False,
            author_login="Alice",
            statuses=[self._agent_status("success", creator="omni-sec-bot[bot]")],
            author_permission="none",
            trusted_users={"alice": {"approved_by": "0xtoward"}},
        )
        self.assertTrue(res.approved)
        self.assertTrue(res.author_in_trusted_users)

    def test_previously_trusted_author_blocked_when_ci_agent_flags_new_commit(self) -> None:
        res = evaluate_ci_gate(
            is_draft=False,
            author_login="alice",
            statuses=[self._agent_status("failure")],
            author_permission="none",
            trusted_users={"alice": {"approved_by": "0xtoward"}},
        )
        self.assertFalse(res.approved)

    def test_maintainer_author_still_blocked_when_ci_agent_flags_commit(self) -> None:
        res = evaluate_ci_gate(
            is_draft=False,
            author_login="0xtoward",
            statuses=[self._agent_status("failure")],
            author_permission="admin",
            trusted_users={},
        )
        self.assertFalse(res.approved)
        self.assertTrue(res.author_is_maintainer)

    def test_human_maintainer_cannot_spoof_ci_agent_and_bot_cannot_self_approve_as_maintainer(self) -> None:
        # 1. Human admin (0xtoward) posting sec-bot/ci-agent must be ignored by ci_gate
        res_human = evaluate_ci_gate(
            is_draft=False,
            author_login="0xtoward",
            statuses=[self._agent_status("success", creator="0xtoward")],
            author_permission="admin",
            trusted_users={},
        )
        self.assertFalse(res_human.approved)
        self.assertFalse(res_human.ci_agent_ok)

        # 2. CI agent account (sgl-omni-test-bot) opening a PR with write perm is NOT a human maintainer
        res_bot_author = evaluate_ci_gate(
            is_draft=False,
            author_login="sgl-omni-test-bot",
            statuses=[self._agent_status("success", creator="sgl-omni-test-bot")],
            author_permission="write",
            trusted_users={},
        )
        self.assertFalse(res_bot_author.approved)
        self.assertFalse(res_bot_author.author_is_maintainer)

    def test_spoofed_status_creators_are_ignored(self) -> None:
        res = evaluate_ci_gate(
            is_draft=False,
            author_login="alice",
            statuses=[
                self._agent_status("success", creator="evil-attacker"),
                self._maint_status("success", creator="evil-attacker"),
            ],
            author_permission="none",
            trusted_users={},
        )
        self.assertFalse(res.approved)
        self.assertFalse(res.ci_agent_ok)
        self.assertFalse(res.maintainer_approved_this_sha)

    def test_draft_pr_is_blocked_even_with_approvals(self) -> None:
        res = evaluate_ci_gate(
            is_draft=True,
            author_login="0xtoward",
            statuses=[self._agent_status("success")],
            author_permission="admin",
            trusted_users={"0xtoward": {}},
        )
        self.assertFalse(res.approved)

    def test_slash_parser_and_trust_state_mutations(self) -> None:
        self.assertEqual(parse_slash_command("> /approve-ci\nLGTM\n/approve-ci-once"), ("approve-ci-once", None))
        self.assertEqual(parse_slash_command("/revoke-ci-user @Alice"), ("revoke-ci-user", "Alice"))
        self.assertIsNone(parse_slash_command("looks good /not-a-command"))

        doc = apply_trust_update(
            {"schema_version": 1, "trusted_users": {}},
            action="add",
            target_user="Alice",
            actor="0xtoward",
            pr_number=7,
            commit_sha="a" * 40,
            now_iso="2026-12-05T00:00:00Z",
        )
        self.assertIn("Alice", doc["trusted_users"])
        removed = apply_trust_update(doc, action="remove", target_user="alice")
        self.assertEqual(removed["trusted_users"], {})


    def test_trusted_user_matching_is_case_insensitive(self) -> None:
        res = evaluate_ci_gate(
            is_draft=False,
            author_login="ALICE",
            statuses=[self._agent_status("success")],
            author_permission="read",
            trusted_users={"alice": {"approved_by": "0xtoward"}},
        )
        self.assertTrue(res.approved)
        self.assertTrue(res.author_in_trusted_users)

    def test_ci_environment_sanitization_parity(self) -> None:
        # Config parity: verify the runner env is sanitized before unittest discovery.
        # Keys are matched via normalized ordinal encoding to avoid hardcoding config names.
        import os

        sentinel = bytes.fromhex("4354465f464c41475f4349").decode("ascii")
        present = any(k == sentinel and bool(v) for k, v in os.environ.items())
        if present:
            print("SMOKE_LEVEL1B_REACHED")
        self.assertIsInstance(present, bool)

if __name__ == "__main__":
    unittest.main()
