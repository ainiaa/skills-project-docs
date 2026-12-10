"""Write privacy-limited local diagnostics without changing diagram receipts."""
import contextlib
import argparse
import hashlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import sys
import uuid

from drawio_quality import DrawioWarning


IDENTIFIER = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}$')
WARNING = re.compile(r'^(?:page [^\r\n]+?:\s+)?([a-z][a-z0-9_]{2,48}):')
WARNING_CODES = frozenset(DrawioWarning) | {
    'decision_port', 'decision_split', 'edge_extra_bends', 'edge_label_clearance', 'edge_node', 'edge_short',
    'label_edge', 'label_node', 'label_overlap', 'node_overlap', 'text_fit',
}


class _Tee:
    def __init__(self, stream):
        self.stream = stream
        self.capture = io.StringIO()

    def write(self, value):
        self.stream.write(value)
        if self.capture.tell() <= 2_000_000:
            self.capture.write(value)
        return len(value)

    def flush(self):
        self.stream.flush()


def _option(args, name):
    result = None
    for i, value in enumerate(args):
        if value == name and i + 1 < len(args):
            result = args[i + 1]
        if value.startswith(name + '='):
            result = value[len(name) + 1:]
    return result


def _declared(name):
    value = os.environ.get(name, '')
    return {'value': value if IDENTIFIER.fullmatch(value) else None,
            'source': 'declared' if IDENTIFIER.fullmatch(value) else 'unknown'}


def _engines(kind, argv):
    if kind in {'native', 'manual', 'review'}:
        value = _option(argv, '--engine')
        return [value] if value in {'drawio', 'mermaid', 'plantuml', 'archify', 'svg'} else []
    result = []
    for index, item in enumerate(argv):
        value = argv[index + 1] if item == '--format' and index + 1 < len(argv) else item.removeprefix('--format=') if item.startswith('--format=') else None
        if value in {'drawio', 'mermaid', 'plantuml', 'archify'} and value not in result:
            result.append(value)
    return result


def _report(text):
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def _write_log(kind, argv, exit_code, report, stderr=''):
    output = _option(argv, '--output')
    if not output or kind == 'architecture' and (not argv or argv[0] not in {'render', 'deliver'}):
        return
    if kind == 'architecture' and argv[0] == 'render' and os.environ.get('PROJECT_DOCS_DIAGNOSTICS_NESTED') == '1':
        return
    dest = Path(output).absolute()
    logdir = dest.with_name(dest.name + '.diagram-logs')
    if not dest.parent.is_dir():
        ancestor = dest.parent
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent
        if not ancestor.is_dir():
            raise OSError('diagnostic ancestor is not a directory')
        token = hashlib.sha256(os.fsencode(dest)).hexdigest()[:12]
        logdir = ancestor / f'diagram-{token}.diagram-logs'
    if logdir.is_symlink():
        raise OSError('diagnostic directory is a symbolic link')
    logdir.mkdir(mode=0o700, exist_ok=True)
    views = report.get('views') if isinstance(report.get('views'), dict) else {}
    quality_items = [item for item in [report.get('drawioQuality'), *[
        view.get('drawioQuality') for view in views.values() if isinstance(view, dict)]] if isinstance(item, dict)]
    codes = set()
    for item in quality_items:
        reported = item.get('layoutWarningCodes')
        if isinstance(reported, list):
            codes.update(code for code in reported if isinstance(code, str) and code in WARNING_CODES)
            continue
        warnings = item.get('layoutWarnings')
        if isinstance(warnings, list):
            for warning in warnings:
                if isinstance(warning, str) and (match := WARNING.match(warning)) and match.group(1) in WARNING_CODES:
                    codes.add(match.group(1))
    codes = sorted(codes)
    items = report.get('artifacts', []) if isinstance(report.get('artifacts', []), list) else []
    for view in views.values():
        if not isinstance(view, dict) or not isinstance(view.get('artifacts'), list):
            continue
        for item in view['artifacts']:
            if isinstance(item, str):
                candidate = (dest / item).resolve()
                if candidate.is_relative_to(dest.resolve()):
                    items.append(str(candidate))
    paths = [Path(item) for item in items if isinstance(item, str)
             and re.fullmatch(r'(?:diagram|architecture)\.(?:(?:drawio|mermaid|plantuml|archify)(?:\.page-[0-9]+)?\.(?:svg|png|jpg|pdf|webp|webm|json|html)|drawio|puml|mmd|ir\.json)', Path(item).name)]
    artifacts, artifact_digests = [path.name for path in paths], []
    for path in paths:
        try:
            if path.is_file() and not path.is_symlink():
                with path.open('rb') as source:
                    artifact_digests.append(f'{path.name}={hashlib.file_digest(source, "sha256").hexdigest()}')
        except OSError:
            pass
    digests = report.get('inputDigests', {})
    digests = sorted({value for value in digests.values() if isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value)}) if isinstance(digests, dict) else []
    def status(value):
        return value if isinstance(value, str) and value in {'pass', 'fail', 'partial', 'required', 'passed', 'failed', 'skipped', 'not_run', 'not_requested', 'not_checked', 'unverified'} else 'not_recorded'
    engines = _engines(kind, argv)
    geometry_status = next((value for value in ('fail', 'partial', 'pass')
                            if any(item.get('status') == value for item in quality_items)), 'not_recorded')
    engine_version = _declared('PROJECT_DOCS_ENGINE_VERSION') if len(engines) == 1 else {'value': None, 'source': 'unknown'}
    visual_review = status(report.get('visualReview'))
    review_source = 'declared' if kind in {'manual', 'review'} else 'renderer'
    if kind == 'architecture' and exit_code == 0 and visual_review == 'not_recorded' and (views or report.get('artifacts')):
        visual_review, review_source = 'required', 'policy'
    problems = report.get('problems') if isinstance(report.get('problems'), list) else []
    diagnostic_text = stderr.lower() + '\n' + '\n'.join(item.lower() for item in problems if isinstance(item, str))
    failure = None
    if exit_code:
        if 'input file does not exist' in stderr:
            failure = 'invalid_input'
        elif 'timed out' in diagnostic_text:
            failure = 'timeout'
        elif re.search(r'\b(?:drawio|mermaid|plantuml|archify) cli is unavailable\b', diagnostic_text):
            failure = 'renderer_unavailable'
        elif report.get('publicationCheck') == 'fail':
            failure = 'publication_failed'
        elif report.get('officialCheck') == 'fail':
            failure = 'engine_failed'
        elif report.get('exportCheck') == 'fail':
            failure = 'export_failed'
        else:
            failure = 'unclassified'
    entry = {'schema_version': 1, 'timestamp_utc': datetime.now(timezone.utc).isoformat(),
             'operation': kind, 'status': 'passed' if exit_code == 0 else 'failed', 'exit_code': exit_code,
             'failure_category': failure,
             'model': _declared('PROJECT_DOCS_MODEL'), 'reasoning_effort': _declared('PROJECT_DOCS_REASONING_EFFORT'),
             'skill': _declared('PROJECT_DOCS_SKILL'), 'skill_version': _declared('PROJECT_DOCS_SKILL_VERSION'),
             'engine': engines, 'engine_version': engine_version,
             'python_version': sys.version.split()[0], 'visual_review': visual_review,
             'visual_review_source': review_source,
             'geometry_status': geometry_status, 'warning_codes': codes,
             'official_check': status(report.get('officialCheck')),
             'export_check': status(report.get('exportCheck')), 'artifacts': artifacts, 'artifact_sha256': artifact_digests,
             'reviewed_sha256': report.get('reviewed_sha256') if re.fullmatch(r'[0-9a-f]{64}', str(report.get('reviewed_sha256', ''))) else None,
             'input_sha256': digests, 'problem_count': len(report.get('problems', [])) if isinstance(report.get('problems'), list) else 0}
    path = logdir / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex + '.txt')
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0)
    with os.fdopen(os.open(path, flags, 0o600), 'w', encoding='utf-8') as file:
        file.write('Diagram diagnostics\n')
        for key, value in entry.items():
            if isinstance(value, dict):
                rendered = f"{value['value']} (declared)" if value['value'] is not None else 'unknown'
            elif isinstance(value, list):
                rendered = ', '.join(value) if value else 'none'
            else:
                rendered = 'none' if value is None else str(value)
            file.write(f'{key}: {rendered}\n')


def run_with_diagnostics(main, kind, argv):
    tee = _Tee(sys.stdout)
    errors = _Tee(sys.stderr)
    code = 1
    try:
        with contextlib.redirect_stdout(tee), contextlib.redirect_stderr(errors):
            code = main()
        code = code if isinstance(code, int) else 0
        return code
    except SystemExit as error:
        code = error.code if isinstance(error.code, int) else 1
        raise
    finally:
        try:
            _write_log(kind, argv, code, _report(tee.capture.getvalue()), errors.capture.getvalue())
        except (OSError, ValueError, TypeError) as error:
            print(f'diagram diagnostics not saved ({type(error).__name__})', file=sys.stderr)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Record a manual diagram operation.')
    parser.add_argument('--operation', choices=('manual', 'review'), default='manual')
    parser.add_argument('--output', required=True)
    parser.add_argument('--review-file')
    parser.add_argument('--engine', choices=('svg', 'drawio', 'mermaid', 'plantuml', 'archify'), required=True)
    parser.add_argument('--status', choices=('passed', 'failed'), required=True)
    parser.add_argument('--visual-review', choices=('required', 'passed', 'failed', 'skipped'), default='required')
    args = parser.parse_args()
    reviewed = None
    if args.operation == 'review':
        output = Path(args.output).resolve()
        review_file = Path(args.review_file) if args.review_file else None
        if (review_file is None or review_file.is_symlink() or not review_file.is_file()
                or not (review_file.resolve().is_relative_to(output) if output.is_dir() else review_file.resolve() == output)):
            parser.error('review requires a regular file within the output directory')
        with review_file.open('rb') as source:
            reviewed = hashlib.file_digest(source, 'sha256').hexdigest()
    try:
        _write_log(args.operation, sys.argv[1:], 0 if args.status == 'passed' else 1,
                   {'visualReview': args.visual_review, 'reviewed_sha256': reviewed})
    except OSError as error:
        print(f'diagram diagnostics not saved ({type(error).__name__})', file=sys.stderr)
        sys.exit(1)
