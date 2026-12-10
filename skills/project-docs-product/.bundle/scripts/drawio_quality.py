"""Read draw.io pages and inspect supported source geometry."""

import base64
import binascii
import math
import re
import unicodedata
import xml.etree.ElementTree as ET
import zlib
from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from html.parser import HTMLParser
from urllib.parse import quote, unquote

if __package__:
    from .export_file_checks import inline_css
else:
    from export_file_checks import inline_css


DIAMOND_VERTICES = {(0, .5), (1, .5), (.5, 0), (.5, 1)}
DIRECTIONAL_ARROWHEADS = {"async", "block", "blockThin", "classic", "classicThin", "doubleBlock",
                          "open", "openAsync", "openThin"}
FILLED_ARROWHEADS = (DIRECTIONAL_ARROWHEADS - {"open", "openAsync", "openThin"}
                     | {"box", "circle", "diamond", "diamondThin", "oval"})
STRAIGHT_ROUTE_AXIS = {"straight-horizontal": 1, "straight-vertical": 0}
EDGE_ENDS = (("source", "exit", "start", "sourcePoint", 0), ("target", "entry", "end", "targetPoint", -1))
# draw.io's LINE_ARCSIZE is a diameter, and draw.io rounds edges by default.
DEFAULT_LINE_ARC_SIZE = 20
HTML_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
                  "param", "source", "track", "wbr"}


class DrawioWarning(StrEnum):
    BRANCH_LABEL = "branch_label"
    EDGE_ARROW_CONNECTION = "edge_arrow_connection"
    EDGE_CROSSING = "edge_crossing"
    EDGE_DETOUR = "edge_detour"
    EDGE_MIXED_ROUTING = "edge_mixed_routing"
    EDGE_OVERLAP = "edge_overlap"
    EDGE_TERMINAL_CROSSING = "edge_terminal_crossing"
    EDGE_TOUCH = "edge_touch"
    NODE_SPACING = "node_spacing"
    ROUTE_ALIGNMENT = "route_alignment"


def _number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("geometry must be finite")
    return number


def _style(value):
    return dict(part.split("=", 1) for part in value.split(";") if "=" in part)


def _curved_route(style):
    return style.get("curved") == "1" or style.get("bezier") == "1"


def _unmeasured_label(style):
    return style.get("placeholders") == "1" or style.get("overflow") == "visible" or any(
        key in style for key in ("textRotation", "labelPosition", "verticalLabelPosition", "labelWidth", "horizontal"))


def _zero_opacity(value):
    return re.fullmatch(r"[+-]?(?:0+(?:\.0*)?|\.0+)%?", value.strip()) is not None


def _label_visible(style):
    return style.get("noLabel") != "1" and not _zero_opacity(style.get("textOpacity", "100"))


class _Text(HTMLParser):
    def __init__(self, size, html=False):
        super().__init__()
        self.stack = [(None, size, False, False, False)]
        self.lines = [[]]
        self.unsupported = False
        self.visibility_unknown = False
        self.has_painted_text = False
        self.html = html
        self.margin = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        css = inline_css(attrs.get("style") or "")
        _, current_size, ancestor_suppressed, ancestor_visibility_hidden, ancestor_transparent_color = self.stack[-1]
        display, visibility, opacity, color = (css.get(key, "").lower()
                                               for key in ("display", "visibility", "opacity", "color"))
        # A child can override visibility, but it cannot undo its parent's display/opacity.
        suppressed = ancestor_suppressed or display == "none" or _zero_opacity(opacity) or ("hidden" in attrs and not display)
        visibility_hidden = visibility == "hidden" if visibility in {"hidden", "visible"} else ancestor_visibility_hidden
        transparent_color = (ancestor_transparent_color if color in {"", "inherit", "unset", "currentcolor"}
                             else color == "transparent")
        known_tag = tag in {"div", "p", "br", "span", "b", "strong", "i", "em", "u"}
        text_styles = {"font-size", "font-weight", "font-style", "font-family", "color", "background-color",
                       "text-decoration", "margin-top"}
        if not known_tag or tag == "p" or attrs.get("class") or "hidden" in attrs or css.keys() - text_styles:
            self.unsupported = True
        if not suppressed and (
                not known_tag or attrs.get("class") or css.keys() - text_styles - {"visibility"}
                or visibility not in {"", "hidden", "visible"} or color.startswith("var(")
                or color in {"revert", "revert-layer"}):
            self.visibility_unknown = True
        for key in ("font-size", "margin-top"):
            if key in css and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?px", css[key]):
                self.unsupported = True
        if tag == "br":
            if not (suppressed or visibility_hidden):
                self.lines.append([("", current_size)])
            return
        if tag in HTML_VOID_TAGS:
            return
        if tag in {"div", "p"} and self.lines[-1]:
            self.lines.append([])
        size = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)px", css.get("font-size", ""))
        self.stack.append((tag, _number(size[1]) if size else current_size,
                           suppressed, visibility_hidden, transparent_color))
        margin = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)px", css.get("margin-top", ""))
        self.margin += _number(margin[1]) if margin else 0

    def handle_endtag(self, tag):
        if tag in HTML_VOID_TAGS:
            return
        if tag in {"div", "p"} and self.lines[-1]:
            self.lines.append([])
        if len(self.stack) > 1:
            if self.stack[-1][0] != tag:
                self.visibility_unknown = True
            self.stack.pop()

    def handle_data(self, data):
        _, current_size, suppressed, visibility_hidden, transparent_color = self.stack[-1]
        if suppressed or visibility_hidden:
            return
        if self.html:
            if not transparent_color and _has_nonblank_label_text(data):
                self.has_painted_text = True
            data = re.sub(r"[\t\r\n\f ]+", " ", data)
            if not any(char for char, _ in self.lines[-1]):
                data = data.lstrip(" ")
            for char in data:
                if char != " " or not self.lines[-1] or self.lines[-1][-1][0] != " ":
                    self.lines[-1].append((char, current_size))
            return
        for index, part in enumerate(data.split("\n")):
            if index:
                self.lines.append([("", current_size)])
            self.lines[-1].extend((char, current_size) for char in part)


def _has_nonblank_label_text(characters):
    return any(char.strip() and unicodedata.category(char) != "Cf" for char in characters)


def _label_text_status(cell, style):
    value = cell.get("value", "")
    if not _label_visible(style) or not _has_nonblank_label_text(value):
        return False
    if cell.get("placeholders") == "1" or style.get("placeholders") == "1":
        return None
    if style.get("html") != "1":
        return True
    parser = _Text(12, html=True)
    parser.feed(value)
    parser.close()
    if parser.visibility_unknown:
        return None
    return parser.has_painted_text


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


def _straight_fragments(points, style, raw_style):
    """Keep only the portions a rounded connector cannot replace with a corner."""
    segments = list(zip(points, points[1:]))
    if len(segments) < 2 or style.get("rounded") == "0":
        return segments
    inherited = "arcSize" not in style and any(part and "=" not in part for part in raw_style.split(";"))
    try:
        radius = math.inf if inherited else _number(style.get("arcSize", str(DEFAULT_LINE_ARC_SIZE))) / 2
    except ValueError:
        radius = math.inf
    radius = radius if radius >= 0 else math.inf
    fragments = []
    for index, (start, end) in enumerate(segments):
        dx, dy = _delta(start, end)
        trim = min(radius / math.hypot(dx, dy), 0.5)
        first = (start[0] + dx * trim, start[1] + dy * trim) if index else start
        last = (end[0] - dx * trim, end[1] - dy * trim) if index < len(segments) - 1 else end
        if first != last:
            fragments.append((first, last))
    return fragments


def _route_box_check(points, fragments, box, edge, obstacle, problem, problems, unchecked):
    if any(_hits(a, b, box) for a, b in fragments):
        problems.append(problem)
    elif any(_hits(a, b, box) for a, b in zip(points, points[1:])):
        unchecked.append(f"{edge}: rounded bend near {obstacle} needs exported image review")


def _rectangle_perimeter(x, y):
    return 0 <= x <= 1 and 0 <= y <= 1 and (x in (0, 1) or y in (0, 1))


def _arrow_marker(style, end):
    return style.get(f"{end}Arrow", "classic" if end == "end" else "none")


@dataclass(frozen=True)
class DrawioPaint:
    shape: bool | None
    label: bool | None
    start: bool | None = False
    end: bool | None = False

    @property
    def hidden(self):
        return all(part is False for part in (self.shape, self.label, self.start, self.end))


def _paint_opacity(style, key):
    value = style.get(key, "100").strip().removesuffix("%")
    try:
        return _number(value) > 0
    except ValueError:
        return None


def _drawio_paint(cell, style):
    label = _label_text_status(cell, style)
    opacity = _paint_opacity(style, "opacity")
    if opacity is False:
        return DrawioPaint(opacity, label)
    if cell.get("edge") != "1":
        default = "none" if "text" in cell.get("style", "").split(";") else ""
        if (style.get("shape", "rectangle") == "rectangle"
                and all(style.get(key, default) == "none" for key in ("fillColor", "strokeColor"))):
            opacity = False
        return DrawioPaint(opacity, label)
    stroke = _paint_opacity(style, "strokeOpacity") if style.get("strokeColor") != "none" else False
    line = False if stroke is False else opacity if stroke is True else None

    def arrow(end):
        kind = _arrow_marker(style, end)
        if kind in {"", "none"} or style.get("strokeColor") == "none":
            return False
        if line is True:
            return True
        if kind not in FILLED_ARROWHEADS:
            return line if kind in DIRECTIONAL_ARROWHEADS else None
        fill = _paint_opacity(style, "fillOpacity") if style.get(f"{end}Fill", "1") != "0" else False
        if fill is True:
            return opacity
        return line if fill is False else None

    return DrawioPaint(line, label, arrow("start"), arrow("end"))


def _flow_direction(cell, style, parts):
    markers = [side for side, _, arrow, _, _ in EDGE_ENDS
               if _arrow_marker(style, arrow) in DIRECTIONAL_ARROWHEADS and getattr(parts, arrow) is not False]
    if len(markers) != 1:
        return None
    if markers[0] == "source" and parts.start is True:
        return cell.get("target"), cell.get("source")
    if markers[0] == "target" and parts.end is True:
        return cell.get("source"), cell.get("target")
    return None


def _arrow_connections(cell, style, cells, rectangles, parts):
    for side, prefix, arrow, _, _ in EDGE_ENDS:
        if getattr(parts, arrow) is not True:
            continue
        terminal = cell.get(side)
        other = cell.get("target" if side == "source" else "source")
        if not terminal and other in cells and cells[other].get("vertex") == "1":
            yield "has an arrow without an attached target"
        if terminal not in rectangles or style.get(prefix + "Perimeter") != "0" or any(
                style.get(key, "0") != "0" for key in (prefix + "Dx", prefix + "Dy", "perimeterSpacing",
                                                       side + "PerimeterSpacing")):
            continue
        try:
            x, y = _number(style[prefix + "X"]), _number(style[prefix + "Y"])
        except (KeyError, ValueError):
            continue
        if not _rectangle_perimeter(x, y):
            position = "inside" if 0 < x < 1 and 0 < y < 1 else "outside"
            yield f"has a fixed arrow port {position} {terminal}"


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
                yield f"{DrawioWarning.EDGE_CROSSING}: {ident} crosses {other}"
            if overlaps:
                yield f"{DrawioWarning.EDGE_OVERLAP}: {ident} shares a route span with {other}"
            if touches - joined:
                yield f"{DrawioWarning.EDGE_TOUCH}: {ident} touches {other} away from a shared endpoint"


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
    styles = {ident: _style(cell.get("style", "")) for ident, cell in cells.items()}
    diagram_cells = {ident for ident, cell in cells.items() if cell.get("vertex") == "1" or cell.get("edge") == "1"}
    paint = {ident: _drawio_paint(cells[ident], styles[ident]) for ident in diagram_cells}
    # Keep cells available as terminals and parents even when they do not paint.
    hidden = {ident for ident, parts in paint.items() if parts.hidden}
    if not diagram_cells or (flow_layout and diagram_cells <= hidden
                             and all(_paint_opacity(styles[ident], "opacity") is False for ident in diagram_cells)):
        if flow_layout or any(cell.get("vertex") == "1" or cell.get("edge") == "1" for cell in page.cells.values()):
            problems.append("no visible diagram vertices or edges to export")
            return
        unchecked.append("no diagram vertices or edges to inspect")
    for ident, parts in paint.items():
        if None in (parts.shape, parts.start, parts.end):
            unchecked.append(f"{ident}: shape or arrow visibility needs exported image review")
    vertices, labels, routes, fragments = {}, {}, {}, {}
    diamonds = {
        ident for ident, cell in cells.items()
        if flow_layout and cell.get("vertex") == "1"
        and (styles[ident].get("shape") == "rhombus" or
             ("rhombus" in cell.get("style", "").split(";") and "shape" not in styles[ident]))
    }
    children = defaultdict(list)
    for ident, cell in cells.items():
        children[cell.get("parent")].append(ident)
    geometry = {ident: cell.find("mxGeometry") for ident, cell in cells.items()}
    flow_edges = {}
    outgoing_targets = defaultdict(set)
    if flow_layout:
        connectors = []
        for ident, cell in cells.items():
            if cell.get("edge") != "1" or paint[ident].shape is not True or cell.get("data-diagram-role") == "lifeline":
                continue
            if not all(node in cells and cells[node].get("vertex") == "1"
                       for node in (cell.get("source"), cell.get("target"))):
                continue
            connectors.append(ident)
            direction = _flow_direction(cell, styles[ident], paint[ident])
            if direction is None:
                unchecked.append(f"{ident}: branch direction needs exported image review")
            else:
                flow_edges[ident] = direction
                outgoing_targets[direction[0]].add(direction[1])
        curved_edges = [ident for ident in connectors if _curved_route(styles[ident])]
        if curved_edges and len(curved_edges) < len(connectors):
            polyline = next(ident for ident in connectors if not _curved_route(styles[ident]))
            layout_warnings.append(
                f"{DrawioWarning.EDGE_MIXED_ROUTING}: {curved_edges[0]} uses curved routing and "
                f"{polyline} uses straight/polyline routing")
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
        if cell.get("vertex") != "1" or ident in hidden:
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
        if not container and paint[ident].shape is True:
            vertices[ident] = box
        if paint[ident].label is not False:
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
                    layout_warnings.append(f"{DrawioWarning.NODE_SPACING}: {ident} and {other} have a {max(gaps):g}-unit gap")

    for ident, cell in cells.items():
        if cell.get("edge") != "1" or ident in hidden:
            continue
        if cell.get("data-diagram-role") == "lifeline":
            unchecked.append(f"{ident}: sequence lifeline needs notation/image review")
            continue
        style = styles[ident]
        line_visible = paint[ident].shape is True
        edge_geometry = geometry[ident]
        if edge_geometry is None:
            raise ValueError(f"{ident}: missing edge geometry")
        if flow_layout:
            layout_warnings.extend(f"{DrawioWarning.EDGE_ARROW_CONNECTION}: {ident} {connection}"
                                   for connection in _arrow_connections(cell, style, cells, vertices, paint[ident]))
        if ident in flow_edges:
            source, target = flow_edges[ident]
            if len(outgoing_targets[source]) > 1:
                visibility = {paint[ident].label}
                if True not in visibility:
                    visibility.update(
                        paint[child].label for child in children[ident]
                        if cells[child].get("vertex") == "1" and geometry[child] is not None
                        and geometry[child].get("relative") == "1")
                if True not in visibility:
                    if None in visibility:
                        unchecked.append(f"{ident}: branch label visibility needs exported image review")
                    else:
                        layout_warnings.append(f"{DrawioWarning.BRANCH_LABEL}: {ident} ({source} -> {target}) has no visible edge text; "
                                               "review branch meaning")
        if any(cell.get(side) and cell.get(side) not in cells for side in ("source", "target")):
            unchecked.append(f"{ident}: hidden terminal needs exported image review")
            continue
        parent = cells.get(cell.get("parent"))
        if parent is not None and parent.get("vertex") == "1":
            unchecked.append(f"{ident}: nested edge coordinates need image review")
            continue
        if _curved_route(style):
            unchecked.append(f"{ident}: curved route and endpoint arrow need exported image review")
            continue
        if style.get("noEdgeStyle") != "1" and style.get("edgeStyle", "none") not in {"none", ""}:
            unchecked.append(f"{ident}: automatic route needs exported image review")
            continue
        if style.get("rounded") == "1":
            unchecked.append(f"{ident}: rounded route needs exported image review")
        if (any(style.get(key, "0") != "0" for key in (
                "exitDx", "exitDy", "entryDx", "entryDy", "perimeterSpacing", "sourcePerimeterSpacing", "targetPerimeterSpacing")) or
                any(cell.get(side) in cells and uncertain_geometry(cell.get(side)) for side in ("source", "target"))):
            unchecked.append(f"{ident}: offset/transformed terminal needs image review")
            continue
        endpoints = []
        boundary_ports = defaultdict(set)
        for side, prefix, _, key, _ in EDGE_ENDS:
            terminal = cell.get(side)
            point = edge_geometry.find(f"mxPoint[@as='{key}']")
            if terminal in cells and all(prefix + axis in style for axis in ("X", "Y")):
                x, y, width, height = rectangle(terminal)
                px, py = (_number(style[prefix + axis]) for axis in ("X", "Y"))
                fixed_perimeter = ((px, py) in DIAMOND_VERTICES
                                   if terminal in diamonds else
                                   _rectangle_perimeter(px, py))
                if style.get(prefix + "Perimeter") != "0" and not fixed_perimeter:
                    unchecked.append(f"{ident}: projected perimeter port needs image review")
                    break
                if fixed_perimeter:
                    boundary_ports[terminal].add(side)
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
        route = _route_vertices(points)
        if line_visible:
            routes[ident] = route
            straight = fragments[ident] = _straight_fragments(route, style, cell.get("style", ""))
            terminals = (cell.get("source"), cell.get("target"))
            axis = STRAIGHT_ROUTE_AXIS.get(cell.get("data-flow-route")) if flow_layout else None
            if axis is not None:
                centers = [rectangle(terminal) for terminal in terminals if terminal in cells]
                if len(centers) == 2 and not math.isclose(
                        centers[0][axis] + centers[0][axis + 2] / 2,
                        centers[1][axis] + centers[1][axis + 2] / 2, rel_tol=0, abs_tol=1e-6):
                    layout_warnings.append(f"{DrawioWarning.ROUTE_ALIGNMENT}: {ident} has misaligned terminal centers")
                if len(route) != 2 or not math.isclose(
                        points[0][axis], points[-1][axis], rel_tol=0, abs_tol=1e-6):
                    layout_warnings.append(f"{DrawioWarning.EDGE_DETOUR}: {ident} does not follow its declared straight route")
            if page_width > 0 and page_height > 0 and any(
                    not (0 <= x <= page_width and 0 <= y <= page_height) for x, y in points):
                unchecked.append(f"{ident}: route outside page guides; verify exported bounds")
            for other, box in vertices.items():
                if other not in terminals:
                    _route_box_check(route, straight, box, ident, other,
                                     f"edge_node: {ident} intersects {other}", problems, unchecked)
                elif (flow_layout and straight and other in boundary_ports and styles[other].get("rounded", "0") == "0"):
                    if any(side in boundary_ports[other] and getattr(paint[ident], marker) is True
                           and straight[index][index] == route[index] and _hits(*straight[index], box)
                           for side, _, marker, _, index in EDGE_ENDS):
                        layout_warnings.append(f"{DrawioWarning.EDGE_ARROW_CONNECTION}: {ident} reaches {other} from inside its boundary")
                    elif any(_hits(a, b, box) for a, b in straight):
                        layout_warnings.append(f"{DrawioWarning.EDGE_TERMINAL_CROSSING}: {ident} crosses its connected node {other}")
        if paint[ident].label is False:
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
        lengths = [math.dist(a, b) for a, b in zip(route, route[1:])]
        remaining = sum(lengths) * (1 + label_x) / 2
        for a, b, length in zip(route, route[1:], lengths):
            if remaining <= length and length:
                center = tuple(a[i] + (b[i] - a[i]) * remaining / length for i in (0, 1))
                width, height, unsupported = _text_size(cell.get("value"), style, float("inf"))
                if unsupported:
                    unchecked.append(f"{ident}: rich HTML needs exported image review")
                else:
                    labels[ident] = (center[0] - width / 2, center[1] - height / 2, width, height)
                break
            remaining -= length

    if flow_layout:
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
            if ident not in {other, edge.get("source"), edge.get("target")}:
                _route_box_check(points, fragments[other], box, other, ident,
                                 f"label_edge: {ident} intersects {other}", problems, unchecked)


def check_drawio_quality(xml, *, pages=None, flow_layout=False):
    problems, unchecked, layout_warnings = [], [], []
    warning_codes = set()
    try:
        for page in read_drawio_pages(xml) if pages is None else pages:
            if page.unreadable:
                unchecked.append(f"page {page.name}: cannot inspect compressed model: {page.unreadable}")
                continue
            page_problems, page_unchecked, page_warnings = [], [], []
            _page(page, page_problems, page_unchecked, page_warnings, flow_layout=flow_layout)
            problems.extend(f"page {page.name}: {p}" for p in page_problems)
            unchecked.extend(f"page {page.name}: {p}" for p in page_unchecked)
            warning_codes.update(warning.partition(":")[0] for warning in page_warnings)
            layout_warnings.extend(f"page {page.name}: {p}" for p in page_warnings)
    except (ET.ParseError, ValueError, KeyError, TypeError) as error:
        problems.append(f"invalid draw.io geometry: {error}")
    result = {"status": "fail" if problems else "partial" if unchecked or layout_warnings else "pass",
              "problems": problems, "unchecked": unchecked,
              "textMeasurement": "estimated", "visualReview": "required"}
    if flow_layout:
        result["layoutWarnings"] = layout_warnings
        result["layoutWarningCodes"] = sorted(warning_codes)
    return result
