import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("project_doc_impact.py")


class ProjectDocImpactTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "Order.java").write_text("class Order {}\n", encoding="utf-8")
        (self.root / "Refund.java").write_text("class Refund {}\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "Order.java", "Refund.java"], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "init"], check=True)
        self.commit = subprocess.check_output(["git", "-C", str(self.root), "rev-parse", "HEAD"], text=True).strip()
        self.document = self.root / "project.md"
        self.document.write_text(
            f"# 服务\n\n> 源代码版本：{self.commit}\n\n"
            "## 1. 订单\n\n订单能力。来源：Order.java#L1\n\n"
            "## 2. 退款\n\n退款能力。来源：Refund.java#L1\n", encoding="utf-8")

    def run_impact(self, *args, source=None):
        result = subprocess.run([sys.executable, str(SCRIPT), "--source", str(source or self.root),
                                 "--file", str(self.document), *args],
                                capture_output=True, text=True, check=False)
        return result.returncode, json.loads(result.stdout)

    def test_source_alias_matches_current_and_deleted_git_paths(self):
        (self.root / "module").mkdir()
        self.document.write_text(self.document.read_text().replace("Order.java#L1", "module/../Order.java#L1"))
        path = self.root / "Order.java"
        path.write_text("class UpdatedOrder {}\n")
        for deleted in (False, True):
            with self.subTest(deleted=deleted):
                if deleted:
                    path.unlink()
                code, result = self.run_impact("--changed", str(self.root / "module/../Order.java"))
                self.assertEqual(code, 0, result)
                self.assertEqual(result["changedFiles"], ["Order.java"])
                self.assertEqual(result["affectedSections"], ["1. 订单"])
                self.assertEqual(result["unmappedChangedFiles"], [])

    def test_git_paths_are_relative_to_the_selected_source_subdirectory(self):
        module = self.root / "backend"
        module.mkdir()
        git = ["git", "-C", str(self.root), "-c", "user.name=Test", "-c", "user.email=test@example.com"]
        subprocess.run(git + ["mv", "Order.java", "backend/Order.java"], check=True)
        subprocess.run(git + ["commit", "-qm", "module layout"], check=True)
        revision = subprocess.check_output(git + ["rev-parse", "HEAD"], text=True).strip()
        self.document.write_text(self.document.read_text().replace(self.commit, revision))
        source = module / "Order.java"
        for phase in ("working", "staged", "committed"):
            with self.subTest(phase=phase):
                if phase == "working":
                    source.write_text("class UpdatedOrder {}\n")
                    (module / "New.java").write_text("class New {}\n")
                elif phase == "staged":
                    subprocess.run(git + ["add", "backend/Order.java"], check=True)
                else:
                    subprocess.run(git + ["commit", "-qm", "modify order"], check=True)
                code, result = self.run_impact(source=module)
                self.assertEqual(code, 0, result)
                self.assertEqual(result["changedFiles"], ["New.java", "Order.java"])
                self.assertEqual(result["affectedSections"], ["1. 订单"])
                self.assertEqual(result["unmappedChangedFiles"], ["New.java"])

    def test_reports_only_sections_citing_changed_file(self):
        (self.root / "Refund.java").write_text("class UpdatedRefund {}\n", encoding="utf-8")
        code, result = self.run_impact()
        self.assertEqual(code, 0, result)
        self.assertEqual(result["affectedSections"], ["2. 退款"])
        self.assertEqual(result["unmappedChangedFiles"], [])

    def test_git_symlink_loop_does_not_hide_other_changed_sources(self):
        link = self.root / "loop"
        try:
            link.symlink_to(link.name)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"cannot create symbolic links: {error}")
        (self.root / "Order.java").write_text("class UpdatedOrder {}\n")
        for options in ((), ("--changed", str(link))):
            with self.subTest(options=options):
                code, result = self.run_impact(*options)
                self.assertEqual(code, 0, result)
                self.assertEqual(result["changedFiles"], ["Order.java", "loop"])
                self.assertEqual(result["affectedSections"], ["1. 订单"])
                self.assertEqual(result["unmappedChangedFiles"], ["loop"])
                self.assertTrue(result["needsScopeReview"])

    def test_reports_uncited_new_file_for_scope_review(self):
        (self.root / "NewFeature.java").write_text("class NewFeature {}\n", encoding="utf-8")
        code, result = self.run_impact()
        self.assertEqual(code, 0, result)
        self.assertEqual(result["affectedSections"], [])
        self.assertEqual(result["unmappedChangedFiles"], ["NewFeature.java"])
        self.assertTrue(result["needsScopeReview"])

    def test_reports_changes_committed_after_document_revision(self):
        (self.root / "Order.java").write_text("class UpdatedOrder {}\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", "Order.java"], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "change"], check=True)
        code, result = self.run_impact()
        self.assertEqual(code, 0, result)
        self.assertEqual(result["affectedSections"], ["1. 订单"])

    def test_git_rename_reports_sections_citing_source_before_and_after_commit(self):
        subprocess.run(["git", "-C", str(self.root), "mv", "Order.java", "Purchase.java"], check=True)
        for phase in ("staged", "committed"):
            with self.subTest(phase=phase):
                if phase == "committed":
                    subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Test",
                                    "-c", "user.email=test@example.com", "commit", "-qm", "rename"], check=True)
                code, result = self.run_impact()
                self.assertEqual(code, 0, result)
                self.assertEqual(result["changedFiles"], ["Order.java", "Purchase.java"])
                self.assertEqual(result["affectedSections"], ["1. 订单"])
                self.assertEqual(result["unmappedChangedFiles"], ["Purchase.java"])

    def test_no_changes_preserves_document(self):
        before = self.document.read_text(encoding="utf-8")
        code, result = self.run_impact()
        self.assertEqual(code, 0, result)
        self.assertEqual(result["changedFiles"], [])
        self.assertEqual(self.document.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
