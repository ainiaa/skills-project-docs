"""Regression tests for strict architecture inventory and bundle delivery."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from architecture_candidates import discover_candidates
from architecture_landscape import check_landscape_geometry, render_landscape


CLI = Path(__file__).with_name("generate_architecture.py")


class ArchitectureDeliveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        src = self.root / "src"
        src.mkdir()
        (src / "service").mkdir()
        (src / "PaymentController.java").write_text(
            '@RestController\nclass PaymentController {\n  @PostMapping("/payments")\n  void pay() {}\n}\n',
            encoding="utf-8")
        (src / "LedgerClient.java").write_text(
            '@FeignClient(name = "ledger")\ninterface LedgerClient {}\n', encoding="utf-8")
        (src / "service" / "PaymentService.java").write_text(
            'class PaymentService {\n  RedisTemplate redisTemplate;\n}\n', encoding="utf-8")
        (src / "PaymentMapper.java").write_text(
            '@Mapper\ninterface PaymentMapper {}\n', encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def _run(self, *args):
        return subprocess.run([sys.executable, str(CLI), *map(str, args)],
                              capture_output=True, text=True)

    def _fixture(self):
        inventory = discover_candidates(self.root)
        (self.root / "candidates.json").write_text(json.dumps(inventory), encoding="utf-8")
        kinds = {candidate["kind"]: candidate for candidate in inventory["candidates"]}
        self.assertEqual(set(kinds), {"entrypoint", "external_client", "cache_usage", "database"})

        def element(ident, kind, name, candidate):
            return {"id": ident, "type": kind, "name": name, "description": name,
                    "provenance": "INFERRED", "evidence": [candidate["evidence"]]}

        overview = {"version": 2, "profile": "architecture-landscape", "title": "Payments",
                    "scope": {"system": "Payments", "container": "Payment service"},
                    "elements": [element("api", "entrypoint", "API", kinds["entrypoint"]),
                                 element("ledger", "external_system", "Ledger", kinds["external_client"]),
                                 element("db", "database", "Database", kinds["database"])],
                    "relations": [],
                    "coverage": {"inventoryFile": "candidates.json", "decisions": [
                        {"candidateId": kinds["entrypoint"]["id"], "status": "overview", "element": "api"},
                        {"candidateId": kinds["external_client"]["id"], "status": "overview", "element": "ledger"},
                        {"candidateId": kinds["database"]["id"], "status": "overview", "element": "db"},
                        {"candidateId": kinds["cache_usage"]["id"], "status": "detail",
                         "relation": {"from": "pay", "to": "redis", "label": "Uses Redis"},
                         "detailView": "cache-detail.json", "reason": "Runtime detail"}]}}
        detail = {"version": 2, "profile": "architecture-landscape", "title": "Payment cache",
                  "scope": {"system": "Payments", "container": "Payment service"},
                  "elements": [element("pay", "service", "Payment", kinds["cache_usage"]),
                               element("redis", "cache", "Redis", kinds["cache_usage"])],
                  "relations": [{"from": "pay", "to": "redis", "label": "Uses Redis",
                                 "kind": "dependency", "provenance": "INFERRED",
                                 "evidence": [kinds["cache_usage"]["evidence"]]}],
                  "coverage": {"omitted": []}}
        overview_path = self.root / "overview.json"
        overview_path.write_text(json.dumps(overview), encoding="utf-8")
        (self.root / "cache-detail.json").write_text(json.dumps(detail), encoding="utf-8")
        return inventory, overview, overview_path

    def test_generated_inventory_requires_every_candidate_to_have_a_decision(self):
        inventory, overview, path = self._fixture()
        valid = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertEqual(valid.returncode, 0, valid.stdout + valid.stderr)
        self.assertEqual(json.loads(valid.stdout)["coverageCheck"], "pass")
        overview["coverage"]["decisions"].pop()
        path.write_text(json.dumps(overview), encoding="utf-8")
        missing = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("unclassified candidate", missing.stdout + missing.stderr)
        overview["coverage"]["decisions"] = []
        path.write_text(json.dumps(overview), encoding="utf-8")
        empty = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(empty.returncode, 0)

    def test_strict_coverage_cannot_map_usage_to_an_element_with_empty_relation(self):
        _, overview, path = self._fixture()
        decision = overview["coverage"]["decisions"][-1]
        decision.update(element="redis", relation={})
        path.write_text(json.dumps(overview))
        result = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_inventory_finds_python_redis_and_outbound_http_calls_by_import(self):
        path = self.root / "app.py"
        path.write_text('import requests as http\nfrom redis import Redis as Cache\n'
                        'from httpx import AsyncClient\nfrom fake import Redis, requests\n'
                        'cache = Cache()\n@app.get("/status")\nasync def status():\n'
                        '    cache.get("status")\n    http.get("https://example.com")\n'
                        '    async with AsyncClient() as client:\n'
                        '        await client.post("https://example.com")\n'
                        '    Redis().get("fake")\n    requests.get("fake")\n'
                        '    text = "http.get(fake)"\n    # cache.get("comment")\n')
        candidates = {item["kind"]: [member["line"] for member in item["members"]]
                      for item in discover_candidates(self.root)["candidates"]
                      if item["evidence"]["path"] == "app.py"}
        self.assertEqual(candidates, {"entrypoint": [6], "cache_usage": [8],
                                      "external_client_usage": [9, 11]})

    def test_inventory_detects_changed_source_and_invalid_detail_mapping(self):
        _, overview, path = self._fixture()
        (self.root / "src" / "service" / "PaymentService.java").write_text(
            'class PaymentService {\n  RedisTemplate cache;\n}\n', encoding="utf-8")
        stale = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn("inventory is stale", stale.stdout + stale.stderr)
        (self.root / "src" / "service" / "PaymentService.java").write_text(
            'class PaymentService {\n  RedisTemplate redisTemplate;\n}\n', encoding="utf-8")
        overview["coverage"]["decisions"][-1]["relation"]["label"] = "Missing"
        path.write_text(json.dumps(overview), encoding="utf-8")
        bad = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("missing relation", bad.stdout + bad.stderr)

    def test_manual_codegraph_candidate_is_also_accounted_for(self):
        _, overview, path = self._fixture()
        overview["coverage"]["manualCandidates"] = [{
            "id": "manual_payment_flow", "kind": "relationship",
            "evidence": {"path": "src/service/PaymentService.java", "line": 2,
                         "quote": "RedisTemplate redisTemplate"}}]
        path.write_text(json.dumps(overview), encoding="utf-8")
        missing = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("manual_payment_flow", missing.stdout + missing.stderr)
        overview["coverage"]["decisions"].append({
            "candidateId": "manual_payment_flow", "status": "excluded",
            "reason": "The aggregate cache dependency is already represented by the detail view"})
        path.write_text(json.dumps(overview), encoding="utf-8")
        good = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertEqual(good.returncode, 0, good.stdout + good.stderr)

    def test_inventory_preserves_distinct_controller_entry_groups(self):
        for group in ("admin", "manage"):
            directory = self.root / "src" / "controller" / group
            directory.mkdir(parents=True)
            (directory / "Api.java").write_text(
                f'@RestController\nclass Api {{\n  @GetMapping("/{group}")\n  void get() {{}}\n}}\n',
                encoding="utf-8")
        inventory = discover_candidates(self.root)
        entrypoints = [item for item in inventory["candidates"] if item["kind"] == "entrypoint"]
        self.assertEqual(len(entrypoints), 3)

    def test_inventory_detects_custom_http_mapping_with_multiline_arguments(self):
        directory = self.root / "src" / "controller" / "admin"
        directory.mkdir(parents=True)
        (directory / "AdminApi.java").write_text(
            '@RestController\nclass AdminApi {\n  @HttpApiPostMapping(\n'
            '      name = "Sync",\n      value = "/admin/sync"\n  )\n'
            '  void sync() {}\n}\n', encoding="utf-8")
        inventory = discover_candidates(self.root)
        paths = [item["evidence"]["path"] for item in inventory["candidates"]
                 if item["kind"] == "entrypoint"]
        self.assertIn("src/controller/admin/AdminApi.java", paths)

    def test_inventory_detects_multiline_standard_mapping(self):
        (self.root / "src" / "PaymentController.java").write_text(
            '@RestController\nclass PaymentController {\n  @GetMapping(\n'
            '    value = "/payments"\n  )\n  void list() {}\n}\n', encoding="utf-8")
        inventory = discover_candidates(self.root)
        self.assertTrue(any(item["kind"] == "entrypoint" and
                            item["evidence"]["path"] == "src/PaymentController.java"
                            for item in inventory["candidates"]))

    def test_jobs_in_separate_files_need_separate_decisions(self):
        for name in ("First", "Second"):
            (self.root / "src" / f"{name}Job.java").write_text(
                f'class {name}Job {{\n  @XxlJob("{name.lower()}")\n}}\n', encoding="utf-8")
        inventory = discover_candidates(self.root)
        jobs = [item for item in inventory["candidates"] if item["kind"] == "scheduler"]
        self.assertEqual(len(jobs), 2)
        (self.root / "candidates.json").write_text(json.dumps(inventory), encoding="utf-8")
        first = jobs[0]
        overview = {"version": 2, "profile": "architecture-landscape", "title": "Jobs",
                    "scope": {"system": "Payments", "container": "Payment service"},
                    "elements": [{"id": "job", "type": "entrypoint", "name": "First job",
                                  "description": "First job only", "provenance": "INFERRED",
                                  "evidence": [first["evidence"]]}], "relations": [],
                    "coverage": {"inventoryFile": "candidates.json", "decisions": [
                        {"candidateId": item["id"], "status": "excluded", "reason": "Outside job view"}
                        for item in inventory["candidates"] if item["kind"] != "scheduler"] + [
                        {"candidateId": first["id"], "status": "overview", "element": "job"}]}}
        path = self.root / "overview.json"
        path.write_text(json.dumps(overview), encoding="utf-8")
        result = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unclassified candidate", result.stdout + result.stderr)

    def test_mapping_requires_the_candidate_anchor_not_just_the_file(self):
        inventory, overview, path = self._fixture()
        entry = next(item for item in inventory["candidates"] if item["kind"] == "entrypoint")
        overview["elements"][0]["evidence"] = [{"path": entry["evidence"]["path"],
                                                "line": 2, "quote": "class PaymentController"}]
        path.write_text(json.dumps(overview), encoding="utf-8")
        result = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("candidate", result.stdout + result.stderr)

    def test_one_controller_candidate_requires_all_its_route_anchors(self):
        (self.root / "src" / "PaymentController.java").write_text(
            '@RestController\nclass PaymentController {\n  @PostMapping("/payments")\n'
            '  void pay() {}\n  @GetMapping("/payments")\n  void list() {}\n}\n', encoding="utf-8")
        inventory, overview, path = self._fixture()
        entry = next(item for item in inventory["candidates"] if item["kind"] == "entrypoint")
        self.assertEqual(len(entry["members"]), 2)
        missing = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("candidate source anchors", missing.stdout + missing.stderr)
        overview["elements"][0]["evidence"].append(
            {"path": "src/PaymentController.java", "line": 5, "quote": '@GetMapping("/payments")'})
        path.write_text(json.dumps(overview), encoding="utf-8")
        complete = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertEqual(complete.returncode, 0, complete.stdout + complete.stderr)

    def test_malformed_decision_has_structured_error(self):
        _, overview, path = self._fixture()
        overview["coverage"]["decisions"][0]["candidateId"] = []
        path.write_text(json.dumps(overview), encoding="utf-8")
        result = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(json.loads(result.stdout)["valid"])
        self.assertIn("candidateId", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_malformed_inventory_scope_has_structured_error(self):
        inventory, _, path = self._fixture()
        inventory["scopePaths"] = [{}]
        (self.root / "candidates.json").write_text(json.dumps(inventory), encoding="utf-8")
        result = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid shape", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_malformed_manual_candidate_has_structured_error(self):
        _, overview, path = self._fixture()
        overview["coverage"]["manualCandidates"] = [
            {"id": "manual_invalid", "kind": "relationship", "evidence": None}]
        overview["coverage"]["decisions"].append(
            {"candidateId": "manual_invalid", "status": "overview", "element": "api"})
        path.write_text(json.dumps(overview), encoding="utf-8")
        result = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(json.loads(result.stdout)["valid"])
        self.assertNotIn("Traceback", result.stderr)

    def test_manual_candidate_cannot_override_generated_member_shape(self):
        _, overview, path = self._fixture()
        overview["coverage"]["manualCandidates"] = [{
            "id": "manual_api", "kind": "relationship", "members": [{}],
            "evidence": {"path": "src/PaymentController.java", "line": 3,
                         "quote": '@PostMapping("/payments")'}}]
        overview["coverage"]["decisions"].append({
            "candidateId": "manual_api", "status": "overview", "element": "api"})
        path.write_text(json.dumps(overview), encoding="utf-8")
        result = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_strict_scope_must_match_inventory_scope(self):
        _, overview, path = self._fixture()
        overview["scope"]["sourcePaths"] = ["src/service"]
        path.write_text(json.dumps(overview), encoding="utf-8")
        result = self._run("validate", "--source", self.root, "--ir", path, "--strict-coverage")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("scopePaths", result.stdout + result.stderr)

    def test_inventory_rejects_scope_without_source_files(self):
        with self.assertRaisesRegex(ValueError, "matched no source files"):
            discover_candidates(self.root, ["missing-module"])

    def test_mocked_delivery_diagnostics_stay_outside_bundle(self):
        _, _, path = self._fixture()
        output = self.root / 'bundle'
        engine = self.root / 'fake-renderer'
        engine.write_text(f'#!{sys.executable}\nfrom pathlib import Path\nimport sys\n'
                          'p=Path(sys.argv[sys.argv.index("--output")+1])\n'
                          'p.write_text(\'<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg>\')\n')
        engine.chmod(0o755)
        result = self._run('deliver', '--source', self.root, '--ir', path, '--output', output,
                           '--format', 'drawio', '--export-for', 'drawio:svg', '--drawio-cli', engine)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(list(output.rglob('*.diagram-logs')))
        logs = list(output.with_name('bundle.diagram-logs').glob('*.txt'))
        self.assertEqual(len(logs), 1)
        text = logs[0].read_text()
        self.assertIn('architecture.drawio.svg=', text)

    @unittest.skipUnless(os.environ.get("PROJECT_DOCS_DESKTOP_TESTS") == "1" and shutil.which("drawio"),
                         "desktop acceptance requires PROJECT_DOCS_DESKTOP_TESTS=1 and draw.io")
    def test_deliver_renders_overview_and_every_detail(self):
        _, _, path = self._fixture()
        output = self.root / "bundle"
        result = self._run("deliver", "--source", self.root, "--ir", path,
                           "--output", output, "--format", "drawio", "--export-for", "drawio:png",
                           "--svg-for", "drawio")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["coverageCheck"], "pass")
        self.assertEqual(receipt["geometryCheck"], "pass")
        self.assertEqual(receipt["coverageSummary"]["detail"], 1)
        self.assertTrue((output / "overview" / "architecture.drawio.png").is_file())
        self.assertTrue((output / "overview" / "architecture.drawio.svg").is_file())
        self.assertTrue((output / "details" / "cache-detail" / "architecture.drawio.png").is_file())
        self.assertTrue((output / "details" / "cache-detail" / "architecture.drawio.svg").is_file())
        self.assertTrue((output / "overview.json").is_file())
        self.assertTrue((output / "cache-detail.json").is_file())
        self.assertTrue((output / "candidates.json").is_file())

    @unittest.skipUnless(os.environ.get("PROJECT_DOCS_DESKTOP_TESTS") == "1" and shutil.which("drawio") and shutil.which("false"),
                         "desktop acceptance requires PROJECT_DOCS_DESKTOP_TESTS=1, draw.io and false")
    def test_failed_replacement_preserves_last_complete_bundle(self):
        _, _, path = self._fixture()
        output = self.root / "bundle"
        command = ("deliver", "--source", self.root, "--ir", path,
                   "--output", output, "--format", "drawio", "--export-for", "drawio:png")
        first = self._run(*command)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        original = (output / "manifest.json").read_bytes()
        failed = self._run(*command, "--drawio-cli", shutil.which("false"))
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual((output / "manifest.json").read_bytes(), original)
        self.assertTrue((output / "details" / "cache-detail" / "architecture.drawio.png").is_file())

    def _headless_delivery(self, output, path, exit_code=0):
        engine = self.root / "fake-drawio"
        engine.write_text(f"#!{sys.executable}\n"
                          "from pathlib import Path\nimport sys\n"
                          f"if {exit_code}: sys.exit({exit_code})\n"
                          "target = Path(sys.argv[sys.argv.index('--output') + 1])\n"
                          "target.write_text('<svg xmlns=\"http://www.w3.org/2000/svg\"><text>Fixture</text></svg>')\n")
        engine.chmod(0o755)
        return self._run("deliver", "--source", self.root, "--ir", path, "--output", output,
                         "--format", "drawio", "--drawio-cli", engine, "--export-for", "drawio:svg")

    def test_single_view_only_replaces_unchanged_owned_artifacts(self):
        _, _, path = self._fixture()
        self._headless_delivery(self.root / "seed", path)
        output = self.root / "single"
        command = ("render", "--source", self.root, "--ir", path, "--output", output,
                   "--format", "drawio", "--drawio-cli", self.root / "fake-drawio")
        export = ("--export-for", "drawio:svg")
        first = self._run(*command, *export)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        svg = output / "architecture.drawio.svg"
        old_svg = svg.read_bytes()
        manual = output / "architecture.mmd"
        manual.write_text("manually written alternative")
        svg.write_text("manually edited export")
        refused = self._run(*command)
        self.assertNotEqual(refused.returncode, 0, refused.stdout)
        self.assertEqual(svg.read_text(), "manually edited export")
        self.assertIn("modified", refused.stdout)
        svg.write_bytes(old_svg)
        rerun = self._run(*command)
        self.assertEqual(rerun.returncode, 0, rerun.stdout + rerun.stderr)
        self.assertFalse(svg.exists())
        self.assertEqual(manual.read_text(), "manually written alternative")
        svg.write_text("new unowned export")
        conflict = self._run(*command, *export)
        self.assertNotEqual(conflict.returncode, 0, conflict.stdout)
        self.assertIn("unowned", conflict.stdout)
        self.assertEqual(svg.read_text(), "new unowned export")

    def test_delivery_records_independent_receipts_for_overview_and_detail(self):
        import hashlib

        _, _, path = self._fixture()
        self._headless_delivery(self.root / "seed", path)
        output = self.root / "bundle"
        result = self._run("deliver", "--source", self.root, "--ir", path, "--output", output,
                           "--format", "drawio", "--drawio-cli", self.root / "fake-drawio", "--render-receipt",
                           "--export-for", "drawio:svg")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        published = json.loads((output / "manifest.json").read_text())
        for name in ("overview", "details/cache-detail"):
            view = published["views"][name]
            receipt_path = output / view["renderReceipts"]["drawio"]
            receipt = json.loads(receipt_path.read_text())
            for item in (receipt["source"], *receipt["exports"]):
                self.assertEqual(item["sha256"], hashlib.sha256((receipt_path.parent / item["path"]).read_bytes()).hexdigest())
            self.assertEqual(receipt["exports"][0]["format"], "svg")

    def test_delivery_preserves_unrelated_files_and_previous_failed_delivery(self):
        _, overview, path = self._fixture()
        output = self.root / "bundle"
        output.mkdir()
        notes = output / "review-notes.md"
        notes.write_text("keep this")
        first = self._headless_delivery(output, path)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertEqual(notes.read_text(), "keep this")
        nested = output / "overview" / "review.md"
        nested.write_text("nested notes")
        previous = (output / "manifest.json").read_bytes()
        failed = self._headless_delivery(output, path, exit_code=7)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual((output / "manifest.json").read_bytes(), previous)
        overview["title"] = "Updated architecture"
        path.write_text(json.dumps(overview))
        updated = self._headless_delivery(output, path)
        self.assertEqual(updated.returncode, 0, updated.stdout + updated.stderr)
        self.assertEqual(nested.read_text(), "nested notes")
        self.assertEqual(json.loads((output / path.name).read_text())["title"], overview["title"])

    def test_delivery_refuses_to_overwrite_edited_output_and_allows_unmodified_updates(self):
        _, overview, path = self._fixture()
        output = self.root / "bundle"
        first = self._headless_delivery(output, path)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        editable = output / "overview/architecture.drawio"
        original = editable.read_text()
        changed = original + "\n<!-- user annotation -->\n"
        editable.write_text(changed)
        old_manifest = (output / "manifest.json").read_bytes()
        overview["title"] = "New title"
        path.write_text(json.dumps(overview))
        rejected = self._headless_delivery(output, path)
        self.assertNotEqual(rejected.returncode, 0, rejected.stdout)
        self.assertIn("modified", rejected.stdout)
        self.assertEqual(editable.read_text(), changed)
        self.assertEqual((output / "manifest.json").read_bytes(), old_manifest)
        editable.write_text(original)
        accepted = self._headless_delivery(output, path)
        self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)

    def test_legacy_delivery_without_digests_only_reuses_identical_files(self):
        _, overview, path = self._fixture()
        output = self.root / "bundle"
        first = self._headless_delivery(output, path)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        receipt = output / "manifest.json"
        manifest = json.loads(receipt.read_text())
        manifest.pop("files", None)
        receipt.write_text(json.dumps(manifest))
        overview["title"] = "New title"
        path.write_text(json.dumps(overview))
        refused = self._headless_delivery(output, path)
        self.assertNotEqual(refused.returncode, 0, refused.stdout)
        self.assertIn("legacy", refused.stdout)
        self.assertEqual(json.loads(receipt.read_text()), manifest)
        overview["title"] = "Payments"
        path.write_text(json.dumps(overview), encoding="utf-8")
        accepted = self._headless_delivery(output, path)
        self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)
        self.assertIn("files", json.loads(receipt.read_text()))

    def test_delivery_reads_copied_detail_while_original_is_edited(self):
        from unittest.mock import patch
        from generate_architecture import main

        _, _, path = self._fixture()
        output = self.root / "bundle"
        detail = self.root / "cache-detail.json"
        original = json.loads(detail.read_text())
        real_run = subprocess.run
        def edit_after_copy(command, **options):
            if len(command) > 2 and command[2] == "render":
                detail.write_text(json.dumps({**original, "title": "edited during delivery"}))
            return real_run(command, **options)

        engine = self.root / "fake-drawio"
        self._headless_delivery(self.root / "fixture-bundle", path)
        with patch("generate_architecture.subprocess.run", side_effect=edit_after_copy):
            result = main(["deliver", "--source", str(self.root), "--ir", str(path), "--output", str(output),
                           "--format", "drawio", "--drawio-cli", str(engine), "--export-for", "drawio:svg"])
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(detail.read_text())["title"], "edited during delivery")
        self.assertEqual(json.loads((output / detail.name).read_text()), original)
        self.assertEqual(json.loads((output / "details/cache-detail/architecture.ir.json").read_text()), original)

    def test_delivery_rejects_stale_source_at_the_publication_boundary(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        from generate_architecture import main

        _, _, overview = self._fixture()
        output = (self.root / "bundle").resolve()
        baseline = self._headless_delivery(output, overview)
        self.assertEqual(baseline.returncode, 0, baseline.stdout + baseline.stderr)
        manifest = (output / "manifest.json").read_bytes()
        evidence = self.root / "src/PaymentController.java"
        original = evidence.read_text()
        run, copy = subprocess.run, shutil.copytree

        def replace_source():
            evidence.write_text(original.replace("/payments", "/refunded"))

        for timing in ("after_render", "during_merge"):
            with self.subTest(timing=timing):
                renders = []

                def change_after_render(argv, **kwargs):
                    result = run(argv, **kwargs)
                    if timing == "after_render" and argv[2:3] == ["render"]:
                        renders.append(argv)
                        if len(renders) == 2:
                            replace_source()
                    return result

                def change_during_merge(source, destination, *args, **kwargs):
                    result = copy(source, destination, *args, **kwargs)
                    if timing == "during_merge" and Path(source) == output:
                        replace_source()
                    return result

                stdout = StringIO()
                command = ["deliver", "--source", str(self.root), "--ir", str(overview), "--output", str(output),
                           "--format", "drawio", "--drawio-cli", str(self.root / "fake-drawio"), "--export-for", "drawio:svg"]
                try:
                    with (patch("generate_architecture.subprocess.run", side_effect=change_after_render),
                          patch("generate_architecture.shutil.copytree", side_effect=change_during_merge), redirect_stdout(stdout)):
                        status = main(command)
                    report = json.loads(stdout.getvalue())
                    self.assertEqual(status, 1, report)
                    self.assertFalse(report["valid"], report)
                    self.assertIn("architecture source changed before publication", " ".join(report["problems"]))
                    self.assertEqual((output / "manifest.json").read_bytes(), manifest)
                finally:
                    evidence.write_text(original)

    def test_delivery_acknowledges_committed_bundle_after_cleanup_fails(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch
        from generate_architecture import main

        _, overview, source = self._fixture()
        output = (self.root / "bundle").resolve()
        baseline = self._headless_delivery(output, source)
        self.assertEqual(baseline.returncode, 0, baseline.stdout + baseline.stderr)
        overview["title"] = "Published replacement"
        source.write_text(json.dumps(overview))
        unlink = Path.unlink
        cleanup = tempfile.TemporaryDirectory.cleanup

        def fail_guard(path, *args, **kwargs):
            if path.name == "bundle.architecture-publish.lock":
                raise PermissionError("injected guard cleanup failure")
            return unlink(path, *args, **kwargs)

        def fail_stage(directory):
            cleanup(directory)
            if Path(directory.name).name.startswith("architecture-delivery-"):
                raise PermissionError("injected staging cleanup failure")

        stdout = StringIO()
        command = ["deliver", "--source", str(self.root), "--ir", str(source), "--output", str(output),
                   "--format", "drawio", "--drawio-cli", str(self.root / "fake-drawio"), "--export-for", "drawio:svg"]
        with (patch.object(Path, "unlink", fail_guard),
              patch.object(tempfile.TemporaryDirectory, "cleanup", fail_stage), redirect_stdout(stdout)):
            status = main(command)
        report = json.loads(stdout.getvalue())
        self.assertEqual(json.loads((output / "overview.json").read_text())["title"], overview["title"])
        self.assertEqual(status, 0, report)
        self.assertEqual(report["output"], str(output))
        self.assertCountEqual(report["cleanupWarnings"],
                              ["injected guard cleanup failure", "injected staging cleanup failure"])

    def test_delivery_rejects_input_with_the_manifest_path(self):
        _, _, path = self._fixture()
        original = path.read_bytes()
        output = self.root / "bundle"
        for name in ("manifest.json", "Manifest.json"):
            with self.subTest(name=name):
                source = path.with_name(name)
                path.rename(source)
                refused = self._headless_delivery(output, source)
                self.assertNotEqual(refused.returncode, 0, refused.stdout)
                self.assertIn(name, refused.stdout)
                self.assertEqual(source.read_bytes(), original)
                self.assertFalse(output.exists())
                source.rename(path)

    def test_delivery_rejects_conflicting_detail_outputs_before_running_renderer(self):
        inventory, overview, path = self._fixture()
        database = next(candidate for candidate in inventory["candidates"] if candidate["kind"] == "database")
        overview["elements"] = [element for element in overview["elements"] if element["id"] != "db"]
        detail = json.loads((self.root / "cache-detail.json").read_text())
        detail.update(title="Database detail", relations=[],
                      elements=[{"id": "db", "type": "database", "name": "Database",
                                 "description": "Database", "provenance": "INFERRED",
                                 "evidence": [database["evidence"]]}])
        output = self.root / "bundle"
        decision = next(item for item in overview["coverage"]["decisions"] if item["candidateId"] == database["id"])
        decision.update(status="detail", element="db", reason="Database detail")

        def publish(name, exit_code=0):
            source = self.root / name
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text(json.dumps(detail))
            decision["detailView"] = name
            path.write_text(json.dumps(overview))
            return self._headless_delivery(output, path, exit_code=exit_code)

        control = publish("database-detail.json")
        self.assertEqual(control.returncode, 0, control.stdout + control.stderr)
        self.assertEqual(set(json.loads(control.stdout)["views"]), {"overview", "details/cache-detail", "details/database-detail"})
        manifest = (output / "manifest.json").read_bytes()
        for name in ("cache-detail.txt", "Cache-detail.txt", "cache-detail/architecture.ir.json.txt"):
            with self.subTest(name=name):
                result = publish(name, exit_code=7)
                self.assertNotEqual(result.returncode, 0)
                report = json.loads(result.stdout)
                self.assertFalse(report["valid"])
                self.assertIn("architecture view output conflict", " ".join(report["problems"]))
                self.assertEqual((output / "manifest.json").read_bytes(), manifest)

    def test_delivery_reports_unreadable_ir_while_freezing_without_publishing(self):
        from unittest.mock import patch
        from generate_architecture import main

        _, _, path = self._fixture()
        output = self.root / "bundle"
        engine = self.root / "fake-drawio"
        self._headless_delivery(self.root / "fixture-bundle", path)
        copyfile = shutil.copyfile
        def interrupt_input_copy(source, target):
            if source == path.resolve():
                source.write_text("{")
            return copyfile(source, target)
        with patch("generate_architecture.shutil.copyfile", side_effect=interrupt_input_copy):
            result = main(["deliver", "--source", str(self.root), "--ir", str(path), "--output", str(output),
                           "--format", "drawio", "--drawio-cli", str(engine), "--export-for", "drawio:svg"])
        self.assertEqual(result, 1)
        self.assertFalse(output.exists())

    def test_delivery_refuses_unowned_file_at_generated_path(self):
        _, _, path = self._fixture()
        output = self.root / "bundle"
        output.mkdir()
        conflict = output / "manifest.json"
        conflict.write_text("notes about the architecture")
        result = self._headless_delivery(output, path)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(conflict.read_text(), "notes about the architecture")
        self.assertFalse((output / "overview").exists())

    def test_delivery_refuses_output_containing_source_or_inputs(self):
        _, _, path = self._fixture()
        result = self._headless_delivery(self.root, path)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertTrue((self.root / "src" / "PaymentController.java").exists())
        self.assertTrue(path.is_file())

    def test_delivery_keeps_recovery_copy_when_exchanged_directory_cannot_be_inspected(self):
        from unittest.mock import patch
        from generate_architecture import _publish_bundle
        from render_native_diagram import _directory_state

        output = self.root / "bundle"
        output.mkdir()
        (output / "notes.md").write_text("preserve")
        stage = self.root / "staging" / "bundle"
        stage.mkdir(parents=True)
        (stage / "generated.md").write_text("new artifact")
        old = _directory_state(output)
        with patch("generate_architecture._directory_state", side_effect=[old, old, OSError("unreadable")]):
            with self.assertRaisesRegex(OSError, "recover edits"):
                _publish_bundle(stage, output, {})
        backup, = self.root.glob("architecture-recovery-*/previous")
        self.assertEqual((backup / "notes.md").read_text(), "preserve")
        self.assertEqual((output / "notes.md").read_text(), "preserve")

    def test_geometry_check_rejects_overlapping_cards(self):
        ir = {"title": "Layout", "scope": {"system": "Demo", "container": "Demo"},
              "elements": [{"id": "a", "type": "service", "name": "A", "description": "A"},
                           {"id": "b", "type": "service", "name": "B", "description": "B"}],
              "relations": []}
        xml = render_landscape(ir)
        self.assertEqual(check_landscape_geometry(xml), [])
        import xml.etree.ElementTree as ET
        tree = ET.fromstring(xml)
        cells = {cell.get("id"): cell for cell in tree.iter("mxCell")}
        cells["node_b"].find("mxGeometry").set("x", cells["node_a"].find("mxGeometry").get("x"))
        self.assertTrue(any("overlap" in problem for problem in
                            check_landscape_geometry(ET.tostring(tree, encoding="unicode"))))


if __name__ == "__main__":
    unittest.main()
