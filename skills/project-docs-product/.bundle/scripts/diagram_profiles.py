"""Typed source-backed diagram views and their supported renderers."""

import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict, deque
from pathlib import Path

from architecture_ir import _check_evidence, _xml_safe


CAPABILITIES = {
    "architecture-landscape": {"drawio"},
    "c4-context": {"drawio", "plantuml", "mermaid"},
    "c4-container": {"drawio", "plantuml", "mermaid"},
    "c4-component": {"drawio", "plantuml", "mermaid"},
    "uml-sequence": {"plantuml", "mermaid", "drawio"},
    "bpmn-process": {"drawio"},
    "erd": {"mermaid", "plantuml", "drawio"},
}
C4_TYPES = {
    "c4-context": {"person", "software_system", "external_system"},
    "c4-container": {"person", "software_system", "container", "external_system"},
    "c4-component": {"person", "component", "container", "software_system", "external_system"},
}
BPMN_TYPES = {"start_event", "end_event", "task", "exclusive_gateway", "parallel_gateway"}
LANDSCAPE_TYPES = {"actor", "entrypoint", "service", "adapter", "database", "cache",
                   "coordination_store", "external_system"}
CARDINALITIES = {"1", "0..1", "0..*", "1..*"}
IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
BANDS = ("entry", "application", "integration", "storage", "external")


def _word(value):
    return isinstance(value, str) and bool(value.strip())


def _display_units(value):
    if not isinstance(value, str):
        return 0
    return sum(2 if unicodedata.east_asian_width(char) in {"F", "W"} else 1
               for char in value)


def _oneof(value, allowed):
    return isinstance(value, str) and value in allowed


def _check_xml_text(value, label, problems):
    if isinstance(value, str) and not _xml_safe(value):
        problems.append(f"{label}: contains characters unsupported by XML")


def _bpmn_reachability(nodes, outgoing, incoming):
    def visit(start, adjacency):
        pending = list(start)
        visited = set(pending)
        while pending:
            for target in adjacency.get(pending.pop(), ()):
                if target not in visited:
                    visited.add(target)
                    pending.append(target)
        return visited

    starts = [ident for ident, node in nodes.items() if node.get("type") == "start_event"]
    ends = [ident for ident, node in nodes.items() if node.get("type") == "end_event"]
    from_start = visit(starts, outgoing)
    to_end = visit(ends, incoming)
    problems = []
    for ident, node in nodes.items():
        if ident not in from_start:
            problems.append(f"BPMN {node.get('pool')}/{ident}: unreachable from start by sequence flow")
        if ident not in to_end:
            problems.append(f"BPMN {node.get('pool')}/{ident}: cannot reach an end by sequence flow")
    return problems


def _bpmn_gateway_problems(nodes, outgoing, incoming):
    """Detect parallel joins waiting on at least two isolated paths of a single-token choice."""
    def single_entry(split):
        visited = {split}
        node = split
        while len(incoming.get(node, ())) == 1:
            previous, = incoming[node]
            kind = nodes[previous]["type"]
            if previous in visited or (
                    kind not in {"parallel_gateway", "exclusive_gateway"} and outgoing.get(previous) != [node]):
                return False
            if kind == "start_event":
                return True
            if kind not in {"task", "parallel_gateway", "exclusive_gateway"}:
                return False
            visited.add(previous)
            node = previous
        return False

    def branch_joins(split, start):
        visited, ends = set(), set()
        pending = [(split, start)]
        while pending:
            previous, node = pending.pop()
            if node == split:
                return set()
            kind = nodes[node]["type"]
            if kind == "parallel_gateway":
                ends.add((node, previous))
                continue
            if node in visited:
                continue
            successors = outgoing.get(node, ())
            if kind == "end_event":
                continue
            if kind != "exclusive_gateway" and (kind != "task" or len(successors) != 1):
                return set()
            visited.add(node)
            pending.extend((node, successor) for successor in successors)
        # An outside input could activate a branch independently of this decision.
        for node in visited:
            if any(previous not in visited and not (previous == split and node == start)
                   for previous in incoming.get(node, ())):
                return set()
        return ends

    problems = []
    for split, node in nodes.items():
        branches = outgoing.get(split, ())
        if node["type"] != "exclusive_gateway" or len(branches) < 2 or not single_entry(split):
            continue
        parents_by_join = {}
        for branch in branches:
            for join, parent in branch_joins(split, branch):
                parents_by_join.setdefault(join, {}).setdefault(branch, set()).add(parent)
        for join, branches_by_parent in sorted(parents_by_join.items()):
            if len(branches_by_parent) > 1 and len(set().union(*branches_by_parent.values())) > 1:
                problems.append(f"BPMN {node['pool']}/{split}: exclusive split cannot satisfy parallel join {join}")
    return problems


def validate_view(ir, root):
    """Validate view semantics and literal source anchors before rendering."""
    root = Path(root).resolve()
    problems = []
    if not isinstance(ir, dict) or ir.get("version") != 2:
        return ["view IR version must be 2"]
    profile = ir.get("profile")
    if not _oneof(profile, CAPABILITIES):
        return [f"unsupported diagram profile: {profile}"]
    if not _word(ir.get("title")):
        problems.append("title is required")
    _check_xml_text(ir.get("title"), "title", problems)
    scope = ir.get("scope")
    if not isinstance(scope, dict) or not _word(scope.get("system")):
        problems.append("scope.system is required")
    if isinstance(scope, dict):
        for key in ("system", "container"):
            _check_xml_text(scope.get(key), f"scope.{key}", problems)
    if profile == "c4-component" and (not isinstance(scope, dict) or not _word(scope.get("container"))):
        problems.append("c4-component requires one scope.container")
    elements = ir.get("elements")
    relations = ir.get("relations")
    if not isinstance(elements, list) or not elements:
        return problems + ["elements must be a non-empty list"]
    if not isinstance(relations, list):
        return problems + ["relations must be a list"]
    if profile == "architecture-landscape" and (len(elements) > 12 or len(relations) > 12):
        problems.append("architecture-landscape too dense: limit overview to 12 elements and 12 relations; split focused details into another view")
    by_id = {}
    for index, item in enumerate(elements):
        label = f"elements[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{label}: expected object")
            continue
        ident = item.get("id")
        if not isinstance(ident, str) or not IDENTIFIER.fullmatch(ident):
            problems.append(f"{label}: stable alphabetic id is required")
        elif ident in by_id:
            problems.append(f"{label}: duplicate id {ident}")
        else:
            by_id[ident] = item
        if not _word(item.get("name")):
            problems.append(f"{label}: name is required")
        for key in ("name", "description", "technology", "pool", "lane"):
            _check_xml_text(item.get(key), f"{label}.{key}", problems)
        if not _oneof(item.get("provenance"), {"EXTRACTED", "INFERRED", "AMBIGUOUS"}):
            problems.append(f"{label}: invalid provenance")
        cited_lines = _check_evidence(item.get("evidence"), root, label, problems)
        if item.get("provenance") == "EXTRACTED" and _word(item.get("name")) and cited_lines:
            if not any(item["name"] in line for line in cited_lines):
                problems.append(f"{label}: EXTRACTED name is not literal on cited source lines")
        kind = item.get("type")
        allowed = (C4_TYPES[profile] if profile in C4_TYPES else
                   LANDSCAPE_TYPES if profile == "architecture-landscape" else
                   {"participant"} if profile == "uml-sequence" else
                   BPMN_TYPES if profile == "bpmn-process" else {"entity"})
        if not _oneof(kind, allowed):
            problems.append(f"{label}: type {kind} is not allowed in {profile}")
        if profile in C4_TYPES:
            if not _word(item.get("description")):
                problems.append(f"{label}: C4 element description is required")
            if _oneof(kind, {"container", "component"}) and not _word(item.get("technology")):
                problems.append(f"{label}: C4 {kind} technology is required")
            if item.get("band", "application") not in BANDS:
                problems.append(f"{label}: unknown layout band")
        elif profile == "architecture-landscape":
            if not _word(item.get("description")):
                problems.append(f"{label}: landscape element description is required")
            if _display_units(item.get("name")) > 34 or _display_units(item.get("description")) > 54:
                problems.append(f"{label}: landscape card text too long; shorten the label or split the view")
            if item.get("status", "active") not in {"active", "planned"}:
                problems.append(f"{label}: invalid landscape status")
        elif profile == "bpmn-process":
            if not _word(item.get("pool")) or not _word(item.get("lane")):
                problems.append(f"{label}: BPMN pool and lane are required")
            event_kind = item.get("eventKind", "none")
            if event_kind not in ("none", "message") or (
                    "eventKind" in item and kind not in ("start_event", "end_event")):
                problems.append(f"{label}: eventKind is supported only for BPMN start and end events")
        elif profile == "erd":
            fields = item.get("fields", [])
            if not isinstance(fields, list):
                problems.append(f"{label}: fields must be a list")
            else:
                for field in fields:
                    if not isinstance(field, dict) or not _word(field.get("name")) or not _word(field.get("type")) or not _oneof(field.get("key", ""), {"", "PK", "FK", "UK"}):
                        problems.append(f"{label}: invalid entity field")
                    if isinstance(field, dict):
                        for key in ("name", "type"):
                            _check_xml_text(field.get(key), f"{label}.fields.{key}", problems)
    if profile == "c4-component" and not any(item.get("type") == "component" for item in elements if isinstance(item, dict)):
        problems.append("c4-component needs a component inside the scoped container")
    if profile == "c4-container" and not any(item.get("type") == "container" for item in elements if isinstance(item, dict)):
        problems.append("c4-container needs a container inside the scoped system")
    if profile == "bpmn-process":
        kinds = {item.get("type") for item in elements if isinstance(item, dict) and
                 isinstance(item.get("type"), str)}
        if not {"start_event", "end_event"}.issubset(kinds):
            problems.append("BPMN process needs start and end events")
    orders = set()
    outgoing, incoming = {}, {}
    for index, item in enumerate(relations):
        label = f"relations[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{label}: expected object")
            continue
        source, target = item.get("from"), item.get("to")
        if not isinstance(source, str) or not isinstance(target, str) or source not in by_id or target not in by_id:
            problems.append(f"{label}: missing relationship endpoint")
            continue
        if not _word(item.get("label")):
            problems.append(f"{label}: relationship label is required")
        for key in ("label", "technology"):
            _check_xml_text(item.get(key), f"{label}.{key}", problems)
        if not _oneof(item.get("provenance"), {"EXTRACTED", "INFERRED", "AMBIGUOUS"}):
            problems.append(f"{label}: invalid provenance")
        cited_lines = _check_evidence(item.get("evidence"), root, label, problems)
        if item.get("provenance") == "EXTRACTED" and _word(item.get("label")) and cited_lines:
            if not any(item["label"] in line for line in cited_lines):
                problems.append(f"{label}: EXTRACTED label is not literal on cited source lines")
        if profile in C4_TYPES:
            if source == target:
                problems.append(f"{label}: C4 self relationship is not allowed")
            if (profile == "c4-container" and by_id[source].get("type") == "container" and
                    by_id[target].get("type") == "container" and not _word(item.get("technology"))):
                    problems.append(f"{label}: container communication technology is required")
        elif profile == "architecture-landscape":
            if source == target:
                problems.append(f"{label}: landscape self relationship is not allowed")
            if not _oneof(item.get("kind"), {"primary", "secondary", "dependency"}):
                problems.append(f"{label}: invalid landscape relation kind")
            if _display_units(item.get("label")) > 56:
                problems.append(f"{label}: landscape relation label too long")
            if (_display_units(by_id[source].get("name")) +
                    _display_units(by_id[target].get("name")) > 60):
                problems.append(f"{label}: landscape endpoint labels too long for relation register")
        elif profile == "uml-sequence":
            order = item.get("order")
            if not isinstance(order, int) or isinstance(order, bool) or order < 1 or order in orders:
                problems.append(f"{label}: unique positive message order is required")
            orders.add(order)
            if not _oneof(item.get("kind"), {"call", "async", "return"}):
                problems.append(f"{label}: invalid message kind")
        elif profile == "bpmn-process":
            kind = item.get("kind")
            origin, destination = by_id[source], by_id[target]
            first, last = origin.get("type"), destination.get("type")
            different = origin.get("pool") != destination.get("pool")
            if kind == "sequence":
                if different:
                    problems.append(f"{label}: sequence flow cannot connect different pools")
                elif first == "end_event" or last == "start_event":
                    problems.append(f"{label}: invalid sequence event flow direction")
                else:
                    outgoing.setdefault(source, []).append(target)
                    incoming.setdefault(target, []).append(source)
            elif kind == "message":
                if not different:
                    problems.append(f"{label}: message flow requires different pools")
                if first in ("exclusive_gateway", "parallel_gateway") or last in ("exclusive_gateway", "parallel_gateway"):
                    problems.append(f"{label}: BPMN gateway cannot be a message flow endpoint")
                if first == "start_event" or last == "end_event":
                    problems.append(f"{label}: invalid message event flow direction")
                if ((first == "end_event" and origin.get("eventKind") != "message")
                        or (last == "start_event" and destination.get("eventKind") != "message")):
                    problems.append(f"{label}: message flow requires a message event")
            else:
                problems.append(f"{label}: invalid BPMN flow kind")
        elif profile == "erd":
            if (not _oneof(item.get("fromCardinality"), CARDINALITIES) or
                    not _oneof(item.get("toCardinality"), CARDINALITIES)):
                problems.append(f"{label}: explicit Crow's Foot cardinality is required")
            if "identifying" in item and not isinstance(item["identifying"], bool):
                problems.append(f"{label}: identifying must be a boolean")
    if profile == "bpmn-process" and not problems:
        problems.extend(_bpmn_reachability(by_id, outgoing, incoming))
        problems.extend(_bpmn_gateway_problems(by_id, outgoing, incoming))
    return problems


def validate_companion_views(ir, root, ir_path):
    """Verify declared overview omissions are present in a nearby detail IR."""
    if ir.get("profile") != "architecture-landscape":
        return "not_applicable", []
    coverage = ir.get("coverage")
    if coverage is None:
        return "not_declared", []
    if isinstance(coverage, dict) and "inventoryFile" in coverage and "omitted" not in coverage:
        return "not_declared", []
    if not isinstance(coverage, dict) or not isinstance(coverage.get("omitted"), list):
        return "fail", ["coverage.omitted must be a list"]
    problems = []
    base = Path(ir_path).resolve().parent
    for index, item in enumerate(coverage["omitted"]):
        label = f"coverage.omitted[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{label}: expected object")
            continue
        if not _word(item.get("reason")):
            problems.append(f"{label}: reason is required")
        _check_evidence(item.get("evidence"), Path(root).resolve(), label, problems)
        element = item.get("element")
        relation = item.get("relation")
        if not _word(element) and not isinstance(relation, dict):
            problems.append(f"{label}: element or relation is required")
        detail_name = item.get("detailView")
        if not _word(detail_name):
            problems.append(f"{label}: detailView is required")
            continue
        detail_path = (base / detail_name).resolve()
        if not detail_path.is_relative_to(base) or detail_path == Path(ir_path).resolve():
            problems.append(f"{label}: detailView must be another IR within {base}")
            continue
        try:
            detail = json.loads(detail_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError) as error:
            problems.append(f"{label}: detailView is unreadable: {error}")
            continue
        detail_problems = validate_view(detail, root)
        if detail_problems:
            problems.append(f"{label}: detailView is invalid: {'; '.join(detail_problems)}")
            continue
        if isinstance(detail.get("coverage"), dict) and detail["coverage"].get("omitted"):
            problems.append(f"{label}: nested detail omissions are not supported; flatten the bundle")
            continue
        if _word(element) and not any(node["id"] == element for node in detail["elements"]):
            problems.append(f"{label}: detailView is missing element {element}")
        if isinstance(relation, dict):
            if not all(_word(relation.get(key)) for key in ("from", "to", "label")):
                problems.append(f"{label}: relation needs from, to, and label")
            elif not any(all(link.get(key) == relation[key] for key in
                             ("from", "to", "label")) for link in detail["relations"]):
                problems.append(f"{label}: detailView is missing relation {relation}")
    return ("fail" if problems else "declared_only"), problems


def _safe(value):
    return str(value).replace("\\", "/").replace('"', "'").replace("\n", " ").replace("\r", " ").replace("<", "(").replace(">", ")").replace(";", " ").replace("`", "'")


def _xml(ir, title, legend=""):
    mx = ET.Element("mxfile", {"host": "project-docs-diagram"})
    diagram = ET.SubElement(mx, "diagram", {"id": "view", "name": title})
    model = ET.SubElement(diagram, "mxGraphModel", {"page": "1", "pageScale": "1",
                                               "pageWidth": "1920", "pageHeight": "1200"})
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", {"id": "0"})
    ET.SubElement(root, "mxCell", {"id": "1", "parent": "0"})
    _cell(root, "title", title, 60, 24, 1760, 48,
          "text;html=0;strokeColor=none;fillColor=none;fontSize=25;fontStyle=1;")
    if legend:
        _cell(root, "legend", legend, 60, 82, 1760, 32,
              "text;html=0;strokeColor=none;fillColor=none;fontSize=13;fontColor=#475569;")
    return mx, root


def _cell(root, ident, value, x, y, width, height, style, parent="1"):
    cell = ET.SubElement(root, "mxCell", {"id": ident, "value": value, "style": style,
                                          "vertex": "1", "parent": parent})
    ET.SubElement(cell, "mxGeometry", {"x": str(x), "y": str(y), "width": str(width),
                                       "height": str(height), "as": "geometry"})
    return cell


def _edge(root, ident, value, source, target, style, points=()):
    edge = ET.SubElement(root, "mxCell", {"id": ident, "value": value, "style": style,
                                          "edge": "1", "parent": "1", "source": "node_" + source,
                                          "target": "node_" + target})
    geometry = ET.SubElement(edge, "mxGeometry", {"relative": "1", "as": "geometry"})
    if points:
        route = ET.SubElement(geometry, "Array", {"as": "points"})
        for x, y in points:
            ET.SubElement(route, "mxPoint", {"x": str(int(x)), "y": str(int(y))})


def _bpmn_layout_ranks(ir):
    """Rank sequences by dependency, using distance from the start for cycles."""
    outgoing = defaultdict(list)
    remaining = dict.fromkeys((item["id"] for item in ir["elements"]), 0)
    for relation in ir["relations"]:
        if relation["kind"] == "sequence":
            outgoing[relation["from"]].append(relation["to"])
            remaining[relation["to"]] += 1

    ranks = {}
    pending = deque((item["id"], 0) for item in ir["elements"] if item["type"] == "start_event")
    while pending:
        node, distance = pending.popleft()
        if node not in ranks:
            ranks[node] = distance
            pending.extend((child, distance + 1) for child in outgoing[node] if child not in ranks)

    # A join in a directed acyclic part follows its longest incoming path.
    pending = deque(node for node, count in remaining.items() if count == 0)
    floors = defaultdict(int)
    while pending:
        node = pending.popleft()
        ranks[node] = floors[node]
        for child in outgoing[node]:
            floors[child] = max(floors[child], ranks[node] + 1)
            remaining[child] -= 1
            if remaining[child] == 0:
                pending.append(child)
    return ranks


def _bpmn_lane_rows(items, ranks, columns):
    bands = defaultdict(lambda: defaultdict(list))
    for item in sorted(items, key=lambda entry: (ranks.get(entry["id"], 0), entry["id"])):
        band, column = divmod(ranks.get(item["id"], 0), columns)
        bands[band][column].append(item)
    rows = []
    for band in sorted(bands):
        slots = bands[band]
        for index in range(max(map(len, slots.values()))):
            rows.append([(column, items[index]) for column, items in slots.items() if index < len(items)])
    return rows


def _drawio(ir):
    profile = ir["profile"]
    if profile == "architecture-landscape":
        from architecture_landscape import render_landscape
        return render_landscape(ir)
    chinese = bool(re.search(r"[\u3400-\u9fff]", ir["title"]))
    legend = ("Legend: component / supporting container; arrows show calls or data flow"
              if profile == "c4-component" else
              "Legend: system / container; arrows show directed relationships"
              if profile.startswith("c4-") else
              "Legend: time flows down; solid=call, open arrow=async, dashed=return"
              if profile == "uml-sequence" else
              "Legend: pool and lane show responsibility; circle=event, rounded box=task, diamond=gateway"
              if profile == "bpmn-process" else
              "Legend: boxes=entities; relationship labels show Crow's Foot cardinality")
    if chinese:
        legend = ("图例：组件／外部容器；箭头表示调用或数据流向"
                  if profile == "c4-component" else
                  "图例：系统／容器；箭头表示有方向的关系"
                  if profile.startswith("c4-") else
                  "图例：时间自上而下；实线为调用，空心箭头为异步，虚线为返回"
                  if profile == "uml-sequence" else
                  "图例：泳道表示责任方；圆形为事件，圆角矩形为任务，菱形为网关"
                  if profile == "bpmn-process" else
                  "图例：方框表示实体；连线标签标明两端基数")
    mx, root = _xml(ir, ir["title"], legend)
    positions = {}
    if profile.startswith("c4-"):
        grouped = {band: [] for band in BANDS}
        for item in ir["elements"]:
            default = ("entry" if item["type"] == "person" else
                       "external" if item["type"] == "external_system" else
                       "application")
            grouped[item.get("band", default)].append(item)
        y = 145
        for band in BANDS:
            items = grouped[band]
            if not items:
                continue
            columns = min(4, len(items))
            rows = (len(items) + columns - 1) // columns
            height = rows * 160 + 52
            band_label = ({"entry": "入口", "application": "业务处理", "integration": "集成与支撑",
                           "storage": "持久化", "external": "外部系统"}[band] if chinese else band.title())
            _cell(root, "band_" + band, band_label, 45, y, 1780, height,
                  "container=1;rounded=1;whiteSpace=wrap;html=0;fillColor=#F8FAFC;strokeColor=#CBD5E1;align=left;verticalAlign=top;fontSize=16;fontStyle=1;spacing=14;")
            for index, item in enumerate(items):
                row_items = min(columns, len(items) - (index // columns) * columns)
                start_x = (1920 - (row_items * 350 + (row_items - 1) * 70)) / 2
                x = start_x + (index % columns) * 420
                yy = y + 45 + (index // columns) * 160
                positions[item["id"]] = (x, yy, 350, 110)
            y += height + 24
        scoped_type = ("container" if profile == "c4-container" else
                       "component" if profile == "c4-component" else None)
        scope_origin = None
        if scoped_type:
            scoped_positions = [positions[item["id"]] for item in ir["elements"]
                                if item["type"] == scoped_type]
            left = min(x for x, _, _, _ in scoped_positions) - 24
            top = min(y for _, y, _, _ in scoped_positions) - 42
            right = max(x + width for x, _, width, _ in scoped_positions) + 24
            bottom = max(y + height for _, y, _, height in scoped_positions) + 24
            scope_origin = (left, top)
            scope_name = (ir["scope"]["system"] if profile == "c4-container" else
                          ir["scope"]["container"])
            _cell(root, "scope_boundary", scope_name, left, top, right - left,
                  bottom - top,
                  "container=1;rounded=1;whiteSpace=wrap;html=0;align=left;verticalAlign=top;"
                  "spacingLeft=14;spacingTop=10;fontSize=16;fontStyle=1;"
                  "fillColor=#F8FCF9;strokeColor=#8DB7A0;strokeWidth=2;")
        edge_groups = {}
        for relation in ir["relations"]:
            key = (positions[relation["from"]][1], positions[relation["to"]][1])
            edge_groups.setdefault(key, []).append(relation)
        edge_slots = {id(relation): (index, len(group)) for group in edge_groups.values()
                      for index, relation in enumerate(group)}
        for index, relation in enumerate(ir["relations"]):
            sx, sy, sw, sh = positions[relation["from"]]
            tx, ty, tw, th = positions[relation["to"]]
            points = ()
            if ty > sy + sh:
                ports = "exitX=0.5;exitY=1;entryX=0.5;entryY=0;"
                slot, total = edge_slots[id(relation)]
                if ty - sy > 300:
                    left = tx + tw / 2 < sx + sw / 2
                    source_port = 0.25 if left else 0.75
                    gutter = 465 if left else 1455
                    ports = f"exitX={source_port};exitY=1;entryX=0.5;entryY=0;"
                    offset = slot * 12
                    points = ((sx + sw * source_port, sy + sh + 28 + offset),
                              (gutter, sy + sh + 28 + offset),
                              (gutter, ty - 28 - offset),
                              (tx + tw / 2, ty - 28 - offset))
                else:
                    track = sy + sh + 18 + (slot + 1) * max(10, ty - sy - sh - 36) / (total + 1)
                    points = ((sx + sw / 2, track), (tx + tw / 2, track))
            elif sy > ty + th:
                ports = "exitX=0.5;exitY=0;entryX=0.5;entryY=1;"
            elif tx > sx:
                ports = "exitX=1;exitY=0.5;entryX=0;entryY=0.5;"
            else:
                ports = "exitX=0;exitY=0.5;entryX=1;entryY=0.5;"
            _edge(root, "edge_" + str(index), relation["label"], relation["from"], relation["to"],
                  "edgeStyle=orthogonalEdgeStyle;rounded=0;html=0;endArrow=block;endFill=1;strokeColor=#2563EB;strokeWidth=2;fontSize=12;labelBackgroundColor=#FFFFFF;" + ports,
                  points)
        for item in ir["elements"]:
            x, y, width, height = positions[item["id"]]
            kind_label = ({"person": "使用者", "software_system": "软件系统",
                           "external_system": "外部系统"} if chinese else
                          {"person": "Person", "software_system": "Software system",
                           "external_system": "External system"})
            label = (item["name"] + "\n[" + item.get("technology", kind_label.get(item["type"], item["type"])) +
                     "]\n" + item["description"])
            fill = "#DBEAFE" if item["type"] in {"component", "container"} else "#F1F5F9"
            parent = "scope_boundary" if item["type"] == scoped_type else "1"
            node_x, node_y = ((x - scope_origin[0], y - scope_origin[1])
                              if parent == "scope_boundary" else (x, y))
            _cell(root, "node_" + item["id"], label, node_x, node_y, width, height,
                  f"rounded=1;whiteSpace=wrap;html=0;fillColor={fill};strokeColor=#475569;fontSize=15;spacing=8;",
                  parent=parent)
    elif profile == "uml-sequence":
        ordered = sorted(ir["relations"], key=lambda relation: relation["order"])
        centers = {item["id"]: 200 + index * 300 for index, item in enumerate(ir["elements"])}
        width = max(900, 300 * len(centers) + 40)
        mx.find("diagram/mxGraphModel").set("pageWidth", str(width + 120))
        for cell_id in ("title", "legend"):
            next(cell for cell in root.findall("mxCell") if cell.get("id") == cell_id).find("mxGeometry").set("width", str(width))
        bottom = 300 + 90 * len(ordered)
        for index, item in enumerate(ir["elements"]):
            x = centers[item["id"]]
            _cell(root, "participant_" + item["id"], item["name"], x - 105, 145, 210, 62,
                  "rounded=0;whiteSpace=wrap;html=0;fillColor=#DBEAFE;strokeColor=#475569;fontSize=16;fontStyle=1;")
            line = ET.SubElement(root, "mxCell", {"id": "lifeline_" + item["id"], "value": "",
                          "data-diagram-role": "lifeline",
                          "style": "dashed=1;dashPattern=4 4;endArrow=none;strokeColor=#94A3B8;strokeWidth=1.5;",
                          "edge": "1", "parent": "1"})
            geometry = ET.SubElement(line, "mxGeometry", {"relative": "1", "as": "geometry"})
            ET.SubElement(geometry, "mxPoint", {"x": str(x), "y": "207", "as": "sourcePoint"})
            ET.SubElement(geometry, "mxPoint", {"x": str(x), "y": str(bottom), "as": "targetPoint"})
        for index, relation in enumerate(ordered):
            source_x = centers[relation["from"]]
            target_x = centers[relation["to"]]
            y = 255 + index * 90
            kind = relation["kind"]
            style = ("html=0;strokeColor=#1D4ED8;strokeWidth=2;fontSize=13;"
                     "labelBackgroundColor=#FFFFFF;endArrow=" +
                     ("block;endFill=1;" if kind == "call" else "open;endFill=0;") +
                     ("dashed=1;" if kind == "return" else ""))
            message = ET.SubElement(root, "mxCell", {"id": "message_" + str(index),
                              "value": relation["label"], "style": style, "edge": "1", "parent": "1"})
            geometry = ET.SubElement(message, "mxGeometry", {"relative": "1", "as": "geometry"})
            if source_x == target_x:
                ET.SubElement(geometry, "mxPoint", {"x": str(source_x), "y": str(y), "as": "sourcePoint"})
                route = ET.SubElement(geometry, "Array", {"as": "points"})
                ET.SubElement(route, "mxPoint", {"x": str(source_x + 90), "y": str(y)})
                ET.SubElement(route, "mxPoint", {"x": str(source_x + 90), "y": str(y + 34)})
                ET.SubElement(geometry, "mxPoint", {"x": str(source_x), "y": str(y + 34),
                                                    "as": "targetPoint"})
            else:
                ET.SubElement(geometry, "mxPoint", {"x": str(source_x), "y": str(y),
                                                    "as": "sourcePoint"})
                ET.SubElement(geometry, "mxPoint", {"x": str(target_x), "y": str(y),
                                                    "as": "targetPoint"})
    elif profile == "bpmn-process":
        ranks = _bpmn_layout_ranks(ir)
        pools = {}
        for item in ir["elements"]:
            pools.setdefault(item["pool"], {}).setdefault(item["lane"], []).append(item)
        next_y = 145
        rightmost = 0
        for pool_index, (pool, lanes) in enumerate(sorted(pools.items())):
            columns = min(6, max(ranks.get(item["id"], 0)
                                 for items in lanes.values() for item in items) + 1)
            pool_right = 240 + (columns - 1) * 250 + 180 + 65
            rightmost = max(rightmost, pool_right)
            rows = {lane: _bpmn_lane_rows(items, ranks, columns) for lane, items in lanes.items()}
            lane_heights = {lane: max(160, 50 + len(positions_in_lane) * 120)
                            for lane, positions_in_lane in rows.items()}
            pool_height = 42 + sum(lane_heights.values())
            _cell(root, "pool_" + str(pool_index), pool, 45, next_y, pool_right - 45, pool_height,
                  "container=1;rounded=0;html=0;fillColor=#F1F5F9;strokeColor=#64748B;fontSize=17;align=left;verticalAlign=top;spacing=12;")
            lane_y = next_y + 42
            lane_order = sorted(lanes, key=lambda lane: (min(ranks.get(item["id"], 0) for item in lanes[lane]), lane))
            for lane_index, lane in enumerate(lane_order):
                height = lane_heights[lane]
                _cell(root, f"lane_{pool_index}_{lane_index}", lane, 105, lane_y, pool_right - 105, height,
                      "swimlane;html=0;rounded=0;fillColor=#FFFFFF;strokeColor=#94A3B8;fontSize=16;")
                for index, row in enumerate(rows[lane]):
                    for column, item in row:
                        positions[item["id"]] = (240 + column * 250, lane_y + 50 + index * 120, 180, 72)
                lane_y += height
            next_y += pool_height + 28
        width = max(rightmost - 60, _display_units(ir["title"]) * 14 + 24, _display_units(legend) * 8 + 24)
        model = mx.find("diagram/mxGraphModel")
        model.attrib.update(pageWidth=str(width + 120), pageHeight=str(next_y + 40))
        for cell_id in ("title", "legend"):
            cell = root.find(f"mxCell[@id='{cell_id}']/mxGeometry")
            if cell is not None:
                cell.set("width", str(width))
        for index, relation in enumerate(ir["relations"]):
            arrows = ("dashed=1;startArrow=oval;startFill=0;endArrow=block;endFill=0;"
                      if relation["kind"] == "message" else "endArrow=block;endFill=1;")
            style = "edgeStyle=orthogonalEdgeStyle;html=0;strokeWidth=2;" + arrows
            _edge(root, "edge_" + str(index), relation["label"], relation["from"], relation["to"], style)
        for item in ir["elements"]:
            x, y, width, height = positions[item["id"]]
            kind = item["type"]
            style = ("ellipse;" if kind.endswith("event") else
                     "rhombus;" if kind.endswith("gateway") else "rounded=1;")
            if kind.endswith("event"):
                x += 54
                width = height = 72
            elif kind.endswith("gateway"):
                x += 47
                width = height = 86
            marker = ({"parallel_gateway": "+", "exclusive_gateway": "×"}.get(kind)
                      or ("✉" if item.get("eventKind") == "message" else ""))
            _cell(root, "node_" + item["id"], item["name"], x, y, width, height,
                  style + "whiteSpace=wrap;html=0;fillColor=#FFFFFF;strokeColor=#334155;fontSize=15;" +
                  ("strokeWidth=3;" if kind == "end_event" else "strokeWidth=1.5;") +
                  ("verticalAlign=bottom;spacingBottom=8;" if marker else ""))
            if marker:
                _cell(root, "marker_" + item["id"], marker, x + width / 2 - 16, y + 6, 32, 34,
                      "text;html=0;strokeColor=none;fillColor=none;fontSize=18;fontStyle=1;").set(
                          "data-diagram-role", "notation-marker")
    else:
        markers = {"1": "ERmandOne", "0..1": "ERzeroToOne",
                   "0..*": "ERzeroToMany", "1..*": "ERoneToMany"}
        for index, relation in enumerate(ir["relations"]):
            label = (relation["fromCardinality"] + " " + relation["label"] + " " +
                     relation["toCardinality"])
            _edge(root, "edge_" + str(index), label, relation["from"], relation["to"],
                  "edgeStyle=entityRelationEdgeStyle;html=0;startArrow=" +
                  markers[relation["fromCardinality"]] + ";endArrow=" +
                  markers[relation["toCardinality"]] + ";strokeWidth=2;")
        elements = ir["elements"]
        row_y = 170
        for start in range(0, len(elements), 4):
            row_height = 0
            for column, item in enumerate(elements[start:start + 4]):
                fields = item.get("fields", [])
                details = [field["name"] + ": " + field["type"] +
                           (" [" + field["key"] + "]" if field.get("key") else "") for field in fields]
                label = "\n".join([item["name"], *details])
                height = max(90, 55 + 28 * len(fields))
                _cell(root, "node_" + item["id"], label, 100 + column * 420, row_y, 330, height,
                      "rounded=0;html=0;whiteSpace=wrap;fillColor=#EFF6FF;strokeColor=#475569;fontSize=15;align=left;verticalAlign=top;spacing=12;")
                row_height = max(row_height, height)
            row_y += max(230, row_height + 35)
        mx.find("diagram/mxGraphModel").set("pageHeight", str(row_y + 35))
    return ET.tostring(mx, encoding="unicode") + "\n"


def _plantuml(ir):
    profile = ir["profile"]
    lines = ["@startuml"]
    if profile.startswith("c4-"):
        level = profile.split("-")[1].title()
        lines.append(f"!include <C4/C4_{level}>")
        lines.append("LAYOUT_WITH_LEGEND()")
        lines.append("title " + _safe(ir["title"]))
        mapping = {"person": "Person", "software_system": "System",
                   "external_system": "System_Ext", "container": "Container",
                   "component": "Component"}
        scoped_type = ("container" if profile == "c4-container" else
                       "component" if profile == "c4-component" else None)
        scoped = [item for item in ir["elements"] if item["type"] == scoped_type]
        supporting = [item for item in ir["elements"] if item["type"] != scoped_type]
        boundary_alias = "view_scope"
        while any(item["id"] == boundary_alias for item in ir["elements"]):
            boundary_alias += "_"
        if scoped_type:
            macro = "System_Boundary" if profile == "c4-container" else "Container_Boundary"
            scope_name = ir["scope"]["system" if profile == "c4-container" else "container"]
            lines.append(f'{macro}({boundary_alias}, "{_safe(scope_name)}") {{')
        for index, item in enumerate(scoped + supporting):
            if scoped_type and index == len(scoped):
                lines.append("}")
            macro = mapping[item["type"]]
            args = [item["id"], '"' + _safe(item["name"]) + '"']
            if item["type"] in {"container", "component"}:
                args.append('"' + _safe(item["technology"]) + '"')
            args.append('"' + _safe(item["description"]) + '"')
            lines.append(macro + "(" + ", ".join(args) + ")")
        if scoped_type and not supporting:
            lines.append("}")
        for relation in ir["relations"]:
            args = [relation["from"], relation["to"], '"' + _safe(relation["label"]) + '"']
            if relation.get("technology"):
                args.append('"' + _safe(relation["technology"]) + '"')
            lines.append("Rel(" + ", ".join(args) + ")")
    elif profile == "uml-sequence":
        lines.append("title " + _safe(ir["title"]))
        for item in ir["elements"]:
            lines.append(f'participant "{_safe(item["name"])}" as {item["id"]}')
        for relation in sorted(ir["relations"], key=lambda item: item["order"]):
            arrow = "-->" if relation["kind"] == "return" else "->>" if relation["kind"] == "async" else "->"
            lines.append(f'{relation["from"]} {arrow} {relation["to"]} : {_safe(relation["label"])}')
    else:
        lines.append("hide circle")
        lines.append("skinparam linetype ortho")
        lines.append("title " + _safe(ir["title"]))
        for item in ir["elements"]:
            lines.append(f'entity "{_safe(item["name"])}" as {item["id"]} {{')
            for field in item.get("fields", []):
                lines.append("  " + ("*" if field.get("key") == "PK" else "") +
                             _safe(field["name"]) + " : " + _safe(field["type"]) +
                             (" <<" + field["key"] + ">>" if field.get("key") else ""))
            lines.append("}")
        left = {"1": "||", "0..1": "o|", "0..*": "}o", "1..*": "}|"}
        right = {"1": "||", "0..1": "o|", "0..*": "o{", "1..*": "|{"}
        for relation in ir["relations"]:
            lines.append(f'{relation["from"]} {left[relation["fromCardinality"]]}--{right[relation["toCardinality"]]} {relation["to"]} : {_safe(relation["label"])}')
    lines.append("@enduml")
    return "\n".join(lines) + "\n"


def _mermaid(ir):
    profile = ir["profile"]
    if profile.startswith("c4-"):
        lines = ["C4" + profile.split("-")[1].title(), "title " + _safe(ir["title"])]
        mapping = {"person": "Person", "software_system": "System",
                   "external_system": "System_Ext", "container": "Container",
                   "component": "Component"}
        scoped_type = ("container" if profile == "c4-container" else
                       "component" if profile == "c4-component" else None)
        scoped = [item for item in ir["elements"] if item["type"] == scoped_type]
        supporting = [item for item in ir["elements"] if item["type"] != scoped_type]
        boundary_alias = "view_scope"
        while any(item["id"] == boundary_alias for item in ir["elements"]):
            boundary_alias += "_"
        if scoped_type:
            macro = "System_Boundary" if profile == "c4-container" else "Container_Boundary"
            scope_name = ir["scope"]["system" if profile == "c4-container" else "container"]
            lines.append(f'{macro}({boundary_alias}, "{_safe(scope_name)}") {{')
        for index, item in enumerate(scoped + supporting):
            if scoped_type and index == len(scoped):
                lines.append("}")
            args = [item["id"], '"' + _safe(item["name"]) + '"']
            if item["type"] in {"container", "component"}:
                args.append('"' + _safe(item["technology"]) + '"')
            args.append('"' + _safe(item["description"]) + '"')
            lines.append(mapping[item["type"]] + "(" + ", ".join(args) + ")")
        if scoped_type and not supporting:
            lines.append("}")
        for relation in ir["relations"]:
            args = [relation["from"], relation["to"], '"' + _safe(relation["label"]) + '"']
            if relation.get("technology"):
                args.append('"' + _safe(relation["technology"]) + '"')
            lines.append("Rel(" + ", ".join(args) + ")")
    elif profile == "uml-sequence":
        lines = ["sequenceDiagram"]
        for item in ir["elements"]:
            lines.append(f'participant {item["id"]} as {_safe(item["name"])}')
        for relation in sorted(ir["relations"], key=lambda item: item["order"]):
            arrow = "-->>" if relation["kind"] == "return" else "-)" if relation["kind"] == "async" else "->>"
            lines.append(f'{relation["from"]}{arrow}{relation["to"]}: {_safe(relation["label"])}')
    else:
        lines = ["erDiagram"]
        for item in ir["elements"]:
            declaration = f'  {item["id"]}["{_safe(item["name"])}"]'
            fields = item.get("fields", [])
            lines.append(declaration + (" {" if fields else ""))
            for field in fields:
                key = " " + field["key"] if field.get("key") else ""
                lines.append(f'    {_safe(field["type"])} {_safe(field["name"])}{key}')
            if fields:
                lines.append("  }")
        left = {"1": "||", "0..1": "o|", "0..*": "}o", "1..*": "}|"}
        right = {"1": "||", "0..1": "o|", "0..*": "o{", "1..*": "|{"}
        for relation in ir["relations"]:
            if not isinstance(relation.get("identifying"), bool):
                raise ValueError(f'Mermaid ERD relation {relation["from"]} → {relation["to"]} needs evidence-backed identifying (true or false)')
            link = "--" if relation["identifying"] else ".."
            lines.append(f'  {relation["from"]} {left[relation["fromCardinality"]]}{link}'
                         f'{right[relation["toCardinality"]]} {relation["to"]} : "{_safe(relation["label"])}"')
    return "\n".join(lines) + "\n"


def render_view(ir, engine):
    """Render a supported, already validated IR v2 view."""
    profile = ir.get("profile")
    if engine not in CAPABILITIES.get(profile, ()):
        raise ValueError(f"unsupported {profile} diagram with {engine}; choose {sorted(CAPABILITIES.get(profile, []))}")
    return {"drawio": _drawio, "plantuml": _plantuml, "mermaid": _mermaid}[engine](ir)
