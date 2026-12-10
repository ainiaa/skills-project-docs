"""Structure checks and optional headless reader checks for exported media."""

import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

if __package__:
    from .png_validation import png_file_valid
else:
    from png_validation import png_file_valid


READ_CHECKED_EXPORTS = {"jpg", "pdf", "webp", "webm"}
PDF_REFERENCE = rb"(\d+)\s+(\d+)\s+R"
SVG_NAMESPACE = "{http://www.w3.org/2000/svg}"
SVG_ZERO = re.compile(r"[+-]?(?:0+(?:\.0*)?|\.0+)(?:[%a-zA-Z]+)?(?:\s*!important)?")
CSS_IMPORTANT = re.compile(r"\s*!\s*important\s*$", re.IGNORECASE)


def inline_css(style):
    """Resolve repeated inline declarations by priority and then source order."""
    result, important = {}, set()
    for declaration in style.split(";"):
        name, _, value = declaration.partition(":")
        name, value = name.strip().lower(), value.strip()
        priority = CSS_IMPORTANT.search(value)
        if priority:
            value = value[:priority.start()].strip()
        if name and value and (priority or name not in important):
            result[name] = value
            if priority:
                important.add(name)
    return result


def svg_export_valid(path, *, require_namespace=False):
    """Reject XML that cannot paint SVG content. Complex styles still need visual review."""
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return False
    if root.tag != SVG_NAMESPACE + "svg" and (require_namespace or root.tag != "svg"):
        return False
    indexed = {node.get("id"): node for node in root.iter() if node.get("id")}
    nonpainting = {"clipPath", "defs", "desc", "filter", "linearGradient", "marker", "mask", "metadata",
                   "pattern", "radialGradient", "script", "style", "title"}
    graphics = {"rect", "circle", "ellipse", "line", "polygon", "polyline", "path"}
    dimensions = {"rect": ("width", "height"), "circle": ("r",), "ellipse": ("rx", "ry")}
    href_key = "{http://www.w3.org/1999/xlink}href"
    pending, visited = [(root, False, True)], set()
    while pending:
        node, referenced, inherited_visible = pending.pop()
        tag = node.tag.removeprefix(SVG_NAMESPACE)
        if (node, referenced, inherited_visible) in visited or tag in nonpainting or (tag == "symbol" and not referenced):
            continue
        visited.add((node, referenced, inherited_visible))
        style = inline_css(node.get("style", ""))
        if (style.get("display", node.get("display")) == "none"
                or SVG_ZERO.fullmatch(style.get("opacity", node.get("opacity", "")).strip())):
            continue
        visibility = style.get("visibility", node.get("visibility", "inherit"))
        visible = inherited_visible if visibility == "inherit" else visibility not in {"hidden", "collapse"}
        if visible:
            if tag in graphics:
                sizes = [style.get(key, node.get(key, "")).strip() for key in dimensions.get(tag, ())]
                if all(size and not SVG_ZERO.fullmatch(size) for size in sizes):
                    if tag != "path" or style.get("d", node.get("d", "")).strip() not in {"", "none"}:
                        return True
            if tag == "foreignObject" and len(node):
                return True
            if tag in {"text", "tspan", "textPath"} and (
                    (node.text or "").strip() or any((child.tail or "").strip() for child in node)):
                return True
            if (href := node.get("href", node.get(href_key))) and tag in {"image", "use"}:
                if not href.startswith("#"):
                    return True  # External graphics need a renderer and visual review.
                if tag == "use" and href[1:] in indexed:
                    pending.append((indexed[href[1:]], True, visible))
        pending.extend((child, False, visible) for child in node)
    return False


def drawio_svg_content(path):
    """Recognize painted content in draw.io SVGs without resolving CSS or external resources."""
    root = ET.parse(path).getroot()

    def tag(node):
        return node.tag.removeprefix(SVG_NAMESPACE)

    # The exporter can declare adaptive foreground and background colors on the SVG root.
    theme_rule = (r"@supports\s*\(color:\s*light-dark\(#000,\s*#fff\)\)\s*\{\s*#"
                  + re.escape(root.get("id", "")) + r"\s*\{\s*(?:--ge-adaptive-(?:bg|fg):\s*[^{};]+;\s*)+\}\s*\}")
    for sheet in root.iter(SVG_NAMESPACE + "style"):
        css = (sheet.text or "").strip()
        if css and not re.fullmatch(theme_rule, css):
            return "unchecked"
    children = [node for node in root if tag(node) not in {"defs", "title", "desc", "metadata", "style"}]
    if children:
        first = children[0]
        if (tag(first) == "rect" and first.get("width") == first.get("height") == "100%"
                and first.get("x", "0") == first.get("y", "0") == "0"
                and first.get("stroke", "none") == "none" and not first.get("transform")):
            children = children[1:]

    def zero(value):
        return SVG_ZERO.fullmatch(value.strip()) is not None

    def inspect(node, inherited):
        kind = tag(node)
        if kind in {"defs", "title", "desc", "metadata", "style"}:
            return "empty"
        local = {**node.attrib, **inline_css(node.get("style", ""))}
        if local.get("display") == "none" or zero(local.get("opacity", "1")):
            return "empty"
        if any(local.get(key, "none") != "none" for key in ("clip-path", "mask", "filter")):
            return "unchecked"
        attributes = {**inherited, **{k: local[k] for k in (
            "visibility", "stroke", "fill", "stroke-opacity", "fill-opacity", "stroke-width")
                                      if k in local and local[k] != "inherit"}}
        if kind in {"g", "a"}:
            states = {inspect(child, attributes) for child in node}
            return "present" if "present" in states else "unchecked" if "unchecked" in states else "empty"
        if kind not in {"path", "rect", "line", "circle", "ellipse", "polygon", "polyline", "text"}:
            return "unchecked"
        if attributes.get("visibility") in {"hidden", "collapse"}:
            return "unchecked" if len(node) else "empty"
        if any(local.get(key, "none") != "none" for key in ("marker-start", "marker-mid", "marker-end")):
            return "unchecked"
        if kind == "text" and not "".join(node.itertext()).strip():
            return "empty"
        if kind == "path" and not local.get("d", "").strip():
            return "empty"
        fill = kind != "line" and attributes.get("fill", "black") not in {"none", "transparent"}
        stroke = attributes.get("stroke", "none") not in {"none", "transparent"}
        if (fill and not zero(attributes.get("fill-opacity", "1"))
                or stroke and not zero(attributes.get("stroke-opacity", "1"))
                and not zero(attributes.get("stroke-width", "1"))):
            return "present"
        return "unchecked" if kind == "text" and len(node) else "empty"

    states = {inspect(node, {}) for node in children}
    return "present" if "present" in states else "unchecked" if "unchecked" in states else "empty"


def _pdf_xref(path):
    with path.open("rb") as stream:
        if not stream.read(8).startswith(b"%PDF-"):
            return None
        length = stream.seek(0, 2)
        stream.seek(max(0, length - 4096))
        trailer = re.search(rb"startxref\s+(\d{1,20})\s+%%EOF\s*\Z", stream.read())
        if not trailer or int(trailer[1]) >= length:
            return None
        offset = int(trailer[1])
        stream.seek(offset)
        return offset if re.match(rb"(?:xref\s|\d+\s+\d+\s+obj\b)", stream.read(64)) else None


def _classic_pdf_pages(path, offset):
    """Count the page tree of a conventional single-revision renderer PDF."""
    with path.open("rb") as stream:
        stream.seek(offset)
        table, _, trailer = stream.read(2 * 1024 * 1024).partition(b"trailer")
        if (not table.startswith(b"xref") or b"startxref" not in trailer
                or re.search(rb"/(?:Prev|XRefStm|Encrypt)\b", trailer)):
            return None
        root = re.search(rb"/Root\s+" + PDF_REFERENCE, trailer)
        if not root:
            return None
        objects = {}
        lines = iter(table.splitlines()[1:])
        for line in lines:
            if not line.strip():
                continue
            section = re.fullmatch(rb"(\d+)\s+(\d+)\s*", line)
            if not section:
                return None
            first, count = map(int, section.groups())
            for index in range(first, first + count):
                entry = re.fullmatch(rb"(\d{10})\s+(\d{5})\s+([nf])\s*", next(lines, b""))
                if not entry:
                    return None
                if entry[3] == b"n":
                    objects[index, int(entry[2])] = int(entry[1])

        def dictionary(ref):
            object_offset = objects.get(ref)
            if object_offset is None or object_offset >= offset:
                return b""
            stream.seek(object_offset)
            body, sep, _ = stream.read(65536).partition(b"endobj")
            header = re.match(rb"(\d+)\s+(\d+)\s+obj\b", body)
            if not sep or not header or tuple(map(int, header.groups())) != ref or b"stream" in body[header.end():]:
                return b""
            return body[header.end():]

        catalog = dictionary(tuple(map(int, root.groups())))
        pages_node = re.search(rb"/Pages\s+" + PDF_REFERENCE, catalog)
        if not pages_node or not re.search(rb"/Type\s*/Catalog\b", catalog):
            return None
        pending = [tuple(map(int, pages_node.groups()))]
        visited = set()
        declared = re.search(rb"/Count\s+(\d+)\b", dictionary(pending[0]))
        total = 0
        while pending:
            node = pending.pop()
            if node in visited:
                return None
            visited.add(node)
            value = dictionary(node)
            if re.search(rb"/Type\s*/Page\b", value):
                total += 1
                continue
            children = re.search(rb"/Kids\s*\[\s*((?:" + PDF_REFERENCE + rb"\s*)+)\]", value)
            if not children or not re.search(rb"/Type\s*/Pages\b", value):
                return None
            pending.extend(tuple(map(int, ref)) for ref in re.findall(PDF_REFERENCE, children[1]))
        return total if declared and total > 0 and total == int(declared[1]) else None


def _jpeg_structure(path):
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        if size < 16:
            return False
        stream.seek(-2, 2)
        if stream.read(2) != b"\xff\xd9":
            return False
        stream.seek(0)
        if stream.read(2) != b"\xff\xd8":
            return False
        dimensions = False
        while stream.tell() < size - 2:
            if stream.read(1) != b"\xff":
                return False
            marker = stream.read(1)
            while marker == b"\xff":
                marker = stream.read(1)
            if not marker or marker in (b"\x00", b"\xd8", b"\xd9") or 0xD0 <= marker[0] <= 0xD7:
                return False
            if marker == b"\x01":
                continue
            raw = stream.read(2)
            if len(raw) != 2:
                return False
            length = int.from_bytes(raw, "big")
            end = stream.tell() + length - 2
            if length < 2 or end > size - 2:
                return False
            if marker[0] in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                             0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
                frame = stream.read(6)
                dimensions = (length >= 8 and len(frame) == 6 and int.from_bytes(frame[1:3], "big") > 0
                              and int.from_bytes(frame[3:5], "big") > 0 and frame[5] > 0
                              and length == 8 + 3 * frame[5])
                if not dimensions:
                    return False
            if marker == b"\xda":
                count = stream.read(1)
                return dimensions and bool(count) and count[0] > 0 and length == 6 + 2 * count[0] and end < size - 2
            stream.seek(end)
    return False


def _webp_structure(path):
    with path.open("rb") as stream:
        length = stream.seek(0, 2)
        stream.seek(0)
        head = stream.read(12)
        if (head[:4] != b"RIFF" or head[8:12] != b"WEBP" or
                int.from_bytes(head[4:8], "little") + 8 != length):
            return False, False
        chunks = set()
        while stream.tell() < length:
            head = stream.read(8)
            if len(head) != 8:
                return False, False
            kind, size = head[:4], int.from_bytes(head[4:], "little")
            end = stream.tell() + size + (size & 1)
            required = {b"VP8 ": 10, b"VP8L": 6, b"VP8X": 10, b"ANIM": 6, b"ANMF": 25}
            if end > length or size < required.get(kind, 0):
                return False, False
            if kind == b"VP8 " and stream.read(6)[3:] != b"\x9d\x01\x2a":
                return False, False
            if kind == b"VP8L" and stream.read(1) != b"\x2f":
                return False, False
            chunks.add(kind)
            stream.seek(end)
        if b"ANMF" in chunks:
            return {b"VP8X", b"ANIM"} <= chunks, True
        return len({b"VP8 ", b"VP8L"} & chunks) == 1 and b"ANIM" not in chunks, False


def _gif_structure(path):
    def sub_blocks(stream):
        blocks = 0
        while size := stream.read(1):
            if size == b"\x00":
                return blocks
            if len(stream.read(size[0])) != size[0]:
                break
            blocks += 1
        return None

    with path.open("rb") as stream:
        head = stream.read(13)
        if (len(head) != 13 or head[:6] not in (b"GIF87a", b"GIF89a") or
                not all(int.from_bytes(head[i:i + 2], "little") for i in (6, 8))):
            return False, False
        if head[10] & 128:
            stream.seek(3 << ((head[10] & 7) + 1), 1)
        frames = 0
        while marker := stream.read(1):
            if marker == b";":
                return frames > 0 and not stream.read(1), frames > 1
            if marker == b"!":
                if not stream.read(1) or sub_blocks(stream) is None:
                    break
            elif marker == b",":
                descriptor = stream.read(9)
                if len(descriptor) != 9 or not all(int.from_bytes(descriptor[i:i + 2], "little") for i in (4, 6)):
                    break
                if descriptor[8] & 128:
                    stream.seek(3 << ((descriptor[8] & 7) + 1), 1)
                code_size = stream.read(1)
                if not code_size or not 2 <= code_size[0] <= 8 or not sub_blocks(stream):
                    break
                frames += 1
            else:
                break
        return False, False


def _ebml_integer(stream, *, identifier=False):
    first = stream.read(1)
    if not first or not first[0]:
        raise ValueError("missing EBML integer")
    width = 9 - first[0].bit_length()
    if identifier and width > 4:
        raise ValueError("oversized EBML identifier")
    tail = stream.read(width - 1)
    if len(tail) != width - 1:
        raise ValueError("truncated EBML integer")
    value = int.from_bytes(first + tail, "big")
    if identifier:
        return value
    value -= 1 << (7 * width)
    return None if value == (1 << (7 * width)) - 1 else value


def _webm_structure(path):
    def elements(stream, limit):
        while stream.tell() < limit:
            ident = _ebml_integer(stream, identifier=True)
            size = _ebml_integer(stream)
            end = limit if size is None else stream.tell() + size
            if stream.tell() > limit or end > limit:
                raise ValueError("truncated EBML element")
            yield ident, end, size
            stream.seek(end)

    try:
        with path.open("rb") as stream:
            length = stream.seek(0, 2)
            stream.seek(0)
            ident = _ebml_integer(stream, identifier=True)
            header_size = _ebml_integer(stream)
            if ident != 0x1A45DFA3 or header_size is None or header_size > length - stream.tell():
                return False
            doctype = False
            for ident, _, size in elements(stream, stream.tell() + header_size):
                if ident == 0x4282:
                    doctype = size == 4 and stream.read(4) == b"webm"
            if not doctype:
                return False
            for ident, end, _ in elements(stream, length):
                if ident != 0x18538067:  # Segment
                    continue
                found = set()
                for field, boundary, _ in elements(stream, end):
                    if boundary > stream.tell():
                        found.add(field)
                return {0x1654AE6B, 0x1F43B675} <= found  # Tracks and Cluster
    except ValueError:
        return False
    return False


def _reader_command(path, fmt, temp, animated):
    if fmt == "webm" or animated:
        binary = shutil.which("ffmpeg")
        if binary:
            return [binary, "-v", "error", "-xerror", "-i", str(path), "-map", "0:v:0", "-f", "null", "-"]
        return None
    if fmt == "webp" and (binary := shutil.which("dwebp")):
        return [binary, str(path), "-quiet", "-o", str(Path(temp) / "decoded.png")]
    if binary := shutil.which("sips"):
        return [binary, "-s", "format", "bmp", str(path), "--out", str(Path(temp) / "decoded.bmp")]
    if fmt == "jpg" and (binary := shutil.which("djpeg")):
        return [binary, "-outfile", os.devnull, str(path)]
    if binary := shutil.which("magick") or shutil.which("convert"):
        return [binary, "-regard-warnings", f"{fmt}:{path}", "null:"]
    return None


def _run_reader(command):
    return subprocess.run(command, capture_output=True, text=True, timeout=30,
                          env={**os.environ, "LC_ALL": "C"})


def _pdf_receipt(path):
    xref = _pdf_xref(path)
    if xref is None:
        return {"status": "fail", "problem": "invalid PDF structure"}
    receipt = {"status": "unverified", "pageCountCheck": "unverified", "pageDecodeCheck": "unverified"}
    try:
        if reader := shutil.which("pdfinfo"):
            result = _run_reader([reader, str(path)])
            pages = re.search(r"^Pages:\s+([1-9][0-9]*)\s*$", result.stdout, re.MULTILINE)
            if result.returncode or not pages:
                return {**receipt, "status": "fail", "pageCountCheck": "fail",
                        "problem": "PDF reader returned no readable pages"}
            receipt.update(pages=int(pages[1]), pageCountCheck="pdfinfo")
        elif (pages := _classic_pdf_pages(path, xref)) is not None:
            receipt.update(pages=pages, pageCountCheck="classic_page_tree")
        if not (reader := shutil.which("pdftoppm")):
            return {**receipt, "reason": "no headless PDF page renderer is available"}
        with tempfile.TemporaryDirectory(prefix="diagram-pdf-") as directory:
            result = _run_reader([reader, "-scale-to", "256", "-png", str(path), str(Path(directory) / "page")])
            rendered = len(list(Path(directory).glob("page-*.png")))
            if (result.returncode or re.search(r"(?:Syntax|Command Line|I/O) Error", result.stderr)
                    or not rendered or receipt.get("pages", rendered) != rendered):
                return {**receipt, "status": "fail", "reader": "pdftoppm", "pageDecodeCheck": "fail",
                        "problem": "PDF page renderer could not decode every page"}
        if "pages" not in receipt:
            receipt.update(pages=rendered, pageCountCheck="pdftoppm")
    except (OSError, subprocess.TimeoutExpired) as error:
        return {**receipt, "status": "fail", "problem": f"PDF reader failed: {error}"}
    return {**receipt, "status": "verified", "reader": "pdftoppm", "pageDecodeCheck": "pass"}


def check_export_readability(path, fmt):
    """Distinguish a structural check from an actual reader result."""
    if fmt == "pdf":
        return _pdf_receipt(path.resolve())
    label = "JPEG" if fmt == "jpg" else fmt.upper()
    if fmt in {"webp", "gif"}:
        valid, animated = (_webp_structure if fmt == "webp" else _gif_structure)(path)
    else:
        valid, animated = (_jpeg_structure if fmt == "jpg" else _webm_structure)(path), False
    if not valid:
        return {"status": "fail", "problem": f"invalid {label} structure"}
    with tempfile.TemporaryDirectory(prefix="diagram-reader-") as directory:
        command = _reader_command(path.resolve(), fmt, directory, animated)
        if command is None:
            return {"status": "unverified", "reason": f"no compatible headless {label} reader is available"}
        reader = Path(command[0]).name
        try:
            result = _run_reader(command)
        except (OSError, subprocess.TimeoutExpired) as error:
            return {"status": "fail", "reader": reader, "problem": f"{label} reader failed: {error}"}
        if result.returncode:
            return {"status": "fail", "reader": reader, "problem": f"{label} reader rejected the file"}
    return {"status": "verified", "reader": reader}


def check_export(path, fmt, *, checks=None, expected_pages=None):
    if fmt == "png":
        return None if png_file_valid(path) else "renderer did not produce a valid PNG file"
    if fmt == "svg":
        return None if svg_export_valid(path, require_namespace=True) else "invalid SVG or no drawable content"
    if fmt in READ_CHECKED_EXPORTS:
        receipt = check_export_readability(path, fmt)
        if expected_pages is not None and receipt.get("pages", expected_pages) != expected_pages:
            pages = receipt["pages"]
            receipt.update(status="fail", problem=f"expected {expected_pages} PDF pages, read {pages}")
        if checks is not None:
            checks.update(receipt)
        return receipt.get("problem")
    return f"renderer did not produce a valid {fmt.upper()} file"
