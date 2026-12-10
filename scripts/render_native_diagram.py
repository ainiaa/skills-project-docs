#!/usr/bin/env python3
"""Validate and export an existing native diagram with its official engine."""

import argparse
from contextlib import ExitStack
import ctypes
from dataclasses import dataclass
import errno
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from architecture_ir import _check_evidence
from diagram_render_receipt import PLANTUML_INCLUDE, render_receipt
from drawio_quality import check_drawio_quality, drawio_material, read_drawio_pages
from generate_architecture import (EXPORT_FORMATS, READ_CHECKED_EXPORTS, _check_diagram, _check_export,
                                   _relocate_archify_receipt, _render_export)
from engine_paths import find_engine, prepare_runtime
from export_file_checks import drawio_svg_content
from python_runtime import require_python


EXTENSIONS = {"mermaid": ".mmd", "plantuml": ".puml", "drawio": ".drawio",
              "archify": ".archify.json"}
INCLUDE_INDEX = Path('.native-includes.json')
NATIVE_INDEX = Path('.native-delivery.json')
BINARIES = {"mermaid": "mmdc", "plantuml": "plantuml", "drawio": "drawio",
            "archify": "archify"}
PROVENANCE = {"EXTRACTED", "INFERRED", "AMBIGUOUS"}
START_UML = re.compile(r"^@startuml(?:\(id=([^)]*)\))?")
MERMAID_HEADER = re.compile(
    r"(?:flowchart(?:-elk)?|graph)(?:\s+(?:TB|TD|BT|RL|LR))?|"
    r"classDiagram(?:-v2)?|sequenceDiagram|erDiagram|stateDiagram(?:-v2)?|"
    r"gantt|journey|mindmap|timeline|pie(?:\s+showData)?|"
    r"C4(?:Context|Container|Component|Dynamic|Deployment)"
)
MERMAID_DECORATION = re.compile(r"^(?:classDef\s+\S+\s+|style\s+\S+\s+|linkStyle\s+\S+\s+)|^direction\s+(?:TB|TD|BT|RL|LR)$")
MERMAID_FLOW_NODE_ID = r"[./:-]*\w[\w./:-]*"
MERMAID_FLOW_CLASS = re.compile(
    rf"class\s+{MERMAID_FLOW_NODE_ID}(?:\s*,\s*{MERMAID_FLOW_NODE_ID})*\s+[\w-]+(?:\s*,\s*[\w-]+)*")
MERMAID_NODE = re.compile(MERMAID_FLOW_NODE_ID)
MERMAID_LAYOUT_LINK = re.compile(rf"({MERMAID_FLOW_NODE_ID})\s*~{{3,}}\s*({MERMAID_FLOW_NODE_ID})")
MERMAID_FLOW_LINK = re.compile(r"--+(?:>|[ox])|-{3,}|-\.+-+(?:>|[ox])?|\.+-+(?:>|[ox])|==+>|={3,}|~{3,}")
MERMAID_CONDITION_START = re.compile(r"(?<![-=])(?:--|-\.|==)\s+")
MERMAID_SEQUENCE_FACT = re.compile(
    r"^(?:participant|actor|alt|else|opt|loop|par|and|critical|option|break|activate|deactivate|note|create|destroy)\b",
    re.IGNORECASE)
ARCHIFY_MATERIAL = {
    "architecture": ("components", "boundaries", "connections"),
    "workflow": ("lanes", "phases", "groups", "nodes", "edges", "mainPath"),
    "sequence": ("participants", "segments", "messages", "activations"),
    "dataflow": ("stages", "nodes", "flows"),
    "lifecycle": ("lanes", "states", "transitions", "mainPath"),
    "erd": ("entities", "relationships"),
    "tree": ("nodes",),
    "class": ("types", "relationships"),
    "timeline": ("lanes", "events"),
    "waterfall": ("spans",),
}
ARCHIFY_TYPES = set(ARCHIFY_MATERIAL)
ARCHIFY_REQUIRED_MATERIAL = {"erd": "entities", "tree": "nodes", "class": "types",
                             "timeline": "events", "waterfall": "spans"}


def _result(ok, engine, artifacts=(), **extra):
    print(json.dumps({"valid": ok, "engine": engine, "artifacts": [str(path) for path in artifacts],
                      "sourceEvidence": "not_checked", "visualReview": "required", **extra},
                     ensure_ascii=False, indent=2))
    return 0 if ok else 1


def _archify_export(binary, html, output, formats, *, read_checks=None):
    node = shutil.which("node")
    if not node:
        return [], "Node.js is required for Archify viewer exports"
    with tempfile.TemporaryDirectory(dir=output) as directory:
        command = [node, str(Path(__file__).with_name("export_archify.mjs")), binary,
                   str(html), directory, *formats]
        try:
            process = subprocess.run(command, text=True, capture_output=True, timeout=180)
            if process.returncode:
                return [], process.stderr.strip() or f"Archify viewer exited {process.returncode}"
            for fmt in formats:
                source = Path(directory) / f"architecture.archify.{fmt}"
                checks = read_checks.setdefault(f"diagram.archify.{fmt}", {}) if read_checks is not None and fmt in READ_CHECKED_EXPORTS else None
                error = _check_export(source, fmt, checks=checks)
                if error:
                    return [], f"{fmt}: {error}"
            paths = []
            for fmt in formats:
                source = Path(directory) / f"architecture.archify.{fmt}"
                target = output / f"diagram.archify.{fmt}"
                source.replace(target)
                paths.append(target)
            return paths, None
        except (OSError, subprocess.TimeoutExpired) as error:
            return [], str(error)


def _selected_plantuml_lines(lines, selection):
    if selection is None:
        return list(enumerate(lines, 1))
    kind, value = selection
    if kind == "sub":
        selected = []
        inside = False
        found = False
        for number, line in enumerate(lines, 1):
            text = line.strip()
            if text.startswith("!startsub "):
                inside = text.partition(" ")[2].strip() == value
                found |= inside
            elif text == "!endsub":
                inside = False
            elif inside:
                selected.append((number, line))
        return selected if found else None
    blocks = []
    start = None
    block_id = None
    for number, line in enumerate(lines, 1):
        match = START_UML.match(line.strip())
        if match:
            start, block_id = number, match[1]
        elif line.strip().startswith("@enduml") and start is not None:
            blocks.append((start, number, block_id))
            start = None
    selected = next((block for index, block in enumerate(blocks)
                     if str(index) == value or block[2] == value), None)
    if selected is None:
        return None
    return [(number, lines[number - 1]) for number in range(selected[0] + 1, selected[1])]


def _plantuml_refs(source, rewrites=None, *, read_bytes=Path.read_bytes, aliases=None):
    """Inventory local include contents; report includes that cannot be inspected."""
    base = source.resolve().parent
    refs = {}
    untracked = []
    included_files = set()

    def scan(path, prefix, active, selection=None):
        key = (path, selection)
        if key in active:
            untracked.append(prefix + ":cycle")
            return
        active = active | {key}
        lines = _selected_plantuml_lines(read_bytes(path).decode("utf-8").splitlines(), selection)
        if lines is None:
            untracked.append(prefix + ":selection")
            return
        for number, line in lines:
            value = line.strip()
            ref = f"{prefix}line:{number}"
            match = PLANTUML_INCLUDE.match(value)
            if match:
                directive, target = match.groups()
                if directive == "includeurl" or target.startswith(("<", "http://", "https://")):
                    untracked.append(ref)
                    continue
                filename, separator, fragment = target.partition("!")
                target = filename.strip().strip('"\'')
                if directive == "includesub" and not separator:
                    untracked.append(ref)
                    continue
                original = path.parent / target
                included = original.resolve()
                if not included.is_relative_to(base) or not included.is_file():
                    untracked.append(ref)
                    continue
                if aliases is not None:
                    aliases[original] = included
                included_files.add(included)
                relative = included.relative_to(base).as_posix()
                if rewrites is not None and (Path(target).is_absolute() or Path(os.path.abspath(original)) != included):
                    portable = Path(os.path.relpath(included, path.parent)).as_posix()
                    start = len(line) - len(line.lstrip()) + match.start(2) + filename.index(target)
                    rewrites.setdefault(path, {})[number] = (start, start + len(target), portable)
                selected = (("sub" if directive == "includesub" else "block", fragment)
                            if separator else None)
                scan(included, f"include:{relative}:", active, selected)
                continue
            if not value or value in {"{", "}"} or value.startswith(("'", "//", "@startuml", "@enduml",
                                                                        "!pragma", "title ", "skinparam ",
                                                                        "hide ", "LAYOUT_", "left to right direction",
                                                                        "legend", "endlegend", "!startsub", "!endsub")):
                continue
            refs[ref] = value

    scan(source.resolve(), "", set())
    return refs, untracked, sorted(included_files)


def _untracked_includes(source):
    return _plantuml_refs(source)[1]


def _copy_plantuml(data, destination, rewrites):
    if not rewrites:
        destination.write_bytes(data)
        return
    lines = data.decode("utf-8").splitlines(keepends=True)
    for number, (start, end, replacement) in rewrites.items():
        line = lines[number - 1]
        lines[number - 1] = line[:start] + replacement + line[end:]
    destination.write_bytes("".join(lines).encode("utf-8"))


def _mermaid_top_level(line):
    brackets = []
    quoted = escaped = edge_label = False
    for index, char in enumerate(line):
        if quoted:
            if char == '"' and not escaped:
                quoted = False
            escaped = char == "\\" and not escaped
        elif char == '"':
            quoted = True
        elif char == "|" and not brackets and (edge_label or line[:index].rstrip().endswith((">", "-", ".", "="))):
            edge_label = not edge_label
        elif edge_label:
            continue
        elif char in "([{":
            brackets.append({"(": ")", "[": "]", "{": "}"}[char])
        elif brackets and char == brackets[-1]:
            brackets.pop()
        elif not brackets:
            yield index, char


def _mermaid_statements(line):
    start = 0
    for index, char in _mermaid_top_level(line):
        if char == ";":
            yield line[start:index].strip()
            start = index + 1
    yield line[start:].strip()


@dataclass(frozen=True)
class MermaidInventory:
    statements: dict
    unchecked: list
    compound: list


def _mermaid_inventory(text):
    rows = {}
    declared_nodes = set()
    frontmatter = saw_header = flowchart = False
    diagram_kind = ""
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if line == "---" and not saw_header:
            frontmatter = not frontmatter
            continue
        if frontmatter or not line or line.startswith(("%%", "'", "//")):
            continue
        for statement in _mermaid_statements(line):
            if not statement or statement in {"{", "}"}:
                continue
            if statement.startswith(("%%", "//")):
                break
            if not saw_header:
                saw_header = True
                if MERMAID_HEADER.fullmatch(statement):
                    diagram_kind = statement.split()[0]
                    flowchart = diagram_kind in {"flowchart", "flowchart-elk", "graph"}
                    continue
                if statement.startswith("pie title "):
                    continue
            if statement == "end" and (flowchart or diagram_kind == "sequenceDiagram"):
                continue
            if flowchart and MERMAID_FLOW_CLASS.fullmatch(statement):
                continue
            if MERMAID_DECORATION.match(statement) or not flowchart and statement.startswith("title "):
                continue
            if diagram_kind == "sequenceDiagram" and re.match(r"^(?:rect\s+|autonumber(?:\s|$))", statement):
                continue
            unchecked, compound, layout_nodes = False, False, None
            if flowchart:
                syntax = "".join(char for _, char in _mermaid_top_level(statement))
                segments = MERMAID_FLOW_LINK.split(syntax)
                linked = len(segments) > 1
                if linked:
                    # The text in `A -- condition --> B` precedes the terminal arrow token.
                    segments[:-1] = [MERMAID_CONDITION_START.split(part, maxsplit=1)[0] for part in segments[:-1]]
                compound = len(segments) > 2 or (linked and any("&" in segment for segment in segments))
                if layout := MERMAID_LAYOUT_LINK.fullmatch(statement):
                    layout_nodes = layout.groups()
                elif linked or MERMAID_NODE.fullmatch(syntax.strip().split(":::", 1)[0]) or statement.startswith("subgraph "):
                    # Shape labels have been removed from syntax. Only complete endpoint IDs declare nodes here.
                    for segment in segments:
                        for token in segment.split("&"):
                            node = token.strip().split(":::", 1)[0]
                            if MERMAID_NODE.fullmatch(node):
                                declared_nodes.add(node)
                else:
                    unchecked = True
            elif diagram_kind == "sequenceDiagram":
                message, colon, _ = statement.partition(":")
                unchecked = not (MERMAID_SEQUENCE_FACT.match(statement) or colon and re.search(r"[-<]+[>x)]", message))
            rows.setdefault(number, []).append((statement, unchecked, compound, layout_nodes))

    inventory = MermaidInventory({}, [], [])
    for number, entries in rows.items():
        material = [entry for entry in entries if entry[3] is None or not set(entry[3]) <= declared_nodes]
        for index, (statement, unchecked, compound, _) in enumerate(material, 1):
            ref = f"line:{number}" if len(material) == 1 else f"line:{number}:statement:{index}"
            inventory.statements[ref] = statement
            if unchecked:
                inventory.unchecked.append(ref)
            if compound:
                inventory.compound.append(ref)
    return inventory


def _material_refs(source, engine, diagram_type, *, drawio_items=None, diagram_text=None, plantuml_refs=None):
    """Identify authored diagram statements whose source claims need anchors."""
    if engine == "plantuml":
        return _plantuml_refs(source)[0] if plantuml_refs is None else plantuml_refs
    if engine == "mermaid":
        text = source.read_text(encoding="utf-8") if diagram_text is None else diagram_text
        return _mermaid_inventory(text).statements
    if engine == "drawio":
        items = drawio_material(read_drawio_pages(source.read_bytes())) if drawio_items is None else drawio_items
        return {ref: material for ref, (_, material) in items.items()}
    payload = json.loads(source.read_text(encoding="utf-8") if diagram_text is None else diagram_text)
    if not isinstance(payload, dict):
        raise ValueError("Archify diagram must be a JSON object")
    required = ARCHIFY_REQUIRED_MATERIAL.get(diagram_type)
    if required and not payload.get(required):
        raise ValueError(f"Archify {required} must be a non-empty array")
    collections = [(f"/{key}", payload.get(key, []))
                   for key in (*ARCHIFY_MATERIAL.get(diagram_type, ()), "cards")]
    if diagram_type == "workflow" and "semanticChecks" in payload:
        checks = payload["semanticChecks"]
        if not isinstance(checks, dict):
            raise ValueError("Archify semanticChecks must be an object")
        collections.extend(("/semanticChecks/" + key.replace("~", "~0").replace("/", "~1"), items)
                           for key, items in checks.items())
    refs = {}
    for pointer, items in collections:
        if not isinstance(items, list):
            raise ValueError(f"Archify {pointer} must be an array")
        for index, item in enumerate(items):
            refs[f"{pointer}/{index}"] = json.dumps(item, ensure_ascii=False)
    return refs


def _validate_source_manifest(path, root, source, engine, actual_type, *, drawio_xml=None, drawio_pages=None,
                              source_bytes=None, manifest_bytes=None, plantuml_refs=None, mermaid_inventory=None,
                              read_source=None):
    try:
        manifest = json.loads(path.read_bytes() if manifest_bytes is None else manifest_bytes)
        frozen = drawio_xml if source_bytes is None else source_bytes
        diagram_text = source.read_text(encoding="utf-8") if frozen is None else frozen.decode("utf-8")
    except (OSError, UnicodeError, ValueError) as error:
        return None, [f"evidence manifest or native source is unreadable: {error}"]
    if not isinstance(manifest, dict):
        return None, ["evidence manifest must be an object"]
    problems = []
    version = manifest.get("version")
    if type(version) is not int or version not in (1, 2):
        problems.append("evidence manifest version must be 1 or 2")
        version = None
    if manifest.get("engine") != engine:
        problems.append(f"evidence manifest engine must be {engine}")
    diagram_type = manifest.get("diagramType")
    if not isinstance(diagram_type, str) or not diagram_type.strip():
        problems.append("evidence manifest diagramType must be non-empty")
    elif actual_type and diagram_type != actual_type:
        problems.append(f"evidence manifest diagramType must be {actual_type}")
    claims = manifest.get("claims")
    if not isinstance(claims, list) or not claims:
        problems.append("evidence manifest claims must be a non-empty list")
        claims = []
    material, aliases, visible_refs = {}, {}, None
    if version == 2:
        try:
            items = None
            if engine == "drawio":
                pages = read_drawio_pages(diagram_text) if drawio_pages is None else drawio_pages
                items = drawio_material(pages)
                visible_refs = drawio_material(pages, visible_only=True)
                if len(pages) > 1:
                    for canonical, (ident, _) in items.items():
                        aliases.setdefault(f"cell:{ident}", []).append(canonical)
            if engine == "mermaid":
                inventory = mermaid_inventory or _mermaid_inventory(diagram_text)
                material = inventory.statements
                visible_refs = material.keys() - set(inventory.unchecked)
            else:
                material = _material_refs(source, engine, actual_type, drawio_items=items,
                                          diagram_text=diagram_text, plantuml_refs=plantuml_refs)
        except (OSError, UnicodeError, ValueError, ET.ParseError) as error:
            problems.append(f"native source cannot be inventoried: {error}")
    covered = set()
    for index, claim in enumerate(claims):
        label = f"claims[{index}]"
        if not isinstance(claim, dict):
            problems.append(f"{label}: expected object")
            continue
        statement = claim.get("statement")
        if not isinstance(statement, str) or not statement.strip():
            problems.append(f"{label}: statement must be non-empty")
        ref = claim.get("artifactRef")
        if isinstance(ref, str) and ref in aliases:
            matches = aliases[ref]
            if len(matches) != 1:
                problems.append(f"{label}: ambiguous draw.io artifactRef {ref}; specify the page")
                continue
            ref = matches[0]
        valid_ref = isinstance(ref, str) and ref in material
        artifact_quote = claim.get("artifactQuote")
        if (not isinstance(artifact_quote, str) or not artifact_quote.strip() or
                (artifact_quote not in diagram_text and
                 not (version == 2 and valid_ref and artifact_quote in material[ref]))):
            problems.append(f"{label}: artifactQuote must occur verbatim in native source")
        if not isinstance(claim.get("provenance"), str) or claim["provenance"] not in PROVENANCE:
            problems.append(f"{label}: provenance must be EXTRACTED, INFERRED, or AMBIGUOUS")
        cited_lines = _check_evidence(claim.get("evidence"), root, label, problems, read_source=read_source)
        if version == 2:
            if not valid_ref:
                problems.append(f"{label}: artifactRef is not a material diagram item: {ref}")
            else:
                covered.add(ref)
                value = material[ref]
                if engine == "mermaid" and isinstance(artifact_quote, str) and artifact_quote.endswith(";"):
                    value += ";" if value + ";" in diagram_text else ""
                if isinstance(artifact_quote, str) and artifact_quote not in value:
                    problems.append(f"{label}: artifactQuote must occur in {ref}")
            if (claim.get("provenance") == "EXTRACTED" and cited_lines and
                    isinstance(statement, str) and statement.strip() and not any(
                        statement in line for line in cited_lines)):
                problems.append(f"{label}: EXTRACTED statement is not literal on cited source lines")
    if version == 2:
        missing = sorted(set(material if visible_refs is None else visible_refs) - covered)
        if missing:
            problems.append("evidence manifest lacks claims for: " + ", ".join(missing))
    return manifest, problems


def _file_digest(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def _previous_includes(directory):
    index = directory / INCLUDE_INDEX
    if index.is_symlink() or (index.exists() and not index.is_file()):
        raise OSError(f'invalid native include inventory: {index}')
    if not index.exists():
        return {}
    try:
        document = json.loads(index.read_text(encoding='utf-8'))
        files = document['files']
        if document['schemaVersion'] != 1 or not isinstance(files, dict):
            raise ValueError('unsupported native include inventory')
        owned = {}
        for relative, digest in files.items():
            name = Path(relative)
            if (not relative or '\x00' in relative or not name.parts or name.anchor or '..' in name.parts
                    or name.as_posix() != relative or name in {INCLUDE_INDEX, NATIVE_INDEX}
                    or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)):
                raise ValueError('invalid managed include path or digest')
            owned[name] = digest
        return owned
    except (KeyError, TypeError, ValueError) as error:
        raise OSError(f'invalid native include inventory: {index}') from error


def _native_names(engine):
    names = {"diagram" + EXTENSIONS[engine], "diagram.evidence.json", f"diagram.{engine}.render.json",
             *(f"diagram.{engine}.{fmt}" for fmt in EXPORT_FORMATS[engine])}
    if engine == "archify":
        names.update(("diagram.archify.html", "diagram.archify.delivery.json"))
    return names


def _export_page_name(engine, name):
    formats = {"drawio": "svg|png|jpg", "plantuml": "svg|png|pdf"}.get(engine)
    return bool(formats and re.fullmatch(rf"diagram\.{engine}\.page-[1-9][0-9]*\.({formats})", name))


def _plantuml_exports(executable, source, output, formats, read_checks):
    """Check engine-numbered SVGs and require each requested format for every diagram."""
    count = None
    artifacts = []
    for fmt in dict.fromkeys(("svg", *formats)):
        with tempfile.TemporaryDirectory(dir=output) as directory:
            try:
                command = [executable, "--ignore-startuml-filename", "--format", fmt,
                           "--output-dir", directory, str(source)]
                result = subprocess.run(command, text=True, capture_output=True, timeout=120)
                if result.returncode:
                    return count, [], result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
                files = list(Path(directory).glob(f"*.{fmt}"))
                names = [source.stem + (f"_{index:03d}" if index else "") for index in range(len(files))]
                expected = {f"{name}.{fmt}" for name in names}
                if not files or {file.name for file in files} != expected:
                    return count, [], f"PlantUML produced missing or unexpected numbered {fmt} files"
                if count is not None and len(files) != count:
                    return count, [], f"PlantUML expected {count} {fmt} outputs, found {len(files)}"
                for index, name in enumerate(names, 1):
                    produced = Path(directory) / f"{name}.{fmt}"
                    page = f".page-{index}" if len(files) > 1 else ""
                    target = output / f"diagram.plantuml{page}.{fmt}"
                    receipt = read_checks.setdefault(target.name, {}) if fmt == "pdf" else None
                    error = _check_export(produced, fmt, checks=receipt)
                    if error:
                        return count, [], f"PlantUML {fmt} diagram {index}: {error}"
                    if fmt in formats:
                        produced.replace(target)
                        artifacts.append(target)
                count = len(files)
            except (OSError, subprocess.TimeoutExpired) as error:
                return count, [], str(error)
    return count, artifacts, None


def _previous_native(directory):
    index = directory / NATIVE_INDEX
    if index.is_symlink() or (index.exists() and not index.is_file()):
        raise OSError(f"invalid native delivery inventory: {index}")
    if not index.exists():
        return {}
    try:
        record = json.loads(index.read_text(encoding="utf-8"))
        engines = record["engines"]
        if type(record["schemaVersion"]) is not int or record["schemaVersion"] != 1 or not isinstance(engines, dict):
            raise ValueError("unsupported native delivery inventory")
        seen = set()
        for engine, files in engines.items():
            if engine not in EXTENSIONS or not isinstance(files, dict):
                raise ValueError("invalid native delivery engine")
            for name, digest in files.items():
                if (name in seen or not (name in _native_names(engine) or _export_page_name(engine, name))
                        or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
                    raise ValueError("invalid managed artifact path or digest")
                seen.add(name)
        return {engine: {Path(name): digest for name, digest in files.items()} for engine, files in engines.items()}
    except (KeyError, TypeError, ValueError) as error:
        raise OSError(f"invalid native delivery inventory: {index}") from error


def _write_native_index(directory, engines):
    content = {"schemaVersion": 1, "engines": {
        engine: {path.as_posix(): digest for path, digest in files.items()} for engine, files in engines.items()
    }}
    (directory / NATIVE_INDEX).write_text(json.dumps(content, sort_keys=True) + "\n", encoding="utf-8")


def _directory_state(root):
    """Track writes and path changes without following links or hashing copied files."""
    top = root.lstat()
    entries = {}
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            item = path.lstat()
            entries[path.relative_to(root)] = (item.st_dev, item.st_ino, item.st_mode, item.st_size,
                                               item.st_mtime_ns, item.st_ctime_ns)
            if stat.S_ISDIR(item.st_mode):
                pending.append(path)
    # An exchange itself changes the root's ctime.
    return (top.st_dev, top.st_ino, top.st_mode, top.st_mtime_ns), entries


def _exchange_directories(staged, destination):
    """Commit two populated directories with the filesystem's atomic swap."""
    libc = ctypes.CDLL(None, use_errno=True)
    left, right = os.fsencode(staged), os.fsencode(destination)
    if sys.platform == 'darwin' and hasattr(libc, 'renamex_np'):
        swap = libc.renamex_np
        swap.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = swap(left, right, 2)  # RENAME_SWAP
    elif sys.platform == 'linux' and hasattr(libc, 'renameat2'):
        swap = libc.renameat2
        swap.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        result = swap(-100, left, -100, right, 2)  # AT_FDCWD, RENAME_EXCHANGE
    else:
        raise OSError(errno.ENOTSUP, 'atomic directory swap unavailable; use a new output directory')
    if result != 0:
        code = ctypes.get_errno()
        message = os.strerror(code)
        if code in (errno.ENOTSUP, errno.ENOSYS, errno.EINVAL, errno.EXDEV):
            message += '; atomic directory swap unavailable; use a new output directory'
        raise OSError(code, message, destination)


def main(argv=None):
    from lifecycle_record import _cleanup_or_warn, _record_lock

    require_python()
    prepare_runtime()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, choices=tuple(EXTENSIONS))
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--engine-cli", type=Path, help="require this official engine executable")
    parser.add_argument("--export", action="append", default=[],
                        help="requested output format; repeat for multiple formats")
    parser.add_argument("--render-receipt", action="store_true", help="bind the editable source and all requested exports")
    parser.add_argument("--flow-layout", action="store_true", help="reject overlapping draw.io flow nodes")
    parser.add_argument("--quality", choices=("standard", "showcase"),
                        help="override the quality profile declared by the Archify source")
    parser.add_argument("--repo-root", type=Path, help="Archify architecture repository evidence root")
    parser.add_argument("--source-repo", type=Path, help="repository whose code supports the diagram claims")
    parser.add_argument("--evidence", type=Path, help="JSON manifest linking native diagram text to source code")
    args = parser.parse_args(argv)
    engine = args.engine
    if args.flow_layout and engine != "drawio":
        parser.error("--flow-layout applies only to draw.io")
    source = args.input.resolve()
    output = args.output.resolve()
    if not source.is_file():
        parser.error(f"input file does not exist: {source}")
    required_suffix = ".json" if engine == "archify" else EXTENSIONS[engine]
    if not source.name.endswith(required_suffix):
        parser.error(f"{engine} input must end in {required_suffix}")
    formats = list(dict.fromkeys(args.export))
    if args.render_receipt and not formats:
        parser.error("--render-receipt requires at least one --export")
    invalid = [fmt for fmt in formats if fmt not in EXPORT_FORMATS[engine]]
    if invalid:
        parser.error(f"{engine} cannot export {invalid}; choose {EXPORT_FORMATS[engine]}")
    if args.repo_root and engine != "archify":
        parser.error("--repo-root applies only to Archify architecture")
    if args.quality not in (None, "standard") and engine != "archify":
        parser.error("--quality applies only to Archify")
    if bool(args.source_repo) != bool(args.evidence):
        parser.error("--source-repo and --evidence must be supplied together")
    captured, aliases = {}, {args.input.absolute(): source}

    def capture(path):
        if path not in captured:
            captured[path] = path.read_bytes()
        return captured[path]

    def read_anchor(path, original):
        aliases[original] = path
        return capture(path).decode("utf-8")

    try:
        source_bytes = capture(source)
        rewrites = {}
        plantuml_refs, untracked, includes = (_plantuml_refs(source, rewrites, read_bytes=capture, aliases=aliases)
                                              if engine == "plantuml" else (None, [], ()))
    except (OSError, UnicodeError, RuntimeError) as error:
        parser.error(f"native inputs are unreadable: {error}")
    diagram_type = None
    if engine == "archify":
        try:
            payload = json.loads(source_bytes)
        except (OSError, ValueError) as error:
            parser.error(f"Archify JSON is unreadable: {error}")
        diagram_type = payload.get("diagram_type") if isinstance(payload, dict) else None
        if not isinstance(diagram_type, str) or diagram_type not in ARCHIFY_TYPES:
            parser.error(f"unsupported Archify diagram_type: {diagram_type}")
        if args.repo_root and diagram_type != "architecture":
            parser.error("--repo-root applies only to Archify architecture")

    drawio_xml = drawio_pages = None
    if engine == "drawio":
        try:
            drawio_xml = source_bytes
            drawio_pages = read_drawio_pages(drawio_xml)
        except (OSError, ValueError, ET.ParseError) as error:
            quality = {"status": "fail", "problems": [str(error)], "unchecked": [],
                       "textMeasurement": "estimated", "visualReview": "required"}
            return _result(False, engine, drawioQuality=quality, officialCheck="not_run",
                           exportCheck="not_run", problems=quality["problems"])

    manifest = mermaid_inventory = None
    if args.source_repo:
        source_root = args.source_repo.resolve()
        aliases[args.source_repo.absolute()] = source_root
        if not source_root.is_dir():
            parser.error(f"source repository does not exist: {source_root}")
        manifest_path = args.evidence.resolve()
        aliases[args.evidence.absolute()] = manifest_path
        try:
            manifest_bytes = capture(manifest_path)
            if engine == "mermaid":
                mermaid_inventory = _mermaid_inventory(source_bytes.decode("utf-8"))
        except OSError as error:
            parser.error(f"evidence manifest is unreadable: {error}")
        manifest, problems = _validate_source_manifest(manifest_path, source_root,
                                                       source, engine, diagram_type,
                                                       drawio_pages=drawio_pages, source_bytes=source_bytes,
                                                       manifest_bytes=manifest_bytes, plantuml_refs=plantuml_refs,
                                                       mermaid_inventory=mermaid_inventory,
                                                       read_source=read_anchor)
        if problems:
            parser.error("; ".join(problems))

    untracked_includes = (untracked if manifest and manifest["version"] == 2
                          and engine == "plantuml" else [])
    mermaid_v2 = mermaid_inventory if manifest and manifest["version"] == 2 else None
    compound_statements = mermaid_v2.compound if mermaid_v2 else []
    unchecked_statements = mermaid_v2.unchecked if mermaid_v2 else []
    metadata = {"sourceEvidence": "anchors_validated" if manifest else "not_checked",
                "claimCoverage": ("partial" if untracked_includes or compound_statements or unchecked_statements else "complete"
                                  if manifest and manifest["version"] == 2 else "not_checked"),
                "claimSemantics": "not_proven" if manifest else "not_checked"}
    if untracked_includes:
        metadata["untrackedIncludes"] = untracked_includes
    if compound_statements:
        metadata["compoundStatements"] = compound_statements
    if unchecked_statements:
        metadata["uncheckedStatements"] = unchecked_statements
    if manifest:
        metadata.update({"claimCount": len(manifest["claims"]),
                         "declaredDiagramType": manifest["diagramType"]})
    if engine == "drawio":
        flow_layout = args.flow_layout or (manifest and manifest["diagramType"] in {"flowchart", "workflow", "bpmn-process"})
        quality = check_drawio_quality(drawio_xml, pages=drawio_pages, flow_layout=flow_layout)
        metadata["drawioQuality"] = quality
        if quality["status"] == "fail":
            return _result(False, engine, **metadata, officialCheck="not_run",
                           exportCheck="not_run", problems=quality["problems"])

        unresolved = [page.name for page in drawio_pages if page.unreadable]
        if unresolved:
            return _result(False, engine, **metadata, officialCheck="not_run", exportCheck="not_run",
                           problems=[f"draw.io page cannot be inspected: {name}" for name in unresolved])
        metadata["drawioPages"] = [{"id": page.id, "name": page.name, "index": index}
                                   for index, page in enumerate(drawio_pages, 1)]

    destination = output
    cleanup_warnings = []
    input_digests = {path: hashlib.sha256(data).hexdigest() for path, data in captured.items()}
    export_read_checks = {}

    def verify_inputs(verify_staged=False):
        try:
            for path, resolved in aliases.items():
                if path.resolve() != resolved:
                    raise OSError(f"native input resolution changed: {path}")
            checked = {**input_digests, **staged_inputs} if verify_staged else input_digests
            for path, digest in checked.items():
                if _file_digest(path) != digest:
                    raise OSError(f"native input changed before publication: {path}")
        except (OSError, RuntimeError) as error:
            metadata["inputCheck"] = "fail"
            if manifest:
                metadata["sourceEvidence"] = "stale"
            raise OSError(str(error)) from error

    def report(ok, artifacts=(), **extra):
        delivered, final_artifacts, publication = False, (), {}
        if ok:
            lock_target = destination.with_name(destination.name + ".native-publish")
            try:
                with _record_lock(lock_target, cleanup_warnings):
                    if args.render_receipt:
                        binding = output / f"diagram.{engine}.render.json"
                        exports = []
                        for path in artifacts:
                            if not path.name.startswith(f"diagram.{engine}.") or path.suffix[1:] not in formats:
                                continue
                            match = re.search(r"\.page-([1-9][0-9]*)\.", path.name)
                            index = int(match[1]) if match else None
                            pages = [str(index or 1)]
                            if drawio_pages:
                                pages = [drawio_pages[index - 1].id] if index else [page.id for page in drawio_pages]
                            exports.append((path, pages))
                        binding.write_text(render_receipt(engine, native, exports, dependencies=include_artifacts),
                                           encoding="utf-8")
                        artifacts = [*artifacts, binding]
                    delivered, final_artifacts, publication = publish(artifacts)
                    if delivered and args.render_receipt:
                        publication["renderReceipt"] = str(destination / binding.name)
            except OSError as error:
                publication = {"publicationCheck": "fail", "problems": [str(error)]}
        cleanup.close()
        if cleanup_warnings:
            publication["cleanupWarnings"] = cleanup_warnings
        if checked := {name: receipt for name, receipt in export_read_checks.items() if receipt}:
            publication["exportReadChecks"] = checked
            if extra.get("exportCheck") == "pass" and any(result["status"] == "unverified" for result in checked.values()):
                extra["exportCheck"] = "partial"
        return _result(delivered, engine, final_artifacts, **metadata, **extra, **publication)

    def export_file(native, target, fmt, *, options=(), expected_pages=None):
        checks = export_read_checks.setdefault(target.name, {}) if fmt in {"jpg", "pdf"} else None
        return _render_export(engine, executable, native, target, fmt, drawio_args=options, checks=checks,
                              expected_pages=expected_pages)

    def check_drawio_export(page, svg, page_args=()):
        content = None

        def inspect(path):
            nonlocal content
            content = drawio_svg_content(path)

        error = _check_diagram(engine, executable, native, svg, drawio_args=page_args,
                               inspect_svg=inspect if flow_layout else None)
        if error:
            reason = f"page {page.name}: {error}" if page_args else error
            return report(False, officialCheck="fail", exportCheck="not_run", problems=[reason])
        if content is None:
            return None
        quality.setdefault("renderedContent", {})[page.id] = content
        if content == "empty":
            quality["status"] = "fail"
            quality["problems"].append(f"page {page.name}: rendered SVG has no visible diagram content")
            return report(False, officialCheck="pass", exportCheck="fail", problems=quality["problems"])
        if content == "unchecked":
            quality["status"] = "partial"
            quality["unchecked"].append(f"page {page.name}: confirm visible content in exported image")
        return None

    def publish(artifacts):
        relative_artifacts = {path.relative_to(output) for path in artifacts}
        included = {path.relative_to(output) for path in include_artifacts}
        digests = {path: _file_digest(output / path) for path in relative_artifacts}
        verify_inputs(verify_staged=True)

        def record(stage, engines, owned):
            engines[engine] = {path: digests[path] for path in owned - included}
            _write_native_index(stage, engines)
            if engine == "plantuml":
                files = {path.as_posix(): digests[path] for path in owned & included}
                index = stage / INCLUDE_INDEX
                if files:
                    index.write_text(json.dumps({'schemaVersion': 1, 'files': files}, sort_keys=True) + "\n",
                                     encoding="utf-8")
                else:
                    index.unlink(missing_ok=True)

        if destination.resolve() != destination:
            raise OSError("output destination changed to a symlink")
        if not destination.exists():
            record(output, {}, relative_artifacts)
            verify_inputs()
            output.replace(destination)
        else:
            previous = _directory_state(destination)
            engines = _previous_native(destination)
            prior = engines.get(engine, {})
            other = set().union(*(files.keys() for name, files in engines.items() if name != engine))
            old_includes = _previous_includes(destination)
            if relative_artifacts & (other | (old_includes.keys() if engine != "plantuml" else set())):
                raise OSError("native output conflicts with artifacts owned by another engine")
            if engine == "plantuml":
                for path in old_includes:
                    if path in prior or path in other:
                        raise OSError(f"native ownership records overlap: {path}")
            prior = {**prior, **old_includes} if engine == "plantuml" else prior
            scratch = Path(tempfile.mkdtemp(prefix='native-publish-', dir=destination.parent))
            staged = scratch / 'previous'
            cleanup = True
            try:
                shutil.copytree(destination, staged, symlinks=True)
                managed = relative_artifacts | prior.keys()
                owned = relative_artifacts.copy()
                for name in sorted(managed):
                    target = staged / name
                    original = destination / name
                    if original in input_digests and digests.get(name) != input_digests[original]:
                        raise OSError(f"native output would replace or delete a verified input: {original}")
                    for parent in target.parents:
                        if parent == staged:
                            break
                        if parent.is_symlink():
                            raise OSError(f"managed artifact parent contains a symlink: {destination / name}")
                    if target.is_symlink() or (target.exists() and not target.is_file()):
                        raise OSError(f"managed artifact is not an ordinary file: {destination / name}")
                    if target.exists():
                        before = _file_digest(target)
                        if name not in prior:
                            if before != digests[name]:
                                raise OSError(f"native output already contains an unowned artifact: {destination / name}")
                            owned.remove(name)
                            continue
                        if before != prior[name]:
                            if name in old_includes and name not in relative_artifacts:
                                continue
                            raise OSError(f"native artifact was modified since delivery: {destination / name}")
                    target.unlink(missing_ok=True)
                    if name in relative_artifacts:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        (output / name).replace(target)
                record(staged, engines, owned)
                verify_inputs()
                if _directory_state(destination) != previous:
                    raise OSError("output directory files changed during publication; retry after edits finish")
                cleanup = False
                try:
                    _exchange_directories(staged, destination)
                except OSError:
                    cleanup = True
                    raise
                try:
                    if _directory_state(staged) != previous:
                        raise OSError("output directory files changed at publication; recover edits from the preserved directory")
                except OSError as error:
                    return False, (), {"publicationCheck": "fail", "recoveryBackup": str(staged), "problems": [str(error)]}
                cleanup = True
            finally:
                if cleanup:
                    _cleanup_or_warn(lambda: shutil.rmtree(scratch), cleanup_warnings)
        metadata["inputCheck"] = "pass"
        metadata["inputDigests"] = {str(path): digest for path, digest in input_digests.items()}
        final_artifacts = [destination / path.relative_to(output) for path in artifacts]
        return True, final_artifacts, {}

    executable = find_engine(engine, args.engine_cli)
    if not executable:
        parser.error(f"official {engine} CLI is unavailable: {args.engine_cli or BINARIES[engine]}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as cleanup:
        directory = tempfile.TemporaryDirectory(prefix="native-delivery-", dir=destination.parent)
        cleanup.callback(_cleanup_or_warn, directory.cleanup, cleanup_warnings)
        output = Path(directory.name) / "bundle"
        output.mkdir()
        native = output / ("diagram" + EXTENSIONS[engine])
        include_artifacts = []
        if engine == "plantuml":
            _copy_plantuml(source_bytes, native, rewrites.get(source))
            reserved = {name.casefold() for name in (*_native_names(engine), INCLUDE_INDEX.name, NATIVE_INDEX.name)}
            for included in includes:
                relative = included.relative_to(source.parent)
                if relative.parts[0].casefold() in reserved or _export_page_name(engine, relative.parts[0].casefold()):
                    return report(False, officialCheck="not_run", exportCheck="not_run",
                                  problems=[f"PlantUML include conflicts with a reserved output path: {relative.as_posix()}"])
                target = output / relative
                if any(parent.is_symlink() for parent in target.parents if parent != output):
                    return report(False, officialCheck="not_run", exportCheck="not_run",
                                  problems=["include destination contains a symlink"])
                target.parent.mkdir(parents=True, exist_ok=True)
                target.unlink(missing_ok=True)
                _copy_plantuml(captured[included], target, rewrites.get(included))
                include_artifacts.append(target)
        else:
            native.write_bytes(source_bytes)
        evidence_artifacts = []
        if manifest:
            evidence_copy = output / "diagram.evidence.json"
            evidence_copy.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            evidence_artifacts.append(evidence_copy)
        staged_inputs = {path: _file_digest(path) for path in (native, *include_artifacts, *evidence_artifacts)}

        if engine == "archify":
            html = output / "diagram.archify.html"
            command = [executable, "deliver", diagram_type, str(native), str(html), "--json"]
            if args.quality is not None:
                command.extend(("--quality", args.quality))
            if args.repo_root:
                command.extend(("--repo-root", str(args.repo_root.resolve())))
            try:
                process = subprocess.run(command, text=True, capture_output=True, timeout=180)
                receipt = json.loads(process.stdout)
            except (OSError, subprocess.TimeoutExpired, ValueError) as error:
                html.unlink(missing_ok=True)
                return report(False, evidence_artifacts, diagramType=diagram_type, officialCheck="fail",
                               problems=[str(error)])
            if (process.returncode or not html.is_file() or not isinstance(receipt, dict) or
                    receipt.get("ok") is not True or receipt.get("command") != "deliver"):
                html.unlink(missing_ok=True)
                error = receipt.get("error") if isinstance(receipt, dict) else None
                return report(False, evidence_artifacts, diagramType=diagram_type, officialCheck="fail",
                               problems=[process.stderr.strip() or str(error or f"Archify delivery failed (exit {process.returncode})")])
            artifacts = [native, html, *evidence_artifacts]
            if formats:
                exported, error = _archify_export(executable, html, output, formats, read_checks=export_read_checks)
                if error:
                    return report(False, artifacts, diagramType=diagram_type,
                                   officialCheck="pass", exportCheck="fail", problems=[error])
                artifacts.extend(exported)
            try:
                provenance = _relocate_archify_receipt(output, destination, receipt, stem="diagram")
            except (OSError, ValueError) as error:
                return report(False, artifacts, diagramType=diagram_type, officialCheck="fail",
                              problems=[str(error)])
            if provenance is not None:
                artifacts.append(provenance)
            return report(True, artifacts, diagramType=diagram_type,
                           officialCheck="pass", exportCheck="pass" if formats else "not_requested",
                           officialReceipt=receipt)

        if engine == "plantuml" and formats:
            error = _check_diagram(engine, executable, native)
            if error:
                return report(False, officialCheck="fail", exportCheck="not_run", problems=[error])
            count, exported, error = _plantuml_exports(executable, native, output, formats, export_read_checks)
            if error:
                return report(False, officialCheck="pass" if count is not None else "fail",
                              exportCheck="fail", problems=[error])
            return report(True, [native, *include_artifacts, *evidence_artifacts, *exported],
                          officialCheck="pass", exportCheck="pass", plantumlDiagramCount=count)

        if drawio_pages and len(drawio_pages) > 1:
            artifacts = [native, *evidence_artifacts]
            requested_pages = {fmt: [page.id for page in drawio_pages] for fmt in formats}
            for index, page in enumerate(drawio_pages, 1):
                page_args = ("--page-index", str(index))
                svg = output / f"diagram.drawio.page-{index}.svg" if "svg" in formats else None
                if (failure := check_drawio_export(page, svg, page_args)) is not None:
                    return failure
                if svg is not None:
                    artifacts.append(svg)
            for fmt in formats:
                if fmt == "pdf":
                    targets = [(output / "diagram.drawio.pdf", ("--all-pages", "--crop"), "all pages")]
                elif fmt == "svg":
                    targets = []
                else:
                    targets = [(output / f"diagram.drawio.page-{index}.{fmt}", ("--page-index", str(index)), page.name)
                               for index, page in enumerate(drawio_pages, 1)]
                for target, options, label in targets:
                    error = export_file(native, target, fmt, options=options,
                                        expected_pages=len(drawio_pages) if fmt == "pdf" else None)
                    if error:
                        return report(False, officialCheck="pass", exportCheck="fail",
                                      problems=[f"{fmt}, {label}: {error}"])
                    artifacts.append(target)
            return report(True, artifacts, officialCheck="pass", requestedPages=requested_pages,
                          pageContentCheck="not_checked" if formats else "not_requested",
                          exportCheck="pass" if formats else "not_requested")

        svg = output / f"diagram.{engine}.svg" if "svg" in formats else None
        if drawio_pages:
            if (failure := check_drawio_export(drawio_pages[0], svg)) is not None:
                return failure
        elif error := _check_diagram(engine, executable, native, svg):
            return report(False, evidence_artifacts, officialCheck="fail", exportCheck="not_run", problems=[error])
        artifacts = [native, *include_artifacts, *evidence_artifacts]
        if "svg" in formats:
            artifacts.append(output / f"diagram.{engine}.svg")
        for fmt in formats:
            if fmt == "svg":
                continue
            target = output / f"diagram.{engine}.{fmt}"
            page_count = 1 if engine == "drawio" and fmt == "pdf" else None
            error = export_file(native, target, fmt, options=("--crop",) if page_count else (), expected_pages=page_count)
            if error:
                return report(False, artifacts, officialCheck="pass", exportCheck="fail",
                               problems=[f"{fmt}: {error}"])
            artifacts.append(target)
        page_receipt = ({"requestedPages": {fmt: [drawio_pages[0].id] for fmt in formats},
                         "pageContentCheck": "not_checked" if formats else "not_requested"} if drawio_pages else {})
        return report(True, artifacts, officialCheck="pass", **page_receipt,
                       exportCheck="pass" if formats else "not_requested")


if __name__ == "__main__":
    from diagram_diagnostics import run_with_diagnostics
    sys.exit(run_with_diagnostics(main, "native", sys.argv[1:]))
