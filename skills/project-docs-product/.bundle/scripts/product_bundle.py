#!/usr/bin/env python3
"""Validate an optional product artifact index; never grant product approval."""
import argparse
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from diagram_dependency import drawing_module, validate_render_binding
from export_file_checks import check_export_readability
from validate_product_doc import (DIAGRAM_IMAGE_TYPES, diagram_image_valid, document_contract, document_input,
                                  document_requirement_code, markdown_headings, markdown_inline_text, markdown_tokens,
                                  prose, strict_json_loads, validate, validate_role_delivery)

MIB = 1024 * 1024
MAX_INPUT_FILES = 4096
MAX_INPUT_FILE_BYTES = 8 * MIB
MAX_INPUT_TOTAL_MIB = 256


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def input_inventory(root, browser_receipt):
    paths = {}
    remaining = MAX_INPUT_TOTAL_MIB * MIB
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if relative.parts[0] == "evidence" or relative.as_posix() in {"bundle.json", "review.md", browser_receipt}:
            continue
        if path.is_symlink():
            raise ValueError("浏览器输入不能为符号链接")
        if path.is_file():
            size = path.stat().st_size
            if len(paths) >= MAX_INPUT_FILES or size > MAX_INPUT_FILE_BYTES:
                raise ValueError("交付输入超出快照上限")
            if size > remaining:
                raise ValueError(f"交付输入超过快照总量上限 {MAX_INPUT_TOTAL_MIB} MiB")
            remaining -= size
            paths[relative.as_posix()] = path
    return {name: digest(path) for name, path in paths.items()}


def file_in(root, relative):
    if not isinstance(relative, str) or not relative or re.search(r"[\\\\?#:]", relative):
        raise ValueError("交付物路径必须是本地相对文件")
    if Path(relative).is_absolute():
        raise ValueError("交付物路径必须是本地相对文件")
    try:
        path = (root / relative).resolve()
    except RuntimeError as error:
        raise ValueError(f"无法解析交付物路径：{relative}") from error
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"资源超出交付目录：{relative}")
    if not path.is_file():
        raise ValueError(f"资源不存在：{relative}")
    return path


def checked_artifact(root, item):
    if not isinstance(item, dict) or set(item) != {"path", "sha256"}:
        raise ValueError("交付物必须包含 path 和 sha256")
    path = file_in(root, item["path"])
    if digest(path) != item["sha256"]:
        raise ValueError(f"交付物已变化：{item['path']}")
    return path


def handoff_receipt(root, item, bundle, fields, label):
    path = checked_artifact(root, item)
    try:
        receipt = strict_json_loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ValueError(f"{label}必须是结构化 JSON：{error}") from error
    identity = {"schemaVersion", "requirementCode", "productVersion"}
    if (not isinstance(receipt, dict) or set(receipt) != fields | identity
            or type(receipt["schemaVersion"]) is not int or receipt["schemaVersion"] != 1
            or receipt["requirementCode"] != bundle.get("requirementCode")
            or receipt["productVersion"] != bundle.get("version")):
        raise ValueError(f"{label}的格式、需求编码或产品版本与交付不一致")
    return receipt


def load_observations(root, item, evidence, bundle):
    receipt = handoff_receipt(root, item, bundle, {"build", "run", "observations"}, "实测回执")
    if receipt["build"] not in evidence or receipt["build"] == item:
        raise ValueError("实测回执的构建必须引用 handoff.evidence 中的独立文件及其摘要")
    if receipt["run"] not in evidence or receipt["run"] in (item, receipt["build"]):
        raise ValueError("实测回执必须引用 handoff.evidence 中独立的原始执行记录")
    run = handoff_receipt(root, receipt["run"], bundle, {"buildSha256", "cases"}, "原始执行记录")
    if run["buildSha256"] != receipt["build"]["sha256"]:
        raise ValueError("原始执行记录与实测回执使用的构建不一致")
    cases = receipt["observations"]
    if (not isinstance(cases, dict) or not cases
            or any(not re.fullmatch(r"AC-[0-9]+", key) or not isinstance(value, str)
                   or not value.strip() or "\n" in value or "\r" in value for key, value in cases.items())):
        raise ValueError("实测回执须提供按 AC 编码索引的实际结果")
    details = run["cases"]
    if not isinstance(details, dict) or any(not isinstance(case, dict) or not isinstance(case.get("observed"), str)
                                            for case in details.values()):
        raise ValueError("原始执行记录须按 AC 提供执行器写出的 observed 结果")
    actual = {ac: case["observed"] for ac, case in details.items()}
    for ac in sorted(cases.keys() | actual.keys()):
        if actual.get(ac) != cases.get(ac):
            raise ValueError(f"{ac} 的实测回执与原始执行记录冲突，原始值为 {actual.get(ac)!r}，回执为 {cases.get(ac)!r}")
    return cases, details


def load_confirmation(root, item, observation, evidence, bundle):
    receipt = handoff_receipt(root, item, bundle, {"observationsSha256", "decisions"}, "人工确认记录")
    if observation is None or receipt["observationsSha256"] != observation["sha256"]:
        raise ValueError("人工确认记录须绑定本次实测回执的摘要")
    decisions = receipt["decisions"]
    fields = {"requirement", "condition", "expected", "confirmedBy", "decision", "verdict", "record"}
    if not isinstance(decisions, dict) or not decisions:
        raise ValueError("人工确认记录须提供本次 AC、条件、目标、决定及确认人")
    recorded, originals = {}, {}
    for ac, decision in decisions.items():
        if (not isinstance(decision, dict) or set(decision) != fields
                or any(not isinstance(decision[key], str) or not decision[key].strip()
                       for key in fields - {"record", "verdict"})
                or not isinstance(decision["verdict"], str)
                or decision["decision"] not in ("proceed_with_target", "hold", "reject_target")):
            raise ValueError(f"{ac} 的人工确认记录须提供所属 FR、条件、目标、验收判定、决定及确认人")
        person, record = decision["confirmedBy"], decision["record"]
        if re.search(r"待确认|待定|待补|未知|\b(?:TBD|TODO)\b", person, re.I):
            raise ValueError(f"{ac} 的人工确认人仍为占位值")
        if not isinstance(record, dict) or set(record) != {"path", "sha256", "quote"}:
            raise ValueError(f"{ac} 的人工确认记录须引用实际决策原文")
        source = {key: record[key] for key in ("path", "sha256")}
        quote = record["quote"]
        if (source not in evidence or source in (item, observation)
                or not isinstance(quote, str) or not quote.strip()):
            raise ValueError(f"{ac} 的人工确认原文缺失或未列入证据清单")
        key = (source["path"], source["sha256"])
        if key not in originals:
            originals[key] = handoff_receipt(root, source, bundle, {"observationsSha256", "decisions"}, "人工确认原文")
        origin = originals[key]
        entry = origin["decisions"].get(ac) if isinstance(origin["decisions"], dict) else None
        source_fields = {key: decision[key] for key in fields - {"record"}}
        if (origin["observationsSha256"] != observation["sha256"] or not isinstance(entry, dict)
                or set(entry) != source_fields.keys() | {"assertions", "note"}
                or any(entry[key] != value for key, value in source_fields.items())
                or entry["note"] != quote or not isinstance(entry["assertions"], dict)):
            raise ValueError(f"{ac} 的人工确认原文未批准本次需求、验收口径和实测回执")
        recorded[ac] = {**decision, "assertions": entry["assertions"]}
    return recorded


def parse_bundle_manifest(text):
    bundle = strict_json_loads(text)
    if (not isinstance(bundle, dict) or type(bundle.get("schemaVersion")) is not int
            or bundle["schemaVersion"] != 1):
        raise ValueError("不支持的 bundle 版本")
    if not isinstance(bundle.get("artifacts"), dict):
        raise ValueError("bundle 清单须声明 artifacts 对象")
    return bundle


def baseline_groups(artifacts):
    baselines = artifacts.get("baselines", [])
    if not isinstance(baselines, list):
        raise ValueError("baselines 必须是从旧到新的快照列表")
    for baseline in baselines:
        group = baseline if isinstance(baseline, list) else [baseline]
        if len(group) not in {1, 2}:
            raise ValueError("每个历史基线须为单文件或显式主文/追踪文件对")
        yield group


def _trace_sections(content):
    tokens = markdown_tokens(content)
    headings = markdown_headings(tokens)
    lines = content.splitlines()
    # Evidence must come from Markdown prose, even if a fenced example contains the same words.
    visible = {index for token in tokens if token.type == "inline" and token.map
               for index in range(*token.map)}
    rendered = {token.map[0]: markdown_inline_text(token) for token in tokens if token.type == "inline" and token.map}
    sections = {}
    ancestors = []
    for index, (start, level, title) in enumerate(headings):
        while ancestors and ancestors[-1][0] >= level:
            ancestors.pop()
        ancestors.append((level, title))
        end = headings[index + 1][0] if index + 1 < len(headings) else len(lines)
        body = "\n".join(lines[number] if number in visible else "" for number in range(start + 1, end))
        text = "\n".join(rendered.get(number, "") for number in range(start + 1, end))
        sections.setdefault(title, []).append(([name for _, name in ancestors], body, text))
    return sections


def check_diagram_trace(source, diagram, documents, scenarios):
    trace = diagram["trace"]
    if not isinstance(trace, list) or not trace or Path(diagram["source"]["path"]).suffix.lower() != ".drawio":
        raise ValueError("图元追踪须使用 draw.io 图源和非空 trace 清单")
    try:
        drawio = drawing_module("drawio_quality")
        pages = drawio.read_drawio_pages(source)
        items = drawio.drawio_material(pages, flow_only=True)
        visible = drawio.drawio_material(pages, flow_only=True, visible_only=True)
    except (ValueError, ET.ParseError) as error:
        raise ValueError(f"图元追踪无法读取图源：{error}") from error
    if items and not visible:
        raise ValueError("图元追踪需要至少一个默认可见的关键图元")
    sections = {}
    covered, seen, mappings = set(), set(), []
    fields = {"artifactRef", "document", "section", "quote", "requirement"}
    for item in trace:
        if (not isinstance(item, dict) or set(item) not in (fields, fields | {"scenario"})
                or any(not isinstance(value, str) or not value.strip() for value in item.values())):
            raise ValueError("图元追踪须声明图元、正式文档、章节、原文、FR 及可选 AC")
        ref, document, section, quote, owner = (item[key] for key in
                                                ("artifactRef", "document", "section", "quote", "requirement"))
        ac = item.get("scenario")
        key = (ref, owner, ac)
        if ref not in items:
            raise ValueError(f"图元追踪找不到图元：{ref}")
        if key in seen or owner not in diagram["requirements"] or (
                ac is not None and (ac not in diagram["scenarios"] or scenarios.get(ac) != owner)):
            raise ValueError(f"图元追踪的 FR/AC 归属无效或重复：{ref}")
        if document not in documents:
            raise ValueError(f"图元追踪必须引用当前正式 PRD：{document}")
        if document not in sections:
            sections[document] = _trace_sections(documents[document])
        matches = sections[document].get(section, [])
        if len(matches) != 1:
            raise ValueError(f"图元追踪章节缺失或重复：{ref} → {document} / {section}")
        scope, body, text = matches[0]
        owner_pattern = rf"(?<![A-Za-z0-9_-]){re.escape(owner)}(?![A-Za-z0-9_-])"
        scoped = any(re.search(owner_pattern, heading) for heading in scope)
        ruled = re.search(rf"(?m)^规则[ \t]+{re.escape(owner)}[：:]", body)
        if quote.strip() != quote or quote not in body or quote not in text or not (scoped or ruled):
            raise ValueError(f"图元追踪的 PRD 原文或 FR 章节不匹配：{ref} → {document} / {section}")
        section_ac = next((match.group(1) for heading in reversed(scope)
                           if (match := re.match(r"^(AC-[0-9]+)(?: |$)", heading))), None)
        if section_ac is not None and (scenarios.get(section_ac) != owner or ac not in (None, section_ac)):
            raise ValueError(f"图元追踪的 AC 与引用章节不匹配：{ref}")
        seen.add(key)
        covered.add(ref)
        mappings.append({**item, "artifactSha256": hashlib.sha256(items[ref][1].encode()).hexdigest()})
    if missing := sorted(visible.keys() - covered):
        raise ValueError("关键图元缺少 PRD 追踪：" + ", ".join(missing))
    return sorted(mappings, key=lambda item: (item["artifactRef"], item["requirement"], item.get("scenario", "")))


def check_details(bundle_path, *, require_prototype=False, require_handoff=False, require_observations=False,
                  require_diagram_render_receipts=False):
    root = bundle_path.resolve().parent
    bundle = parse_bundle_manifest(bundle_path.read_text(encoding="utf-8"))
    artifacts = bundle["artifacts"]
    document = checked_artifact(root, artifacts["prd"])
    tracking = checked_artifact(root, artifacts["tracking"]) if "tracking" in artifacts else None
    role_artifacts = artifacts.get("rolePrds", [])
    if "rolePrds" in artifacts and (not isinstance(role_artifacts, list) or not role_artifacts or tracking is not None):
        raise ValueError("rolePrds 须是非空清单，角色组用 artifacts.prd 指向追踪基线")
    role_paths = [checked_artifact(root, item) for item in role_artifacts]
    handoff_paths, browser_handoff_inputs, observations, recorded_cases, decisions = None, [], None, None, {}
    if require_handoff or "handoff" in artifacts:
        handoff = artifacts.get("handoff")
        if (not role_paths or not isinstance(handoff, dict) or "acceptance" not in handoff
                or set(handoff) - {"design", "acceptance", "evidence", "observations", "confirmation"}):
            raise ValueError("artifacts.handoff 需要角色 PRD 组及 acceptance，可选 design、evidence、observations、confirmation")
        evidence = handoff.get("evidence", [])
        if not isinstance(evidence, list):
            raise ValueError("artifacts.handoff.evidence 必须是回执文件清单")
        handoff_paths = {kind: checked_artifact(root, handoff[kind])
                         for kind in ("design", "acceptance") if kind in handoff}
        for item in evidence:
            checked_artifact(root, item)
        if "observations" in handoff:
            observations, recorded_cases = load_observations(root, handoff["observations"], evidence, bundle)
        if "confirmation" in handoff:
            decisions = load_confirmation(root, handoff["confirmation"], handoff.get("observations"),
                                          evidence, bundle)
        browser_handoff_inputs = [handoff[kind] for kind in handoff_paths]
    content, parsed, meaning, resources = document_input(document, tracking)
    _, version, requirements, scenarios, _ = document_contract(
        content, parsed=parsed, meaning=meaning, confirmation_resources=resources)
    baseline_paths, baseline_artifacts = [], []
    for group in baseline_groups(artifacts):
        paths = tuple(checked_artifact(root, item) for item in group)
        baseline_paths.append(paths)
        baseline_artifacts.extend(group)
    if bundle.get("version") != version:
        raise ValueError("bundle 与 PRD 版本不一致")
    diagrams = bundle.get("diagrams", [])
    if not isinstance(diagrams, list):
        raise ValueError("diagrams 必须是可选图清单")
    diagram_inputs, diagram_sources, diagram_owners = [], set(), {}
    diagram_traces, trace_documents = [], None
    image_checks, render_checks, diagram_dependencies = {}, {}, {}
    diagram_fields = {"version", "requirements", "scenarios", "source", "exports"}
    for diagram in diagrams:
        if not isinstance(diagram, dict) or set(diagram) - {"trace", "renderReceipt"} != diagram_fields:
            raise ValueError("图清单须声明版本、FR/AC、图源及导出文件")
        owners, acceptance = diagram["requirements"], diagram["scenarios"]
        if diagram["version"] != version:
            raise ValueError("图与 PRD 版本不一致")
        if not isinstance(owners, list) or not owners or any(not isinstance(owner, str) or owner not in requirements for owner in owners) \
                or len(owners) != len(set(owners)) or not isinstance(acceptance, list) \
                or any(not isinstance(ac, str) or ac not in scenarios or scenarios[ac] not in owners for ac in acceptance) \
                or len(acceptance) != len(set(acceptance)):
            raise ValueError("图的 FR/AC 关联错误")
        source = checked_artifact(root, diagram["source"]).resolve()
        if source in diagram_sources:
            raise ValueError("图源重复声明")
        diagram_sources.add(source)
        if "trace" in diagram:
            if trace_documents is None:
                formal = [(document, artifacts["prd"]), *zip(role_paths, role_artifacts)]
                if tracking is not None:
                    formal.append((tracking, artifacts["tracking"]))
                trace_documents = {}
                for path, item in formal:
                    data = path.read_bytes()
                    if hashlib.sha256(data).hexdigest() != item["sha256"]:
                        raise ValueError(f"交付物已变化：{item['path']}")
                    trace_documents[path.relative_to(root).as_posix()] = data.decode("utf-8")
            name = source.relative_to(root).as_posix()
            source_bytes = source.read_bytes()
            if hashlib.sha256(source_bytes).hexdigest() != diagram["source"]["sha256"]:
                raise ValueError(f"交付物已变化：{name}")
            diagram_traces.extend({"source": name, **item}
                                  for item in check_diagram_trace(source_bytes, diagram, trace_documents, scenarios))
        exports = diagram["exports"]
        if not isinstance(exports, list) or not exports:
            raise ValueError("图清单缺少导出文件")
        exported = [checked_artifact(root, item).resolve() for item in exports]
        if source in exported or len(exported) != len(set(exported)):
            raise ValueError("图源和导出文件须分别唯一")
        source_name = source.relative_to(root).as_posix()
        if "renderReceipt" in diagram:
            item = diagram["renderReceipt"]
            receipt_path = checked_artifact(root, item)
            if receipt_path in {source, *exported}:
                raise ValueError("渲染回执须是独立文件")
            receipt = receipt_path.read_bytes()
            if hashlib.sha256(receipt).hexdigest() != item["sha256"]:
                raise ValueError("渲染回执已变化")
            dependencies = validate_render_binding(
                receipt.decode("utf-8"), diagram,
                drawio_source=source.read_bytes() if source.suffix == ".drawio" else None,
                plantuml_source=source.read_bytes() if source.suffix == ".puml" else None,
                dependency_digest=lambda name: digest(file_in(root, name)), load_json=strict_json_loads)
            for name, sha in dependencies.items():
                if diagram_dependencies.setdefault(name, sha) != sha:
                    raise ValueError(f"图的依赖摘要不一致：{name}")
                diagram_inputs.append({"path": name, "sha256": sha})
            diagram_inputs.append({"path": receipt_path.relative_to(root).as_posix(), "sha256": item["sha256"]})
            render_checks[source_name] = "bound"
        elif require_diagram_render_receipts:
            raise ValueError(f"配图缺少渲染回执：{source_name}")
        else:
            render_checks[source_name] = "not_checked"
        for path in exported:
            name = path.relative_to(root).as_posix()
            suffix = path.suffix.lower()
            if suffix == ".pdf":
                read = check_export_readability(path, "pdf")
                if read["status"] == "fail":
                    raise ValueError(f"配图导出 PDF 无效：{name}: {read['problem']}")
                image_checks[name] = read
            checks = image_checks.setdefault(name, {}) if suffix in {".jpg", ".jpeg", ".gif", ".webp"} else None
            if suffix in DIAGRAM_IMAGE_TYPES and not diagram_image_valid(path, checks=checks):
                raise ValueError(f"配图导出文件的图像格式无效：{name}")
            diagram_owners.setdefault(path, set()).update(owners)
        for path, item in zip([source, *exported], [diagram["source"], *exports]):
            diagram_inputs.append({"path": path.relative_to(root).as_posix(), "sha256": item["sha256"]})
    if require_prototype and "prototype" not in artifacts:
        raise ValueError("本次要求交付交互原型，但清单缺少 artifacts.prototype")
    prototype = checked_artifact(root, artifacts["prototype"]) if "prototype" in artifacts else None
    result = {"browserCheck": "not_requested"}
    if image_checks:
        result["diagramReadChecks"] = image_checks
    if render_checks:
        result["diagramRenderChecks"] = render_checks
    if diagram_dependencies:
        result["diagramDependencies"] = diagram_dependencies
    if diagram_traces:
        result["diagramTraceCheck"] = {"status": "anchors_validated", "items": diagram_traces}
    if role_paths:
        role_check = validate_role_delivery(document, role_paths, prototype, baseline_paths, handoff=handoff_paths,
                                            observations=observations, recorded_cases=recorded_cases,
                                            require_observations=require_observations,
                                            decisions=decisions, diagram_owners=diagram_owners)
        if bundle.get("requirementCode") != role_check["requirementCode"]:
            raise ValueError("bundle 与角色 PRD 的需求编码不一致")
        result["rolePrdCheck"] = role_check
        if "handoffCheck" in role_check:
            result["handoffCheck"] = role_check.pop("handoffCheck")
        problems = role_check["problems"]
    else:
        problems = validate(document, prototype, baseline_paths, tracking=tracking)
        if "requirementCode" in bundle:
            code = document_requirement_code(*(prose(path.read_text(encoding="utf-8"))[0]
                                               for path in (document, tracking) if path is not None))
            if code and bundle["requirementCode"] != code:
                raise ValueError("bundle 与 PRD 的需求编码不一致")
    if problems:
        raise ValueError("；".join(problems))
    if prototype is None:
        return result
    tests, screenshots = artifacts["tests"], artifacts["screenshots"]
    if not isinstance(tests, list) or not tests or not isinstance(screenshots, list) or not screenshots:
        raise ValueError("原型交付须有当前旅程测试和截图")
    for item in tests + screenshots:
        checked_artifact(root, item)
    test_paths = {item["path"] for item in tests}
    screenshot_paths = {item["path"] for item in screenshots}
    journeys = bundle["journeys"]
    if not isinstance(journeys, list) or not journeys:
        raise ValueError("原型交付缺少旅程映射")
    covered, ids = set(), set()
    for journey in journeys:
        if not isinstance(journey, dict) or not isinstance(journey.get("id"), str) or not journey["id"] or journey["id"] in ids:
            raise ValueError("旅程标识缺少或重复")
        ids.add(journey["id"])
        owners, acceptance = journey["requirements"], journey["scenarios"]
        if not isinstance(owners, list) or not owners or any(owner not in requirements for owner in owners) \
                or not isinstance(acceptance, list) or not acceptance or any(ac not in scenarios or scenarios[ac] not in owners for ac in acceptance):
            raise ValueError("旅程 FR/AC 关联错误")
        if journey["test"] not in test_paths or not isinstance(journey["screenshots"], list) or not journey["screenshots"] \
                or any(shot not in screenshot_paths for shot in journey["screenshots"]):
            raise ValueError("旅程未关联实际测试或截图")
        covered.update(acceptance)
    expected = {ac for ac, owner in scenarios.items() if requirements[owner]["prototype"] == "是"}
    if not expected <= covered:
        raise ValueError("旅程未覆盖原型范围全部 AC")
    receipt = strict_json_loads(file_in(root, bundle["browser"]).read_text(encoding="utf-8"))
    if receipt.get("schemaVersion") != 1 or receipt.get("tool") != "product-browser-v1" \
            or receipt.get("runnerFingerprint") != digest(Path(__file__).with_name("product_browser.mjs")) \
            or receipt.get("result") != "pass" or type(receipt.get("exitCode")) is not int or receipt["exitCode"] != 0 \
            or type(receipt.get("tests")) is not int or receipt["tests"] < 1 or receipt.get("passed") != receipt["tests"] \
            or receipt.get("failed") != 0 or receipt.get("skipped") != 0 or receipt.get("errors") != []:
        raise ValueError("缺少成功的实际浏览器证据")
    if test_paths != {receipt.get("test")}:
        raise ValueError("浏览器证据未运行清单中的测试入口；多个旅程应汇总到一个测试文件")
    source = receipt.get("source")
    if not isinstance(source, dict) or not source:
        raise ValueError("浏览器证据没有输入快照")
    if input_inventory(root, bundle["browser"]) != source:
        raise ValueError("浏览器输入清单已变化，新增、删除或修改输入后须重新运行")
    for item in [artifacts["prd"], artifacts["prototype"], *role_artifacts, *browser_handoff_inputs,
                 *([artifacts["tracking"]] if tracking is not None else []), *tests, *baseline_artifacts, *diagram_inputs]:
        if source.get(item["path"]) != item["sha256"]:
            raise ValueError("浏览器输入未绑定全部交付物")
    pages = receipt.get("pages")
    if not isinstance(pages, list) or not pages or any(not isinstance(page, dict) or set(page) != {"path", "sha256"}
            or not isinstance(page["path"], str) or source.get(page["path"]) != page["sha256"] for page in pages):
        raise ValueError("浏览器没有记录实际打开的当前页面")
    if artifacts["prototype"] not in pages:
        raise ValueError("声明的原型没有被实际打开")
    shots = receipt.get("screenshots")
    if not isinstance(shots, list):
        raise ValueError("截图证据格式错误")
    by_path, recorded_files = {}, set()
    for shot in shots:
        if not isinstance(shot, dict) or not isinstance(shot.get("path"), str):
            raise ValueError("截图证据格式错误")
        name = shot["path"]
        info = file_in(root, name).stat()
        identity = (info.st_dev, info.st_ino)
        if identity in recorded_files:
            raise ValueError(f"浏览器截图路径重复：{name}")
        recorded_files.add(identity)
        by_path[name] = shot
    matched = {}
    for item in screenshots:
        shot = by_path.get(item["path"])
        if shot is None or shot.get("sha256") != item["sha256"]:
            raise ValueError("截图未由本次浏览器记录")
        if shot.get("page") not in pages:
            raise ValueError("截图没有绑定实际打开的页面")
        viewport = shot.get("viewport", {})
        if not isinstance(viewport, dict) or any(type(viewport.get(key)) is not int or viewport[key] <= 0 for key in ("width", "height")) \
                or not isinstance(shot.get("role"), str) or not shot["role"] or shot.get("scenario") not in covered:
            raise ValueError("截图缺少视口、角色或有效场景")
        matched[item["path"]] = shot
    if not any(shot["page"] == artifacts["prototype"] for shot in matched.values()):
        raise ValueError("缺少声明原型页面的实际截图")
    for journey in journeys:
        for path in journey["screenshots"]:
            if matched[path]["scenario"] not in journey["scenarios"]:
                raise ValueError("截图场景不属于关联旅程")
    result["browserCheck"] = "evidence_checked"
    return result


def check(bundle_path, *, require_prototype=False, require_handoff=False):
    return check_details(bundle_path, require_prototype=require_prototype, require_handoff=require_handoff)["browserCheck"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--require-prototype", action="store_true", help="本次明确要求原型；缺失时失败，不改变纯 PRD 默认行为")
    parser.add_argument("--require-handoff", action="store_true", help="要求角色 PRD 组连同验收记录及已提供的工程方案一起校验")
    parser.add_argument("--require-diagram-render-receipts", action="store_true", help="要求每张图绑定实际渲染回执")
    args = parser.parse_args()
    problems, details = [], {"browserCheck": "unverified"}
    try:
        details = check_details(args.file, require_prototype=args.require_prototype, require_handoff=args.require_handoff,
                                require_diagram_render_receipts=args.require_diagram_render_receipts)
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError) as error:
        problems.append(f"交付证据无效：{error}")
    print(json.dumps({"valid": not problems, "problems": problems, **details,
                      "semanticCheck": "not_proven", "visualCheck": "not_proven", "productApproval": "not_proven"}, ensure_ascii=False))
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
