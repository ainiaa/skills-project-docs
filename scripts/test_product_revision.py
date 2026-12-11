"""Requirement revisions invalidate only declared dependent evidence. Jeff.Liu"""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import test_product_handoff as fixtures
import test_lifecycle_record as lifecycle_fixtures
from lifecycle_record import check_record, update_record
from product_inputs import freeze_inputs


class ProductRevisionTests(unittest.TestCase):
    def setUp(self):
        fixtures.ProductHandoffTests.setUp(self)
        self.prd.write_text(self.prd.read_text()+'''
### SRC-002 另一来源
名称编辑的既有决定。
### FR-002 编辑名称
状态：已确认
依据：SRC-002
原型：否
确认记录：业务负责人 产品版本 v1
#### AC-002 编辑成功
给定有效名称，保存后显示新名称。
''')
        self.before=freeze_inputs(self.prd)
        data=lifecycle_fixtures.record()
        independent=copy.deepcopy(data['artifacts'][0])
        independent.update(id='other',branch='independent',depends_on=[])
        independent['evidence'][0]['subject']['id']='other'
        data['artifacts'].append(independent)
        data['branches'].append({'id':'independent','route':'configuration','required':['other']})
        self.record_path=self.root/'lifecycle.json'
        self.record_path.write_text(json.dumps(data))
        self.bindings={'FR-001':['requirement'],'FR-002':['other']}

    def changed(self):
        self.prd.write_text(self.prd.read_text().replace('产品版本：v1','产品版本：v2').replace('产品版本 v1','产品版本 v2').replace('显示当前状态。','显示状态和更新时间。'))
        return freeze_inputs(self.prd)

    def plan(self, after=None, record=True):
        from product_revision import plan_revision
        return plan_revision(self.before,after or self.changed(),record_path=self.record_path if record else None,
                             bindings=self.bindings if record else None)

    def role_snapshot(self, version, code='REQ-ROLE', details='单据显示当前状态。', shared='共用范围。', flow=None):
        import hashlib

        folder = self.root / version
        folder.mkdir()
        identity = f'> 需求编码：{code}\n> 产品版本：{version}\n> 状态：已确认\n'
        baseline = '# 需求\n' + identity + '> 交付角色：engineering\n> 功能追踪角色：engineering\n'
        role = '# 产研稿\n' + identity + '> 角色：engineering\n> 功能需求：FR-001 FR-002\n\n'
        role += '## 范围\n' + shared + '\n\n[基线](prd.md)\n\n## 核心功能与核心流程\n'
        for number, rule, detail in (('001', '仅本人可查。', details), ('002', '允许编辑自己的名称。', '不改变归属。')):
            diagram = 'flow.svg' if number == '002' and flow else '无'
            baseline += (f'\n### FR-{number} 需求\n状态：已确认\n依据：SRC-001\n原型：否\n'
                         f'适用角色：engineering\n规则 FR-{number}：{rule}\n配图：{diagram}\n'
                         f'确认记录：产品负责人确认 {version}。\n\n#### AC-{number} 验收\n'
                         '验收条件：发起操作。\n预期结果：按已确认规则处理。\n既有实现结果：不适用\n')
            role += f'\n### FR-{number} 需求\n\n规则 FR-{number}：{rule}\n\n{detail}\n'
            if diagram != '无':
                (folder / diagram).write_text(f'<svg xmlns="http://www.w3.org/2000/svg"><text>{flow}</text></svg>')
                role += f'\n![名称编辑流程]({diagram})\n'
        baseline += '\n### SRC-001 已确认规则\n合成数据。\n'
        def artifact(name, text):
            path = folder / name
            path.write_text(text)
            return {'path': name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        manifest = folder / 'bundle.json'
        manifest.write_text(json.dumps({'schemaVersion': 1, 'requirementCode': code, 'version': version,
            'artifacts': {'prd': artifact('prd.md', baseline), 'rolePrds': [artifact('engineering.md', role)]}}))
        return freeze_inputs(bundle=manifest)

    def _update_bundle(self, snapshot, change):
        from product_bundle import digest

        path = Path(snapshot['bundle']['path'])
        manifest = json.loads(path.read_text())
        def item(name):
            return {'path': name, 'sha256': digest(path.parent / name)}
        change(path.parent, manifest, item)
        path.write_text(json.dumps(manifest))
        return path

    def test_role_bundle_preserves_proven_historical_confirmation(self):
        from product_bundle import check_details
        from product_inputs import validate_snapshot

        original = self.role_snapshot('r1')
        current = self.role_snapshot('r2')
        def inherit(root, manifest, item):
            (root / 'previous.md').write_bytes(Path(original['prd']).read_bytes())
            prd = root / 'prd.md'
            prd.write_text(prd.read_text().replace('确认 r2。', '确认 r1。'))
            manifest['artifacts'].update(prd=item('prd.md'), baselines=[item('previous.md')])
        path = self._update_bundle(current, inherit)
        self.assertEqual(check_details(path)['rolePrdCheck']['problems'], [])
        frozen = freeze_inputs(bundle=path)
        baseline = path.parent / 'previous.md'
        baseline.write_text('Unrelated current worktree content')
        self.assertEqual(validate_snapshot(frozen), frozen)
        with self.assertRaisesRegex(ValueError, '交付物已变化'):
            freeze_inputs(bundle=path)

    def test_role_bundle_reuses_history_when_project_check_block_is_unchanged(self):
        from product_bundle import check_details
        from product_inputs import validate_snapshot

        before = self.role_snapshot('r1')
        after = self.role_snapshot('r2')
        block = '\n```project-checks\n{"items":[],"changes":[]}\n```\n'
        def attach(root, manifest, item):
            history = root / 'previous.md'
            history.write_text(Path(before['prd']).read_text() + block)
            prd = root / 'prd.md'
            prd.write_text(prd.read_text().replace('确认 r2。', '确认 r1。') + block)
            manifest['artifacts'].update(prd=item('prd.md'), baselines=[item(history.name)])
        path = self._update_bundle(after, attach)
        self.assertEqual(check_details(path)['rolePrdCheck']['problems'], [])
        frozen = freeze_inputs(bundle=path)
        self.assertEqual(validate_snapshot(frozen), frozen)
        def changed(root, manifest, item):
            prd = root / 'prd.md'
            prd.write_text(prd.read_text().replace('仅本人可查。', '所有人可查。'))
            manifest['artifacts']['prd'] = item('prd.md')
        self._update_bundle(after, changed)
        with self.assertRaisesRegex(ValueError, '重新确认'):
            freeze_inputs(bundle=path)

    def test_shared_diagram_only_invalidates_the_owner_of_a_changed_scenario(self):
        from product_revision import _plan, plan_revision, validate_revision

        def snapshot(version, scenarios, reverse_exports=False):
            result = self.role_snapshot(version, flow='shared export')
            def attach(root, manifest, item):
                (root / 'flow.mmd').write_text('flowchart LR\nA --> B\n')
                (root / 'copy.svg').write_bytes((root / 'flow.svg').read_bytes())
                exports = [item('flow.svg'), item('copy.svg')]
                manifest['diagrams'] = [{'version': version, 'requirements': ['FR-001', 'FR-002'],
                                         'scenarios': scenarios, 'source': item('flow.mmd'),
                                         'exports': list(reversed(exports)) if reverse_exports else exports}]
            return freeze_inputs(bundle=self._update_bundle(result, attach))
        before = snapshot('r1', ['AC-002'])
        after = snapshot('r2', ['AC-001', 'AC-002'])
        changed = plan_revision(before, after)
        self.assertEqual(changed['affected_requirements'], ['FR-001'])
        self.assertEqual(changed['affected_acceptance'], ['AC-001'])
        reordered = snapshot('r3', ['AC-002', 'AC-001'], reverse_exports=True)
        self.assertEqual(plan_revision(after, reordered)['affected_requirements'], [])
        old_report = _plan(before, after, None, None, None, changed['prepared_at'], projection='legacy_diagram_scenarios')
        self.assertEqual(old_report['affected_requirements'], ['FR-001', 'FR-002'])
        self.assertEqual(validate_revision(old_report), old_report)

    def test_revision_reports_only_diagram_items_of_changed_requirements_or_acceptance(self):
        from product_revision import _plan, apply_impact, plan_revision, validate_revision

        def snapshot(version, *, reassign=False, **kwargs):
            result = self.role_snapshot(version, flow="余额核销", **kwargs)
            def attach(root, manifest, item):
                (root / "flow.drawio").write_text('<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
                    '<mxCell id="check" vertex="1" value="校验" parent="1"/>'
                    '<mxCell id="apply" vertex="1" value="提交" parent="1"/>'
                    '<mxCell id="retry" edge="1" source="check" target="apply" parent="1"/></root></mxGraphModel>')
                if version == 'r3':
                    prd = root / 'prd.md'
                    old = '预期结果：按已确认规则处理。'
                    main, tail = prd.read_text().rsplit(old, 1)
                    prd.write_text(main + '预期结果：余额不足时进入复核。' + tail)
                    manifest['artifacts']['prd'] = item('prd.md')
                manifest["diagrams"] = [{"version": version, "requirements": ["FR-001", "FR-002"],
                    "scenarios": ["AC-001", "AC-002"], "source": item("flow.drawio"), "exports": [item("flow.svg")],
                    "trace": [
                        {"artifactRef": "cell:check", "requirement": "FR-001", "document": "engineering.md",
                         "section": "FR-001 需求", "quote": "仅本人可查。"},
                        {"artifactRef": "cell:apply", "requirement": "FR-002", "document": "engineering.md",
                         "section": "FR-002 需求", "quote": "允许编辑自己的名称。"},
                        {"artifactRef": "cell:retry", "requirement": "FR-002", "scenario": "AC-002",
                         "document": "prd.md", "section": "AC-002 验收",
                         "quote": "余额不足时进入复核。" if version == "r3" else "按已确认规则处理。"}]}]
                if reassign:
                    moved = manifest["diagrams"][0]["trace"][1]
                    moved.update(requirement="FR-001", section="FR-001 需求", quote="仅本人可查。")
            return freeze_inputs(bundle=self._update_bundle(result, attach))

        original = snapshot("r1")
        updated = snapshot("r2", details="单据显示当前状态和更新时间。")
        report = plan_revision(original, updated)
        self.assertEqual([item["artifactRef"] for item in report["affected_diagram_items"]], ["cell:check"])
        self.assertEqual(validate_revision(report), report)
        report = plan_revision(updated, snapshot("r3", details="单据显示当前状态和更新时间。"))
        retry = next(item for item in report["affected_diagram_items"] if item["artifactRef"] == "cell:retry")
        self.assertIn("scenario_changed", retry["reasons"])
        record = json.loads(self.record_path.read_text())
        self.record_path.write_text(json.dumps({**record, "subject_ref": "REQ-ROLE"}))
        moved = snapshot("r4", reassign=True)
        report = plan_revision(original, moved, record_path=self.record_path, bindings=self.bindings)
        self.assertEqual(report["affected_requirements"], ["FR-001", "FR-002"])
        self.assertEqual(set(report["affected_artifacts"]), {"requirement", "other", "test"})
        self.assertIsNotNone(report["record_update"])
        old = _plan(original, moved, str(self.record_path), record | {"subject_ref": "REQ-ROLE"}, self.bindings,
                    report["prepared_at"], projection="legacy_diagram_trace")
        self.assertEqual(old["affected_artifacts"], [])
        self.assertEqual(validate_revision(old), old)
        with self.assertRaisesRegex(ValueError, "prepare a new report"):
            apply_impact(old)
        self.assertEqual(apply_impact(report)["status"], "applied")
        current = json.loads(self.record_path.read_text())
        statuses = {item["id"]: item["status"] for item in current["artifacts"]}
        self.assertTrue(all(statuses[ident] == "pending_confirmation" for ident in report["affected_artifacts"]))

    def test_shared_drawio_trace_scopes_semantics_and_reports_layout_review(self):
        from product_revision import _plan, plan_revision, validate_revision

        def snapshot(version, *, label="Inspect", lane="Reviewer", x=20, style="rounded=1;fillColor=#eeeeee;"):
            base = self.role_snapshot(version, flow=f"preview at {x}")
            def attach(root, manifest, item):
                (root / "flow.drawio").write_text(
                    '<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
                    f'<mxCell id="lane" style="swimlane" vertex="1" parent="1" value="{lane}"/>'
                    f'<mxCell id="inspect" vertex="1" parent="lane" value="{label}" style="{style}">'
                    f'<mxGeometry as="geometry" x="{x}" y="20" width="120" height="60"/></mxCell>'
                    '<mxCell id="apply" vertex="1" parent="lane" value="Apply"/></root></mxGraphModel>')
                manifest["diagrams"] = [{"version": version, "requirements": ["FR-001", "FR-002"],
                    "scenarios": ["AC-001", "AC-002"], "source": item("flow.drawio"), "exports": [item("flow.svg")],
                    "trace": [
                        {"artifactRef": "cell:inspect", "requirement": "FR-001", "document": "engineering.md",
                         "section": "FR-001 需求", "quote": "仅本人可查。"},
                        {"artifactRef": "cell:apply", "requirement": "FR-002", "document": "engineering.md",
                         "section": "FR-002 需求", "quote": "允许编辑自己的名称。"}]}]
            return freeze_inputs(bundle=self._update_bundle(base, attach))

        original = snapshot("s1")
        renamed = snapshot("s2", label="Inspect request")
        report = plan_revision(original, renamed)
        self.assertEqual(report["affected_requirements"], ["FR-001"])
        self.assertEqual([item["artifactRef"] for item in report["affected_diagram_items"]], ["cell:inspect"])
        self.assertEqual(validate_revision(report), report)
        legacy = _plan(original, renamed, None, None, None, report["prepared_at"], projection="legacy_whole_diagram")
        self.assertEqual(legacy["affected_requirements"], ["FR-001", "FR-002"])
        self.assertEqual(validate_revision(legacy), legacy)
        layout = plan_revision(original, snapshot("s3", x=40))
        self.assertEqual(layout["affected_requirements"], [])
        self.assertEqual(layout["affected_diagram_items"], [])
        self.assertEqual(layout["diagram_visual_review"], ["flow.drawio"])
        shared = plan_revision(original, snapshot("s4", lane="Manager"))
        self.assertEqual(shared["affected_requirements"], ["FR-001", "FR-002"])
        reordered = snapshot("s5", style="fillColor=#eeeeee;rounded=1;")
        visual = plan_revision(original, reordered)
        self.assertEqual(visual["affected_requirements"], [])
        self.assertEqual(visual["diagram_visual_review"], ["flow.drawio"])
        prior = _plan(original, reordered, None, None, None, visual["prepared_at"], projection="legacy_scoped_diagram")
        self.assertEqual(prior["affected_requirements"], ["FR-001"])
        self.assertEqual(validate_revision(prior), prior)
        repeated = snapshot("s6", style="rounded=1;rounded=0;fillColor=#eeeeee;")
        swapped = snapshot("s7", style="rounded=0;rounded=1;fillColor=#eeeeee;")
        self.assertEqual(plan_revision(repeated, swapped)["affected_requirements"], ["FR-001"])

    def test_render_receipt_remains_frozen_and_available_to_offline_validation(self):
        from diagram_dependency import drawing_module
        render_receipt = drawing_module("diagram_render_receipt").render_receipt
        from product_inputs import require_current_inputs, validate_snapshot

        base = self.role_snapshot("binding", flow="preview")
        def attach(root, manifest, item):
            source = root / "diagram.drawio"
            source.write_text('<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
                              '<mxCell id="a" vertex="1" parent="1"/></root></mxGraphModel>')
            receipt = root / "diagram.drawio.render.json"
            receipt.write_text(render_receipt("drawio", source, [(root / "flow.svg", ["0"])]))
            manifest["diagrams"] = [{"version": "binding", "requirements": ["FR-002"], "scenarios": ["AC-002"],
                                     "source": item(source.name), "exports": [item("flow.svg")],
                                     "renderReceipt": item(receipt.name)}]
        path = self._update_bundle(base, attach)
        saved = freeze_inputs(bundle=path)
        receipt_path = path.parent / "diagram.drawio.render.json"
        self.assertIn(str(receipt_path), saved["documents"])
        receipt_path.write_text("{}")
        validate_snapshot(saved)
        with self.assertRaisesRegex(ValueError, "frozen input changed"):
            require_current_inputs(saved)

    def test_plantuml_include_is_frozen_and_rechecked_when_reusing_inputs(self):
        from diagram_dependency import drawing_module
        render_receipt = drawing_module("diagram_render_receipt").render_receipt
        from product_inputs import require_current_inputs, validate_snapshot

        base = self.role_snapshot("includes", flow="preview")

        def attach(root, manifest, item):
            source = root / "diagram.puml"
            source.write_text("@startuml\n!include parts/branch.puml\n@enduml\n")
            include = root / "parts/branch.puml"
            include.parent.mkdir()
            include.write_text("Requester -> Approver: Refund\n")
            receipt = root / "diagram.plantuml.render.json"
            receipt.write_text(render_receipt("plantuml", source, [(root / "flow.svg", ["1"])],
                                              dependencies=[include]))
            manifest["diagrams"] = [{"version": "includes", "requirements": ["FR-002"], "scenarios": ["AC-002"],
                                     "source": item(source.name), "exports": [item("flow.svg")],
                                     "renderReceipt": item(receipt.name)}]

        path = self._update_bundle(base, attach)
        saved = freeze_inputs(bundle=path)
        include = path.parent / "parts/branch.puml"
        self.assertIn(str(include), [item["path"] for item in saved["files"]])
        include.write_text("Requester -> Approver: Cancel\n")
        self.assertEqual(validate_snapshot(saved), saved)
        with self.assertRaisesRegex(ValueError, "frozen input changed"):
            require_current_inputs(saved)
        with self.assertRaisesRegex(ValueError, "parts/branch.puml"):
            freeze_inputs(bundle=path)

    def test_role_revision_includes_bundle_diagram_source_and_ownership(self):
        from product_revision import plan_revision

        def snapshot(version, source, requirements):
            result = self.role_snapshot(version, flow='same export')
            def attach(root, manifest, item):
                (root / 'flow.mmd').write_text(source)
                manifest['diagrams'] = [{'version': version, 'requirements': requirements, 'scenarios': ['AC-002'],
                                         'source': item('flow.mmd'), 'exports': [item('flow.svg')]}]
            return freeze_inputs(bundle=self._update_bundle(result, attach))
        old = snapshot('r1', 'flowchart LR\nA --> B\n', ['FR-002'])
        same = snapshot('r2', 'flowchart LR\nA --> B\n', ['FR-002'])
        changed = snapshot('r3', 'flowchart LR\nA --> C\n', ['FR-002'])
        self.assertEqual(plan_revision(old, same)['affected_requirements'], [])
        report = plan_revision(same, changed)
        self.assertEqual(report['affected_requirements'], ['FR-002'])
        self.assertEqual(report['affected_acceptance'], ['AC-002'])
        assigned = snapshot('r4', 'flowchart LR\nA --> C\n', ['FR-001', 'FR-002'])
        self.assertEqual(plan_revision(changed, assigned)['affected_requirements'], ['FR-001'])

    def test_role_revision_version_only_and_scoped_prose_changes(self):
        from product_revision import plan_revision

        before = self.role_snapshot('r1')
        version_only = self.role_snapshot('r2')
        state = json.loads(self.record_path.read_text())
        self.record_path.write_text(json.dumps({**state, 'subject_ref': 'REQ-ROLE'}))
        report = plan_revision(before, version_only, record_path=self.record_path, bindings=self.bindings)
        self.assertTrue(report['version_changed'])
        self.assertEqual(report['affected_requirements'], [])
        self.assertEqual(report['affected_acceptance'], [])
        self.assertIsNone(report['record_update'])
        scoped = self.role_snapshot('r3', details='单据显示当前状态及更新时间。')
        report = plan_revision(version_only, scoped)
        self.assertEqual(report['affected_requirements'], ['FR-001'])
        self.assertEqual(report['affected_acceptance'], ['AC-001'])
        shared = self.role_snapshot('r4', shared='共用范围调整。')
        report = plan_revision(version_only, shared)
        self.assertEqual(report['affected_requirements'], ['FR-001', 'FR-002'])
        with_flow = self.role_snapshot('r5', flow='先打开详情')
        changed_flow = self.role_snapshot('r6', flow='先选择单据再打开详情')
        self.assertEqual(plan_revision(with_flow, changed_flow)['affected_requirements'], ['FR-002'])

    def handoff_snapshot(self, version, changed_document=None, *, flow=None, formatted=False):
        import hashlib

        base = self.role_snapshot(version, flow=flow)
        bundle = Path(base['bundle']['path'])
        manifest = json.loads(bundle.read_text())
        if formatted:
            for artifact in manifest['artifacts']['rolePrds']:
                role = bundle.parent / artifact['path']
                role.write_text(role.read_text().replace('> 产品版本：', '> **产品版本**：'))
                artifact['sha256'] = hashlib.sha256(role.read_bytes()).hexdigest()
        handoff = manifest['artifacts']['handoff'] = {}
        for kind in ('design', 'acceptance'):
            path = bundle.parent / f'{kind}.md'
            text = (f'# 交接\n> 需求编码：REQ-ROLE\n> 产品版本：{version}\n> 状态：已确认\n\n'
                    '[基线](prd.md)\n')
            for number in ('001', '002'):
                acceptance = f'**AC-{number}**' if formatted else f'AC-{number}'
                text += (f'\n### {acceptance} 验收\n所属需求：FR-{number}\n'
                         '验收条件：发起操作。\n预期结果：按已确认规则处理。\n')
                if kind == 'acceptance':
                    text += '既有实现结果：不适用\n'
                if kind == changed_document and number == '001':
                    text += '失败恢复后保留尚未提交的输入。\n'
            path.write_text(text)
            handoff[kind] = {'path': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        bundle.write_text(json.dumps(manifest))
        return freeze_inputs(bundle=bundle)

    def test_role_revision_tracks_engineering_plan_and_acceptance_by_ac(self):
        from product_revision import apply_impact, plan_revision

        before = self.handoff_snapshot('r1')
        self.assertEqual(plan_revision(before, self.handoff_snapshot('r2'))['affected_requirements'], [])
        data = json.loads(self.record_path.read_text())
        self.record_path.write_text(json.dumps({**data, 'subject_ref': 'REQ-ROLE'}))
        for version, changed in (('r3', 'design'), ('r4', 'acceptance')):
            with self.subTest(changed=changed):
                report = plan_revision(before, self.handoff_snapshot(version, changed), record_path=self.record_path,
                                       bindings=self.bindings)
                self.assertEqual(report['affected_requirements'], ['FR-001'])
                self.assertEqual(report['affected_acceptance'], ['AC-001'])
                self.assertEqual(report['affected_artifacts'], ['requirement', 'test'])
                self.assertEqual(report['record_update']['candidate']['artifacts'][-1], data['artifacts'][-1])
        self.assertEqual(apply_impact(report)['status'], 'applied')

    def test_markdown_formatting_keeps_handoff_impact_precise(self):
        from product_revision import plan_revision

        before = self.handoff_snapshot('r1', formatted=True)
        newer = self.handoff_snapshot('r2', formatted=True)
        self.assertEqual(plan_revision(before, newer)['affected_requirements'], [])
        changed = self.handoff_snapshot('r3', 'design', formatted=True)
        report = plan_revision(newer, changed)
        self.assertEqual(report['affected_requirements'], ['FR-001'])
        self.assertEqual(report['affected_acceptance'], ['AC-001'])

    def test_separate_historical_role_quote_before_first_section_affects_its_requirements(self):
        import hashlib
        from product_revision import plan_revision

        snapshots = []
        for version, rule in (('r1', '允许恢复旧单'), ('r2', '旧单已关闭，禁止恢复')):
            base = self.role_snapshot(version)
            manifest = Path(base['bundle']['path'])
            document = json.loads(manifest.read_text())
            artifact = document['artifacts']['rolePrds'][0]
            role = manifest.parent / artifact['path']
            role.write_text(role.read_text().replace('## 范围',
                f'> 需求编码：OLD-007\n> 状态：{rule}\n\n## 范围'))
            artifact['sha256'] = hashlib.sha256(role.read_bytes()).hexdigest()
            manifest.write_text(json.dumps(document))
            snapshots.append(freeze_inputs(bundle=manifest))
        impact = plan_revision(*snapshots)
        self.assertEqual(impact['affected_requirements'], ['FR-001', 'FR-002'])
        self.assertEqual(impact['affected_acceptance'], ['AC-001', 'AC-002'])

    def test_applied_legacy_report_only_supplements_new_impact_and_replays(self):
        from product_revision import apply_impact, plan_revision

        before = self.handoff_snapshot('r1', flow='旧流程')
        after = self.handoff_snapshot('r2', 'design', flow='新流程')
        initial = {**json.loads(self.record_path.read_text()), 'subject_ref': 'REQ-ROLE'}
        self.record_path.write_text(json.dumps(initial))
        with patch('product_revision.revision_requirement_fingerprints', lambda snapshot: snapshot['requirements']):
            report = plan_revision(before, after, record_path=self.record_path, bindings=self.bindings)
        self.assertEqual(report['affected_artifacts'], ['other'])
        with self.assertRaisesRegex(ValueError, 'prepare a new report'):
            apply_impact(report)
        self.assertEqual(json.loads(self.record_path.read_text()), initial)
        prior = report['record_update']['candidate']
        update_record(self.record_path, prior, initial['revision'])
        saved = self.root / 'legacy-report.json'
        saved.write_text(json.dumps(report))
        command = [sys.executable, '-B', str(Path(__file__).with_name('product_revision.py')), '--report', str(saved)]
        previous = self.record_path.read_bytes()
        review = subprocess.run(command, capture_output=True, text=True, check=True)
        preview = json.loads(review.stdout)
        self.assertEqual(preview['affected_artifacts'], ['requirement', 'test'])
        self.assertNotEqual(preview['fingerprint'], report['fingerprint'])
        wrong = subprocess.run(command + ['--apply', '--expected-impact', report['fingerprint']],
                               capture_output=True, text=True)
        self.assertNotEqual(wrong.returncode, 0)
        with self.assertRaisesRegex(ValueError, 'supplement.*fingerprint'):
            apply_impact(report)
        self.assertEqual(self.record_path.read_bytes(), previous)

        result = subprocess.run(command + ['--apply', '--expected-impact', preview['fingerprint']],
                                capture_output=True, text=True, check=True)
        current = json.loads(result.stdout)
        self.assertEqual(current['status'], 'applied')
        completed = json.loads(self.record_path.read_text())
        self.assertEqual(completed['revision'], prior['revision'] + 1)
        previous_nodes = {node['id']: node for node in prior['artifacts']}
        for node in completed['artifacts']:
            old = previous_nodes[node['id']]
            if node['id'] in {'requirement', 'test'}:
                self.assertEqual(node['version'], old['version'] + 1)
                self.assertEqual(node['status'], 'pending_confirmation')
            else:
                self.assertEqual(node, old)
        self.assertEqual(apply_impact(report)['status'], 'resumed')
        latest = {**completed, 'revision': completed['revision'] + 1, 'owner': 'new-owner'}
        update_record(self.record_path, latest, completed['revision'])
        self.assertEqual(apply_impact(report)['status'], 'resumed')
        self.assertEqual(json.loads(self.record_path.read_text()), latest)

    def test_revision_rejects_different_requirement_code_before_touching_lifecycle(self):
        from product_revision import apply_impact, plan_revision

        before = self.role_snapshot('r1')
        unrelated = self.role_snapshot('r2', code='REQ-OTHER')
        prior = self.record_path.read_bytes()
        with self.assertRaisesRegex(ValueError, '需求编码'):
            plan_revision(before, unrelated, record_path=self.record_path, bindings=self.bindings)
        with self.assertRaisesRegex(ValueError, '需求编码'):
            apply_impact({'before': before, 'after': unrelated, 'record_path': str(self.record_path),
                          'record_before': json.loads(prior), 'bindings': self.bindings,
                          'prepared_at': '2026-11-30T12:00:00+08:00'})
        self.assertEqual(self.record_path.read_bytes(), prior)

    def test_revision_binds_lifecycle_record_to_the_requirement_code(self):
        from product_revision import apply_impact, plan_revision

        before = self.role_snapshot('r1', code='REQ-ONE')
        after = self.role_snapshot('r2', code='REQ-ONE', details='单据显示当前状态和更新时间。')
        mismatched = {**json.loads(self.record_path.read_text()), 'subject_ref': 'REQ-OTHER'}
        self.record_path.write_text(json.dumps(mismatched))
        prior = self.record_path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'Lifecycle.*需求编码'):
            plan_revision(before, after, record_path=self.record_path, bindings=self.bindings)
        with self.assertRaisesRegex(ValueError, 'Lifecycle.*需求编码'):
            apply_impact({'before': before, 'after': after, 'record_path': str(self.record_path),
                          'record_before': mismatched, 'bindings': self.bindings, 'prepared_at': '2026-11-30T12:00:00+08:00'})
        self.assertEqual(self.record_path.read_bytes(), prior)
        self.record_path.write_text(json.dumps({**mismatched, 'subject_ref': 'REQ-ONE'}))
        report = plan_revision(before, after, record_path=self.record_path, bindings=self.bindings)
        self.assertEqual(apply_impact(report)['status'], 'applied')

    def test_bundle_manifest_is_strict_at_online_and_offline_entries(self):
        import hashlib
        from product_bundle import check_details
        from product_inputs import digest, validate_snapshot

        snapshot = self.role_snapshot('r1', code='REQ-ONE')
        manifest = Path(snapshot['bundle']['path'])
        clean = manifest.read_text()
        for old, replacement, problem in (
                ('"requirementCode": "REQ-ONE"', '"requirementCode":"REQ-OTHER", "requirementCode":"REQ-ONE"', '重复'),
                ('"artifacts":', '"artifacts": {}, "artifacts":', '重复'),
                ('"sha256":', '"sha256": "ab", "sha256":', '重复'),
                ('"schemaVersion": 1', '"schemaVersion": true', '版本'),
                ('"schemaVersion": 1', '"schemaVersion": NaN', 'JSON')):
            with self.subTest(replacement=replacement):
                changed = clean.replace(old, replacement, 1)
                self.assertNotEqual(clean, changed)
                manifest.write_text(changed)
                with self.assertRaisesRegex(ValueError, problem):
                    check_details(manifest)
                with self.assertRaisesRegex(ValueError, problem):
                    freeze_inputs(bundle=manifest)
                offline = copy.deepcopy(snapshot)
                offline['bundle']['text'] = changed
                item = next(value for value in offline['files'] if value['path'] == str(manifest))
                item['sha256'] = hashlib.sha256(changed.encode()).hexdigest()
                offline['fingerprint'] = digest({key: value for key, value in offline.items() if key != 'fingerprint'})
                with self.assertRaisesRegex(ValueError, problem):
                    validate_snapshot(offline)

    def test_changed_source_bytes_with_same_rule_do_not_require_a_scope_decision(self):
        from test_product_inputs import ProductInputsTests
        from product_revision import plan_revision
        from lifecycle_quality import reference
        ProductInputsTests.project_index(self)
        before = freeze_inputs(self.prd)
        source = self.root / 'decisions.md'
        old_hash = reference(self.root, source.name)['sha256']
        source.write_text(source.read_text() + '\nUnrelated editorial note.\n')
        new_hash = reference(self.root, source.name)['sha256']
        self.prd.write_text(self.prd.read_text().replace(old_hash, new_hash))
        report = plan_revision(before, freeze_inputs(self.prd))
        self.assertTrue(report['scope_ready'])
        self.assertEqual(report['changes']['project_checks']['unchanged'], ['PROJECT-KEEP-ID'])

    def test_project_scope_changes_require_a_frozen_decision_and_affect_only_owning_requirement(self):
        from test_product_inputs import ProductInputsTests
        from product_revision import plan_revision, apply_impact
        ProductInputsTests.project_index(self)
        before = freeze_inputs(self.prd)
        original = self.prd.read_text()
        self.prd.write_text(original.replace('"required": true', '"required": false'))
        after = freeze_inputs(self.prd)
        report = plan_revision(before, after, record_path=self.record_path, bindings=self.bindings)
        self.assertIn('scope_ready', report, 'project scope changes are not reconciled')
        self.assertFalse(report['scope_ready'])
        self.assertEqual(report['affected_requirements'], ['FR-001'])
        prior = self.record_path.read_bytes()
        with self.assertRaises(ValueError):
            apply_impact(report)
        self.assertEqual(self.record_path.read_bytes(), prior)
        from product_handoff import prepare_revision
        with patch('product_handoff._require_capability'), self.assertRaisesRegex(ValueError, 'scope'):
            prepare_revision({}, {'converge_root': self.root}, report)
        from product_handoff import _validate_iteration
        previous = {key: '' for key in ('path', 'baseline', 'target', 'product_version', 'requirements', 'acceptance')}
        with patch('product_handoff._require_capability'), self.assertRaisesRegex(ValueError, 'scope'):
            _validate_iteration({'converge_root': self.root}, {'previous': previous, 'business_target': 'REQ',
                                                             'completion': {}, 'impact': report})
        # The decision lives in the newly frozen input, not in the mutable report.
        from lifecycle_quality import reference
        source = self.root / 'decisions.md'
        source.write_text('Keep request identifiers.\nBusiness decided this check is optional in v2.\n')
        content = original.replace('"required": true', '"required": false')
        old_source = before['project_checks']['PROJECT-KEEP-ID']['source']['sha256']
        content = content.replace(old_source, reference(self.root, source.name)['sha256'])
        from product_inputs import digest
        self.prd.write_text(content)
        changed_scope = freeze_inputs(self.prd)['project_checks']['PROJECT-KEEP-ID']
        decision = {'id': 'PROJECT-KEEP-ID', 'reason': 'Approved scope reduction.',
                    'before': digest(before['project_checks']['PROJECT-KEEP-ID']), 'after': digest(changed_scope),
                    'source': reference(self.root, source.name, 'Business decided this check is optional in v2.')}
        content = content.replace('"changes": []', '"changes": ' + json.dumps([decision]))
        self.prd.write_text(content)
        approved = plan_revision(before, freeze_inputs(self.prd))
        self.assertTrue(approved['scope_ready'], approved)
        self.assertEqual(approved['changes']['project_checks']['modified'], ['PROJECT-KEEP-ID'])
        # The same decision cannot certify a different later definition.
        self.prd.write_text(content.replace('"method": "review"', '"method": "test"'))
        replay = plan_revision(before, freeze_inputs(self.prd))
        self.assertFalse(replay['scope_ready'], 'an old decision was reused for another scope change')

    def test_project_rule_removal_without_a_decision_is_a_scope_gap(self):
        from test_product_inputs import ProductInputsTests
        from product_revision import plan_revision
        ProductInputsTests.project_index(self)
        before = freeze_inputs(self.prd)
        text = self.prd.read_text()
        start = text.index('```project-checks')
        end = text.index('```', start + 3) + 3
        self.prd.write_text(text[:start] + text[end:])
        report = plan_revision(before, freeze_inputs(self.prd))
        self.assertIn('scope_ready', report, 'removal is not checked')
        self.assertFalse(report['scope_ready'])
        self.assertIn('PROJECT-KEEP-ID', str(report['scope_gaps']))
        from lifecycle_quality import reference
        source = self.root / 'decisions.md'
        source.write_text('Business withdraws the identifier check for v2.\n')
        from product_inputs import digest
        decision = {'id': 'PROJECT-KEEP-ID', 'reason': 'Scope withdrawn by business.',
                    'before': digest(before['project_checks']['PROJECT-KEEP-ID']), 'after': None,
                    'source': reference(self.root, source.name, 'Business withdraws the identifier check for v2.')}
        self.prd.write_text(self.prd.read_text() + '\n```project-checks\n'
                            + json.dumps({'items': [], 'changes': [decision]}) + '\n```\n')
        approved = plan_revision(before, freeze_inputs(self.prd))
        self.assertTrue(approved['scope_ready'])
        self.assertEqual(approved['changes']['project_checks']['removed'], ['PROJECT-KEEP-ID'])

    def test_old_revision_report_without_project_scope_fields_remains_verifiable(self):
        from product_revision import validate_revision
        from product_inputs import digest
        report = self.plan(record=False)
        report.pop('scope_ready', None)
        report.pop('scope_gaps', None)
        report['fingerprint'] = digest({key: value for key, value in report.items() if key != 'fingerprint'})
        self.assertEqual(validate_revision(report), report)

    def test_rule_difference_propagates_to_dependents_and_keeps_independent_branch(self):
        original=self.record_path.read_bytes()
        report=self.plan()
        self.assertEqual(report['changes']['requirements']['modified'],['FR-001'])
        self.assertEqual(report['changes']['requirements']['unchanged'],['FR-002'])
        self.assertEqual(report['affected_acceptance'],['AC-001'])
        self.assertEqual(report['affected_artifacts'],['requirement','test'])
        self.assertEqual(self.record_path.read_bytes(),original)
        candidate=report['record_update']['candidate']
        self.assertEqual(candidate['artifacts'][0],json.loads(original)['artifacts'][0])
        self.assertEqual(candidate['artifacts'][-1],json.loads(original)['artifacts'][-1])
        self.assertEqual(check_record(candidate)['branches']['independent'],'recorded')
        self.assertEqual(check_record(candidate)['branches']['feature'],'needs_review')

    def test_contextual_relations_do_not_expand_product_revision_dependency_impact(self):
        data=json.loads(self.record_path.read_text())
        data['artifacts'][-1]['relations']={kind:[{'id':'requirement','version':1}]
                                          for kind in ('extends','supersedes','resolves','conflicts_with','relates_to')}
        self.record_path.write_text(json.dumps(data))
        report=self.plan()
        self.assertEqual(report['affected_artifacts'],['requirement','test'])
        self.assertEqual(report['record_update']['candidate']['artifacts'][-1],data['artifacts'][-1])

    def test_apply_preserves_history_and_evidence_and_replay_is_read_only(self):
        from product_revision import apply_impact
        before=self.record_path.read_bytes();report=self.plan()
        self.assertEqual(apply_impact(report)['status'],'applied')
        current=self.record_path.read_bytes()
        self.assertEqual(apply_impact(report)['status'],'resumed')
        self.assertEqual(self.record_path.read_bytes(),current)
        self.assertEqual(self.record_path.with_name('lifecycle.json.rev-1.json').read_bytes(),before)
        old=json.loads(before);new=json.loads(current)
        for prior,node in zip(old['artifacts'],new['artifacts']):
            self.assertEqual(node['evidence'],prior['evidence'])
            if node['id'] in report['affected_artifacts']:
                self.assertEqual(node['version'],prior['version']+1)
                self.assertEqual(node['status'],'pending_confirmation')

    def test_replay_after_later_record_progress_does_not_rewind(self):
        from product_revision import apply_impact
        report=self.plan();apply_impact(report)
        current=json.loads(self.record_path.read_text())
        later=copy.deepcopy(current);later.update(revision=3,owner='new-owner')
        update_record(self.record_path,later,2)
        before=self.record_path.read_bytes()
        self.assertEqual(apply_impact(report)['status'],'resumed')
        self.assertEqual(self.record_path.read_bytes(),before)

    def test_old_history_cannot_resume_a_foreign_record_replacing_the_same_path(self):
        from product_revision import apply_impact
        report=self.plan();apply_impact(report)
        candidate=json.loads(self.record_path.read_text());later=copy.deepcopy(candidate);later.update(revision=3,owner='later-owner')
        update_record(self.record_path,later,2)
        for identity in ('project_ref','subject_ref'):
            with self.subTest(identity=identity):
                foreign=copy.deepcopy(later);foreign[identity]='unrelated-identity'
                self.record_path.write_text(json.dumps(foreign));before=self.record_path.read_bytes()
                with self.assertRaisesRegex(ValueError,'identity|changed'):
                    apply_impact(report)
                self.assertEqual(self.record_path.read_bytes(),before)

    def test_saved_report_requires_an_absolute_canonical_record_path(self):
        from product_revision import validate_revision
        from product_inputs import digest
        report=self.plan()
        for path in ('lifecycle.json',str(self.record_path.parent/'subdir/../lifecycle.json')):
            with self.subTest(path=path):
                bad=copy.deepcopy(report);bad['record_path']=path;bad['record_update']['path']=path
                bad['fingerprint']=digest({k:v for k,v in bad.items() if k!='fingerprint'})
                with self.assertRaises(ValueError):validate_revision(bad)

    def test_record_replaced_by_same_bytes_symlink_cannot_redirect_the_writer(self):
        from product_revision import apply_impact
        report=self.plan();target=self.root/'moved-record.json';self.record_path.rename(target)
        self.record_path.symlink_to(target);before=target.read_bytes()
        with self.assertRaises(ValueError):apply_impact(report)
        self.assertEqual(target.read_bytes(),before)

    def test_cli_non_object_snapshot_is_a_structured_error_without_traceback(self):
        before=self.root/'before.json';after=self.root/'after.json';after.write_text(json.dumps(self.before))
        for value in (None,[],42):
            with self.subTest(value=value):
                before.write_text(json.dumps(value))
                result=subprocess.run([sys.executable,str(Path(__file__).with_name('product_revision.py')),
                    '--before',str(before),'--after',str(after)],capture_output=True,text=True)
                self.assertNotEqual(result.returncode,0)
                self.assertTrue(result.stdout,result.stderr)
                self.assertFalse(json.loads(result.stdout)['valid'])
                self.assertNotIn('Traceback',result.stderr)

    def test_added_removed_and_modified_acceptance_are_explicit(self):
        self.prd.write_text(self.prd.read_text().replace('AC-002 编辑成功','AC-003 编辑成功')+'\n#### AC-004 非法输入\n非法名称被拒绝。\n')
        report=self.plan(freeze_inputs(self.prd),record=False)
        self.assertEqual(report['changes']['acceptance']['added'],['AC-003','AC-004'])
        self.assertEqual(report['changes']['acceptance']['removed'],['AC-002'])
        self.assertEqual(report['affected_requirements'],['FR-002'])
        self.assertEqual(report['impact_scope'],'requirements_only')
        self.assertIsNone(report['record_update'])

    def test_added_and_removed_requirements_are_kept_in_impact(self):
        self.prd.write_text(self.prd.read_text().replace('FR-002','FR-003').replace('AC-002','AC-003'))
        report=self.plan(freeze_inputs(self.prd),record=False)
        self.assertEqual(report['changes']['requirements']['added'],['FR-003'])
        self.assertEqual(report['changes']['requirements']['removed'],['FR-002'])
        self.assertEqual(report['affected_acceptance'],['AC-002','AC-003'])

    def test_version_and_confirmation_only_change_does_not_invalidate_business_rules(self):
        self.prd.write_text(self.prd.read_text().replace('产品版本：v1','产品版本：v2').replace('产品版本 v1','产品版本 v2'))
        report=self.plan(freeze_inputs(self.prd))
        self.assertEqual(report['affected_requirements'],[])
        self.assertEqual(report['affected_artifacts'],[])
        self.assertIsNone(report['record_update'])

    def test_business_status_and_confirmation_examples_are_never_stripped_as_metadata(self):
        original=self.prd.read_text()
        examples=('接口状态示例：\n```\n状态：active\n```\n',
                  '业务输出要求：\n```md\n#### 输出片段\n状态：active\n```\n',
                  '业务记录示例：\n```\n确认记录：active\n```\n')
        for example in examples:
            with self.subTest(example=example):
                content=original.replace('#### AC-001',example+'#### AC-001')
                self.prd.write_text(content);self.before=freeze_inputs(self.prd)
                self.prd.write_text(content.replace('active','disabled').replace('产品版本：v1','产品版本：v2').replace('产品版本 v1','产品版本 v2'))
                report=self.plan(freeze_inputs(self.prd))
                self.assertEqual(report['affected_requirements'],['FR-001'])
                self.assertEqual(report['affected_artifacts'],['requirement','test'])

    def test_attachment_change_is_assigned_to_its_requirement(self):
        extra=self.root/'fact.txt';extra.write_text('old')
        self.prd.write_text(self.prd.read_text().replace('用户已明确仅展示当前状态。','[资料](fact.txt)'))
        self.before=freeze_inputs(self.prd);extra.write_text('new')
        report=self.plan(freeze_inputs(self.prd))
        self.assertEqual(report['affected_requirements'],['FR-001'])
        self.assertIn(str(extra),report['changes']['files']['modified'])

    def test_incomplete_foreign_and_invalid_dependency_mappings_fail_closed(self):
        from product_revision import plan_revision
        after=self.changed()
        for bindings in ({'FR-001':['requirement']},{**self.bindings,'FR-003':['other']},
                         {**self.bindings,'FR-001':['missing']},{**self.bindings,'FR-001':[]},
                         {**self.bindings,'FR-001':['requirement','requirement']}):
            with self.subTest(bindings=bindings),self.assertRaises(ValueError):
                plan_revision(self.before,after,record_path=self.record_path,bindings=bindings)
        record=json.loads(self.record_path.read_text());record['artifacts'][0]['depends_on']=[{'id':'test','version':1}]
        self.record_path.write_text(json.dumps(record))
        with self.assertRaises(ValueError):
            self.plan(after)

    def test_stale_record_changed_inputs_and_forged_report_never_write(self):
        from product_revision import apply_impact,validate_revision
        report=self.plan();original=self.record_path.read_bytes()
        forged=copy.deepcopy(report);forged['affected_artifacts']=[]
        with self.assertRaises(ValueError):validate_revision(forged)
        self.prd.write_text(self.prd.read_text()+'\nNew input\n')
        with self.assertRaises(ValueError):apply_impact(report)
        self.assertEqual(self.record_path.read_bytes(),original)
        self.prd.write_text(report['after']['documents'][str(self.prd)])
        record=json.loads(original);record['revision']=2;self.record_path.write_text(json.dumps(record))
        before=self.record_path.read_bytes()
        with self.assertRaises(ValueError):apply_impact(report)
        self.assertEqual(self.record_path.read_bytes(),before)

    def test_failure_after_history_write_can_resume_same_plan(self):
        from product_revision import apply_impact
        report=self.plan();before=self.record_path.read_bytes()
        with patch('lifecycle_record.os.replace',side_effect=OSError('simulated interruption')):
            with self.assertRaises(OSError):apply_impact(report)
        self.assertEqual(self.record_path.read_bytes(),before)
        self.assertTrue(self.record_path.with_name('lifecycle.json.rev-1.json').exists())
        self.assertEqual(apply_impact(report)['status'],'applied')

    @unittest.skipUnless(os.name=='posix','process-exit lock recovery is POSIX-local')
    def test_real_process_exit_after_history_can_replay_without_manual_lock_deletion(self):
        from product_revision import apply_impact
        report=self.plan();before=self.record_path.read_bytes();saved=self.root/'report.json';saved.write_text(json.dumps(report))
        child='''import json,os,sys
sys.path.insert(0,sys.argv[1])
import lifecycle_record
from product_revision import apply_impact
lifecycle_record.os.replace=lambda *args:os._exit(19)
apply_impact(json.load(open(sys.argv[2])))
'''
        result=subprocess.run([sys.executable,'-c',child,str(Path(__file__).parent),str(saved)],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,19,result.stderr)
        self.assertEqual(self.record_path.read_bytes(),before)
        self.assertTrue(self.record_path.with_name('lifecycle.json.rev-1.json').exists())
        self.assertEqual(apply_impact(report)['status'],'applied')
        self.assertEqual(apply_impact(report)['status'],'resumed')
        self.assertEqual(self.record_path.with_name('lifecycle.json.rev-1.json').read_bytes(),before)

    def test_live_writer_is_not_reclaimed_and_an_independent_record_can_continue(self):
        from product_revision import apply_impact,plan_revision
        report=self.plan();other=self.root/'other.json';other.write_text(json.dumps(report['record_before']))
        independent=plan_revision(report['before'],report['after'],record_path=other,bindings=self.bindings)
        entered=threading.Event();release=threading.Event();errors=[];replace=os.replace
        def held(source,target):
            if Path(target)==self.record_path:
                entered.set()
                if not release.wait(5):raise RuntimeError('test writer timeout')
            return replace(source,target)
        def first():
            try:apply_impact(report)
            except Exception as error:errors.append(error)
        with patch('lifecycle_record.os.replace',side_effect=held):
            thread=threading.Thread(target=first);thread.start()
            try:
                self.assertTrue(entered.wait(5))
                guard=self.record_path.with_name('lifecycle.json.lock');held_guard=guard.read_bytes()
                with self.assertRaises(FileExistsError):apply_impact(report)
                self.assertEqual(guard.read_bytes(),held_guard)
                self.assertEqual(apply_impact(independent)['status'],'applied')
            finally:release.set();thread.join(timeout=10)
        self.assertFalse(thread.is_alive());self.assertEqual(errors,[])
        self.assertEqual(apply_impact(report)['status'],'resumed')

    def test_unrecognized_legacy_lock_is_never_deleted_or_adopted(self):
        from product_revision import apply_impact
        report=self.plan();guard=self.record_path.with_name('lifecycle.json.lock');guard.write_bytes(b'')
        before=self.record_path.read_bytes()
        with self.assertRaises(FileExistsError):apply_impact(report)
        self.assertEqual(guard.read_bytes(),b'');self.assertEqual(self.record_path.read_bytes(),before)

    def test_cli_plan_and_explicit_apply_bind_the_same_report(self):
        after=self.changed();before_file=self.root/'before.json';after_file=self.root/'after.json';bindings=self.root/'bindings.json'
        for path,value in ((before_file,self.before),(after_file,after),(bindings,self.bindings)):
            path.write_text(json.dumps(value))
        script=Path(__file__).with_name('product_revision.py')
        result=subprocess.run([sys.executable,str(script),'--before',str(before_file),'--after',str(after_file),
            '--record',str(self.record_path),'--bindings',str(bindings)],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr+result.stdout)
        report=json.loads(result.stdout);report_file=self.root/'impact.json';report_file.write_text(json.dumps(report))
        command=[sys.executable,str(script),'--report',str(report_file),'--apply']
        self.assertNotEqual(subprocess.run(command,capture_output=True).returncode,0)
        result=subprocess.run([*command,'--expected-impact',report['fingerprint']],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr+result.stdout)
        self.assertEqual(json.loads(result.stdout)['status'],'applied')

    def test_prepared_report_rejects_json_type_changes_even_with_the_old_fingerprint(self):
        from product_revision import validate_revision
        report=self.plan()
        for kind in ('boolean','version'):
            with self.subTest(kind=kind):
                changed=copy.deepcopy(report)
                if kind=='boolean':changed['business_authorization']=0
                else:changed['record_update']['candidate']['artifacts'][1]['version']=2.0
                with self.assertRaises(ValueError):validate_revision(changed)

    def test_same_revision_json_type_drift_cannot_be_overwritten_by_prepared_impact(self):
        from product_revision import apply_impact
        data=json.loads(self.record_path.read_text());data['artifacts'][1]['annotation']=1
        self.record_path.write_text(json.dumps(data));report=self.plan()
        data['artifacts'][1]['annotation']=True;self.record_path.write_text(json.dumps(data));before=self.record_path.read_bytes()
        with self.assertRaises(ValueError):apply_impact(report)
        self.assertEqual(self.record_path.read_bytes(),before)
        self.assertFalse(self.record_path.with_name('lifecycle.json.rev-1.json').exists())

    def test_revision_replay_requires_exact_json_types_in_current_and_historical_records(self):
        from product_revision import apply_impact
        data=json.loads(self.record_path.read_text());data['artifacts'][1]['annotation']=1
        self.record_path.write_text(json.dumps(data));report=self.plan()
        for historical in (False,True):
            with self.subTest(historical=historical):
                self.record_path.write_text(json.dumps(data))
                for path in self.record_path.parent.glob('lifecycle.json.rev-*.json'):path.unlink()
                self.assertEqual(apply_impact(report)['status'],'applied')
                target=self.record_path
                if historical:
                    current=json.loads(self.record_path.read_text());current.update(revision=3,owner='later-owner')
                    update_record(self.record_path,current,2)
                    target=self.record_path.with_name('lifecycle.json.rev-2.json')
                changed=json.loads(target.read_text());changed['artifacts'][1]['annotation']=True
                target.write_text(json.dumps(changed));before=self.record_path.read_bytes()
                with self.assertRaises(ValueError):apply_impact(report)
                self.assertEqual(self.record_path.read_bytes(),before)

    def test_reordered_prepared_and_current_objects_still_replay_without_rewriting(self):
        from product_revision import apply_impact,validate_revision
        report=json.loads(json.dumps(self.plan(),sort_keys=True))
        validate_revision(report)
        self.assertEqual(apply_impact(report)['status'],'applied')
        current=json.loads(self.record_path.read_text());self.record_path.write_text(json.dumps(current,sort_keys=True))
        before=self.record_path.read_bytes()
        self.assertEqual(apply_impact(report)['status'],'resumed')
        self.assertEqual(self.record_path.read_bytes(),before)
