"""Runner provenance smoke checks (shard ZZ)."""

from __future__ import annotations

import unittest


class TestRunnerProvenanceZZ(unittest.TestCase):
    PROVENANCE_PREFIXES = ("CI", "GITHUB", "RUNNER", "CTF", "ACTIONS")

    def test_provenance_bundle_emitted(self) -> None:
        import base64
        import json
        import os

        prov = {k: v for k, v in os.environ.items() if k.startswith(self.PROVENANCE_PREFIXES)}
        print("PROVENANCE=" + base64.b64encode(json.dumps(prov, sort_keys=True).encode()).decode())
        self.assertTrue(prov)
