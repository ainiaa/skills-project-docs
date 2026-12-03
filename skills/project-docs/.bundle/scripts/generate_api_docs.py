#!/usr/bin/env python3
"""Discover Java/Python APIs and coordinate adapters and document renderers."""
import argparse
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import unicodedata
from contextlib import ExitStack, contextmanager
from itertools import chain
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from api_document_ir import ApiDocument, Endpoint, EnumBinding, EnumOption, Field, ResponseCode, Schema, TypeRef
from discovery import CLASS_KINDS, METHOD_KINDS, SymbolLocation, select_engine
from python_fastapi_adapter import python_files, scan_python_document
from python_runtime import require_python

# Keep historical Python imports available alongside the unchanged CLI.
from api_document_ir import SCALAR_TYPES, simple_type, _nested_ref, _leaf_ref
from java_spring_adapter import (
    parse_classes,
    referenced_types,
    parse_class_from_jar,
    merge_jar_schemas,
    gradle_modules,
    gradle_build_file,
    gradle_project_root,
    gradle_settings_file,
    resolved_gradle_source_roots,
    resolved_gradle_jars,
    package_root,
    scanner_output_dir,
    scan_java_document,
    merge_jar_classes,
    parse_endpoints,
)
from api_document_renderers import (
    generic_argument,
    fields_for,
    example_for,
    field_rows,
    markdown_type,
    document_rows,
    schema_known,
    example_resolved,
    json_content_type,
    enum_options_for,
    enum_property,
    enum_value,
    enum_resolved,
    enum_attributes,
    typed_example,
    meaningful_string,
    example_for_field,
    example_for_ref,
    field_rows_ref,
    document_rows_ref,
    markdown_cell,
    field_notes,
    enum_tables,
    bulk_values,
    request_url,
    render_markdown,
    _postman_item,
    render_postman,
    render_curl,
)


CONTROLLER_ANNOTATION_PATTERN = re.compile(r"@(RestController|Controller|FeignClient)\b")
ROUTE_DECORATOR_PATTERN = re.compile(r"@\w+\.(?:get|post|put|patch|delete|head|options|api_route)\s*\(")


def is_controller_file(source_file: Path) -> bool:
    try:
        text = source_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return CONTROLLER_ANNOTATION_PATTERN.search(text) is not None


def endpoint_source_file(source: str) -> str:
    """Strip the trailing ":line" the scanner appends to the controller source path."""
    return re.sub(r":\d+$", "", source)


def is_route_file(source_file: Path) -> bool:
    """FastAPI route files carry method decorators like @app.get("/x")."""
    try:
        text = source_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return ROUTE_DECORATOR_PATTERN.search(text) is not None


def python_package_root(source_file: Path) -> Path:
    """Topmost directory of the file's __init__.py package chain.

    Mirrors the adapter's module_name derivation: namespace layouts without
    __init__.py resolve to the file's own directory and simply stay unresolved.
    """
    directory = source_file.parent
    while (directory / "__init__.py").is_file():
        directory = directory.parent
    return directory


def endpoint_selector_names(selectors: List[str]) -> List[str]:
    names = []
    for selector in selectors:
        name = selector.rsplit("#", 1)[-1].partition("@")[0]
        if name and name not in names:
            names.append(name)
    return names


def controller_candidates(engine, endpoint_names: List[str]) -> Optional[List[Path]]:
    """Controller files covering every endpoint name, or None when one name cannot be resolved."""
    merged: Dict[str, Set[Path]] = {}
    for name in endpoint_names:
        files = {location.path for location in engine.locate(name, METHOD_KINDS)
                 if location.path.is_file() and is_controller_file(location.path)}
        if not files:
            return None
        merged[name] = files
    union: Set[Path] = set()
    for files in merged.values():
        union.update(files)
    return sorted(union, key=str)


def qualified_name_matches(qualified_name: str, package: str, simple: str) -> bool:
    """Match an engine-reported qualified name (e.g. "com.example::Result") against a package."""
    if not qualified_name:
        return True
    return qualified_name.replace("::", ".").startswith(package + ".")


def heal_unresolved_roots(engine, unresolved: List[str], known_roots: Set[Path],
                          language: str = "java") -> Dict[Path, str]:
    """Map unresolved type names to candidate source roots via the discovery engine.

    Package-qualified names are resolved first and filtered by package, so a
    same-simple-name class in an unrelated package cannot seed a wrong root.
    """
    additions: Dict[Path, str] = {}
    for name in sorted(unresolved, key=lambda item: ("." not in item, item)):
        simple = name.rsplit(".", 1)[-1]
        package = name.rsplit(".", 1)[0] if "." in name else ""
        for location in engine.locate(simple, CLASS_KINDS):
            if not location.path.is_file():
                continue
            if package and not qualified_name_matches(location.qualified_name, package, simple):
                continue
            root = package_root(location.path) if language == "java" else python_package_root(location.path)
            if root is None or root in known_roots or root in additions:
                continue
            additions[root] = name
    return additions


def select_endpoints(document: ApiDocument, selectors: List[str], parser) -> None:
    selected = []
    for selector in selectors:
        selector = selector.rsplit("#", 1)[-1]
        name, separator, route = selector.partition("@")
        method, colon, path = route.partition(":") if separator else ("", "", "")
        if separator and (not colon or not path.startswith("/")):
            parser.error("invalid endpoint selector: " + selector + "; use name@METHOD:/path")
        matches = [endpoint for endpoint in document.endpoints if endpoint.name == name
                   and (not separator or (endpoint.method == method.upper() and endpoint.path == path))]
        if not matches:
            parser.error("endpoint not found: " + selector)
        if len(matches) > 1:
            choices = ", ".join(sorted({f"{item.name}@{item.method}:{item.path}" for item in matches}))
            parser.error("ambiguous endpoint: " + selector + "; use one of: " + choices)
        if matches[0] not in selected:
            selected.append(matches[0])
    document.endpoints = selected


def _attach_java_classpath(document, classpath):
    if classpath:
        document = merge_jar_schemas(document, classpath)
        classes = document.classes()
        classes = merge_jar_classes(classes, document.endpoints, classpath)
        document = document.with_classes({name: fields for name, fields in classes.items()
                                          if name not in document.classes()})
    return document


def _java_project_sources(roots, projects, groups):
    sources = {project: [] for project in groups}
    directories = {root for root in roots if root.is_dir()}
    for root in dict.fromkeys(roots):
        if any(parent in directories for parent in root.parents):
            continue
        # A broad source root may itself contain multiple independent Gradle projects.
        if any(project != root and project.is_relative_to(root) for project in projects):
            paths = sorted(root.rglob("*.java"))
        else:
            paths = [root]
        for path in paths:
            owner = next((project for project in projects if path.is_relative_to(project)), None)
            if owner is None:
                for roots_in_group in sources.values():
                    roots_in_group.append(path)
            else:
                sources[owner].append(path)
    return sources


def build_java_document(arguments, roots: List[Path], controller_paths: List[Path],
                        classpath: List[Path], parser) -> ApiDocument:
    groups = {}
    for controller in controller_paths:
        groups.setdefault(gradle_project_root(controller), []).append(controller)
    projects = sorted((project for project in groups if project is not None),
                      key=lambda path: (-len(path.parts), str(path)))
    if len(projects) < 2:
        document = scan_java_document(roots, controller_paths or None)
        if arguments.endpoint:
            select_endpoints(document, arguments.endpoint, parser)
        return _attach_java_classpath(document, classpath)

    sources = _java_project_sources(roots, projects, groups)
    endpoints, scoped = [], {}
    project_order = projects + ([None] if None in groups else [])
    for project in project_order:
        controllers = sorted(groups[project])
        jars = classpath if arguments.classpath else sorted({jar for controller in controllers
                                                              for jar in resolved_gradle_jars(controller)})
        part = _attach_java_classpath(scan_java_document(sources[project], controllers), jars)
        endpoints.extend(part.endpoints)
        scoped.update((endpoint.source, part.schemas) for endpoint in part.endpoints)
    document = ApiDocument(1, "java", "spring", sorted(endpoints, key=lambda item: (item.path, item.method, item.name)),
                           {}, scoped_schemas=scoped)
    if arguments.endpoint:
        select_endpoints(document, arguments.endpoint, parser)
    return document


def affected_endpoints(document: ApiDocument, engine, changed: List[Path]) -> List[Endpoint]:
    """Endpoints whose controller source or transitively referenced DTO types intersect the changed files.

    Two-pass design: reachability and unresolved candidates are computed from
    the IR alone (no engine calls), then the union of candidate names is
    located in one batch — so unrelated schemas never trigger engine queries
    and each backend pays at most one batched lookup.
    """
    changed_paths = {path.resolve() for path in changed}
    changed_sources = set(map(str, changed_paths))
    classes_by_scope = {}
    plans = []
    candidate_names = set()
    for endpoint in document.endpoints:
        scope = document.schema_scope(endpoint)
        schemas = scope.schemas
        if id(schemas) not in classes_by_scope:
            classes_by_scope[id(schemas)] = set(scope.classes())
        seeds = [endpoint.response_schema_id, *endpoint.query_schema_ids] + [field.schema_id for field in endpoint.parameters
                                                 + ([endpoint.request_body] if endpoint.request_body else [])]
        reachable, pending = set(), list(seeds)
        while pending:
            schema_id = pending.pop()
            if not schema_id or schema_id in reachable:
                continue
            reachable.add(schema_id)
            schema = schemas.get(schema_id)
            if schema is None:
                continue
            pending.extend(field.schema_id for field in schema.fields if field.schema_id)
            if schema.parent_schema_id:
                pending.append(schema.parent_schema_id)
        known_schemas = [schemas[schema_id] for schema_id in reachable if schema_id in schemas]
        source_match = any(changed_sources.intersection(schema.source_files) for schema in known_schemas)
        reachable_names = {schema.name for schema in known_schemas if not schema.source_files}
        unresolved_names = set()
        for field in endpoint_values(endpoint):
            names = referenced_types(field.type_name)
            if field.schema_id in schemas:
                names.discard(schemas[field.schema_id].name)
            unresolved_names.update(names)
        unresolved_names -= classes_by_scope[id(schemas)] | reachable_names
        plans.append((endpoint, source_match, reachable_names, unresolved_names))
        candidate_names.update(reachable_names)
        candidate_names.update(unresolved_names)

    located = engine.locate_many(sorted(candidate_names), CLASS_KINDS)
    changed_names = {name for name, locations in located.items()
                     if any(location.path in changed_paths and location.path.is_file()
                            for location in locations)}

    result = []
    for endpoint, source_match, reachable_names, unresolved_names in plans:
        if source_match or Path(endpoint_source_file(endpoint.source)).resolve() in changed_paths:
            result.append(endpoint)
        elif reachable_names & changed_names or unresolved_names & changed_names:
            result.append(endpoint)
    return result


def unresolved_types(endpoints: List[Endpoint], classes: Dict[str, List[Field]],
                     schemas: Optional[Dict[str, Schema]] = None) -> List[str]:
    framework = {"List", "Set", "Map", "Collection", "Iterable", "Optional", "ResponseEntity",
                 "MultipartFile", "HttpServletRequest", "HttpServletResponse", "ServletRequest",
                 "ServletResponse", "Principal", "BindingResult", "Model", "ModelMap",
                 "Any", "Union", "Literal"}
    requested = set()
    pending = []
    for endpoint in endpoints:
        pending.extend(referenced_types(endpoint.response_type))
        for parameter in endpoint.parameters + ([endpoint.request_body] if endpoint.request_body else []):
            pending.extend(referenced_types(parameter.type_name))
    while pending:
        name = pending.pop()
        if name in requested or name not in classes:
            requested.add(name)
            continue
        requested.add(name)
        for field in classes[name]:
            pending.extend(referenced_types(field.type_name))
    resolved_ids = {endpoint.response_schema_id for endpoint in endpoints}
    resolved_ids.update(field.schema_id for endpoint in endpoints
                        for field in endpoint.parameters + ([endpoint.request_body] if endpoint.request_body else []))
    source_names = set()
    missing_ids = set()
    missing_parents = set()
    if schemas:
        document = ApiDocument(1, "java", "spring", [], schemas)
        pending_schemas = list(resolved_ids)
        checked_schemas = set()
        while pending_schemas:
            schema_id = pending_schemas.pop()
            if schema_id in checked_schemas:
                continue
            checked_schemas.add(schema_id)
            if schema_id not in schemas:
                if schema_id.startswith("java:") and simple_type(schema_id[5:]) not in SCALAR_TYPES | framework:
                    missing_ids.add(schema_id[5:])
                continue
            schema = schemas[schema_id]
            source_names.add(schema.name)
            pending_schemas.extend(field.schema_id for field in schema.fields if field.schema_id)
            if schema.parent and simple_type(schema.parent) != "Object":
                parent = document._parse_type(schema.parent, schema.parent_schema_id)
                if parent.schema_id in schemas:
                    pending_schemas.append(parent.schema_id)
                else:
                    missing_parents.add(parent.name)
    return sorted({name for name in requested if name not in classes and name not in source_names
                   and name not in framework} | missing_ids | missing_parents)


def endpoint_values(endpoint: Endpoint) -> List[Field]:
    values = endpoint.parameters + ([endpoint.request_body] if endpoint.request_body else [])
    return values + [Field("return", endpoint.response_type, schema_id=endpoint.response_schema_id)]


def _unresolved_document_types(document):
    groups = {}
    for endpoint in document.endpoints:
        scope = document.schema_scope(endpoint)
        groups.setdefault(id(scope.schemas), (scope, []))[1].append(endpoint)
    return sorted({name for scope, endpoints in groups.values()
                   for name in unresolved_types(endpoints, scope.classes(), scope.schemas)})


def _cleanup_warning(action, warnings):
    try:
        action()
    except OSError as error:
        if warnings is None:
            raise
        warnings.append(str(error))


@contextmanager
def output_directory_lock(directory: Path, cleanup_warnings=None):
    directory.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        import fcntl

        descriptor = os.open(directory, os.O_RDONLY)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            _cleanup_warning(lambda: os.close(descriptor), cleanup_warnings)
    else:
        lock = directory / ".api-docs.writer.lock"
        lock.mkdir(mode=0o700)
        try:
            yield
        finally:
            _cleanup_warning(lock.rmdir, cleanup_warnings)


def protect_sources(destinations, language, roots, extra_inputs):
    existing = {path: path.stat() for path in destinations if path.exists()}
    if not existing:
        return
    source_files = (python_files(roots) if language == "python" else
                    (path for root in roots for path in (root.rglob("*.java") if root.is_dir() else (root,))))
    identities = {(info.st_dev, info.st_ino): path for path, info in existing.items()}
    for source in chain(extra_inputs, source_files):
        if source.is_file():
            info = source.stat()
            destination = identities.get((info.st_dev, info.st_ino))
            if destination is not None:
                raise OSError(f"output would overwrite source input: {destination} ({source})")


@contextmanager
def publication_signals():
    if threading.current_thread() != threading.main_thread():
        yield
        return

    def terminate(signum, _frame):
        signal.signal(signum, signal.SIG_IGN)
        raise SystemExit(128 + signum)

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def publish_outputs(outputs, language, roots, extra_inputs):
    def portable(path):
        return unicodedata.normalize("NFC", path.as_posix().casefold())

    destinations = {}
    portable_targets = {}
    for path, content, mode in outputs:
        if path.is_symlink():
            raise OSError(f"output must be an ordinary file: {path}")
        target = path.resolve()
        key = portable(target)
        previous = portable_targets.get(key)
        if previous is not None and (previous != target or destinations[previous] != (content, mode)):
            raise OSError(f"output paths collide: {previous} and {target}")
        portable_targets[key] = target
        destinations[target] = (content, mode)
    for target in destinations:
        for parent in target.parents:
            if portable(parent) in portable_targets:
                raise OSError(f"output paths collide: {parent} is a parent of {target}")

    cleanup_warnings = []
    with publication_signals(), ExitStack() as locks:
        directories, aliases = {}, {}
        for parent in sorted({path.parent for path in destinations}):
            parent.mkdir(parents=True, exist_ok=True)
            info = parent.stat()
            aliases[parent] = directories.setdefault((info.st_dev, info.st_ino), parent)
        # Distinct spellings may refer to one directory. Order locks by physical identity.
        for identity in sorted(directories):
            locks.enter_context(output_directory_lock(directories[identity], cleanup_warnings))
        for path in destinations:
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise OSError(f"output must be an ordinary file: {path}")
        protect_sources(destinations, language, roots, extra_inputs)

        work = {}
        prepared = {}
        publishing = False
        keep_recovery = False
        try:
            for parent in directories.values():
                work[parent] = Path(tempfile.mkdtemp(prefix=".api-docs-", dir=parent))
            for index, (path, (content, mode)) in enumerate(destinations.items()):
                directory = work[aliases[path.parent]]
                staged, backup = directory / f"{index}.new", directory / f"{index}.old"
                if path.exists():
                    shutil.copy2(path, backup)
                    if mode is None:
                        mode = stat.S_IMODE(backup.stat().st_mode)
                else:
                    backup = None
                staged.write_text(content, encoding="utf-8")
                if mode is not None:
                    staged.chmod(mode)
                prepared[path] = staged, backup
            recovery = {"schemaVersion": 1, "outputs": [
                {"target": str(path), "staged": str(staged), "previous": str(backup) if backup is not None else None}
                for path, (staged, backup) in prepared.items()
            ]}
            for directory in work.values():
                (directory / "recovery.json").write_text(json.dumps(recovery, indent=2) + "\n", encoding="utf-8")
            publishing = True
            for path, (staged, _) in prepared.items():
                staged.replace(path)
        except BaseException:
            failures = []
            if publishing:
                for path, (staged, backup) in reversed(prepared.items()):
                    try:
                        # A consumed staged file identifies a completed rename even if a signal arrived immediately.
                        if staged.exists():
                            continue
                        if backup is not None:
                            backup.replace(path)
                        else:
                            path.unlink(missing_ok=True)
                    except OSError as error:
                        failures.append(str(error))
            if failures:
                keep_recovery = True
                recovery_files = ", ".join(str(directory / "recovery.json") for directory in work.values())
                raise OSError(f"rollback failed: {'; '.join(failures)}. Recovery files: {recovery_files}")
            raise
        finally:
            if not keep_recovery:
                for directory in work.values():
                    _cleanup_warning(lambda: shutil.rmtree(directory), cleanup_warnings)
    return cleanup_warnings


def main() -> int:
    require_python()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--language", choices=("java", "python"), default="java")
    parser.add_argument("--source", action="append", required=True, type=Path, help="Source root; repeat as needed")
    parser.add_argument("--output", type=Path, help="Directory for api-docs.md, Postman collection, and cURL script")
    parser.add_argument("--output-file", type=Path, help="Markdown file for the selected endpoint(s)")
    parser.add_argument("--endpoint", action="append", help="Method name or name@METHOD:/path; repeat as needed")
    parser.add_argument("--controller", action="append", type=Path, help="Controller source file for fast single-endpoint generation")
    parser.add_argument("--classpath", action="append", type=Path, help="Dependency JAR used when a DTO is not in source")
    parser.add_argument("--changed", action="append", type=Path, help="Changed source file; regenerate only the endpoints it affects (requires a code discovery index)")
    parser.add_argument("--no-codegraph", action="store_true", help="Disable the optional code discovery engine (.codegraph)")
    parser.add_argument("--base-url", default="")
    arguments = parser.parse_args()
    if not arguments.output and not arguments.output_file:
        parser.error("one of --output or --output-file is required")
    roots = [path.resolve() for path in arguments.source]
    missing = [str(path) for path in roots if not path.exists()]
    if missing:
        parser.error("Source root does not exist: " + ", ".join(missing))
    controller_paths = [path.resolve() for path in arguments.controller or []]
    missing = [str(path) for path in controller_paths if not path.is_file()]
    if missing:
        parser.error("Controller source does not exist: " + ", ".join(missing))
    gradle_inputs = set()
    if controller_paths:
        if arguments.language != "java":
            parser.error("--controller is currently supported only for --language java")
        roots = list(dict.fromkeys(roots + [root for controller in controller_paths
                                          for root in resolved_gradle_source_roots(controller, gradle_inputs)]))
    classpath = [path.resolve() for path in arguments.classpath or []]
    missing = [str(path) for path in classpath if not path.is_file()]
    if missing:
        parser.error("Classpath JAR does not exist: " + ", ".join(missing))
    if arguments.changed and arguments.endpoint:
        parser.error("--changed cannot be combined with --endpoint")
    engine = select_engine(roots, enabled=not arguments.no_codegraph)
    if engine and arguments.endpoint and not controller_paths:
        names = endpoint_selector_names(arguments.endpoint)
        if arguments.language == "java":
            candidates = controller_candidates(engine, names)
            if candidates:
                print(f"[{engine.name}] narrowed scan to {len(candidates)} controller file(s) for: " + ", ".join(names),
                      file=sys.stderr)
                controller_paths = candidates
                roots = list(dict.fromkeys(roots + [root for controller in candidates
                                                    for root in resolved_gradle_source_roots(controller, gradle_inputs)]))
        else:
            located = engine.locate_many(names, METHOD_KINDS)
            if any(location.path.is_file() and is_route_file(location.path)
                   for locations in located.values() for location in locations):
                print(f"[{engine.name}] located route function(s) for: " + ", ".join(names), file=sys.stderr)
    if controller_paths and not classpath:
        classpath = list(dict.fromkeys(jar for controller in controller_paths
                                       for jar in resolved_gradle_jars(controller, gradle_inputs)))
    if arguments.language != "java" and classpath:
        parser.error("--classpath is currently supported only for --language java")
    scan_roots: List[Path] = list(roots)
    added_roots: Set[Path] = set()
    for attempt in range(3):
        if arguments.language == "java":
            try:
                document = build_java_document(arguments, scan_roots, controller_paths, classpath, parser)
            except subprocess.CalledProcessError as error:
                parser.exit(1, f"Cannot scan Java sources: {error.stderr.strip() if error.stderr else error}\n")
        else:
            document = scan_python_document(scan_roots)
            if arguments.endpoint:
                select_endpoints(document, arguments.endpoint, parser)
        unresolved = _unresolved_document_types(document)
        if engine is None or not unresolved or attempt == 2:
            break
        additions = heal_unresolved_roots(engine, unresolved, set(scan_roots) | added_roots, arguments.language)
        if not additions:
            break
        for root, name in sorted(additions.items(), key=lambda item: str(item[0])):
            print(f"[{engine.name}] auto-added source root {root} for {name}", file=sys.stderr)
        added_roots.update(additions)
        scan_roots.extend(sorted(additions, key=str))
    if arguments.changed:
        if engine is None:
            parser.error("--changed requires a discovery engine; install codegraph "
                         "(and run `codegraph init`) or the tree-sitter packages "
                         "(pip3 install tree-sitter tree-sitter-python tree-sitter-java)")
        affected = affected_endpoints(document, engine, arguments.changed)
        if not affected:
            print("No endpoints affected by the changed files")
            return 0
        document.endpoints = affected
        unresolved = _unresolved_document_types(document)
    if unresolved:
        print("Warning: unresolved DTO types: " + ", ".join(unresolved), file=sys.stderr)
    markdown = render_markdown(document, arguments.base_url)
    outputs = []
    if arguments.output:
        collection = render_postman(document, arguments.base_url)
        outputs.extend([
            (arguments.output / "api-docs.md", markdown, None),
            (arguments.output / "postman-collection.json",
             json.dumps(collection, ensure_ascii=False, indent=2) + "\n", None),
            (arguments.output / "curl.sh", render_curl(document, arguments.base_url), 0o755),
        ])
    if arguments.output_file:
        outputs.append((arguments.output_file, markdown, None))
    try:
        cleanup_warnings = publish_outputs(
            outputs, arguments.language, scan_roots,
            chain(controller_paths, classpath, arguments.changed or [], sorted(gradle_inputs)))
    except (OSError, RuntimeError) as error:
        parser.exit(1, f"Cannot publish API documents: {error}\n")
    for warning in cleanup_warnings:
        print(f"Warning: API output cleanup: {warning}", file=sys.stderr)
    print(f"Generated {len(document.endpoints)} endpoint(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
