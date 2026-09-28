#!/usr/bin/env python3
"""CLI selector validation tests for the reproducible-evidence driver."""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DRIVER = ROOT / "scripts" / "test-reproducible-evidence.sh"


class DriverSelectors(unittest.TestCase):
    def test_non_matrix_selectors_reject_outcome_fault_and_transition(self):
        invalid_args = (
            ("unit", "--case", "corpus", "--outcome", "forced-failure"),
            ("unit", "--case", "corpus", "--outcome", "all"),
            ("unit", "--case", "corpus", "--fault", "before-material-publish"),
            ("unit", "--case", "corpus", "--transition", "T1"),
            ("matrix", "--case", "T1", "--transition", "T99"),
        )
        for args in invalid_args:
            with self.subTest(args=args):
                result = subprocess.run(
                    ("bash", str(DRIVER)) + args,
                    cwd=str(ROOT),
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    check=False,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("selector", result.stderr.lower())

    def test_fault_conflicts_with_all_outcomes(self):
        result = subprocess.run(
            (
                "bash", str(DRIVER), "matrix", "--transition", "T99",
                "--outcome", "all", "--fault", "unused-fault",
            ),
            cwd=str(ROOT),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("fault", result.stderr.lower())


if __name__ == "__main__":
    unittest.main()
