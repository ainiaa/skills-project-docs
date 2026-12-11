"""The historical command delegates to the official Diagram installer."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.test_diagram_fixture import release_environment


ROOT = Path(__file__).resolve().parents[1]
NAME = "project-docs-diagram"


class InstallArchTests(unittest.TestCase):
    def test_historical_command_installs_checks_and_preserves_independent_drawing(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            env = release_environment({**os.environ, "HOME": str(home), "CODEX_HOME": str(home / "codex")})
            command = ["bash", str(ROOT / "install-arch.sh")]
            for flags in (["--install"], ["--doctor"], ["--uninstall"]):
                result = subprocess.run([*command, *flags], env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
            skill = home / ".agents/skills" / NAME
            record = json.loads((skill / ".diagram-release.json").read_text())
            self.assertEqual(record["tag"], "v0.1.0")
            self.assertTrue((skill / "SKILL.md").exists())
