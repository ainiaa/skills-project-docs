"""Split delivery must preserve the existing structural and path checks."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'scripts/validate_product_doc.py'
MAIN = '''# 报名餐食
> 产品版本：draft-1
> 状态：草稿

## 业务规则
每人一份，保存结果须与确认一致。

[验收追踪](trace.md)
'''
TRACE = '''## 验收与追踪
> 追踪版本：draft-1

[业务主文](prd.md)

### FR-01 餐食份数
状态：草稿
依据：SRC-01
原型：否
见业务规则。
#### AC-01 两人报名
2人各1份，保存2份。
### SRC-01 输入
本例为模拟口述。
'''

class SplitProductTests(unittest.TestCase):
    def run_check(self, directory, extra=()):
        args=[sys.executable,str(CLI),'--file',str(directory/'prd.md'),*extra]
        result=subprocess.run(args,text=True,capture_output=True)
        # Missing CLI support is a red light, not a malformed fixture success.
        self.assertTrue(result.stdout, result.stderr)
        return result.returncode,json.loads(result.stdout)

    def fixture(self, directory):
        (directory/'prd.md').write_text(MAIN)
        (directory/'trace.md').write_text(TRACE)

    def test_linked_split_and_legacy_single_document(self):
        with tempfile.TemporaryDirectory() as folder:
            d=Path(folder);self.fixture(d)
            code,report=self.run_check(d,('--tracking',str(d/'trace.md')))
            self.assertEqual(code,0,report)
            (d/'prd.md').write_text(MAIN+'\n'+TRACE)
            self.assertEqual(self.run_check(d)[0],0)

    def test_main_alone_does_not_skip_requirement_checks(self):
        with tempfile.TemporaryDirectory() as folder:
            d=Path(folder);self.fixture(d)
            code,report=self.run_check(d)
            self.assertNotEqual(code,0)
            self.assertTrue(any('FR' in p for p in report['problems']))

    def test_stale_duplicate_missing_and_unlinked_tracking_rejected(self):
        mutations=[('stale',MAIN,TRACE.replace('追踪版本：draft-1','追踪版本：draft-0')),
                   ('duplicate',MAIN,TRACE+'\n### FR-01 重复\n状态：草稿\n'),
                   ('unlinked',MAIN.replace('[验收追踪](trace.md)','追踪另存'),TRACE),
                   ('wrong_level',MAIN,TRACE.replace('#### AC-01','### AC-01'))]
        for name,main,trace in mutations:
            with self.subTest(name=name),tempfile.TemporaryDirectory() as folder:
                d=Path(folder);self.fixture(d);(d/'prd.md').write_text(main);(d/'trace.md').write_text(trace)
                self.assertNotEqual(self.run_check(d,('--tracking',str(d/'trace.md')))[0],0)
        with tempfile.TemporaryDirectory() as folder:
            d=Path(folder);self.fixture(d);(d/'trace.md').unlink()
            self.assertNotEqual(self.run_check(d,('--tracking',str(d/'trace.md')))[0],0)

    def test_main_resources_and_tracking_resources_are_both_checked(self):
        for target in ['prd.md','trace.md']:
            with self.subTest(target=target),tempfile.TemporaryDirectory() as folder:
                d=Path(folder);self.fixture(d);p=d/target;p.write_text(p.read_text()+'\n![缺图](missing.png)\n')
                code,report=self.run_check(d,('--tracking',str(d/'trace.md')))
                self.assertNotEqual(code,0)
                self.assertTrue(any('missing.png' in p for p in report['problems']),report)

    def test_source_allowlist_does_not_allow_external_tracking_or_symlink(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);d=root/'delivery';d.mkdir();sources=root/'sources';sources.mkdir();self.fixture(d)
            (sources/'fact.md').write_text('事实')
            p=d/'trace.md';p.write_text(p.read_text()+'\n[来源](../sources/fact.md)\n')
            flags=('--tracking',str(p))
            self.assertNotEqual(self.run_check(d,flags)[0],0)
            self.assertEqual(self.run_check(d,flags+('--source-root',str(sources)))[0],0)
            outside=sources/'trace.md';outside.write_text(TRACE);p.unlink();p.symlink_to(outside)
            self.assertNotEqual(self.run_check(d,flags+('--source-root',str(sources)))[0],0)

    def test_tracking_cannot_supply_missing_main_identity(self):
        mutations = [
            (MAIN.replace('> 产品版本：draft-1\n', ''),
             TRACE.replace('> 追踪版本：draft-1', '> 产品版本：draft-1')),
            (MAIN.replace('> 状态：草稿\n', ''), TRACE + '\n> 状态：草稿\n'),
            (MAIN.replace('# 报名餐食\n', ''), TRACE + '\n# 外部标题\n'),
        ]
        for main, trace in mutations:
            with self.subTest(main=main), tempfile.TemporaryDirectory() as folder:
                d=Path(folder);self.fixture(d)
                (d/'prd.md').write_text(main);(d/'trace.md').write_text(trace)
                self.assertNotEqual(self.run_check(d,('--tracking',str(d/'trace.md')))[0],0)

    def test_reference_definitions_are_checked_in_each_file(self):
        for destination in ['missing.md','../source/fact.md']:
            with self.subTest(destination=destination), tempfile.TemporaryDirectory() as folder:
                root=Path(folder);d=root/'delivery';d.mkdir();self.fixture(d)
                (d/'good.md').write_text('存在的证据')
                (root/'source').mkdir();(root/'source/fact.md').write_text('范围外证据')
                (d/'prd.md').write_text(MAIN+'\n[主文证据][same]\n\n[same]: good.md\n')
                (d/'trace.md').write_text(TRACE+'\n[追踪证据][same]\n\n[same]: '+destination+'\n')
                code,report=self.run_check(d,('--tracking',str(d/'trace.md')))
                self.assertNotEqual(code,0,report)
                self.assertTrue(any(destination in p for p in report['problems']),report)

    def test_unclosed_main_markup_cannot_hide_tracking_duplicates(self):
        for opening in ['```text\n','<!--\n']:
            with self.subTest(opening=opening), tempfile.TemporaryDirectory() as folder:
                d=Path(folder);self.fixture(d)
                (d/'prd.md').write_text(MAIN+'\n'+TRACE+'\n'+opening)
                code,report=self.run_check(d,('--tracking',str(d/'trace.md')))
                self.assertNotEqual(code,0,report)
                self.assertTrue(any('重复标识' in p for p in report['problems']),report)

    def test_split_keeps_prototype_resource_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);d=root/'delivery';d.mkdir();self.fixture(d)
            outside=root/'source';outside.mkdir();(outside/'image.png').write_bytes(b'not a real image')
            prototype=d/'prototype.html';prototype.write_text('<meta name="product-version" content="draft-1"><img src="../source/image.png">')
            code,report=self.run_check(d,('--tracking',str(d/'trace.md'),'--prototype',str(prototype),'--source-root',str(outside)))
            self.assertNotEqual(code,0)
            self.assertTrue(any('超出' in p for p in report['problems']),report)

class SplitApprovalTests(unittest.TestCase):
    run_check = SplitProductTests.run_check
    def approved_pair(self, directory, version='draft-1'):
        directory.mkdir(parents=True, exist_ok=True)
        main=MAIN.replace('draft-1',version)
        trace=TRACE.replace('> 追踪版本：draft-1','> 追踪版本：'+version).replace(
            '状态：草稿','状态：已确认\n确认记录：业务负责人确认 draft-1。')
        # Backlinks and in-pair rule references are covered by the two explicit files.
        trace=trace.replace('见业务规则。','见[业务规则](prd.md#业务规则)。')
        (directory/'prd.md').write_text(main);(directory/'trace.md').write_text(trace)
        return directory/'prd.md',directory/'trace.md'

    def flags(self, current, *pairs):
        args=['--tracking',str(current/'trace.md')]
        for pair in pairs:args+=['--baseline',*[str(p) for p in pair]]
        return tuple(args)

    def test_split_version_only_and_multistep_inherit_original_confirmation(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);old=self.approved_pair(root/'old');second=self.approved_pair(root/'second','draft-2');self.approved_pair(root/'current','draft-3')
            self.assertEqual(self.run_check(root/'old',('--tracking',str(old[1])))[0],0)
            code,report=self.run_check(root/'second',self.flags(root/'second',old));self.assertEqual(code,0,report)
            code,report=self.run_check(root/'current',self.flags(root/'current',old,second));self.assertEqual(code,0,report)
            self.assertNotEqual(self.run_check(root/'current',('--tracking',str(root/'current/trace.md')))[0],0)

    def test_split_changes_to_rule_ac_source_context_or_markup_require_reconfirmation(self):
        mutations=[('prd.md','每人一份','每人两份'),('trace.md','2人各1份，保存2份','2人各2份，保存4份'),
                   ('trace.md','本例为模拟口述','业务规则已经另行更改'),('prd.md','每人一份','**每人一份**'),
                   ('prd.md','## 业务规则','## 业务规则\n默认数量规则已改变。')]
        for name,before,after in mutations:
            with self.subTest(change=(before,after)),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);old=self.approved_pair(root/'old');self.approved_pair(root/'current','draft-2')
                p=root/'current'/name;p.write_text(p.read_text().replace(before,after))
                code,report=self.run_check(root/'current',self.flags(root/'current',old));self.assertNotEqual(code,0,report)
                self.assertTrue(any('已变更' in p for p in report['problems']),report)
                if name=='prd.md':
                    p=root/'current/trace.md';p.write_text(p.read_text().replace('业务负责人确认 draft-1。','业务负责人重新确认 draft-2。'))
                    code,report=self.run_check(root/'current',self.flags(root/'current',old));self.assertEqual(code,0,report)

    def test_split_unrelated_unconfirmed_requirement_change_keeps_other_approval(self):
        extra='\n### FR-02 备注\n状态：待确认\n依据：SRC-01\n原型：否\n备注不影响份数。\n#### AC-02 备注为空\n允许为空。\n'
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);old=self.approved_pair(root/'old');self.approved_pair(root/'current','draft-2')
            for d in ['old','current']:
                p=root/d/'trace.md';p.write_text(p.read_text()+extra.replace('允许为空。','允许为空或短备注。') if d=='current' else p.read_text()+extra)
            code,report=self.run_check(root/'current',self.flags(root/'current',old));self.assertEqual(code,0,report)

    def test_unconfirmed_section_link_does_not_expand_other_split_confirmation(self):
        extra = '\n### FR-02 备注\n状态：待确认\n依据：SRC-01\n原型：否\n备注可选。\n#### AC-02 备注为空\n允许为空。\n'
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);old=self.approved_pair(root/'old');self.approved_pair(root/'current','draft-2')
            for name in ('old', 'current'):
                p=root/name/'trace.md';p.write_text(p.read_text()+extra)
            current=root/'current';(current/'input.txt').write_text('note only')
            p=current/'trace.md';p.write_text(p.read_text().replace('备注可选。','备注可选。[输入](input.txt)'))
            code,report=self.run_check(current,self.flags(current,old));self.assertEqual(code,0,report)
            p=current/'prd.md';p.write_text(p.read_text()+'\n[共享输入](input.txt)\n')
            self.assertNotEqual(self.run_check(current,self.flags(current,old))[0],0)

    def test_split_old_external_or_other_file_references_are_not_auto_frozen(self):
        for target in ['https://example.invalid/rule','extra.md','image.png']:
            with self.subTest(target=target),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);old=self.approved_pair(root/'old');self.approved_pair(root/'current','draft-2')
                for d in ['old','current']:
                    (root/d/'extra.md').write_text('未冻结的其他规则');(root/d/'image.png').write_bytes(b'image')
                    p=root/d/'prd.md';p.write_text(p.read_text()+'\n[其他依据]('+target+')\n')
                code,report=self.run_check(root/'current',self.flags(root/'current',old));self.assertNotEqual(code,0,report)
                self.assertTrue(any('未冻结' in p for p in report['problems']),report)

    def test_split_invalid_baseline_pair_and_ambiguous_groups_are_rejected(self):
        for mode in ['missing','stale','unlinked','symlink','too_many']:
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);old=self.approved_pair(root/'old');self.approved_pair(root/'current','draft-2')
                if mode=='missing':old[1].unlink()
                if mode=='stale':old[1].write_text(old[1].read_text().replace('追踪版本：draft-1','追踪版本：draft-0'))
                if mode=='unlinked':old[0].write_text(old[0].read_text().replace('[验收追踪](trace.md)','另存追踪'))
                if mode=='symlink':
                    external=root/'outside.md';external.write_text(old[1].read_text());old[1].unlink();old[1].symlink_to(external)
                pair=(*old,old[0]) if mode=='too_many' else old
                code,report=self.run_check(root/'current',self.flags(root/'current',pair));self.assertNotEqual(code,0,report)

    def test_baseline_resources_use_local_and_explicit_source_boundaries(self):
        for split in (False, True):
            for target, allowed, expected in (
                ('source.md', False, 0), ('missing.md', False, 1),
                ('../outside.md', False, 1), ('../outside.md', True, 0),
                ('https://example.invalid/reference', False, 0),
            ):
                with self.subTest(split=split, target=target, allowed=allowed), tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    old, current = root / 'old', root / 'current'
                    old.mkdir(); current.mkdir()
                    SplitProductTests.fixture(self, old)
                    SplitProductTests.fixture(self, current)
                    (old / 'source.md').write_text('冻结的模拟来源')
                    (root / 'outside.md').write_text('需显式允许的来源')
                    if split:
                        target_file = old / 'trace.md'
                        pair = (old / 'prd.md', target_file)
                    else:
                        target_file = old / 'prd.md'
                        target_file.write_text(MAIN + '\n' + TRACE)
                        pair = (target_file,)
                    target_file.write_text(target_file.read_text() + '\n[历史资料](' + target + ')\n')
                    extra = self.flags(current, pair)
                    if allowed: extra += ('--source-root', str(root))
                    code, report = self.run_check(current, extra)
                    self.assertEqual(code, expected, report)
                    if expected:
                        self.assertTrue(any('历史基线无效' in problem and '资源' in problem
                                            for problem in report['problems']), report)

    def test_old_baseline_without_trace_is_still_rejected_and_legacy_cli_remains(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);old=self.approved_pair(root/'old');self.approved_pair(root/'current','draft-2')
            self.assertNotEqual(self.run_check(root/'current',self.flags(root/'current',(old[0],)))[0],0)
            for name,version in [('old','draft-1'),('current','draft-2')]:
                p=root/name/'prd.md';p.write_text(MAIN.replace('draft-1',version).replace('[验收追踪](trace.md)','')+'\n'+TRACE.replace('[业务主文](prd.md)','').replace('追踪版本：draft-1','追踪版本：'+version))
            code,report=self.run_check(root/'current',('--baseline',str(old[0])));self.assertEqual(code,0,report)

class RoleProductTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.tracking = self.write("prd-traceability.md", """# 报名人数需求追踪
> 需求编码：SIM-REG-001
> 产品版本：draft-1
> 状态：草稿
> 交付角色：business engineering qa

### FR-01 按场次报告
状态：草稿
依据：SRC-01
原型：否

#### AC-01 报告人数
适用角色：business engineering qa
验收条件：用原样本运行 S1
预期结果：S1 返回 3 名确认人员
既有实现结果：S1 返回 6 行
实现依据：SRC-01
人工确认负责人：业务负责人和现有消费者

#### AC-02 空场次
适用角色：qa
验收条件：用有效快照查询不存在的场次
预期结果：返回 0 和空明细
既有实现结果：待核实

#### AC-03 记录保留
适用角色：engineering qa
验收条件：运行时对比原快照
预期结果：原快照字节不变
既有实现结果：原快照字节不变
实现依据：SRC-01

### SRC-01 现状证据
[冻结输出](observed.txt)
""")
        self.write("observed.txt", "既有构建对 S1 输出 count=6，输入未改写。")
        self.roles = {
            "business": self.role("business", (("01", "S1 返回 3 名确认人员"),)),
            "engineering": self.role("engineering", (("01", "S1 返回 3 名确认人员"), ("03", "原快照字节不变"))),
            "qa": self.role("qa", (("01", "S1 返回 3 名确认人员"), ("02", "返回 0 和空明细"),
                                   ("03", "原快照字节不变"))),
        }

    def write(self, name, content):
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return path

    def role(self, role, outcomes):
        body = f"""# 报名人数 · {role}
> 需求编码：SIM-REG-001
> 产品版本：draft-1
> 状态：草稿
> 角色：{role}

独立岗位正文。

[同一需求追踪](prd-traceability.md)

## 预期结果
"""
        conditions = {"01": "用原样本运行 S1", "02": "用有效快照查询不存在的场次", "03": "运行时对比原快照"}
        for number, outcome in outcomes:
            body += f"\n### AC-{number} 用例\n所属需求：FR-01\n验收条件：{conditions[number]}\n预期结果：{outcome}\n"
        return self.write(f"prd-{role}.md", body)

    def change(self, path, before, after):
        current = path.read_text(encoding="utf-8")
        self.assertIn(before, current)
        path.write_text(current.replace(before, after, 1), encoding="utf-8")

    def run_check(self, *paths, extra=()):
        args = [sys.executable, str(CLI), "--tracking", str(self.tracking)]
        for path in paths or self.roles.values():
            args.extend(("--role-prd", str(path)))
        process = subprocess.run([*args, *extra], capture_output=True, text=True)
        self.assertTrue(process.stdout, process.stderr)
        return process.returncode, json.loads(process.stdout)

    def assert_problem(self, part, *paths):
        code, report = self.run_check(*paths)
        self.assertEqual(code, 1, report)
        self.assertFalse(report["valid"])
        self.assertIn(part, "\n".join(report["problems"]))

    def test_shared_identity_and_distinct_implementation_findings(self):
        code, report = self.run_check()
        self.assertEqual(code, 0, report)
        self.assertTrue(report["valid"])
        self.assertEqual(report["requirementCode"], "SIM-REG-001")
        self.assertEqual(report["productVersion"], "draft-1")
        self.assertEqual(set(report["roleDocuments"]), set(self.roles))
        self.assertEqual(report["acceptance"]["AC-02"], {"requirement": "FR-01", "roles": ["qa"]})
        self.assertTrue(report["requiresHumanConfirmation"])
        self.assertEqual(report["semanticCheck"], "not_proven")
        self.assertEqual(report["implementationUnverified"], ["AC-02"])
        self.assertEqual(report["implementationDifferences"], [{
            "acceptance": "AC-01", "requirement": "FR-01", "condition": "用原样本运行 S1",
            "expected": "S1 返回 3 名确认人员",
            "observed": "S1 返回 6 行", "sources": ["SRC-01"], "owner": "业务负责人和现有消费者",
        }])

    def test_preserves_single_requested_role_and_greenfield(self):
        self.change(self.tracking, "交付角色：business engineering qa", "交付角色：qa")
        self.change(self.tracking, "适用角色：business engineering qa", "适用角色：qa")
        self.change(self.tracking, "适用角色：engineering qa", "适用角色：qa")
        self.change(self.tracking, "既有实现结果：S1 返回 6 行\n实现依据：SRC-01\n人工确认负责人：业务负责人和现有消费者",
                    "既有实现结果：不适用")
        self.change(self.tracking, "既有实现结果：待核实", "既有实现结果：不适用")
        code, report = self.run_check(self.roles["qa"])
        self.assertEqual(code, 0, report)
        self.assertFalse(report["requiresHumanConfirmation"])
        self.assertEqual(report["implementationDifferences"], [])
        self.assertEqual(report["implementationUnverified"], [])

    def test_rejects_conflicting_outcome_and_requirement_mapping(self):
        qa = self.roles["qa"]
        self.change(qa, "S1 返回 3 名确认人员", "S1 返回 6 行")
        self.change(qa, "所属需求：FR-01", "所属需求：FR-02")
        code, report = self.run_check()
        self.assertEqual(code, 1, report)
        problems = "\n".join(report["problems"])
        self.assertIn("AC-01", problems)
        self.assertIn("预期结果冲突", problems)
        self.assertIn("所属需求", problems)

    def test_rejects_conflicting_or_missing_acceptance_conditions(self):
        path = self.roles["business"]
        self.change(path, "用原样本运行 S1", "用空表运行 S1")
        self.assert_problem("验收条件冲突")
        self.change(self.tracking, "验收条件：用原样本运行 S1", "")
        self.assert_problem("缺少唯一的验收条件")

    def test_history_with_an_explicit_unrelated_requirement_code_is_rejected(self):
        history = self.write("previous.md", self.tracking.read_text().replace("SIM-REG-001", "OTHER-001"))
        code, report = self.run_check(extra=("--baseline", str(history)))
        self.assertEqual(code, 1, report)
        self.assertIn("历史基线的需求编码", "\n".join(report["problems"]))

    def test_history_retains_old_single_file_and_split_files_with_the_same_code(self):
        earlier = self.write("prd.md", MAIN.replace("draft-1", "draft-0"))
        companion = self.write("trace.md", TRACE.replace("draft-1", "draft-0"))
        code, report = self.run_check(extra=("--baseline", str(earlier), str(companion)))
        self.assertEqual(code, 0, report)
        for path in (earlier, companion):
            text = path.read_text()
            first, rest = text.split("\n", 1)
            path.write_text(first + "\n> 需求编码：SIM-REG-001\n" + rest)
        code, report = self.run_check(extra=("--baseline", str(earlier), str(companion)))
        self.assertEqual(code, 0, report)
        self.change(companion, "SIM-REG-001", "OTHER-001")
        code, report = self.run_check(extra=("--baseline", str(earlier), str(companion)))
        self.assertEqual(code, 1, report)
        self.assertRegex("\n".join(report["problems"]), r"历史基线无效.*trace\.md.*需求编码")

    def test_review_keeps_individual_role_observations(self):
        code, report = self.run_check(extra=("--review",))
        self.assertEqual(code, 0, report)
        self.assertEqual(set(report["review"]), set(self.roles))
        self.assertTrue(all(review["semanticReview"] == "required" for review in report["review"].values()))

    def test_role_header_keeps_identity_when_body_quotes_a_historical_code(self):
        self.feature_group()
        for name, document in (('tracking', self.tracking), ('engineering', self.roles['engineering'])):
            with self.subTest(name=name):
                before = document.read_text()
                document.write_text(before + '\n## 历史材料\n旧工单摘录。\n\n> 需求编码：OLD-007\n')
                code, report = self.run_check()
                self.assertEqual(code, 0, report)
                self.assertEqual(report['requirementCode'], 'SIM-REG-001')
                document.write_text(before)

    def test_rejects_identity_version_and_status_mismatch(self):
        for field, changed in (("需求编码：SIM-REG-001", "需求编码：OTHER-001"),
                               ("产品版本：draft-1", "产品版本：draft-2"),
                               ("状态：草稿", "状态：待确认")):
            with self.subTest(field=field):
                path = self.roles["business"]
                original = path.read_text()
                self.change(path, field, changed)
                self.assert_problem(field.split("：")[0])
                path.write_text(original)

    def test_rejects_missing_duplicate_or_unrequested_roles(self):
        self.assert_problem("缺少角色", self.roles["qa"], self.roles["engineering"])
        self.assert_problem("重复", *self.roles.values(), self.roles["qa"])
        other = self.role("support", (("01", "S1 返回 3 名确认人员"),))
        self.assert_problem("未声明角色", *self.roles.values(), other)

    def test_rejects_missing_extra_duplicate_or_wrong_level_acceptance(self):
        path = self.roles["business"]
        original = path.read_text()
        for replacement, problem in (
            ("### AC-99 用例", "未知验收"),
            ("### AC-02 用例", "不适用"),
            ("#### AC-01 用例", "标题层级"),
            ("## 读者示例\n```md\n### AC-01 用例", "缺少验收"),
        ):
            with self.subTest(replacement=replacement):
                path.write_text(original.replace("### AC-01 用例", replacement))
                self.assert_problem(problem)
        path.write_text(original + "\n### AC-01 重复\n所属需求：FR-01\n预期结果：S1 返回 3 名确认人员\n")
        self.assert_problem("重复验收")

    def test_checks_artifact_paths_and_tracking_links(self):
        qa = self.roles["qa"]
        text = qa.read_text()
        self.change(qa, "(prd-traceability.md)", "这个链接缺失")
        self.assert_problem("链接追踪")
        qa.write_text(text + "\n[缺失来源](missing.md)\n")
        self.assert_problem("missing.md")
        qa.write_text(text)
        directory = self.root / "elsewhere"
        directory.mkdir()
        outside = qa.rename(directory / qa.name)
        self.assert_problem("同目录", self.roles["business"], self.roles["engineering"], outside)

    def test_existing_implementation_difference_needs_source_and_owner(self):
        for before, after, problem in (
            ("实现依据：SRC-01", "实现依据：SRC-99", "实现依据"),
            ("人工确认负责人：业务负责人和现有消费者", "", "人工确认负责人"),
            ("既有实现结果：S1 返回 6 行", "", "既有实现结果"),
            ("适用角色：business engineering qa", "适用角色：support", "适用角色"),
            ("适用角色：business engineering qa", "适用角色：business business qa", "适用角色"),
        ):
            with self.subTest(after=after):
                original = self.tracking.read_text()
                self.change(self.tracking, before, after)
                self.assert_problem(problem)
                self.tracking.write_text(original)

    def test_legacy_entry_cannot_skip_declared_role_documents(self):
        process = subprocess.run([sys.executable, str(CLI), "--file", str(self.tracking)],
                                 capture_output=True, text=True)
        report = json.loads(process.stdout)
        self.assertEqual(process.returncode, 1, report)
        self.assertIn("--role-prd", "\n".join(report["problems"]))

    def role_bundle(self, paths, requirement_code="SIM-REG-001"):
        def artifact(path):
            return {"path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

        return self.write("bundle.json", json.dumps({
            "schemaVersion": 1, "version": "draft-1", "requirementCode": requirement_code,
            "artifacts": {"prd": artifact(self.tracking), "rolePrds": [artifact(path) for path in paths]},
        }))

    def run_bundle(self, bundle, *extra):
        script = ROOT / "scripts/product_bundle.py"
        process = subprocess.run([sys.executable, str(script), "--file", str(bundle), *extra],
                                 capture_output=True, text=True)
        self.assertTrue(process.stdout, process.stderr)
        return process.returncode, json.loads(process.stdout)

    def test_role_bundle_preserves_manual_review_and_existing_prototype_requirement(self):
        bundle = self.role_bundle(self.roles.values())
        code, report = self.run_bundle(bundle)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["browserCheck"], "not_requested")
        self.assertEqual(report["productApproval"], "not_proven")
        self.assertTrue(report["rolePrdCheck"]["requiresHumanConfirmation"])
        code, report = self.run_bundle(bundle, "--require-prototype")
        self.assertEqual(code, 1, report)
        self.assertIn("artifacts.prototype", "\n".join(report["problems"]))

    def test_role_bundle_rejects_wrong_identity_missing_role_or_stale_digest(self):
        paths = list(self.roles.values())
        for selected, identity, message in (
            (paths, "OTHER-001", "需求编码"),
            (paths[:-1], "SIM-REG-001", "缺少角色"),
            ([], "SIM-REG-001", "rolePrds"),
        ):
            with self.subTest(identity=identity, paths=selected):
                code, report = self.run_bundle(self.role_bundle(selected, identity))
                self.assertEqual(code, 1, report)
                self.assertIn(message, "\n".join(report["problems"]))
        bundle = self.role_bundle(paths)
        self.change(paths[0], "独立岗位正文。", "独立岗位正文已更新。")
        code, report = self.run_bundle(bundle)
        self.assertEqual(code, 1, report)
        self.assertIn("交付物已变化", "\n".join(report["problems"]))

    def handoff_bundle(self):
        bundle = self.role_bundle(self.roles.values())
        content = self.roles["qa"].read_text()
        content = content.replace("> 角色：qa\n", "")
        design = self.write("design.md", content)
        acceptance = content
        for expected, observed in (
            ("S1 返回 3 名确认人员", "S1 返回 6 行"),
            ("返回 0 和空明细", "待核实"),
            ("原快照字节不变", "原快照字节不变"),
        ):
            line = f"预期结果：{expected}\n"
            acceptance = acceptance.replace(line, line + f"既有实现结果：{observed}\n")
        result = self.write("acceptance.md", acceptance)
        self.add_handoff(bundle, design=design, acceptance=result, evidence=[self.root / "observed.txt"])
        return bundle, design, result

    def add_handoff(self, bundle, *, design, acceptance, evidence):
        def artifact(path):
            return {"path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

        content = json.loads(bundle.read_text())
        content["artifacts"]["handoff"] = {"design": artifact(design), "acceptance": artifact(acceptance),
                                            "evidence": [artifact(path) for path in evidence]}
        bundle.write_text(json.dumps(content))

    def add_observations(self, bundle, directory=""):
        build = self.root / "observed.txt"
        build_ref = {"path": build.name, "sha256": hashlib.sha256(build.read_bytes()).hexdigest()}
        results = {"AC-01": "S1 返回 6 行", "AC-03": "原快照字节不变"}
        bindings = {"AC-01": {"condition": "用原样本运行 S1", "input": {"sample": "S1"}},
                    "AC-03": {"condition": "运行时对比原快照", "input": {"snapshot": "original"}}}
        identity = {"schemaVersion": 1, "requirementCode": "SIM-REG-001", "productVersion": "draft-1"}
        raw = self.write(directory + "original-run.json", json.dumps({**identity,
            "buildSha256": build_ref["sha256"],
            "cases": {"AC-01": {"observed": results["AC-01"], "count": 6, "binding": bindings["AC-01"]},
                      "AC-03": {"observed": results["AC-03"], "unchanged": True, "binding": bindings["AC-03"]}},
        }))
        raw_ref = {"path": directory + raw.name, "sha256": hashlib.sha256(raw.read_bytes()).hexdigest()}
        receipt = self.write(directory + "observations.json", json.dumps({
            **identity, "build": build_ref, "run": raw_ref, "observations": results,
        }))
        content = json.loads(bundle.read_text())
        handoff = content["artifacts"]["handoff"]
        for ref in (content['artifacts']['prd'], handoff['acceptance']):
            document = self.root / ref['path']
            for ac, old, assertion in (('AC-01', 'S1 返回 3 名确认人员', '{"/count":3}'),
                                       ('AC-03', '原快照字节不变', '{"/unchanged":true}')):
                encoded = json.dumps(bindings[ac]['input'], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
                digest = hashlib.sha256(encoded.encode()).hexdigest()
                self.change(document, f'预期结果：{old}\n',
                            f'预期结果：{old}\n实测断言：`{assertion}`\n实测输入指纹：{digest}\n')
            ref['sha256'] = hashlib.sha256(document.read_bytes()).hexdigest()
        handoff["evidence"].append(raw_ref)
        handoff["observations"] = {
            "path": directory + receipt.name, "sha256": hashlib.sha256(receipt.read_bytes()).hexdigest()}
        bundle.write_text(json.dumps(content))
        return receipt

    def test_handoff_links_design_and_acceptance_but_preserves_review_required(self):
        bundle, _, _ = self.handoff_bundle()
        code, report = self.run_bundle(bundle, "--require-handoff")
        self.assertEqual(code, 0, report)
        handoff = report["handoffCheck"]
        self.assertEqual(handoff["status"], "review_required")
        self.assertEqual(handoff["acceptanceCount"], 3)
        self.assertEqual(handoff["requirementCode"], "SIM-REG-001")
        self.assertTrue(report["rolePrdCheck"]["requiresHumanConfirmation"])
        self.assertEqual(report["productApproval"], "not_proven")

    def test_handoff_requires_observations_for_the_same_condition_and_input(self):
        from product_inputs import freeze_inputs

        self.feature_group()
        bundle, _, _ = self.handoff_bundle()
        summary_file = self.add_observations(bundle)
        manifest = json.loads(bundle.read_text())
        handoff = manifest["artifacts"]["handoff"]
        documents = [manifest["artifacts"]["prd"], *manifest["artifacts"]["rolePrds"],
                     handoff["design"], handoff["acceptance"]]

        def sync_documents(update):
            for ref in documents:
                path = self.root / ref["path"]
                path.write_text(update(path.read_text()))
                ref["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            bundle.write_text(json.dumps(manifest))

        sync_documents(lambda text: text.replace('状态：草稿', '状态：已确认')
                       .replace('\n状态：已确认\n依据：', '\n状态：已确认\n确认记录：负责人确认 draft-1。\n依据：')
                       .replace('预期结果：S1 返回 3 名确认人员', '预期结果：S1 返回 6 行')
                       .replace('"/count":3', '"/count":6')
                       .replace('既有实现结果：待核实', '既有实现结果：不适用'))
        self.assertEqual(self.run_bundle(bundle, '--require-handoff')[1]['handoffCheck']['status'], 'linked')
        freeze_inputs(bundle=bundle)

        previous = '验收条件：运行时对比原快照'
        revised = '验收条件：改用次日生成的新快照再对比'
        sync_documents(lambda text: text.replace(previous, revised))
        code, report = self.run_bundle(bundle, '--require-handoff')
        self.assertEqual(code, 1, report)
        self.assertIn('AC-03 的实测验收条件', '\n'.join(report['problems']))
        sync_documents(lambda text: text.replace(revised, previous))

        summary = json.loads(summary_file.read_text())
        raw_file = self.root / summary['run']['path']
        raw = json.loads(raw_file.read_text())
        receipt_ref = next(ref for ref in handoff['evidence'] if ref['path'] == raw_file.name)

        def sync_receipt(value):
            raw_file.write_text(json.dumps(value))
            summary['run']['sha256'] = hashlib.sha256(raw_file.read_bytes()).hexdigest()
            receipt_ref.update(summary['run'])
            summary_file.write_text(json.dumps(summary))
            handoff['observations']['sha256'] = hashlib.sha256(summary_file.read_bytes()).hexdigest()
            bundle.write_text(json.dumps(manifest))

        raw['cases']['AC-03']['binding']['input'] = {'snapshot': 'next-day'}
        sync_receipt(raw)
        code, report = self.run_bundle(bundle, '--require-handoff')
        self.assertEqual(code, 1, report)
        self.assertIn('AC-03 的实测输入指纹', '\n'.join(report['problems']))

        for case in raw['cases'].values():
            del case['binding']
        sync_receipt(raw)
        code, report = self.run_bundle(bundle, '--require-handoff')
        self.assertEqual(code, 0, report)
        self.assertEqual(report['handoffCheck']['status'], 'review_required')
        self.assertEqual(report['rolePrdCheck']['implementationUnverified'], ['AC-01', 'AC-03'])
        with self.assertRaisesRegex(ValueError, '待核实'):
            freeze_inputs(bundle=bundle)

    def test_role_diagram_requires_valid_image_and_consistent_bundle_ownership(self):
        self.feature_group()
        self.change(self.tracking, '配图：无', '配图：flow.svg')
        role = self.roles['engineering']
        role.write_text(role.read_text() + '\n![核心流程](flow.svg)\n')
        source = self.write('flow.mmd', 'flowchart TD\n  A[查询]-->B[展示]\n')
        image = self.write('flow.svg', '<svg xmlns="http://www.w3.org/2000/svg"><text>查询</text></svg>')
        bundle, _, _ = self.handoff_bundle()
        self.add_observations(bundle)
        manifest = json.loads(bundle.read_text())

        def ref(path):
            return {'path': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}

        item = {'version': 'draft-1', 'requirements': ['FR-02'], 'scenarios': ['AC-03'],
                'source': ref(source), 'exports': [ref(image)]}
        manifest['diagrams'] = [item]
        bundle.write_text(json.dumps(manifest))
        code, report = self.run_bundle(bundle, '--require-handoff')
        self.assertEqual(code, 1, report)
        self.assertIn('FR-01', '\n'.join(report['problems']))

        item.update(requirements=['FR-01', 'FR-02'], scenarios=['AC-01', 'AC-03'])
        bundle.write_text(json.dumps(manifest))
        self.assertEqual(self.run_bundle(bundle, '--require-handoff')[0], 0)
        image.write_text('THIS IS NOT AN SVG OR ANY IMAGE')
        item['exports'] = [ref(image)]
        bundle.write_text(json.dumps(manifest))
        for code, report in (self.run_check(), self.run_bundle(bundle, '--require-handoff')):
            self.assertEqual(code, 1, report)
            self.assertIn('图像格式', '\n'.join(report['problems']))

    def test_handoff_rejects_foreign_design_version_and_missing_ac_after_rehash(self):
        bundle, design, acceptance = self.handoff_bundle()
        original = design.read_text()
        for before, after, expected in (
            ("SIM-REG-001", "OTHER-001", "需求编码"),
            ("产品版本：draft-1", "产品版本：draft-2", "产品版本"),
            ("### AC-02 用例", "### 省略验收", "缺少验收"),
            ("用原样本运行 S1", "用空快照运行 S1", "验收条件冲突"),
        ):
            with self.subTest(change=after):
                design.write_text(original.replace(before, after, 1))
                self.add_handoff(bundle, design=design, acceptance=acceptance, evidence=[])
                code, report = self.run_bundle(bundle)
                self.assertEqual(code, 1, report)
                self.assertIn(expected, "\n".join(report["problems"]))

    def test_handoff_rejects_an_implementation_difference_hidden_in_tracking(self):
        self.change(self.tracking, "既有实现结果：S1 返回 6 行", "既有实现结果：S1 返回 3 名确认人员")
        bundle, _, _ = self.handoff_bundle()
        code, report = self.run_bundle(bundle)
        self.assertEqual(code, 1, report)
        problems = "\n".join(report["problems"])
        self.assertIn("AC-01 的既有实现结果冲突", problems)
        self.assertIn("S1 返回 6 行", problems)

    def test_handoff_rejects_missing_manifest_or_changed_evidence(self):
        code, report = self.run_bundle(self.role_bundle(self.roles.values()), "--require-handoff")
        self.assertEqual(code, 1, report)
        self.assertIn("handoff", "\n".join(report["problems"]))
        bundle, _, _ = self.handoff_bundle()
        self.write("observed.txt", "运行回执已变化")
        code, report = self.run_bundle(bundle)
        self.assertEqual(code, 1, report)
        self.assertIn("observed.txt", "\n".join(report["problems"]))

    def feature_group(self):
        self.change(self.tracking, "> 交付角色：business engineering qa",
                    "> 交付角色：business engineering qa\n> 功能追踪角色：business engineering")
        self.change(self.tracking, "原型：否\n", "原型：否\n适用角色：business engineering\n")
        self.change(self.tracking, "适用角色：business engineering\n\n",
                    "适用角色：business engineering\n规则 FR-01：运营按场次确认人数。\n配图：无\n\n")
        self.change(self.tracking, "#### AC-03 记录保留", """### FR-02 留存
状态：草稿
依据：SRC-01
原型：否
适用角色：engineering
规则 FR-02：保留原快照。
配图：无

#### AC-03 记录保留""")
        self.change(self.tracking, "适用角色：business engineering qa", "适用角色：qa")
        self.change(self.tracking, "适用角色：engineering qa", "适用角色：qa")
        self.change(self.roles["qa"], "### AC-03 用例\n所属需求：FR-01", "### AC-03 用例\n所属需求：FR-02")
        for role, requirements in (("business", "FR-01"), ("engineering", "FR-01 FR-02")):
            self.write(self.roles[role].name, f"""# {role} 自定义写作规范
> 需求编码：SIM-REG-001
> 产品版本：draft-1
> 状态：草稿
> 角色：{role}
> 功能需求：{requirements}

## 自定章节标题
运营按场次确认人数并回查异常。
规则 FR-01：运营按场次确认人数。
{('规则 FR-02：保留原快照。' if role == 'engineering' else '')}

[追踪基线](prd-traceability.md)
""")

    def test_feature_group_checks_scoped_fr_coverage_with_replaceable_chapters_and_separate_ac(self):
        self.feature_group()
        code, report = self.run_check()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["featureRequirements"], {"business": ["FR-01"], "engineering": ["FR-01", "FR-02"]})
        self.assertEqual(report["acceptance"]["AC-03"], {"requirement": "FR-02", "roles": ["qa"]})
        self.assertTrue(report["requiresHumanConfirmation"])
        self.assertEqual(report["implementationUnverified"], ["AC-02"])

    def test_qa_optional_execution_fields_must_match_baseline(self):
        self.feature_group()
        bundle, _, _ = self.handoff_bundle()
        self.add_observations(bundle)
        qa = self.roles["qa"]
        base = qa.read_text()
        trigger = "预期结果：S1 返回 3 名确认人员"
        manifest = json.loads(bundle.read_text())
        artifact = next(item for item in manifest["artifacts"]["rolePrds"] if item["path"] == qa.name)
        for additions, problem in (
                ("", ""),
                ('\n既有实现结果：S1 返回 6 行\n实测断言：`{"/count":3}`', ""),
                ("\n既有实现结果：S1 返回 3 名确认人员", "既有实现结果冲突"),
                ('\n实测断言：`{"/count":6}`', "实测断言冲突"),
                ("\n既有实现结果：S1 返回 6 行\n既有实现结果：S1 返回 6 行", "既有实现结果冲突")):
            with self.subTest(additions=additions):
                qa.write_text(base.replace(trigger, trigger + additions, 1))
                artifact["sha256"] = hashlib.sha256(qa.read_bytes()).hexdigest()
                bundle.write_text(json.dumps(manifest))
                for result, report in (self.run_check(), self.run_bundle(bundle, "--require-handoff")):
                    self.assertEqual(result, bool(problem), report)
                    if problem:
                        self.assertIn(problem, "\n".join(report["problems"]))

    def test_feature_group_rejects_undeclared_rule_lines_in_role_body(self):
        self.feature_group()
        business = self.roles["business"]
        original = business.read_text()
        archive = "\n## 口径摘录\n> 规则 FR-02：删除历史快照。\n"
        business.write_text(original + archive)
        self.assertEqual(self.run_check()[0], 0)
        for rule in ("规则 FR-02：删除历史快照。", "规则 FR-999：新增收费。"):
            with self.subTest(rule=rule):
                business.write_text(original + "\n" + rule + "\n")
                self.assert_problem(f"未分配功能需求：{rule.split('：')[0].split()[1]}")

    def test_role_deliverables_reject_explicit_acceptance_and_technical_design_sections(self):
        self.feature_group()
        bundle, _, _ = self.handoff_bundle()
        self.add_observations(bundle)
        manifest = json.loads(bundle.read_text())
        for role, heading, text in (
                ('business', '验收口径', '样本 S1 恰好显示 3 人时通过。'),
                ('engineering', '2. 验收标准', '样本 S1 恰好显示 3 人时通过。'),
                ('engineering', '接口设计', '查询接口使用 GET /api/sample，返回 count 整数。')):
            with self.subTest(role=role, heading=heading):
                path = self.roles[role]
                original = path.read_text()
                entry = next(item for item in manifest['artifacts']['rolePrds'] if item['path'] == path.name)
                path.write_text(original + f'\n## {heading}\n\n{text}\n')
                entry['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
                bundle.write_text(json.dumps(manifest))
                for code, report in (self.run_check(), self.run_bundle(bundle, '--require-handoff')):
                    self.assertEqual(code, 1, report)
                    self.assertIn(heading, '\n'.join(report['problems']))
                path.write_text(original)
                entry['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()

    def test_engineering_role_may_link_to_separate_design_without_inline_details(self):
        self.feature_group()
        bundle, design, _ = self.handoff_bundle()
        self.add_observations(bundle)
        manifest = json.loads(bundle.read_text())
        role = self.roles['engineering']
        original = role.read_text()
        entry = next(item for item in manifest['artifacts']['rolePrds'] if item['path'] == role.name)
        reference = f'[接口设计]({design.name})'
        for heading, details, status in (
                (reference, '', 0), (f'2. **{reference}**', '', 0),
                (reference, '\n查询接口使用 GET /api/sample。\n', 1),
                (reference, '\n### 响应字段\n返回 count。\n', 1)):
            with self.subTest(heading=heading, details=details):
                role.write_text(original + f'\n## {heading}\n'
                                + details + '\n## 依赖与约束\n\n沿用现有使用范围。\n')
                entry['sha256'] = hashlib.sha256(role.read_bytes()).hexdigest()
                bundle.write_text(json.dumps(manifest))
                for code, report in (self.run_check(), self.run_bundle(bundle, '--require-handoff')):
                    self.assertEqual(code, status, report)
                    if status:
                        self.assertIn('接口设计', '\n'.join(report['problems']))

    def test_project_checks_are_rejected_in_role_and_handoff_documents(self):
        from product_inputs import freeze_inputs

        self.feature_group()
        bundle, design, acceptance = self.handoff_bundle()
        self.add_observations(bundle)
        manifest = json.loads(bundle.read_text())
        role = self.roles['engineering']
        role_entry = next(item for item in manifest['artifacts']['rolePrds'] if item['path'] == role.name)
        sources = manifest['artifacts']['handoff']
        misplaced = '\n```project-checks\n{"items":[],"changes":[]}\n```\n'
        for document, entry in ((role, role_entry), (design, sources['design']), (acceptance, sources['acceptance'])):
            with self.subTest(path=document.name):
                original = document.read_text()
                document.write_text(original + misplaced)
                entry['sha256'] = hashlib.sha256(document.read_bytes()).hexdigest()
                bundle.write_text(json.dumps(manifest))
                code, report = self.run_bundle(bundle)
                self.assertEqual(code, 1, report)
                self.assertIn(f'{document.name}：project-checks', '\n'.join(report['problems']))
                with self.assertRaisesRegex(ValueError, 'project-checks'):
                    freeze_inputs(bundle=bundle)
                document.write_text(original)
                entry['sha256'] = hashlib.sha256(document.read_bytes()).hexdigest()

    def test_feature_group_rejects_metadata_only_conflicting_rules_and_missing_required_diagram(self):
        self.feature_group()
        business, engineering = self.roles['business'], self.roles['engineering']
        original = business.read_text()
        business.write_text(original.split('## 自定章节标题')[0] + '[追踪基线](prd-traceability.md)')
        self.assert_problem('FR-01 缺少正文规则')
        business.write_text(original.replace('规则 FR-01：运营按场次确认人数。', '规则 FR-01：忽略场次。'))
        self.assert_problem('FR-01 的正文规则冲突')
        business.write_text(original)
        self.change(self.tracking, '规则 FR-02：保留原快照。\n配图：无', '规则 FR-02：保留原快照。')
        self.assert_problem('FR-02 缺少配图声明')
        self.change(self.tracking, '规则 FR-02：保留原快照。', '规则 FR-02：保留原快照。\n配图：flow.svg')
        self.write('flow.svg', '<svg xmlns="http://www.w3.org/2000/svg"><text>Fixture</text></svg>')
        engineering.write_text(engineering.read_text() + '\n[流程图](flow.svg)\n')
        self.assert_problem('FR-02 缺少已声明的配图')
        self.change(engineering, '[流程图](flow.svg)', '![流程图](flow.svg)')
        code, report = self.run_check()
        self.assertEqual(code, 0, report)

    def test_feature_group_rejects_missing_unknown_or_duplicated_fr(self):
        self.feature_group()
        path = self.roles["engineering"]
        original = path.read_text()
        for claim, problem in (
            ("FR-01", "缺少功能需求：FR-02"),
            ("FR-01 FR-02 FR-99", "未分配功能需求：FR-99"),
            ("FR-01 FR-02 FR-02", "功能需求清单重复"),
        ):
            with self.subTest(claim=claim):
                path.write_text(original.replace("FR-01 FR-02", claim))
                self.assert_problem(problem)

    def test_feature_group_rejects_acceptance_declarations_and_invalid_role_assignment(self):
        self.feature_group()
        path = self.roles["business"]
        original = path.read_text()
        for content in ("### AC-01 重复口径\n", "验收条件：用原样本运行 S1\n", "验收判定：可以通过。\n"):
            with self.subTest(content=content):
                path.write_text(original + "\n" + content)
                self.assert_problem("验收口径放在测试稿")
        path.write_text(original)
        self.change(self.tracking, "适用角色：business engineering", "适用角色：qa")
        self.assert_problem("FR-01 的适用角色")

    def test_feature_group_without_qa_keeps_acceptance_and_differences_in_tracking(self):
        self.feature_group()
        self.change(self.tracking, "交付角色：business engineering qa", "交付角色：business engineering")
        content = self.tracking.read_text().replace("适用角色：qa\n", "")
        self.tracking.write_text(content)
        code, report = self.run_check(self.roles["business"], self.roles["engineering"])
        self.assertEqual(code, 0, report)
        self.assertEqual(report["acceptance"]["AC-03"]["roles"], [])
        self.assertTrue(report["requiresHumanConfirmation"])

    def test_feature_only_group_rejects_a_requirement_with_no_recipient(self):
        self.feature_group()
        self.change(self.tracking, "交付角色：business engineering qa", "交付角色：business engineering")
        self.change(self.tracking, "适用角色：engineering\n", "")
        self.tracking.write_text(self.tracking.read_text().replace("适用角色：qa\n", ""))
        self.change(self.roles["engineering"], "功能需求：FR-01 FR-02", "功能需求：FR-01")
        self.assert_problem("FR-02 的适用角色缺失", self.roles["business"], self.roles["engineering"])

    def test_feature_handoff_acceptance_only_preserves_manual_review_and_checks_observations(self):
        self.feature_group()
        bundle, design, acceptance = self.handoff_bundle()
        content = json.loads(bundle.read_text())
        del content["artifacts"]["handoff"]["design"]
        bundle.write_text(json.dumps(content))
        self.add_observations(bundle)
        code, report = self.run_bundle(bundle, "--require-handoff")
        self.assertEqual(code, 0, report)
        self.assertEqual(set(report["handoffCheck"]["files"]), {"acceptance"})
        self.assertEqual(report["handoffCheck"]["status"], "review_required")
        self.change(acceptance, "既有实现结果：S1 返回 6 行", "既有实现结果：S1 返回 3 名确认人员")
        self.add_handoff(bundle, design=design, acceptance=acceptance, evidence=[])
        code, report = self.run_bundle(bundle, "--require-handoff")
        self.assertEqual(code, 1, report)
        self.assertIn("AC-01 的既有实现结果冲突", "\n".join(report["problems"]))

    def test_legacy_handoff_still_requires_design_when_only_acceptance_is_listed(self):
        bundle, _, _ = self.handoff_bundle()
        content = json.loads(bundle.read_text())
        del content["artifacts"]["handoff"]["design"]
        bundle.write_text(json.dumps(content))
        code, report = self.run_bundle(bundle, "--require-handoff")
        self.assertEqual(code, 1, report)
        self.assertIn("design", "\n".join(report["problems"]))

    def test_feature_handoff_with_qa_only_can_declare_no_fr_readers(self):
        bundle, _, _ = self.handoff_bundle()
        self.change(self.tracking, "> 交付角色：business engineering qa", "> 交付角色：qa\n> 功能追踪角色：无")
        self.change(self.tracking, "适用角色：business engineering qa", "适用角色：qa")
        self.change(self.tracking, "适用角色：engineering qa", "适用角色：qa")
        payload = json.loads(bundle.read_text())
        artifacts = payload["artifacts"]
        del artifacts["handoff"]["design"]
        artifacts["rolePrds"] = [item for item in artifacts["rolePrds"] if item["path"] == "prd-qa.md"]
        artifacts["prd"]["sha256"] = hashlib.sha256(self.tracking.read_bytes()).hexdigest()
        bundle.write_text(json.dumps(payload))
        self.add_observations(bundle)
        code, report = self.run_bundle(bundle, "--require-handoff")
        self.assertEqual(code, 0, report)
        self.assertEqual(set(report["handoffCheck"]["files"]), {"acceptance"})
        self.assertTrue(report["rolePrdCheck"]["requiresHumanConfirmation"])

    def test_handoff_rejects_two_consistent_documents_when_bound_observation_differs(self):
        self.feature_group()
        bundle, _, acceptance = self.handoff_bundle()
        self.add_observations(bundle)
        original = json.loads(bundle.read_text())
        for artifact, path in ((original['artifacts']['prd'], self.tracking),
                               (original['artifacts']['handoff']['acceptance'], acceptance)):
            self.change(path, '既有实现结果：S1 返回 6 行', '既有实现结果：S1 返回 3 名确认人员')
            artifact['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        bundle.write_text(json.dumps(original))
        code, report = self.run_bundle(bundle, '--require-handoff')
        self.assertEqual(code, 1, report)
        self.assertIn('AC-01', '\n'.join(report['problems']))
        self.assertIn('S1 返回 6 行', '\n'.join(report['problems']))

    def test_handoff_rejects_an_observation_summary_that_conflicts_with_original_run(self):
        self.feature_group()
        bundle, _, acceptance = self.handoff_bundle()
        summary = self.add_observations(bundle)
        payload = json.loads(bundle.read_text())
        handoff = payload['artifacts']['handoff']
        self.assertEqual(self.run_bundle(bundle)[0], 0)
        for ref, path in ((payload['artifacts']['prd'], self.tracking), (handoff['acceptance'], acceptance)):
            self.change(path, '既有实现结果：S1 返回 6 行', '既有实现结果：S1 返回 3 名确认人员')
            ref['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        observed = json.loads(summary.read_text())
        observed['observations']['AC-01'] = 'S1 返回 3 名确认人员'
        summary.write_text(json.dumps(observed))
        handoff['observations']['sha256'] = hashlib.sha256(summary.read_bytes()).hexdigest()
        bundle.write_text(json.dumps(payload))
        code, report = self.run_bundle(bundle)
        self.assertEqual(code, 1, report)
        self.assertIn('AC-01', '\n'.join(report['problems']))
        self.assertIn('原始执行记录', '\n'.join(report['problems']))

    def test_handoff_rejects_unserializable_evidence_json(self):
        self.feature_group()
        bundle, _, _ = self.handoff_bundle()
        summary_path = self.add_observations(bundle)
        summary = json.loads(summary_path.read_text())
        manifest = json.loads(bundle.read_text())
        handoff = manifest['artifacts']['handoff']
        raw = self.root / summary['run']['path']
        source = raw.read_text()
        item = next(item for item in handoff['evidence'] if item['path'] == raw.name)
        for invalid in ('NaN', 'Infinity', '-Infinity', '1e999', r'"\ud800"', r'{"\udfff": 6}'):
            with self.subTest(invalid=invalid):
                raw.write_text(source.replace('"count": 6', '"count": ' + invalid))
                summary['run']['sha256'] = hashlib.sha256(raw.read_bytes()).hexdigest()
                item.update(summary['run'])
                summary_path.write_text(json.dumps(summary))
                handoff['observations']['sha256'] = hashlib.sha256(summary_path.read_bytes()).hexdigest()
                bundle.write_text(json.dumps(manifest))
                code, report = self.run_bundle(bundle, '--require-handoff')
                self.assertEqual(code, 1, report)
                self.assertIn('原始执行记录', '\n'.join(report['problems']))

    def test_handoff_exposes_raw_count_even_when_all_descriptions_match_the_target(self):
        self.feature_group()
        bundle, _, acceptance = self.handoff_bundle()
        summary = self.add_observations(bundle)
        payload = json.loads(bundle.read_text())
        handoff = payload['artifacts']['handoff']
        target = 'S1 返回 3 名确认人员'
        for ref, path in ((payload['artifacts']['prd'], self.tracking), (handoff['acceptance'], acceptance)):
            self.change(path, '既有实现结果：S1 返回 6 行', '既有实现结果：' + target)
            ref['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        observed = json.loads(summary.read_text())
        raw = self.root / observed['run']['path']
        raw_record = json.loads(raw.read_text())
        raw_record['cases']['AC-01']['observed'] = target
        raw.write_text(json.dumps(raw_record))
        observed['run']['sha256'] = hashlib.sha256(raw.read_bytes()).hexdigest()
        old_run = next(item for item in handoff['evidence'] if item['path'] == raw.name)
        old_run.update(observed['run'])
        observed['observations']['AC-01'] = target
        summary.write_text(json.dumps(observed))
        handoff['observations']['sha256'] = hashlib.sha256(summary.read_bytes()).hexdigest()
        bundle.write_text(json.dumps(payload))
        code, report = self.run_bundle(bundle)
        self.assertEqual(code, 0, report)
        self.assertEqual(report['handoffCheck']['status'], 'review_required')
        self.assertEqual(report['rolePrdCheck']['implementationDifferences'][0]['assertionDifferences'],
                         [{'path': '/count', 'expected': 3, 'observed': 6}])

    def test_raw_assertions_read_escaped_keys_and_preserve_json_types(self):
        from validate_product_doc import raw_assertions

        case = {'http': {'/repairs': {'status': 404}, '~meta': [{'done': True}]}, 'observed': '400'}
        expected, differences = raw_assertions('{"/http/~1repairs/status":400,"/http/~0meta/0/done":1}', case)
        self.assertEqual(expected['/http/~1repairs/status'], 400)
        self.assertEqual(differences, [{'path': '/http/~1repairs/status', 'expected': 400, 'observed': 404},
                                       {'path': '/http/~0meta/0/done', 'expected': 1, 'observed': True}])
        for declaration in ('', '{"/observed":"400"}', '{"/http/~1missing/status":400}', '{"/x":1,"/x":2}'):
            with self.subTest(declaration=declaration), self.assertRaises(ValueError):
                raw_assertions(declaration, case)

    def test_feature_handoff_cannot_claim_an_observation_without_a_bound_receipt(self):
        self.feature_group()
        bundle, _, _ = self.handoff_bundle()
        code, report = self.run_bundle(bundle, '--require-handoff')
        self.assertEqual(code, 1, report)
        self.assertIn('observations', '\n'.join(report['problems']))

    def test_legacy_handoff_keeps_unbound_observations_pending_even_if_documents_match(self):
        self.change(self.tracking, '既有实现结果：S1 返回 6 行', '既有实现结果：S1 返回 3 名确认人员')
        self.change(self.tracking, '既有实现结果：待核实', '既有实现结果：不适用')
        bundle, design, acceptance = self.handoff_bundle()
        self.change(acceptance, '既有实现结果：S1 返回 6 行', '既有实现结果：S1 返回 3 名确认人员')
        self.change(acceptance, '既有实现结果：待核实', '既有实现结果：不适用')
        self.add_handoff(bundle, design=design, acceptance=acceptance, evidence=[])
        code, report = self.run_bundle(bundle)
        self.assertEqual(code, 0, report)
        self.assertEqual(report['handoffCheck']['status'], 'review_required')
        self.assertEqual(report['handoffCheck']['unboundObservations'], ['AC-01', 'AC-03'])

    def test_qa_and_acceptance_cannot_disagree_on_a_declared_verdict(self):
        self.feature_group()
        for document in (self.tracking, self.roles['qa']):
            self.change(document, '预期结果：S1 返回 3 名确认人员',
                        '预期结果：S1 返回 3 名确认人员\n验收判定：差异交产品负责人确认。')
        bundle, design, acceptance = self.handoff_bundle()
        self.change(acceptance, '验收判定：差异交产品负责人确认。', '验收判定：差异可以直接放行。')
        self.add_handoff(bundle, design=design, acceptance=acceptance, evidence=[self.root / 'observed.txt'])
        self.add_observations(bundle)
        code, report = self.run_bundle(bundle)
        self.assertEqual(code, 1, report)
        self.assertIn('AC-01 的验收判定冲突', '\n'.join(report['problems']))

    def test_optional_design_verdict_must_match_when_present(self):
        self.feature_group()
        for document in (self.tracking, self.roles['qa']):
            self.change(document, '预期结果：S1 返回 3 名确认人员',
                        '预期结果：S1 返回 3 名确认人员\n验收判定：差异交产品负责人确认。')
        bundle, design, acceptance = self.handoff_bundle()
        self.add_observations(bundle)
        manifest = json.loads(bundle.read_text())
        artifact = manifest['artifacts']['handoff']['design']
        original = design.read_text()
        line = '验收判定：差异交产品负责人确认。\n'
        for value, expected_exit in ((line, 0), ('', 0), ('验收判定：差异可以直接放行。\n', 1)):
            with self.subTest(value=value):
                design.write_text(original.replace(line, value))
                artifact['sha256'] = hashlib.sha256(design.read_bytes()).hexdigest()
                bundle.write_text(json.dumps(manifest))
                code, report = self.run_bundle(bundle, '--require-handoff')
                self.assertEqual(code, expected_exit, report)
                if expected_exit:
                    self.assertIn('design.md：AC-01 的验收判定冲突', '\n'.join(report['problems']))

    def test_human_decision_preserves_difference_and_cannot_be_reused_after_evidence_changes(self):
        import shutil
        from lifecycle_quality import _handoff_inputs
        from product_inputs import freeze_inputs, require_current_inputs

        self.feature_group()
        bundle, _, acceptance = self.handoff_bundle()
        self.change(self.tracking, '既有实现结果：待核实', '既有实现结果：不适用')
        self.change(acceptance, '既有实现结果：待核实', '既有实现结果：不适用')
        receipt = self.add_observations(bundle)
        payload = json.loads(bundle.read_text())
        handoff = payload['artifacts']['handoff']
        payload['artifacts']['prd']['sha256'] = hashlib.sha256(self.tracking.read_bytes()).hexdigest()
        handoff['acceptance']['sha256'] = hashlib.sha256(acceptance.read_bytes()).hexdigest()
        bundle.write_text(json.dumps(payload))
        with self.assertRaisesRegex(ValueError, '人工确认'):
            freeze_inputs(bundle=bundle)
        quote = ('SIM-REG-001 draft-1 FR-01 AC-01 模拟负责人与调用方决定按目标进入研发。'
                 '用原样本运行 S1，实测 S1 返回 6 行，目标 S1 返回 3 名确认人员。')
        reviewed = {'requirement': 'FR-01', 'condition': '用原样本运行 S1',
                    'expected': 'S1 返回 3 名确认人员', 'verdict': '',
                    'confirmedBy': '模拟负责人与调用方', 'decision': 'proceed_with_target'}
        source = {'schemaVersion': 1, 'requirementCode': 'SIM-REG-001', 'productVersion': 'draft-1',
                  'observationsSha256': handoff['observations']['sha256'],
                  'decisions': {'AC-01': {**reviewed, 'note': quote, 'assertions': {'/count': 3}}}}
        minutes = self.write('approval-source.json', json.dumps(source))
        record = {'path': minutes.name, 'sha256': hashlib.sha256(minutes.read_bytes()).hexdigest(), 'quote': quote}
        handoff['evidence'].append({key: record[key] for key in ('path', 'sha256')})
        decision = {
            'schemaVersion': 1, 'requirementCode': 'SIM-REG-001', 'productVersion': 'draft-1',
            'observationsSha256': handoff['observations']['sha256'],
            'decisions': {'AC-01': {**reviewed, 'record': record}},
        }
        review = self.write('confirmation.json', json.dumps(decision))
        handoff['confirmation'] = {'path': review.name, 'sha256': hashlib.sha256(review.read_bytes()).hexdigest()}
        bundle.write_text(json.dumps(payload))
        code, report = self.run_bundle(bundle)
        self.assertEqual(code, 0, report)
        self.assertEqual(report['handoffCheck']['status'], 'linked')
        self.assertFalse(report['rolePrdCheck']['requiresHumanConfirmation'])
        self.assertEqual(report['rolePrdCheck']['implementationDifferences'][0]['observed'], 'S1 返回 6 行')
        negative = '明确决定暂不按目标进入研发。' + quote.replace('决定按目标进入研发。', '')
        evidence_entry = handoff['evidence'][-1]
        for action in ('hold', 'reject_target'):
            with self.subTest(action=action):
                blocked = {**reviewed, 'decision': action}
                minutes.write_text(json.dumps({**source, 'decisions': {'AC-01': {
                    **blocked, 'note': negative, 'assertions': {'/count': 3}}}}))
                evidence_entry['sha256'] = hashlib.sha256(minutes.read_bytes()).hexdigest()
                decision['decisions']['AC-01'] = {**blocked, 'record': {**evidence_entry, 'quote': negative}}
                review.write_text(json.dumps(decision))
                handoff['confirmation']['sha256'] = hashlib.sha256(review.read_bytes()).hexdigest()
                bundle.write_text(json.dumps(payload))
                code, report = self.run_bundle(bundle, '--require-handoff')
                self.assertEqual(code, 0, report)
                self.assertEqual(report['handoffCheck']['status'], 'review_required')
                role = report['rolePrdCheck']
                self.assertTrue(role['requiresHumanConfirmation'])
                self.assertEqual(role['implementationPendingDecisions']['AC-01']['decision'], action)
                self.assertEqual(role['implementationDifferences'][0]['observed'], 'S1 返回 6 行')
                with self.assertRaisesRegex(ValueError, '人工确认'):
                    freeze_inputs(bundle=bundle)
        decision['decisions']['AC-01'] = {**reviewed, 'record': record}
        for contents in (negative, json.dumps({**source, 'decisions': {'AC-01': {
                **source['decisions']['AC-01'], 'decision': 'hold', 'note': negative}}})):
            minutes.write_text(contents)
            evidence_entry['sha256'] = hashlib.sha256(minutes.read_bytes()).hexdigest()
            decision['decisions']['AC-01']['record'] = {**evidence_entry, 'quote': negative}
            review.write_text(json.dumps(decision))
            handoff['confirmation']['sha256'] = hashlib.sha256(review.read_bytes()).hexdigest()
            bundle.write_text(json.dumps(payload))
            code, report = self.run_bundle(bundle)
            self.assertEqual(code, 1, report)
            self.assertIn('人工确认', '\n'.join(report['problems']))
        minutes.write_text(json.dumps(source))
        evidence_entry['sha256'] = record['sha256']
        decision['decisions']['AC-01']['record'] = record
        for bad_name, bad_quote in (('待确认', quote), ('模拟负责人与调用方', '待补')):
            original = decision['decisions']['AC-01']
            decision['decisions']['AC-01'] = {**original, 'confirmedBy': bad_name,
                                             'record': {**record, 'quote': bad_quote}}
            review.write_text(json.dumps(decision))
            handoff['confirmation']['sha256'] = hashlib.sha256(review.read_bytes()).hexdigest()
            bundle.write_text(json.dumps(payload))
            code, report = self.run_bundle(bundle)
            self.assertEqual(code, 1, report)
            self.assertIn('人工确认', '\n'.join(report['problems']))
            decision['decisions']['AC-01'] = original
        review.write_text(json.dumps(decision))
        handoff['confirmation']['sha256'] = hashlib.sha256(review.read_bytes()).hexdigest()
        variants = [(payload['artifacts']['prd'], self.tracking), (handoff['acceptance'], acceptance),
                    (next(item for item in payload['artifacts']['rolePrds'] if item['path'] == 'prd-qa.md'),
                     self.roles['qa'])]
        original_documents = [path.read_text() for _, path in variants]
        for ref, path in variants:
            self.change(path, '预期结果：S1 返回 3 名确认人员',
                        '预期结果：S1 返回 3 名确认人员\n验收判定：验证主体变更，须重新确认。')
            ref['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        bundle.write_text(json.dumps(payload))
        code, report = self.run_bundle(bundle)
        self.assertEqual(code, 1, report)
        self.assertIn('人工确认', '\n'.join(report['problems']))
        decision['decisions']['AC-01']['verdict'] = '验证主体变更，须重新确认。'
        review.write_text(json.dumps(decision))
        handoff['confirmation']['sha256'] = hashlib.sha256(review.read_bytes()).hexdigest()
        bundle.write_text(json.dumps(payload))
        code, report = self.run_bundle(bundle)
        self.assertEqual(code, 1, report)
        self.assertIn('确认原文', '\n'.join(report['problems']))
        decision['decisions']['AC-01']['verdict'] = ''
        review.write_text(json.dumps(decision))
        handoff['confirmation']['sha256'] = hashlib.sha256(review.read_bytes()).hexdigest()
        for (ref, path), original in zip(variants, original_documents):
            path.write_text(original)
            ref['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        for item in [payload['artifacts']['prd'], *payload['artifacts']['rolePrds'], handoff['design'], handoff['acceptance']]:
            document = self.root / item['path']
            content = document.read_text().replace('> 状态：草稿', '> 状态：已确认')
            if document == self.tracking:
                content = content.replace('\n状态：草稿\n', '\n状态：已确认\n确认记录：业务负责人确认 draft-1。\n')
            document.write_text(content)
            item['sha256'] = hashlib.sha256(document.read_bytes()).hexdigest()
        bundle.write_text(json.dumps(payload))
        snapshot = freeze_inputs(bundle=bundle)
        self.assertEqual(snapshot['requirement_code'], 'SIM-REG-001')
        require_current_inputs(snapshot)
        with tempfile.TemporaryDirectory() as folder:
            received = Path(folder).resolve() / 'received'
            shutil.copytree(self.root, received)
            inventory = {Path(item['path']).name: item['sha256'] for item in snapshot['files']}
            relocated = _handoff_inputs(snapshot, snapshot['fingerprint'], received, received / self.tracking.name,
                                       inventory)
            self.assertEqual(relocated['acceptance'], snapshot['acceptance'])
            del inventory[review.name]
            with self.assertRaisesRegex(ValueError, 'inventory omits'):
                _handoff_inputs(snapshot, snapshot['fingerprint'], received, received / self.tracking.name, inventory)
        receipt.write_text(receipt.read_text() + '\n')
        handoff['observations']['sha256'] = hashlib.sha256(receipt.read_bytes()).hexdigest()
        bundle.write_text(json.dumps(payload))
        code, report = self.run_bundle(bundle)
        self.assertEqual(code, 1, report)
        self.assertIn('确认记录', '\n'.join(report['problems']))

    def test_handoff_cannot_reference_an_evidence_file_outside_the_package(self):
        with tempfile.TemporaryDirectory() as directory:
            outside = Path(directory) / 'fixture.txt'
            outside.write_text('outside fixture')
            bundle, design, acceptance = self.handoff_bundle()
            self.write('a b.txt', 'a distinct fixture inside the bundle')
            alias = self.root / 'a%20b.txt'
            alias.symlink_to(outside)
            self.add_handoff(bundle, design=design, acceptance=acceptance, evidence=[alias])
            code, report = self.run_bundle(bundle)
            self.assertEqual(code, 1, report)
            self.assertIn('超出交付目录', '\n'.join(report['problems']))

    def test_new_format_cannot_leave_business_or_engineering_using_ac(self):
        self.change(self.tracking, "> 交付角色：business engineering qa",
                    "> 交付角色：business engineering qa\n> 功能追踪角色：无")
        self.assert_problem("业务和产研角色必须按功能追踪")


if __name__ == "__main__":
    unittest.main()
