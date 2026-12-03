"""Freeze selected product inputs and verify their offline semantic identity. Jeff.Liu"""
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
import re
from urllib.parse import quote, unquote, urlsplit

from diagram_render_receipt import validate_render_binding
from validate_product_doc import (DECLARATION, DELIVERY_ID, PROJECT_CHECK_LOCATION, ROLE_MANIFEST, approval_content,
                                  document_contract, document_header, document_header_lines, document_metadata,
                                  document_requirement_code, field, historical_confirmations, is_role_prd,
                                  markdown_headings, markdown_tokens, project_check_blocks, prose, role_declarations,
                                  role_field, strict_json_loads)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _resource_path(source, reference, root, attachments):
    target = urlsplit(reference)
    if target.scheme == 'data' or not target.scheme and not target.netloc and not target.path:
        return None
    if reference in attachments:
        return attachments[reference]
    if target.scheme or target.netloc:
        raise ValueError(f'resource requires an explicit local snapshot: {reference}')
    path = Path(os.path.abspath(Path(source).parent / unquote(target.path)))
    if not path.is_relative_to(root):
        raise ValueError(f'input outside PRD directory requires an explicit snapshot: {reference}')
    return str(path)


def _rule_meaning(rule, requirement):
    tokens = markdown_tokens(rule)
    opaque = {line for token in tokens if token.type in {'fence', 'code_block', 'html_block'} and token.map
              for line in range(*token.map)}
    lines = rule.splitlines(keepends=True)
    boundary = next((token.map[0] for token in tokens if token.type == 'heading_open'
                     and token.level == 0 and token.tag == 'h4'), len(lines))
    metadata = {'状态': requirement['status'], '确认记录': requirement['confirmation']}
    result = []
    for number, line in enumerate(lines):
        match = re.fullmatch(r'(状态|确认记录)：[ \t]*(.*)', line.rstrip('\r\n'))
        if number < boundary and number not in opaque and match and metadata.get(match[1]) == match[2].strip():
            metadata.pop(match[1])
        else:
            result.append(line)
    return ''.join(result)


def _role_requirement_content(text, scope, scenarios, *, legacy_markdown=False, legacy_header=False):
    tokens = markdown_tokens(text)
    lines = text.splitlines()
    headings = markdown_headings(tokens)
    if legacy_markdown:
        headings = [(token.map[0], int(token.tag[1:]), tokens[index + 1].content)
                    for index, token in enumerate(tokens) if token.type == 'heading_open' and token.level == 0]
    if legacy_markdown or legacy_header:
        first_section = next((line for line, level, _ in headings if level >= 2), len(lines))
        metadata = {line for token in tokens if token.type == 'blockquote_open' and token.level == 0
                    and token.map[0] < first_section for line in range(*token.map)
                    if lines[line].lstrip().startswith('>') and re.match(
                        r'^ {0,3}>[ \t]*(?:需求编码|产品版本|状态|角色|功能需求)[：:]',
                        lines[line] if legacy_markdown else prose(lines[line])[0])}
    else:
        metadata = document_header_lines(text, ('需求编码', '产品版本', '状态', '角色', '功能需求'))
    markers = re.compile(r'(?m)^规则[ \t]+(FR-[0-9]+)[：:]')
    sections, common, ancestry = {fr: [] for fr in scope}, [], []
    boundaries = [(0, 0, ''), *headings, (len(lines), 0, '')]
    for (start, depth, title), (end, _, _) in zip(boundaries, boundaries[1:]):
        chunk_lines = [line for index, line in enumerate(lines[start:end], start) if index not in metadata]
        chunk = '\n'.join(chunk_lines).strip('\n')
        if not chunk:
            continue
        while ancestry and ancestry[-1][0] >= depth:
            ancestry.pop()
        anchor = re.match(r'^((?:FR|AC)-[0-9]+)(?:\s|$)', title)
        owner = scenarios.get(anchor[1], anchor[1]) if anchor else None
        declared = set(markers.findall(prose(chunk)[0])) & scope
        if owner not in scope:
            if len(declared) == 1:
                owner = next(iter(declared))
            elif ancestry and not declared:
                owner = ancestry[-1][1]
            else:
                owner = None
        if owner in scope:
            sections[owner].append(chunk)
            ancestry.append((depth, owner))
        else:
            shared_lines = []
            for line in chunk_lines:
                match = markers.match(line) if len(declared) > 1 else None
                if match and match[1] in declared:
                    sections[match[1]].append(line)
                else:
                    shared_lines.append(line)
            common.append('\n'.join(shared_lines).strip('\n'))
    return {fr: (common, chunks) for fr, chunks in sections.items()}


def _project_checks(documents, files, prd, tracking):
    """Project indexes live in the existing formal inputs, never in review results."""
    from lifecycle_quality import STAGE_CHECKS
    blocks, clean = [], {}
    for path in (prd, tracking):
        if path is None:
            continue
        text = documents[path]
        lines = text.splitlines(keepends=True)
        for token in project_check_blocks(text):
            blocks.append(json.loads(token.content))
            start, end = token.map
            lines[start:end] = [''] * (end - start)
        clean[path] = ''.join(lines)
    if not blocks:
        return {}, {}, clean
    if len(blocks) != 1 or not isinstance(blocks[0], dict) or set(blocks[0]) != {'items', 'changes'}:
        raise ValueError('one project-checks object with items and changes is required')
    index = blocks[0]
    if not all(isinstance(index[key], list) for key in ('items', 'changes')):
        raise ValueError('project-checks items and changes must be arrays')

    def source(value):
        if (not isinstance(value, dict) or set(value) != {'path', 'sha256', 'quote'}
                or not isinstance(value['path'], str) or not value['path'].strip()):
            raise ValueError('project check source requires path, sha256 and quote')
        path = _resource_path(prd, value['path'], Path(prd).parent, {})
        if (path not in files or value['sha256'] != files[path] or path not in documents
                or not isinstance(value['quote'], str) or not value['quote'].strip()
                or value['quote'] not in documents[path]):
            raise ValueError('project check source must quote a frozen Markdown input')
        return {**value, 'path': path}

    items, changes = {}, {}
    for item in index['items']:
        if not isinstance(item, dict) or set(item) != {'id', 'stage', 'check', 'required', 'method', 'requirements', 'source'}:
            raise ValueError('invalid project check definition')
        identity = item['id']
        if (not isinstance(identity, str) or not re.fullmatch(r'PROJECT-[A-Za-z0-9][A-Za-z0-9._-]{0,119}', identity)
                or identity in items or not isinstance(item['stage'], str) or item['stage'] not in STAGE_CHECKS
                or item['check'] not in STAGE_CHECKS[item['stage']] or type(item['required']) is not bool
                or item['method'] not in ('review', 'test')):
            raise ValueError('invalid or duplicate project check identity or method')
        links = item['requirements']
        if (not isinstance(links, list) or not links or any(not isinstance(key, str) for key in links)
                or len(links) != len(set(links))):
            raise ValueError('project check must bind existing unique requirements')
        items[identity] = {**item, 'source': source(item['source'])}
    for item in index['changes']:
        if (not isinstance(item, dict) or set(item) != {'id', 'reason', 'source', 'before', 'after'}
                or not isinstance(item['id'], str) or item['id'] in changes
                or not isinstance(item['reason'], str) or not item['reason'].strip()
                or not isinstance(item['before'], str) or not re.fullmatch('[a-f0-9]{64}', item['before'])
                or item['after'] is not None and (not isinstance(item['after'], str)
                                                or not re.fullmatch('[a-f0-9]{64}', item['after']))):
            raise ValueError('invalid project check change decision')
        changes[item['id']] = {**item, 'source': source(item['source'])}
    return items, changes, clean


def _bundle_inventory(path, text):
    from product_bundle import parse_bundle_manifest

    manifest = parse_bundle_manifest(text)
    artifacts = manifest['artifacts']
    if (not artifacts.get('rolePrds') or 'tracking' in artifacts
            or not DELIVERY_ID.fullmatch(manifest['requirementCode'])):
        raise ValueError('formal role input requires a Product Bundle with a 需求编码')
    root = Path(path).parent

    def local(name):
        target = Path(os.path.abspath(root / name))
        if Path(name).is_absolute() or not target.is_relative_to(root):
            raise ValueError('bundle artifact is outside the delivery directory')
        return str(target)

    declared = {}

    def collect(item):
        if isinstance(item, list):
            for entry in item:
                collect(entry)
        elif isinstance(item, dict):
            if set(item) == {'path', 'sha256'}:
                key, sha = local(item['path']), item['sha256']
                if key in declared and declared[key] != sha:
                    raise ValueError('bundle artifact is declared with different hashes')
                declared[key] = sha
            else:
                for entry in item.values():
                    collect(entry)

    collect(artifacts)
    collect(manifest.get('diagrams', []))
    primary = local(artifacts['prd']['path'])
    roles = [local(item['path']) for item in artifacts['rolePrds']]
    handoff = artifacts.get('handoff', {})
    handoff_docs = [local(handoff[kind]['path']) for kind in ('design', 'acceptance') if kind in handoff]
    browser = local(manifest['browser']) if 'prototype' in artifacts else None
    return manifest, primary, roles, handoff_docs, declared, browser


def _bundle_baselines(manifest, root):
    from product_bundle import baseline_groups
    return [tuple(str(Path(os.path.abspath(root / item['path']))) for item in group)
            for group in baseline_groups(manifest['artifacts'])]


def _diagram_source_text_paths(manifest, root):
    return {str(Path(os.path.abspath(root / diagram['source']['path'])))
            for diagram in manifest.get('diagrams', []) if 'trace' in diagram
            or ('renderReceipt' in diagram and Path(diagram['source']['path']).suffix == '.drawio')}


def _diagram_receipt_path(diagram, root):
    return str(Path(os.path.abspath(root / diagram['renderReceipt']['path'])))


def _diagram_files(diagram):
    return [(Path(os.path.normpath(item['path'])).as_posix(), item['sha256'])
            for item in (diagram['source'], *diagram['exports'])]


def _diagram_context(manifest, documents, root, *, legacy_scoped_diagram=False):
    """Project complete, unambiguous traces without treating page geometry as business content."""
    from drawio_quality import drawio_material, drawio_visible_cells, read_drawio_pages

    visual_styles = {
        'align', 'verticalAlign', 'fontSize', 'fontFamily', 'fontColor', 'fontStyle',
        'labelBackgroundColor', 'labelBorderColor', 'spacing', 'spacingTop', 'spacingBottom',
        'spacingLeft', 'spacingRight', 'whiteSpace', 'bendable', 'movable', 'resizable',
        'entryX', 'entryY', 'exitX', 'exitY', 'edgeStyle', 'rotation',
    }
    visual_page = {'dx', 'dy', 'grid', 'gridSize', 'guides', 'pageWidth', 'pageHeight', 'pageScale'}

    def meaning(element):
        attrs = dict(element.attrib)
        if 'style' in attrs:
            tokens = [token for token in attrs['style'].split(';') if token]
            keys = {token.split('=', 1)[0] for token in tokens if '=' in token and not token.startswith('=')}
            if not legacy_scoped_diagram and len(keys) == len(tokens):
                tokens.sort()
            tokens = [token for token in tokens if token.partition('=')[0] not in visual_styles]
            if tokens:
                attrs['style'] = ';'.join(tokens)
            else:
                del attrs['style']
        return [element.tag, attrs, (element.text or '').strip(),
                [meaning(child) for child in element if child.tag != 'mxGeometry']]

    diagrams = manifest.get('diagrams', [])
    occurrences = Counter(name for diagram in diagrams for name, _ in _diagram_files(diagram))
    contexts = {}
    for diagram in diagrams:
        if 'trace' not in diagram or {item['requirement'] for item in diagram['trace']} != set(diagram['requirements']):
            continue
        files = _diagram_files(diagram)
        if any(occurrences[name] != 1 for name, _ in files):
            continue
        source = files[0][0]
        pages = read_drawio_pages(documents[str(root / source)].encode())
        visible_cells = [page.cells if legacy_scoped_diagram else drawio_visible_cells(page) for page in pages]
        if any(cell.get('placeholders') == '1' or (cell.get('edge') == '1' and not (
                cell.get('source') and cell.get('target'))) for visible in visible_cells for cell in visible.values()):
            continue
        material = drawio_material(pages, flow_only=True)
        cells, shared = {}, []
        for page, visible in zip(pages, visible_cells):
            context = [page.id, page.name, {key: value for key, value in page.settings.items() if key not in visual_page}]
            for ident, cell in page.cells.items():
                ref = (f'cell:{ident}' if len(pages) == 1 else
                       f'page:{quote(page.id, safe="")}:cell:{quote(ident, safe="")}')
                if ref in material:
                    cells[ref] = digest(meaning(cell)) if ident in visible else digest(['hidden', ref])
                elif ident in visible:
                    context.append(meaning(cell))
            shared.append(context)
        contexts[source] = {'cells': cells, 'shared': digest(shared), 'files': files}
    return contexts


def revision_diagram_context(snapshot, *, legacy_scoped_diagram=False):
    bundle = snapshot.get('bundle')
    if not bundle or not snapshot.get('diagram_trace'):
        return {}
    return _diagram_context(json.loads(bundle['text']), snapshot['documents'], Path(bundle['path']).parent,
                            legacy_scoped_diagram=legacy_scoped_diagram)


def scoped_diagram_item(item, contexts):
    context = contexts.get(item['source'])
    return ({**item, 'artifactSha256': context['cells'][item['artifactRef']]} if context else item)


def _describe(base, *, manual_handoff=False, include_handoff=False, include_diagrams=False,
              legacy_markdown=False, legacy_header=False, legacy_diagram_scenarios=False, legacy_diagram_trace=False,
              legacy_whole_diagram=False, legacy_scoped_diagram=False):
    if type(base['schema_version']) is not int or base['schema_version'] != 1:
        raise ValueError('unsupported input snapshot')
    prd, tracking, attachments = base['prd'], base['tracking'], base['attachments']
    if (not isinstance(prd, str) or not Path(prd).is_absolute()
            or tracking is not None and (not isinstance(tracking, str) or Path(tracking).parent != Path(prd).parent or tracking == prd)):
        raise ValueError('invalid formal document paths')
    if not isinstance(attachments, dict) or any(not isinstance(k, str) or not k or not isinstance(v, str)
                                               or not Path(v).is_absolute() for k, v in attachments.items()):
        raise ValueError('attachments must map references to explicit local files')
    files = {}
    for item in base['files']:
        if (not isinstance(item, dict) or set(item) != {'path', 'sha256'} or not isinstance(item['path'], str)
                or not Path(item['path']).is_absolute() or not isinstance(item['sha256'], str)
                or not re.fullmatch('[a-f0-9]{64}', item['sha256']) or item['path'] in files):
            raise ValueError('invalid or duplicate frozen file')
        files[item['path']] = item['sha256']
    documents = base['documents']
    if not isinstance(documents, dict) or prd not in documents or tracking and tracking not in documents:
        raise ValueError('formal input text is missing')
    for path, text in documents.items():
        if not isinstance(text, str) or files.get(path) != hashlib.sha256(text.encode()).hexdigest():
            raise ValueError('stored document bytes do not match frozen input')
    if any(path not in files for path in attachments.values()):
        raise ValueError('attachment is not frozen')
    bundle = base.get('bundle')
    scoped_paths, bundle_paths, baselines, diagrams, trace_paths = [], set(), [], {}, set()
    receipt_paths, dependencies_by_diagram = set(), {}
    resource_root = Path(prd).parent
    if bundle is not None:
        if (set(bundle) != {'path', 'text'} or not Path(bundle['path']).is_absolute()
                or tracking is not None
                or files.get(bundle['path']) != hashlib.sha256(bundle['text'].encode()).hexdigest()):
            raise ValueError('invalid frozen role bundle')
        manifest, primary, roles, handoff_docs, declared, browser = _bundle_inventory(bundle['path'], bundle['text'])
        scoped_paths = roles + handoff_docs if include_handoff else roles
        if primary != prd or any(files.get(path) != sha for path, sha in declared.items()):
            raise ValueError('frozen files must match declared bundle artifacts')
        resource_root = Path(bundle['path']).parent
        trace_paths = _diagram_source_text_paths(manifest, resource_root)
        for diagram in manifest.get('diagrams', []):
            if 'renderReceipt' in diagram:
                path = _diagram_receipt_path(diagram, resource_root)
                if path not in documents:
                    raise ValueError('frozen diagram render receipt is missing')
                source_path = str(Path(os.path.abspath(resource_root / diagram['source']['path'])))
                drawio_source = documents.get(source_path) if Path(source_path).suffix == '.drawio' else None
                dependencies = validate_render_binding(
                    documents[path], diagram,
                    drawio_source=drawio_source.encode() if drawio_source is not None else None,
                    dependency_digest=lambda name: files.get(str(resource_root / name)), load_json=strict_json_loads)
                if dependencies:
                    dependencies_by_diagram[source_path] = dependencies
                    declared.update({str(resource_root / name): sha for name, sha in dependencies.items()})
                receipt_paths.add(path)
        baselines = _bundle_baselines(manifest, resource_root)
        for path in roles + handoff_docs:
            if project_check_blocks(documents[path]):
                raise ValueError(f'{Path(path).name}：{PROJECT_CHECK_LOCATION}')
        bundle_paths = {bundle['path'], *declared, *([browser] if browser else [])}
    baseline_files = {path for group in baselines for path in group}
    expected_documents = {path for path in files if path in {prd, tracking} | baseline_files
                          or Path(path).suffix.lower() in {'.md', '.markdown'}}
    if set(documents) != expected_documents | trace_paths | receipt_paths:
        raise ValueError('frozen Markdown, traced diagrams and render receipts must retain their original text')
    previous, baseline_errors = historical_confirmations(
        baselines, role_code=manifest['requirementCode'] if bundle is not None else None,
        read_text=lambda path: documents[str(path)])
    if baseline_errors:
        raise ValueError('; '.join(baseline_errors))
    edges = []
    for source in sorted(expected_documents):
        text = documents[source]
        for ref in prose(text, omit_web_reading=manual_handoff and source == prd)[1]:
            path = _resource_path(source, ref, resource_root, attachments)
            if path is not None:
                if path not in files:
                    raise ValueError(f'referenced input was not frozen: {ref}')
                edges.append({'source': source, 'reference': ref, 'path': path})
    pending = {prd, *([tracking] if tracking else []), *attachments.values(), *bundle_paths}
    reachable = set()
    while pending:
        source = pending.pop()
        if source not in reachable:
            reachable.add(source)
            pending.update(edge['path'] for edge in edges if edge['source'] == source)
    if reachable != files.keys():
        raise ValueError('snapshot contains inputs outside the selected reference closure')
    main = documents[prd]
    companion = documents[tracking] if tracking else None
    main_prose, resources = prose(main)
    companion_prose, companion_resources = prose(companion) if companion is not None else ("", [])
    header = document_header(main_prose) if bundle is not None else document_metadata(main_prose)
    code = document_requirement_code(main_prose, companion_prose)
    if bundle is None and (is_role_prd(main_prose) or is_role_prd(companion_prose)):
        raise ValueError("角色 PRD 组须使用 Product Bundle 校验完整交付物")
    if bundle is not None and (not ROLE_MANIFEST.search(header)
            or code != manifest['requirementCode']
            or role_field(header, '产品版本', quoted=True) != manifest['version']):
        raise ValueError('frozen role bundle identity differs from its tracing baseline')
    version = field(header, '产品版本', quoted=True)
    titles = re.findall(r'(?m)^#[ \t]+([^\n]*)$', main_prose)
    if len(titles) != 1 or not titles[0].strip() or not version or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('main document must declare its own title and product version')
    if field(header, '状态', quoted=True) != '已确认':
        raise ValueError('formal PRD must be confirmed')
    resources = resources + companion_resources
    internal = [e['reference'] for e in edges if e['source'] in {prd, tracking} and e['path'] in {prd, tracking}]
    if tracking:
        if (field(document_metadata(companion_prose, tracking=True), '追踪版本', quoted=True) != version
                or not any(e['source'] == prd and e['path'] == tracking for e in edges)):
            raise ValueError('tracking version or main document link differs')
        parsed = (main_prose + '\n\n## 文档边界\n\n' + companion_prose, resources)
    else:
        parsed = None
    project_checks, project_changes, clean = _project_checks(documents, files, prd, tracking)
    meaning = approval_content(clean[prd], clean.get(tracking), internal,
                               legacy_header=legacy_header or legacy_markdown)
    confirmation_meaning = meaning
    if baselines and (clean[prd] != main or clean.get(tracking) != companion or legacy_header or legacy_markdown):
        # History uses the original documents, including project-check metadata.
        confirmation_meaning = approval_content(main, companion, internal)
    errors, version, requirements, scenarios, _ = document_contract(
        main + ('\n\n' + companion if companion is not None else ''), previous, parsed=parsed, meaning=confirmation_meaning,
        confirmation_resources=[ref for ref in resources if ref not in internal])
    if errors:
        raise ValueError('; '.join(errors))
    if any(set(item['requirements']) - requirements.keys() for item in project_checks.values()):
        raise ValueError('project check must bind existing requirements')
    diagram_trace = []
    if bundle is not None and trace_paths:
        from product_bundle import check_diagram_trace
        formal_text = {Path(path).relative_to(resource_root).as_posix(): documents[path] for path in [prd, *roles]}
        for diagram in manifest['diagrams']:
            if 'trace' in diagram:
                path = Path(os.path.abspath(resource_root / diagram['source']['path']))
                name = path.relative_to(resource_root).as_posix()
                diagram_trace.extend({'source': name, **item} for item in
                                     check_diagram_trace(documents[str(path)].encode(), diagram, formal_text, scenarios))
    trace_by_requirement = {}
    contexts = (_diagram_context(manifest, documents, resource_root, legacy_scoped_diagram=legacy_scoped_diagram)
                if include_diagrams and diagram_trace
                and not (legacy_whole_diagram or legacy_diagram_trace or legacy_diagram_scenarios) else {})
    scoped_diagram_paths = {str(resource_root / name) for context in contexts.values() for name, _ in context['files']}
    if include_diagrams and not legacy_diagram_trace:
        for item in diagram_trace:
            trace_by_requirement.setdefault(item['requirement'], []).append(digest(scoped_diagram_item(item, contexts)))
    if include_diagrams:
        for diagram in manifest.get('diagrams', []):
            references = _diagram_files(diagram)
            dependencies = dependencies_by_diagram.get(str(resource_root / references[0][0]), {})
            references.extend(dependencies.items())
            if context := contexts.get(references[0][0]):
                references = [(references[0][0], context['shared']), *((name, '') for name, _ in references[1:])]
            if not legacy_diagram_scenarios:
                references = [references[0], *sorted(references[1:])]
            for owner in diagram['requirements']:
                linked = diagram['scenarios']
                if not legacy_diagram_scenarios:
                    linked = sorted(ac for ac in linked if scenarios[ac] == owner)
                diagrams.setdefault(owner, []).append((references, linked))
    docs_by_requirement, scoped_content, scoped_links = {}, {}, {}
    for path in scoped_paths:
        body = prose(documents[path])[0]
        scope = set(role_field(document_header(body), '功能需求', quoted=True).split())
        scope.update(scenarios[ac] for ac in role_declarations(body, '###', 'AC', []) if ac in scenarios)
        scoped_content[path] = _role_requirement_content(documents[path], scope, scenarios,
                                                         legacy_markdown=legacy_markdown, legacy_header=legacy_header)
        projections = {fr: set(prose('\n\n'.join(common + sections))[1])
                       for fr, (common, sections) in scoped_content[path].items()}
        unresolved = {edge['reference'] for edge in edges if edge['source'] == path} - set().union(*projections.values())
        scoped_links[path] = {fr: links | unresolved for fr, links in projections.items()}
        for identifier in scope:
            docs_by_requirement.setdefault(identifier, set()).add(path)
    owners, fingerprints = {}, {}
    explicit_shared = set(attachments.values()) - {e['path'] for e in edges}
    for identifier in requirements:
        rule, sources, shared, refs = meaning[identifier]
        pending = explicit_shared | docs_by_requirement.get(identifier, set())
        for ref in refs:
            pending.update(e['path'] for e in edges if e['source'] in {prd, tracking} and e['reference'] == ref)
        selected = set()
        while pending:
            path = pending.pop()
            if path in selected or path in {prd, tracking}:
                continue
            if path in scoped_content and identifier not in scoped_content[path]:
                continue
            selected.add(path)
            pending.update(e['path'] for e in edges if e['source'] == path
                           and (path not in scoped_links or e['reference'] in scoped_links[path][identifier]))
        owners[identifier] = sorted(selected)
        normalized_rule = _rule_meaning(rule, requirements[identifier])
        inputs = []
        for path in sorted(selected):
            name = Path(path)
            key = name.relative_to(resource_root).as_posix() if bundle is not None and name.is_relative_to(resource_root) else path
            value = (digest(scoped_content[path][identifier]) if path in scoped_content else
                     '' if path in scoped_diagram_paths and path not in explicit_shared else files[path])
            inputs.append((key, value))
        fingerprints[identifier] = digest([normalized_rule, sources, shared, inputs])
        scoped = [item for item in project_checks.values() if identifier in item['requirements']]
        if scoped:
            fingerprints[identifier] = digest([fingerprints[identifier], scoped])
        if identifier in diagrams:
            fingerprints[identifier] = digest([fingerprints[identifier], sorted(diagrams[identifier])])
        if identifier in trace_by_requirement:
            fingerprints[identifier] = digest([fingerprints[identifier], sorted(trace_by_requirement[identifier])])
    acceptance = {}
    for source in (main, companion):
        if source is None:
            continue
        lines = source.splitlines()
        headings = markdown_headings(markdown_tokens(source))
        for index, (start, level, title) in enumerate(headings):
            match = DECLARATION.fullmatch(f'#### {title}') if level == 4 else None
            if match and match[2].startswith('AC-'):
                end = next((line for line, depth, _ in headings[index + 1:] if depth <= 4), len(lines))
                ac = match[2]
                acceptance[ac] = {'requirement': scenarios[ac], 'fingerprint': digest('\n'.join(lines[start:end]))}
    if set(acceptance) != set(scenarios):
        raise ValueError('acceptance source positions are unavailable')
    result = {**base, 'product_version': version, 'requirements': fingerprints, 'acceptance': acceptance,
              'resources': edges, 'inputs_by_requirement': owners}
    if bundle is not None:
        result['requirement_code'] = manifest['requirementCode']
    if diagram_trace:
        result['diagram_trace'] = diagram_trace
    if project_checks or project_changes:
        result.update(project_checks=project_checks, project_check_changes=project_changes)
    return {**result, 'fingerprint': digest(result)}


def freeze_inputs(prd=None, *, tracking=None, attachments=None, manual_handoff=False, bundle=None):
    prd = str(Path(prd).expanduser().resolve()) if prd is not None else None
    tracking = str(Path(tracking).expanduser().resolve()) if tracking is not None else None
    bundle_snapshot, bundle_paths, baseline_files, trace_paths = None, [], set(), set()
    if bundle is not None:
        from product_bundle import check_details

        if tracking is not None:
            raise ValueError('choose a role bundle or legacy tracking file')
        path = Path(bundle).expanduser().resolve()
        text = path.read_bytes().decode('utf-8')
        manifest, primary, _, _, declared, browser = _bundle_inventory(path, text)
        baseline_files = {name for group in _bundle_baselines(manifest, path.parent) for name in group}
        trace_paths = _diagram_source_text_paths(manifest, path.parent)
        trace_paths.update(_diagram_receipt_path(diagram, path.parent)
                           for diagram in manifest.get('diagrams', []) if 'renderReceipt' in diagram)
        if prd is not None and prd != primary:
            raise ValueError('formal PRD path differs from the bundle tracing baseline')
        prd = primary
        checked = check_details(path, require_observations=True)
        role_check = checked['rolePrdCheck']
        if role_check['requiresHumanConfirmation'] or role_check['implementationUnverified']:
            raise ValueError('角色 PRD 的既有实现有差异或待核实，需先人工确认')
        bundle_snapshot = {'path': str(path), 'text': text}
        bundle_paths = [str(path), *declared, *([browser] if browser else []),
                        *(str(path.parent / name) for name in checked.get('diagramDependencies', {}))]
    if prd is None:
        raise ValueError('formal PRD or role bundle is required')
    resource_root = Path(bundle_snapshot['path']).parent if bundle_snapshot else Path(prd).parent
    if attachments is not None and not isinstance(attachments, dict):
        raise ValueError('attachments must be a reference-to-file mapping')
    mapped = {}
    for ref, value in (attachments or {}).items():
        if not isinstance(ref, str) or not ref or not isinstance(value, (str, Path)):
            raise ValueError('attachment reference and path must be nonempty')
        mapped[ref] = str((Path(prd).parent / Path(value).expanduser()).resolve())
    files, documents = {}, {}
    pending = [prd, *([tracking] if tracking else []), *mapped.values(), *bundle_paths]
    while pending:
        name = pending.pop()
        if name in files:
            continue
        path = Path(name)
        if path.resolve() != path or not path.is_file():
            raise ValueError(f'input is missing or is an undeclared symlink: {name}')
        data = path.read_bytes()
        files[name] = hashlib.sha256(data).hexdigest()
        if name in trace_paths:
            documents[name] = data.decode('utf-8')
        elif name in {prd, tracking} | baseline_files or path.suffix.lower() in {'.md', '.markdown'}:
            text = data.decode('utf-8')
            documents[name] = text
            for ref in prose(text, omit_web_reading=manual_handoff and name == prd)[1]:
                linked = _resource_path(name, ref, resource_root, mapped)
                if linked is not None:
                    pending.append(linked)
    base = {'schema_version': 1, 'prd': prd, 'tracking': tracking, 'attachments': mapped,
            'files': [{'path': p, 'sha256': files[p]} for p in sorted(files)], 'documents': documents}
    if bundle_snapshot is not None:
        base['bundle'] = bundle_snapshot
    snapshot = _describe(base, manual_handoff=manual_handoff)
    require_current_inputs(snapshot, manual_handoff=manual_handoff)
    return snapshot


def _snapshot_base(snapshot):
    keys = ('schema_version', 'prd', 'tracking', 'attachments', 'files', 'documents')
    if 'bundle' in snapshot:
        keys += ('bundle',)
    return {key: snapshot[key] for key in keys}


def validate_snapshot(snapshot, *, manual_handoff=False):
    from lifecycle_record import _same_json

    try:
        base = _snapshot_base(snapshot)
        expected = _describe(base, manual_handoff=manual_handoff)
        if not _same_json(snapshot, expected):
            older = _describe(base, manual_handoff=manual_handoff, legacy_header=True)
            if not _same_json(snapshot, older) and not (
                    'bundle' in base and _same_json(snapshot, _describe(base, manual_handoff=manual_handoff,
                                                                       legacy_markdown=True))):
                raise ValueError('input snapshot identity or semantic projection differs')
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError('invalid input snapshot') from error
    return snapshot


def same_frozen_inputs(left, right):
    """Accept different validated projections of the exact same frozen source inputs."""
    from lifecycle_record import _same_json

    if not isinstance(left, dict) or not isinstance(right, dict):
        return False
    if _same_json(left, right):
        return True
    validate_snapshot(left)
    validate_snapshot(right)
    return _same_json(_snapshot_base(left), _snapshot_base(right))


def revision_requirement_fingerprints(snapshot, *, legacy_markdown=False, legacy_header=False, legacy_diagrams=False,
                                      legacy_diagram_scenarios=False, legacy_diagram_trace=False,
                                      legacy_whole_diagram=False, legacy_scoped_diagram=False):
    """Include handoff documents for revision comparison while preserving saved snapshot identity."""
    if bundle := snapshot.get('bundle'):
        _, _, _, handoff_docs, _, _ = _bundle_inventory(bundle['path'], bundle['text'])
        if handoff_docs or not legacy_markdown:
            return _describe(_snapshot_base(snapshot), include_handoff=True,
                             include_diagrams=not (legacy_diagrams or legacy_markdown or legacy_header),
                             legacy_diagram_scenarios=legacy_diagram_scenarios,
                             legacy_diagram_trace=legacy_diagram_trace,
                             legacy_whole_diagram=legacy_whole_diagram,
                             legacy_scoped_diagram=legacy_scoped_diagram,
                             legacy_markdown=legacy_markdown, legacy_header=legacy_header)['requirements']
    return snapshot['requirements']


def snapshot_prd_paths(snapshot):
    paths = {path for path in (snapshot['prd'], snapshot['tracking']) if path}
    if bundle := snapshot.get('bundle'):
        _, _, roles, _, _, _ = _bundle_inventory(bundle['path'], bundle['text'])
        paths.update(roles)
    return paths


def snapshot_requirement_code(snapshot):
    """Read the code after the caller validates the snapshot."""
    if 'requirement_code' in snapshot:
        return snapshot['requirement_code']
    documents = snapshot['documents']
    return document_requirement_code(*(prose(documents[path])[0] for path in (snapshot['prd'], snapshot['tracking']) if path))


def require_requirement_subject(requirement_code, subject_ref):
    if requirement_code and requirement_code != subject_ref:
        raise ValueError('Lifecycle 记录的 subject_ref 须与需求编码一致')


def require_current_inputs(snapshot, *, manual_handoff=False):
    validate_snapshot(snapshot, manual_handoff=manual_handoff)
    for item in snapshot['files']:
        path = Path(item['path'])
        if path.resolve() != path or hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
            raise ValueError(f'frozen input changed: {path}')


def input_references(snapshot):
    validate_snapshot(snapshot)
    return [{'reference': item['path'], 'status': 'read', 'content_fingerprint': item['sha256']}
            for item in snapshot['files']]
