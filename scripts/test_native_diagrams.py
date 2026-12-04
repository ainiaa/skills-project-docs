"""Acceptance tests for official native diagram sources outside typed IR v2."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET


SCRIPT = Path(__file__).with_name("render_native_diagram.py")
ARCHIFY_CLI = os.environ.get("ARCHIFY_OFFICIAL_CLI") or shutil.which("archify")
ARCHIFY_EXAMPLES = Path(ARCHIFY_CLI).resolve().parent.parent / "examples" if ARCHIFY_CLI else None


class NativeDiagramTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.output = self.root / "out"

    def tearDown(self):
        self.temp.cleanup()

    def render(self, engine, source, *extra):
        return subprocess.run([sys.executable, str(SCRIPT), "--engine", engine,
                               "--input", str(source), "--output", str(self.output), *extra],
                              capture_output=True, text=True)

    def source_backed(self, *, engine="mermaid", diagram_type="class", artifact_quote="class Asset",
                      quote="class Asset", provenance="EXTRACTED", path="Asset.java", line=1):
        source_root = self.root / "source"
        source_root.mkdir(exist_ok=True)
        (source_root / "Asset.java").write_text("class Asset {}\n", encoding="utf-8")
        source = self.root / "classes.mmd"
        source.write_text("classDiagram\n  class Asset\n", encoding="utf-8")
        manifest = self.root / "evidence.json"
        manifest.write_text(json.dumps({"version": 1, "engine": engine,
                                        "diagramType": diagram_type,
                                        "claims": [{"statement": "Asset exists",
                                                    "artifactQuote": artifact_quote,
                                                    "provenance": provenance,
                                                    "evidence": [{"path": path, "line": line,
                                                                  "quote": quote}]}]}), encoding="utf-8")
        return source, source_root, manifest

    def test_source_repo_requires_evidence_manifest(self):
        source, source_root, _ = self.source_backed()
        result = self.render("mermaid", source, "--source-repo", str(source_root))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--evidence", result.stdout + result.stderr)
        self.assertFalse(self.output.exists())

    def test_evidence_manifest_requires_source_repo(self):
        source, _, manifest = self.source_backed()
        result = self.render("mermaid", source, "--evidence", str(manifest))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--source-repo", result.stdout + result.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_source_claim_without_matching_code_quote(self):
        source, source_root, manifest = self.source_backed(quote="class Missing")
        result = self.render("mermaid", source, "--source-repo", str(source_root),
                             "--evidence", str(manifest))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("quote does not occur", result.stdout + result.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_source_claim_without_matching_diagram_text(self):
        source, source_root, manifest = self.source_backed(artifact_quote="class Missing")
        result = self.render("mermaid", source, "--source-repo", str(source_root),
                             "--evidence", str(manifest))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("artifactQuote", result.stdout + result.stderr)
        self.assertFalse(self.output.exists())

    def test_v2_manifest_rejects_unclaimed_native_statement(self):
        source, source_root, manifest = self.source_backed()
        source.write_text("classDiagram\n  class Asset\n  class Ledger\n", encoding="utf-8")
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        payload["version"] = 2
        payload["claims"][0]["artifactRef"] = "line:2"
        manifest.write_text(json.dumps(payload), encoding="utf-8")
        result = self.render("mermaid", source, "--source-repo", str(source_root),
                             "--evidence", str(manifest))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("line:3", result.stdout + result.stderr)
        self.assertFalse(self.output.exists())

    def test_v2_manifest_rejects_nonliteral_extracted_statement(self):
        source, source_root, manifest = self.source_backed()
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        payload["version"] = 2
        payload["claims"][0]["artifactRef"] = "line:2"
        manifest.write_text(json.dumps(payload), encoding="utf-8")
        result = self.render("mermaid", source, "--source-repo", str(source_root),
                             "--evidence", str(manifest))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("EXTRACTED statement", result.stdout + result.stderr)
        self.assertFalse(self.output.exists())

    def test_v2_manifest_accepts_complete_literal_claims(self):
        source, source_root, manifest = self.source_backed()
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        payload["version"] = 2
        payload["claims"][0]["artifactRef"] = "line:2"
        payload["claims"][0]["statement"] = "class Asset"
        manifest.write_text(json.dumps(payload), encoding="utf-8")
        from render_native_diagram import _validate_source_manifest
        _, problems = _validate_source_manifest(manifest, source_root.resolve(), source,
                                               "mermaid", None)
        self.assertEqual(problems, [])

    def test_v2_manifest_inventories_local_plantuml_includes(self):
        from render_native_diagram import _validate_source_manifest
        source, source_root, manifest = self.source_backed()
        source = self.root / "view.puml"
        source.write_text("@startuml\n!include links.puml\nclass Asset\n@enduml\n", encoding="utf-8")
        (self.root / "links.puml").write_text("Asset --> Ledger\n", encoding="utf-8")
        payload = {"version": 2, "engine": "plantuml", "diagramType": "class",
                   "claims": [{"statement": "class Asset", "artifactRef": "line:3",
                               "artifactQuote": "class Asset", "provenance": "EXTRACTED",
                               "evidence": [{"path": "Asset.java", "line": 1,
                                             "quote": "class Asset"}]}]}
        manifest.write_text(json.dumps(payload), encoding="utf-8")
        _, problems = _validate_source_manifest(manifest, source_root.resolve(), source,
                                               "plantuml", None)
        self.assertTrue(any("include:links.puml:line:1" in problem for problem in problems), problems)
        payload["claims"].append({"statement": "Asset links to Ledger",
                                  "artifactRef": "include:links.puml:line:1",
                                  "artifactQuote": "Asset --> Ledger", "provenance": "INFERRED",
                                  "evidence": [{"path": "Asset.java", "line": 1,
                                                "quote": "class Asset"}]})
        manifest.write_text(json.dumps(payload), encoding="utf-8")
        _, problems = _validate_source_manifest(manifest, source_root.resolve(), source,
                                               "plantuml", None)
        self.assertEqual(problems, [])

    def test_plantuml_external_include_prevents_complete_claim_coverage(self):
        from render_native_diagram import _untracked_includes
        source = self.root / "view.puml"
        source.write_text("@startuml\n!include <C4/C4_Container>\nclass Asset\n@enduml\n",
                          encoding="utf-8")
        self.assertEqual(_untracked_includes(source), ["line:2"])

    def test_plantuml_block_include_inventories_only_selected_block(self):
        from render_native_diagram import _plantuml_refs
        source = self.root / "view.puml"
        source.write_text("@startuml\n!include blocks.puml!0\n@enduml\n", encoding="utf-8")
        (self.root / "blocks.puml").write_text(
            "@startuml\nclass Asset\n@enduml\n@startuml\nclass Unselected\n@enduml\n",
            encoding="utf-8")
        refs, untracked, included = _plantuml_refs(source)
        self.assertEqual(refs, {"include:blocks.puml:line:2": "class Asset"})
        self.assertEqual(untracked, [])
        self.assertEqual(included, [(self.root / "blocks.puml").resolve()])

    @unittest.skipUnless(os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml"),
                         "official PlantUML CLI is unavailable")
    def test_official_plantuml_selected_block_is_packaged(self):
        _, source_root, manifest = self.source_backed()
        source = self.root / "view.puml"
        source.write_text("@startuml\n!include blocks.puml!ASSET\n@enduml\n", encoding="utf-8")
        (self.root / "blocks.puml").write_text(
            "@startuml(id=ASSET)\nclass Asset\n@enduml\n"
            "@startuml(id=OTHER)\nclass Unselected\n@enduml\n", encoding="utf-8")
        manifest.write_text(json.dumps({"version": 2, "engine": "plantuml", "diagramType": "class",
                                        "claims": [{"statement": "class Asset",
                                                    "artifactRef": "include:blocks.puml:line:2",
                                                    "artifactQuote": "class Asset",
                                                    "provenance": "EXTRACTED",
                                                    "evidence": [{"path": "Asset.java", "line": 1,
                                                                  "quote": "class Asset"}]}]}), encoding="utf-8")
        result = self.render("plantuml", source, "--source-repo", str(source_root),
                             "--evidence", str(manifest))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["claimCoverage"], "complete")
        self.assertTrue((self.output / "blocks.puml").is_file())

    @unittest.skipUnless(os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml"),
                         "official PlantUML CLI is unavailable")
    def test_plantuml_includesub_is_packaged_and_claimed(self):
        _, source_root, manifest = self.source_backed()
        source = self.root / "view.puml"
        source.write_text("@startuml\n!includesub part.puml!BASIC\n@enduml\n", encoding="utf-8")
        (self.root / "part.puml").write_text(
            "@startuml\n!startsub BASIC\nclass Asset\n!endsub\n@enduml\n", encoding="utf-8")
        manifest.write_text(json.dumps({"version": 2, "engine": "plantuml", "diagramType": "class",
                                        "claims": [{"statement": "Asset view",
                                                    "artifactRef": "line:2",
                                                    "artifactQuote": "!includesub part.puml!BASIC",
                                                    "provenance": "INFERRED",
                                                    "evidence": [{"path": "Asset.java", "line": 1,
                                                                  "quote": "class Asset"}]}]}), encoding="utf-8")
        incomplete = self.render("plantuml", source, "--source-repo", str(source_root),
                                 "--evidence", str(manifest))
        self.assertNotEqual(incomplete.returncode, 0)
        self.assertIn("include:part.puml:line:3", incomplete.stdout + incomplete.stderr)
        manifest.write_text(json.dumps({"version": 2, "engine": "plantuml", "diagramType": "class",
                                        "claims": [{"statement": "class Asset",
                                                    "artifactRef": "include:part.puml:line:3",
                                                    "artifactQuote": "class Asset",
                                                    "provenance": "EXTRACTED",
                                                    "evidence": [{"path": "Asset.java", "line": 1,
                                                                  "quote": "class Asset"}]}]}), encoding="utf-8")
        result = self.render("plantuml", source, "--source-repo", str(source_root),
                             "--evidence", str(manifest))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["claimCoverage"], "complete")
        self.assertTrue((self.output / "part.puml").is_file())

    @unittest.skipUnless(os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml"),
                         "official PlantUML CLI is unavailable")
    def test_official_plantuml_local_include_is_packaged(self):
        _, source_root, manifest = self.source_backed()
        source = self.root / "view.puml"
        source.write_text("@startuml\n!include links.puml\nclass Asset\n@enduml\n", encoding="utf-8")
        (self.root / "links.puml").write_text("Asset --> Ledger\n", encoding="utf-8")
        manifest.write_text(json.dumps({"version": 2, "engine": "plantuml", "diagramType": "class",
                                        "claims": [
                                            {"statement": "class Asset", "artifactRef": "line:3",
                                             "artifactQuote": "class Asset", "provenance": "EXTRACTED",
                                             "evidence": [{"path": "Asset.java", "line": 1,
                                                           "quote": "class Asset"}]},
                                            {"statement": "Asset links to Ledger",
                                             "artifactRef": "include:links.puml:line:1",
                                             "artifactQuote": "Asset --> Ledger", "provenance": "INFERRED",
                                             "evidence": [{"path": "Asset.java", "line": 1,
                                                           "quote": "class Asset"}]}]}), encoding="utf-8")
        result = self.render("plantuml", source, "--source-repo", str(source_root),
                             "--evidence", str(manifest))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["claimCoverage"], "complete")
        self.assertTrue((self.output / "links.puml").is_file())

    @unittest.skipUnless(os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml"),
                         "official PlantUML CLI is unavailable")
    def test_plantuml_bundle_rerenders_after_moving_without_sender_files(self):
        for absolute in (True, False):
            with self.subTest(absolute=absolute):
                sender = self.root / f"sender-{absolute}"
                parts = sender / "parts"
                parts.mkdir(parents=True)
                source = sender / "flow.puml"
                library = parts / "blocks.puml"
                nested = sender / "detail.puml"
                nested.write_text("class Dependency\n", encoding="utf-8")
                library.write_text(
                    f"@startuml\n  !include {nested}\n@enduml\n"
                    "@startuml\nclass OtherBlock\n@enduml\n", encoding="utf-8")
                if absolute:
                    include = str(library)
                else:
                    (sender / "alias.puml").symlink_to(library)
                    include = "alias.puml"
                original = f"@startuml\n  !include {include}!0\nclass Main\nMain --> Dependency\n@enduml\n"
                source.write_text(original, encoding="utf-8")
                self.output = self.root / f"published-{absolute}"
                first = self.render("plantuml", source, "--export", "svg")
                self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
                self.assertEqual(source.read_text(), original)
                moved = self.output.rename(self.root / f"received-{absolute}")
                sender.rename(self.root / f"archived-{absolute}")
                self.output = self.root / f"rerendered-{absolute}"
                second = self.render("plantuml", moved / "diagram.puml", "--export", "svg")
                self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
                self.assertIn("!include parts/blocks.puml!0", (moved / "diagram.puml").read_text())
                self.assertIn("!include ../detail.puml", (moved / "parts/blocks.puml").read_text())
                svg = (self.output / "diagram.plantuml.svg").read_text()
                self.assertIn("Dependency", svg)
                self.assertNotIn("OtherBlock", svg)

    @unittest.skipUnless(os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml"),
                         "official PlantUML CLI is unavailable")
    def test_official_plantuml_delivers_every_image_and_named_single(self):
        engine = os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml")
        source = self.root / "diagrams.puml"
        first = "@startuml NamedApproval\nAlice -> Bob: First decision\n@enduml\n"
        second = "@startuml\nCarol -> Dave: Second decision\n@enduml\n"

        def run():
            return self.render("plantuml", source, "--engine-cli", engine, "--export", "svg", "--export", "png")

        source.write_text(first + second)
        result = run()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["plantumlDiagramCount"], 2)
        for position, label in enumerate(("First decision", "Second decision"), 1):
            svg = self.output / f"diagram.plantuml.page-{position}.svg"
            self.assertIn(label, svg.read_text())
            self.assertIn(str(svg.resolve()), receipt["artifacts"])
            self.assertTrue((self.output / f"diagram.plantuml.page-{position}.png").is_file())
        second_svg = self.output / "diagram.plantuml.page-2.svg"
        source.write_text("@startuml\nAlice -> Bob: First decision\nnewpage\nCarol -> Dave: Second decision\n@enduml\n")
        split = run()
        self.assertEqual(split.returncode, 0, split.stdout + split.stderr)
        self.assertEqual(json.loads(split.stdout)["plantumlDiagramCount"], 2)
        self.assertIn("Second decision", second_svg.read_text())
        second_original = second_svg.read_bytes()
        second_svg.write_text("manually edited second page")
        source.write_text(first)
        blocked = run()
        self.assertNotEqual(blocked.returncode, 0, blocked.stdout)
        self.assertEqual(second_svg.read_text(), "manually edited second page")
        second_svg.write_bytes(second_original)
        self.assertEqual(run().returncode, 0)
        self.assertIn("First decision", (self.output / "diagram.plantuml.svg").read_text())
        self.assertEqual(list(self.output.glob("*.page-*")), [])

    def test_plantuml_rejects_missing_output_in_a_requested_format(self):
        source = self.root / "multi.puml"
        source.write_text("@startuml\nAlice -> Bob\n@enduml\n@startuml\nCarol -> Dave\n@enduml\n")
        engine = self.root / "mock-plantuml"
        engine.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nimport sys\n"
                          "if '--format' not in sys.argv: sys.exit(0)\n"
                          "fmt = sys.argv[sys.argv.index('--format')+1]\n"
                          "directory = Path(sys.argv[sys.argv.index('--output-dir')+1])\n"
                          "if fmt == 'svg':\n"
                          "    for name in ('diagram.svg', 'diagram_001.svg'):\n"
                          "        (directory / name).write_text('<svg xmlns=\"http://www.w3.org/2000/svg\"><text>Fixture</text></svg>')\n"
                          "else: (directory / 'diagram.png').write_bytes(b'one')\n")
        engine.chmod(0o755)
        result = self.render("plantuml", source, "--engine-cli", str(engine), "--export", "svg", "--export", "png")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("expected 2 png outputs, found 1", result.stdout)
        self.assertFalse(self.output.exists())

    @unittest.skipUnless(os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml"),
                         "official PlantUML CLI is unavailable")
    def test_plantuml_reexport_removes_only_unedited_owned_includes(self):
        source = self.root / 'flow.puml'
        (self.root / 'links.puml').write_text('Asset --> Ledger\n')
        (self.root / 'notes.puml').write_text('class Notes\n')
        source.write_text('@startuml\n!include links.puml\n!include notes.puml\nclass Asset\n@enduml\n')
        first = self.render('plantuml', source, '--export', 'svg')
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        (self.output / 'notes.puml').write_text("' User notes.\n")
        (self.output / 'manual.puml').write_text("' Unrelated file.\n")
        source.write_text('@startuml\nclass Asset\n@enduml\n')
        second = self.render('plantuml', source, '--export', 'svg')
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertFalse((self.output / 'links.puml').exists())
        self.assertEqual((self.output / 'notes.puml').read_text(), "' User notes.\n")
        self.assertEqual((self.output / 'manual.puml').read_text(), "' Unrelated file.\n")

    @unittest.skipUnless(os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml"),
                         "official PlantUML CLI is unavailable")
    def test_official_plantuml_library_include_reports_partial_coverage(self):
        _, source_root, manifest = self.source_backed()
        source = self.root / "view.puml"
        source.write_text('@startuml\n!include <C4/C4_Container>\n'
                          'Container(asset, "Asset", "Java", "Stores data")\n@enduml\n',
                          encoding="utf-8")
        manifest.write_text(json.dumps({"version": 2, "engine": "plantuml", "diagramType": "c4-container",
                                        "claims": [{"statement": "Asset container", "artifactRef": "line:3",
                                                    "artifactQuote": "Container(asset", "provenance": "INFERRED",
                                                    "evidence": [{"path": "Asset.java", "line": 1,
                                                                  "quote": "class Asset"}]}]}), encoding="utf-8")
        result = self.render("plantuml", source, "--source-repo", str(source_root),
                             "--evidence", str(manifest))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["claimCoverage"], "partial")
        self.assertEqual(receipt["untrackedIncludes"], ["line:2"])

    def test_v2_manifest_covers_drawio_cells_and_archify_items(self):
        from render_native_diagram import _validate_source_manifest
        source, source_root, manifest = self.source_backed()
        source = self.root / "view.drawio"
        source.write_text('<mxfile><diagram><mxGraphModel><root>'
                          '<mxCell id="0"/><mxCell id="1" parent="0"/>'
                          '<mxCell id="a" value="Asset" vertex="1" parent="1"/>'
                          '<mxCell id="b" value="Ledger" vertex="1" parent="1"/>'
                          '<mxCell id="ab" edge="1" source="a" target="b" parent="1"/>'
                          '</root></mxGraphModel></diagram></mxfile>', encoding="utf-8")
        payload = {"version": 2, "engine": "drawio", "diagramType": "architecture",
                   "claims": [{"statement": "Asset", "artifactRef": "cell:a",
                               "artifactQuote": 'id="a"', "provenance": "INFERRED",
                               "evidence": [{"path": "Asset.java", "line": 1,
                                             "quote": "class Asset"}]}]}
        manifest.write_text(json.dumps(payload), encoding="utf-8")
        _, problems = _validate_source_manifest(manifest, source_root.resolve(), source,
                                               "drawio", None)
        self.assertTrue(any("cell:b" in problem and "cell:ab" in problem
                            for problem in problems), problems)

        source = self.root / "view.archify.json"
        source.write_text(json.dumps({"diagram_type": "architecture",
                                      "components": [{"id": "asset", "label": "Asset"},
                                                     {"id": "ledger", "label": "Ledger"}],
                                      "boundaries": [],
                                      "connections": [{"from": "asset", "to": "ledger"}]}),
                          encoding="utf-8")
        payload["engine"] = "archify"
        payload["claims"][0]["artifactRef"] = "/components/0"
        payload["claims"][0]["artifactQuote"] = '"Asset"'
        manifest.write_text(json.dumps(payload), encoding="utf-8")
        _, problems = _validate_source_manifest(manifest, source_root.resolve(), source,
                                               "archify", "architecture")
        self.assertTrue(any("/components/1" in problem and "/connections/0" in problem
                            for problem in problems), problems)

    def test_drawio_page_coverage_and_exports_follow_the_same_pages(self):
        import base64
        import zlib
        from urllib.parse import quote
        from test_diagram_file_fixtures import pdf_bytes

        source, source_root, manifest = self.source_backed()
        source = self.root / "test.drawio"
        model = ('<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
                 '<UserObject id="a" label="{label}"><mxCell vertex="1" parent="1">'
                 '<mxGeometry x="20" y="30" width="120" height="50" as="geometry"/>'
                 '</mxCell></UserObject></root></mxGraphModel>')
        encoder = zlib.compressobj(wbits=-15)
        compressed = base64.b64encode(encoder.compress(quote(model.format(label="Next"), safe="").encode())
                                      + encoder.flush()).decode()
        source.write_text('<mxfile><diagram id="first">' + model.format(label="First")
                          + '</diagram><diagram id="next">' + compressed + '</diagram></mxfile>')
        payload = json.loads(manifest.read_text())
        payload.update(version=2, engine="drawio", diagramType="flow")
        claim = payload["claims"][0]
        claim.update(artifactRef="page:first:cell:a", artifactQuote="First", provenance="INFERRED")
        engine = self.root / "fixture-drawio"
        pdf_sample = self.root / "sample.pdf"
        pdf_sample.write_bytes(pdf_bytes(2))
        engine.write_text("#!" + sys.executable + "\n"
                          "import pathlib, sys\n"
                          "args = sys.argv[1:]\n"
                          "target = pathlib.Path(args[args.index('--output') + 1])\n"
                          "page = args[args.index('--page-index') + 1] if '--page-index' in args else 'default'\n"
                          "if page == '2' and target.suffix == '.jpg': sys.exit(4)\n"
                          "if target.suffix == '.pdf':\n"
                          "    if '--all-pages' not in args: sys.exit(5)\n"
                          f"    target.write_bytes(pathlib.Path({str(pdf_sample)!r}).read_bytes()); sys.exit(0)\n"
                          "target.write_text('<svg xmlns=\"http://www.w3.org/2000/svg\"><text>'+page+'</text></svg>')\n")
        engine.chmod(0o755)
        def deliver(*formats):
            manifest.write_text(json.dumps(payload))
            return self.render("drawio", source, "--source-repo", str(source_root),
                               "--evidence", str(manifest), "--engine-cli", str(engine), *formats)

        missing = deliver("--export", "svg")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("lacks claims for: page:next:cell:a", missing.stderr)
        payload["claims"].append(dict(claim, artifactRef="page:next:cell:a", artifactQuote="Next"))
        accepted = deliver("--export", "svg", "--export", "pdf", "--render-receipt")
        self.assertEqual(accepted.returncode, 0, accepted.stderr + accepted.stdout)
        receipt = json.loads(accepted.stdout)
        self.assertEqual(receipt["claimCoverage"], "complete")
        self.assertEqual(receipt["requestedPages"], {"svg": ["first", "next"], "pdf": ["first", "next"]})
        self.assertEqual(receipt["pageContentCheck"], "not_checked")
        binding = json.loads(Path(receipt["renderReceipt"]).read_text())
        self.assertEqual({item["path"]: item["pages"] for item in binding["exports"]}, {
            "diagram.drawio.page-1.svg": ["first"], "diagram.drawio.page-2.svg": ["next"],
            "diagram.drawio.pdf": ["first", "next"],
        })
        for index in (1, 2):
            self.assertIn(f"<text>{index}</text>",
                          (self.output / f"diagram.drawio.page-{index}.svg").read_text())
        previous = {path.name: path.read_bytes() for path in self.output.iterdir()}
        pdf_sample.write_bytes(b"%PDF-1.4\n%%EOF\n")
        broken = deliver("--export", "pdf")
        self.assertNotEqual(broken.returncode, 0, broken.stdout)
        self.assertIn("PDF", broken.stdout)
        if shutil.which("pdfinfo"):
            self.assertEqual(receipt["exportReadChecks"]["diagram.drawio.pdf"]["pages"], 2)
            pdf_sample.write_bytes(pdf_bytes(1))
            wrong_count = deliver("--export", "pdf")
            self.assertNotEqual(wrong_count.returncode, 0, wrong_count.stdout)
            self.assertIn("expected 2 PDF pages, read 1", wrong_count.stdout)
        failed = deliver("--export", "jpg")
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual({path.name: path.read_bytes() for path in self.output.iterdir()}, previous)
        claim["artifactRef"] = "cell:a"
        self.assertIn("ambiguous", deliver().stderr)
        claim["artifactRef"] = "page:first:cell:a"
        source.write_text(source.read_text().replace(compressed, "invalid compressed payload"))
        self.assertIn("page next", deliver().stderr)
        source.write_text(model.format(label="First"))
        payload["claims"] = [dict(claim, artifactRef="cell:a")]
        previous_page = self.output / "diagram.drawio.page-2.svg"
        generated_page = previous_page.read_bytes()
        previous_page.write_text("manually edited")
        edited = {path.name: path.read_bytes() for path in self.output.iterdir()}
        refused = deliver("--export", "svg")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("modified since delivery", refused.stdout)
        self.assertEqual({path.name: path.read_bytes() for path in self.output.iterdir()}, edited)
        previous_page.write_bytes(generated_page)
        note = self.output / "notes.txt"
        note.write_text("keep")
        unmanaged = self.output / "diagram.drawio.page-9.svg"
        unmanaged.write_text("locally added")
        single = deliver("--export", "svg")
        self.assertEqual(single.returncode, 0, single.stdout + single.stderr)
        self.assertTrue((self.output / "diagram.drawio.svg").is_file())
        self.assertEqual(list(self.output.glob("diagram.drawio.page-*")), [unmanaged])
        self.assertEqual(unmanaged.read_text(), "locally added")
        self.assertEqual(note.read_text(), "keep")
        source.write_text(source.read_text().replace('parent="1"', 'parent="deleted-layer"'))
        renderer_would_run = deliver("--export", "svg")
        rejected = json.loads(renderer_would_run.stdout)
        self.assertEqual(rejected["officialCheck"], "not_run")
        self.assertIn("deleted-layer", " ".join(rejected["problems"]))
        self.assertTrue((self.output / "diagram.drawio.svg").is_file())

    def test_pdf_page_tree_counts_without_a_headless_reader(self):
        from unittest.mock import patch
        from generate_architecture import _check_export
        from test_diagram_file_fixtures import pdf_bytes

        pdf = self.root / "page-count.pdf"
        pdf.write_bytes(pdf_bytes(2))
        with patch("export_file_checks.shutil.which", return_value=None):
            checks = {}
            self.assertIsNone(_check_export(pdf, "pdf", checks=checks, expected_pages=2))
            self.assertEqual(checks["status"], "unverified")
            self.assertEqual(checks["pages"], 2)
            self.assertIn("expected 1 PDF pages, read 2", _check_export(pdf, "pdf", expected_pages=1))

    @unittest.skipUnless(shutil.which("pdftoppm"), "Poppler page renderer unavailable")
    def test_pdf_checks_actual_page_content(self):
        from generate_architecture import _check_export
        from test_diagram_file_fixtures import pdf_bytes

        pdf = self.root / "content.pdf"
        pdf.write_bytes(pdf_bytes(2))
        checks = {}
        self.assertIsNone(_check_export(pdf, "pdf", checks=checks, expected_pages=2))
        self.assertEqual((checks["pages"], checks["pageDecodeCheck"]), (2, "pass"))
        pdf.write_bytes(pdf_bytes(2, corrupt_content=True))
        checks = {}
        self.assertIsNotNone(_check_export(pdf, "pdf", checks=checks))
        self.assertEqual(checks["pageDecodeCheck"], "fail")

    def test_single_page_drawio_rejects_extra_pdf_sheets(self):
        from test_diagram_file_fixtures import pdf_bytes

        source = self.root / "single.drawio"
        source.write_text('<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
                          '<mxCell id="v" value="Visible" vertex="1" parent="1">'
                          '<mxGeometry x="20" y="20" width="140" height="60" as="geometry"/>'
                          '</mxCell></root></mxGraphModel>')
        engine = self.root / "drawio-mock"
        pdf = self.root / "renderer.pdf"
        engine.write_text(f"#!{sys.executable}\nimport shutil, sys\nfrom pathlib import Path\n"
                          "out = Path(sys.argv[sys.argv.index('--output')+1])\n"
                          f"if out.suffix == '.pdf': shutil.copyfile({str(pdf)!r}, out)\n"
                          "else: out.write_text('<svg xmlns=\"http://www.w3.org/2000/svg\"><text>Fixture</text></svg>')\n")
        engine.chmod(0o755)
        pdf.write_bytes(pdf_bytes())
        first = self.render("drawio", source, "--engine-cli", str(engine), "--export", "pdf")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        existing = self.output / "diagram.drawio.pdf"
        previous = existing.read_bytes()
        pdf.write_bytes(pdf_bytes(2))
        mismatch = self.render("drawio", source, "--engine-cli", str(engine), "--export", "pdf")
        self.assertNotEqual(mismatch.returncode, 0, mismatch.stdout)
        self.assertIn("expected 1 PDF pages, read 2", mismatch.stdout)
        self.assertEqual(existing.read_bytes(), previous)

    @unittest.skipUnless(os.environ.get("PROJECT_DOCS_DESKTOP_TESTS") == "1"
                         and (os.environ.get("DRAWIO_OFFICIAL_CLI") or shutil.which("drawio")),
                         "official multi-page draw.io acceptance runs in renderer CI")
    def test_official_drawio_exports_distinct_views_for_every_page(self):
        import base64
        import zlib
        from urllib.parse import quote

        def model(label):
            return ('<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
                    f'<UserObject id="a" label="{label}"><mxCell vertex="1" parent="1">'
                    '<mxGeometry x="20" y="30" width="200" height="50" as="geometry"/>'
                    '</mxCell></UserObject></root></mxGraphModel>')

        source = self.root / "pages.drawio"
        compressor = zlib.compressobj(wbits=-15)
        data = compressor.compress(quote(model("SECOND_PAGE_SAMPLE"), safe="").encode()) + compressor.flush()
        source.write_text('<mxfile host="Electron"><diagram id="a" name="First">' + model("FIRST_PAGE_SAMPLE")
                          + '</diagram><diagram id="b" name="Second">' + base64.b64encode(data).decode()
                          + '</diagram></mxfile>')
        engine = os.environ.get("DRAWIO_OFFICIAL_CLI") or shutil.which("drawio")
        rendered = self.render("drawio", source, "--engine-cli", engine,
                               "--export", "svg", "--export", "png", "--export", "pdf")
        self.assertEqual(rendered.returncode, 0, rendered.stdout + rendered.stderr)
        receipt = json.loads(rendered.stdout)
        self.assertEqual(receipt["requestedPages"], {fmt: ["a", "b"] for fmt in ("svg", "png", "pdf")})
        pdf_check = receipt["exportReadChecks"]["diagram.drawio.pdf"]
        self.assertEqual((pdf_check["pages"], pdf_check["pageDecodeCheck"]), (2, "pass"))
        images = [(self.output / f"diagram.drawio.page-{index}.svg").read_text() for index in (1, 2)]
        self.assertIn("FIRST_PAGE_SAMPLE", images[0])
        self.assertNotIn("SECOND_PAGE_SAMPLE", images[0])
        self.assertIn("SECOND_PAGE_SAMPLE", images[1])
        self.assertNotIn("FIRST_PAGE_SAMPLE", images[1])
        first, second = ((self.output / f"diagram.drawio.page-{index}.png").read_bytes() for index in (1, 2))
        self.assertNotEqual(first, second)
        self.assertIsNotNone(shutil.which("pdftotext"), "PDF content acceptance requires Poppler")
        pdf = self.output / "diagram.drawio.pdf"
        for page, expected, unexpected in (("1", "FIRST_PAGE_SAMPLE", "SECOND_PAGE_SAMPLE"),
                                            ("2", "SECOND_PAGE_SAMPLE", "FIRST_PAGE_SAMPLE")):
            body = subprocess.check_output(["pdftotext", "-f", page, "-l", page, str(pdf), "-"], text=True)
            self.assertIn(expected, body)
            self.assertNotIn(unexpected, body)

    def test_drawio_visual_fixture_has_complete_pages_and_visible_labels(self):
        from drawio_quality import check_drawio_quality, drawio_material, read_drawio_pages

        source = SCRIPT.parent / "fixtures/drawio-visual-regression.drawio"
        xml = source.read_bytes()
        pages = read_drawio_pages(xml)
        self.assertEqual([page.id for page in pages], ["approval", "dependencies"])
        quality = check_drawio_quality(xml, pages=pages, flow_layout=True)
        self.assertIn(quality["status"], ("pass", "partial"), quality)
        self.assertIn("核对退款原因、订单状态和原始支付凭证", str(drawio_material(pages, visible_only=True)))

    def test_flow_composition_fixture_aligns_parallel_paths_and_resolves_shared_outcomes(self):
        from drawio_quality import check_drawio_quality, read_drawio_pages

        path = SCRIPT.parent / "fixtures/flow-composition/submission.drawio"
        xml = path.read_bytes()
        [page] = read_drawio_pages(xml)
        report = check_drawio_quality(xml, pages=[page], flow_layout=True)
        self.assertEqual(report["problems"], [], report)
        self.assertEqual(report["layoutWarnings"], [], report)
        self.assertTrue(all("diamond outline" in item or "noncentral edge label" in item
                            for item in report["unchecked"]), report)
        cells = page.cells

        def center(ident, axis, extent):
            geometry = cells[ident].find("mxGeometry")
            return float(geometry.get(axis)) + float(geometry.get(extent)) / 2

        self.assertEqual(len({center(ident, "x", "width") for ident in ("read", "ready", "select")}), 1)
        for left, right in (("quick", "detailed"), ("unique", "compare")):
            self.assertEqual(center(left, "y", "height"), center(right, "y", "height"))
        self.assertEqual(
            {(cell.get("source"), cell.get("target"), cell.get("value"))
             for cell in cells.values() if cell.get("edge") == "1" and cell.get("target") in {"hold", "approved", "partial"}},
            {("unique", "hold", "No unique match"), ("unique", "approved", "Unique match"),
             ("compare", "hold", "No match or over"), ("compare", "approved", "Full match"),
             ("compare", "partial", "Under target")})

    def test_flow_composition_uses_diamond_vertices_and_straight_full_match(self):
        from drawio_quality import read_drawio_pages

        source = SCRIPT.parent / "fixtures/flow-composition/submission.drawio"
        [page] = read_drawio_pages(source.read_bytes())
        cells = page.cells
        for decision in ("ready", "unique", "compare"):
            with self.subTest(decision=decision):
                outgoing_ports = []
                for cell in cells.values():
                    if cell.get("source") != decision:
                        continue
                    style = dict(token.split("=", 1) for token in cell.get("style").split(";") if "=" in token)
                    self.assertEqual(style["exitPerimeter"], "0")
                    outgoing_ports.append((float(style["exitX"]), float(style["exitY"])))
                self.assertEqual(len(outgoing_ports), len(set(outgoing_ports)))
                self.assertTrue(set(outgoing_ports) <= {(0, .5), (.5, 1), (1, .5)})

        edge = cells["compare-approved"]
        self.assertEqual(edge.get("data-flow-route"), "straight-vertical")
        self.assertIn("exitX=0.5;exitY=1;exitPerimeter=0;", edge.get("style"))
        self.assertIn("entryX=0.5;entryY=0;entryPerimeter=0;", edge.get("style"))
        self.assertIsNone(edge.find("mxGeometry/Array[@as='points']"))
        decision, result = [cells[ident].find("mxGeometry") for ident in ("compare", "approved")]
        self.assertEqual(float(decision.get("x")) + float(decision.get("width")) / 2,
                         float(result.get("x")) + float(result.get("width")) / 2)
        self.assertGreater(float(result.get("y")), float(decision.get("y")) + float(decision.get("height")))

    def test_official_flow_composition_exports_preserve_branch_labels(self):
        for engine, extension in (("drawio", "drawio"), ("mermaid", "mmd"),
                                  ("plantuml", "puml"), ("archify", "archify.json")):
            with self.subTest(engine=engine):
                cli = os.environ.get(f"{engine.upper()}_OFFICIAL_CLI")
                if not cli or (engine == "drawio" and os.environ.get("PROJECT_DOCS_DESKTOP_TESTS") != "1"):
                    self.skipTest(f"{engine} official fixture export requires configured renderer acceptance")
                source = SCRIPT.parent / "fixtures" / "flow-composition" / f"submission.{extension}"
                options = {"drawio": ["--flow-layout"], "archify": ["--quality", "showcase"]}.get(engine, [])
                rendered = self.render(engine, source, "--engine-cli", cli, *options, "--export", "svg")
                self.assertEqual(rendered.returncode, 0, rendered.stdout + rendered.stderr)
                receipt = json.loads(rendered.stdout)
                [svg] = [Path(file).read_text() for file in receipt["artifacts"] if file.endswith(".svg")]
                for label in ("No unique match", "Unique match", "No match or over", "Full match", "Under target"):
                    self.assertIn(label, svg, label)
                if engine == "drawio":
                    self.assertEqual(receipt["drawioQuality"]["layoutWarnings"], [])
                if engine == "archify":
                    validation = receipt["officialReceipt"]["validation"]
                    self.assertEqual(validation["compositionProfile"], "showcase")
                    self.assertEqual(validation["warnings"], 0)

    @unittest.skipUnless(os.environ.get("PROJECT_DOCS_DESKTOP_TESTS") == "1"
                         and (os.environ.get("DRAWIO_OFFICIAL_CLI") or shutil.which("drawio")),
                         "official draw.io visual acceptance runs in renderer CI")
    def test_official_drawio_visual_fixture_exports_content_in_page_order(self):
        source = SCRIPT.parent / "fixtures/drawio-visual-regression.drawio"
        engine = os.environ.get("DRAWIO_OFFICIAL_CLI") or shutil.which("drawio")
        rendered = self.render("drawio", source, "--engine-cli", engine, "--flow-layout",
                               "--export", "svg", "--export", "png", "--export", "pdf", "--render-receipt")
        self.assertEqual(rendered.returncode, 0, rendered.stdout + rendered.stderr)
        receipt = json.loads(rendered.stdout)
        if artifacts := os.environ.get("PROJECT_DOCS_DRAWIO_REVIEW_DIR"):
            destination = Path(artifacts)
            destination.mkdir(parents=True, exist_ok=True)
            for path in receipt["artifacts"]:
                shutil.copy2(path, destination)
        self.assertEqual(receipt["requestedPages"], {fmt: ["approval", "dependencies"] for fmt in ("svg", "png", "pdf")})
        self.assertEqual(receipt["exportReadChecks"]["diagram.drawio.pdf"]["pageDecodeCheck"], "pass")
        self.assertIsNotNone(shutil.which("pdftotext"), "PDF content acceptance requires Poppler")
        vectors = [(self.output / f"diagram.drawio.page-{page}.svg").read_text() for page in (1, 2)]
        self.assertIn("核对退款原因、订单状态和原始支付凭证", vectors[0])
        self.assertIn("退款任务", vectors[1])
        markers = (("APPROVAL_LANE", "RETURN_FOR_REVIEW"), ("REFUND_GATEWAY", "RECONCILIATION_CALLBACK"))
        for page, (title, callback) in enumerate(markers, 1):
            body = subprocess.check_output(["pdftotext", "-f", str(page), "-l", str(page),
                                            str(self.output / "diagram.drawio.pdf"), "-"], text=True)
            for marker in (title, callback):
                self.assertIn(marker, vectors[page - 1])
                self.assertIn(marker, body)
            self.assertNotIn(markers[2 - page][0], body)

    def test_rejects_wrong_engine_or_provenance_in_evidence_manifest(self):
        for options, expected in (({"engine": "plantuml"}, "engine"),
                                  ({"provenance": "GUESSED"}, "provenance")):
            with self.subTest(options=options):
                source, source_root, manifest = self.source_backed(**options)
                result = self.render("mermaid", source, "--source-repo", str(source_root),
                                     "--evidence", str(manifest))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stdout + result.stderr)
                self.assertFalse(self.output.exists())

    def test_rejects_source_evidence_outside_repository(self):
        source, source_root, manifest = self.source_backed(path="../outside.java")
        (self.root / "outside.java").write_text("class Asset {}\n", encoding="utf-8")
        result = self.render("mermaid", source, "--source-repo", str(source_root),
                             "--evidence", str(manifest))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("outside source root", result.stdout + result.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_archify_manifest_type_mismatch_before_writing(self):
        source, source_root, manifest = self.source_backed(engine="archify", diagram_type="sequence",
                                                           artifact_quote='"diagram_type": "workflow"')
        source = self.root / "workflow.json"
        source.write_text('{"diagram_type": "workflow", "schema_version": 1}', encoding="utf-8")
        result = self.render("archify", source, "--source-repo", str(source_root),
                             "--evidence", str(manifest))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("diagramType must be workflow", result.stdout + result.stderr)
        self.assertFalse(self.output.exists())

    @unittest.skipUnless(os.environ.get("MERMAID_OFFICIAL_CLI") or shutil.which("mmdc"),
                         "official Mermaid CLI unavailable")
    def test_source_backed_native_diagram_checks_claim_anchors_and_exports(self):
        source, source_root, manifest = self.source_backed()
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        payload["version"] = 2
        payload["claims"][0]["artifactRef"] = "line:2"
        payload["claims"][0]["statement"] = "class Asset"
        manifest.write_text(json.dumps(payload), encoding="utf-8")
        executable = os.environ.get("MERMAID_OFFICIAL_CLI") or shutil.which("mmdc")
        result = self.render("mermaid", source, "--source-repo", str(source_root),
                             "--evidence", str(manifest), "--engine-cli", executable,
                             "--export", "png")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["sourceEvidence"], "anchors_validated")
        self.assertEqual(receipt["claimCoverage"], "complete")
        self.assertEqual(receipt["claimSemantics"], "not_proven")
        self.assertEqual(receipt["claimCount"], 1)
        self.assertEqual(receipt["declaredDiagramType"], "class")
        self.assertIn(str((self.output / "diagram.evidence.json").resolve()), receipt["artifacts"])
        self.assertTrue((self.output / "diagram.mermaid.png").is_file())

    @unittest.skipUnless(os.environ.get("MERMAID_OFFICIAL_CLI") or shutil.which("mmdc"),
                         "official Mermaid CLI unavailable")
    def test_run_without_manifest_removes_stale_evidence_copy(self):
        source, source_root, manifest = self.source_backed()
        executable = os.environ.get("MERMAID_OFFICIAL_CLI") or shutil.which("mmdc")
        first = self.render("mermaid", source, "--source-repo", str(source_root),
                            "--evidence", str(manifest), "--engine-cli", executable)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertTrue((self.output / "diagram.evidence.json").is_file())
        second = self.render("mermaid", source, "--engine-cli", executable)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertFalse((self.output / "diagram.evidence.json").exists())

    def test_mermaid_material_keeps_business_statements_after_header_and_styles(self):
        from render_native_diagram import _material_refs

        source = self.root / "flow.mmd"
        for diagram, expected in (
            ("flowchart LR; Request --> Review;\nReview --> Approve\n",
             {"line:1": "Request --> Review", "line:2": "Review --> Approve"}),
            ('flowchart LR; A["long; label"] --> B; B --> C;\n',
             {"line:1:statement:1": 'A["long; label"] --> B', "line:1:statement:2": "B --> C"}),
            ("flowchart LR\nclassDef marked fill:#fff; pieService --> B;\n%% a comment\n",
             {"line:2": "pieService --> B"}),
        ):
            with self.subTest(diagram=diagram):
                self.assertEqual(_material_refs(source, "mermaid", None, diagram_text=diagram), expected)

    @unittest.skipUnless(os.environ.get("MERMAID_OFFICIAL_CLI") or shutil.which("mmdc"),
                         "official Mermaid CLI unavailable")
    def test_mermaid_compound_flow_relationships_report_partial_coverage(self):
        source, source_root, manifest = self.source_backed()
        source = self.root / "flow.mmd"
        (source_root / "Flow.txt").write_text("Input calls Validate.\n")
        cases = (
            ('A["Input"] --> B["Validate"] --> C["Publish"]', "partial"),
            ('A["Input"] --> B["Validate"] & C["Publish"]', "partial"),
            ('A["Input"] -->|"A --> B & C"| B["Validate"]', "complete"),
            ('A["Input"] --> B["Validate"]', "complete"),
        )
        for statement, expected in cases:
            with self.subTest(statement=statement):
                source.write_text(f"flowchart LR\n    {statement}\n")
                manifest.write_text(json.dumps({
                    "version": 2, "engine": "mermaid", "diagramType": "flowchart",
                    "claims": [{"artifactRef": "line:2", "artifactQuote": statement,
                                "statement": "Input calls Validate.", "provenance": "EXTRACTED",
                                "evidence": [{"path": "Flow.txt", "line": 1, "quote": "Input calls Validate."}]}],
                }))
                result = self.render("mermaid", source, "--source-repo", str(source_root),
                                     "--evidence", str(manifest), "--export", "svg")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["claimCoverage"], expected)
                self.assertEqual(report.get("compoundStatements", []), ["line:2"] if expected == "partial" else [])

    @unittest.skipUnless(os.environ.get("MERMAID_OFFICIAL_CLI") or shutil.which("mmdc"),
                         "official Mermaid CLI unavailable")
    def test_mermaid_source_coverage_requires_the_edge_on_the_header_line(self):
        source, source_root, manifest = self.source_backed()
        source = self.root / "flow.mmd"
        source.write_text("flowchart LR; Request --> Review;\nReview --> Approve\n")
        (source_root / "Flow.txt").write_text("Request --> Review\nReview --> Approve\n")

        def claim(line, edge):
            return {"artifactRef": f"line:{line}", "artifactQuote": edge, "statement": edge,
                    "provenance": "EXTRACTED", "evidence": [{"path": "Flow.txt", "line": line, "quote": edge}]}

        payload = {"version": 2, "engine": "mermaid", "diagramType": "flowchart",
                   "claims": [claim(2, "Review --> Approve")]}
        manifest.write_text(json.dumps(payload))
        options = ("--source-repo", str(source_root), "--evidence", str(manifest), "--export", "svg")
        result = self.render("mermaid", source, *options)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("lacks claims for: line:1", result.stderr)
        self.assertFalse(self.output.exists())
        payload["claims"].append(claim(1, "Request --> Review"))
        manifest.write_text(json.dumps(payload))
        result = self.render("mermaid", source, *options)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["claimCoverage"], "complete")
        self.assertIn("Request", (self.output / "diagram.mermaid.svg").read_text())

    def test_rejects_wrong_native_extension_before_writing(self):
        source = self.root / "diagram.txt"
        source.write_text("classDiagram\nA <|-- B\n", encoding="utf-8")
        result = self.render("mermaid", source)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(".mmd", result.stdout + result.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_unknown_archify_type_before_writing(self):
        source = self.root / "unknown.json"
        source.write_text('{"diagram_type":"unknown","schema_version":1}', encoding="utf-8")
        result = self.render("archify", source, "--engine-cli", str(self.root / "missing-archify"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsupported Archify diagram_type", result.stdout + result.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_archify_quality_flag_for_other_engines(self):
        source = self.root / "diagram.mmd"
        source.write_text("flowchart LR\nA-->B\n", encoding="utf-8")
        result = self.render("mermaid", source, "--quality", "showcase")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Archify", result.stdout + result.stderr)
        self.assertFalse(self.output.exists())

    @unittest.skipUnless(os.environ.get("ARCHIFY_OFFICIAL_CLI"), "official Archify fixture renderer unavailable")
    def test_archify_quality_follows_source_with_explicit_cli_override(self):
        fixture = SCRIPT.parent / "fixtures/flow-composition/submission.archify.json"
        source = self.root / "workflow.archify.json"
        specification = json.loads(fixture.read_text())
        for declared, overrides, expected in (("showcase", [], "showcase"),
                                               ("showcase", ["--quality", "standard"], "standard"),
                                               (None, [], "standard")):
            with self.subTest(declared=declared, overrides=overrides):
                specification["meta"].pop("quality_profile", None)
                if declared:
                    specification["meta"]["quality_profile"] = declared
                source.write_text(json.dumps(specification))
                result = self.render("archify", source, *overrides)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["officialReceipt"]["validation"]["compositionProfile"],
                                 expected)

    @unittest.skipUnless(os.environ.get("MERMAID_OFFICIAL_CLI") or shutil.which("mmdc"),
                         "official Mermaid CLI unavailable")
    def test_official_mermaid_class_diagram_native_export(self):
        source = self.root / "classes.mmd"
        source.write_text("classDiagram\n  class Asset\n  class Event\n  Asset --> Event : creates\n",
                          encoding="utf-8")
        executable = os.environ.get("MERMAID_OFFICIAL_CLI") or shutil.which("mmdc")
        result = self.render("mermaid", source, "--engine-cli", executable, "--export", "png")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["officialCheck"], "pass")
        self.assertEqual(receipt["sourceEvidence"], "not_checked")
        self.assertIn(str((self.output / "diagram.mermaid.png").resolve()), receipt["artifacts"])
        self.assertTrue((self.output / "diagram.mmd").read_text().startswith("classDiagram"))

    @unittest.skipUnless(os.environ.get("MERMAID_OFFICIAL_CLI") or shutil.which("mmdc"),
                         "official Mermaid CLI unavailable")
    def test_official_mermaid_fork_example_shares_port_and_aligns_branches(self):
        guide = SCRIPT.parent.parent / "skills/project-docs-diagram/references/native-diagrams.md"
        example = re.search(r"^```mermaid\n(.*?)^```", guide.read_text(encoding="utf-8"), re.M | re.S)
        self.assertIsNotNone(example, "The rendered fork example must be available in the guide")
        source = self.root / "fork.mmd"
        source.write_text(example.group(1), encoding="utf-8")
        executable = os.environ.get("MERMAID_OFFICIAL_CLI") or shutil.which("mmdc")
        result = self.render("mermaid", source, "--engine-cli", executable, "--export", "svg")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        svg = ET.parse(self.output / "diagram.mermaid.svg").getroot()
        paths = {node.attrib["data-id"]: node for node in svg.iter()
                 if "flowchart-link" in node.get("class", "").split()}
        labels = {node.get("data-id"): "".join(node.itertext()).strip() for node in svg.iter()
                  if node.get("class") == "label" and node.get("data-id") in paths}
        self.assertEqual(labels, {
            "L_order_stock_0": "同步调用",
            "L_order_queue_0": "发布消息",
            "L_queue_notify_0": "消费消息",
        })
        markers = {node.get("id") for node in svg.iter("{http://www.w3.org/2000/svg}marker")}
        number = re.compile(r"-?\d+(?:\.\d+)?")

        def arrow_points(edge):
            path = paths[edge]
            marker = path.get("marker-end", "").removeprefix("url(#").removesuffix(")")
            self.assertIn(marker, markers, edge)
            coords = [float(value) for value in number.findall(path.attrib["d"])]
            return list(zip(coords[::2], coords[1::2]))

        left = arrow_points("L_order_stock_0")
        right = arrow_points("L_order_queue_0")
        centers = {}
        for node in svg.iter():
            if "node" in node.get("class", "").split():
                name = node.attrib["id"].rsplit("-", 2)[1]
                centers[name] = float(number.search(node.attrib["transform"])[0])
        self.assertEqual(left[0], right[0])
        self.assertAlmostEqual(left[0][0], centers["order"])
        self.assertEqual(left[0][0], left[1][0])
        self.assertEqual(right[0][0], right[1][0])
        self.assertLess(left[-1][0], left[0][0])
        self.assertGreater(right[-1][0], right[0][0])
        self.assertEqual(len(left), len(right))
        for (left_x, left_y), (right_x, right_y) in zip(left, right):
            self.assertAlmostEqual(left_x + right_x, 2 * left[0][0])
            self.assertAlmostEqual(left_y, right_y)
        self.assertEqual(left[-2][0], left[-1][0])
        self.assertEqual(right[-2][0], right[-1][0])
        self.assertAlmostEqual(left[-1][0], centers["stock"])
        self.assertAlmostEqual(right[-1][0], centers["queue"])
        self.assertAlmostEqual(right[-1][0], centers["notify"])
        self.assertTrue(all(x == right[-1][0] for x, _ in arrow_points("L_queue_notify_0")))

    @unittest.skipUnless(os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml"),
                         "official PlantUML CLI unavailable")
    def test_official_plantuml_activity_diagram_native_validation(self):
        source = self.root / "activity.puml"
        source.write_text("@startuml\nstart\n:Receive request;\nstop\n@enduml\n", encoding="utf-8")
        executable = os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml")
        result = self.render("plantuml", source, "--engine-cli", executable)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["officialCheck"], "pass")
        self.assertTrue((self.output / "diagram.puml").is_file())

    @unittest.skipUnless(os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml"),
                         "official PlantUML CLI unavailable")
    def test_official_plantuml_class_diagram_exports_with_graphviz(self):
        source = self.root / "classes.puml"
        source.write_text("@startuml\nclass Order\nclass Item\nOrder --> Item\n@enduml\n")
        executable = os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml")
        result = self.render("plantuml", source, "--engine-cli", executable, "--export", "svg")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("<svg", (self.output / "diagram.plantuml.svg").read_text())

    @unittest.skipUnless(os.environ.get("PROJECT_DOCS_DESKTOP_TESTS") == "1" and (os.environ.get("DRAWIO_OFFICIAL_CLI") or shutil.which("drawio")),
                         "desktop acceptance requires PROJECT_DOCS_DESKTOP_TESTS=1 and draw.io")
    def test_official_drawio_freeform_diagram_native_export(self):
        source = self.root / "freeform.drawio"
        source.write_text('<mxfile><diagram id="one" name="One"><mxGraphModel><root>'
                          '<mxCell id="0"/><mxCell id="1" parent="0"/>'
                          '<mxCell id="n" value="Node" vertex="1" parent="1">'
                          '<mxGeometry x="40" y="40" width="140" height="60" as="geometry"/>'
                          '</mxCell></root></mxGraphModel></diagram></mxfile>', encoding="utf-8")
        executable = os.environ.get("DRAWIO_OFFICIAL_CLI") or shutil.which("drawio")
        result = self.render("drawio", source, "--engine-cli", executable, "--export", "png", "--export", "pdf")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.output / "diagram.drawio.png").is_file())
        pdf_check = json.loads(result.stdout)["exportReadChecks"]["diagram.drawio.pdf"]
        self.assertEqual((pdf_check["pages"], pdf_check["pageDecodeCheck"]), (1, "pass"))

    @unittest.skipUnless(ARCHIFY_EXAMPLES and ARCHIFY_EXAMPLES.is_dir(),
                         "official Archify CLI/examples unavailable")
    def test_official_archify_accepts_all_five_native_modes(self):
        examples = {"architecture": "web-app.architecture.json",
                    "workflow": "incident-response.workflow.json",
                    "sequence": "cache-miss-request.sequence.json",
                    "dataflow": "event-stream.dataflow.json",
                    "lifecycle": "agent-run.lifecycle.json"}
        executable = ARCHIFY_CLI
        for kind, filename in examples.items():
            with self.subTest(kind=kind):
                self.output = self.root / kind
                result = self.render("archify", ARCHIFY_EXAMPLES / filename,
                                     "--engine-cli", executable,
                                     *(["--export", "png"] if kind == "architecture" else []))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt["diagramType"], kind)
                self.assertEqual(receipt["officialCheck"], "pass")
                self.assertTrue((self.output / "diagram.archify.html").is_file())
                if kind == "architecture":
                    self.assertTrue((self.output / "diagram.archify.png").is_file())

    @unittest.skipUnless(os.environ.get("MERMAID_OFFICIAL_CLI") or shutil.which("mmdc"),
                         "official Mermaid CLI unavailable")
    def test_invalid_native_source_keeps_previous_export_unclaimed(self):
        source = self.root / "broken.mmd"
        source.write_text("this is not Mermaid syntax\n", encoding="utf-8")
        self.output.mkdir()
        stale = self.output / "diagram.mermaid.png"
        stale.write_bytes(b"old")
        executable = os.environ.get("MERMAID_OFFICIAL_CLI") or shutil.which("mmdc")
        result = self.render("mermaid", source, "--engine-cli", executable, "--export", "png")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(stale.read_bytes(), b"old")
        self.assertEqual(json.loads(result.stdout)["artifacts"], [])


class NativeDeliveryTransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.output = self.root / 'out'
        self.output.mkdir()
        self.old = {'diagram.mmd': b'flowchart LR\n Old --> Good\n',
                    'diagram.mermaid.svg': b'old SVG', 'diagram.mermaid.png': b'old PNG',
                    'diagram.evidence.json': b'{"old": true}', 'notes.txt': b'keep me'}
        import hashlib
        self.old['.native-delivery.json'] = json.dumps({'schemaVersion': 1, 'engines': {'mermaid': {
            name: hashlib.sha256(data).hexdigest() for name, data in self.old.items() if name != 'notes.txt'
        }}}).encode()
        for name, data in self.old.items():
            (self.output / name).write_bytes(data)
        self.source = self.root / 'new.mmd'
        self.source.write_text('flowchart LR\n New --> Good\n')
        self.cli = self.root / 'renderer'
        self.cli.write_text('#!' + sys.executable + '\n' +
            "import pathlib,sys\n" +
            "source=pathlib.Path(sys.argv[sys.argv.index('-i')+1])\n" +
            "target=pathlib.Path(sys.argv[sys.argv.index('-o')+1])\n" +
            "if 'FAIL' in source.read_text() or target.suffix=='.png': sys.exit(2)\n" +
            "target.write_text('<svg xmlns=\"http://www.w3.org/2000/svg\"><text>Fixture</text></svg>')\n")
        self.cli.chmod(0o755)

    def run_cli(self, *exports):
        argv = [sys.executable, str(SCRIPT), '--engine', 'mermaid', '--input', str(self.source),
                '--output', str(self.output), '--engine-cli', str(self.cli)]
        for fmt in exports:
            argv += ['--export', fmt]
        result = subprocess.run(argv, text=True, capture_output=True)
        return result, json.loads(result.stdout)

    def assert_old_bundle(self):
        self.assertEqual({p.name: p.read_bytes() for p in self.output.iterdir()}, self.old)

    def test_engine_failure_preserves_previous_bundle(self):
        self.source.write_text('FAIL')
        result, report = self.run_cli('svg')
        self.assertEqual(result.returncode, 1)
        self.assertFalse(report['valid'])
        self.assertEqual(report['artifacts'], [])
        self.assert_old_bundle()

    def test_late_export_failure_preserves_previous_bundle(self):
        result, report = self.run_cli('svg', 'png')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report['exportCheck'], 'fail')
        self.assertEqual(report['artifacts'], [])
        self.assert_old_bundle()

    def test_first_failed_delivery_does_not_publish_partial_directory(self):
        shutil.rmtree(self.output)
        self.source.write_text('FAIL')
        result, report = self.run_cli('svg')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report['artifacts'], [])
        self.assertFalse(self.output.exists())

    def test_success_replaces_only_managed_artifacts_and_returns_final_paths(self):
        result, report = self.run_cli('svg')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.output / 'diagram.mmd').read_text(), self.source.read_text())
        self.assertFalse((self.output / 'diagram.evidence.json').exists())
        self.assertFalse((self.output / 'diagram.mermaid.png').exists())
        self.assertEqual((self.output / 'notes.txt').read_bytes(), b'keep me')
        self.assertEqual(set(report['artifacts']),
                         {str(self.output / 'diagram.mmd'), str(self.output / 'diagram.mermaid.svg')})
        self.assertTrue(all(Path(path).is_file() for path in report['artifacts']))

    def test_native_report_acknowledges_publication_after_cleanup_fails(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch
        from render_native_diagram import main

        unlink = Path.unlink
        cleanup = tempfile.TemporaryDirectory.cleanup

        def fail_guard(path, *args, **kwargs):
            if path.name == "out.native-publish.lock":
                raise PermissionError("injected guard cleanup failure")
            return unlink(path, *args, **kwargs)

        def fail_stage(directory):
            cleanup(directory)
            if Path(directory.name).name.startswith("native-delivery-"):
                raise PermissionError("injected staging cleanup failure")

        stdout = StringIO()
        with (patch.object(Path, "unlink", fail_guard),
              patch.object(tempfile.TemporaryDirectory, "cleanup", fail_stage), redirect_stdout(stdout)):
            status = main(["--engine", "mermaid", "--input", str(self.source), "--output", str(self.output),
                           "--engine-cli", str(self.cli), "--export", "svg"])
        self.assertEqual((self.output / "diagram.mmd").read_text(), self.source.read_text())
        report = json.loads(stdout.getvalue())
        self.assertEqual(status, 0, report)
        self.assertTrue(report["valid"])
        self.assertIn(str(self.output / "diagram.mmd"), report["artifacts"])
        self.assertCountEqual(report["cleanupWarnings"],
                              ["injected guard cleanup failure", "injected staging cleanup failure"])

    def test_legacy_matching_output_is_preserved_and_not_adopted(self):
        (self.output / ".native-delivery.json").unlink()
        (self.output / "diagram.mmd").write_bytes(self.source.read_bytes())
        (self.output / "diagram.mermaid.svg").unlink()
        result, report = self.run_cli("svg")
        self.assertEqual(result.returncode, 0, report)
        self.assertEqual((self.output / "diagram.mermaid.png").read_bytes(), self.old["diagram.mermaid.png"])
        self.assertEqual((self.output / "diagram.evidence.json").read_bytes(), self.old["diagram.evidence.json"])
        before = {path.name: path.read_bytes() for path in self.output.iterdir()}
        self.source.write_text("flowchart LR\n Different --> Good\n")
        result, report = self.run_cli("svg")
        self.assertNotEqual(result.returncode, 0, report)
        self.assertIn("unowned", " ".join(report["problems"]))
        self.assertEqual({path.name: path.read_bytes() for path in self.output.iterdir()}, before)

    def test_inputs_changed_by_renderer_cannot_be_published(self):
        for target in ("anchor", "manifest", "diagram", "include"):
            with self.subTest(target=target), tempfile.TemporaryDirectory(dir=self.root) as directory:
                root = Path(directory)
                delivery = root / "delivery"
                diagram, include, anchor, manifest = (root / name for name in
                    ("main.puml", "steps.puml", "Rule.py", "evidence.json"))
                diagram.write_text("@startuml\n!include steps.puml\n@enduml\n")
                include.write_text("class Approved\n")
                anchor.write_text("approved = True\n")
                evidence = {"version": 2, "engine": "plantuml", "diagramType": "class", "claims": [{
                    "artifactRef": "include:steps.puml:line:1", "artifactQuote": "class Approved",
                    "statement": "Approval", "provenance": "INFERRED",
                    "evidence": [{"path": "Rule.py", "line": 1, "quote": "approved = True"}]}]}
                manifest.write_text(json.dumps(evidence))
                inputs = {"anchor": anchor, "manifest": manifest, "diagram": diagram, "include": include}
                original = inputs[target].read_bytes()
                engine = root / "renderer"
                engine.write_text("#!" + sys.executable + "\nimport pathlib,sys\n"
                    "source=pathlib.Path(sys.argv[-1])\n"
                    "assert (source.parent/'steps.puml').read_text() == 'class Approved\\n'\n")
                engine.chmod(0o755)
                argv = [sys.executable, str(SCRIPT), "--input", str(diagram), "--output", str(delivery),
                        "--source-repo", str(root), "--evidence", str(manifest),
                        "--engine", "plantuml", "--engine-cli", str(engine)]
                first = subprocess.run(argv, text=True, capture_output=True)
                self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
                before = {p.relative_to(delivery): p.read_bytes() for p in delivery.rglob("*") if p.is_file()}
                engine.write_text(engine.read_text() + f"pathlib.Path({str(inputs[target])!r}).write_bytes(b'changed')\n")
                refused = subprocess.run(argv, text=True, capture_output=True)
                self.assertNotEqual(refused.returncode, 0, refused.stdout + refused.stderr)
                report = json.loads(refused.stdout)
                self.assertEqual(report["publicationCheck"], "fail")
                self.assertNotEqual(report["sourceEvidence"], "anchors_validated")
                self.assertIn(inputs[target].name, " ".join(report["problems"]))
                self.assertEqual({p.relative_to(delivery): p.read_bytes() for p in delivery.rglob("*") if p.is_file()}, before)
                inputs[target].write_bytes(original)

    def test_publication_failure_restores_previous_bundle(self):
        import contextlib
        import io
        from unittest.mock import patch
        import render_native_diagram as renderer
        replace = Path.replace
        def fail_publish(path, target):
            if path.parent.name == 'bundle' and Path(target).name == 'diagram.mermaid.svg':
                raise OSError('simulated publish failure')
            return replace(path, target)
        stdout = io.StringIO()
        with patch.object(Path, 'replace', fail_publish), contextlib.redirect_stdout(stdout):
            code = renderer.main(['--engine', 'mermaid', '--input', str(self.source),
                                  '--output', str(self.output), '--engine-cli', str(self.cli), '--export', 'svg'])
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(stdout.getvalue())['valid'])
        self.assert_old_bundle()

    def test_publication_preserves_files_added_or_edited_during_rendering(self):
        self.cli.write_text(self.cli.read_text() +
                            f'\npathlib.Path({str(self.output / "notes.txt")!r}).write_text("edited")\n'
                            f'pathlib.Path({str(self.output / "new.txt")!r}).write_text("new")\n')
        result, report = self.run_cli('svg')
        self.assertEqual(result.returncode, 0, result.stderr or report)
        self.assertEqual((self.output / 'notes.txt').read_text(), 'edited')
        self.assertEqual((self.output / 'new.txt').read_text(), 'new')

    def test_plantuml_rejects_includes_overlapping_delivery_paths_before_rendering(self):
        import contextlib
        import io
        from unittest.mock import patch
        import render_native_diagram as renderer

        for name in ('diagram.puml', 'Diagram.PUML', 'diagram.puml/local.puml',
                     'diagram.plantuml.svg', 'diagram.evidence.json', '.native-includes.json'):
            with self.subTest(name=name), tempfile.TemporaryDirectory(dir=self.root) as directory:
                source = Path(directory) / 'main.puml'
                dependency = source.parent / name
                dependency.parent.mkdir(parents=True, exist_ok=True)
                dependency.write_text('class Dependency\n')
                source.write_text(f'@startuml\n!include {name}\nclass Main\n@enduml\n')
                stdout = io.StringIO()
                with patch.object(renderer, '_check_diagram', return_value=None) as render, \
                     contextlib.redirect_stdout(stdout):
                    code = renderer.main(['--engine', 'plantuml', '--input', str(source),
                                          '--output', str(self.output), '--engine-cli', str(self.cli)])
                render.assert_not_called()
                self.assertEqual(code, 1)
                report = json.loads(stdout.getvalue())
                self.assertEqual(report['officialCheck'], 'not_run')
                self.assertIn(name, str(report['problems']))
                self.assert_old_bundle()

    def test_other_engine_keeps_plantuml_source_and_its_includes(self):
        import contextlib
        import io
        from unittest.mock import patch
        import render_native_diagram as renderer

        source = self.root / 'source.puml'
        source.write_text('@startuml\n!include links.puml\nclass Asset\n@enduml\n')
        (self.root / 'links.puml').write_text('Asset --> Ledger\n')
        with patch.object(renderer, 'find_engine', return_value=str(self.cli)), \
             patch.object(renderer, '_check_diagram', return_value=None), contextlib.redirect_stdout(io.StringIO()):
            for engine, native in (('plantuml', source), ('mermaid', self.source)):
                self.assertEqual(renderer.main(['--engine', engine, '--input', str(native),
                                                '--output', str(self.output)]), 0)
        self.assertIn('!include links.puml', (self.output / 'diagram.puml').read_text())
        self.assertTrue((self.output / 'links.puml').is_file())

    def test_publication_detects_outside_edits_and_preserves_their_bytes(self):
        import contextlib
        import io
        from unittest.mock import patch
        import render_native_diagram as renderer

        def edit_live_directory():
            (self.output / 'notes.txt').write_text('Concurrent edit')
            (self.output / 'new-note.txt').write_text('Concurrent addition')

        replace = Path.replace
        def edit_during_staging(path, target):
            result = replace(path, target)
            if path.parent.name == 'bundle' and Path(target).name == 'diagram.mermaid.svg':
                edit_live_directory()
            return result

        exchange = renderer._exchange_directories
        def edit_at_exchange(staged, destination):
            edit_live_directory()
            exchange(staged, destination)

        command = ['--engine', 'mermaid', '--input', str(self.source), '--output', str(self.output),
                   '--engine-cli', str(self.cli), '--export', 'svg']
        for during_staging, intervention in (
                (True, patch.object(Path, 'replace', edit_during_staging)),
                (False, patch.object(renderer, '_exchange_directories', edit_at_exchange))):
            with self.subTest(during_staging=during_staging):
                report = io.StringIO()
                with intervention, contextlib.redirect_stdout(report):
                    self.assertEqual(renderer.main(command), 1, report.getvalue())
                failure = json.loads(report.getvalue())
                self.assertEqual(failure['publicationCheck'], 'fail')
                if during_staging:
                    preserved = self.output
                    self.assertEqual((self.output / 'diagram.mmd').read_bytes(), self.old['diagram.mmd'])
                else:
                    preserved = Path(failure['recoveryBackup'])
                    self.assertEqual((self.output / 'diagram.mmd').read_bytes(), self.source.read_bytes())
                self.assertEqual((preserved / 'notes.txt').read_text(), 'Concurrent edit')
                self.assertEqual((preserved / 'new-note.txt').read_text(), 'Concurrent addition')
                if during_staging:
                    (self.output / 'notes.txt').write_bytes(self.old['notes.txt'])
                    (self.output / 'new-note.txt').unlink()

    def test_competing_publication_cannot_mix_source_and_svg(self):
        import contextlib
        import io
        import threading
        from unittest.mock import patch
        import render_native_diagram as renderer
        second = self.root / 'second.mmd'
        second.write_text('flowchart LR\n Second --> Good\n')
        self.cli.write_text(self.cli.read_text().replace(
            '<text>Fixture</text>', "<text>'+source.read_text().split()[2]+'</text>"))
        pause, resume = threading.Event(), threading.Event()
        replace = Path.replace
        errors = []
        results = {}

        def interleave(path, target):
            if threading.current_thread().name == 'first-publisher' and (
                    path.parent.name == 'bundle' and Path(target).name == 'diagram.mmd'):
                pause.set()
                if not resume.wait(10):
                    raise OSError('fixture publication timed out')
            return replace(path, target)

        def publish(source, key):
            try:
                results[key] = renderer.main(['--engine', 'mermaid', '--input', str(source),
                    '--output', str(self.output), '--engine-cli', str(self.cli), '--export', 'svg'])
            except Exception as error:
                errors.append(error)

        with patch.object(Path, 'replace', interleave), contextlib.redirect_stdout(io.StringIO()):
            first = threading.Thread(name='first-publisher', target=publish, args=(self.source, 'first'))
            first.start()
            try:
                self.assertTrue(pause.wait(10), errors)
                publish(second, 'second')
            finally:
                resume.set()
                first.join(10)
        self.assertFalse(errors)
        self.assertEqual(results, {'first': 0, 'second': 1})
        self.assertEqual((self.output / 'diagram.mmd').read_text(), self.source.read_text())
        self.assertIn('<text>New</text>', (self.output / 'diagram.mermaid.svg').read_text())
        with contextlib.redirect_stdout(io.StringIO()):
            publish(second, 'retry')
        self.assertEqual(results['retry'], 0)
        self.assertIn('<text>Second</text>', (self.output / 'diagram.mermaid.svg').read_text())

    @unittest.skipUnless(os.name == 'posix', 'requires POSIX process termination')
    def test_reader_and_terminated_writer_see_complete_old_generation_before_switch(self):
        barrier = self.root / 'staged'
        launcher = self.root / 'publisher.py'
        launcher.write_text(
            'import sys, time\nfrom pathlib import Path\n'
            f'sys.path.insert(0, {str(SCRIPT.resolve().parent)!r})\n'
            'from render_native_diagram import main\n'
            'replace = Path.replace\n'
            'def pause_after_svg(path, target):\n'
            '    result = replace(path, target)\n'
            '    if path.parent.name == "bundle" and Path(target).name == "diagram.mermaid.svg":\n'
            f'        Path({str(barrier)!r}).touch()\n'
            '        time.sleep(30)\n'
            '    return result\n'
            'Path.replace = pause_after_svg\n'
            'raise SystemExit(main(sys.argv[1:]))\n')
        with subprocess.Popen([sys.executable, '-B', str(launcher), '--engine', 'mermaid',
                               '--input', str(self.source), '--output', str(self.output),
                               '--engine-cli', str(self.cli), '--export', 'svg'],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            import time
            try:
                deadline = time.monotonic() + 10
                while not barrier.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(barrier.exists(), 'publisher never reached the SVG staging barrier')
                visible = {path.name: path.read_bytes() for path in self.output.iterdir()}
            finally:
                if process.poll() is None:
                    process.terminate()
                process.communicate(timeout=10)
        self.assertEqual(visible, self.old)
        self.assert_old_bundle()
        result, report = self.run_cli('svg')
        self.assertEqual(result.returncode, 0, result.stderr or report)
        self.assertEqual((self.output / 'diagram.mmd').read_bytes(), self.source.read_bytes())

    def test_timeout_preserves_previous_bundle(self):
        import contextlib
        import io
        from unittest.mock import patch
        import render_native_diagram as renderer
        stdout = io.StringIO()
        with patch('subprocess.run', side_effect=subprocess.TimeoutExpired('renderer', 120)), \
                contextlib.redirect_stdout(stdout):
            code = renderer.main(['--engine', 'mermaid', '--input', str(self.source),
                                  '--output', str(self.output), '--engine-cli', str(self.cli)])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(stdout.getvalue())['artifacts'], [])
        self.assert_old_bundle()

    def test_archify_delivery_and_export_failures_preserve_previous_bundle(self):
        import contextlib
        import io
        from unittest.mock import patch
        import render_native_diagram as renderer
        source = self.root / 'workflow.json'
        source.write_text('{"diagram_type":"workflow"}')
        def deliver(argv, **kwargs):
            Path(argv[4]).write_text('<html>new</html>')
            return subprocess.CompletedProcess(argv, 0, '{"ok":true,"command":"deliver"}', '')
        for result, exports in ((subprocess.CompletedProcess([], 2, '{}', 'failed'), []), (deliver, ['--export', 'png'])):
            stdout = io.StringIO()
            kwargs = {'side_effect': result} if callable(result) else {'return_value': result}
            with self.subTest(exports=exports), patch('subprocess.run', **kwargs), \
                    patch.object(renderer, '_archify_export', return_value=([], 'export failed')), \
                    contextlib.redirect_stdout(stdout):
                code = renderer.main(['--engine', 'archify', '--input', str(source),
                                      '--output', str(self.output), '--engine-cli', str(self.cli), *exports])
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(stdout.getvalue())['artifacts'], [])
            self.assert_old_bundle()

    def test_input_inside_output_and_unrelated_symlink_survive_success(self):
        self.source = self.output / 'diagram.mmd'
        (self.output / 'notes-link').symlink_to('notes.txt')
        result, report = self.run_cli('svg')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(report['valid'])
        self.assertEqual(self.source.read_bytes(), self.old['diagram.mmd'])
        self.assertTrue((self.output / 'notes-link').is_symlink())
        self.assertEqual((self.output / 'notes-link').read_bytes(), b'keep me')


if __name__ == "__main__":
    unittest.main()
