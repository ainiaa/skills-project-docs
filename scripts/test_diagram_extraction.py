"""Historical Project Docs payloads still validate through the installed Diagram Skill."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shlex
import signal
import site
import shutil
import subprocess
import sys
import tempfile
import unittest

from scripts.diagram_dependency import installed_runtime, validate_render_binding
from scripts.test_diagram_fixture import diagram_release
from scripts.test_npx_install import NAMES, NpxInstallTests


ROOT = Path(__file__).resolve().parents[1]
NAME = "project-docs-diagram"
EXAMPLE = "skills/project-docs-diagram/references/examples/apple-inbound-curved"


def historical(suffix):
    return subprocess.check_output(["git", "-C", str(ROOT), "show", f"v0.13.3:{EXAMPLE}.{suffix}"], timeout=30)


class DiagramExtractionTests(unittest.TestCase):
    def test_v0133_example_receipt_still_binds_source_and_preview(self):
        source, preview, receipt = (historical(suffix) for suffix in ("drawio", "png", "render.json"))
        fixture = {"renderReceipt": {"path": "apple-inbound-curved.render.json"},
                   "source": {"path": "apple-inbound-curved.drawio", "sha256": hashlib.sha256(source).hexdigest()},
                   "exports": [{"path": "apple-inbound-curved.png", "sha256": hashlib.sha256(preview).hexdigest()}]}
        self.assertEqual(validate_render_binding(receipt, fixture, drawio_source=source), {})
        with self.assertRaises(ValueError):
            validate_render_binding(receipt, fixture, drawio_source=source + b" ")

    def test_release_changes_keep_real_product_trace_working(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            release = diagram_release(root / "release", source=installed_runtime().parents[1])
            env = {**os.environ, "HOME": str(root), "CODEX_HOME": str(root / ".codex"),
                   "PROJECT_DOCS_DIAGRAM_RELEASE_REPO": str(release),
                   "PYTHONPATH": os.pathsep.join((str(ROOT / "scripts"), site.getusersitepackages()))}
            env.pop("PROJECT_DOCS_DIAGRAM_ROOT", None)
            env.pop("PROJECT_DOCS_HOST", None)
            install = [sys.executable, "-B", str(ROOT / "scripts/install_diagram_skill.py")]

            def run(argv, cwd=root):
                return subprocess.run(argv, env=env, cwd=cwd, capture_output=True, text=True, timeout=60)

            def publish(number):
                (release / "VERSION").write_text(number + "\n")
                for args in (["add", "-A"], ["-c", "user.name=Jeff.Liu", "-c", "user.email=fixture@example.invalid",
                               "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "commit", "-qm", number],
                             ["tag", "v" + number]):
                    git = run(["git", "-C", str(release), *args])
                    self.assertEqual(git.returncode, 0, git.stderr)

            first = run(install)
            self.assertEqual(first.returncode, 0, first.stderr)
            trace = [sys.executable, "-B", "-m", "unittest", "-q",
                     "scripts.test_product_bundle.ProductBundleTests.test_drawio_trace_requires_every_node_branch_and_current_prd_quote"]
            original_trace = run(trace, ROOT)
            self.assertEqual(original_trace.returncode, 0, original_trace.stderr)
            reader = release / "skills" / NAME / ".bundle/scripts/drawio_quality.py"
            signature = "*, flow_only=False, visible_only=False):"
            contents = reader.read_text()
            self.assertIn(signature, contents)
            reader.write_text(contents.replace(signature, "*, visible_only=False):\n    flow_only = False", 1))
            publish("0.1.1")
            rejected = run(install)
            self.assertNotEqual(rejected.returncode, 0, rejected.stdout)
            self.assertIn("flow_only", rejected.stderr)
            still_valid = run(trace, ROOT)
            self.assertEqual(still_valid.returncode, 0, still_valid.stderr)

            helper = reader.with_name("export_file_checks.py")
            helper.write_text(helper.read_text() + "\ndiagram_inline_css = inline_css\n")
            reader.write_text(contents.replace("import inline_css", "import diagram_inline_css as inline_css"))
            publish("0.1.2")
            upgraded = run(install)
            self.assertEqual(upgraded.returncode, 0, upgraded.stderr)
            self.assertIn("0.1.2", upgraded.stdout)
            private_helper = run(trace, ROOT)
            self.assertEqual(private_helper.returncode, 0, private_helper.stderr)

    @unittest.skipUnless(os.environ.get("PROJECT_DOCS_NPX_TEST") == "1" and shutil.which("codex"), "Codex CLI unavailable")
    def test_v0133_suite_migrates_its_drawing_entry_to_the_official_install(self):
        for scope in ("project", "linked-workspace", "global"):
            with self.subTest(scope=scope):
                self.assert_v0133_diagram_migration(scope)

    @contextmanager
    def legacy_install(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            old = root / "old"
            subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", str(ROOT), str(old)],
                           check=True, capture_output=True, timeout=60)
            subprocess.run(["git", "-C", str(old), "checkout", "--quiet", "--detach", "v0.13.3"],
                           check=True, capture_output=True, timeout=60)
            project = root / "project"
            project.mkdir()
            codex = root / "codex"
            codex.mkdir()
            runtime = installed_runtime()
            repository = diagram_release(root / "release", source=runtime.parents[1])
            env = {**os.environ, "HOME": str(root), "CODEX_HOME": str(codex),
                   "PROJECT_DOCS_DIAGRAM_RELEASE_REPO": str(repository),
                   "XDG_CONFIG_HOME": str(root / ".config"), "XDG_STATE_HOME": str(root / ".local/state"),
                   "DO_NOT_TRACK": "1", "npm_config_cache": str(Path.home() / ".npm")}
            yield root, old, project, env

    def assert_v0133_diagram_migration(self, scope):
        global_install = scope == "global"
        with self.legacy_install() as (root, old, project, env):
            app = NpxInstallTests()
            lock = (root / ".local/state/skills/.skill-lock.json" if global_install else project / "skills-lock.json")
            options = ("--agent", "codex", "--global") if global_install else ("--agent", "codex")

            def run(*args):
                result = subprocess.run(args, cwd=project, env=env, text=True, capture_output=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

            run("node", str(old / "bin/project-docs.js"), *options)
            self.assertIn(NAME, json.loads(lock.read_bytes())["skills"])
            self.assertEqual(app.codex_skill_names(project, env).count(NAME), 1)
            if scope == "linked-workspace":
                workspace_skills = project / ".agents/skills"
                physical = project / "shared-skills"
                workspace_skills.rename(physical)
                workspace_skills.symlink_to(physical, target_is_directory=True)
            run("node", str(ROOT / "bin/project-docs.js"), *options)
            project_skills = (root if global_install else project) / ".agents/skills"
            self.assertFalse((project_skills / "project-docs/.bundle/skills" / NAME).exists())
            self.assertTrue((root / ".agents/skills" / NAME / "SKILL.md").is_file())
            self.assertTrue((project_skills / "project-docs-product/SKILL.md").is_file())
            self.assertNotIn(NAME, json.loads(lock.read_bytes())["skills"])
            if not global_install:
                self.assertEqual(list((root / ".agents/skills").rglob("SKILL.md")),
                                 [root / ".agents/skills" / NAME / "SKILL.md"])
                self.assertFalse((project_skills / NAME).exists())
                version = json.loads((ROOT / "package.json").read_bytes())["config"]["skills_cli_version"]
                run("npx", "-y", f"skills@{version}", "experimental_install", "--force")
                self.assertFalse((project_skills / NAME).exists())
            self.assertEqual(app.codex_skill_names(project, env).count(NAME), 1)

    @unittest.skipUnless(os.environ.get("PROJECT_DOCS_NPX_TEST") == "1" and shutil.which("codex")
                         and os.name == "posix" and os.geteuid() != 0, "requires real Codex and POSIX file permissions")
    def test_successful_npm_with_stale_lock_cannot_commit_project_update(self):
        for scope in ("project", "global", "xdg"):
            with self.subTest(scope=scope), self.legacy_install() as (root, old, project, env):
                if scope == "global":
                    env.pop("XDG_STATE_HOME")
                options = ("--agent", "codex") if scope == "project" else ("--agent", "codex", "--global")
                skills = (project if scope == "project" else root) / ".agents/skills"
                lock = {"project": project / "skills-lock.json", "global": root / ".agents/.skill-lock.json",
                        "xdg": root / ".local/state/skills/.skill-lock.json"}[scope]
                first = subprocess.run(["node", str(old / "bin/project-docs.js"), *options], cwd=project, env=env,
                                       capture_output=True, text=True, timeout=120)
                self.assertEqual(first.returncode, 0, first.stderr)
                previous = {name: (skills / name / "SKILL.md").stat().st_ino for name in NAMES}
                before = json.loads(lock.read_bytes())["skills"]
                lock.chmod(0o444)
                result = subprocess.run(["node", str(ROOT / "bin/project-docs.js"), *options], cwd=project, env=env,
                                        capture_output=True, text=True, timeout=120)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("安装记录", result.stderr)
                self.assertEqual({name: (skills / name / "SKILL.md").stat().st_ino for name in NAMES}, previous)
                self.assertEqual(json.loads(lock.read_bytes())["skills"], {k: v for k, v in before.items() if k != NAME})
                self.assertEqual(lock.stat().st_mode & 0o777, 0o444)
                self.assertEqual(NpxInstallTests().codex_skill_names(project, env).count(NAME), 1)

    @unittest.skipUnless(os.environ.get("PROJECT_DOCS_NPX_TEST") == "1" and shutil.which("codex"), "Codex CLI unavailable")
    def test_same_source_update_requires_new_content_digest(self):
        for scope in ("project", "global", "xdg"):
            with self.subTest(scope=scope), self.legacy_install() as (root, _, project, env):
                # Keep the package path constant while changing the installed content.
                source = root / "source"
                source.mkdir()
                for directory in ("bin", "scripts", "skills"):
                    shutil.copytree(ROOT / directory, source / directory, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
                shutil.copyfile(ROOT / "package.json", source / "package.json")
                if scope == "global":
                    env.pop("XDG_STATE_HOME")
                argv = ["node", str(source / "bin/project-docs.js")]
                if scope != "project":
                    argv.append("--global")
                lock = {"project": project / "skills-lock.json", "global": root / ".agents/.skill-lock.json",
                        "xdg": root / ".local/state/skills/.skill-lock.json"}[scope]
                installed = (project if scope == "project" else root) / ".agents/skills/project-docs/SKILL.md"
                field = "computedHash" if scope == "project" else "skillFolderHash"

                def run(environment):
                    return subprocess.run(argv, cwd=project, env=environment, capture_output=True, text=True, timeout=120)

                first = run(env)
                self.assertEqual(first.returncode, 0, first.stderr)
                before = json.loads(lock.read_bytes())
                old_content = installed.read_bytes()
                authored = source / "skills/project-docs/SKILL.md"
                updated_content = authored.read_bytes() + b"\nSame-source upgrade fixture.\n"
                authored.write_bytes(updated_content)
                probe = root / "block-skills-lock-write.cjs"
                attempts = root / "lock-fault-observed"
                probe.write_text(r'''
const fs = require("node:fs");
const fsp = require("node:fs/promises");
const path = require("node:path");
const writeFile = fsp.writeFile;
fsp.writeFile = async function(file, ...args) {
  if (typeof file === "string" && path.resolve(file) === process.env.LOCK_FAULT_PATH) {
    fs.appendFileSync(process.env.LOCK_FAULT_OBSERVED, "EIO\n");
    throw Object.assign(new Error("injected lock write failure"), {code: "EIO"});
  }
  return writeFile.call(this, file, ...args);
};
require("node:module").syncBuiltinESMExports();
''')
                failed = run({**env, "NODE_OPTIONS": f"--require={probe}", "LOCK_FAULT_PATH": str(lock),
                              "LOCK_FAULT_OBSERVED": str(attempts)})
                self.assertTrue(attempts.is_file(), failed.stderr)
                self.assertNotEqual(failed.returncode, 0, failed.stdout)
                self.assertIn("安装记录", failed.stderr)
                self.assertEqual(installed.read_bytes(), old_content)
                self.assertEqual(json.loads(lock.read_bytes()), before)
                app = NpxInstallTests()
                self.assertEqual(app.codex_skill_names(project, env).count(NAME), 1)
                retry = run(env)
                self.assertEqual(retry.returncode, 0, retry.stderr)
                self.assertEqual(installed.read_bytes(), updated_content)
                after = json.loads(lock.read_bytes())["skills"]["project-docs"]
                self.assertNotEqual(after[field], before["skills"]["project-docs"][field])
                self.assertEqual(after["source"], before["skills"]["project-docs"]["source"])
                reuse = run(env)
                self.assertEqual(reuse.returncode, 0, reuse.stderr)
                self.assertEqual(json.loads(lock.read_bytes())["skills"]["project-docs"][field], after[field])
                self.assertEqual(app.codex_skill_names(project, env).count(NAME), 1)

    @unittest.skipUnless(os.environ.get("PROJECT_DOCS_NPX_TEST") == "1" and shutil.which("codex"), "Codex CLI unavailable")
    def test_corrupt_xdg_lock_can_be_recovered_and_retried_across_filesystems(self):
        with self.legacy_install() as (root, _, project, env):
            argv = ["node", str(ROOT / "bin/project-docs.js"), "--global"]

            def run(environment):
                return subprocess.run(argv, cwd=project, env=environment, capture_output=True, text=True, timeout=120)

            first = run(env)
            self.assertEqual(first.returncode, 0, first.stderr)
            lock = root / ".local/state/skills/.skill-lock.json"
            original = lock.read_bytes()
            installed = root / ".agents/skills/project-docs/SKILL.md"
            inode = installed.stat().st_ino
            shim = root / "bin/npx"
            shim.parent.mkdir()
            shim.write_text(f'#!/bin/sh\n{shlex.quote(shutil.which("npx"))} "$@" || exit $?\n'
                            'printf \'{"skills":\' > "$LOCK_FAULT_PATH"\nexit 37\n')
            shim.chmod(0o755)
            probe = root / "cross-device-lock.cjs"
            probe.write_text(r'''
const fs = require("node:fs");
const path = require("node:path");
const renameSync = fs.renameSync;
fs.renameSync = function(from, to, ...args) {
  if (from === process.env.LOCK_FAULT_PATH && path.dirname(from) !== path.dirname(to))
    throw Object.assign(new Error("EXDEV: cross-device link"), {code: "EXDEV"});
  return renameSync.call(this, from, to, ...args);
};
''')
            failed = run({**env, "PATH": f"{shim.parent}{os.pathsep}{env['PATH']}", "LOCK_FAULT_PATH": str(lock),
                          "NODE_OPTIONS": f"--require={probe}"})
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("(37)", failed.stderr)
            self.assertNotIn("恢复失败", failed.stderr)
            self.assertEqual(lock.read_bytes(), original)
            quarantined, = lock.parent.glob(lock.name + ".failed-*")
            self.assertEqual(quarantined.read_bytes(), b'{"skills":')
            self.assertIn(str(quarantined), failed.stderr)
            self.assertEqual(installed.stat().st_ino, inode)
            app = NpxInstallTests()
            self.assertEqual(app.codex_skill_names(project, env).count(NAME), 1)
            retry = run(env)
            self.assertEqual(retry.returncode, 0, retry.stderr)
            self.assertEqual(app.codex_skill_names(project, env).count(NAME), 1)

    @unittest.skipUnless(os.environ.get("PROJECT_DOCS_NPX_TEST") == "1" and shutil.which("codex")
                         and os.name == "posix", "requires real Codex and POSIX signals")
    def test_parent_only_cancel_waits_for_diagram_rollback(self):
        probe = r'''
import os, runpy, sys, time
from pathlib import Path

manager = sys.argv.pop(1)
rename = Path.rename

def interrupt_after_archive(source, destination):
    result = rename(source, destination)
    if str(source) == os.environ["OLD_DIAGRAM"] and ".diagram-backups" in Path(destination).parts:
        print("Diagram archive reached", flush=True)
        os.kill(os.getppid(), int(os.environ["PARENT_SIGNAL"]))
        time.sleep(0.2)
    return result

Path.rename = interrupt_after_archive
sys.path.insert(0, str(Path(manager).parent))
sys.argv[0] = manager
runpy.run_path(manager, run_name="__main__")
'''
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=sig.name), self.legacy_install() as (root, old, project, env):
                first = subprocess.run(["node", str(old / "bin/project-docs.js")], cwd=project, env=env,
                                       capture_output=True, text=True, timeout=120)
                self.assertEqual(first.returncode, 0, first.stderr)
                local = project / ".agents/skills" / NAME
                lock = project / "skills-lock.json"
                original = lock.read_bytes()
                inode = local.stat().st_ino
                launcher = root / "diagram-probe"
                launcher.write_text(f"#!{sys.executable}\n" + probe)
                launcher.chmod(0o755)
                result = subprocess.run(["node", str(ROOT / "bin/project-docs.js")], cwd=project,
                                        env={**env, "UNDERSTAND_PYTHON": str(launcher), "OLD_DIAGRAM": str(local),
                                             "PARENT_SIGNAL": str(int(sig))},
                                        capture_output=True, text=True, timeout=120)
                self.assertIn("Diagram archive reached", result.stdout)
                self.assertEqual(result.returncode, 128 + sig, result.stderr)
                self.assertTrue(local.is_dir(), result.stderr)
                self.assertEqual(local.stat().st_ino, inode)
                self.assertFalse((root / ".agents/skills" / NAME).exists())
                self.assertEqual(lock.read_bytes(), original)
                self.assertEqual(NpxInstallTests().codex_skill_names(project, env).count(NAME), 1)

    @unittest.skipUnless(os.environ.get("PROJECT_DOCS_NPX_TEST") == "1" and shutil.which("codex"), "Codex CLI unavailable")
    def test_failed_global_upgrade_restores_the_active_skills_lock(self):
        for use_xdg in (False, True):
            with self.subTest(use_xdg=use_xdg), self.legacy_install() as (root, old, project, env):
                if not use_xdg:
                    env.pop("XDG_STATE_HOME")
                skills = root / ".agents/skills"
                default_lock = skills.parent / ".skill-lock.json"
                lock = root / ".local/state/skills/.skill-lock.json" if use_xdg else default_lock
                options = ("--agent", "codex", "--global")
                first = subprocess.run(["node", str(old / "bin/project-docs.js"), *options], cwd=project,
                                       env=env, capture_output=True, text=True, timeout=120)
                self.assertEqual(first.returncode, 0, first.stderr)
                before = json.loads(lock.read_bytes())["skills"]
                self.assertIn(NAME, before)
                app = NpxInstallTests()
                self.assertEqual(app.codex_skill_names(project, env).count(NAME), 1)
                previous = {name: (skills / name / "SKILL.md").read_bytes() for name in NAMES}
                npx = root / "bin/npx"
                npx.parent.mkdir()
                npx.write_text(f'#!/bin/sh\n{shlex.quote(shutil.which("npx"))} "$@" || exit $?\nexit 37\n')
                npx.chmod(0o755)
                failed = subprocess.run(["node", str(ROOT / "bin/project-docs.js"), *options], cwd=project,
                                        env={**env, "PATH": f"{npx.parent}{os.pathsep}{env['PATH']}"},
                                        capture_output=True, text=True, timeout=120)
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("(37)", failed.stderr)
                self.assertEqual({name: (skills / name / "SKILL.md").read_bytes() for name in NAMES}, previous)
                self.assertEqual(app.codex_skill_names(project, env).count(NAME), 1)
                self.assertEqual(default_lock.exists(), not use_xdg)
                after = json.loads(lock.read_bytes())["skills"]
                self.assertNotIn(NAME, after)
                self.assertEqual({name: after[name] for name in NAMES}, {name: before[name] for name in NAMES})
