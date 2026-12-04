"""Read draw.io pages and inspect supported source geometry."""

import base64
import binascii
import math
import re
import unicodedata
import xml.etree.ElementTree as ET
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import quote, unquote


DIAMOND_VERTICES = {(0, .5), (1, .5), (.5, 0), (.5, 1)}
STRAIGHT_ROUTE_AXIS = {"straight-horizontal": 1, "straight-vertical": 0}
# Source-space screening only; the intended display scale still needs visual review.
SHORT_FLOW_EDGE = 24


def _number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("geometry must be finite")
    return number


def _style(value):
    return dict(part.split("=", 1) for part in value.split(";") if "=" in part)


def _unmeasured_label(style):
    return style.get("placeholders") == "1" or style.get("overflow") == "visible" or any(
        key in style for key in ("textRotation", "labelPosition", "verticalLabelPosition", "labelWidth", "horizontal"))


def _label_visible(style):
    opacity = style.get("textOpacity", "100")
    return style.get("noLabel") != "1" and not re.fullmatch(r"0+(?:\.0*)?%?", opacity.strip())


class _Text(HTMLParser):
    def __init__(self, size, html=False):
        super().__init__()
        self.stack = [size]
        self.lines = [[]]
        self.unsupported = False
        self.html = html
        self.margin = 0

    def handle_starttag(self, tag, attrs):
        if tag not in {"div", "p", "br", "span", "b", "strong", "i", "em", "u"}:
            self.unsupported = True
        attrs = dict(attrs)
        css = dict((key.strip().lower(), value.strip()) for part in (attrs.get("style") or "").split(";")
                   if ":" in part for key, value in [part.split(":", 1)])
        if (tag == "p" or attrs.get("class") or any(key not in {
                "font-size", "font-weight", "font-style", "font-family", "color",
                "background-color", "text-decoration", "margin-top"} for key in css)):
            self.unsupported = True
        for key in ("font-size", "margin-top"):
            if key in css and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?px", css[key]):
                self.unsupported = True
        if tag == "br":
            self.lines.append([("", self.stack[-1])])
            return
        if tag in {"div", "p"} and self.lines[-1]:
            self.lines.append([])
        size = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)px", css.get("font-size", ""))
        self.stack.append(_number(size[1]) if size else self.stack[-1])
        margin = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)px", css.get("margin-top", ""))
        self.margin += _number(margin[1]) if margin else 0

    def handle_endtag(self, tag):
        if tag == "br":
            return
        if tag in {"div", "p"} and self.lines[-1]:
            self.lines.append([])
        if len(self.stack) > 1:
            self.stack.pop()

    def handle_data(self, data):
        if self.html:
            data = re.sub(r"[\t\r\n\f ]+", " ", data)
            if not any(char for char, _ in self.lines[-1]):
                data = data.lstrip(" ")
            for char in data:
                if char != " " or not self.lines[-1] or self.lines[-1][-1][0] != " ":
                    self.lines[-1].append((char, self.stack[-1]))
            return
        for index, part in enumerate(data.split("\n")):
            if index:
                self.lines.append([("", self.stack[-1])])
            self.lines[-1].extend((char, self.stack[-1]) for char in part)


def _text_size(value, style, width):
    size = _number(style.get("fontSize", "12"))
    if size <= 0:
        raise ValueError("fontSize must be positive")
    parser = _Text(size, html=style.get("html") == "1")
    if style.get("html") == "1":
        parser.feed(value)
        parser.close()
    else:
        parser.handle_data(value)
    widest, height = 0, 0
    # shortcut: font advances are estimates; use final image review for actual font/CSS layout.
    for line in parser.lines:
        if parser.html and line and line[-1][0] == " ":
            line = line[:-1]
        used, line_height = 0, size * 1.2
        for char, font in line:
            advance = 0 if not char or unicodedata.combining(char) else font * (
                1 if unicodedata.east_asian_width(char) in {"W", "F"} else 0.6)
            if style.get("whiteSpace") == "wrap" and used and used + advance > width:
                widest = max(widest, used)
                height += line_height
                used, line_height = 0, size * 1.2
            used += advance
            line_height = max(line_height, font * 1.2)
        if line:
            widest = max(widest, used)
            height += line_height
    return widest, height + parser.margin, parser.unsupported


def _overlap(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _hits(first, second, box):
    """Open rectangle intersection, so an endpoint/boundary touch is allowed."""
    low, high = 0.0, 1.0
    for start, end, left, right in ((first[0], second[0], box[0], box[0] + box[2]),
                                   (first[1], second[1], box[1], box[1] + box[3])):
        if start == end:
            if not left < start < right:
                return False
        else:
            limits = sorted(((left - start) / (end - start), (right - start) / (end - start)))
            low, high = max(low, limits[0]), min(high, limits[1])
    return low < high


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _delta(a, b):
    return b[0] - a[0], b[1] - a[1]


def _route_vertices(points):
    vertices = [points[0]]
    for point in points[1:]:
        if point == vertices[-1]:
            continue
        if len(vertices) > 1:
            previous, current = _delta(vertices[-2], vertices[-1]), _delta(vertices[-1], point)
            if _cross(previous, current) == 0 and math.fsum(a * b for a, b in zip(previous, current)) > 0:
                vertices.pop()
        vertices.append(point)
    return vertices


def _fewer_bends(points, obstacles):
    """Find a simpler orthogonal candidate without moving the first/last ports."""
    route = _route_vertices(points)
    if len(route) < 5 or any(a[0] != b[0] and a[1] != b[1] for a, b in zip(route, route[1:])):
        return None
    start, end = route[0], route[-1]
    first, last = _delta(start, route[1]), _delta(route[-2], end)
    if first[1] == 0 and last[1] == 0:
        candidate = [start, (route[1][0], start[1]), (route[1][0], end[1]), end]
    elif first[0] == 0 and last[0] == 0:
        candidate = [start, (start[0], route[1][1]), (end[0], route[1][1]), end]
    elif first[1] == 0:
        candidate = [start, (end[0], start[1]), end]
    else:
        candidate = [start, (start[0], end[1]), end]
    candidate = _route_vertices(candidate)
    if len(candidate) >= len(route) or len(candidate) < 2:
        return None
    initial, final = _delta(candidate[0], candidate[1]), _delta(candidate[-2], candidate[-1])
    if (first[0] * initial[0] + first[1] * initial[1] <= 0 or
            last[0] * final[0] + last[1] * final[1] <= 0):
        return None
    if any(_hits(a, b, box) for a, b in zip(candidate, candidate[1:]) for box in obstacles):
        return None
    return candidate


def _route_contact(a, b, c, d):
    """Return a crossing, shared span, or endpoint contact between two nonzero segments."""
    if any(max(a[i], b[i]) < min(c[i], d[i]) or max(c[i], d[i]) < min(a[i], b[i]) for i in (0, 1)):
        return None, ()
    first, second, offset = _delta(a, b), _delta(c, d), _delta(a, c)
    divisor = _cross(first, second)
    if divisor:
        along_first, along_second = _cross(offset, second) / divisor, _cross(offset, first) / divisor
        if 0 < along_first < 1 and 0 < along_second < 1:
            return "edge_crossing", ()
        if 0 <= along_first <= 1 and 0 <= along_second <= 1:
            point = next(point for fraction, point in (
                (along_first, a), (along_first - 1, b), (along_second, c), (along_second - 1, d))
                         if fraction == 0)
            return "edge_touch", (point,)
    elif _cross(offset, first) == 0:
        axis = int(first[0] == 0)
        left, right = sorted((a, b), key=lambda point: point[axis])
        other_left, other_right = sorted((c, d), key=lambda point: point[axis])
        start = max(left, other_left, key=lambda point: point[axis])
        end = min(right, other_right, key=lambda point: point[axis])
        if start[axis] < end[axis]:
            return "edge_overlap", (start, end)
        if start == end:
            return "edge_touch", (start,)
    return None, ()


def _flow_route_warnings(routes, cells):
    routes = {ident: _route_vertices(points) for ident, points in routes.items()}
    ordered = list(routes)
    for index, ident in enumerate(ordered):
        first = routes[ident]
        for other in ordered[index + 1:]:
            second = routes[other]
            shared_legs = set()
            if first != second:
                for side, end, leg in (("source", 0, (0, 0)),
                                       ("target", -1, (len(first) - 2, len(second) - 2))):
                    terminal = cells[ident].get(side)
                    if terminal and terminal == cells[other].get(side) and first[end] == second[end]:
                        shared_legs.add(leg)
            joined = {first[0], first[-1]} & {second[0], second[-1]}
            touches, overlaps, crosses = set(), False, False
            for i, (a, b) in enumerate(zip(first, first[1:])):
                for j, (c, d) in enumerate(zip(second, second[1:])):
                    contact, points = _route_contact(a, b, c, d)
                    if contact == "edge_crossing":
                        crosses = True
                    elif contact == "edge_overlap":
                        if (i, j) in shared_legs:
                            joined.update(points)
                        else:
                            overlaps = True
                    elif contact == "edge_touch":
                        touches.update(points)
            if crosses:
                yield f"edge_crossing: {ident} crosses {other}"
            if overlaps:
                yield f"edge_overlap: {ident} shares a route span with {other}"
            if touches - joined:
                yield f"edge_touch: {ident} touches {other} away from a shared endpoint"


@dataclass
class DrawioPage:
    id: str
    name: str
    cells: dict
    unreadable: str = ""
    settings: dict = field(default_factory=dict)


def _drawio_cells(model):
    if model.tag != "mxGraphModel":
        raise ValueError("expected mxGraphModel")
    roots = model.findall("root")
    if len(roots) != 1:
        raise ValueError("expected one draw.io root container")
    cells = {}
    for entry in roots[0]:
        if entry.tag == "mxCell":
            cell = entry
        elif entry.tag in {"object", "UserObject"}:
            wrapped = entry.findall("mxCell")
            if len(wrapped) != 1:
                raise ValueError("wrapped draw.io cell must contain one mxCell")
            cell, wrapper = wrapped[0], entry
            if wrapper.get("id"):
                cell.set("id", wrapper.get("id"))
            if wrapper.get("label") is not None:
                cell.set("value", wrapper.get("label"))
            if wrapper.get("placeholders") is not None:
                cell.set("placeholders", wrapper.get("placeholders"))
        else:
            raise ValueError(f"unsupported draw.io root entry: {entry.tag}")
        ident = cell.get("id")
        if not ident or ident in cells:
            raise ValueError("missing or duplicate cell id")
        cells[ident] = cell
    if not cells:
        raise ValueError("draw.io page has no cells")
    model_roots = []
    for ident, cell in cells.items():
        if not cell.get("parent"):
            model_roots.append(ident)
        for attribute in ("parent", "source", "target"):
            reference = cell.get(attribute)
            if reference and reference not in cells:
                raise ValueError(f"{ident}: {attribute} references missing cell {reference}")
    if len(model_roots) != 1 or any(cells[model_roots[0]].get(kind) == "1" for kind in ("edge", "vertex")):
        raise ValueError("draw.io model must have one structural root cell")
    connected = set(model_roots)
    for ident in cells:
        pending = set()
        while ident not in connected:
            if ident in pending:
                raise ValueError(f"{ident}: cyclic parent")
            pending.add(ident)
            ident = cells[ident].get("parent")
        connected.update(pending)
    return cells


def read_drawio_pages(xml):
    root = ET.fromstring(xml)
    if root.tag == "mxGraphModel":
        return [DrawioPage("0", "1", _drawio_cells(root), settings=root.attrib)]
    if root.tag != "mxfile":
        raise ValueError("expected mxfile or mxGraphModel")
    pages, ids = [], set()
    for index, page in enumerate(root.findall("diagram")):
        ident = page.get("id") or str(index)
        name = page.get("name") or ident
        if ident in ids:
            raise ValueError(f"duplicate draw.io page id: {ident}")
        ids.add(ident)
        model = page.find("mxGraphModel")
        if model is None:
            try:
                payload = base64.b64decode("".join((page.text or "").split()), validate=True)
                inflater = zlib.decompressobj(-zlib.MAX_WBITS)
                limit = 32 * 1024 * 1024
                data = inflater.decompress(payload, limit + 1)
                if len(data) > limit or not inflater.eof or inflater.unused_data:
                    raise ValueError("invalid or oversized compressed model")
                encoded = data.decode("ascii")
                if re.search(r"%(?![0-9a-fA-F]{2})", encoded):
                    raise ValueError("invalid percent encoding in compressed model")
                model = ET.fromstring(unquote(encoded, errors="strict"))
            except (binascii.Error, zlib.error, UnicodeError, ET.ParseError, ValueError) as error:
                pages.append(DrawioPage(ident, name, {}, str(error)))
                continue
        try:
            cells = _drawio_cells(model)
        except ValueError as error:
            raise ValueError(f"page {name}: {error}") from error
        pages.append(DrawioPage(ident, name, cells, settings=model.attrib))
    if not pages:
        raise ValueError("draw.io document has no pages")
    return pages


def drawio_visible_cells(page):
    cells = page.cells
    visible = {}
    for ident in cells:
        chain = []
        current = ident
        while current and current not in visible:
            chain.append(current)
            current = cells[current].get("parent")
        for current in reversed(chain):
            cell = cells[current]
            parent = cell.get("parent")
            visible[current] = cell.get("visible") != "0" and (
                not parent or visible[parent] and cells[parent].get("collapsed") != "1")
    return {ident: cell for ident, cell in cells.items() if visible[ident]}


def drawio_material(pages, *, flow_only=False, visible_only=False):
    items = {}
    for page in pages:
        if page.unreadable:
            raise ValueError(f"page {page.name}: cannot inspect compressed model: {page.unreadable}")
        cells = drawio_visible_cells(page) if visible_only else page.cells
        for ident, cell in cells.items():
            tokens = cell.get("style", "").split(";")
            if flow_only and ("container=1" in tokens or "swimlane" in tokens or "shape=swimlane" in tokens
                              or cell.get("data-diagram-role") == "lifeline"):
                continue
            if (cell.get("vertex") == "1" or cell.get("edge") == "1") and "text" not in tokens:
                ref = (f"cell:{ident}" if len(pages) == 1 else
                       f"page:{quote(page.id, safe='')}:cell:{quote(ident, safe='')}")
                items[ref] = (ident, ET.tostring(cell, encoding="unicode").rstrip())
    return items


def _page(page, problems, unchecked, layout_warnings, *, flow_layout):
    cells = drawio_visible_cells(page)
    if not any(cell.get("vertex") == "1" or cell.get("edge") == "1" for cell in cells.values()):
        if any(cell.get("vertex") == "1" or cell.get("edge") == "1" for cell in page.cells.values()):
            problems.append("no visible diagram vertices or edges to export")
            return
        unchecked.append("no diagram vertices or edges to inspect")
    vertices, labels, routes = {}, {}, {}
    styles = {ident: _style(cell.get("style", "")) for ident, cell in cells.items()}
    diamonds = {
        ident for ident, cell in cells.items()
        if flow_layout and cell.get("vertex") == "1"
        and (styles[ident].get("shape") == "rhombus" or
             ("rhombus" in cell.get("style", "").split(";") and "shape" not in styles[ident]))
    }
    decision_branches = Counter(cell.get("source") for cell in cells.values()
                                if cell.get("edge") == "1" and cell.get("source") in diamonds)
    children = defaultdict(list)
    for ident, cell in cells.items():
        children[cell.get("parent")].append(ident)
    geometry = {ident: cell.find("mxGeometry") for ident, cell in cells.items()}
    boxes, uncertain = {}, {}

    def vertex_parent(ident):
        parent = cells[ident].get("parent")
        return parent if parent in cells and cells[parent].get("vertex") == "1" else None

    def fill_ancestors(ident, cache, compute):
        pending = []
        current = ident
        while current is not None and current not in cache:
            pending.append(current)
            current = vertex_parent(current)
        for current in reversed(pending):
            cache[current] = compute(current, cache.get(vertex_parent(current)))

    def inspect(ident, parent_uncertain):
        if parent_uncertain:
            return True
        shape_geometry = geometry[ident]
        return ((shape_geometry is not None and shape_geometry.get("relative") == "1")
                or any(styles[ident].get(key, "0") != "0" for key in ("rotation", "flipH", "flipV"))
                or (ident not in diamonds and styles[ident].get("shape", "rectangle") not in {"rectangle", "swimlane"})
                or any(token and "=" not in token and token not in {"text", "swimlane", "group"}
                       and not (token == "rhombus" and ident in diamonds)
                       for token in cells[ident].get("style", "").split(";"))
                or shape_geometry is not None and any(_number(shape_geometry.get(key, "0")) == 0
                                                      for key in ("width", "height")))

    def uncertain_geometry(ident):
        fill_ancestors(ident, uncertain, inspect)
        return uncertain[ident]

    def absolute_box(ident, origin):
        shape_geometry = geometry[ident]
        if shape_geometry is None or shape_geometry.get("relative") == "1":
            raise ValueError(f"{ident}: missing or relative vertex geometry")
        box = tuple(_number(shape_geometry.get(key, "0")) for key in ("x", "y", "width", "height"))
        if box[2] <= 0 or box[3] <= 0:
            raise ValueError(f"{ident}: width and height must be positive")
        return (box[0] + origin[0], box[1] + origin[1], *box[2:]) if origin else box

    def rectangle(ident):
        fill_ancestors(ident, boxes, absolute_box)
        return boxes[ident]

    def label(ident, value, style, box):
        if (_unmeasured_label(style) or cells[ident].get("placeholders") == "1" or
                cells[ident].find("mxGeometry/mxPoint[@as='offset']") is not None):
            unchecked.append(f"{ident}: external/transformed/substituted label needs image review")
            return
        spacing = _number(style.get("spacing", "2"))
        left = spacing + _number(style.get("spacingLeft", "0"))
        right = spacing + _number(style.get("spacingRight", "0"))
        top = spacing + _number(style.get("spacingTop", "0"))
        bottom = spacing + _number(style.get("spacingBottom", "0"))
        width, height, unsupported = _text_size(value, style, max(0, box[2] - left - right))
        if unsupported:
            unchecked.append(f"{ident}: rich HTML needs exported image review")
            return
        if width > box[2] - left - right or height > box[3] - top - bottom:
            problems.append(f"text_fit: {ident}: full text may be clipped; widen/heighten the card or split the view")
        x = box[0] + (left if style.get("align") == "left" else
                      box[2] - right - width if style.get("align") == "right" else (box[2] - width) / 2)
        y = box[1] + (top if style.get("verticalAlign") == "top" else
                      box[3] - bottom - height if style.get("verticalAlign") == "bottom" else (box[3] - height) / 2)
        labels[ident] = (x, y, width, height)

    page_width, page_height = (_number(page.settings.get(key, "0")) for key in ("pageWidth", "pageHeight"))
    for ident, cell in cells.items():
        if cell.get("vertex") != "1":
            continue
        style = styles[ident]
        image = unquote(style.get("image", "")).strip().casefold()
        if image.startswith(("https://", "http://", "//")):
            unchecked.append(f"{ident}: external image availability is unverified; inspect the exported image")
        if uncertain_geometry(ident):
            unchecked.append(f"{ident}: relative/transformed/unsupported geometry needs image review")
            continue
        box = rectangle(ident)
        if page_width > 0 and page_height > 0 and (
                box[0] < 0 or box[1] < 0 or box[0] + box[2] > page_width or box[1] + box[3] > page_height):
            unchecked.append(f"{ident}: outside page guides; verify exported bounds")
        if ident in diamonds:
            unchecked.append(f"{ident}: diamond outline and label need exported image review")
            continue
        swimlane = "swimlane" in cell.get("style", "").split(";") or style.get("shape") == "swimlane"
        container = swimlane or style.get("container") == "1" or any(
            cells[child].get("vertex") == "1" and geometry[child] is not None
            and geometry[child].get("relative") != "1" for child in children[ident])
        if container and not (swimlane or style.get("container") == "1"):
            unchecked.append(f"{ident}: parent role is ambiguous; verify group/node bounds")
        text_only = "text" in cell.get("style", "").split(";")
        invisible_box = all(style.get(key, "none" if text_only else "") == "none"
                            for key in ("fillColor", "strokeColor"))
        if not container and not invisible_box:
            vertices[ident] = box
        if cell.get("value") and _label_visible(style):
            if swimlane:
                unchecked.append(f"{ident}: swimlane header needs image review")
            else:
                label(ident, cell.get("value"), style, box)

    min_gap = 16 if flow_layout else 0
    for siblings in children.values():
        candidates = [ident for ident in siblings if ident in vertices and
                      "text" not in cells[ident].get("style", "").split(";")]
        if len(candidates) < 2:
            continue
        span = [max(vertices[ident][axis] for ident in candidates) - min(vertices[ident][axis] for ident in candidates)
                for axis in (0, 1)]
        axis = int(span[1] > span[0])
        ordered = sorted(candidates, key=lambda ident: vertices[ident][axis])
        for i, ident in enumerate(ordered):
            box = vertices[ident]
            for j in range(i + 1, len(ordered)):
                other = ordered[j]
                candidate = vertices[other]
                if candidate[axis] >= box[axis] + box[axis + 2] + min_gap:
                    break
                if _overlap(box, candidate):
                    finding = f"node_overlap: {ident} overlaps {other}"
                    (problems if flow_layout else unchecked).append(finding)
                    break
                gaps = [max(box[k] - candidate[k] - candidate[k + 2], candidate[k] - box[k] - box[k + 2])
                        for k in (0, 1)]
                if min(gaps) < 0 <= max(gaps) < min_gap:
                    layout_warnings.append(f"node_spacing: {ident} and {other} have a {max(gaps):g}-unit gap")

    for ident, cell in cells.items():
        if cell.get("edge") != "1":
            continue
        if cell.get("data-diagram-role") == "lifeline":
            unchecked.append(f"{ident}: sequence lifeline needs notation/image review")
            continue
        style = styles[ident]
        edge_geometry = geometry[ident]
        if edge_geometry is None:
            raise ValueError(f"{ident}: missing edge geometry")
        if any(cell.get(side) and cell.get(side) not in cells for side in ("source", "target")):
            unchecked.append(f"{ident}: hidden terminal needs exported image review")
            continue
        parent = cells.get(cell.get("parent"))
        if parent is not None and parent.get("vertex") == "1":
            unchecked.append(f"{ident}: nested edge coordinates need image review")
            continue
        if style.get("noEdgeStyle") != "1" and style.get("edgeStyle", "none") not in {"none", ""}:
            unchecked.append(f"{ident}: automatic route needs exported image review")
            continue
        if style.get("curved") == "1" or style.get("rounded") == "1":
            unchecked.append(f"{ident}: curved route needs exported image review")
            continue
        if (any(style.get(key, "0") != "0" for key in (
                "exitDx", "exitDy", "entryDx", "entryDy", "perimeterSpacing", "sourcePerimeterSpacing", "targetPerimeterSpacing")) or
                any(cell.get(side) in cells and uncertain_geometry(cell.get(side)) for side in ("source", "target"))):
            unchecked.append(f"{ident}: offset/transformed terminal needs image review")
            continue
        endpoints = []
        for side, prefix, key in (("source", "exit", "sourcePoint"), ("target", "entry", "targetPoint")):
            terminal = cell.get(side)
            point = edge_geometry.find(f"mxPoint[@as='{key}']")
            if terminal in cells and all(prefix + axis in style for axis in ("X", "Y")):
                x, y, width, height = rectangle(terminal)
                px, py = (_number(style[prefix + axis]) for axis in ("X", "Y"))
                fixed_perimeter = ((px, py) in DIAMOND_VERTICES
                                   if terminal in diamonds else
                                   0 <= px <= 1 and 0 <= py <= 1 and (px in (0, 1) or py in (0, 1)))
                if style.get(prefix + "Perimeter") != "0" and not fixed_perimeter:
                    unchecked.append(f"{ident}: projected perimeter port needs image review")
                    break
                if 2 <= decision_branches[terminal] <= 3 and (px, py) not in DIAMOND_VERTICES:
                    layout_warnings.append(f"decision_port: {ident} meets {terminal} away from a diamond vertex")
                endpoints.append((x + width * px, y + height * py))
            elif point is not None:
                endpoints.append((_number(point.get("x", "0")), _number(point.get("y", "0"))))
            else:
                unchecked.append(f"{ident}: implicit terminal needs exported image review")
                break
        if len(endpoints) != 2:
            continue
        points = [endpoints[0], *[(_number(p.get("x", "0")), _number(p.get("y", "0")))
                                  for p in edge_geometry.findall("Array[@as='points']/mxPoint")], endpoints[1]]
        if all(point == points[0] for point in points):
            unchecked.append(f"{ident}: zero-length route needs image review")
            continue
        routes[ident] = points
        axis = STRAIGHT_ROUTE_AXIS.get(cell.get("data-flow-route")) if flow_layout else None
        if axis is not None:
            terminals = [cell.get(side) for side in ("source", "target")]
            centers = [rectangle(terminal) for terminal in terminals if terminal in cells]
            if len(centers) == 2 and not math.isclose(
                    centers[0][axis] + centers[0][axis + 2] / 2,
                    centers[1][axis] + centers[1][axis + 2] / 2, rel_tol=0, abs_tol=1e-6):
                layout_warnings.append(f"route_alignment: {ident} has misaligned terminal centers")
            if len(_route_vertices(points)) != 2 or not math.isclose(
                    points[0][axis], points[-1][axis], rel_tol=0, abs_tol=1e-6):
                layout_warnings.append(f"edge_detour: {ident} does not follow its declared straight route")
        if page_width > 0 and page_height > 0 and any(
                not (0 <= x <= page_width and 0 <= y <= page_height) for x, y in points):
            unchecked.append(f"{ident}: route outside page guides; verify exported bounds")
        for other, box in vertices.items():
            if other not in {cell.get("source"), cell.get("target")} and any(
                    _hits(a, b, box) for a, b in zip(points, points[1:])):
                problems.append(f"edge_node: {ident} intersects {other}")
        if not cell.get("value") or not _label_visible(style):
            continue
        if (_unmeasured_label(style) or edge_geometry.get("relative") != "1" or
                edge_geometry.find("mxPoint[@as='offset']") is not None):
            unchecked.append(f"{ident}: noncentral edge label needs image review")
            continue
        label_x, label_y = (_number(edge_geometry.get(key, "0")) for key in ("x", "y"))
        inline_label = (flow_layout and style.get("labelBackgroundColor", "none").lower()
                        not in {"", "none", "transparent"} and label_y == 0 and -1 <= label_x <= 1)
        if (label_x != 0 or label_y != 0) and not inline_label:
            unchecked.append(f"{ident}: noncentral edge label needs image review")
            continue
        label_route = _route_vertices(points)
        lengths = [math.dist(a, b) for a, b in zip(label_route, label_route[1:])]
        remaining = sum(lengths) * (1 + label_x) / 2
        for index, (a, b, length) in enumerate(zip(label_route, label_route[1:], lengths)):
            if remaining <= length and length:
                center = tuple(a[i] + (b[i] - a[i]) * remaining / length for i in (0, 1))
                width, height, unsupported = _text_size(cell.get("value"), style, float("inf"))
                if unsupported:
                    unchecked.append(f"{ident}: rich HTML needs exported image review")
                else:
                    labels[ident] = (center[0] - width / 2, center[1] - height / 2, width, height)
                    if inline_label:
                        dx, dy = _delta(a, b)
                        half_span = (abs(dx) * width + abs(dy) * height) / (2 * length)
                        start = (_number(style.get("startSize", "6")) if index == 0
                                 and style.get("startArrow", "none") not in {"", "none"} else 0)
                        end = (_number(style.get("endSize", "6")) if index == len(lengths) - 1
                               and style.get("endArrow", "classic") not in {"", "none"} else 0)
                        if min(remaining - start, length - remaining - end) - half_span < 5:
                            layout_warnings.append(
                                f"edge_label_clearance: {ident} needs more visible line before and after the label")
                break
            remaining -= length

    if flow_layout:
        for ident, points in routes.items():
            source, target = cells[ident].get("source"), cells[ident].get("target")
            if source not in cells or target not in cells:
                continue
            route = _route_vertices(points)
            if len(route) == 2 and math.dist(*route) < SHORT_FLOW_EDGE:
                layout_warnings.append(
                    f"edge_short: {ident} has a short source-space connector; check displayed arrow and line")
            obstacles = [box for other, box in vertices.items() if other not in {source, target}]
            obstacles.extend(rectangle(other) for other in diamonds
                             if other not in {source, target} and not uncertain_geometry(other))
            obstacles.extend(box for other, box in labels.items() if other not in {ident, source, target})
            if _fewer_bends(route, obstacles):
                layout_warnings.append(
                    f"edge_extra_bends: {ident} may use fewer bends; review other lines and labels")
        # A symmetric split from a decision's single vertical/horizontal vertex
        # can hide which branch belongs on each side; leave the final choice to review.
        decision_routes = defaultdict(list)
        for ident, route in routes.items():
            source, target = cells[ident].get("source"), cells[ident].get("target")
            if (source in diamonds and target in cells and cells[target].get("vertex") == "1"
                    and not uncertain_geometry(target)):
                decision_routes[source].append((route, rectangle(target)))
        for diamond in diamonds:
            if not 2 <= decision_branches[diamond] <= 3 or uncertain_geometry(diamond):
                continue
            x, y, width, height = rectangle(diamond)
            for point, axis in (((x + width / 2, y), 0), ((x + width / 2, y + height), 0),
                                ((x, y + height / 2), 1), ((x + width, y + height / 2), 1)):
                offsets = []
                for route, target_box in decision_routes[diamond]:
                    if route[0] == point:
                        offsets.append(target_box[axis] + target_box[axis + 2] / 2 - point[axis])
                if any(offset < 0 for offset in offsets) and any(offset > 0 for offset in offsets):
                    layout_warnings.append(
                        f"decision_split: {diamond} shares one vertex for opposite branches; review branch ports")
        layout_warnings.extend(_flow_route_warnings(routes, cells))

    label_items = list(labels.items())
    for index, (ident, box) in enumerate(label_items):
        for other, node in vertices.items():
            if ident != other and _overlap(box, node):
                problems.append(f"label_node: {ident} overlaps {other}")
        for j in range(index + 1, len(label_items)):
            other, second = label_items[j]
            if _overlap(box, second):
                problems.append(f"label_overlap: {ident} overlaps {other}")
        for other, points in routes.items():
            edge = cells[other]
            if ident not in {other, edge.get("source"), edge.get("target")} and any(
                    _hits(a, b, box) for a, b in zip(points, points[1:])):
                problems.append(f"label_edge: {ident} intersects {other}")


def check_drawio_quality(xml, *, pages=None, flow_layout=False):
    problems, unchecked, layout_warnings = [], [], []
    try:
        for page in read_drawio_pages(xml) if pages is None else pages:
            if page.unreadable:
                unchecked.append(f"page {page.name}: cannot inspect compressed model: {page.unreadable}")
                continue
            page_problems, page_unchecked, page_warnings = [], [], []
            _page(page, page_problems, page_unchecked, page_warnings, flow_layout=flow_layout)
            problems.extend(f"page {page.name}: {p}" for p in page_problems)
            unchecked.extend(f"page {page.name}: {p}" for p in page_unchecked)
            layout_warnings.extend(f"page {page.name}: {p}" for p in page_warnings)
    except (ET.ParseError, ValueError, KeyError, TypeError) as error:
        problems.append(f"invalid draw.io geometry: {error}")
    result = {"status": "fail" if problems else "partial" if unchecked or layout_warnings else "pass",
              "problems": problems, "unchecked": unchecked,
              "textMeasurement": "estimated", "visualReview": "required"}
    if flow_layout:
        result["layoutWarnings"] = layout_warnings
    return result
