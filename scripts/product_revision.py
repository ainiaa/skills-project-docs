"""Compare frozen product versions and invalidate declared Lifecycle dependents. 作者：Jeff.Liu"""
import argparse
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from lifecycle_record import check_record, update_record, _same_json
from product_inputs import (digest, require_current_inputs, require_requirement_subject, revision_diagram_context,
                            revision_requirement_fingerprints, scoped_diagram_item, snapshot_requirement_code,
                            validate_snapshot)


def _difference(before, after):
    return {'added': sorted(after.keys() - before.keys()), 'removed': sorted(before.keys() - after.keys()),
            'modified': sorted(key for key in before.keys() & after.keys() if before[key] != after[key]),
            'unchanged': sorted(key for key in before.keys() & after.keys() if before[key] == after[key])}


def _check_rules(snapshot):
    # File hashes prove the source is current. Only the cited rule affects scope.
    return {key: {**item, 'source': {k: v for k, v in item['source'].items() if k != 'sha256'}}
            for key, item in snapshot.get('project_checks', {}).items()}


def _diagram_impact(before, after, requirements, changed_scenarios, before_context=None, after_context=None):
    def index(snapshot):
        return {(item['source'], item['artifactRef'], item['requirement'], item.get('scenario', '')): item
                for item in snapshot.get('diagram_trace', [])}

    old, new = index(before), index(after)
    affected = []
    for key in sorted(old.keys() | new.keys()):
        item = new[key] if key in new else old[key]
        reasons = []
        prior = scoped_diagram_item(old[key], before_context or {}) if key in old else None
        current = scoped_diagram_item(new[key], after_context or {}) if key in new else None
        if prior != current:
            reasons.append('diagram_or_mapping_changed')
        if item['requirement'] in requirements:
            reasons.append('requirement_changed')
        if item.get('scenario') in changed_scenarios:
            reasons.append('scenario_changed')
        if reasons:
            affected.append({**item, 'reasons': reasons})
    return affected


def _plan(before, after, record_path, record, bindings, prepared_at, *, projection='current'):
    validate_snapshot(before)
    validate_snapshot(after)
    original_code, revised_code = map(snapshot_requirement_code, (before, after))
    if original_code and original_code != revised_code:
        raise ValueError('修订须沿用原需求编码')
    stamp = datetime.fromisoformat(prepared_at)
    if stamp.utcoffset() is None:
        raise ValueError('revision preparation timestamp requires a timezone')
    if projection == 'stored':
        requirements = (before['requirements'], after['requirements'])
    elif projection in ('legacy_markdown', 'legacy_header', 'legacy_diagrams', 'legacy_diagram_scenarios',
                        'legacy_diagram_trace', 'legacy_whole_diagram', 'legacy_scoped_diagram'):
        requirements = tuple(revision_requirement_fingerprints(snapshot, legacy_markdown=projection == 'legacy_markdown',
                                                               legacy_header=projection == 'legacy_header',
                                                               legacy_diagrams=projection == 'legacy_diagrams',
                                                               legacy_diagram_scenarios=projection == 'legacy_diagram_scenarios',
                                                               legacy_diagram_trace=projection == 'legacy_diagram_trace',
                                                               legacy_whole_diagram=projection == 'legacy_whole_diagram',
                                                               legacy_scoped_diagram=projection == 'legacy_scoped_diagram')
                             for snapshot in (before, after))
    else:
        requirements = (revision_requirement_fingerprints(before), revision_requirement_fingerprints(after))
    changes = {
        'requirements': _difference(*requirements),
        'acceptance': _difference(before['acceptance'], after['acceptance']),
    }
    project_changes = _difference(_check_rules(before), _check_rules(after))
    scope_gaps = []
    for identity in project_changes['removed'] + project_changes['modified']:
        decision = after.get('project_check_changes', {}).get(identity, {})
        new_definition = after.get('project_checks', {}).get(identity)
        if (decision.get('before') != digest(before['project_checks'][identity])
                or decision.get('after') != (digest(new_definition) if new_definition is not None else None)):
            scope_gaps.append({'id': identity, 'reason': 'project check change requires a decision bound to both definitions'})
    if 'project_checks' in before or 'project_checks' in after:
        changes['project_checks'] = project_changes
    changes['files'] = _difference(*({item['path']: item['sha256'] for item in s['files']} for s in (before, after)))
    changed = sorted({key for kind in ('added', 'removed', 'modified') for key in changes['requirements'][kind]})
    acceptance = sorted({ac for snapshot in (before, after) for ac, item in snapshot['acceptance'].items()
                         if item['requirement'] in changed})
    affected, update = [], None
    if record is not None:
        if not isinstance(record_path, str) or not Path(record_path).is_absolute() or os.path.abspath(record_path) != record_path:
            raise ValueError('Lifecycle record path must be absolute and canonical')
        checked = check_record(record)
        if not checked['valid']:
            raise ValueError('invalid Lifecycle record: ' + '; '.join(checked['errors']))
        require_requirement_subject(revised_code, record['subject_ref'])
        expected = before['requirements'].keys() | after['requirements'].keys()
        nodes = {node['id']: node for node in record['artifacts']}
        if (not isinstance(bindings, dict) or set(bindings) != expected
                or any(not isinstance(ids, list) or not ids or any(not isinstance(i, str) or i not in nodes for i in ids)
                       or len(ids) != len(set(ids)) for ids in bindings.values())):
            raise ValueError('every old/new requirement must explicitly map to existing unique artifact IDs')
        pending = {node for key in changed for node in bindings[key]}
        selected = set()
        while pending:
            selected.update(pending)
            pending = {node['id'] for node in nodes.values() if node['id'] not in selected
                       and any(ref['id'] in selected for ref in node['depends_on'])}
        affected = sorted(selected)
        if affected:
            candidate = copy.deepcopy(record)
            candidate.update(revision=record['revision'] + 1, updated_at=prepared_at)
            for node in candidate['artifacts']:
                if node['id'] in selected:
                    node.update(version=node['version'] + 1, status='pending_confirmation',
                                reason=f"product revision {before['product_version']} → {after['product_version']}",
                                recovery='Review changed requirements and dependencies; rebind versions and obtain new evidence.')
            update = {'path': record_path, 'before': record, 'candidate': candidate}
    elif record_path is not None or bindings is not None:
        raise ValueError('record and requirement bindings must be supplied together')
    result = {'schema_version': 1, 'before': before, 'after': after, 'changes': changes,
              'version_changed': before['product_version'] != after['product_version'],
              'affected_requirements': changed, 'affected_acceptance': acceptance, 'affected_artifacts': affected,
              'impact_scope': 'declared_dependencies' if record is not None else 'requirements_only',
              'record_path': record_path, 'record_before': record, 'bindings': bindings,
              'record_update': update, 'prepared_at': prepared_at,
              'business_authorization': False, 'deployment_verified': False}
    if 'project_checks' in changes:
        result.update(scope_ready=not scope_gaps, scope_gaps=scope_gaps)
    if 'diagram_trace' in before or 'diagram_trace' in after:
        changed_scenarios = {ac for kind in ('added', 'removed', 'modified') for ac in changes['acceptance'][kind]}
        scoped = projection in ('current', 'legacy_scoped_diagram')
        before_context, after_context = (
            (revision_diagram_context(snapshot, legacy_scoped_diagram=projection == 'legacy_scoped_diagram')
             for snapshot in (before, after)) if scoped else ({}, {}))
        result['affected_diagram_items'] = _diagram_impact(
            before, after, set(changed), changed_scenarios, before_context, after_context)
        if scoped:
            result['diagram_visual_review'] = sorted(
                name for name in before_context.keys() | after_context.keys()
                if sorted(before_context.get(name, {}).get('files', []))
                != sorted(after_context.get(name, {}).get('files', [])))
    return {**result, 'fingerprint': digest(result)}


def plan_revision(before, after, *, record_path=None, bindings=None):
    path = str(Path(record_path).expanduser().resolve()) if record_path is not None else None
    record = json.loads(Path(path).read_text()) if path is not None else None
    return _plan(before, after, path, record, bindings, datetime.now(timezone.utc).isoformat())


def _recalculated_legacy_report(report):
    try:
        inputs = tuple(report[key] for key in ('before', 'after', 'record_path', 'record_before', 'bindings', 'prepared_at'))
        expected = _plan(*inputs)
        if _same_json(report, expected):
            return None
        legacy = (('legacy_scoped_diagram', 'legacy_whole_diagram', 'legacy_diagram_trace')
                  if any('diagram_trace' in item for item in inputs[:2]) else ())
        for projection in (*legacy, 'stored', 'legacy_header', 'legacy_markdown', 'legacy_diagrams', 'legacy_diagram_scenarios'):
            if _same_json(report, _plan(*inputs, projection=projection)):
                return expected
        raise ValueError('revision report identity or derived impact differs')
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError('invalid revision report') from error


def validate_revision(report):
    _recalculated_legacy_report(report)
    return report


def _recorded_revision(path, current, candidate):
    if _same_json(current, candidate):
        return True
    if current['revision'] > candidate['revision']:
        history = path.with_name(f"{path.name}.rev-{candidate['revision']}.json")
        return history.is_file() and _same_json(json.loads(history.read_text()), candidate)
    return False


def _supplement_legacy_revision(report, recalculated):
    prior = report['record_update']['candidate']
    additional = set(recalculated['affected_artifacts']) - set(report['affected_artifacts'])
    if not additional:
        return prior, None
    replacements = {node['id']: node for node in recalculated['record_update']['candidate']['artifacts']
                    if node['id'] in additional}
    # Build the same candidate on every retry using the verified old revision as the base.
    candidate = {**prior, 'revision': prior['revision'] + 1,
                 'artifacts': [replacements.get(node['id'], node) for node in prior['artifacts']]}
    preview = {'type': 'legacy_revision_supplement', 'original_fingerprint': report['fingerprint'],
               'record_path': report['record_path'], 'record_revision': prior['revision'],
               'affected_requirements': sorted(set(recalculated['affected_requirements']) - set(report['affected_requirements'])),
               'affected_acceptance': sorted(set(recalculated['affected_acceptance']) - set(report['affected_acceptance'])),
               'affected_artifacts': sorted(additional)}
    return candidate, {**preview, 'fingerprint': digest([preview, prior, candidate])}


def revision_supplement(report):
    recalculated = _recalculated_legacy_report(report)
    if recalculated is not None and report['record_update'] is not None:
        return _supplement_legacy_revision(report, recalculated)[1]
    return None


def apply_impact(report, *, expected_supplement=None):
    recalculated = _recalculated_legacy_report(report)
    if not report.get('scope_ready', True):
        raise ValueError('project scope has unresolved changes')
    require_current_inputs(report['after'])
    update = report['record_update']
    if update is None:
        if recalculated is not None:
            raise ValueError('legacy revision has no recorded update; prepare a new report before applying')
        return {'status': 'not_needed', 'affected_artifacts': report['affected_artifacts']}
    path = Path(update['path'])
    if path.resolve() != path:
        raise ValueError('Lifecycle record location changed to a symlink')
    current = json.loads(path.read_text())
    if not check_record(current)['valid']:
        raise ValueError('current Lifecycle record is invalid')
    if any(current[key] != update['before'][key] for key in ('project_ref', 'subject_ref')):
        raise ValueError('Lifecycle record identity changed since revision preparation')
    before, candidate = update['before'], update['candidate']
    supplement = None
    if recalculated is not None:
        before = candidate
        if not _recorded_revision(path, current, before):
            raise ValueError('legacy revision was not applied to this record; prepare a new report before applying')
        candidate, supplement = _supplement_legacy_revision(report, recalculated)
    if _recorded_revision(path, current, candidate):
        return {'status': 'resumed', 'path': str(path)}
    if not _same_json(current, before):
        raise ValueError('Lifecycle record changed since revision preparation')
    if supplement and expected_supplement != supplement['fingerprint']:
        raise ValueError('legacy revision supplement requires its preview fingerprint; inspect the saved report first')
    update_record(path, candidate, before['revision'])
    require_current_inputs(report['after'])
    result = {'status': 'applied', 'path': str(path)}
    if supplement:
        result['affected_artifacts'] = supplement['affected_artifacts']
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('before', 'after', 'record', 'bindings', 'report', 'expected-impact'):
        parser.add_argument('--' + name)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        supplement = None
        if args.report:
            if args.before or args.after or args.record or args.bindings:
                raise ValueError('saved report cannot be combined with new revision inputs')
            report = json.loads(Path(args.report).read_text())
            supplement = revision_supplement(report)
        else:
            if not args.before or not args.after or args.apply or args.expected_impact:
                raise ValueError('supply --before and --after to prepare; use saved --report to apply')
            snapshots = [json.loads(Path(path).read_text()) for path in (args.before, args.after)]
            if any(not isinstance(value, dict) for value in snapshots):
                raise ValueError('before and after snapshots must be JSON objects')
            before, after = [value.get('input_snapshot', value) for value in snapshots]
            bindings = json.loads(Path(args.bindings).read_text()) if args.bindings else None
            report = plan_revision(before, after, record_path=args.record, bindings=bindings)
        preview = supplement or report
        if args.apply and args.expected_impact != preview['fingerprint']:
            raise ValueError('application requires the unchanged revision fingerprint')
        result = apply_impact(report, expected_supplement=args.expected_impact) if args.apply else preview
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ValueError, OSError, KeyError, TypeError) as error:
        print(json.dumps({'valid': False, 'applied': False, 'error': str(error)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
