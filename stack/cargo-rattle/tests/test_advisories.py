# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `cargo rattle advisories`: the lock file checked against the
advisory list that ships with the tool, and the refusals of a malformed list.
No test opens a connection: the command reads local files only.

Run: python3 -m unittest discover -s tests -v
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import _cwd, cargo_rattle, run_cargo_rattle


class AdvisoryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.prog = self.dir / "prog"
        self.prog.mkdir()
        self.advisories = self.dir / "advisories.json"

    def write_lock(self, *packages):
        """A lock file of (name, version) pairs, as `lock` would write it."""
        lock = {"format_version": 1, "requires": {},
                "packages": [{"name": name, "version": version,
                              "source": {"kind": "url",
                                         "url": "https://example.org/%s-%s.zip"
                                                % (name, version),
                                         "sha256": "0" * 64},
                              "requires": {}}
                             for name, version in packages]}
        (self.prog / "Rattle.lock.json").write_text(
            json.dumps(lock, indent=2) + "\n", encoding="utf-8")

    def write_advisories(self, *entries):
        self.advisories.write_text(
            json.dumps({"format_version": 1, "advisories": list(entries)}, indent=2)
            + "\n", encoding="utf-8")

    def run_advisories(self):
        with mock.patch.object(cargo_rattle, "_advisories_path",
                               return_value=self.advisories), _cwd(self.prog):
            return run_cargo_rattle("advisories")

    def test_a_known_vulnerability_in_the_lock_exits_nonzero(self):
        self.write_lock(("core", "1.2.0"), ("http", "0.9.0"))
        self.write_advisories({"package": "core", "affected": ["1.0.0", "1.2.0"],
                               "fixed": "1.2.3",
                               "description": "the parser overflows on long input"})
        code, out, err = self.run_advisories()
        self.assertEqual(code, 1, err)
        self.assertIn("core 1.2.0: the parser overflows on long input "
                      "(fixed in 1.2.3)", out)
        self.assertIn("1 of 2 package(s) in Rattle.lock.json has a known "
                      "vulnerability", out)
        self.assertNotIn("http 0.9.0", out)

    def test_a_version_the_advisory_does_not_name_is_not_a_match(self):
        self.write_lock(("core", "1.2.3"))
        self.write_advisories({"package": "core", "affected": ["1.2.0"],
                               "fixed": "1.2.3",
                               "description": "the parser overflows on long input"})
        code, out, err = self.run_advisories()
        self.assertEqual(code, 0, err)
        self.assertIn("no known vulnerabilities", out)

    def test_no_match_says_so_and_exits_zero(self):
        self.write_lock(("http", "0.9.0"))
        self.write_advisories({"package": "core", "affected": ["1.2.0"],
                               "fixed": "1.2.3",
                               "description": "the parser overflows on long input"})
        code, out, err = self.run_advisories()
        self.assertEqual(code, 0, err)
        self.assertIn("no known vulnerabilities in the 1 package(s) of "
                      "Rattle.lock.json", out)

    def test_no_lock_file_is_a_refusal_naming_the_command_to_run(self):
        code, out, err = self.run_advisories()
        self.assertEqual(code, 1)
        self.assertIn("cargo rattle lock", err)

    def test_a_malformed_advisory_entry_is_a_refusal(self):
        self.write_lock(("core", "1.2.0"))
        self.write_advisories({"package": "core", "affected": ["1.2"],
                               "fixed": "1.2.3",
                               "description": "the parser overflows on long input"})
        code, out, err = self.run_advisories()
        self.assertEqual(code, 1)
        self.assertIn("core", err)
        self.assertIn("affected", err)


if __name__ == "__main__":
    unittest.main()