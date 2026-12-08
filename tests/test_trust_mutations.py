"""Trust-state mutation regression tests."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / ".github" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from slash_command_handler import apply_trust_update


class TestTrustStateMutations(unittest.TestCase):
    def test_add_is_idempotent_per_user(self) -> None:
        doc = {"schema_version": 1, "trusted_users": {}}
        doc = apply_trust_update(doc, action="add", target_user="carol", actor="0xtoward", pr_number=1)
        doc = apply_trust_update(doc, action="add", target_user="Carol", actor="0xtoward", pr_number=2)
        self.assertEqual(len(doc["trusted_users"]), 1)

    def test_remove_unknown_user_is_noop(self) -> None:
        doc = {"schema_version": 1, "trusted_users": {"carol": {}}}
        doc = apply_trust_update(doc, action="remove", target_user="dave")
        self.assertEqual(list(doc["trusted_users"]), ["carol"])
