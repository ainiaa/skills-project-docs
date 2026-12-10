import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from diagram_diagnostics import run_with_diagnostics


class DiagramDiagnosticsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name) / 'diagram'
        self.argv = ['--engine', 'drawio', '--input', '/sensitive/business.drawio', '--output', str(self.output)]

    def read_logs(self):
        paths = sorted(self.output.with_name('diagram.diagram-logs').glob('*.txt'))
        return [dict(line.split(': ', 1) for line in p.read_text(encoding='utf-8').splitlines() if ': ' in line)
                for p in paths]

    def test_success_writes_separate_records_without_private_content(self):
        report = {'valid': True, 'engine': 'drawio', 'visualReview': 'required',
                  'drawioQuality': {'status': 'partial', 'layoutWarnings': [
                      'page 1: edge_arrow_connection: confidential: edge_mixed_routing: customer',
                      'page 1: branch_label: private branch',
                      'edge_short: historical warning', 'unregistered_code: private detail']},
                  'artifacts': ['/sensitive/private.png']}
        stdout = io.StringIO()
        with patch.dict(os.environ, {'PROJECT_DOCS_MODEL': 'model-test', 'PROJECT_DOCS_REASONING_EFFORT': 'high'}, clear=True), contextlib.redirect_stdout(stdout):
            for _ in range(2):
                self.assertEqual(run_with_diagnostics(lambda: print(json.dumps(report)) or 0, 'native', self.argv), 0)
        logs = self.read_logs()
        self.assertEqual(len(logs), 2)
        self.assertEqual(logs[0]['model'], 'model-test (declared)')
        self.assertEqual(logs[0]['reasoning_effort'], 'high (declared)')
        self.assertEqual(logs[0]['engine'], 'drawio')
        self.assertEqual(logs[0]['visual_review'], 'required')
        self.assertEqual(logs[0]['warning_codes'], 'branch_label, edge_arrow_connection, edge_short')
        self.assertNotIn('confidential', json.dumps(logs))
        self.assertNotIn('unregistered_code', json.dumps(logs))
        self.assertNotIn('/sensitive', json.dumps(logs))
        self.assertEqual(len(stdout.getvalue().splitlines()), 2)

    def test_failure_and_missing_identity_are_recorded_without_changing_exit(self):
        def bad():
            raise SystemExit(2)
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(SystemExit) as thrown:
            run_with_diagnostics(bad, 'native', self.argv)
        self.assertEqual(thrown.exception.code, 2)
        log, = self.read_logs()
        self.assertEqual(log['exit_code'], '2')
        self.assertEqual(log['model'], 'unknown')
        self.assertEqual(log['reasoning_effort'], 'unknown')
        self.assertEqual(log['status'], 'failed')

    def test_non_render_commands_are_not_logged(self):
        result = run_with_diagnostics(lambda: 0, 'architecture', ['context', '--output', str(self.output)])
        self.assertEqual(result, 0)
        self.assertFalse(self.output.with_name('diagram.diagram-logs').exists())

    def test_log_failure_preserves_render_result_and_warns(self):
        with patch('diagram_diagnostics._write_log', side_effect=OSError('sensitive detail')), contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(run_with_diagnostics(lambda: 0, 'native', self.argv), 0)
        self.assertIn('diagnostics not saved', errors.getvalue())
        self.assertNotIn('sensitive detail', errors.getvalue())

    def test_real_native_cli_records_invalid_input(self):
        script = Path(__file__).with_name('render_native_diagram.py')
        result = subprocess.run([sys.executable, '-B', str(script), *self.argv], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('input file does not exist', result.stderr)
        log, = self.read_logs()
        self.assertEqual(log['exit_code'], str(result.returncode))
        self.assertEqual(log['status'], 'failed')
        self.assertEqual(log['failure_category'], 'invalid_input')
        self.assertNotIn('/sensitive', json.dumps(log))

    def test_failure_does_not_create_missing_output_parent(self):
        output = self.output / 'nested' / 'diagram'
        args = ['--engine', 'drawio', '--input', '/sensitive/missing.drawio', '--output', str(output)]
        script = Path(__file__).with_name('render_native_diagram.py')
        result = subprocess.run([sys.executable, '-B', str(script), *args], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.output.exists())
        logs = list(Path(self.tmp.name).glob('*.diagram-logs/*.txt'))
        self.assertEqual(len(logs), 1)
        self.assertIn('status: failed', logs[0].read_text())

    def test_manual_svg_records_declared_review_without_desktop(self):
        script = Path(__file__).with_name('diagram_diagnostics.py')
        result = subprocess.run([sys.executable, '-B', str(script), '--engine', 'svg', '--output', str(self.output),
                                 '--status', 'passed', '--visual-review', 'passed'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        log, = self.read_logs()
        self.assertEqual(log['operation'], 'manual')
        self.assertEqual(log['engine'], 'svg')
        self.assertEqual(log['visual_review'], 'passed')

    def test_review_event_records_final_visual_review_separately(self):
        script = Path(__file__).with_name('diagram_diagnostics.py')
        self.output.mkdir()
        drawing = self.output / 'diagram.drawio.svg'
        drawing.write_text('<svg/>')
        with contextlib.redirect_stdout(io.StringIO()):
            run_with_diagnostics(lambda: print(json.dumps({'artifacts': [str(drawing)]})) or 0, 'native', self.argv)
        result = subprocess.run([sys.executable, '-B', str(script), '--operation', 'review', '--engine', 'svg',
                                 '--output', str(self.output), '--review-file', str(drawing),
                                 '--status', 'passed', '--visual-review', 'failed'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        logs = self.read_logs()
        self.assertEqual(len(logs), 2)
        log = next(item for item in logs if item['operation'] == 'review')
        render = next(item for item in logs if item['operation'] == 'native')
        digest = hashlib.sha256(drawing.read_bytes()).hexdigest()
        self.assertEqual(log['reviewed_sha256'], digest)
        self.assertIn(digest, render['artifact_sha256'])
        self.assertEqual(log['operation'], 'review')
        self.assertEqual(log['visual_review'], 'failed')
        self.assertEqual(log['visual_review_source'], 'declared')

    def test_review_rejects_file_outside_output_directory(self):
        script = Path(__file__).with_name('diagram_diagnostics.py')
        self.output.mkdir()
        other = Path(self.tmp.name) / 'outside.svg'
        other.write_text('<svg/>')
        result = subprocess.run([sys.executable, '-B', str(script), '--operation', 'review', '--engine', 'svg',
                                 '--output', str(self.output), '--review-file', str(other), '--status', 'passed'],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.read_logs(), [])

    def test_duplicate_output_uses_last_value_as_argparse_does(self):
        other = self.output.with_name('actual')
        args = self.argv + ['--output', str(other)]
        self.assertEqual(run_with_diagnostics(lambda: 0, 'native', args), 0)
        self.assertFalse(self.output.with_name('diagram.diagram-logs').exists())
        self.assertEqual(len(list(other.with_name('actual.diagram-logs').glob('*.txt'))), 1)

    def test_native_source_artifact_is_recorded_without_private_names(self):
        report = {'artifacts': ['/private/diagram.puml', '/private/diagram.mmd',
                                '/private/diagram.drawio', '/private/diagram.secret-name.svg']}
        with contextlib.redirect_stdout(io.StringIO()):
            run_with_diagnostics(lambda: print(json.dumps(report)) or 0, 'native', self.argv)
        log, = self.read_logs()
        self.assertEqual(log['artifacts'], 'diagram.puml, diagram.mmd, diagram.drawio')

    def test_architecture_render_and_bundle_record_output_hashes(self):
        overview = self.output / 'overview'
        overview.mkdir(parents=True)
        drawing = overview / 'architecture.drawio.svg'
        drawing.write_text('<svg/>')
        args = ['deliver', '--output', str(self.output), '--format', 'drawio']
        report = {'views': {'overview': {'artifacts': ['overview/architecture.drawio.svg'],
                                         'drawioQuality': {'status': 'partial', 'layoutWarnings': ['edge_short: a']}}}}
        with contextlib.redirect_stdout(io.StringIO()):
            run_with_diagnostics(lambda: print(json.dumps(report)) or 0, 'architecture', args)
        log, = self.read_logs()
        self.assertIn('architecture.drawio.svg', log['artifacts'])
        self.assertIn(hashlib.sha256(drawing.read_bytes()).hexdigest(), log['artifact_sha256'])
        self.assertEqual(log['warning_codes'], 'edge_short')
        self.assertEqual(log['geometry_status'], 'partial')

    def test_nested_architecture_render_does_not_create_temporary_logs(self):
        args = ['render', '--output', str(self.output), '--format', 'drawio']
        with patch.dict(os.environ, {'PROJECT_DOCS_DIAGNOSTICS_NESTED': '1'}):
            self.assertEqual(run_with_diagnostics(lambda: 0, 'architecture', args), 0)
        self.assertEqual(self.read_logs(), [])

    def test_architecture_bundle_marks_visual_review_required_by_policy(self):
        report = {'valid': True, 'views': {'overview': {'artifacts': []}}}
        args = ['deliver', '--output', str(self.output), '--format', 'drawio']
        with contextlib.redirect_stdout(io.StringIO()):
            run_with_diagnostics(lambda: print(json.dumps(report)) or 0, 'architecture', args)
        log, = self.read_logs()
        self.assertEqual(log['visual_review'], 'required')
        self.assertEqual(log['visual_review_source'], 'policy')

    def test_failure_classification_uses_structured_problems_without_disclosing_them(self):
        cases = [('drawio CLI is unavailable: private/location', 'renderer_unavailable'),
                 ('renderer timed out after 120 seconds: private/location', 'timeout')]
        for problem, expected in cases:
            with self.subTest(expected=expected):
                with contextlib.redirect_stdout(io.StringIO()):
                    run_with_diagnostics(lambda: print(json.dumps({'valid': False, 'problems': [problem]})) or 1,
                                         'native', self.argv)
                log = self.read_logs()[-1]
                self.assertEqual(log['failure_category'], expected)
                self.assertNotIn('private/location', json.dumps(log))
