"""Source-anchored repository context for Project Docs."""

import json
import os
import re
import subprocess
from pathlib import Path

from discovery import CLASS_KINDS, select_engine
from tree_sitter_engine import extract_symbols, load_parsers, walk_source_files


SOURCE_SUFFIXES = {".java", ".kt", ".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".php", ".sql", ".xml", ".yml", ".yaml", ".properties"}
SKIP_DIRS = {".git", ".codegraph", ".ua", ".understand-anything", "node_modules", "build", "dist", "target", ".venv", "venv", "__pycache__"}
DECLARATION = re.compile(r"\b(class|interface|enum|record|struct|trait|protocol|def|function|func)\s+([A-Za-z_$][\w$]*)")
GO_DECLARATION = re.compile(r"\btype\s+([A-Za-z_]\w*)\s+(struct|interface)\b")
ROUTE = re.compile(r"(?:@(?:app|router)\.(?:get|post|put|delete|patch)|\b(?:app|router)\.(?:get|post|put|delete|patch))\s*\(\s*['\"]([^'\"]+)['\"]")
JAVA_MAPPING = re.compile(r"(?m)^[ \t]*@(?:HttpApi)?(?:Request|Get|Post|Put|Delete|Patch)Mapping\s*\(([^)]*)\)", re.DOTALL)
JAVA_ROUTE_NAMED = re.compile(r"\b(?:value|path)\s*=\s*(['\"])(.*?)\1", re.DOTALL)
JAVA_ROUTE_DIRECT = re.compile(r"\s*(['\"])(.*?)\1", re.DOTALL)
TABLE = re.compile(r"(?:\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?|@TableName\s*\(\s*['\"])([A-Za-z_][\w.]*)", re.IGNORECASE)


def _head(root):
    result = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else ""


def _project_changes(root, base=None):
    """Return project paths changed since base, including uncommitted files."""
    commands = []
    if base:
        commands.append(["diff", "--relative", "--no-renames", "--name-only", "-z", base, "HEAD", "--", "."])
    commands.extend((["diff", "--cached", "--relative", "--no-renames", "--name-only", "-z", "--", "."],
                     ["diff", "--relative", "--no-renames", "--name-only", "-z", "--", "."],
                     ["ls-files", "--others", "--exclude-standard", "-z", "--", "."]))
    changed = set()
    for arguments in commands:
        result = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True)
        if result.returncode:
            return None
        changed.update(path.decode("utf-8", errors="replace") for path in result.stdout.split(b"\0") if path)
    return {path for path in changed if not any(part in SKIP_DIRS for part in Path(path).parts)}


def _graph_status(root, graph_hash):
    if not graph_hash:
        return {"fresh": False, "reason": "missing source revision"}
    resolved = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "--end-of-options",
                               f"{graph_hash}^{{commit}}"], capture_output=True, text=True)
    if resolved.returncode:
        return {"fresh": False, "reason": "unresolvable source revision"}
    changes = _project_changes(root, resolved.stdout.strip())
    if changes is None:
        return {"fresh": False, "reason": "cannot inspect source changes"}
    if changes:
        return {"fresh": False, "reason": "source changed", "changedFiles": sorted(changes)}
    return {"fresh": True, "reason": "source unchanged"}


def _fresh_graph_nodes(root):
    ua = root / ".ua"
    if not ua.is_dir():
        ua = root / ".understand-anything"
    path = ua / "knowledge-graph.json"
    if not path.is_file():
        return None
    try:
        graph = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not _graph_status(root, graph.get("project", {}).get("gitCommitHash"))["fresh"]:
        return None
    return graph.get("nodes", [])


def build_context(root):
    """Inventory all relevant source files; never silently cap the list."""
    root = Path(root).resolve()
    files = [path.relative_to(root).as_posix() for path in walk_source_files([root], sorted(SOURCE_SUFFIXES))
             if path.is_file() and not any(part in SKIP_DIRS for part in path.relative_to(root).parts)]

    context = {"version": 1, "project": root.name, "gitCommitHash": _head(root), "files": sorted(files),
               "packages": sorted({str(Path(name).parent).replace("\\", "/") for name in files}),
               "symbols": [], "routes": [], "configKeys": [], "tables": []}
    parsers = load_parsers()
    for relative in context["files"]:
        path = root / relative
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            continue
        if path.suffix in {".java", ".kt"}:
            source_text = "\n".join(lines)
            for match in JAVA_MAPPING.finditer(source_text):
                route = JAVA_ROUTE_NAMED.search(match[1]) or JAVA_ROUTE_DIRECT.match(match[1])
                if route:
                    context["routes"].append({"value": route[2], "path": relative,
                                              "line": source_text.count("\n", 0, match.start()) + 1})
        parser = parsers.get(path.suffix)
        if parser:
            try:
                source = path.read_bytes()
                node = parser["parser"].parse(source).root_node
                for kind, name, line_number, package in extract_symbols(node, source, parser):
                    context["symbols"].append({"name": name, "kind": kind, "path": relative,
                                               "line": line_number, "package": package, "source": "tree-sitter"})
            except (OSError, UnicodeError, ValueError):
                parser = None
        yaml_keys = []
        for number, line in enumerate(lines, 1):
            stripped = line.lstrip()
            if stripped.startswith(("//", "#", "*", "--")):
                continue
            if not parser:
                for match in DECLARATION.finditer(line):
                    context["symbols"].append({"name": match[2], "kind": match[1], "path": relative, "line": number, "source": "line-scan"})
                for match in GO_DECLARATION.finditer(line):
                    context["symbols"].append({"name": match[1], "kind": match[2], "path": relative, "line": number, "source": "line-scan"})
            for match in ROUTE.finditer(line):
                context["routes"].append({"value": match[1], "path": relative, "line": number})
            for match in TABLE.finditer(line):
                context["tables"].append({"name": match[1], "path": relative, "line": number})
            if path.suffix == ".properties":
                match = re.match(r"\s*([\w.-]+)\s*[=:]", line)
                if match:
                    context["configKeys"].append({"key": match[1], "path": relative, "line": number})
            elif path.suffix in {".yml", ".yaml"}:
                match = re.match(r"^(\s*)([\w.-]+)\s*:", line)
                if match:
                    level = len(match[1].expandtabs(2)) // 2
                    yaml_keys = yaml_keys[:level] + [match[2]]
                    context["configKeys"].append({"key": ".".join(yaml_keys), "path": relative, "line": number})
    ua = root / ".ua"
    if not ua.is_dir() and (root / ".understand-anything").is_dir():
        ua = root / ".understand-anything"
    warnings = []
    if context["gitCommitHash"] and _project_changes(root):
        warnings.append("working tree differs from HEAD; cached graph or domain graph may be stale")
    context["graphStatus"] = {}
    for filename, field in (("knowledge-graph.json", "knowledgeGraph"), ("domain-graph.json", "domainGraph")):
        path = ua / filename
        if not path.is_file():
            continue
        try:
            graph = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            warnings.append(f"{filename}: {error}")
            continue
        graph_hash = graph.get("project", {}).get("gitCommitHash", "")
        status = _graph_status(root, graph_hash)
        context["graphStatus"][field] = status
        if not status["fresh"]:
            warnings.append(f"{filename} is stale or unverified: {status['reason']}")
        context[field] = graph
    context["stats"] = {"files": len(files), "symbols": len(context["symbols"]), "routes": len(context["routes"]),
                        "configKeys": len(context["configKeys"]), "tables": len(context["tables"]),
                        "graphNodes": len(context.get("knowledgeGraph", {}).get("nodes", [])), "graphEdges": len(context.get("knowledgeGraph", {}).get("edges", []))}
    context["warnings"] = warnings
    return context
