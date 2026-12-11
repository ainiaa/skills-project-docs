"""The suite publishes its own entries and locates Diagram as an upstream Skill."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class DiagramDependencyTests(unittest.TestCase):
    def test_suite_does_not_publish_diagram_or_carry_the_runtime(self):
        self.assertFalse((ROOT / "skills/project-docs-diagram/SKILL.md").exists())
        self.assertFalse((ROOT / "diagram-upstream.json").exists())
        for bundle in (ROOT / "skills").glob("*/.bundle"):
            self.assertFalse((bundle / "scripts/render_native_diagram.py").exists(), str(bundle))
            self.assertFalse((bundle / "skills/project-docs-diagram").exists(), str(bundle))

    def test_project_runtime_resolves_an_independent_install_from_global_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            skill = root / ".agents/skills/project-docs-diagram"
            scripts = skill / ".bundle/scripts"
            scripts.mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: project-docs-diagram\n---\n")
            for name in ("generate_architecture.py", "render_native_diagram.py", "diagram_render_receipt.py", "drawio_quality.py"):
                (scripts / name).write_text("# fixture\n")
            project = root / "project"
            project.mkdir()
            env = {**os.environ, "HOME": str(root), "CODEX_HOME": str(root / "codex")}
            env.pop("PROJECT_DOCS_DIAGRAM_ROOT", None)
            result = subprocess.run([sys.executable, str(ROOT / "scripts/diagram_dependency.py"), "--runtime"],
                                    cwd=project, env=env,
                                    text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(result.stdout.strip()), scripts.resolve())

            local = project / ".agents/skills/project-docs-diagram"
            shutil.copytree(skill, local)
            result = subprocess.run([sys.executable, str(ROOT / "scripts/diagram_dependency.py"), "--runtime"],
                                    cwd=project, env=env, text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(result.stdout.strip()), scripts.resolve())

    def test_runtime_does_not_read_a_parent_repository_skill_across_a_git_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent = root / "parent"
            nested = parent / "nested"
            nested.mkdir(parents=True)
            (nested / ".git").mkdir()
            skill = parent / ".agents/skills/project-docs-diagram"
            scripts = skill / ".bundle/scripts"
            scripts.mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: project-docs-diagram\n---\n")
            for name in ("render_native_diagram.py", "diagram_render_receipt.py"):
                (scripts / name).write_text("# fixture\n")
            env = {**os.environ, "HOME": str(root), "CODEX_HOME": str(root / "codex")}
            env.pop("PROJECT_DOCS_DIAGRAM_ROOT", None)
            result = subprocess.run([sys.executable, str(ROOT / "scripts/diagram_dependency.py"), "--runtime"],
                                    cwd=nested, env=env, text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn("未找到 project-docs-diagram", result.stderr)

    def test_installed_overview_uses_its_host_and_checkout_requires_disambiguation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            codex = root / ".agents/skills"
            opencode = root / "configuration/opencode/skills"
            for host in (codex, opencode):
                skill = host / "project-docs-diagram"
                runtime = skill / ".bundle/scripts"
                runtime.mkdir(parents=True)
                (skill / "SKILL.md").write_text("---\nname: project-docs-diagram\n---\n")
                for name in ("render_native_diagram.py", "diagram_render_receipt.py"):
                    (runtime / name).write_text(f"# {host}\n")
                (host / "project-docs-overview").symlink_to(ROOT / "skills/project-docs-overview", target_is_directory=True)
            env = {**os.environ, "HOME": str(root), "CODEX_HOME": str(root / ".codex"), "XDG_CONFIG_HOME": str(root / "configuration")}
            for key in ("PROJECT_DOCS_DIAGRAM_ROOT", "PROJECT_DOCS_HOST"):
                env.pop(key, None)

            def resolve(path, env):
                return subprocess.run([sys.executable, str(path), "--runtime"], cwd=root, env=env,
                                      capture_output=True, text=True, timeout=15)

            for host in (codex, opencode):
                with self.subTest(host=host):
                    installed = host / "project-docs-overview/.bundle/scripts/diagram_dependency.py"
                    result = resolve(installed, env)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(Path(result.stdout.strip()), host / "project-docs-diagram/.bundle/scripts")
            checkout = ROOT / "scripts/diagram_dependency.py"
            self.assertIn("PROJECT_DOCS_HOST", resolve(checkout, env).stderr)
            result = resolve(checkout, {**env, "PROJECT_DOCS_HOST": "opencode"})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(result.stdout.strip()), opencode / "project-docs-diagram/.bundle/scripts")
            shutil.rmtree(opencode / "project-docs-diagram")
            installed = opencode / "project-docs-overview/.bundle/scripts/diagram_dependency.py"
            result = resolve(installed, env)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("opencode", result.stderr)

    def test_shared_checkout_compares_live_runtimes_with_the_same_release_record(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            codex = home / ".agents/skills/project-docs-diagram"
            opencode = home / ".config/opencode/skills/project-docs-diagram"
            runtime = codex / ".bundle/scripts"
            runtime.mkdir(parents=True)
            (codex / "SKILL.md").write_text("---\nname: project-docs-diagram\n---\n")
            (codex / ".diagram-release.json").write_text(json.dumps({"commit": "a" * 40, "fingerprint": "b" * 64}))
            for name in ("render_native_diagram.py", "diagram_render_receipt.py"):
                (runtime / name).write_text("# official fixture\n")
            shutil.copytree(codex, opencode)
            env = {**os.environ, "HOME": str(home), "CODEX_HOME": str(home / ".codex"), "XDG_CONFIG_HOME": str(home / ".config")}
            for key in ("PROJECT_DOCS_DIAGRAM_ROOT", "PROJECT_DOCS_HOST"):
                env.pop(key, None)

            def resolve():
                return subprocess.run([sys.executable, str(ROOT / "scripts/diagram_dependency.py"), "--runtime"],
                                      cwd=home, env=env, text=True, capture_output=True, timeout=20)

            self.assertEqual(resolve().returncode, 0)
            (runtime / "render_native_diagram.py").write_text("# changed after installation\n")
            rejected = resolve()
            self.assertNotEqual(rejected.returncode, 0, rejected.stdout)
            self.assertIn("PROJECT_DOCS_HOST", rejected.stderr)
