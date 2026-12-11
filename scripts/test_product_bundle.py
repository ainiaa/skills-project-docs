"""Portable product evidence: references, freshness, and explicit limits."""
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path

if __package__:
    from .diagram_dependency import drawing_module, installed_runtime
    from .test_product_docs import PRD, HTML, ROOT
else:
    from diagram_dependency import drawing_module, installed_runtime
    from test_product_docs import PRD, HTML, ROOT


def artifact(path):
    return {"path": ("evidence/" if path.parent.name == "evidence" else "") + path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


class ProductBundleTests(unittest.TestCase):
    def require_browser(self):
        try:
            result = subprocess.run(['node', str(ROOT / 'scripts/product_browser.mjs'), '--doctor'],
                                    capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired) as error:
            self.skipTest('Browser diagnosis unavailable: ' + str(error))
        if result.returncode:
            self.skipTest('Browser runtime unavailable: ' + (result.stderr or result.stdout).strip())

    def test_browser_preflight_uses_diagnostics_and_preserves_unavailable_reason(self):
        with patch('subprocess.run') as run:
            run.return_value = subprocess.CompletedProcess([], 0, '{"result":"ready"}', '')
            self.require_browser()
            self.assertEqual(run.call_args.args[0][-1], '--doctor')
            for reason in ('Desktop .app browser is blocked', 'Puppeteer unavailable'):
                run.return_value = subprocess.CompletedProcess([], 2, '', reason)
                with self.assertRaisesRegex(unittest.SkipTest, reason):
                    self.require_browser()
            for error in (FileNotFoundError('node unavailable'), subprocess.TimeoutExpired('node', 15)):
                run.side_effect = error
                with self.assertRaisesRegex(unittest.SkipTest, 'Browser diagnosis unavailable'):
                    self.require_browser()

    def test_shared_confirmation_original_is_parsed_once(self):
        import product_bundle

        identity = {"schemaVersion": 1, "requirementCode": "REQ-1", "productVersion": "v1"}
        observation = {"path": "observations.json", "sha256": "a" * 64}
        base = {**identity, "observationsSha256": observation["sha256"]}
        decision = {"requirement": "FR-1", "condition": "input", "expected": "output", "verdict": "",
                    "confirmedBy": "Reviewer", "decision": "proceed_with_target"}
        cases = ("AC-1", "AC-2")
        def write(name, decisions):
            path = self.root / name
            path.write_text(json.dumps({**base, "decisions": decisions}))
            return artifact(path)
        source = write("minutes.json", {ac: {**decision, "assertions": {"/count": 1}, "note": ac} for ac in cases})
        index = write("confirmation.json", {ac: {**decision, "record": {**source, "quote": ac}} for ac in cases})
        with patch.object(product_bundle, "handoff_receipt", wraps=product_bundle.handoff_receipt) as read:
            actual = product_bundle.load_confirmation(self.root, index, observation, [source],
                                                       {"requirementCode": "REQ-1", "version": "v1"})
        self.assertEqual(set(actual), set(cases))
        self.assertEqual([call.args[1] for call in read.call_args_list], [index, source])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="product bundle ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "evidence").mkdir()
        for name, text in {"prd.md": PRD, "prototype.html": HTML, "journey.test.mjs": "// generated assertions", "evidence/shot.png": "mock pixels"}.items():
            (self.root / name).write_text(text)
        self.files = {name: hashlib.sha256((self.root / name).read_bytes()).hexdigest() for name in ("prd.md", "prototype.html", "journey.test.mjs")}
        self.receipt = {"schemaVersion": 1, "tool": "product-browser-v1", "result": "pass",
                        "runnerFingerprint": hashlib.sha256((ROOT / "scripts/product_browser.mjs").read_bytes()).hexdigest(), "exitCode": 0,
                        "tests": 1, "passed": 1, "failed": 0, "skipped": 0, "errors": [],
                        "source": self.files, "test": "journey.test.mjs", "pages": [artifact(self.root / "prototype.html")],
                        "screenshots": [{**artifact(self.root / "evidence/shot.png"), "viewport": {"width": 390, "height": 844}, "role": "approver", "scenario": "AC-001", "page": artifact(self.root / "prototype.html")}]}
        self.bundle = {"schemaVersion": 1, "version": "draft-1", "artifacts": {"prd": artifact(self.root / "prd.md"), "prototype": artifact(self.root / "prototype.html"),
                         "tests": [artifact(self.root / "journey.test.mjs")], "screenshots": [artifact(self.root / "evidence/shot.png")]},
                       "journeys": [{"id": "J1", "requirements": ["FR-001"], "scenarios": ["AC-001", "AC-002", "AC-003"], "test": "journey.test.mjs", "screenshots": ["evidence/shot.png"]}],
                       "browser": "browser.json"}

    def check(self, bundle=None, receipt=None, *, require_prototype=False):
        script = ROOT / "scripts/product_bundle.py"
        self.assertTrue(script.is_file(), "bundle checker missing")
        (self.root / "bundle.json").write_text(json.dumps(bundle or self.bundle))
        if (bundle or self.bundle).get("browser") == "browser.json":
            (self.root / "browser.json").write_text(json.dumps(receipt or self.receipt))
        command = [sys.executable, str(script), "--file", str(self.root / "bundle.json")]
        if require_prototype:
            command.append("--require-prototype")
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["valid"], result.returncode == 0)
        self.assertEqual(report["semanticCheck"], "not_proven")
        return report

    def split_bundle(self, prototype=False):
        from test_product_split import MAIN
        (self.root / 'prd.md').write_text(MAIN.replace('# 报名餐食', '# 退款审批示例'))
        tracking = self.root / 'trace.md'
        tracking.write_text('## 需求追踪\n> 追踪版本：draft-1\n\n' + PRD.split('## 来源与决策', 1)[1])
        self.files.update({'prd.md': artifact(self.root / 'prd.md')['sha256'], 'trace.md': artifact(tracking)['sha256']})
        self.receipt['source'] = dict(self.files)
        bundle = copy.deepcopy(self.bundle) if prototype else {'schemaVersion': 1, 'version': 'draft-1', 'artifacts': {}}
        bundle['artifacts'].update(prd=artifact(self.root / 'prd.md'), tracking=artifact(tracking))
        return bundle

    def test_bundle_accepts_split_document_and_maps_prototype_requirements(self):
        for prototype in (False, True):
            with self.subTest(prototype=prototype):
                bundle = self.split_bundle(prototype)
                result = self.check(bundle)
                self.assertTrue(result['valid'], result)

    def test_legacy_bundle_checks_an_explicit_requirement_code(self):
        for split in (False, True):
            with self.subTest(split=split):
                prd = self.root / 'prd.md'
                if split:
                    manifest = self.split_bundle()
                    document = self.root / 'trace.md'
                    version = '> 追踪版本：draft-1'
                    kind = 'tracking'
                else:
                    manifest = {'schemaVersion': 1, 'version': 'draft-1', 'artifacts': {'prd': artifact(prd)}}
                    document, version, kind = prd, '> 产品版本：draft-1', 'prd'
                document.write_text(document.read_text().replace(version, version + '\n> 需求编码：REQ-CURRENT'))
                manifest['artifacts'][kind] = artifact(document)
                self.assertTrue(self.check(manifest)['valid'])
                manifest['requirementCode'] = 'REQ-CURRENT'
                self.assertTrue(self.check(manifest)['valid'])
                manifest['requirementCode'] = 'REQ-OTHER'
                result = self.check(manifest)
                self.assertFalse(result['valid'], result)
                self.assertIn('需求编码', '\n'.join(result['problems']))

    def test_split_tracking_hash_version_and_link_are_required(self):
        bundle = self.split_bundle()
        original = (self.root / 'trace.md').read_text()
        for change in ('hash', 'version', 'link', 'missing', 'escape'):
            with self.subTest(change=change):
                current = copy.deepcopy(bundle)
                (self.root / 'trace.md').write_text(original)
                if change == 'hash': (self.root / 'trace.md').write_text(original + 'changed')
                if change == 'version':
                    (self.root / 'trace.md').write_text(original.replace('draft-1', 'draft-0'))
                    current['artifacts']['tracking'] = artifact(self.root / 'trace.md')
                if change == 'link':
                    document = self.root / 'prd.md'
                    document.write_text(document.read_text().replace('[验收追踪](trace.md)', '追踪另存'))
                    current['artifacts']['prd'] = artifact(document)
                if change == 'missing': current['artifacts']['tracking']['path'] = 'missing.md'
                if change == 'escape': current['artifacts']['tracking']['path'] = '../trace.md'
                self.assertFalse(self.check(current)['valid'])
                self.split_bundle()

    def test_split_baselines_are_explicit_pairs_and_reject_invalid_groups(self):
        bundle = self.split_bundle()
        old = self.root / 'old'
        old.mkdir()
        for name in ('prd.md', 'trace.md'):
            (old / name).write_bytes((self.root / name).read_bytes())
        pair = [{'path': 'old/' + name, 'sha256': artifact(old / name)['sha256']} for name in ('prd.md', 'trace.md')]
        bundle['artifacts']['baselines'] = [pair]
        self.assertTrue(self.check(bundle)['valid'])
        for invalid in ([], pair[:1], pair * 2, list(reversed(pair))):
            with self.subTest(group=invalid):
                bundle['artifacts']['baselines'] = [invalid]
                self.assertFalse(self.check(bundle)['valid'])

    def test_split_baseline_pair_is_bound_to_browser_inventory(self):
        bundle = self.split_bundle(prototype=True)
        old = self.root / 'old'
        old.mkdir()
        for name in ('prd.md', 'trace.md'):
            (old / name).write_bytes((self.root / name).read_bytes())
            self.files['old/' + name] = artifact(old / name)['sha256']
        self.receipt['source'] = dict(self.files)
        pair = [{'path': 'old/' + name, 'sha256': self.files['old/' + name]} for name in ('prd.md', 'trace.md')]
        bundle['artifacts']['baselines'] = [pair]
        self.assertTrue(self.check(bundle)['valid'])
        (old / 'trace.md').write_text((old / 'trace.md').read_text() + '\n修改历史证据\n')
        pair[1]['sha256'] = artifact(old / 'trace.md')['sha256']
        result = self.check(bundle)
        self.assertFalse(result['valid'])
        self.assertIn('浏览器输入清单已变化', ' '.join(result['problems']))

    def test_missing_historical_resource_is_rejected_even_in_fresh_browser_snapshot(self):
        bundle = self.split_bundle(prototype=True)
        old = self.root / 'old'
        old.mkdir()
        for name in ('prd.md', 'trace.md'):
            (old / name).write_bytes((self.root / name).read_bytes())
        path = old / 'trace.md'
        path.write_text(path.read_text() + '\n[历史资料](../../outside-source.md)\n')
        pair = []
        for name in ('prd.md', 'trace.md'):
            digest = artifact(old / name)['sha256']
            self.files['old/' + name] = digest
            pair.append({'path': 'old/' + name, 'sha256': digest})
        self.receipt['source'] = dict(self.files)
        bundle['artifacts']['baselines'] = [pair]
        result = self.check(bundle)
        self.assertFalse(result['valid'], result)
        self.assertIn('历史基线无效', ' '.join(result['problems']))

    def test_split_tracking_change_invalidates_browser_inventory(self):
        bundle = self.split_bundle(prototype=True)
        self.assertTrue(self.check(bundle)['valid'])
        tracking = self.root / 'trace.md'
        tracking.write_text(tracking.read_text() + '\n新证据\n')
        bundle['artifacts']['tracking'] = artifact(tracking)
        self.assertFalse(self.check(bundle)['valid'])

    def diagram_bundle(self, prototype=False):
        (self.root / "flow.puml").write_text("@startuml\nstart\n:申请退款 FR-001;\nstop\n@enduml")
        (self.root / "flow.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><text>fixture</text></svg>')
        bundle = copy.deepcopy(self.bundle) if prototype else {
            "schemaVersion": 1, "version": "draft-1", "artifacts": {"prd": artifact(self.root / "prd.md")}}
        bundle["diagrams"] = [{"version": "draft-1", "requirements": ["FR-001"], "scenarios": ["AC-001"],
                               "source": artifact(self.root / "flow.puml"), "exports": [artifact(self.root / "flow.svg")]}]
        for name in ("flow.puml", "flow.svg"):
            self.files[name] = artifact(self.root / name)["sha256"]
        return bundle

    def test_renderer_receipt_binds_current_source_and_exports(self):
        from product_bundle import check_details

        bundle = self.diagram_bundle()
        figure = bundle["diagrams"][0]
        legacy_figure = copy.deepcopy(figure)
        legacy = self.check(bundle)
        self.assertEqual(legacy.get("diagramRenderChecks"), {"flow.puml": "not_checked"})
        with self.assertRaisesRegex(ValueError, "渲染回执"):
            check_details(self.root / "bundle.json", require_diagram_render_receipts=True)

        source = self.root / "flow.drawio"
        source.write_text('<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
                          '<mxCell id="a" vertex="1" parent="1" value="Refund">'
                          '<mxGeometry x="30" y="30" width="100" height="50" as="geometry"/>'
                          '</mxCell></root></mxGraphModel>')
        engine = self.root / "renderer"
        engine.write_text(f'#!{sys.executable}\nfrom pathlib import Path\nimport sys\n'
                          'target = Path(sys.argv[sys.argv.index("--output") + 1])\n'
                          'target.write_text(\'<svg xmlns="http://www.w3.org/2000/svg"><text>Refund</text></svg>\')\n')
        engine.chmod(0o755)
        output = self.root / "rendered"
        result = subprocess.run([sys.executable, str(installed_runtime() / "render_native_diagram.py"),
                                 "--engine", "drawio", "--engine-cli", str(engine), "--input", str(source),
                                 "--output", str(output), "--export", "svg", "--render-receipt"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt_path = Path(json.loads(result.stdout)["renderReceipt"])
        native = output / "diagram.drawio"
        svg = output / "diagram.drawio.svg"
        def nested(path):
            return {**artifact(path), "path": path.resolve().relative_to(self.root.resolve()).as_posix()}
        figure.update(source=nested(native), exports=[nested(svg)], renderReceipt=nested(receipt_path))
        self.assertTrue(self.check(bundle)["valid"])
        strict = check_details(self.root / "bundle.json", require_diagram_render_receipts=True)
        self.assertEqual(strict["diagramRenderChecks"], {"rendered/diagram.drawio": "bound"})

        bundle["diagrams"].append(legacy_figure)
        mixed = self.check(bundle)
        self.assertTrue(mixed["valid"], mixed)
        self.assertEqual(mixed["diagramRenderChecks"], {
            "rendered/diagram.drawio": "bound", "flow.puml": "not_checked",
        })
        with self.assertRaisesRegex(ValueError, "配图缺少渲染回执：flow.puml"):
            check_details(self.root / "bundle.json", require_diagram_render_receipts=True)

        receipt_bytes = receipt_path.read_bytes()
        wrong_page = json.loads(receipt_bytes)
        wrong_page["exports"][0]["pages"] = ["wrong-page"]
        receipt_path.write_text(json.dumps(wrong_page))
        figure["renderReceipt"] = nested(receipt_path)
        self.assertFalse(self.check(bundle)["valid"])
        bundle["diagrams"].pop()
        receipt_path.write_bytes(receipt_bytes)
        figure["renderReceipt"] = nested(receipt_path)
        good = svg.read_bytes()
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><text>Inventory</text></svg>')
        figure["exports"] = [nested(svg)]
        self.assertFalse(self.check(bundle)["valid"])
        svg.write_bytes(good)
        figure["exports"] = [nested(svg)]
        native.write_bytes(native.read_bytes().replace(b"Refund", b"Shipping"))
        figure["source"] = nested(native)
        self.assertFalse(self.check(bundle)["valid"])

    def test_supplementary_diagram_pdf_is_checked(self):
        from test_diagram_file_fixtures import pdf_bytes

        bundle = self.diagram_bundle()
        pdf = self.root / "appendix.pdf"
        for data, valid in ((pdf_bytes(), True), (b"%PDF-1.4\n%%EOF\n", False)):
            pdf.write_bytes(data)
            bundle["diagrams"][0]["exports"] = [artifact(self.root / "flow.svg"), artifact(pdf)]
            result = self.check(bundle)
            self.assertEqual(result["valid"], valid, result)
            if valid:
                self.assertEqual(result["diagramReadChecks"][pdf.name]["pages"], 1)

    def test_strict_plantuml_receipt_rejects_changed_or_missing_local_include(self):
        import shutil

        executable = os.environ.get("PLANTUML_OFFICIAL_CLI") or shutil.which("plantuml")
        if not executable:
            self.skipTest("official PlantUML CLI unavailable")
        source = self.root / "source.puml"
        source.write_text("@startuml\n!include parts/branch.puml\n@enduml\n")
        include = self.root / "parts/branch.puml"
        include.parent.mkdir()
        include.write_text("Requester -> Approver: Refund\n")
        output = self.root / "rendered"
        response = subprocess.run([sys.executable, str(installed_runtime() / "render_native_diagram.py"),
            "--engine", "plantuml", "--engine-cli", executable, "--input", str(source),
            "--output", str(output), "--export", "svg", "--render-receipt"], text=True, capture_output=True)
        self.assertEqual(response.returncode, 0, response.stdout + response.stderr)

        def ref(path):
            return {**artifact(path), "path": path.resolve().relative_to(self.root.resolve()).as_posix()}

        bundle = self.diagram_bundle()
        bundle["diagrams"][0].update(
            source=ref(output / "diagram.puml"), exports=[ref(output / "diagram.plantuml.svg")],
            renderReceipt=ref(Path(json.loads(response.stdout)["renderReceipt"])))
        manifest = self.root / "bundle.json"
        manifest.write_text(json.dumps(bundle))
        command = [sys.executable, str(ROOT / "scripts/product_bundle.py"), "--file", str(manifest),
                   "--require-diagram-render-receipts"]
        for state in ("original", "changed", "missing"):
            with self.subTest(state=state):
                packaged = output / "parts/branch.puml"
                if state == "changed":
                    packaged.write_text("Requester -> Approver: Cancel\n")
                elif state == "missing":
                    packaged.unlink()
                checked = subprocess.run(command, text=True, capture_output=True)
                self.assertEqual(checked.returncode, int(state != "original"), checked.stdout + checked.stderr)
                if state != "original":
                    self.assertIn("parts/branch.puml", checked.stdout)
        packaged.write_text("Requester -> Approver: Refund\n")
        proof = output / bundle["diagrams"][0]["renderReceipt"]["path"].split("/")[-1]
        legacy = json.loads(proof.read_text())
        legacy.pop("dependencies")
        legacy["schemaVersion"] = 1
        proof.write_text(json.dumps(legacy))
        bundle["diagrams"][0]["renderReceipt"] = ref(proof)
        manifest.write_text(json.dumps(bundle))
        checked = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(checked.returncode, 1, checked.stdout + checked.stderr)
        self.assertIn("include", checked.stdout)

    def test_svg_checks_visible_content_in_both_deliveries(self):
        _check_export = drawing_module("export_file_checks").check_export

        bundle = self.diagram_bundle()
        svg = self.root / "flow.svg"
        cases = [("<title>only metadata</title><defs><rect id='r' width='9' height='9'/></defs>", False),
                 ("<g display='none'><rect width='9' height='9'/></g>", False),
                 ("<defs><symbol id='icon'><circle r='5'/></symbol></defs><use href='#icon'/>", True),
                 ("<use id='loop' href='#loop'/>", False), ("<rect width='9' height='9'/>", True),
                 ("<rect width='0' height='9'/><path d=''/>", False),
                 ("", False), ("<path/>", False),
                 ("<path d='none'/>", False), ("<rect height='9'/>", False),
                 ("<path d='M 0 0 L 15 15' stroke='black'/>", True),
                 ("<g style='opacity:0.00'><rect width='9' height='9'/></g>", False)]
        for xml, expected in cases:
            with self.subTest(xml=xml):
                svg.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="50">{xml}</svg>')
                bundle["diagrams"][0]["exports"] = [artifact(svg)]
                self.assertEqual(_check_export(svg, "svg") is None, expected)
                self.assertEqual(self.check(bundle)["valid"], expected)

    def test_truncated_png_with_current_digest_fails_both_delivery_checks(self):
        import struct
        import zlib
        _check_export = drawing_module("export_file_checks").check_export

        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        header = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        end = chunk(b"IEND", b"")
        compressed = zlib.compress(b"\0\xff\0\0")
        png = header + chunk(b"IDAT", compressed) + end
        split = header + chunk(b"IDAT", compressed[:3]) + chunk(b"IDAT", compressed[3:]) + end
        bundle = self.diagram_bundle()
        path = self.root / "flow.png"
        samples = {"complete": (png, True), "split IDAT": (split, True),
                   "header only": (png[:24], False), "no IEND": (png[:-12], False),
                   "truncated chunk": (png[:-16] + png[-12:], False),
                   "unknown critical chunk": (header + chunk(b"ABCD", b"") + png[len(header):], False)}
        indexed = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 1, 3, 0, 0, 0))
        pixel = chunk(b"IDAT", zlib.compress(b"\0\0")) + end
        samples["indexed with palette"] = (indexed + chunk(b"PLTE", b"\xff\0\0") + pixel, True)
        samples["indexed without palette"] = (indexed + pixel, False)
        interlaced = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 3, 2, 8, 0, 0, 0, 1))
        samples["Adam7"] = (interlaced + chunk(b"IDAT", zlib.compress(b"\0a\0c\0b\0def")) + end, True)
        for label, data in (("bad zlib", b"broken"), ("truncated zlib", compressed[:-1]),
                            ("incomplete scanline", zlib.compress(b"\0\xff\0")),
                            ("invalid row filter", zlib.compress(b"\x05\xff\0\0"))):
            samples[label] = (header + chunk(b"IDAT", data) + end, False)
        for label, (image, valid) in samples.items():
            with self.subTest(label=label):
                path.write_bytes(image)
                bundle["diagrams"][0]["exports"] = [artifact(path)]
                self.assertEqual((_check_export(path, "png") is None, self.check(bundle)["valid"]), (valid, valid))

    def test_jpeg_deliveries_reject_unreadable_files_with_matching_digests(self):
        _check_export = drawing_module("export_file_checks").check_export
        from test_diagram_file_fixtures import JPEG

        bundle = self.diagram_bundle()
        path = self.root / "flow.jpg"
        for data, valid in ((JPEG, True), (b"\xff\xd8\xffgarbage\xff\xd9", False)):
            with self.subTest(valid=valid):
                path.write_bytes(data)
                bundle["diagrams"][0]["exports"] = [artifact(path)]
                self.assertEqual((_check_export(path, "jpg") is None, self.check(bundle)["valid"]), (valid, valid))

    def test_webp_and_gif_do_not_pass_on_header_alone(self):
        _check_export = drawing_module("export_file_checks").check_export
        from test_diagram_file_fixtures import GIF, WEBP

        bundle = self.diagram_bundle()
        for fmt, original, bad in (("gif", GIF, GIF[:13]), ("webp", WEBP, WEBP[:16])):
            path = self.root / f"flow.{fmt}"
            for data, valid in ((original, True), (bad, False)):
                with self.subTest(format=fmt, valid=valid):
                    path.write_bytes(data)
                    bundle["diagrams"][0]["exports"] = [artifact(path)]
                    self.assertEqual(self.check(bundle)["valid"], valid)
                    if fmt == "webp":
                        self.assertEqual(_check_export(path, fmt) is None, valid)

        path = self.root / "video.webm"
        path.write_bytes(b"\x1a\x45\xdf\xa3X")
        self.assertIsNotNone(_check_export(path, "webm"))

    def test_drawio_trace_requires_every_node_branch_and_current_prd_quote(self):
        bundle = self.diagram_bundle()
        figure = bundle["diagrams"][0]
        source = self.root / "refund.drawio"
        source.write_text('<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
                          '<mxCell id="request" vertex="1" value="申请退款" parent="1"/>'
                          '<mxCell id="submitted" vertex="1" value="已提交" parent="1"/>'
                          '<mxCell id="valid" edge="1" source="request" target="submitted" parent="1"/>'
                          '<mxCell id="decor" vertex="1" style="text;" parent="1"/></root></mxGraphModel>')
        figure["source"] = artifact(source)
        rule = {"document": "prd.md", "section": "FR-001 申请退款", "quote": "申请后显示审批状态。",
                "requirement": "FR-001"}
        flow = {"document": "prd.md", "section": "AC-001 正常申请", "quote": "提交有效输入，显示申请已提交。",
                "requirement": "FR-001", "scenario": "AC-001"}
        figure["trace"] = [dict(rule, artifactRef="cell:request"), dict(flow, artifactRef="cell:submitted"),
                           dict(flow, artifactRef="cell:valid")]
        receipt = self.check(bundle)
        self.assertTrue(receipt["valid"], receipt)
        self.assertEqual(receipt["diagramTraceCheck"]["status"], "anchors_validated")
        trace = figure["trace"].pop()
        self.assertIn("cell:valid", " ".join(self.check(bundle)["problems"]))
        figure["trace"].append(trace)
        original_source = source.read_text()
        hidden = ('<mxCell id="draft-layer" parent="0" visible="0"/>'
                  '<mxCell id="draft" vertex="1" value="草稿" parent="draft-layer"/>')
        source.write_text(original_source.replace('</root>', hidden + '</root>'))
        figure["source"] = artifact(source)
        self.assertTrue(self.check(bundle)["valid"])
        source.write_text(source.read_text().replace('visible="0"', 'visible="1"'))
        figure["source"] = artifact(source)
        self.assertIn("cell:draft", " ".join(self.check(bundle)["problems"]))
        source.write_text(original_source.replace('target="submitted"', 'target="missing"'))
        figure["source"] = artifact(source)
        report = self.check(bundle)
        self.assertFalse(report["valid"], report)
        self.assertIn("missing", " ".join(report["problems"]))
        source.write_text(original_source)
        figure["source"] = artifact(source)
        for field, value in (("artifactRef", "cell:missing"), ("quote", "新规则。"),
                             ("section", "FR-001 申请退款"), ("scenario", "AC-002"),
                             ("document", "flow.puml")):
            with self.subTest(field=field):
                figure["trace"][-1] = dict(trace, **{field: value})
                self.assertFalse(self.check(bundle)["valid"])
        prd = self.root / "prd.md"
        prd.write_text(prd.read_text().replace("申请后显示审批状态。", "申请后展示申请编号。 <!-- 旧的显示审批状态。 -->"))
        bundle["artifacts"]["prd"] = artifact(prd)
        figure["trace"][0]["quote"] = "旧的显示审批状态。"
        figure["trace"][-1] = trace
        self.assertIn("原文", " ".join(self.check(bundle)["problems"]))

    def test_diagram_file_aliases_cannot_bypass_source_and_export_uniqueness(self):
        bundle = self.diagram_bundle()
        (self.root / "alias").mkdir()
        alias_source = copy.deepcopy(bundle["diagrams"][0]["source"])
        alias_source["path"] = "alias/../flow.puml"
        alias_export = copy.deepcopy(bundle["diagrams"][0]["exports"][0])
        alias_export["path"] = "alias/../flow.svg"
        duplicate_source = copy.deepcopy(bundle)
        second = copy.deepcopy(duplicate_source["diagrams"][0]); second["source"] = alias_source
        duplicate_source["diagrams"].append(second)
        duplicate_exports = copy.deepcopy(bundle)
        duplicate_exports["diagrams"][0]["exports"].append(alias_export)
        source_as_export = copy.deepcopy(bundle)
        source_as_export["diagrams"][0]["exports"] = [alias_source]
        for bad in (duplicate_source, duplicate_exports, source_as_export):
            self.assertFalse(self.check(bad)["valid"])
        # A single contained alias is legal; identity comparison must still resolve it.
        bundle["diagrams"][0]["source"] = alias_source
        self.assertTrue(self.check(bundle)["valid"])

    def test_diagram_aliases_bind_to_the_same_canonical_browser_inputs(self):
        bundle = self.diagram_bundle(prototype=True)
        (self.root / "alias").mkdir()
        self.assertTrue(self.check(bundle)["valid"])
        for source_alias, export_alias in ((True, False), (False, True), (True, True)):
            candidate = copy.deepcopy(bundle)
            if source_alias:
                candidate["diagrams"][0]["source"]["path"] = "alias/../flow.puml"
            if export_alias:
                candidate["diagrams"][0]["exports"][0]["path"] = "alias/../flow.svg"
            self.assertTrue(self.check(candidate)["valid"], "Same files and hashes must bind to the same browser snapshot")

    def test_optional_diagrams_work_with_prd_only_and_browser_delivery(self):
        self.assertTrue(self.check(self.diagram_bundle())["valid"])
        self.assertTrue(self.check(self.diagram_bundle(prototype=True))["valid"])
        # No diagrams remains a supported, lightweight delivery.
        self.assertTrue(self.check({"schemaVersion": 1, "version": "draft-1",
                                   "artifacts": {"prd": artifact(self.root / "prd.md")}})["valid"])

    def test_diagram_index_rejects_stale_versions_hashes_and_wrong_fr_ac(self):
        bundle = self.diagram_bundle()
        cases = [{"version": "old"}, {"requirements": ["FR-999"]}, {"requirements": []},
                 {"requirements": "FR-001"}, {"requirements": ["FR-001", "FR-001"]},
                 {"scenarios": ["AC-999"]}, {"scenarios": "AC-001"}, {"scenarios": ["AC-001", "AC-001"]},
                 {"exports": []}, {"exports": "flow.svg"},
                 {"source": {"path": "../outside.puml", "sha256": "0" * 64}},
                 {"source": {"path": "flow.puml", "sha256": "0" * 64}},
                 {"exports": [{"path": "flow.svg", "sha256": "0" * 64}]}]
        for delta in cases:
            with self.subTest(delta=delta):
                bad = copy.deepcopy(bundle); bad["diagrams"][0].update(delta)
                self.assertFalse(self.check(bad)["valid"], delta)
        for value in ({}, "flow.puml", [None], [bundle["diagrams"][0], bundle["diagrams"][0]]):
            bad = copy.deepcopy(bundle); bad["diagrams"] = value
            self.assertFalse(self.check(bad)["valid"], value)
        changed = PRD.replace("原型：是", "原型：否") + "\n### FR-002 查询\n状态：草稿\n依据：SRC-001\n原型：否\n#### AC-004 查询\n看到结果。\n"
        (self.root / "prd.md").write_text(changed)
        bundle["artifacts"]["prd"] = artifact(self.root / "prd.md")
        bundle["diagrams"][0]["scenarios"] = ["AC-004"]
        self.assertFalse(self.check(bundle)["valid"], "An existing AC must belong to a mapped FR")

    def test_generic_browser_runs_delivery_assertions_and_records_stable_capture(self):
        self.require_browser()
        runner = ROOT / "scripts/product_browser.mjs"
        self.assertTrue(runner.is_file(), "generic browser runner missing")
        module = runner.as_uri()
        test = self.root / "journey.test.mjs"
        test.write_text("import {test} from 'node:test'; import assert from 'node:assert/strict';\n"
                        + f"import {{launchBrowser, openPage, capture}} from {json.dumps(module)};\n"
                        + "test('actual delivered journey', async () => { const browser = await launchBrowser(); try { const page = await openPage(browser, 'prototype.html'); assert.equal(await page.title(), ''); await capture(page, 'mobile.png', {role:'approver',scenario:'AC-001'}); } finally {await browser.close();} });\n")
        result = subprocess.run(["node", str(runner), "--directory", str(self.root), "--test", test.name], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads((self.root / "evidence/browser.json").read_text())
        self.assertEqual(report["result"], "pass")
        self.assertEqual(report["tests"], 1)
        self.assertEqual(report["source"]["prototype.html"], self.files["prototype.html"])
        self.assertEqual(report["screenshots"][0]["scenario"], "AC-001")
        shot = report["screenshots"][0]["path"]
        self.assertTrue((self.root / shot).is_file())
        delivered = copy.deepcopy(self.bundle)
        screenshot = {**artifact(self.root / shot), "path": shot}
        delivered["artifacts"]["tests"] = [artifact(test)]
        delivered["artifacts"]["screenshots"] = [screenshot]
        delivered["journeys"][0]["screenshots"] = [screenshot["path"]]
        delivered["browser"] = "evidence/browser.json"
        self.assertTrue(self.check(delivered)["valid"])
        original_test = test.read_text()
        (self.root / "old.html").write_text(HTML + "<!-- different old prototype -->")
        test.write_text(original_test.replace("'prototype.html'", "'old.html'"))
        result = subprocess.run(["node", str(runner), "--directory", str(self.root), "--test", test.name], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        delivered["artifacts"]["tests"] = [artifact(test)]
        current = json.loads(result.stdout)["screenshots"][0]
        delivered["artifacts"]["screenshots"] = [{key: current[key] for key in ("path", "sha256")}]
        delivered["journeys"][0]["screenshots"] = [current["path"]]
        self.assertFalse(self.check(delivered)["valid"], "Opening old.html cannot validate prototype.html")
        race_test = original_test.replace("'prototype.html'", "'old.html'").replace(
            "await capture(page,", "const render = page.screenshot.bind(page); page.screenshot = async options => { await render(options); await page.goto(new URL('prototype.html', page.url()).href); }; await capture(page,")
        test.write_text(race_test)
        result = subprocess.run(["node", str(runner), "--directory", str(self.root), "--test", test.name], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0, "Page navigation during capture must invalidate evidence")
        test.write_text(original_test)
        result = subprocess.run(["node", str(runner), "--directory", str(self.root), "--test", test.name], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        delivered["artifacts"]["tests"] = [artifact(test)]
        current = json.loads(result.stdout)["screenshots"][0]
        delivered["artifacts"]["screenshots"] = [{key: current[key] for key in ("path", "sha256")}]
        delivered["journeys"][0]["screenshots"] = [current["path"]]
        self.assertTrue(self.check(delivered)["valid"])
        (self.root / "prototype.html").write_text(HTML + "<!-- changed after browser -->")
        delivered["artifacts"]["prototype"] = artifact(self.root / "prototype.html")
        self.assertFalse(self.check(delivered)["valid"])
        for content in ("import {test} from 'node:test'; test('fails', () => {throw Error('business assertion');});", "// no tests", "import {test} from 'node:test'; test('no browser used', () => {});"):
            test.write_text(content)
            result = subprocess.run(["node", str(runner), "--directory", str(self.root), "--test", test.name], text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            report = json.loads((self.root / "evidence/browser.json").read_text())
            self.assertEqual(report["result"], "fail")

    def test_browser_loads_frozen_javascript_during_an_edit_and_restore(self):
        self.require_browser()
        runner = ROOT / "scripts/product_browser.mjs"
        prototype = self.root / "prototype.html"
        prototype.write_text(HTML.replace("</body>", '<script src="behavior.js"></script></body>'))
        behavior = self.root / "behavior.js"
        behavior.write_text("document.body.dataset.observed = 'saved';\n")
        test = self.root / "journey.test.mjs"
        test.write_text(
            "import {test} from 'node:test'; import assert from 'node:assert/strict';\n"
            "import {readFile, writeFile} from 'node:fs/promises'; import {join} from 'node:path';\n"
            f"import {{launchBrowser, openPage, capture}} from {json.dumps(runner.as_uri())};\n"
            "test('frozen browser inputs', async () => { const browser = await launchBrowser(); try {"
            "const path = join(process.env.PRODUCT_DELIVERY_DIR, 'behavior.js');"
            "const saved = await readFile(path, 'utf8'); let page;"
            "await writeFile(path, saved.replace('saved', 'edited'));"
            "try { page = await openPage(browser);"
            "assert.equal(await page.$eval('body', node => node.dataset.observed), 'saved');"
            "} finally { await writeFile(path, saved); }"
            "await capture(page, 'frozen.png', {role:'approver',scenario:'AC-001'});"
            "} finally {await browser.close();} });\n")
        result = subprocess.run(["node", str(runner), "--directory", str(self.root), "--test", test.name],
                                capture_output=True, text=True, timeout=30)
        report = json.loads(result.stdout)
        self.assertEqual((result.returncode, report["result"]), (0, "pass"),
                         (self.root / report["evidenceDirectory"] / "browser.tap").read_text())
        self.assertEqual(report["source"][behavior.name], artifact(behavior)["sha256"])
        shot, = report["screenshots"]
        self.bundle["artifacts"].update(prototype=artifact(prototype), tests=[artifact(test)],
                                        screenshots=[{key: shot[key] for key in ("path", "sha256")}])
        self.bundle["journeys"][0]["screenshots"] = [shot["path"]]
        self.assertEqual(self.check(receipt=report, require_prototype=True)["browserCheck"], "evidence_checked")

    def test_journey_uses_frozen_assertion_modules_after_live_edit_and_restore(self):
        self.require_browser()
        runner = ROOT / 'scripts/product_browser.mjs'
        helper = self.root / 'assertions.mjs'
        helper.write_text('export const accepted = false;\n')
        test = self.root / 'journey.test.mjs'
        for specifier in ('./assertions.mjs', helper.resolve().as_uri()):
            with self.subTest(specifier=specifier):
                test.write_text(
                    "import { test } from 'node:test'; import assert from 'node:assert/strict';\n"
                    "import { readFile, writeFile } from 'node:fs/promises'; import { join } from 'node:path';\n"
                    f"import {{ launchBrowser, openPage }} from {json.dumps(runner.as_uri())};\n"
                    "test('the saved input fails its assertion', async () => { const browser = await launchBrowser(); try {\n"
                    "await openPage(browser); const live = join(process.env.PRODUCT_DELIVERY_DIR, 'assertions.mjs');\n"
                    "const saved = await readFile(live, 'utf8'); await writeFile(live, saved.replace('false', 'true'));\n"
                    f"try {{ assert.equal((await import({json.dumps(specifier)})).accepted, true, 'frozen assertion failed'); }}\n"
                    "finally { await writeFile(live, saved); }\n"
                    "} finally { await browser.close(); } });\n")
                run = subprocess.run(['node', str(runner), '--directory', str(self.root), '--test', test.name],
                                     capture_output=True, text=True, timeout=30)
                receipt = json.loads(run.stdout)
                self.assertEqual((run.returncode, receipt['result']), (1, 'fail'), receipt)
                log = self.root / receipt['evidenceDirectory'] / 'browser.tap'
                self.assertIn('frozen assertion failed', log.read_text())
                self.assertEqual(receipt['source'][helper.name], artifact(helper)['sha256'])

    def test_browser_rejects_reusing_a_capture_filename_in_one_run(self):
        self.require_browser()
        runner = ROOT / "scripts/product_browser.mjs"
        (self.root / "other.html").write_text('<body style="background:blue">Other page</body>')
        test = self.root / "journey.test.mjs"
        test.write_text(
            "import {test} from 'node:test';\n"
            f"import {{launchBrowser, openPage, capture}} from {json.dumps(runner.as_uri())};\n"
            "test('two different pages', async () => { const browser = await launchBrowser(); try {"
            "const first = await openPage(browser, 'prototype.html');"
            "await capture(first, 'same.png', {role:'approver',scenario:'AC-001'});"
            "const second = await openPage(browser, 'other.html');"
            "await capture(second, 'same.png', {role:'approver',scenario:'AC-002'});"
            "} finally {await browser.close();} });\n")
        result = subprocess.run(["node", str(runner), "--directory", str(self.root), "--test", test.name],
                                capture_output=True, text=True, timeout=30)
        report = json.loads(result.stdout)
        self.assertEqual((result.returncode, report["result"]), (1, "fail"), report)
        first, = report["screenshots"]
        self.assertEqual(first["scenario"], "AC-001")
        self.assertEqual(artifact(self.root / first["path"])["sha256"], first["sha256"])
        self.assertIn("Capture filename already used", (self.root / report["evidenceDirectory"] / "browser.tap").read_text())

    def test_bundle_rejects_stale_capture_records_for_a_reused_path(self):
        other = self.root / "other.html"
        other.write_text("<p>Other page</p>")
        self.receipt["source"][other.name] = artifact(other)["sha256"]
        self.receipt["pages"].append(artifact(other))
        path = self.root / self.bundle["artifacts"]["screenshots"][0]["path"]
        path.write_text("new pixels from other.html")
        current = artifact(path)
        recorded = self.receipt["screenshots"][0]
        self.bundle["artifacts"]["screenshots"] = [current]
        for path_alias in (current["path"], "evidence/./shot.png"):
            with self.subTest(path=path_alias):
                receipt = copy.deepcopy(self.receipt)
                receipt["screenshots"][0]["path"] = path_alias
                receipt["screenshots"].append({**recorded, **current, "page": artifact(other), "scenario": "AC-002"})
                result = self.check(receipt=receipt, require_prototype=True)
                self.assertFalse(result["valid"], result)

    def test_parallel_browser_runs_keep_their_own_pages_captures_and_logs(self):
        self.require_browser()
        runner = ROOT / "scripts/product_browser.mjs"
        command = ["node", str(runner), "--directory", str(self.root), "--test"]
        with tempfile.TemporaryDirectory() as markers:
            started, release = (Path(markers) / name for name in ("started", "release"))
            for label in ("first", "second"):
                (self.root / f"{label}.html").write_text(f"<title>{label}</title><p>{label}</p>")
                wait = (f"await writeFile({json.dumps(str(started))}, 'ready');"
                        f"while (!existsSync({json.dumps(str(release))})) await sleep(25);") if label == "first" else ""
                (self.root / f"{label}.test.mjs").write_text(
                    "import {test} from 'node:test'; import {existsSync} from 'node:fs';\n"
                    "import {writeFile} from 'node:fs/promises'; import {setTimeout as sleep} from 'node:timers/promises';\n"
                    f"import {{launchBrowser, openPage, capture}} from {json.dumps(runner.as_uri())};\n"
                    f"test('{label} journey', async () => {{ const browser = await launchBrowser(); try {{ "
                    f"const page = await openPage(browser, '{label}.html'); "
                    f"await capture(page, 'same.png', {{role:'approver',scenario:'{label}'}}); {wait} "
                    "} finally {await browser.close();} });\n")
            with subprocess.Popen(command + ["first.test.mjs"], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as first:
                try:
                    deadline = time.monotonic() + 20
                    while not started.exists() and first.poll() is None and time.monotonic() < deadline:
                        time.sleep(0.025)
                    self.assertTrue(started.exists(), "first run never reached its capture")
                    second = subprocess.run(command + ["second.test.mjs"], capture_output=True, text=True, timeout=30)
                finally:
                    release.touch()
                    stdout, stderr = first.communicate(timeout=30)
            self.assertEqual(first.returncode, 0, stdout + stderr)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        first_report, second_report = json.loads(stdout), json.loads(second.stdout)
        self.assertNotEqual(first_report["screenshots"][0]["path"], second_report["screenshots"][0]["path"])
        for label, report in (("first", first_report), ("second", second_report)):
            self.assertEqual([page["path"] for page in report["pages"]], [f"{label}.html"])
            screenshot, = report["screenshots"]
            self.assertEqual(screenshot["scenario"], label)
            self.assertEqual(hashlib.sha256((self.root / screenshot["path"]).read_bytes()).hexdigest(), screenshot["sha256"])
            evidence = self.root / report["evidenceDirectory"]
            self.assertEqual((self.root / screenshot["path"]).parent, evidence)
            self.assertEqual(json.loads((evidence / "browser.json").read_text()), report)
            self.assertIn(f"{label} journey", (evidence / "browser.tap").read_text())
            self.assertIn(f'{label}.html', (evidence / "browser-events.jsonl").read_text())
        self.assertEqual(json.loads((self.root / "evidence/browser.json").read_text()), first_report)

    def test_browser_runs_with_snapshots_larger_than_an_environment_variable(self):
        self.require_browser()
        runner = ROOT / "scripts/product_browser.mjs"
        count = 4096 - len(self.files) - 1
        for index in range(count):
            (self.root / f"fixture-{index}-{'a' * 205}.txt").touch()
        (self.root / "__proto__").write_text("ordinary input")
        test = self.root / "journey.test.mjs"
        test.write_text(
            "import { test } from 'node:test'; import assert from 'node:assert/strict';\n"
            + f"import {{launchBrowser, openPage}} from {json.dumps(runner.as_uri())};\n"
            + "test('large snapshot with real page', async () => { const browser = await launchBrowser(); "
              "try { const page = await openPage(browser); assert.equal(await page.title(), ''); } "
              "finally { await browser.close(); } });\n")
        result = subprocess.run(["node", str(runner), "--directory", str(self.root), "--test", test.name],
                                capture_output=True, text=True, timeout=40)
        report = json.loads((self.root / "evidence/browser.json").read_text())
        self.assertGreater(len(json.dumps(report["source"])), 1024 ** 2)
        self.assertEqual(report["source"]["__proto__"], artifact(self.root / "__proto__")["sha256"])
        self.assertEqual(len(report["source"]), 4096)
        self.assertEqual(report["result"], "pass", report["errors"])
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.root / "too-many.txt").touch()
        rejected = subprocess.run(["node", str(runner), "--directory", str(self.root), "--test", test.name],
                                  capture_output=True, text=True, timeout=40)
        report = json.loads((self.root / "evidence/browser.json").read_text())
        self.assertNotEqual(rejected.returncode, 0, report["errors"])
        self.assertIn("Delivery snapshot limit exceeded", report["errors"])
        self.assertEqual(report["tests"], 0)

    def test_browser_and_bundle_reject_the_total_snapshot_size_before_processing(self):
        import product_bundle

        self.require_browser()
        runner = ROOT / 'scripts/product_browser.mjs'
        for index in range(32):
            with (self.root / f'asset-{index:02d}.bin').open('wb') as handle:
                handle.truncate(8 * 1024 * 1024)

        with self.subTest(entry='bundle'):
            with (patch.object(product_bundle, 'digest', side_effect=AssertionError('should reject before hashing')),
                  self.assertRaisesRegex(ValueError, '256 MiB')):
                product_bundle.input_inventory(self.root, 'browser.json')

        with self.subTest(entry='browser'):
            result = subprocess.run(['node', str(runner), '--directory', str(self.root), '--test', 'journey.test.mjs'],
                                    capture_output=True, text=True, timeout=40)
            report = json.loads(result.stdout)
            self.assertNotEqual(result.returncode, 0, report)
            self.assertEqual(report['tests'], 0, report)
            self.assertIn('256 MiB', ' '.join(report['errors']))

    def test_browser_refuses_external_output_and_reports_unavailable_runtime(self):
        self.require_browser()
        runner = ROOT / "scripts/product_browser.mjs"
        evidence = self.root / "evidence"; evidence.mkdir(exist_ok=True)
        outside = self.root.parent / (self.root.name + "-preserve.txt")
        outside.write_text("keep"); self.addCleanup(outside.unlink)
        (evidence / "browser.json").symlink_to(outside)
        args = ["node", str(runner), "--directory", str(self.root), "--test", "journey.test.mjs"]
        result = subprocess.run(args, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(outside.read_text(), "keep")
        (evidence / "browser.json").unlink()
        result = subprocess.run(args, text=True, capture_output=True, env={**os.environ, "PUPPETEER_EXECUTABLE_PATH": str(self.root / "missing-chrome")})
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(json.loads((evidence / "browser.json").read_text())["result"], "unverified")

    def test_current_linked_delivery_accepts_observed_browser_evidence(self):
        self.assertTrue(self.check()["valid"])

    def test_role_prds_use_the_same_prototype_evidence_and_freshness_checks(self):
        identity = "> 需求编码：REFUND-01\n> 产品版本：draft-1\n> 状态：草稿\n"
        tracking = self.root / "prd.md"
        role = self.root / "prd-qa.md"
        headings = re.findall(r"(?m)^#### (AC-\d+ .+)$", PRD)
        canonical = PRD.replace("> 产品版本：draft-1\n> 状态：草稿\n", identity + "> 交付角色：qa\n> 功能追踪角色：无\n")
        role_text = "# 退款验收\n" + identity + "> 角色：qa\n\n[需求基线](prd.md)\n"
        for title in headings:
            condition = f"验收条件：执行 {title}\n预期结果：观察到 {title} 对应状态\n"
            canonical = canonical.replace(f"#### {title}\n",
                                          f"#### {title}\n适用角色：qa\n{condition}既有实现结果：不适用\n")
            role_text += f"\n### {title}\n所属需求：FR-001\n{condition}"
        tracking.write_text(canonical)
        role.write_text(role_text)
        self.bundle["requirementCode"] = "REFUND-01"
        self.bundle["artifacts"].update(prd=artifact(tracking), rolePrds=[artifact(role)])
        self.receipt["source"].update({path.name: artifact(path)["sha256"] for path in (tracking, role)})
        report = self.check(require_prototype=True)
        self.assertTrue(report["valid"], report)
        self.assertEqual(report["browserCheck"], "evidence_checked")
        self.assertEqual(report["rolePrdCheck"]["requirementCode"], "REFUND-01")
        acceptance = self.root / 'acceptance.md'
        acceptance.write_text(role_text.replace('> 角色：qa\n', '').replace(
            '\n\n### AC-', '\n既有实现结果：不适用\n\n### AC-').replace(
            '[需求基线](prd.md)\n既有实现结果：不适用', '[需求基线](prd.md)') + '既有实现结果：不适用\n')
        evidence = self.root / 'evidence/qa.log'
        evidence.write_text('QA 输出，仅供交接。')
        self.bundle['artifacts']['handoff'] = {'acceptance': artifact(acceptance), 'evidence': [artifact(evidence)]}
        self.receipt['source'][acceptance.name] = artifact(acceptance)['sha256']
        report = self.check(require_prototype=True)
        self.assertTrue(report['valid'], report)
        self.assertEqual(report['handoffCheck']['status'], 'linked')
        role.write_text(role_text + "\n补充测试准备说明。\n")
        self.bundle["artifacts"]["rolePrds"] = [artifact(role)]
        report = self.check(require_prototype=True)
        self.assertFalse(report["valid"])
        self.assertIn("浏览器输入清单已变化", "\n".join(report["problems"]))

    def test_output_files_cannot_be_prototype_inputs(self):
        for target in ("evidence/rules.js", "bundle.json", "review.md"):
            with self.subTest(target=target):
                (self.root / target).write_text("// business input")
                (self.root / "prototype.html").write_text(HTML + f'<script src="{target}"></script>')
                self.bundle["artifacts"]["prototype"] = artifact(self.root / "prototype.html")
                self.files["prototype.html"] = self.bundle["artifacts"]["prototype"]["sha256"]
                self.receipt["pages"] = [artifact(self.root / "prototype.html")]
                self.receipt["screenshots"][0]["page"] = artifact(self.root / "prototype.html")
                self.assertFalse(self.check()["valid"], "Outputs must never supply untracked behavior")

    def test_browser_rejects_dynamic_loads_of_excluded_outputs(self):
        self.require_browser()
        runner = ROOT / "scripts/product_browser.mjs"
        (self.root / "evidence/rules.js").write_text("window.threshold = 500")
        (self.root / "prototype.html").write_text(HTML + '<script>const s=document.createElement("script");s.src="evidence/rules.js";document.body.append(s)</script>')
        (self.root / "journey.test.mjs").write_text(
            "import {test} from 'node:test';\n"
            + f"import {{launchBrowser, openPage}} from {json.dumps(runner.as_uri())};\n"
            + "test('dynamic business input', async () => {const b=await launchBrowser();try{await openPage(b)}finally{await b.close()}});\n")
        result = subprocess.run(["node", str(runner), "--directory", str(self.root), "--test", "journey.test.mjs"], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotEqual(json.loads((self.root / "evidence/browser.json").read_text())["result"], "pass")

    def test_changed_or_missing_artifacts_invalidate_old_browser_evidence(self):
        for filename in ("prd.md", "prototype.html", "journey.test.mjs", "evidence/shot.png"):
            with self.subTest(filename=filename):
                path = self.root / filename
                original = path.read_bytes()
                path.write_bytes(original + b"changed")
                self.assertFalse(self.check()["valid"])
                path.write_bytes(original)
        (self.root / "evidence/shot.png").unlink()
        self.assertFalse(self.check()["valid"])

    def test_updated_manifest_cannot_hide_stale_browser_inputs(self):
        (self.root / "prototype.html").write_text(HTML + "<!-- changed -->")
        self.bundle["artifacts"]["prototype"] = artifact(self.root / "prototype.html")
        self.assertFalse(self.check()["valid"])

    def test_baseline_approved_prd_can_be_indexed_without_rewriting_confirmation(self):
        old = PRD.replace("状态：待确认", "状态：已确认\n确认记录：业务负责人接受 draft-1。")
        (self.root / "previous.md").write_text(old)
        (self.root / "prd.md").write_text(old.replace("> 产品版本：draft-1", "> 产品版本：draft-2"))
        bundle = {"schemaVersion": 1, "version": "draft-2", "artifacts": {"prd": artifact(self.root / "prd.md"), "baselines": [artifact(self.root / "previous.md")]}}
        self.assertTrue(self.check(bundle)["valid"])

    def test_changed_browser_runner_invalidates_receipt(self):
        self.receipt["runnerFingerprint"] = "0" * 64
        self.assertFalse(self.check()["valid"])

    def test_screenshot_scenario_must_belong_to_the_referencing_journey(self):
        (self.root / "evidence/second.png").write_text("second pixels")
        second = artifact(self.root / "evidence/second.png")
        self.bundle["artifacts"]["screenshots"].append(second)
        self.receipt["screenshots"].append({**second, "viewport": {"width": 1440, "height": 1000}, "role": "approver", "scenario": "AC-002", "page": artifact(self.root / "prototype.html")})
        self.bundle["journeys"] = [
            {"id": "J1", "requirements": ["FR-001"], "scenarios": ["AC-001"], "test": "journey.test.mjs", "screenshots": ["evidence/second.png"]},
            {"id": "J2", "requirements": ["FR-001"], "scenarios": ["AC-002", "AC-003"], "test": "journey.test.mjs", "screenshots": ["evidence/shot.png"]},
        ]
        self.assertFalse(self.check()["valid"])
        self.bundle["journeys"][0]["screenshots"] = ["evidence/shot.png"]
        self.bundle["journeys"][1]["screenshots"] = ["evidence/second.png"]
        self.assertTrue(self.check()["valid"])

    def test_new_inputs_invalidate_old_inventory(self):
        (self.root / "cases").mkdir()
        (self.root / "cases/new-case.json").write_text('{"new":true}')
        self.assertFalse(self.check()["valid"])

    def test_receipt_must_identify_the_declared_prototype_page(self):
        self.receipt["pages"] = [{"path": "old.html", "sha256": "0" * 64}]
        self.assertFalse(self.check()["valid"])

    def test_missing_failed_empty_or_incomplete_browser_evidence_never_passes(self):
        for change in ({"result": "not_run"}, {"exitCode": 1}, {"tests": 0, "passed": 0}, {"errors": ["page error"]}, {"skipped": 1}, {"source": {}}, {"screenshots": []}):
            with self.subTest(change=change):
                self.assertFalse(self.check(receipt={**self.receipt, **change})["valid"])
        self.bundle.pop("browser")
        self.assertFalse(self.check()["valid"])

    def test_foreign_scenarios_versions_and_escaping_paths_are_rejected(self):
        for mutate in (lambda b: b.update(version="old"),
                       lambda b: b["journeys"][0].update(scenarios=["AC-999"]),
                       lambda b: b["journeys"][0].update(requirements=["FR-999"]),
                       lambda b: b["artifacts"]["prd"].update(path="../prd.md"),
                       lambda b: b["artifacts"]["prd"].update(path="https://example.invalid/prd.md"),
                       lambda b: b["journeys"].clear()):
            value = copy.deepcopy(self.bundle); mutate(value)
            self.assertFalse(self.check(value)["valid"])

    def test_prd_only_bundle_needs_no_browser(self):
        bundle = {"schemaVersion": 1, "version": "draft-1", "artifacts": {"prd": artifact(self.root / "prd.md")}}
        report = self.check(bundle)
        self.assertTrue(report["valid"], report)
        self.assertEqual(report["browserCheck"], "not_requested")

    def test_explicit_prototype_request_rejects_document_only_delivery(self):
        single = {"schemaVersion": 1, "version": "draft-1",
                  "artifacts": {"prd": artifact(self.root / "prd.md")}}
        for split in (False, True):
            with self.subTest(split=split):
                bundle = self.split_bundle() if split else single
                report = self.check(bundle, require_prototype=True)
                self.assertFalse(report["valid"], report)
                self.assertIn("原型", " ".join(report["problems"]))

    def test_required_prototype_still_requires_current_browser_evidence(self):
        self.assertTrue(self.check(require_prototype=True)["valid"])
        self.assertFalse(self.check(receipt={**self.receipt, "result": "not_run"},
                                    require_prototype=True)["valid"])
        (self.root / "prototype.html").unlink()
        self.assertFalse(self.check(require_prototype=True)["valid"])

    def test_malformed_and_symlink_resources_fail_closed(self):
        self.bundle["artifacts"]["tests"] = "wrong"
        self.assertFalse(self.check()["valid"])
        self.bundle["artifacts"]["tests"] = [artifact(self.root / "journey.test.mjs")]
        outside = self.root.parent / (self.root.name + ".png")
        outside.write_text("outside"); self.addCleanup(outside.unlink)
        (self.root / "evidence/shot.png").unlink(); (self.root / "evidence/shot.png").symlink_to(outside)
        self.assertFalse(self.check()["valid"])


if __name__ == "__main__":
    unittest.main()
