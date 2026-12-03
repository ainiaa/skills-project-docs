"""FastAPI source adapter using only Python's standard-library AST."""
import ast
import hashlib
import os
import re
import sys
from bisect import bisect_left
from dataclasses import replace
from functools import cache
from operator import itemgetter
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

from api_document_ir import ApiDocument, Endpoint, Field, Schema


HTTP_METHODS = {"get": "GET", "head": "HEAD", "options": "OPTIONS", "post": "POST",
                "put": "PUT", "patch": "PATCH", "delete": "DELETE", "trace": "TRACE"}
SCALARS = {"str", "int", "float", "bool", "bytes", "UUID", "date", "datetime"}
PARAMETER_MARKERS = {"Path", "Query", "Header", "Cookie", "Body", "Form", "File"}
TYPE_ALIAS = getattr(ast, "TypeAlias", ())
UNBOUND_ASSIGNMENT = object()
AMBIGUOUS_MODULE = "<ambiguous>."


def python_files(roots: List[Path]) -> Iterable[Path]:
    seen = set()
    for root in roots:
        if root.is_file() and root.suffix == ".py":
            if root.resolve() not in seen:
                seen.add(root.resolve())
                yield root
        elif root.is_dir():
            for current, directories, files in os.walk(root):
                directories[:] = sorted(name for name in directories
                                        if name not in {".venv", "venv", "__pycache__", ".git"})
                for name in sorted(files):
                    if name.endswith(".py"):
                        path = Path(current) / name
                        if path.resolve() not in seen:
                            seen.add(path.resolve())
                            yield path


def source_text(node) -> str:
    return ast.unparse(node) if node is not None else ""


def module_root(path: Path, roots: List[Path]) -> Path:
    root = max((item for item in roots if item.is_dir() and path.is_relative_to(item)),
               key=lambda item: len(item.parts), default=path.parent)
    if (root / "__init__.py").is_file():
        root = root.parent
    return root


def module_name(path: Path, roots: List[Path]) -> str:
    return relative_module_name(path, module_root(path, roots))


def relative_module_name(path: Path, root: Path) -> str:
    parts = path.relative_to(root).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def source_modules(paths, roots):
    locations = {}
    modules, logical_names, scopes = {}, {}, {}
    import_roots = {}
    for path in paths:
        root = module_root(path, roots)
        name = relative_module_name(path, root)
        import_roots[path] = root.resolve()
        locations.setdefault(name, []).append(path)
    for name, files in locations.items():
        for path in files:
            module = name
            if len(files) > 1:
                suffix = hashlib.sha256(os.fsencode(path.resolve())).hexdigest()[:16]
                module = f"{name}@{suffix}"
            modules[path] = module
            logical_names[module] = name
            scopes[module] = import_roots[path]
    collisions = {name: files for name, files in locations.items() if len(files) > 1}

    @cache
    def resolve_import(reference, caller):
        if not collisions:
            return reference
        prefix = reference
        while prefix:
            if prefix in locations:
                candidates = collisions.get(prefix)
                if candidates is None:
                    return reference
                local = [path for path in candidates if scopes[modules[path]] == scopes[caller]]
                if len(local) == 1:
                    return modules[local[0]] + reference[len(prefix):]
                print(f"Warning: ambiguous FastAPI import: {prefix} from {logical_names[caller]} "
                      f"({scopes[caller]})", file=sys.stderr)
                return AMBIGUOUS_MODULE + reference
            prefix = prefix.rpartition(".")[0]
        return reference

    return modules, logical_names, resolve_import


def join_path(*parts: str) -> str:
    return "/" + "/".join(part.strip("/") for part in parts if part).strip("/")


def decorator_mapping(decorator, resolve):
    if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
        return None
    method = HTTP_METHODS.get(decorator.func.attr)
    if not method and decorator.func.attr != "api_route":
        return None
    path = decorator.args[0] if decorator.args else next((item.value for item in decorator.keywords if item.arg == "path"), None)
    path_value = resolve(path)
    if not isinstance(path_value, str):
        return None
    methods = [method] if method else []
    if decorator.func.attr == "api_route":
        declared = next((item.value for item in decorator.keywords if item.arg == "methods"), None)
        if declared is None or isinstance(declared, ast.Constant) and declared.value is None:
            methods = ["GET"]
        else:
            declared_methods = resolve(declared)
            if isinstance(declared_methods, (list, tuple, set)):
                methods = [item.upper() for item in declared_methods
                           if isinstance(item, str) and item.upper() in HTTP_METHODS.values()]
        if not methods:
            return None
    owner = source_text(decorator.func.value) if isinstance(decorator.func.value, (ast.Name, ast.Attribute)) else ""
    return methods, path_value, owner, decorator


def imported_names(node, package):
    if isinstance(node, ast.Import):
        for item in node.names:
            name = item.name.split(".")[0]
            yield item.asname or name, item.name if item.asname else name
    elif isinstance(node, ast.ImportFrom):
        base = node.module or ""
        if node.level:
            base = ".".join(package[:len(package) - node.level + 1] + ([base] if base else []))
        for item in node.names:
            if item.name != "*":
                yield item.asname or item.name, ".".join(part for part in (base, item.name) if part)


def module_constants(tree: ast.Module, module: str, logical_name: str, is_package: bool = False) -> dict:
    definitions = {}
    package = logical_name.split(".") if is_package else logical_name.split(".")[:-1]
    for node in tree.body:
        position = (node.lineno, node.col_offset)
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        elif isinstance(node, TYPE_ALIAS):
            targets = [node.name]
        else:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                definitions.setdefault(module + "." + node.name, []).append((position, node))
            for name, origin in imported_names(node, package):
                definitions.setdefault(module + "." + name, []).append((position, origin))
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                definitions.setdefault(module + "." + target.id, []).append((position, node))
    return definitions


def resolve_reference(name: str, module: str, bindings: Dict[str, str], resolve_import) -> str:
    first, dot, rest = name.partition(".")
    imported = bindings.get(first)
    if imported is None:
        return module + "." + name
    return resolve_import(imported + dot + rest, module)


def constants_before(local: dict, constants: dict, statement):
    # Multiple top-level statements can share a line.
    return constant_scope(local, constants, (statement.lineno, statement.col_offset))


def constant_scope(local, constants, position):
    def lookup(name):
        owner = local
        definitions = local.get(name)
        if definitions is None:
            imported = constants.get(name)
            if imported is None:
                return None
            owner, (defined_at, assignment) = imported
        else:
            index = len(definitions) if position is None else bisect_left(definitions, position, key=itemgetter(0))
            if not index:
                return UNBOUND_ASSIGNMENT
            defined_at, assignment = definitions[index - 1]
        # An eager RHS captures the bindings at assignment; a PEP 695 alias evaluates lazily.
        if isinstance(assignment, TYPE_ALIAS):
            defined_at = position if owner is local else None
        return assignment, constant_scope(owner, constants, defined_at)

    return lookup


def resolve_assignment(reference, module, lookup, resolve_import):
    first, _, attribute = reference.partition(".")
    name = module + "." + first
    visited = set()
    while name not in visited:
        visited.add(name)
        binding = lookup(name)
        if binding is None or binding is UNBOUND_ASSIGNMENT:
            return name, binding
        assignment, scope = binding
        if not isinstance(assignment, str):
            return name, None if attribute else binding
        owner = name.rsplit(".", 1)[0]
        name = resolve_import(assignment + ("." + attribute if attribute else ""), owner)
        if name.startswith(AMBIGUOUS_MODULE):
            return name, UNBOUND_ASSIGNMENT
        attribute = ""
        lookup = scope
    return name, UNBOUND_ASSIGNMENT


def resolve_symbol(node, module, lookup, resolve_import):
    """Follow eager name aliases and retain the scope of the terminal declaration."""
    visited = set()
    while isinstance(node, (ast.Name, ast.Attribute)):
        name, binding = resolve_assignment(source_text(node), module, lookup, resolve_import)
        if binding is None or binding is UNBOUND_ASSIGNMENT:
            return name, binding
        declaration, scope = binding
        if declaration in visited:
            return name, UNBOUND_ASSIGNMENT
        target = getattr(declaration, "value", None)
        if not isinstance(target, (ast.Name, ast.Attribute)):
            return name, binding
        visited.add(declaration)
        node, module, lookup = target, name.rsplit(".", 1)[0], scope
    return "", None


def constant_value(node, module: str, lookup, resolve_import, seen=None):
    seen = seen or set()
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [constant_value(item, module, lookup, resolve_import, seen) for item in node.elts]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = constant_value(node.left, module, lookup, resolve_import, seen)
        right = constant_value(node.right, module, lookup, resolve_import, seen)
        return left + right if isinstance(left, str) and isinstance(right, str) else None
    if isinstance(node, (ast.Name, ast.Attribute)):
        qualified, binding = resolve_assignment(source_text(node), module, lookup, resolve_import)
        if binding is None or binding is UNBOUND_ASSIGNMENT:
            return None
        assignment, defining_scope = binding
        if assignment in seen:
            return None
        target_module = qualified.rsplit(".", 1)[0]
        return constant_value(getattr(assignment, "value", None), target_module,
                              defining_scope, resolve_import, seen | {assignment})
    return None


def import_bindings(tree: ast.Module, module: str, is_package: bool = False) -> Dict[str, str]:
    package = module.split(".") if is_package else module.split(".")[:-1]
    return dict(binding for node in tree.body for binding in imported_names(node, package))


def fastapi_instances(tree: ast.Module, module, scope_before, resolve_import) -> Tuple[Dict[str, str], set]:
    prefixes, apps = {}, set()
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or not isinstance(node.value, ast.Call):
            continue
        lookup = scope_before(node)
        resolved, _ = resolve_symbol(node.value.func, module, lookup, resolve_import)
        if resolved not in {"fastapi.APIRouter", "fastapi.FastAPI"}:
            continue
        prefix_node = next((keyword.value for keyword in node.value.keywords if keyword.arg == "prefix"), None)
        prefix = constant_value(prefix_node, module, lookup, resolve_import) if prefix_node is not None else ""
        for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
            if isinstance(target, ast.Name):
                if resolved == "fastapi.APIRouter":
                    if isinstance(prefix, str):
                        prefixes[target.id] = prefix
                else:
                    apps.add(target.id)
    return prefixes, apps


def call_name(call, module, lookup, resolve_import) -> str:
    if not isinstance(call, ast.Call):
        return ""
    resolved, _ = resolve_symbol(call.func, module, lookup, resolve_import)
    return resolved.rsplit(".", 1)[-1] if resolved.startswith("fastapi.") else ""


def parameter_location(marker):
    return {"Path": "path", "Header": "header", "Cookie": "cookie", "Body": "body",
            "Form": "form", "File": "file"}.get(marker, "query")


def annotated_parts(annotation, module, lookup, resolve_import):
    if not isinstance(annotation, ast.Subscript):
        return annotation, []
    resolved, _ = resolve_symbol(annotation.value, module, lookup, resolve_import)
    if resolved not in {"typing.Annotated", "typing_extensions.Annotated"}:
        return annotation, []
    items = annotation.slice.elts if isinstance(annotation.slice, ast.Tuple) else [annotation.slice]
    return items[0], items[1:]


def resolve_annotation(annotation, module, lookup, resolve_import, seen=frozenset()):
    inner, metadata = annotated_parts(annotation, module, lookup, resolve_import)
    if inner is not annotation:
        value, owner, scope, inherited, unresolved = resolve_annotation(inner, module, lookup, resolve_import, seen)
        return value, owner, scope, inherited + [(item, module, lookup) for item in metadata], unresolved
    if isinstance(annotation, (ast.Name, ast.Attribute)):
        qualified, binding = resolve_assignment(source_text(annotation), module, lookup, resolve_import)
        if binding is UNBOUND_ASSIGNMENT:
            return annotation, module, lookup, [], True
        if binding is not None:
            assignment, defining_scope = binding
            if assignment in seen:
                return annotation, module, lookup, [], True
            target = getattr(assignment, "value", None)
            if isinstance(target, (ast.Name, ast.Attribute, ast.Subscript)):
                return resolve_annotation(target, qualified.rsplit(".", 1)[0],
                                          defining_scope, resolve_import, seen | {assignment})
    return annotation, module, lookup, [], False


def marker_default(marker, kind=""):
    if not isinstance(marker, ast.Call) or kind not in PARAMETER_MARKERS:
        return marker
    if marker.args:
        return marker.args[0]
    return next((keyword.value for keyword in marker.keywords if keyword.arg == "default"), None)


def is_required(default, kind="") -> bool:
    if default is None or isinstance(default, ast.Constant) and default.value is Ellipsis:
        return True
    if isinstance(default, ast.Call) and kind in PARAMETER_MARKERS:
        value = marker_default(default, kind)
        return value is None or isinstance(value, ast.Constant) and value.value is Ellipsis
    return False


def literal_default(default, kind=""):
    value = marker_default(default, kind)
    if value is None:
        return None
    try:
        result = ast.literal_eval(value)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None
    return result if result is not Ellipsis else None


def query_model_fields(schema, declarations, histories_by_module, constants, resolve_import):
    for field, (declaration, module) in zip(schema.fields, declarations):
        lookup = constants_before(histories_by_module[module], constants, declaration)
        annotation, _, _, metadata, _ = resolve_annotation(declaration.annotation, module, lookup, resolve_import)
        default = declaration.value
        options = {}
        for marker, owner, scope in [*metadata, (default, module, lookup)]:
            if not isinstance(marker, ast.Call):
                continue
            resolved, _ = resolve_symbol(marker.func, owner, scope, resolve_import)
            if not resolved.startswith("pydantic.") or not resolved.endswith(".Field"):
                continue
            options.update((keyword.arg, keyword.value) for keyword in marker.keywords if keyword.arg)
            if marker.args:
                options["default"] = marker.args[0]
            if marker is default:
                default = None
        alias_node = options.get("validation_alias", options.get("alias"))
        alias = alias_node.value if isinstance(alias_node, ast.Constant) and isinstance(alias_node.value, str) else ""
        if default is None:
            default = options.get("default")
        yield replace(field, type_name=source_text(annotation), wire_name=alias, location="query",
                      required="default_factory" not in options and is_required(default),
                      example=literal_default(default))


def type_names(annotation: str) -> List[str]:
    return [name.split(".")[-1] for name in re.findall(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", annotation)]


def resolve_schema_id(annotation, module, bindings, by_name, schemas, lookup, resolve_import) -> str:
    if annotation is None:
        return ""
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            annotation = ast.parse(annotation.value, mode="eval").body
        except SyntaxError:
            return ""
    for node in ast.walk(annotation):
        if isinstance(node, (ast.Name, ast.Attribute)):
            resolved, _ = resolve_symbol(node, module, lookup, resolve_import)
            if resolved.startswith(AMBIGUOUS_MODULE):
                return ""
            if "python:" + resolved in schemas:
                return "python:" + resolved
    text = source_text(annotation)
    for dotted in re.findall(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+", text):
        first, rest = dotted.split(".", 1)
        imported = bindings.get(first)
        if imported:
            resolved = resolve_import(imported + "." + rest, module)
            if resolved.startswith(AMBIGUOUS_MODULE):
                return ""
            if "python:" + resolved in schemas:
                return "python:" + resolved
    for name in type_names(text):
        imported = bindings.get(name)
        if imported:
            resolved = resolve_import(imported, module)
            if resolved.startswith(AMBIGUOUS_MODULE):
                return ""
            if "python:" + resolved in schemas:
                return "python:" + resolved
        same_module = "python:" + module + "." + name
        if same_module in schemas:
            return same_module
        matches = by_name.get(name, [])
        if len(matches) == 1:
            return matches[0].id
    return ""


def route_prefixes(units: List[Tuple[Path, ast.Module, str]], constants: dict, histories: dict,
                   instances_by_tree: dict, resolve_import):
    router_prefix, includes, constructors, apps = {}, {}, {}, set()
    for _, tree, module in units:
        routers, module_apps = instances_by_tree[tree]
        apps.update(module + "." + name for name in module_apps)
        for name, prefix in routers.items():
            router_prefix[module + "." + name] = prefix
        for node in tree.body:
            if not isinstance(node, (ast.Assign, ast.AnnAssign)) or not isinstance(node.value, ast.Call):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and (target.id in routers or target.id in module_apps):
                    constructors[module + "." + target.id] = dependency_calls(
                        node.value, module, constants_before(histories[tree], constants, node), resolve_import)
        for node in tree.body:
            if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
                continue
            call = node.value
            if not isinstance(call.func, ast.Attribute) or call.func.attr != "include_router":
                continue
            router = call.args[0] if call.args else next(
                (keyword.value for keyword in call.keywords if keyword.arg == "router"), None)
            if not isinstance(router, (ast.Name, ast.Attribute)):
                continue
            prefix_node = next((keyword.value for keyword in call.keywords if keyword.arg == "prefix"), None)
            lookup = constants_before(histories[tree], constants, node)
            child, _ = resolve_symbol(router, module, lookup, resolve_import)
            prefix = constant_value(prefix_node, module, lookup, resolve_import) if prefix_node is not None else ""
            if not isinstance(prefix, str):
                continue
            parent, _ = resolve_symbol(call.func.value, module, lookup, resolve_import)
            includes.setdefault(parent, []).append((child, prefix, dependency_calls(
                call, module, lookup, resolve_import)))

    effective = {}

    def visit(router: str, prefix: str, inherited: list, seen: set):
        if router in seen:
            return
        full_prefix = join_path(prefix, router_prefix.get(router, "")) if router not in apps else prefix
        dependencies = inherited + constructors.get(router, [])
        effective.setdefault(router, []).append((full_prefix, dependencies))
        for child, child_prefix, child_dependencies in includes.get(router, []):
            visit(child, join_path(full_prefix, child_prefix), dependencies + child_dependencies, seen | {router})

    included = {child for children in includes.values() for child, _, _ in children}
    for root in sorted((set(router_prefix) | apps) - included):
        visit(root, "", [], set())
    return effective


def dependency_calls(call, module, lookup, resolve_import):
    declared = next((keyword.value for keyword in call.keywords if keyword.arg == "dependencies"), None)
    seen = set()
    while isinstance(declared, (ast.Name, ast.Attribute)):
        qualified, binding = resolve_assignment(source_text(declared), module, lookup, resolve_import)
        if binding is None or binding is UNBOUND_ASSIGNMENT:
            break
        assignment, lookup = binding
        if assignment in seen:
            break
        seen.add(assignment)
        declared = getattr(assignment, "value", None)
        module = qualified.rsplit(".", 1)[0]
    if not isinstance(declared, (ast.List, ast.Tuple)):
        return []
    return [(item, module, lookup) for item in declared.elts
            if call_name(item, module, lookup, resolve_import) == "Depends"]


def python_type_index(units, bindings_by_module, logical_names, resolve_import):
    classes = {module + "." + node.name: (node, module)
               for _, tree, module in units for node in tree.body if isinstance(node, ast.ClassDef)}
    module_paths = {module: str(path.resolve()) for path, _, module in units}
    pydantic_base = "pydantic.BaseModel"

    def base_name(base, module):
        name = resolve_reference(source_text(base.value if isinstance(base, ast.Subscript) else base),
                                 module, bindings_by_module[module], resolve_import)
        visited = set()
        while name not in classes and name not in visited:
            if name.startswith("pydantic.") and name.endswith(".BaseModel"):
                return pydantic_base
            visited.add(name)
            origin, _, symbol = name.rpartition(".")
            forwarded = bindings_by_module.get(origin, {}).get(symbol)
            if forwarded is None:
                break
            name = resolve_import(forwarded, origin)
        return name

    @cache
    def lineage(name, visiting=()):
        if name in visiting:
            return ()
        if name not in classes:
            return (name,)
        node, module = classes[name]
        parents = [base_name(base, module) for base in node.bases]
        orders = [list(lineage(parent, (*visiting, name))) for parent in parents]
        if any(not order for order in orders):
            return ()
        pending = orders + [parents]
        order = [name]
        while any(pending):
            # Merge parents in Python's C3 precedence order without importing application code.
            first = next((chain[0] for chain in pending if chain
                          and all(chain[0] not in other[1:] for other in pending)), None)
            if first is None:
                return ()
            order.append(first)
            for chain in pending:
                if chain and chain[0] == first:
                    chain.pop(0)
        return tuple(order)

    schemas, declarations, enum_types = {}, {}, set()
    for name, (node, declaring_module) in classes.items():
        order = lineage(name)
        if set(order) & {"enum.Enum", "enum.IntEnum", "enum.StrEnum", "enum.Flag", "enum.IntFlag"}:
            enum_types.add(name)
        if pydantic_base not in order:
            continue
        fields = {}
        for owner in reversed(order[:order.index(pydantic_base)]):
            if owner not in classes:
                continue
            parent, module = classes[owner]
            for item in parent.body:
                if not isinstance(item, ast.AnnAssign) or not isinstance(item.target, ast.Name):
                    continue
                annotation = item.annotation.value if isinstance(item.annotation, ast.Subscript) else item.annotation
                qualified_type = resolve_reference(source_text(annotation), module, bindings_by_module[module], resolve_import)
                if not item.target.id.startswith("_") and qualified_type != "typing.ClassVar":
                    fields[item.target.id] = (item, module)
        schema_id = "python:" + name
        values = list(fields.values())
        declarations[schema_id] = values
        sources = tuple(dict.fromkeys(module_paths[classes[owner][1]] for owner in order if owner in classes))
        schemas[schema_id] = Schema(schema_id, node.name, logical_names[declaring_module] + "." + node.name, "",
                                    [Field(item.target.id, source_text(item.annotation)) for item, _ in values],
                                    source_files=sources)
    return schemas, declarations, enum_types


def scan_python_document(roots: List[Path]) -> ApiDocument:
    endpoints: List[Endpoint] = []
    paths = sorted(python_files(roots))
    modules, logical_names, resolve_import = source_modules(paths, roots)
    units = [(path, ast.parse(path.read_text(encoding="utf-8"), filename=str(path)), modules[path])
             for path in paths]
    bindings_by_module = {module: import_bindings(tree, logical_names[module], path.name == "__init__.py")
                          for path, tree, module in units}
    schemas, schema_declarations, enum_types = python_type_index(units, bindings_by_module, logical_names, resolve_import)
    by_name = {}
    for schema in schemas.values():
        by_name.setdefault(schema.name, []).append(schema)
    histories = {tree: module_constants(tree, module, logical_names[module], path.name == "__init__.py")
                 for path, tree, module in units}
    histories_by_module = {module: histories[tree] for _, tree, module in units}
    constants = {name: (history, definitions[-1])
                 for history in histories.values() for name, definitions in history.items()}
    for schema in schemas.values():
        for field, (declaration, module) in zip(schema.fields, schema_declarations[schema.id]):
            lookup = constants_before(histories_by_module[module], constants, declaration)
            field.schema_id = resolve_schema_id(declaration.annotation, module, bindings_by_module[module],
                                                by_name, schemas, lookup, resolve_import)
    instances_by_tree = {}
    instances = set()
    for _, tree, module in units:
        scope_before = lambda statement: constants_before(histories[tree], constants, statement)
        routers, apps = fastapi_instances(tree, module, scope_before, resolve_import)
        instances_by_tree[tree] = routers, apps
        instances.update(module + "." + name for name in set(routers) | apps)
    prefixes = route_prefixes(units, constants, histories, instances_by_tree, resolve_import)
    for path, tree, module in units:
        bindings = bindings_by_module[module]
        routers, _ = instances_by_tree[tree]
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            lookup = constants_before(histories[tree], constants, node)
            resolve = lambda value: constant_value(value, module, lookup, resolve_import)
            mappings = []
            for decorator in node.decorator_list:
                value = decorator_mapping(decorator, resolve)
                if value:
                    mappings.append(value)
                elif isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute) \
                        and decorator.func.attr in set(HTTP_METHODS) | {"api_route"} \
                        and isinstance(decorator.func.value, ast.Name):
                    owner, _ = resolve_symbol(decorator.func.value, module, lookup, resolve_import)
                    if owner in instances:
                        print(f"Warning: unresolved FastAPI mapping at {path}:{node.lineno}", file=sys.stderr)
            for methods, route, owner, decorator in mappings:
                owner_id, _ = resolve_symbol(decorator.func.value, module, lookup, resolve_import)
                if owner_id not in instances:
                    continue
                route_bases = prefixes.get(owner_id, [(routers.get(owner, ""), [])])
                for prefix, inherited in route_bases:
                    route_path = join_path(prefix, route)
                    if route.endswith("/") and route_path != "/":
                        route_path += "/"
                    path_parameters = set(re.findall(r"\{([^{}:]+)(?::[^{}]+)?\}", route_path))
                    parameters, body_fields = [], []
                    query_schema_ids = set()
                    embed_body = False

                    def collect(function, function_module, function_lookup, seen, *, constructor=False):
                        nonlocal embed_body
                        positional = function.args.posonlyargs + function.args.args
                        arguments = positional + function.args.kwonlyargs
                        defaults = ([None] * (len(positional) - len(function.args.defaults))
                                    + list(function.args.defaults) + list(function.args.kw_defaults))
                        if constructor:
                            arguments, defaults = arguments[1:], defaults[1:]
                        for parameter, default in zip(arguments, defaults):
                            if not constructor and parameter.arg == "self":
                                continue
                            annotation, annotation_module, annotation_lookup, metadata, unresolved = resolve_annotation(
                                parameter.annotation, function_module, function_lookup, resolve_import)
                            markers = PARAMETER_MARKERS | {"Depends"}
                            default_kind = call_name(default, function_module, function_lookup, resolve_import)
                            # The innermost Annotated metadata appears first, then the wrapping declarations.
                            if default_kind in markers:
                                marker, marker_module, marker_lookup, marker_name = default, function_module, function_lookup, default_kind
                            else:
                                marker, marker_module, marker_lookup, marker_name = next(
                                    ((item, owner, scope, kind) for item, owner, scope in reversed(metadata)
                                     if (kind := call_name(item, owner, scope, resolve_import)) in markers),
                                    (None, function_module, function_lookup, ""))
                            if marker_name == "Depends":
                                if not collect_dependency(marker, marker_module, marker_lookup, seen,
                                                          (annotation, annotation_module, annotation_lookup)):
                                    parameters.append(Field(parameter.arg, source_text(parameter.annotation),
                                                            location="unresolved", notes="依赖参数未解析"))
                                continue
                            if unresolved:
                                parameters.append(Field(parameter.arg, source_text(parameter.annotation),
                                                        location="unresolved", notes="参数类型别名未解析"))
                                continue
                            annotation_name = source_text(annotation)
                            annotation_bindings = bindings_by_module[annotation_module]
                            resolved_annotation, _ = resolve_symbol(annotation, annotation_module, annotation_lookup, resolve_import)
                            if resolved_annotation in {"fastapi.Request", "starlette.requests.Request", "fastapi.Response",
                                                       "starlette.responses.Response", "fastapi.BackgroundTasks"}:
                                continue
                            field = Field(parameter.arg, annotation_name, required=is_required(default, default_kind))
                            field.example = literal_default(default, default_kind)
                            direct_schema = "python:" + resolved_annotation
                            field.schema_id = (direct_schema if direct_schema in schemas else
                                               resolve_schema_id(annotation, annotation_module, annotation_bindings,
                                                                 by_name, schemas, annotation_lookup, resolve_import))
                            location = parameter_location(marker_name)
                            if marker_name == "Query":
                                if field.schema_id in schema_declarations:
                                    query_schema_ids.add(field.schema_id)
                                    parameters.extend(query_model_fields(schemas[field.schema_id],
                                                                        schema_declarations[field.schema_id],
                                                                        histories_by_module, constants, resolve_import))
                                    continue
                                if isinstance(annotation, (ast.Name, ast.Attribute)):
                                    type_name = resolved_annotation.rsplit(".", 1)[-1]
                                    if (type_name[:1].isupper() and type_name not in SCALARS | {"Any", "Decimal"}
                                            and resolved_annotation not in enum_types):
                                        parameters.append(replace(field, location="unresolved", notes="查询类型未解析"))
                                        continue
                            if isinstance(marker, ast.Call):
                                alias = next((keyword.value.value for keyword in marker.keywords
                                              if keyword.arg == "alias" and isinstance(keyword.value, ast.Constant)), None)
                                field.wire_name = str(alias) if alias is not None else ""
                            if location == "body" or field.schema_id and location != "query":
                                body_fields.append(field)
                            elif field.schema_id and field.type_name not in SCALARS:
                                body_fields.append(field)
                            else:
                                field.location = location
                                if field.location == "query" and field.name in path_parameters:
                                    field.location = "path"
                                if field.location == "path":
                                    field.required = True
                                if field.location == "header" and not field.wire_name:
                                    convert = next((keyword.value.value for keyword in marker.keywords
                                                    if keyword.arg == "convert_underscores" and isinstance(keyword.value, ast.Constant)), True)
                                    field.wire_name = field.name.replace("_", "-") if convert else field.name
                                parameters.append(field)
                            if location == "body" and isinstance(marker, ast.Call):
                                embed_body = embed_body or any(keyword.arg == "embed" and isinstance(keyword.value, ast.Constant)
                                                               and keyword.value.value is True for keyword in marker.keywords)

                    def collect_dependency(marker, dependency_module, dependency_lookup, seen, fallback=None):
                        dependency = marker.args[0] if marker.args else next(
                            (item.value for item in marker.keywords if item.arg == "dependency"), None)
                        if fallback is not None and (dependency is None or
                                                     isinstance(dependency, ast.Constant) and dependency.value is None):
                            dependency, dependency_module, dependency_lookup = fallback
                        name, binding = resolve_symbol(dependency, dependency_module, dependency_lookup, resolve_import)
                        if binding is None or binding is UNBOUND_ASSIGNMENT:
                            return False
                        target, scope = binding
                        if target in seen:
                            return False
                        owner = name.rsplit(".", 1)[0]
                        if isinstance(target, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            collect(target, owner, scope, seen | {target})
                            return True
                        if isinstance(target, ast.ClassDef) and not (target.decorator_list or target.keywords):
                            methods = {item.name: item for item in target.body
                                       if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))}
                            initializer = methods.get("__init__")
                            if "__new__" in methods:
                                return False
                            if isinstance(initializer, ast.FunctionDef) and not initializer.decorator_list:
                                collect(initializer, owner, scope, seen | {target}, constructor=True)
                                return True
                            return initializer is None and not target.bases
                        return False

                    collect(node, module, lookup, {node})
                    declared = dependency_calls(decorator, module, lookup, resolve_import)
                    for marker, dependency_module, dependency_lookup in [*declared, *inherited]:
                        if not collect_dependency(marker, dependency_module, dependency_lookup, {node}):
                            print(f"Warning: unresolved FastAPI dependency at {path}:{node.lineno}", file=sys.stderr)
                    parameters = list({(field.location, field.wire_name or field.name): field
                                       for field in parameters}.values())
                    response_node = next((keyword.value for keyword in decorator.keywords if keyword.arg == "response_model"), node.returns)
                    response_type = source_text(response_node)
                    response_schema_id = resolve_schema_id(response_node, module, bindings, by_name, schemas, lookup, resolve_import)
                    request_body = body_fields[0] if len(body_fields) == 1 and not embed_body else None
                    if body_fields and request_body is None:
                        schema_name = node.name + "RequestBody"
                        schema_id = "python:" + module + "." + schema_name + ":" + str(node.lineno)
                        schemas[schema_id] = Schema(schema_id, schema_name, logical_names[module] + "." + schema_name, "", body_fields)
                        request_body = Field("request", schema_name, required=any(field.required for field in body_fields),
                                             schema_id=schema_id)
                    content_type = ("application/json" if request_body else
                                    "multipart/form-data" if any(field.location == "file" for field in parameters) else
                                    "application/x-www-form-urlencoded" if any(field.location == "form" for field in parameters) else "")
                    for method in methods:
                        endpoints.append(Endpoint(node.name, ast.get_docstring(node) or node.name, method, route_path, parameters,
                                                      request_body, response_type, str(path) + ":" + str(node.lineno),
                                                      content_type, response_schema_id,
                                                      query_schema_ids=tuple(sorted(query_schema_ids))))
    return ApiDocument(1, "python", "fastapi", sorted(endpoints, key=lambda item: (item.path, item.method, item.name)), schemas).normalized()
