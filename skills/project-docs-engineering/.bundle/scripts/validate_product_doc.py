"""Check PRD structure, role deliveries and local prototype links."""

import argparse
import hashlib
import json
import math
import os
import re
import shlex
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from export_file_checks import check_export_readability, svg_export_valid
from png_validation import png_file_valid


ID_PATTERN = r"(?:(?:FR|AC|SRC|Q)-[0-9]+|Q[0-9]+)"
IDENTIFIER = re.compile(rf"^{ID_PATTERN}$")
DECLARATION = re.compile(rf"^(#{{3,4}})\s+({ID_PATTERN})\s+(.+)$")
STATUSES = {"草稿", "待确认", "已确认"}
DELIVERY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
ROLE_ID = re.compile(r"[a-z][a-z0-9-]{0,31}")
ROLE_MANIFEST = re.compile(r"(?m)^>\s*交付角色[：:]")
FEATURE_ROLE_MANIFEST = re.compile(r"(?m)^>[ \t]*功能追踪角色[：:]")
ACCEPTANCE_FIELDS = ("验收条件", "预期结果")
ACCEPTANCE_SECTIONS = {"验收", "验收口径", "验收标准", "验收步骤", "验收用例", "验收场景", "测试用例", "测试与验收"}
ENGINEERING_DESIGN_SECTIONS = {"技术方案", "技术设计", "实现方案", "接口设计", "接口定义", "接口规格", "接口明细",
                              "数据库设计", "表结构", "架构设计"}
SECTION_NUMBER = re.compile(r"^[0-9]+(?:\.[0-9]+)*[.、．][ \t]*")
LEGACY_METADATA_FIELD = re.compile(r"^>[ \t]*(产品版本|追踪版本|状态|需求编码|角色)[：:]")
HEADER_FIELD = re.compile(r"^>[ \t]*(?:产品版本|追踪版本|状态|需求编码|角色|文档修订|源代码版本|作者|"
                          r"交付角色|功能追踪角色|功能需求)[：:]")
STANDALONE_LINK = re.compile(r" {0,3}\[[^]\n]+\](?:\([^\n]+\)|\[[^]\n]*\])[ \t]*")
DIAGRAM_IMAGE_TYPES = {".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp"}
PROJECT_CHECK_LOCATION = "project-checks 只能由正式主文或追踪基线声明"
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


def unique_json_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("JSON 含重复字段或验收编号")
    return value


def strict_json_loads(content):
    def reject_nonfinite(value):
        raise ValueError(f"JSON 包含非有限数值：{value}")

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            reject_nonfinite(value)
        return number

    data = json.loads(content, object_pairs_hook=unique_json_object,
                      parse_constant=reject_nonfinite, parse_float=finite_float)
    pending = [data]
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            try:
                value.encode("utf-8")
            except UnicodeEncodeError as error:
                raise ValueError("JSON 包含未配对的 Unicode 代理字符") from error
        elif isinstance(value, dict):
            pending.extend(value)
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return data


def markdown_tokens(content, environment=None):
    try:
        from markdown_it import MarkdownIt
    except ImportError as error:
        requirements = Path(__file__).with_name("requirements-product.txt")
        command = shlex.join([sys.executable, "-m", "pip", "install", "-r", str(requirements)])
        raise ValueError(f"缺少 Markdown 解析依赖；请执行 {command}") from error
    parser = MarkdownIt("commonmark")
    # Parse unsafe destinations too so local_link can reject them; nothing is rendered.
    parser.validateLink = lambda target: True
    return parser.parse(content, environment)


def markdown_inline_text(token):
    return "".join(child.content if child.type in {"text", "code_inline", "image"}
                   else "\n" if child.type in {"softbreak", "hardbreak"} else ""
                   for child in token.children or [])


def markdown_headings(tokens):
    """Return top-level heading positions and visible text from the validation parser."""
    return [(token.map[0], int(token.tag[1:]), markdown_inline_text(tokens[index + 1]))
            for index, token in enumerate(tokens) if token.type == "heading_open" and token.level == 0]


def project_check_blocks(content):
    if "project-checks" not in content:
        return []
    return [token for token in markdown_tokens(content)
            if token.type == "fence" and token.info.strip() == "project-checks"]


def prose(content, *, omit_web_reading=False, images=None, source_spans=None):
    """Read declarations and resources from CommonMark tokens, never rendered HTML."""
    environment = {}
    tokens = markdown_tokens(content, environment)
    lines, resources, quotes = [], [], 0
    source_lines = content.splitlines()

    def emit(line, span):
        lines.append(line)
        if source_spans is not None:
            source_spans.extend([span] * (line.count("\n") + 1))

    web_reading, source_section = set(), False
    html = Prototype()
    for index, token in enumerate(tokens):
        if token.type == "html_block":
            html.feed(token.content)
        elif token.type == "blockquote_open":
            if not quotes and lines and lines[-1].startswith(">"):
                emit("", None)
            quotes += 1
        elif token.type == "blockquote_close":
            quotes -= 1
        elif token.type == "inline":
            text = markdown_inline_text(token)
            previous = tokens[index - 1]
            if previous.type == "heading_open":
                if previous.level and re.match(rf"^{ID_PATTERN}(?:\s|$)", text):
                    raise ValueError("FR、AC、SRC、Q 标题必须位于文档顶层，不能放在引用或列表中")
                heading = ("\\" if previous.level else "") + "#" * int(previous.tag[1:]) + " " + text
                emit("> " * quotes + heading, previous.map)
                if omit_web_reading and not previous.level and previous.tag in {"h1", "h2", "h3"}:
                    declaration = DECLARATION.fullmatch(heading)
                    source_section = bool(declaration and declaration[2].startswith("SRC-"))
            else:
                # Literal Markdown punctuation in a paragraph must not create declarations.
                for offset, line in enumerate(text.splitlines()):
                    quote_depth = quotes
                    if (quotes == 1 and token.map and token.map[0] + offset == token.map[1] - 1
                            and tokens[index + 2].type == "blockquote_close"):
                        original = source_lines[token.map[1] - 1]
                        # Old split PRDs put the return link just after the quoted header.
                        if STANDALONE_LINK.fullmatch(original):
                            quote_depth = 0
                    emit("> " * quote_depth + ("\\" if line.startswith(("#", ">")) else "") + line, token.map)
            for child in token.children or []:
                if child.type in {"link_open", "image"}:
                    target = child.attrGet("src" if child.type == "image" else "href")
                    if images is not None and child.type == "image":
                        images.add(target)
                    if omit_web_reading and not source_section and child.type == "link_open":
                        url = urlsplit(target)
                        if url.netloc and url.scheme in {"http", "https"}:
                            web_reading.add(target)
                            continue
                    resources.append(target)
                elif child.type == "html_inline":
                    html.feed(child.content)
    html.close()
    if html.errors:
        raise ValueError("；".join(html.errors))
    resources.extend(target for target, _ in html.resources)
    for style in html.styles:
        resources.extend(stylesheet_resources(style))
    resources.extend(reference["href"] for reference in environment.get("references", {}).values()
                     if reference["href"] not in web_reading)
    return "\n".join(lines), resources


def field(content, name, quoted=False):
    prefix = r">\s*" if quoted else ""
    matches = re.findall(rf"(?m)^{prefix}{re.escape(name)}[：:]\s*([^\n]+)$", content)
    return matches[0].strip() if len(matches) == 1 else None


def local_link(target, root, base, allow_https=True, source_roots=()):
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc:
        if allow_https and parsed.scheme == "https" and parsed.netloc:
            return None
        return f"不支持的外部资源：{target}"
    path = unquote(parsed.path)
    if not path:
        return None
    relative = Path(path)
    if relative.is_absolute() or "\\" in path:
        return f"资源必须是交付目录内的相对路径：{target}"
    resolved = (base / relative).resolve()
    if not any(resolved.is_relative_to(allowed.resolve()) for allowed in (root, *source_roots)):
        return f"资源超出交付目录：{target}"
    if not resolved.is_file():
        return f"资源不存在：{target}"
    return None


def prototype_link(target, root, base, allow_https=False):
    problem = local_link(target, root, base, allow_https)
    parsed = urlsplit(target)
    if not problem and not parsed.scheme and not parsed.netloc and parsed.path:
        relative = (base / unquote(parsed.path)).resolve().relative_to(root.resolve())
        if relative.parts[0] == "evidence" or relative.as_posix() in {"bundle.json", "review.md"}:
            return f"原型不能引用验收输出作为输入：{target}"
    return problem


def stylesheet_resources(content):
    """Keep portable CSS resource syntax small and explicit."""
    content = re.sub(r"/\*.*?\*/", "", content, flags=re.S)
    if "\\" in content or re.search(r"@import\b", content, flags=re.I):
        raise ValueError("原型 CSS 不支持转义或 @import；请使用直接链接的本地样式与资源")
    return [next(value for value in match.groups() if value is not None).strip()
            for match in re.finditer(r"url\s*\(\s*(?:\"([^\"]*)\"|'([^']*)'|([^)]*))\s*\)", content, flags=re.I)]


def stylesheet_errors(content, root, base):
    try:
        targets = stylesheet_resources(content)
    except ValueError as error:
        return [str(error)]
    errors = []
    for target in targets:
        error = prototype_link(target, root, base)
        if error:
            errors.append(error)
    return errors


class Prototype(HTMLParser):
    def __init__(self):
        super().__init__()
        self.versions = []
        self.requirements = set()
        self.scenarios = {}
        self.resources = []
        self.parents = []
        self.styles = []
        self.stylesheets = set()
        self.errors = []
        self.pages = []
        self.changes = []

    def handle_starttag(self, tag, attrs):
        if len({name for name, _ in attrs}) != len(attrs):
            self.errors.append("HTML 不支持重复属性，请保留唯一值")
        if tag == "base":
            self.errors.append("原型不支持 base 元素，请使用交付目录内的直接相对链接")
        attrs = dict(attrs)
        resources = ("src", "href", "poster") + (("data",) if tag == "object" else ())
        for name in ("data-requirement", "data-scenario", "data-page", "data-change", "data-change-note", "srcset", "imagesrcset", *resources):
            if name in attrs and attrs[name] is None:
                self.errors.append(f"原型属性缺少值：{name}")
                attrs[name] = ""
        if tag == "meta" and attrs.get("name") == "product-version":
            self.versions.append(attrs.get("content", ""))
        inherited = self.parents[-1][1] if self.parents else set()
        requirements = set(attrs.get("data-requirement", "").split()) if "data-requirement" in attrs else inherited
        self.requirements.update(requirements)
        page = attrs.get("data-page", self.parents[-1][2] if self.parents else "")
        if "data-page" in attrs:
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", page):
                self.errors.append("页面标识须为简短字母、数字、连字符或下划线")
            self.pages.append(page)
        if "data-change" in attrs:
            self.changes.append((attrs["data-change"], attrs.get("data-change-note", "").strip(),
                                 page, requirements, set(attrs.get("data-scenario", "").split())))
        for scenario in attrs.get("data-scenario", "").split():
            self.scenarios.setdefault(scenario, []).append(requirements)
        for name in resources:
            if name in attrs:
                self.resources.append((attrs[name], tag == "a" and name == "href"))
        for name in ("srcset", "imagesrcset"):
            if name in attrs:
                for candidate in attrs[name].split(","):
                    parts = candidate.split()
                    if not 1 <= len(parts) <= 2 or len(parts) == 2 and not re.fullmatch(r"(?:[0-9]+w|[0-9]+(?:\.[0-9]+)?x)", parts[1]):
                        self.errors.append(f"原型响应式资源格式错误：{name}")
                    else:
                        self.resources.append((parts[0], False))
        if attrs.get("style"):
            self.styles.append(attrs["style"])
        if tag == "link" and "stylesheet" in (attrs.get("rel") or "").lower().split():
            self.stylesheets.add(attrs.get("href", ""))
        if tag not in VOID_TAGS:
            self.parents.append((tag, requirements, page))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.parents) - 1, -1, -1):
            if self.parents[index][0] == tag:
                del self.parents[index:]
                break

    def handle_data(self, data):
        if self.parents and self.parents[-1][0] == "style":
            self.styles.append(data)


def approval_sections(content, tracking=False, *, legacy_header=False):
    """Keep raw rule bodies and shared context; ignore only visible version metadata."""
    _, resources = prose(content)
    tokens = markdown_tokens(content)
    lines, headings, opaque = content.splitlines(), [], set()
    for token in tokens:
        if token.type in {"fence", "code_block", "html_block"} and token.map:
            opaque.update(range(*token.map))
    for start, level, title in markdown_headings(tokens):
        if level <= 3:
            match = re.match(r"^((?:FR|SRC)-[0-9]+)\s+", title) if level == 3 else None
            headings.append((start, match[1] if match else None))
    metadata_fields = ("产品版本", "状态", "追踪版本") if tracking else ("产品版本", "状态")
    metadata = document_header_lines(content, metadata_fields, legacy_tracking=tracking) if not legacy_header else set()
    boundaries = [(0, None), *headings, (len(lines), None)]
    sections, shared = {}, []
    for (start, identifier), (end, _) in zip(boundaries, boundaries[1:]):
        if identifier:
            sections[identifier] = "\n".join(lines[start:end]).rstrip()
        else:
            context = []
            for number in range(start, end):
                line = lines[number]
                if number in metadata:
                    continue
                if legacy_header and number not in opaque and line.lstrip().startswith(">"):
                    normalized = prose(line)[0]
                    if any(field(normalized, name, quoted=True) for name in metadata_fields):
                        continue
                context.append(line)
            shared.append("\n".join(context).rstrip())
    return sections, "\n".join(shared), resources


def approval_content(content, companion=None, internal_resources=(), *, legacy_header=False):
    """Use independent CommonMark source positions; never flatten approved rule structure."""
    sections, shared, resources = approval_sections(content, legacy_header=legacy_header)
    if companion is not None:
        other_sections, other_shared, other_resources = approval_sections(companion, tracking=True, legacy_header=legacy_header)
        sections.update(other_sections)
        shared += "\n\n## 文档边界\n\n" + other_shared
        resources += other_resources
    references = {}
    for identifier, body in sections.items():
        if identifier.startswith("FR-"):
            declaration = re.split(r"(?m)^####[ \t]+", prose(body)[0], maxsplit=1)[0]
            references[identifier] = (field(declaration, "依据") or "").split()
    owned = {identifier: prose(sections[identifier])[1]
             for identifier in set(references) | {ref for refs in references.values() for ref in refs}
             if identifier in sections}
    definitions = []
    for part in (content, companion):
        if part is not None:
            environment = {}
            markdown_tokens(part, environment)
            definitions.extend(environment.get("references", {}))
    if definitions:
        # Aliases resolve across sections and duplicate definitions are deduplicated globally.
        common = resources
    else:
        common = prose(shared)[1]
        # Unknown ownership stays shared; only direct, section-local links can be isolated.
        unassigned = Counter(resources)
        unassigned.subtract(common)
        for targets in owned.values():
            unassigned.subtract(targets)
        common += list(unassigned.elements())
    values = {}
    for identifier, refs in references.items():
        targets = common + owned[identifier] + [target for ref in refs for target in owned.get(ref, [])]
        values[identifier] = (sections[identifier], tuple((ref, sections.get(ref, "")) for ref in refs),
                              shared, tuple(target for target in targets if target not in internal_resources))
    return values


def document_contract(content, previous=None, *, parsed=None, meaning=None, confirmation_resources=None):
    errors, requirements, scenarios, sources, questions = [], {}, {}, {}, []
    if meaning is None:
        meaning = approval_content(content)
    clean, resources = prose(content) if parsed is None else parsed
    confirmation_resources = resources if confirmation_resources is None else confirmation_resources
    titles = re.findall(r"(?m)^#[ \t]+([^\n]*)$", clean)
    if len(titles) != 1 or not titles[0].strip():
        errors.append("PRD 必须有且仅有一个非空一级标题")
    header = document_metadata(clean)
    version = field(header, "产品版本", quoted=True)
    status = field(header, "状态", quoted=True)
    if not version or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", version):
        errors.append("缺少或非法的产品版本")
    if status not in STATUSES:
        errors.append("文档状态必须是草稿、待确认或已确认")
    if "<!-- TEMPLATE:" in content:
        errors.append("仍有模板提示未移除")
    lines = clean.splitlines()
    seen, current = set(), None
    for index, line in enumerate(lines):
        match = DECLARATION.match(line)
        if not match:
            if re.match(rf"^#{{1,6}}\s+(?:{ID_PATTERN}(?:\s|$)|(?:FR|AC|SRC|Q)-)", line):
                errors.append(f"非法标识或标题层级：{line}")
            if re.match(r"^#{1,3}\s", line):
                current = None
            continue
        level, identifier, _title = match.groups()
        if identifier in seen:
            errors.append(f"重复标识：{identifier}")
        seen.add(identifier)
        end = index + 1
        while end < len(lines) and not re.match(r"^#{1,4}\s", lines[end]):
            end += 1
        body = "\n".join(lines[index + 1:end]).strip()
        kind = identifier.split("-")[0]
        expected = "####" if kind == "AC" else "###"
        if level != expected:
            errors.append(f"标识标题层级错误：{identifier}")
        if not body:
            errors.append(f"标识缺少内容：{identifier}")
        if kind == "FR":
            current = identifier if level == "###" else None
            requirements[identifier] = {"status": field(body, "状态"), "source": field(body, "依据"),
                                        "prototype": field(body, "原型"), "confirmation": field(body, "确认记录")}
        elif kind == "AC":
            scenarios[identifier] = current
            if current is None:
                errors.append(f"验收场景没有所属需求：{identifier}")
        else:
            current = None
            if kind == "SRC":
                sources[identifier] = body
            else:
                questions.append(identifier)
    if not requirements:
        errors.append("至少声明一个 FR 需求及其 AC 验收场景")
    for identifier, requirement in requirements.items():
        if requirement["status"] not in STATUSES:
            errors.append(f"需求缺少有效状态：{identifier}")
        refs = (requirement["source"] or "").split()
        if not refs or any(ref not in sources for ref in refs):
            errors.append(f"需求来源未声明：{identifier}")
        if requirement["prototype"] not in {"是", "否"}:
            errors.append(f"需求原型范围必须为是或否：{identifier}")
        if identifier not in scenarios.values():
            errors.append(f"需求缺少验收场景：{identifier}")
        if requirement["status"] == "已确认":
            record = requirement["confirmation"] or ""
            if not record or any(word in record for word in ("待确认", "建议", "默认", "示例")):
                errors.append(f"已确认需求缺少明确确认记录：{identifier}")
            elif previous and identifier in previous and previous[identifier][0] == record and previous[identifier][1] != meaning.get(identifier):
                errors.append(f"需求内容已变更，必须重新确认：{identifier}")
            elif not version or not re.search(rf"(?<![A-Za-z0-9._-]){re.escape(version)}(?![A-Za-z0-9._-])", record):
                scoped_resources = meaning[identifier][3] if identifier in meaning else confirmation_resources
                if any(urlsplit(resource).scheme or urlsplit(resource).path for resource in scoped_resources):
                    errors.append(f"引用资料未冻结，旧确认须人工复核：{identifier}")
                elif not previous or previous.get(identifier) != (record, meaning.get(identifier)):
                    errors.append(f"确认记录未绑定当前产品版本且无未变更基线证明：{identifier}")
    if status == "已确认" and (questions or any(req["status"] != "已确认" for req in requirements.values())):
        errors.append("已确认文档仍有未决事项或未确认需求")
    return errors, version, requirements, scenarios, resources


def document_input(document, tracking=None, *, read_text=None):
    resolve = (lambda path: Path(os.path.abspath(path))) if read_text is not None else Path.resolve
    if read_text is None:
        def read_text(path):
            return path.read_text(encoding="utf-8")
        online = True
    else:
        online = False
    document = resolve(Path(document))
    content = read_text(document)
    parsed, split_meaning, confirmation_resources = None, None, None
    if tracking is not None:
        tracking = resolve(Path(tracking))
        # Explicit sibling only: source allowlists must never widen the delivery contract.
        if tracking == document or tracking.parent != document.parent or (online and not tracking.is_file()):
            raise ValueError("追踪文件必须是业务主文同目录下实际存在的独立文件")
        main_prose, main_resources = prose(content)
        header = document_metadata(main_prose)
        main_version = field(header, "产品版本", quoted=True)
        main_titles = re.findall(r"(?m)^#[ \t]+([^\n]*)$", main_prose)
        if (not main_version or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", main_version)
                or field(header, "状态", quoted=True) not in STATUSES
                or len(main_titles) != 1 or not main_titles[0].strip()):
            raise ValueError("业务主文须独立声明有效产品版本、状态及唯一一级标题")
        linked = any(not urlsplit(target).scheme and not urlsplit(target).netloc
                     and urlsplit(target).path
                     and resolve(document.parent / unquote(urlsplit(target).path)) == tracking
                     for target in main_resources)
        if not linked:
            raise ValueError("业务主文必须链接显式指定的追踪文件")
        tracking_content = read_text(tracking)
        tracking_prose, tracking_resources = prose(tracking_content)
        document_requirement_code(main_prose, tracking_prose)
        if is_role_prd(main_prose) or is_role_prd(tracking_prose):
            raise ValueError("角色 PRD 组须使用 Product Bundle 或 --tracking 和 --role-prd 校验完整交付物")
        if field(document_metadata(tracking_prose, tracking=True), "追踪版本", quoted=True) != main_version:
            raise ValueError("追踪版本必须与业务主文产品版本一致")
        resources = main_resources + tracking_resources
        # Parse files independently so an open fence/comment cannot swallow the other file.
        parsed = (main_prose + "\n\n## 文档边界\n\n" + tracking_prose, resources)
        # Only the two explicit files are frozen here; other referenced files stay unproven.
        internal = [target for target in resources
                    if not urlsplit(target).scheme and not urlsplit(target).netloc
                    and urlsplit(target).path
                    and resolve(document.parent / unquote(urlsplit(target).path)) in {document, tracking}]
        confirmation_resources = [target for target in resources if target not in internal]
        split_meaning = approval_content(content, tracking_content, internal)
        content += "\n\n" + tracking_content
    return content, parsed, split_meaning, confirmation_resources


def resource_errors(resources, root, source_roots=()):
    errors = []
    for resource in resources:
        error = local_link(resource, root, root, source_roots=source_roots)
        if error:
            errors.append(error)
        elif not urlsplit(resource).scheme and Path(unquote(urlsplit(resource).path)).suffix.lower() == ".css":
            stylesheet = (root / unquote(urlsplit(resource).path)).resolve()
            if stylesheet.is_relative_to(root):
                errors.extend(stylesheet_errors(stylesheet.read_text(encoding="utf-8"), root, stylesheet.parent))
    return errors


def historical_confirmations(baselines, *, role_code=None, source_roots=(), read_text=None):
    previous, baseline_errors = None, []
    for baseline in baselines:
        paths = (baseline,) if isinstance(baseline, (str, Path)) else baseline
        if len(paths) not in {1, 2}:
            raise ValueError("每个历史基线须显式给出一个主文，或主文及同版追踪两个文件")
        try:
            old_content, old_parsed, meanings, old_resources = document_input(*paths, read_text=read_text)
        except ValueError as error:
            baseline_errors.append(f"历史基线无效（{', '.join(str(path) for path in paths)}）：{error}")
            previous = None
            continue
        if role_code is not None:
            for path in paths:
                path = Path(path)
                old_text, _ = prose(path.read_text(encoding="utf-8") if read_text is None else read_text(path))
                old_header = document_header(old_text)
                if re.search(r"(?m)^>[ \t]*需求编码[：:]", old_header) and (
                    role_field(old_header, "需求编码", quoted=True) != role_code
                ):
                    baseline_errors.append(f"历史基线的需求编码重复、无效或与当前需求不一致：{path}")
        old_errors, _, old_requirements, _, old_links = document_contract(
            old_content, previous, parsed=old_parsed, meaning=meanings, confirmation_resources=old_resources)
        if read_text is None:
            old_errors.extend(resource_errors(old_links, Path(paths[0]).resolve().parent, source_roots))
        baseline_errors.extend(f"历史基线无效：{problem}" for problem in old_errors)
        meanings = approval_content(old_content) if meanings is None else meanings
        previous = {key: (value["confirmation"], meanings[key]) for key, value in old_requirements.items()
                    if value["status"] == "已确认" and key in meanings} if not baseline_errors else None
    return previous, baseline_errors


def check_document(document, prototype, baselines, source_roots, tracking=None, *, role_delivery=False):
    source_roots = tuple(Path(path).resolve() for path in source_roots)
    if any(not path.is_dir() for path in source_roots):
        raise ValueError("来源根目录必须是已存在的目录")
    document = Path(document).resolve()
    content, parsed, split_meaning, confirmation_resources = document_input(document, tracking)
    if parsed is None:
        parsed = prose(content)
        document_requirement_code(parsed[0])
    if not role_delivery and is_role_prd(parsed[0]):
        return ["角色 PRD 组须使用 Product Bundle 或 --tracking 和 --role-prd 校验完整交付物"], parsed[0], {}
    previous, baseline_errors = historical_confirmations(
        baselines, role_code=document_requirement_code(parsed[0]) if role_delivery else None, source_roots=source_roots)
    errors, version, requirements, scenarios, resources = document_contract(
        content, previous, parsed=parsed, meaning=split_meaning, confirmation_resources=confirmation_resources)
    errors = baseline_errors + errors
    root = document.parent
    errors.extend(resource_errors(resources, root, source_roots))
    if prototype is not None:
        prototype = Path(prototype).resolve()
        if not prototype.is_relative_to(root):
            errors.append("原型必须位于 PRD 交付目录内")
        else:
            errors.extend(validate_prototype_pages(prototype, root, version, requirements, scenarios))
    return errors, parsed[0], scenarios


def validate(document, prototype=None, baselines=(), source_roots=(), tracking=None):
    problems, _, _ = check_document(document, prototype, baselines, source_roots, tracking)
    return problems


def role_field(content, name, *, quoted=False):
    prefix = r">[ \t]*" if quoted else ""
    values = re.findall(rf"(?m)^{prefix}{re.escape(name)}[：:]([^\n]*)$", content)
    return values[0].strip() if len(values) == 1 else ""


def _quote_range(lines, start):
    end = start
    while end < len(lines) and lines[end].startswith(">"):
        end += 1
    return range(start, end)


def _preamble_start(lines):
    start = next((index for index, line in enumerate(lines) if line), len(lines))
    if start < len(lines) and re.match(r"^#{1,6}[ \t]+", lines[start]):
        start += 1
    while start < len(lines) and not lines[start].strip():
        start += 1
    return start


def _header_range(lines):
    block = _quote_range(lines, _preamble_start(lines))
    return block if all(HEADER_FIELD.match(lines[index]) for index in block) else range(block.start, block.start)


def document_header(content):
    """Read the leading metadata block of an already parsed Markdown document."""
    lines = content.split("\n")
    return "\n".join(lines[index] for index in _header_range(lines))


def _legacy_quote_fields(lines, block):
    matches = [LEGACY_METADATA_FIELD.match(lines[index]) for index in block]
    return {match[1] for match in matches} if all(matches) else set()


def _complete_legacy_header(lines, header, required):
    fields = _legacy_quote_fields(lines, header)
    end = header.stop
    while fields and not required <= fields:
        start = end
        while start < len(lines) and not lines[start].strip():
            start += 1
        block = _quote_range(lines, start)
        additions = _legacy_quote_fields(lines, block)
        if not additions or fields & additions:
            return header
        fields.update(additions)
        end = block.stop
    return range(header.start, end) if required <= fields else header


def _metadata_range(lines, *, tracking=False):
    header = _header_range(lines)
    required = {"追踪版本"} if tracking else {"产品版本", "状态"}
    if any(LEGACY_METADATA_FIELD.match(lines[index]) for index in header):
        return _complete_legacy_header(lines, header, required)
    candidates = []
    for start in range(_preamble_start(lines), len(lines)):
        line = lines[start]
        if re.match(r"^#{1,6}[ \t]+", line):
            break
        if not line.startswith(">") or (start and lines[start - 1].startswith(">")):
            continue
        block = _quote_range(lines, start)
        if required <= _legacy_quote_fields(lines, block):
            candidates.append(block)
    if len(candidates) > 1:
        raise ValueError("旧版文档元数据有冲突，须明确唯一的正式引用块")
    return candidates[0] if candidates else header


def document_metadata(content, *, tracking=False):
    """Read the document header or an unambiguous metadata block in a legacy PRD."""
    lines = content.split("\n")
    return "\n".join(lines[index] for index in _metadata_range(lines, tracking=tracking))


def document_header_lines(markdown, names, *, legacy_tracking=None):
    """Locate only the source lines that supply the requested header fields."""
    spans = []
    content, _ = prose(markdown, source_spans=spans)
    lines = content.split("\n")
    pattern = re.compile(r"^>[ \t]*(?:" + "|".join(map(re.escape, names)) + r")[：:]")
    header = _header_range(lines) if legacy_tracking is None else _metadata_range(lines, tracking=legacy_tracking)
    ranges = {tuple(spans[index]) for index in header if pattern.match(lines[index])}
    original = markdown.splitlines()
    result = set()
    for start, end in ranges:
        for index in range(start, end):
            line = original[index]
            quoted = line if line.lstrip().startswith(">") else "> " + line
            if pattern.match(prose(quoted)[0]):
                result.add(index)
    return result


def is_role_prd(content):
    header = document_header(content)
    if ROLE_MANIFEST.search(header):
        return True
    role = role_field(header, "角色", quoted=True)
    return bool(ROLE_ID.fullmatch(role) and (
        re.search(r"(?m)^>[ \t]*功能需求[：:]", header) or re.search(r"(?m)^###[ \t]+AC-[0-9]+\s", content)))


def document_requirement_code(*documents):
    """Resolve an optional requirement code from separately parsed documents."""
    codes = set()
    for index, content in enumerate(documents):
        metadata = document_metadata(content, tracking=index > 0)
        if not metadata and index == 0:
            metadata = document_metadata(content, tracking=True)
        values = re.findall(r"(?m)^>[ \t]*需求编码[：:]([^\n]*)$", metadata)
        if not values:
            continue
        if len(values) != 1 or not values[0].strip():
            raise ValueError("文档须声明唯一有效的需求编码")
        codes.add(values[0].strip())
    if len(codes) > 1:
        raise ValueError("主文与追踪文件的需求编码须一致")
    return next(iter(codes), "")


def role_declarations(content, level, kind, problems):
    label = "验收" if kind == "AC" else "功能需求"
    sections = {}
    for section in re.split(r"(?m)(?=^#{1,6}[ \t])", content)[1:]:
        heading, _, body = section.partition("\n")
        if not re.match(rf"^#{{1,6}}[ \t]+{kind}-", heading):
            continue
        match = DECLARATION.fullmatch(heading)
        if not match or match[1] != level:
            problems.append(f"{label}标题层级或编号错误：{heading}")
            continue
        identifier = match[2]
        if identifier in sections:
            problems.append(f"重复{label}：{identifier}")
        sections[identifier] = body
    return sections


def assigned_roles(body, allowed, identifier, problems, *, required=False):
    roles = role_field(body, "适用角色").split()
    if ((not roles and (required or re.search(r"(?m)^适用角色[：:]", body)))
            or len(set(roles)) != len(roles) or not set(roles) <= allowed):
        problems.append(f"{identifier} 的适用角色缺失、重复或未声明")
    return roles


def feature_scope(content, declared_roles, problems):
    declaration = role_field(document_header(content), "功能追踪角色", quoted=True)
    roles = [] if declaration == "无" else declaration.split()
    scope = {role: set() for role in roles}
    if not declaration or len(roles) != len(scope) or not scope.keys() <= declared_roles or "qa" in scope:
        problems.append("功能追踪角色清单缺失、重复或未在交付角色中声明；qa 必须按验收追踪")
    if (declared_roles & {"business", "engineering"}) - scope.keys():
        problems.append("业务和产研角色必须按功能追踪")
    all_feature_roles = not (declared_roles - scope.keys())
    rules, diagrams = {}, {}
    for identifier, body in role_declarations(content, "###", "FR", problems).items():
        assigned = assigned_roles(body, scope.keys(), identifier, problems, required=all_feature_roles)
        for role in assigned:
            if role in scope:
                scope[role].add(identifier)
        if assigned:
            rules[identifier] = role_field(body, f"规则 {identifier}")
            if not rules[identifier]:
                problems.append(f"{identifier} 在追踪基线缺少唯一的正文规则")
        if "engineering" in assigned:
            diagram = role_field(body, "配图")
            entries = diagram.split()
            if not entries:
                problems.append(f"{identifier} 缺少配图声明，须填写文件路径或无")
            elif entries != ["无"] and ("无" in entries or len(entries) != len(set(entries))):
                problems.append(f"{identifier} 的配图声明无效或重复")
            diagrams[identifier] = entries if entries != ["无"] else []
    return scope, rules, diagrams


def raw_assertions(declaration, case):
    expected = strict_json_loads(declaration) if declaration else None
    if not isinstance(expected, dict) or not expected:
        raise ValueError("实测断言须声明原始字段路径与预期 JSON 值")
    differences = []
    for path, target in expected.items():
        if (not path.startswith("/") or re.search(r"~(?![01])", path)
                or type(target) not in (str, bool, int, float, type(None))
                or type(target) is float and not math.isfinite(target)):
            raise ValueError(f"实测断言路径或预期 JSON 值无效：{path}")
        segments = [part.replace("~1", "/").replace("~0", "~") for part in path[1:].split("/")]
        if segments[0] in {"observed", "binding"}:
            raise ValueError("实测断言须读取原始结果字段")
        value = case
        for key in segments:
            if isinstance(value, dict) and key in value:
                value = value[key]
            elif isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]*", key) and int(key) < len(value):
                value = value[int(key)]
            else:
                raise ValueError(f"原始执行记录缺少实测断言字段：{path}")
        if type(value) is not type(target) or value != target:
            differences.append({"path": path, "expected": target, "observed": value})
    return expected, differences


def observation_binding_problem(case, condition, expected_digest):
    binding = case.get("binding")
    if ("binding" in case and (not isinstance(binding, dict) or set(binding) != {"condition", "input"}
                              or not isinstance(binding["condition"], str) or not binding["condition"].strip()
                              or not isinstance(binding["input"], dict) or not binding["input"])):
        return "的原始执行记录缺少有效实测条件或输入"
    if binding is not None and binding["condition"] != condition:
        return "的实测验收条件与追踪基线不一致"
    if binding is not None and expected_digest:
        actual = json.dumps(binding["input"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if hashlib.sha256(actual.encode("utf-8")).hexdigest() != expected_digest:
            return "的实测输入指纹与原始执行记录不一致"
    return ""


def role_acceptance(content, scenarios, declared_roles, problems, recorded_cases):
    sections = role_declarations(content, "####", "AC", problems)
    source_ids = {match[2] for line in content.splitlines()
                  if (match := DECLARATION.fullmatch(line)) and match[2].startswith("SRC-")}
    acceptance, claims, differences, unverified = {}, {}, [], []
    for identifier, requirement in scenarios.items():
        body = sections.get(identifier, "")
        roles = assigned_roles(body, declared_roles, identifier, problems, required=bool(declared_roles))
        acceptance[identifier] = {"requirement": requirement, "roles": roles}
        claims[identifier] = {name: role_field(body, name) for name in ACCEPTANCE_FIELDS}
        for name, value in claims[identifier].items():
            if not value:
                problems.append(f"{identifier} 缺少唯一的{name}")
        if re.search(r"(?m)^验收判定[：:]", body):
            verdict = role_field(body, "验收判定")
            if not verdict:
                problems.append(f"{identifier} 的验收判定缺失或重复")
            claims[identifier]["验收判定"] = verdict
        expected = claims[identifier]["预期结果"]
        observed = claims[identifier]["既有实现结果"] = role_field(body, "既有实现结果")
        assertion_declaration = role_field(body, "实测断言")
        if re.search(r"(?m)^实测断言[：:]", body):
            claims[identifier]["实测断言"] = assertion_declaration
        input_digest = role_field(body, "实测输入指纹")
        if re.search(r"(?m)^实测输入指纹[：:]", body):
            claims[identifier]["实测输入指纹"] = input_digest
            if not re.fullmatch(r"[a-f0-9]{64}", input_digest):
                problems.append(f"{identifier} 的实测输入指纹须为唯一的 SHA-256")
        if not observed:
            problems.append(f"{identifier} 缺少唯一的既有实现结果")
        elif observed == "待核实":
            unverified.append(identifier)
        elif observed != "不适用":
            sources = role_field(body, "实现依据").split()
            if not sources or len(sources) != len(set(sources)) or not set(sources) <= source_ids:
                problems.append(f"{identifier} 的实现依据须引用有效 SRC")
            mismatches = []
            if recorded_cases is not None and identifier in recorded_cases:
                case = recorded_cases[identifier]
                binding_problem = observation_binding_problem(case, claims[identifier]["验收条件"], input_digest)
                if binding_problem:
                    problems.append(f"{identifier} {binding_problem}")
                elif "binding" not in case or not input_digest:
                    unverified.append(identifier)
                try:
                    assertions, mismatches = raw_assertions(assertion_declaration, case)
                    claims[identifier]["assertions"] = assertions
                except ValueError as error:
                    problems.append(f"{identifier} 的实测断言无效：{error}")
            if expected and (observed != expected or mismatches):
                owner = role_field(body, "人工确认负责人")
                if not owner:
                    problems.append(f"{identifier} 的实现差异缺少人工确认负责人")
                differences.append({"acceptance": identifier, "requirement": requirement,
                                    "condition": claims[identifier]["验收条件"], "expected": expected,
                                    "observed": observed, "sources": sources, "owner": owner})
                if mismatches:
                    differences[-1]["assertionDifferences"] = mismatches
    return acceptance, claims, differences, unverified


def linked_product_document(path, tracking, identity, source_roots, problems, *, images=None):
    markdown = path.read_text(encoding="utf-8")
    content, links = prose(markdown, images=images)
    if project_check_blocks(markdown):
        problems.append(PROJECT_CHECK_LOCATION)
    titles = re.findall(r"(?m)^#[ \t]+(.+)$", content)
    if len(titles) != 1 or not titles[0].strip():
        problems.append("文档必须有且仅有一个非空一级标题")
    header = document_header(content)
    for name, expected in identity.items():
        if role_field(header, name, quoted=True) != expected:
            problems.append(f"{name}缺失、重复或与追踪文件不一致")
    problems.extend(resource_errors(links, tracking.parent, source_roots))
    if not any(not urlsplit(link).scheme and not urlsplit(link).netloc and urlsplit(link).path
               and (path.parent / unquote(urlsplit(link).path)).resolve() == tracking for link in links):
        problems.append("文档必须链接追踪文件")
    return content, markdown


def check_linked_acceptance(content, required, acceptance, claims, problems, *,
                            require_observed=False, require_verdict=True):
    sections = role_declarations(content, "###", "AC", problems)
    for identifier in sorted(required - sections.keys()):
        problems.append(f"缺少验收：{identifier}")
    for identifier, body in sections.items():
        if identifier not in acceptance:
            problems.append(f"未知验收：{identifier}")
            continue
        if identifier not in required:
            problems.append(f"验收不适用于此文档：{identifier}")
        if role_field(body, "所属需求") != acceptance[identifier]["requirement"]:
            problems.append(f"{identifier} 的所属需求与追踪文件不一致")
        baseline = claims[identifier]
        fields = list(ACCEPTANCE_FIELDS)
        for name, require in (("既有实现结果", require_observed), ("实测断言", require_observed),
                              ("实测输入指纹", require_observed),
                              ("验收判定", require_verdict)):
            if (require and name in baseline) or re.search(rf"(?m)^{name}[：:]", body):
                fields.append(name)
        for name in fields:
            required_value = baseline.get(name, "")
            value = role_field(body, name)
            if not value or value != required_value:
                problems.append(f"{identifier} 的{name}冲突或缺失，追踪文件为 {required_value!r}，本文件为 {value!r}")


def diagram_image_valid(path, *, checks=None):
    suffix = path.suffix.lower()
    if suffix == ".png":
        return png_file_valid(path)
    if suffix == ".svg":
        return svg_export_valid(path)
    if suffix in {".jpg", ".jpeg", ".gif", ".webp"}:
        receipt = check_export_readability(path, "jpg" if suffix == ".jpeg" else suffix[1:])
        if checks is not None:
            checks.update(receipt)
        return receipt["status"] != "fail"
    return False


def check_feature_document(content, required, rules, diagrams, images, root, problems):
    requirements = role_field(document_header(content), "功能需求", quoted=True).split()
    claimed = set(requirements)
    if not required:
        problems.append("此角色未分配任何功能需求")
    if len(requirements) != len(claimed):
        problems.append("功能需求清单重复")
    for identifier in sorted(required - claimed):
        problems.append(f"缺少功能需求：{identifier}")
    authored = set(re.findall(r"(?m)^规则[ \t]+(FR-[0-9]+)[：:]", content))
    for identifier in sorted((claimed | authored) - required):
        problems.append(f"未分配功能需求：{identifier}")
    # Scope role rules to actual Markdown sections so header metadata cannot satisfy them.
    body = re.split(r"(?m)^#{2,6}[ \t]+", content, maxsplit=1)
    body = body[1] if len(body) == 2 else ""
    local_images = {unquote(urlsplit(image).path) for image in images
                    if urlsplit(image).path and not local_link(image, root, root, allow_https=False)}
    for identifier in sorted(required):
        rule = role_field(body, f"规则 {identifier}")
        if not rule:
            problems.append(f"{identifier} 缺少正文规则")
        elif rule != rules.get(identifier):
            problems.append(f"{identifier} 的正文规则冲突，追踪文件为 {rules.get(identifier)!r}，本文件为 {rule!r}")
        for diagram in diagrams.get(identifier, []):
            name = unquote(urlsplit(diagram).path)
            if name not in local_images or local_link(diagram, root, root, allow_https=False):
                problems.append(f"{identifier} 缺少已声明的配图：{diagram}")
            elif not diagram_image_valid(root / name):
                problems.append(f"{identifier} 的配图图像格式无效：{diagram}")
    if re.search(r"(?m)^(?:#{1,6}[ \t]+AC-|(?:验收条件|预期结果|既有实现结果|验收判定|实测断言|实测输入指纹)[：:])", content):
        problems.append("功能追踪稿只声明 FR，验收口径放在测试稿与追踪基线")


def check_feature_sections(markdown, role, problems):
    tokens = markdown_tokens(markdown)
    for index, token in enumerate(tokens):
        if token.type != "heading_open" or token.level != 0 or token.tag == "h1":
            continue
        inline = tokens[index + 1]
        heading = markdown_inline_text(inline)
        title = SECTION_NUMBER.sub("", heading).strip()
        if title in ACCEPTANCE_SECTIONS:
            message = "验收章节须放在测试稿或追踪基线"
        elif role == "engineering" and title in ENGINEERING_DESIGN_SECTIONS:
            message = "产研稿的技术设计须独立交付"
        else:
            continue
        children = [child for child in inline.children or []
                    if child.type not in {"em_open", "em_close", "strong_open", "strong_close"}
                    and (child.type != "text" or child.content.strip())]
        if children and children[0].type == "text" and SECTION_NUMBER.fullmatch(children[0].content):
            children = children[1:]
        following = tokens[index + 3] if index + 3 < len(tokens) else None
        reference_only = (children and children[0].type == "link_open" and children[-1].type == "link_close"
                          and sum(child.type == "link_open" for child in children) == 1
                          and (following is None or (following.type == "heading_open" and following.level == 0
                                                    and int(following.tag[1:]) <= int(token.tag[1:]))))
        if not reference_only:
            problems.append(f"{message}：{heading}")


def check_role_document(path, tracking, identity, declared_roles, features, rules, diagrams,
                        acceptance, claims, source_roots, problems):
    images = set()
    content, markdown = linked_product_document(path, tracking, identity, source_roots, problems, images=images)
    role = role_field(document_header(content), "角色", quoted=True)
    if role not in declared_roles:
        problems.append(f"角色缺失、重复或是未声明角色：{role}")
    if role in features:
        check_feature_document(content, features[role], rules, diagrams if role == "engineering" else {},
                               images, tracking.parent, problems)
        check_feature_sections(markdown, role, problems)
    else:
        required = {identifier for identifier, data in acceptance.items() if role in data["roles"]}
        if not required and role in declared_roles:
            problems.append("此角色未分配任何验收")
        check_linked_acceptance(content, required, acceptance, claims, problems)
    return role


def validate_role_delivery(tracking, documents, prototype=None, baselines=(), source_roots=(), *,
                           handoff=None, observations=None, recorded_cases=None, require_observations=False,
                           decisions=None, diagram_owners=None):
    tracking = Path(tracking).resolve()
    source_roots = tuple(Path(path).resolve() for path in source_roots)
    problems, content, scenarios = check_document(tracking, prototype, baselines, source_roots, role_delivery=True)
    header = document_header(content)
    identity = {name: role_field(header, name, quoted=True) for name in ("需求编码", "产品版本", "状态")}
    code = identity["需求编码"]
    if not DELIVERY_ID.fullmatch(code):
        problems.append("追踪文件缺少唯一有效的需求编码")
    roles = role_field(header, "交付角色", quoted=True).split()
    declared = set(roles)
    if not roles or len(roles) != len(declared) or any(not ROLE_ID.fullmatch(role) for role in roles):
        problems.append("追踪文件缺少唯一有效的交付角色清单")
    feature_contract = bool(FEATURE_ROLE_MANIFEST.search(header))
    features, rules, diagrams = feature_scope(content, declared, problems) if feature_contract else ({}, {}, {})
    if diagram_owners:
        for requirement, figures in diagrams.items():
            for figure in figures:
                export = (tracking.parent / unquote(urlsplit(figure).path)).resolve()
                if export in diagram_owners and requirement not in diagram_owners[export]:
                    problems.append(f"{requirement} 的配图在 Bundle 图清单中缺少对应的 FR 归属：{figure}")
    acceptance, claims, differences, unverified = role_acceptance(content, scenarios, declared - features.keys(),
                                                                 problems, recorded_cases)
    role_documents, seen_paths = {}, {tracking}
    for item in documents:
        path = Path(item).resolve()
        if path.parent != tracking.parent or path.suffix.lower() != ".md" or not path.is_file():
            problems.append(f"角色 PRD 必须是追踪文件同目录的 Markdown 文件：{item}")
            continue
        if path in seen_paths:
            problems.append(f"角色 PRD 文件重复：{item}")
            continue
        seen_paths.add(path)
        document_problems = []
        role = check_role_document(path, tracking, identity, declared, features, rules, diagrams, acceptance, claims,
                                   source_roots, document_problems)
        if role in role_documents:
            document_problems.append(f"角色重复：{role}")
        elif role in declared:
            role_documents[role] = str(path)
        problems.extend(f"{path.name}：{problem}" for problem in document_problems)
    for role in sorted(declared - role_documents.keys()):
        problems.append(f"缺少角色 PRD：{role}")
    pending = {difference["acceptance"]: difference for difference in differences}
    confirmed, pending_decisions = {}, {}
    for ac, decision in (decisions or {}).items():
        difference = pending.get(ac)
        if (not difference or any(decision[key] != difference[key] for key in ("requirement", "condition", "expected"))
                or decision["verdict"] != claims[ac].get("验收判定", "")
                or json.dumps(decision["assertions"], sort_keys=True) != json.dumps(claims[ac].get("assertions"), sort_keys=True)):
            problems.append(f"{ac} 的人工确认记录与本次所属需求、条件、目标、验收判定或实测断言不一致")
            continue
        if decision["decision"] == "proceed_with_target":
            confirmed[ac] = decision
            del pending[ac]
        else:
            pending_decisions[ac] = decision
    report = {"problems": problems, "requirementCode": code, "productVersion": identity["产品版本"],
              "roleDocuments": role_documents, "acceptance": acceptance,
              "implementationDifferences": differences, "implementationUnverified": unverified,
              "requiresHumanConfirmation": bool(pending), "trackingFile": str(tracking),
              "prototypeChecked": prototype is not None, "semanticCheck": "not_proven", "browserCheck": "not_run"}
    if confirmed:
        report["implementationConfirmations"] = confirmed
    if pending_decisions:
        report["implementationPendingDecisions"] = pending_decisions
    if features:
        report["featureRequirements"] = {role: sorted(requirements) for role, requirements in features.items()}
    unbound = []
    if handoff is not None or require_observations:
        concrete = {ac: values["既有实现结果"] for ac, values in claims.items()
                    if values["既有实现结果"] not in {"", "不适用", "待核实"}}
        if observations is not None:
            for ac in sorted(concrete.keys() | observations.keys()):
                if concrete.get(ac) != observations.get(ac):
                    problems.append(f"{ac} 的实测回执与追踪文件冲突，回执为 {observations.get(ac)!r}，追踪为 {concrete.get(ac)!r}")
        elif concrete and (feature_contract or require_observations):
            problems.append("已有实现的具体结果需要 artifacts.handoff.observations 实测回执")
        else:
            unbound = sorted(concrete)
    if handoff is not None:
        if not feature_contract and "design" not in handoff:
            problems.append("旧版角色 PRD 组的 handoff 需要 design 与 acceptance")
        files = {}
        for kind, item in handoff.items():
            path = Path(item).resolve()
            if path.parent != tracking.parent or path.suffix.lower() != ".md" or not path.is_file() or path in seen_paths:
                problems.append(f"{kind} 必须是同目录、独立且不重复的 Markdown 交接文件：{item}")
                continue
            seen_paths.add(path)
            files[kind] = str(path)
            document_problems = []
            text, _ = linked_product_document(path, tracking, identity, source_roots, document_problems)
            check_linked_acceptance(text, acceptance.keys(), acceptance, claims, document_problems,
                                    require_observed=(kind == "acceptance"), require_verdict=(kind == "acceptance"))
            problems.extend(f"{path.name}：{problem}" for problem in document_problems)
        if not problems:
            report["handoffCheck"] = {"status": "review_required" if pending or unverified or unbound else "linked",
                                      "requirementCode": code, "productVersion": identity["产品版本"],
                                      "files": files, "acceptanceCount": len(acceptance)}
            if unbound:
                report["handoffCheck"]["unboundObservations"] = unbound
    return {"valid": not problems, **report}


def validate_prototype_pages(prototype, root, version, requirements, scenarios):
    """Check linked local HTML declarations; reachability and meaning need browser/content review."""
    errors, pending, visited, page_ids, covered_fr, covered_ac = [], [prototype], set(), set(), set(), set()
    while pending:
        path = pending.pop().resolve()
        if path in visited:
            continue
        if len(visited) >= 4096 or path.stat().st_size > 8 * 1024 * 1024:
            errors.append("原型 HTML 超出输入快照上限")
            break
        visited.add(path)
        page = Prototype()
        page.feed(path.read_text(encoding="utf-8"))
        page.close()
        errors.extend(page.errors)
        if page.versions != [version]:
            errors.append(f"原型产品版本缺失、重复或与 PRD 不一致：{path.name}")
        for identifier in page.pages:
            if identifier in page_ids:
                errors.append(f"原型页面标识重复：{identifier}")
            page_ids.add(identifier)
        for identifier in page.requirements:
            if identifier not in requirements:
                errors.append(f"原型引用未知需求：{identifier}")
        for scenario, usages in page.scenarios.items():
            for owners in usages:
                if scenario not in scenarios or scenarios[scenario] not in owners:
                    errors.append(f"原型验收场景与需求不匹配：{scenario}")
        for kind, note, owner_page, owners, acceptance in page.changes:
            if kind not in {"added", "modified", "removed", "unchanged"} or not note or not owner_page \
                    or not owners or not owners <= requirements.keys() or not acceptance \
                    or any(ac not in scenarios or scenarios[ac] not in owners for ac in acceptance):
                errors.append("变更标注须声明类型、说明、所属页面及有效 FR/AC")
        covered_fr.update(page.requirements)
        covered_ac.update(page.scenarios)
        for resource, external_link in page.resources:
            error = prototype_link(resource, root, path.parent, allow_https=external_link)
            if error:
                errors.append(error)
                continue
            parsed = urlsplit(resource)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            linked = (path.parent / unquote(parsed.path)).resolve()
            if linked.suffix.lower() in {".html", ".htm"}:
                pending.append(linked)
            elif not external_link and (resource in page.stylesheets or linked.suffix.lower() == ".css"):
                errors.extend(stylesheet_errors(linked.read_text(encoding="utf-8"), root, linked.parent))
        for style in page.styles:
            errors.extend(stylesheet_errors(style, root, path.parent))
    for identifier, requirement in requirements.items():
        if requirement["prototype"] == "是":
            if identifier not in covered_fr:
                errors.append(f"原型未覆盖需求：{identifier}")
            for scenario, owner in scenarios.items():
                if owner == identifier and scenario not in covered_ac:
                    errors.append(f"原型未覆盖场景：{scenario}")
    return errors


def review_product_content(content):
    """Inventory visible headings; these signals never certify content quality."""
    text, _ = prose(content)
    headings = re.findall(r"(?m)^#{1,4} (.+)$", text)
    dimensions = (
        ("背景与目标", ("背景", "目标", "background", "goal")),
        ("目标用户与场景", ("用户", "角色", "user", "actor")),
        ("范围与优先级", ("范围", "优先级", "scope", "priority")),
        ("功能规则", ("需求", "规则", "requirement", "rule")),
        ("用例与验收", ("用例", "验收", "AC-", "acceptance", "use case")),
        ("交互与原型", ("交互", "原型", "interaction", "prototype")),
        ("非功能与依赖", ("非功能", "依赖", "约束", "constraint", "nonfunctional", "dependency")),
        ("未决与交接", ("未决", "待确认", "交接", "handoff", "open question")),
    )
    observations = []
    for name, words in dimensions:
        signals = [heading for heading in headings if any(word.lower() in heading.lower() for word in words)]
        observations.append({"dimension": name, "status": "mentioned" if signals else "not_observed",
                             "headings": signals})
    questions = {
        "business": ["本次变化能解决谁的什么问题，范围和效果依据是否清楚？",
                     "关键规则、例外和职责变化是否已明确，哪些仍需业务决定？",
                     "原始诉求如何定位到当前正文规则及FR/AC，哪些有明确撤回或排除依据？"],
        "engineering": ["现状依据、变更前后、历史及进行中对象、兼容和依赖是否可追溯？",
                        "规则、图和原型是否一致，哪些业务阻塞项及技术设计问题尚未解决？",
                        "确定失败与结果未知分别如何核实，所查对象标识、核实入口、接手角色及允许重试条件是什么？"],
        "qa": ["每条 FR 是否有可观察 AC，含边界、权限、状态及失败恢复？",
               "历史回归范围、数据条件、跨角色完整旅程和未覆盖证据是否清楚？",
               "用哪组具体输入和操作顺序逐步推导预期结果，反例及异常恢复后哪些对象保持不变？"],
    }
    return {"dimensions": observations, "semanticReview": "required", "humanConfirmation": "not_proven",
            "workflow": "not_connected", "handoffReview": {"status": "not_run", "questions": questions}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--file", type=Path)
    mode.add_argument("--role-prd", type=Path, action="append", help="同一需求的角色 PRD，可重复；须配合 --tracking")
    parser.add_argument("--prototype", type=Path)
    parser.add_argument("--tracking", type=Path, help="显式组合主文所链接的同目录追踪文件；追踪版本须一致")
    parser.add_argument("--baseline", type=Path, action="append", nargs="+", default=[], metavar="FILE",
                        help="历史主文 [同版追踪]，每组1或2个文件，按从旧到新重复传入；不证明用户授权")
    parser.add_argument("--source-root", type=Path, action="append", default=[], help="显式允许PRD引用该目录内的来源文件，可重复；不放宽原型资源边界")
    parser.add_argument("--review", action="store_true", help="附加八维标题观察及分角色交接问题，不判定业务语义或人工确认")
    args = parser.parse_args()
    if args.role_prd:
        if args.tracking is None:
            parser.error("--role-prd 需要 --tracking")
        try:
            report = validate_role_delivery(args.tracking, args.role_prd, args.prototype, args.baseline, args.source_root)
            if args.review:
                report["review"] = ({role: review_product_content(Path(path).read_text(encoding="utf-8"))
                                     for role, path in report["roleDocuments"].items()} if report["valid"] else None)
        except (OSError, UnicodeError, ValueError) as error:
            report = {"valid": False, "problems": [f"无法校验角色 PRD：{error}"],
                      "trackingFile": str(args.tracking), "semanticCheck": "not_proven", "browserCheck": "not_run"}
        print(json.dumps(report, ensure_ascii=False))
        return int(not report["valid"])
    try:
        problems = validate(args.file, args.prototype, args.baseline, args.source_root, args.tracking)
    except (OSError, UnicodeError, ValueError) as error:
        problems = [f"无法校验交付物：{error}"]
    report = {"valid": not problems, "file": str(args.file), "problems": problems,
              "prototypeChecked": args.prototype is not None, "semanticCheck": "not_proven", "browserCheck": "not_run"}
    if args.tracking is not None:
        report["trackingFile"] = str(args.tracking)
    if args.review:
        report["review"] = review_product_content(args.file.read_text(encoding="utf-8")) if not problems else None
    print(json.dumps(report, ensure_ascii=False))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
