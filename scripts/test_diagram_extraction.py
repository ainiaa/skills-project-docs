"""Compatibility of the drawing runtime consumed by Project Docs."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import sync_diagram
    from .diagram_render_receipt import validate_render_binding
else:
    import sync_diagram
    from diagram_render_receipt import validate_render_binding


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/project-docs-diagram"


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
            stage = root / "stage"
            stage.mkdir()
            first, second = Path("one.py"), Path("two.py")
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
