"""Slash-command parser regression tests (argument handling)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / ".github" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from slash_command_handler import parse_slash_command


class TestSlashParserArguments(unittest.TestCase):
    def test_revoke_with_explicit_user(self) -> None:
        self.assertEqual(parse_slash_command("/revoke-ci-user @some-user"), ("revoke-ci-user", "some-user"))

    def test_command_case_insensitive(self) -> None:
        self.assertEqual(parse_slash_command("/APPROVE-CI"), ("approve-ci", None))

    def test_quoted_command_ignored(self) -> None:
        self.assertIsNone(parse_slash_command("> /approve-ci"))

    def test_last_command_wins(self) -> None:
        self.assertEqual(
            parse_slash_command("/rerun-ci\n/approve-ci-once"),
            ("approve-ci-once", None),
        )
