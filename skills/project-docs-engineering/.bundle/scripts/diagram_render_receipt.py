"""Bind a published native diagram to the exports produced in the same render."""

import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath


PLANTUML_INCLUDE = re.compile(r"^!(include(?:_once|_many|url)?|includesub)\s+(.+)$")


def file_sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _reference(path):
    return {"path": path.name, "sha256": file_sha256(path)}


def render_receipt(engine, source, exports, *, dependencies=()):
    """exports contains pairs of published file paths and ordered logical page IDs."""
    receipt = {"schemaVersion": 1, "engine": engine, "source": _reference(source), "exports": [
        {**_reference(path), "format": path.suffix[1:], "pages": pages} for path, pages in exports
    ]}
    if dependencies:
        receipt["schemaVersion"] = 2
        receipt["dependencies"] = [
            {**_reference(path), "path": path.relative_to(source.parent).as_posix()}
            for path in sorted(dependencies)
        ]
    return json.dumps(receipt, ensure_ascii=False, indent=2) + "\n"


def validate_render_binding(receipt, diagram, *, drawio_source=None, plantuml_source=None,
                            dependency_digest=None, load_json=json.loads):
    reference = diagram["renderReceipt"]
    data = load_json(receipt)
    if not isinstance(data, dict) or type(data.get("schemaVersion")) is not int:
        raise ValueError("渲染回执格式无效")
    version = data["schemaVersion"]
    fields = {"schemaVersion", "engine", "source", "exports"}
    if version == 2:
        fields.add("dependencies")
    if version not in {1, 2} or set(data) != fields or not isinstance(data["exports"], list) or not data["exports"]:
        raise ValueError("渲染回执格式无效")
    engine_types = {"drawio": ".drawio", "mermaid": ".mmd", "plantuml": ".puml", "archify": ".json"}
    engine = data["engine"]
    if not isinstance(engine, str) or engine not in engine_types:
        raise ValueError("渲染回执引擎无效")
    folder = Path(os.path.normpath(reference["path"])).parent

    def identity(item, *, nested=False):
        name, digest = item["path"], item["sha256"]
        if (not isinstance(name, str) or not name or any(char in name for char in ("\\", ":", "\x00"))
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise ValueError("渲染回执的文件路径或摘要无效")
        relative = PurePosixPath(name)
        if (relative.is_absolute() or relative.as_posix() != name or not relative.parts
                or ".." in relative.parts or not nested and len(relative.parts) != 1):
            raise ValueError("渲染回执的文件路径或摘要无效")
        return (folder / name).as_posix(), digest

    source = data["source"]
    if (not isinstance(source, dict) or set(source) != {"path", "sha256"}
            or (source_identity := identity(source)) !=
            (Path(os.path.normpath(diagram["source"]["path"])).as_posix(), diagram["source"]["sha256"])
            or not source["path"].endswith(engine_types[engine])):
        raise ValueError("渲染回执与当前图源不匹配")
    if engine == "plantuml" and plantuml_source is not None:
        if hashlib.sha256(plantuml_source).hexdigest() != source["sha256"]:
            raise ValueError("渲染回执与当前 PlantUML 图源不匹配")
        if version == 1 and any(
                match[1] != "includeurl" and not match[2].strip().strip('"\'').startswith(("<", "http://", "https://"))
                for line in plantuml_source.decode("utf-8").splitlines()
                if (match := PLANTUML_INCLUDE.match(line.strip()))):
            raise ValueError("旧渲染回执未绑定 PlantUML include，请重新渲染")
    page_ids = None
    if engine == "drawio":
        if __package__:
            from .drawio_quality import read_drawio_pages
        else:
            from drawio_quality import read_drawio_pages

        if drawio_source is None or hashlib.sha256(drawio_source).hexdigest() != source["sha256"]:
            raise ValueError("渲染回执缺少对应的 draw.io 图源")
        try:
            parsed = read_drawio_pages(drawio_source)
        except ET.ParseError as error:
            raise ValueError("渲染回执的 draw.io 图源无效") from error
        if any(page.unreadable for page in parsed):
            raise ValueError("渲染回执的 draw.io 页面不可读取")
        page_ids = [page.id for page in parsed]
    exports = {}
    for item in data["exports"]:
        if not isinstance(item, dict) or set(item) != {"path", "sha256", "format", "pages"}:
            raise ValueError("渲染回执的导出记录无效")
        path, digest = identity(item)
        pages = item["pages"]
        if (path in exports or path == source_identity[0] or item["format"] != Path(path).suffix[1:]
                or not isinstance(pages, list) or not pages
                or any(not isinstance(page, str) or not page for page in pages) or len(set(pages)) != len(pages)):
            raise ValueError("渲染回执的格式、页或文件重复无效")
        matching = re.search(r"\.page-([1-9][0-9]*)\.[^.]+$", item["path"])
        index = int(matching[1]) if matching else None
        expected_pages = [str(index or 1)]
        if page_ids is not None:
            if index is None:
                expected_pages = page_ids if len(page_ids) == 1 or item["format"] == "pdf" else []
            else:
                expected_pages = page_ids[index - 1:index] if item["format"] != "pdf" else []
        if pages != expected_pages:
            raise ValueError(f"渲染回执的逻辑页不匹配：{path}")
        exports[path] = digest
    for item in diagram["exports"]:
        if exports.get(Path(os.path.normpath(item["path"])).as_posix()) != item["sha256"]:
            raise ValueError(f"渲染回执与当前导出不匹配：{item['path']}")
    dependencies = {}
    if version == 2:
        if (engine != "plantuml" or not isinstance(data["dependencies"], list) or not data["dependencies"]
                or dependency_digest is None):
            raise ValueError("渲染回执的 PlantUML 依赖无效或不可验证")
        reserved = {path.casefold() for path in [*exports, source_identity[0], Path(reference["path"]).as_posix()]}
        for item in data["dependencies"]:
            if not isinstance(item, dict) or set(item) != {"path", "sha256"}:
                raise ValueError("渲染回执的 PlantUML 依赖无效")
            path, digest = identity(item, nested=True)
            if path.casefold() in reserved or dependency_digest(path) != digest:
                raise ValueError(f"渲染回执与当前 PlantUML 依赖不匹配：{path}")
            reserved.add(path.casefold())
            dependencies[path] = digest
    return dependencies
