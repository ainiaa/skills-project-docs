"""Public entry points must ship the example resources they link to."""
import contextlib
import hashlib
import io
import json
import re
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
CHINESE_DOCS = "https://github.com/ainiaa/skills-project-docs/blob/main/README.zh-CN.md"
SKILL_CHINESE_DOCS = {
    "project-docs-diagram": "https://github.com/ainiaa/skills-project-docs-diagram/blob/main/README.md",
}


class PublicDocsTests(unittest.TestCase):
    def test_diagram_guide_exports_with_a_receipt_and_links_both_routing_examples(self):
        skill = ROOT / "skills/project-docs-diagram"
        guide = (skill / "SKILL.md").read_text()
        command = re.search(r'`([^`]+render_native_diagram\.py[^`]+--export png[^`]*)`', guide)
        self.assertIsNotNone(command)
        self.assertIn("--render-receipt", command.group(1))
        native = (skill / "references/native-diagrams.md").read_text()
        for heading in ("苹果入库全曲线示例", "对称分流示例"):
            self.assertIn(f"](references/native-diagrams.md#{heading})", guide)
            self.assertIn(f"### {heading}\n", native)
        receipt = "examples/apple-inbound-curved.render.json"
        self.assertIn(f"]({receipt})", native)
        self.assertTrue((skill / "references" / receipt).is_file())

    def test_curved_example_rejects_mismatched_source_or_preview(self):
        if __package__:
            from . import build_npx_bundles as builder
            from .diagram_render_receipt import render_receipt
        else:
            import build_npx_bundles as builder
            from diagram_render_receipt import render_receipt

        relative = Path("skills/project-docs-diagram/references/examples")
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            directory = workspace / relative
            directory.mkdir(parents=True)
            source, preview, receipt = (directory / f"apple-inbound-curved.{suffix}"
                                        for suffix in ("drawio", "png", "render.json"))
            for path in (source, preview):
                path.write_bytes((ROOT / relative / path.name).read_bytes())
            receipt.write_text(render_receipt("drawio", source, [(preview, ["apple-inbound-curved"])]))
            members = [path.relative_to(workspace) for path in (source, preview, receipt)]
            text_chunk = b"tEXtReview\x00Another export"
            preview_bytes = preview.read_bytes()
            different_png = (preview_bytes[:-12] + struct.pack(">I", len(text_chunk) - 4) + text_chunk
                             + struct.pack(">I", zlib.crc32(text_chunk)) + preview_bytes[-12:])
            different_source = source.read_bytes().replace(b"TR-IN-01", b"TR-IN-02")
            self.assertNotEqual(different_source, source.read_bytes())

            with patch.object(builder, "ROOT", workspace), patch.object(builder, "NAMES", ()), \
                    patch.object(builder, "sources", return_value=members), patch("sys.argv", ["bundles", "--check"]):
                self.assertEqual(builder.main(), 0)
                for path, changed, expected in ((source, different_source, "当前图源不匹配"),
                                                (preview, different_png, "当前导出不匹配")):
                    with self.subTest(file=path.name):
                        original = path.read_bytes()
                        try:
                            path.write_bytes(changed)
                            with contextlib.redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as error:
                                builder.main()
                            self.assertEqual(error.exception.code, 2)
                            self.assertIn(expected, stderr.getvalue())
                        finally:
                            path.write_bytes(original)

    def test_case_insensitive_publication_job_runs_all_focused_regressions(self):
        workflow = (ROOT / ".github/workflows/product-acceptance.yml").read_text()
        job = workflow.partition("\n  case-insensitive-publication:\n")[2]
        self.assertTrue(job, "the workflow must include the case-insensitive publication job")
        self.assertRegex(job, r"(?m)^    runs-on: macos-\d+$")
        for name in ("test_api_publication_rejects_portable_path_conflicts_before_creating_outputs",
                     "test_api_publication_keeps_a_valid_max_length_basename",
                     "test_api_publication_locks_paths_to_the_same_physical_directory_once",
                     "test_delivery_rejects_conflicting_detail_outputs_before_running_renderer"):
            self.assertIn(name, job)
        self.assertIn("case-insensitive filesystem", job)
        self.assertIn("result.skipped", job)

    def test_both_quick_starts_use_the_cli_version_verified_by_ci(self):
        version = json.loads((ROOT / "package.json").read_text())["config"]["skills_cli_version"]
        for name, heading in (("README.md", "Quick start"), ("README.zh-CN.md", "快速开始")):
            with self.subTest(document=name):
                quick_start = (ROOT / name).read_text().split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
                self.assertIn(f"npx skills@{version} add ainiaa/skills-project-docs", quick_start)
                self.assertIn(f"npx skills@{version} remove ", quick_start)
                self.assertIn(f"npx skills@{version} update ", quick_start)
                self.assertNotRegex(quick_start, r"npx skills (?:add|remove|update)\b")

    def test_distributed_suite_guides_do_not_publish_local_project_paths(self):
        for name in ('suite-acceptance.md', 'suite-release.md'):
            self.assertNotRegex((ROOT / 'docs' / name).read_text(), r'/Users/[^/\s]+/www/')

    def test_current_installation_inventory_does_not_describe_the_old_six_entry_layout(self):
        text = (ROOT / 'README.zh-CN.md').read_text()
        self.assertNotRegex(text, r'软链接六个 Skill 目录|统一入口与五个专用能力')

    def test_skill_catalog_introductions_are_english_with_chinese_docs(self):
        self.assertRegex((ROOT / "README.zh-CN.md").read_text(), r"[\u4e00-\u9fff]")
        skills = sorted((ROOT / "skills").glob("project-docs*/SKILL.md"))
        self.assertEqual(len(skills), 7)
        for entry in skills:
            with self.subTest(skill=entry.parent.name):
                _, metadata, body = entry.read_text().split("---", 2)
                description = re.search(r"^description: (.+)$", metadata, re.M)
                self.assertIsNotNone(description)
                self.assertNotRegex(description.group(1), r"[\u4e00-\u9fff]")
                heading, introduction, language_link, _ = body.strip().split("\n\n", 3)
                self.assertTrue(heading.startswith("# "))
                self.assertRegex(introduction, r"[A-Za-z]")
                self.assertNotRegex(introduction, r"[\u4e00-\u9fff]")
                self.assertIn(f"]({SKILL_CHINESE_DOCS.get(entry.parent.name, CHINESE_DOCS)})", language_link)

    def test_packaged_guides_keep_chinese_documentation_links(self):
        bundles = sorted((ROOT / "skills").glob("project-docs*/.bundle"))
        self.assertEqual(len(bundles), 7)
        for bundle in bundles:
            guides = sorted((bundle / "skills").glob("project-docs*/GUIDE.md"))
            self.assertIn(bundle / "skills" / bundle.parent.name / "GUIDE.md", guides)
            for guide in guides:
                with self.subTest(bundle=bundle.parent.name, guide=guide.parent.name):
                    link = re.search(r"\[中文文档 / Chinese documentation\]\(([^)]+)\)",
                                     guide.read_text())
                    self.assertIsNotNone(link)
                    self.assertEqual(link.group(1), SKILL_CHINESE_DOCS.get(guide.parent.name, CHINESE_DOCS))

    def test_product_domain_references_are_available_from_all_distributed_guides(self):
        source = ROOT / "skills/project-docs-product"
        guides = [source / "SKILL.md", *(
            ROOT / "skills" / bundle / ".bundle/skills/project-docs-product/GUIDE.md"
            for bundle in ("project-docs", "project-docs-lifecycle", "project-docs-product")
        )]
        for guide in guides:
            with self.subTest(guide=guide.relative_to(ROOT)):
                entry = guide.read_text()
                references = guide.parent / "references"
                for target in ("domains/README.md", "reading-and-change.md", "prd-checklist.md", "prd-delivery.md"):
                    self.assertIn(f"](references/{target}", entry)
                    self.assertTrue((references / target).is_file(), target)
                checklist = (references / "prd-checklist.md").read_text()
                self.assertIn("](workflow.md#内容走读执行与评审留痕)", checklist)
                self.assertIn("](../../project-docs-lifecycle/references/quality-and-trace.md#执行检查点)", checklist)
                domains = references / "domains"
                index = (domains / "README.md").read_text()
                sections = dict(re.findall(r"(?ms)^## (已启用|待专业复核)\n(.*?)(?=^## |\Z)", index))
                self.assertEqual(set(sections), {"已启用", "待专业复核"})
                enabled = re.findall(r"\]\(([a-z0-9-]+\.md)\)", sections["已启用"])
                pending = re.findall(r"\]\(([a-z0-9-]+\.md)\)", sections["待专业复核"])
                self.assertLessEqual({"finance.md", "ecommerce.md", "supply-chain.md"}, set(enabled))
                links = enabled + pending
                self.assertCountEqual(links, [path.name for path in domains.glob("*.md")
                                              if path.name != "README.md"])
                for filename in links:
                    document = (domains / filename).read_text()
                    is_pending = bool(re.search(r"(?m)^> 状态：待专业复核$", document))
                    self.assertEqual(is_pending, filename in pending, filename)
                    if filename in {"finance.md", "ecommerce.md", "supply-chain.md"}:
                        scope = document.split("## 适用范围\n", 1)[1].split("\n## ", 1)[0]
                        self.assertIn("评审既有", scope, filename)

    def test_local_links_in_both_languages_and_showcase_resolve(self):
        documents = [ROOT / "README.md", ROOT / "README.en.md", ROOT / "README.zh-CN.md",
                     ROOT / "docs/examples/petclinic/README.md",
                     ROOT / "docs/examples/petclinic/README.en.md",
                     ROOT / "docs/examples/petclinic/developer-guide.en.md",
                     ROOT / "docs/examples/petclinic/developer-guide.md",
                     ROOT / "docs/media/README.md",
                     ROOT / "docs/SHARING.md",
                     ROOT / "docs/pdlc-capability-map.md",
                     ROOT / "docs/engineering-ownership.md",
                     ROOT / "docs/suite-acceptance.md",
                     ROOT / "docs/suite-release.md",
                     ROOT / "skills/project-docs-product/references/ui-design.md",
                     ROOT / "skills/project-docs-lifecycle/references/coordination.md",
                     *sorted((ROOT / "skills/project-docs-engineering/references").glob("*.md")),
                     ROOT / "references/third-party-notices.md",
                     ROOT / "skills/project-docs-product/references/engineering.md",
                     ROOT / "skills/project-docs-product/references/revision.md",
                     ROOT / "skills/project-docs-product/references/iterations.md",
                     *sorted((ROOT / "skills/project-docs-engineering/assets/examples/iteration-handoff").rglob("*.md")),
                     ROOT / "skills/project-docs-product/references/pdlc.md",
                     *sorted((ROOT / "skills/project-docs-lifecycle/references").glob("engineering*.md")),
                     *sorted((ROOT / "skills/project-docs-lifecycle/references/engineering").glob("*.md")),
                     ROOT / "docs/launch/README.md",
                     ROOT / "docs/launch/first-post.zh-CN.md",
                     ROOT / "docs/launch/first-post.en.md"]
        for document in documents:
            with self.subTest(document=document.relative_to(ROOT)):
                self.assertTrue(document.is_file(), document)
                content = document.read_text()
                for target in re.findall(r"\]\(([^)]+)\)", content):
                    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target) or target.startswith("#"):
                        continue
                    path = unquote(target.split("#", 1)[0])
                    with self.subTest(target=target):
                        self.assertTrue((document.parent / path).exists(), target)

    def test_capability_inventory_has_unique_entries_and_resolvable_owned_methods(self):
        inventory = json.loads((ROOT / 'docs/pdlc-capability-map.json').read_text())
        self.assertEqual(inventory['entry_count'], 38)
        entries = inventory['entries']
        self.assertEqual(len(entries), 38)
        self.assertEqual(len({entry['name'] for entry in entries}), 38)
        for entry in entries:
            with self.subTest(capability=entry['name']):
                method = (ROOT / 'docs' / entry['owned_reference']).resolve()
                self.assertTrue(method.is_relative_to(ROOT))
                self.assertTrue(method.is_file())
                self.assertRegex(entry['sha256'], r'^[a-f0-9]{64}$')
                self.assertTrue(entry['owner'])
                self.assertTrue(entry['limit'])

    def test_showcase_preview_is_a_real_png_and_has_editable_sources(self):
        folder = ROOT / "docs/examples/petclinic"
        for name in ("architecture", "owner-flow"):
            with self.subTest(diagram=name):
                self.assertEqual((folder / f"{name}.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
                self.assertTrue((folder / f"{name}.mmd").read_text().strip())
                self.assertTrue((folder / f"{name}.evidence.json").is_file())

    def test_case_verification_matches_the_published_test_results(self):
        folder = ROOT / "docs/examples/petclinic"
        report = json.loads((folder / "verification.json").read_text())
        check = report["checks"]["upstreamControllerTests"]
        results = (folder / check["results"]).read_bytes()
        self.assertEqual(hashlib.sha256(results).hexdigest(), check["resultsSha256"])
        summary = json.loads(results)
        self.assertEqual(summary["sourceCommit"], report["sourceCommit"])
        self.assertEqual(summary["counts"], check["counts"])
        self.assertGreater(summary["counts"]["tests"], 0)
        self.assertEqual(len(summary["tests"]), summary["counts"]["tests"])
        self.assertEqual(len({(test["className"], test["name"]) for test in summary["tests"]}),
                         len(summary["tests"]))
        self.assertTrue(all(test["status"] == "pass" for test in summary["tests"]))
        self.assertEqual(check["exitCode"], 0)
        self.assertEqual(check["status"], "pass")
        for count in ("failures", "errors", "skipped"):
            self.assertEqual(summary["counts"][count], 0)

    def test_demo_gifs_match_their_checked_receipts_and_language_readmes(self):
        for name, stem, locale in (("README.md", "petclinic-demo.en", "en"),
                                   ("README.zh-CN.md", "petclinic-demo", "zh-CN")):
            folder = ROOT / "docs/media"
            data = (folder / (stem + ".gif")).read_bytes()
            receipt = json.loads((folder / (stem + ".json")).read_text())
            self.assertEqual(receipt["locale"], locale)
            self.assertEqual(data[:6], b"GIF89a")
            self.assertEqual(struct.unpack("<HH", data[6:10]), (960, 600))
            self.assertLessEqual(len(data), 5 * 1024 * 1024)
            self.assertEqual(len(data), receipt["bytes"])
            self.assertEqual(hashlib.sha256(data).hexdigest(), receipt["sha256"])
            self.assertEqual(receipt["frames"], 6)
            self.assertEqual(receipt["loop"], 0)
            self.assertIn("docs/examples/petclinic/verification.json", receipt["sources"])
            self.assertEqual(set(receipt["sources"]), set(receipt["sourceSha256"]))
            for path, digest in receipt["sourceSha256"].items():
                self.assertEqual(hashlib.sha256((ROOT / path).read_bytes()).hexdigest(), digest, path)
            self.assertGreaterEqual(receipt["durationMs"], 15000)
            self.assertLessEqual(receipt["durationMs"], 25000)
            self.assertEqual(sum(receipt["frameDurationsMs"]), receipt["durationMs"])
            self.assertIn("](docs/media/" + stem + ".gif)", (ROOT / name).read_text())

    def test_english_case_preserves_sources_and_has_no_untranslated_body(self):
        folder = ROOT / "docs/examples/petclinic"
        upstream = r"https://github.com/spring-projects/spring-petclinic/(?:blob|tree)/[^\s)]+"
        for stem in ("README", "developer-guide"):
            chinese = (folder / (stem + ".md")).read_text()
            english = (folder / (stem + ".en.md")).read_text()
            self.assertEqual(set(re.findall(upstream, english)), set(re.findall(upstream, chinese)))
            self.assertNotRegex(english.replace("中文", ""), r"[\u4e00-\u9fff]")
            self.assertIn("](verification.json)", english)
            self.assertIn("](controller-test-results.json)", english)
        self.assertEqual(len(re.findall(r"^## \d+\.", (folder / "developer-guide.en.md").read_text(), re.M)), 9)
        homepage = (ROOT / "README.md").read_text()
        self.assertIn("](docs/examples/petclinic/README.en.md)", homepage)
        self.assertIn("](docs/examples/petclinic/developer-guide.en.md)", homepage)

    def test_language_entrypoints_preserve_legacy_section_links(self):
        english = (ROOT / "README.md").read_text()
        chinese = (ROOT / "README.zh-CN.md").read_text()
        legacy = (ROOT / "README.en.md").read_text()
        self.assertIn("## Quick start", english)
        self.assertIn("[中文](README.zh-CN.md)", english)
        self.assertIn("[English](README.md)", chinese)
        self.assertIn("## 安装与升级", chinese)
        self.assertIn("## 生命周期首个切片", chinese)
        for title, slug in (("Quick start", "quick-start"), ("Choose a task", "choose-a-task"),
                            ("Trust and limits", "trust-and-limits"),
                            ("Try it and share feedback", "try-it-and-share-feedback")):
            self.assertIn("## " + title, legacy)
            self.assertIn("](README.md#" + slug + ")", legacy)
        slugs = ("快速开始|选哪个-skill|按读者与用途交付|eli5-与多场景图解|为什么会有它|"
                 "产品需求与可点击原型|prd-与增量需求|可点击原型与实际验收|结构校验与历史修订|"
                 "上游能力与验证边界|能力与边界|四个渲染引擎分别能画什么|一页说明archify-explainer|"
                 "安装与升级|宿主支持|渲染引擎要另外安装吗|使用-project-docs-api|使用-project-docs-overview|"
                 "使用-project-docs-diagram|引擎如何参与生成|文档|开发与验证|参考与鸣谢|许可与反馈|生命周期首个切片")
        for slug in slugs.split("|"):
            with self.subTest(legacy_section=slug):
                self.assertIn(f'<a id="{slug}"></a>', english)
                self.assertIn("README.zh-CN.md#" + slug, english)


if __name__ == "__main__":
    unittest.main()
