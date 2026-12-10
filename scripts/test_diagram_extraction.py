"""Compatibility of the drawing runtime consumed by Project Docs."""

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import build_npx_bundles, sync_diagram
    from .diagram_render_receipt import validate_render_binding
else:
    import build_npx_bundles
    import sync_diagram
    from diagram_render_receipt import validate_render_binding


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/project-docs-diagram"


class DiagramSyncTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.suite = self.root / "suite"
        self.upstream = self.root / "upstream"
        for repo in (self.suite, self.upstream):
            (repo / "scripts").mkdir(parents=True)
            self.git(repo, "init", "--quiet")
        self.first = Path("scripts/a.py")
        self.second = Path("scripts/b.py")
        self.tag = "v0.1.1"
        self.old = {self.first: b"original first\n", self.second: b"original second\n"}
        self.new = {self.first: b"updated first\n", self.second: b"updated second\n"}
        self.executable = set()
        for path, value in self.old.items():
            (self.suite / path).write_bytes(value)
        self.previous = {"repository": sync_diagram.UPSTREAM, "tag": "v0.1.0", "commit": "a" * 40,
                         "files": {path.as_posix(): sync_diagram.digest(data) for path, data in self.old.items()}}
        (self.suite / sync_diagram.LOCK).write_text(json.dumps(self.previous))

    def git(self, repo, *arguments):
        result = subprocess.run(["git", "-C", str(repo), *arguments], check=True,
                                capture_output=True, text=True, timeout=30)
        return result.stdout.strip()

    def release(self):
        for path, value in self.new.items():
            file = self.upstream / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(value)
            if path in self.executable:
                file.chmod(0o755)
        (self.upstream / "VERSION").write_text(self.tag[1:] + "\n")
        (self.upstream / "diagram-runtime.txt").write_text("".join(f"{name.as_posix()}\n" for name in self.new))
        self.git(self.upstream, "add", "--all")
        self.git(self.upstream, "-c", "user.name=Jeff.Liu", "-c", "user.email=fixture@localhost",
                 "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture release")
        self.git(self.upstream, "tag", self.tag)
        self.commit = self.git(self.upstream, "rev-parse", "HEAD")

    def sync(self, crash=False):
        launch = """import os, signal, sys
from pathlib import Path
from scripts import sync_diagram as sync
sync.ROOT = Path(sys.argv.pop(1))
if sys.argv.pop(1) == "crash":
    replace = os.replace
    def interrupt(source, destination):
        if destination == sync.ROOT / "scripts/b.py":
            os.kill(os.getpid(), signal.SIGKILL)
        return replace(source, destination)
    sync.os.replace = interrupt
sync.main()
"""
        env = {**os.environ, "GIT_CONFIG_COUNT": "1",
               "GIT_CONFIG_KEY_0": f"url.{self.upstream.as_uri()}.insteadOf",
               "GIT_CONFIG_VALUE_0": sync_diagram.UPSTREAM}
        return subprocess.run([sys.executable, "-c", launch, str(self.suite), "crash" if crash else "normal",
                               "--update", self.tag, "--commit", self.commit],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=45)

    def assert_updated(self):
        lock = json.loads((self.suite / sync_diagram.LOCK).read_bytes())
        self.assertEqual((lock["tag"], lock["commit"]), (self.tag, self.commit))
        self.assertEqual(lock["files"], {path.as_posix(): sync_diagram.digest(data) for path, data in self.new.items()})
        sync_diagram.check(self.suite, lock)

    @unittest.skipUnless(os.name == "posix", "test delivers SIGKILL to the isolated sync process")
    def test_retry_recovers_interrupted_sync(self):
        self.release()
        interrupted = self.sync(crash=True)
        self.assertEqual(interrupted.returncode, -signal.SIGKILL, interrupted.stderr)
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_updated()

    @unittest.skipUnless(os.name == "posix", "test delivers SIGKILL to the isolated sync process")
    def test_recovery_preserves_edits_made_after_interruption(self):
        self.release()
        interrupted = self.sync(crash=True)
        self.assertEqual(interrupted.returncode, -signal.SIGKILL, interrupted.stderr)
        (self.suite / self.first).write_bytes(b"user edit after interruption\n")
        result = self.sync()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("recovery", result.stderr.lower())
        self.assertEqual((self.suite / self.first).read_bytes(), b"user edit after interruption\n")
        self.assertEqual((self.suite / self.second).read_bytes(), self.old[self.second])

    def test_upstream_can_add_a_runtime_file(self):
        helper = Path("scripts/diagram_layout_defaults.py")
        query = Path("scripts/queries/rust/tags.scm")
        self.new[helper] = b"DEFAULT_GAP = 24\n"
        self.new[query] = b"; Rust runtime query\n"
        self.executable.add(helper)
        self.release()
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_updated()
        if os.name == "posix":
            self.assertEqual((self.suite / helper).stat().st_mode & 0o111, 0o111)
        with patch.object(build_npx_bundles, "ROOT", self.suite):
            paths = build_npx_bundles.sources()
            for name in ("project-docs", "project-docs-diagram", "project-docs-overview",
                         "project-docs-product", "project-docs-lifecycle"):
                selected = build_npx_bundles.bundle_sources(name, paths)
                self.assertIn(helper, selected)
                self.assertIn(query, selected)
            self.assertNotIn(helper, build_npx_bundles.bundle_sources("project-docs-api", paths))

    def test_upstream_addition_cannot_overwrite_suite_file(self):
        path = Path("scripts/suite_only.py")
        (self.suite / path).write_bytes(b"suite-owned source\n")
        self.new[path] = b"upstream source\n"
        self.release()
        result = self.sync()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("suite_only.py", result.stderr)
        self.assertEqual((self.suite / path).read_bytes(), b"suite-owned source\n")
        sync_diagram.check(self.suite, self.previous)


class DiagramExtractionTests(unittest.TestCase):
    def test_suite_drawing_sources_match_pinned_release(self):
        command = [sys.executable, str(ROOT / "scripts/sync_diagram.py"), "--check"]
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(command, cwd=directory, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_pinned_release_detects_missing_and_modified_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            path = root / "scripts/render_native_diagram.py"
            path.parent.mkdir()
            source = b"upstream drawing code\n"
            lock = {"repository": sync_diagram.UPSTREAM, "tag": "v0.1.0", "commit": "a" * 40,
                    "files": {"scripts/render_native_diagram.py": hashlib.sha256(source).hexdigest()}}
            path.write_bytes(source)
            sync_diagram.check(root, lock)
            path.write_bytes(b"local edits")
            with self.assertRaisesRegex(ValueError, "changed upstream drawing file"):
                sync_diagram.check(root, lock)
            path.unlink()
            with self.assertRaisesRegex(ValueError, "missing or changed"):
                sync_diagram.check(root, lock)

    def test_interrupted_dependency_file_replacement_restores_old_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            stage = root / sync_diagram.TRANSACTION
            (root / "scripts").mkdir()
            first, second = Path("scripts/one.py"), Path("scripts/two.py")
            (root / first).write_bytes(b"old one")
            (root / second).write_bytes(b"old two")
            replace = os.replace

            def fail_second(source, destination):
                if destination == root / second:
                    raise OSError("simulated disk failure")
                return replace(source, destination)

            with patch.object(sync_diagram.os, "replace", side_effect=fail_second):
                with self.assertRaisesRegex(OSError, "simulated disk failure"):
                    sync_diagram.replace_files(root, stage, {first: b"new one", second: b"new two"})
            self.assertEqual((root / first).read_bytes(), b"old one")
            self.assertEqual((root / second).read_bytes(), b"old two")

    def test_failed_rollback_keeps_journal_for_a_later_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            stage = root / sync_diagram.TRANSACTION
            (root / "scripts").mkdir()
            first, second = Path("scripts/one.py"), Path("scripts/two.py")
            originals = {first: b"old one", second: b"old two"}
            for path, content in originals.items():
                (root / path).write_bytes(content)
            replace = os.replace

            def fail_publish_and_recovery(source, destination):
                if destination == root / second or source.name.startswith("restore-"):
                    raise OSError("simulated disk failure")
                return replace(source, destination)

            with patch.object(sync_diagram.os, "replace", side_effect=fail_publish_and_recovery):
                with self.assertRaisesRegex(ValueError, "recovery needs attention"):
                    sync_diagram.replace_files(root, stage, {first: b"new one", second: b"new two"})
            self.assertTrue((stage / "journal.json").is_file())
            self.assertEqual((root / first).read_bytes(), b"new one")
            sync_diagram.recover_files(root, stage)
            self.assertFalse(stage.exists())
            for path, content in originals.items():
                self.assertEqual((root / path).read_bytes(), content)

    @unittest.skipUnless(os.environ.get("PROJECT_DOCS_NPX_TEST") == "1", "explicit CLI upgrade test")
    def test_v0133_suite_upgrade_keeps_one_drawing_entry_and_its_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = root / "old"
            subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", str(ROOT), str(old)],
                           check=True, capture_output=True, timeout=60)
            subprocess.run(["git", "checkout", "--quiet", "--detach", "v0.13.3"],
                           cwd=old, check=True, capture_output=True, timeout=60)
            project = root / "project"
            project.mkdir()
            env = {**os.environ, "HOME": str(root), "CODEX_HOME": str(root / ".codex"),
                   "XDG_CONFIG_HOME": str(root / ".config"), "XDG_STATE_HOME": str(root / ".local/state"),
                   "DO_NOT_TRACK": "1", "npm_config_cache": str(Path.home() / ".npm")}
            installed = project / ".agents/skills"
            previous_example = old / "skills/project-docs-diagram/references/examples/apple-inbound-curved.render.json"
            receipt_bytes = previous_example.read_bytes()
            for checkout in (old, ROOT):
                result = subprocess.run(["node", str(checkout / "bin/project-docs.js"), "--agent", "codex"],
                                        cwd=project, env=env, text=True, capture_output=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                entries = [path for path in installed.rglob("SKILL.md") if path.parent.name == "project-docs-diagram"]
                self.assertEqual(entries, [installed / "project-docs-diagram/SKILL.md"])
                actual = entries[0].parent / "references/examples" / previous_example.name
                self.assertEqual(actual.read_bytes(), receipt_bytes)
            recursive_guides = installed / "project-docs/.bundle/skills"
            self.assertTrue((recursive_guides / "project-docs-diagram/GUIDE.md").is_file())
            lock = json.loads((ROOT / "diagram-upstream.json").read_bytes())
            for bundle in (installed / "project-docs-diagram/.bundle", installed / "project-docs/.bundle"):
                path = "scripts/render_native_diagram.py"
                self.assertEqual(hashlib.sha256((bundle / path).read_bytes()).hexdigest(), lock["files"][path])

    def test_installed_drawing_cli_starts_without_project_docs_business_modules(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scripts = root / "scripts"
            shutil.copytree(SKILL / ".bundle/scripts", scripts, ignore=shutil.ignore_patterns(
                "lifecycle_*", "product_*", "project_doc_*", "validate_project_doc.py", "__pycache__"))
            env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
            result = subprocess.run(
                [sys.executable, str(scripts / "render_native_diagram.py"), "--help"],
                cwd=root, env=env, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("--render-receipt", result.stdout)

    def test_v0133_example_receipt_still_binds_source_and_preview(self):
        examples = SKILL / "references/examples"
        source, preview, receipt = (examples / f"apple-inbound-curved.{suffix}"
                                    for suffix in ("drawio", "png", "render.json"))
        payload = source.read_bytes()
        source_hash = "919b25e1684e0c90da646a53813e946e78e1576ea7f859aaf298ed63f6163f44"
        preview_hash = "a03e526bcd6727511e69a111c61785dfd7d1379ed9a101cac7e8246c682c1009"
        self.assertEqual(hashlib.sha256(payload).hexdigest(), source_hash)
        self.assertEqual(hashlib.sha256(preview.read_bytes()).hexdigest(), preview_hash)
        diagram = {"renderReceipt": {"path": receipt.name},
                   "source": {"path": source.name, "sha256": source_hash},
                   "exports": [{"path": preview.name, "sha256": preview_hash}]}
        self.assertEqual(validate_render_binding(receipt.read_bytes(), diagram, drawio_source=payload), {})
        with self.assertRaises(ValueError):
            validate_render_binding(receipt.read_bytes(), diagram, drawio_source=payload + b" ")
