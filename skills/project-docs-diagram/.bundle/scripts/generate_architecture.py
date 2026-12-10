#!/usr/bin/env python3
"""Build context, validate source-anchored architecture IR, and render diagrams."""

import argparse
import os
from collections import Counter
from contextlib import ExitStack
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

from architecture_candidates import discover_candidates, validate_candidate_coverage
from architecture_ir import build_context, validate_architecture
from architecture_landscape import check_landscape_geometry
from architecture_renderers import render_archify, render_drawio, render_mermaid, render_plantuml
from codegraph_context import load_codegraph
from diagram_profiles import CAPABILITIES, render_view, validate_companion_views, validate_view
from diagram_render_receipt import render_receipt
from drawio_quality import check_drawio_quality, read_drawio_pages
from engine_paths import find_engine, prepare_runtime
from export_file_checks import check_export_readability, svg_export_valid
from png_validation import png_file_valid
from python_runtime import require_python

EXPORT_FORMATS = {
    "mermaid": ("svg", "png", "pdf"),
    "plantuml": ("svg", "png", "pdf"),
    "drawio": ("svg", "png", "jpg", "pdf"),
    "archify": ("svg", "png", "jpg", "webp", "pdf", "webm"),
}
READ_CHECKED_EXPORTS = {"jpg", "pdf", "webp", "webm"}
NATIVE_FILENAMES = {
    "mermaid": "architecture.mmd",
    "plantuml": "architecture.puml",
    "drawio": "architecture.drawio",
    "archify": "architecture.archify.json",
}
RENDER_FILENAMES = (*NATIVE_FILENAMES.values(), "architecture.archify.html",
                    *(f"architecture.{kind}.render.json" for kind in EXPORT_FORMATS),
                    *(f"architecture.{kind}.{fmt}" for kind, formats in EXPORT_FORMATS.items() for fmt in formats))
ARCHIFY_PROVENANCE = "architecture.archify.delivery.json"
RENDER_MANIFEST = Path(".architecture-render.json")
RENDER_OUTPUTS = ("architecture.ir.json", ARCHIFY_PROVENANCE, *RENDER_FILENAMES, RENDER_MANIFEST.name)
BUNDLE_MANIFEST = Path("manifest.json")


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _portable_path(path):
    return Path(unicodedata.normalize("NFC", path.as_posix().casefold()))


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def _check_diagram(kind, executable, source, svg_target=None, *, drawio_args=(), inspect_svg=None):
    """Validate with the official engine; keep its SVG only when requested."""
    if svg_target:
        svg_target.unlink(missing_ok=True)
    if kind == "plantuml" and svg_target is None:
        try:
            process = subprocess.run([executable, "-checkonly", str(source)],
                                     text=True, capture_output=True, timeout=120)
            if process.returncode:
                return process.stderr.strip() or process.stdout.strip() or f"exit code {process.returncode}"
        except (OSError, subprocess.TimeoutExpired) as error:
            return str(error)
        return None
    with tempfile.TemporaryDirectory(dir=source.parent) as directory:
        temporary = Path(directory) / "diagram.svg"
        if kind == "mermaid":
            commands = [[executable, "-i", str(source), "-o", str(temporary)]]
        elif kind == "plantuml":
            commands = [[executable, "-checkonly", str(source)],
                        [executable, "-tsvg", "-o", directory, str(source)]]
            temporary = Path(directory) / (source.stem + ".svg")
        else:
            commands = [[executable, "--export", *drawio_args, "--format", "svg", "--output", str(temporary), str(source)]]
        try:
            for command in commands:
                process = subprocess.run(command, text=True, capture_output=True, timeout=120)
                if process.returncode:
                    return process.stderr.strip() or process.stdout.strip() or f"exit code {process.returncode}"
            if not svg_export_valid(temporary, require_namespace=True):
                return "renderer did not produce an SVG document with drawable content"
            if inspect_svg is not None:
                inspect_svg(temporary)
            if svg_target:
                temporary.replace(svg_target)
        except (OSError, ET.ParseError, subprocess.TimeoutExpired) as error:
            return str(error)
    return None


def _check_export(path, fmt, *, checks=None, expected_pages=None):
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


def _render_export(kind, executable, source, target, fmt, *, drawio_args=(), checks=None, expected_pages=None):
    """Render one official output into a temporary directory before publishing it."""
    target.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(dir=source.parent) as directory:
        temporary = Path(directory) / f"diagram.{fmt}"
        if kind == "mermaid":
            command = [executable, "-i", str(source), "-o", str(temporary)]
        elif kind == "plantuml":
            command = [executable, "--format", fmt, "--output-dir", directory, str(source)]
            temporary = Path(directory) / f"{source.stem}.{fmt}"
        else:
            command = [executable, "--export", *drawio_args, "--format", fmt, "--output", str(temporary), str(source)]
        try:
            process = subprocess.run(command, text=True, capture_output=True, timeout=120)
            if process.returncode:
                return process.stderr.strip() or process.stdout.strip() or f"exit code {process.returncode}"
            error = _check_export(temporary, fmt, checks=checks, expected_pages=expected_pages)
            if error:
                return error
            temporary.replace(target)
        except (OSError, subprocess.TimeoutExpired) as error:
            return str(error)
    return None


def _previous_bundle_files(output, inputs):
    manifest = output / BUNDLE_MANIFEST
    if not manifest.is_file() or manifest.is_symlink():
        return {}
    try:
        previous = json.loads(manifest.read_text(encoding="utf-8"))
        if previous["coverageCheck"] != "pass" or "overview" not in previous["views"]:
            return {}
        files = {BUNDLE_MANIFEST}
        for name, view in previous["views"].items():
            if name != "overview" and not name.startswith("details/"):
                return {}
            for filename in view["artifacts"]:
                path = Path(filename)
                if path.parent != Path(name) or ".." in path.parts or path.is_absolute():
                    return {}
                files.add(path)
        if "inputs" in previous:
            files.update(Path(name) for name in previous["inputs"])
        else:
            # Earlier manifests tracked rendered views but omitted their copied IR inputs.
            overview = json.loads((output / "overview/architecture.ir.json").read_text(encoding="utf-8"))
            files.add(Path(overview["coverage"]["inventoryFile"]))
            for path, view in inputs.items():
                if view and (output / path).is_file():
                    saved = json.loads((output / view / "architecture.ir.json").read_text(encoding="utf-8"))
                    if json.loads((output / path).read_text(encoding="utf-8")) == saved:
                        files.add(path)
        if any(path.is_absolute() or not path.parts or ".." in path.parts for path in files):
            return {}
        if "files" not in previous:
            return dict.fromkeys(files)
        digests = {Path(name): digest for name, digest in previous["files"].items()}
        if (digests.keys() != files - {BUNDLE_MANIFEST}
                or any(not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value)
                       for value in digests.values())):
            return {}
        return {**digests, BUNDLE_MANIFEST: None}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _record_render(stage, paths):
    files = {path.as_posix(): _digest(stage / path) for path in sorted(paths)}
    _write(stage / RENDER_MANIFEST, json.dumps({"schemaVersion": 1, "files": files}) + "\n")


def _previous_render_files(output):
    index = output / RENDER_MANIFEST
    if index.is_symlink() or (index.exists() and not index.is_file()):
        raise OSError(f"invalid architecture render inventory: {index}")
    if not index.exists():
        return {}
    try:
        data = json.loads(index.read_text(encoding="utf-8"))
        files = data["files"]
        if (type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1 or not isinstance(files, dict)
                or any(name not in RENDER_OUTPUTS or name == RENDER_MANIFEST.name or not isinstance(digest, str)
                       or not re.fullmatch(r"[a-f0-9]{64}", digest) for name, digest in files.items())):
            raise ValueError("invalid path or digest")
        return {Path(name): digest for name, digest in files.items()}
    except (KeyError, ValueError, TypeError) as error:
        raise OSError(f"invalid architecture render inventory: {index}") from error


def _publish_bundle(stage, output, inputs, verify_source=None, cleanup_warnings=None, *, single_view=False):
    from lifecycle_record import _cleanup_or_warn, _record_lock
    from render_native_diagram import _directory_state, _exchange_directories

    with _record_lock(output.with_name(output.name + ".architecture-publish"), cleanup_warnings):
        if output.is_symlink() or (output.exists() and not output.is_dir()):
            raise OSError("architecture output must be an ordinary directory")
        if not output.exists():
            if verify_source is not None:
                verify_source(stage)
            stage.replace(output)
            return
        previous = _directory_state(output)
        owned = _previous_render_files(output) if single_view else _previous_bundle_files(output, inputs)
        desired = {path.relative_to(stage) for path in stage.rglob("*") if path.is_file()}
        if single_view:
            desired.remove(RENDER_MANIFEST)
        new_owned = desired.copy()
        scratch = Path(tempfile.mkdtemp(prefix="architecture-recovery-", dir=output.parent))
        staged = scratch / "previous"
        cleanup = True
        try:
            shutil.copytree(output, staged, symlinks=True)
            for path in sorted(owned.keys() | desired):
                target = staged / path
                if any(parent.is_symlink() for parent in target.parents if parent.is_relative_to(staged)):
                    raise OSError(f"architecture output has a symlink at {path}")
                if target.is_symlink() or (target.exists() and not target.is_file()):
                    raise OSError(f"architecture output already contains an unowned entry at {path}")
                if target.exists() and path not in owned:
                    if single_view and _digest(target) == _digest(stage / path):
                        new_owned.remove(path)
                        continue
                    raise OSError(f"architecture output already contains an unowned entry at {path}")
                if target.exists() and path != BUNDLE_MANIFEST:
                    before = _digest(target)
                    if owned[path] is None and (path not in desired or before != _digest(stage / path)):
                        raise OSError(f"cannot replace legacy artifact without a digest at {path}; use a new output directory")
                    if owned[path] is not None and before != owned[path]:
                        raise OSError(f"architecture artifact was modified since delivery: {path}")
                target.unlink(missing_ok=True)
                if path in desired:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    (stage / path).replace(target)
            if single_view:
                _record_render(staged, new_owned)
            if verify_source is not None:
                verify_source(staged)
            if _directory_state(output) != previous:
                raise OSError("architecture output changed during publication; retry after edits finish")
            _exchange_directories(staged, output)
            cleanup = False
            try:
                if _directory_state(staged) != previous:
                    raise OSError("old output changed during the exchange")
            except OSError as error:
                raise OSError(f"{error}; recover edits from {staged}") from error
            cleanup = True
        finally:
            if cleanup:
                _cleanup_or_warn(lambda: shutil.rmtree(scratch), cleanup_warnings)


def _deliver_bundle(args, root, ir, detail_paths):
    """Render the overview and all declared details before publishing a bundle."""
    from lifecycle_record import _cleanup_or_warn

    output = args.output.resolve()
    source_ir = args.ir.resolve()
    base = source_ir.parent
    detail_paths = set(detail_paths)
    for item in ir["coverage"].get("omitted", []):
        detail_paths.add((base / item["detailView"]).resolve())
    views = [("overview", source_ir, ir)]
    for path in sorted(detail_paths):
        relative = path.relative_to(base)
        name = "details/" + relative.with_suffix("").as_posix()
        views.append((name, path,
                      json.loads(path.read_text(encoding="utf-8"))))
    inventory = (base / ir["coverage"]["inventoryFile"]).resolve()
    inputs = {path.relative_to(base): name for name, path, _ in views}
    inputs[inventory.relative_to(base)] = None
    if (args.output.is_symlink() or root.is_relative_to(output)
            or any((base / path).is_relative_to(output) for path in inputs)):
        print(json.dumps({"valid": False, "problems": ["architecture output overlaps source or input files"]}))
        return 1
    generated = [BUNDLE_MANIFEST, *(Path(name) / filename for name, _, _ in views
                                    for filename in RENDER_OUTPUTS)]
    generated.extend(path.with_name(path.name + ".tmp") for path in tuple(generated))
    portable_outputs = Counter(_portable_path(path) for path in generated)
    output_conflicts = sorted(path.as_posix() for path, count in portable_outputs.items()
                              if count > 1 or any(parent in portable_outputs for parent in path.parents))
    if output_conflicts:
        print(json.dumps({"valid": False, "problems": [f"architecture view output conflict: {name}" for name in output_conflicts]},
                         ensure_ascii=False))
        return 1
    portable_inputs = {path: _portable_path(path) for path in inputs}
    counts = Counter(portable_inputs.values())
    conflicts = sorted(path.as_posix() for path, portable in portable_inputs.items() if
                       counts[portable] > 1 or any(portable.is_relative_to(target) or target.is_relative_to(portable)
                                                  for target in portable_outputs))
    if conflicts:
        print(json.dumps({"valid": False, "problems": [f"architecture input conflicts with generated output: {name}"
                                                       for name in conflicts]}, ensure_ascii=False))
        return 1

    def verify_source(bundle):
        problems = []
        for name, path, expected in views:
            frozen_path = bundle / path.relative_to(base)
            try:
                view = json.loads(frozen_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise OSError(f"cannot recheck frozen architecture view {name}: {error}") from error
            if view != expected:
                raise OSError(f"frozen architecture view changed before publication: {name}")
            problems.extend(validate_view(view, root))
            if name == "overview":
                state, inventory_problems, _ = validate_candidate_coverage(view, root, frozen_path)
                if state != "pass":
                    problems.extend(inventory_problems or ["coverage no longer passes"])
        if problems:
            raise OSError("architecture source changed before publication: " + "; ".join(problems))

    output.parent.mkdir(parents=True, exist_ok=True)
    cleanup_warnings = []
    with ExitStack() as cleanup:
        directory = tempfile.TemporaryDirectory(prefix="architecture-delivery-", dir=output.parent)
        cleanup.callback(_cleanup_or_warn, directory.cleanup, cleanup_warnings)
        stage = Path(directory.name) / "bundle"
        stage.mkdir()
        try:
            for path in inputs:
                target = stage / path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(base / path, target)
            for _, view_path, view in views:
                if json.loads((stage / view_path.relative_to(base)).read_text(encoding="utf-8")) != view:
                    raise ValueError(f"architecture input changed before it was frozen: {view_path.name}")
        except (OSError, ValueError) as error:
            print(json.dumps({"valid": False, "problems": [f"cannot freeze architecture inputs: {error}"]},
                             ensure_ascii=False))
            return 1
        reports = {}
        for name, view_path, view in views:
            frozen_view = stage / view_path.relative_to(base)
            command = [sys.executable, str(Path(__file__).resolve()), "render",
                       "--source", str(root), "--ir", str(frozen_view),
                       "--output", str(stage / name)]
            if args.render_receipt:
                command.append("--render-receipt")
            for kind in args.format:
                command.extend(("--format", kind))
            requested_exports = list(args.export_for or [f"{kind}:png" for kind in args.format])
            requested_exports.extend(f"{kind}:svg" for kind in args.svg_for or [])
            for spec in dict.fromkeys(requested_exports):
                command.extend(("--export-for", spec))
            for kind in ("drawio", "plantuml", "mermaid", "archify"):
                requested = getattr(args, f"{kind}_cli")
                if requested:
                    command.extend((f"--{kind}-cli", str(requested)))
            child_env = os.environ.copy()
            child_env['PROJECT_DOCS_DIAGNOSTICS_NESTED'] = '1'
            process = subprocess.run(command, capture_output=True, text=True, env=child_env)
            try:
                report = json.loads(process.stdout)
            except ValueError:
                report = {"valid": False, "problems": [process.stderr or process.stdout]}
            if process.returncode or not report.get("valid"):
                print(json.dumps({"valid": False, "view": name, "problems": report.get("problems", [process.stderr])},
                                 ensure_ascii=False))
                return 1
            if _relocate_archify_receipt(stage / name, output / name, report.get("archifyReceipt")):
                _record_render(stage / name, {Path(item).relative_to(stage / name) for item in report["artifacts"]
                                               if Path(item).name != RENDER_MANIFEST.name})
            if view["profile"] == "architecture-landscape" and "drawio" in args.format:
                geometry_problems = check_landscape_geometry(
                    (stage / name / "architecture.drawio").read_text(encoding="utf-8"))
                if geometry_problems:
                    print(json.dumps({"valid": False, "view": name,
                                      "problems": geometry_problems}, ensure_ascii=False))
                    return 1
            reports[name] = {"rendererChecks": report["rendererChecks"],
                             "artifacts": [str(Path(item).relative_to(stage))
                                           for item in report["artifacts"]]}
            if "drawioQuality" in report:
                reports[name]["drawioQuality"] = report["drawioQuality"]
            if "exportReadChecks" in report:
                reports[name]["exportReadChecks"] = report["exportReadChecks"]
            if "renderReceipts" in report:
                reports[name]["renderReceipts"] = {kind: str(Path(path).relative_to(stage))
                                                    for kind, path in report["renderReceipts"].items()}
        coverage_summary = _coverage_summary(ir)
        file_digests = {path.relative_to(stage).as_posix(): _digest(path)
                        for path in sorted(stage.rglob("*")) if path.is_file()}
        _write(stage / BUNDLE_MANIFEST, json.dumps({"coverageCheck": "pass", "geometryCheck": "pass",
                                                   "coverageSummary": coverage_summary,
                                                   "inputs": sorted(path.as_posix() for path in inputs),
                                                   "files": file_digests,
                                                   "views": reports}, ensure_ascii=False, indent=2) + "\n")
        try:
            _publish_bundle(stage, output, inputs, verify_source, cleanup_warnings)
        except OSError as error:
            print(json.dumps({"valid": False, "problems": [str(error)]}, ensure_ascii=False))
            return 1
    receipt = {"valid": True, "coverageCheck": "pass", "geometryCheck": "pass",
               "coverageSummary": coverage_summary, "views": reports, "output": str(output)}
    if cleanup_warnings:
        receipt["cleanupWarnings"] = cleanup_warnings
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


def _coverage_summary(ir):
    coverage = ir.get("coverage", {})
    decisions = coverage.get("decisions", []) if isinstance(coverage, dict) else []
    counts = Counter(item.get("status") for item in decisions if isinstance(item, dict))
    return {"overview": counts["overview"], "detail": counts["detail"],
            "excluded": counts["excluded"], "manual": len(coverage.get("manualCandidates", [])),
            "scopePaths": ir.get("scope", {}).get("sourcePaths", [])}


def _inspect_ir(ir, root, source, *, strict_coverage=False):
    problems = validate_view(ir, root) if isinstance(ir, dict) and ir.get("version") == 2 else validate_architecture(ir, root)
    coverage_check = "not_applicable"
    detail_paths = []
    if not problems and ir["version"] == 2:
        coverage_check, coverage_problems = validate_companion_views(ir, root, source)
        problems.extend(coverage_problems)
        inventory_check, inventory_problems, detail_paths = validate_candidate_coverage(ir, root, source)
        problems.extend(inventory_problems)
        if inventory_check != "not_checked":
            coverage_check = inventory_check
        if strict_coverage and coverage_check != "pass":
            problems.append("strict coverage requires a fresh candidate inventory and all decisions")
    return problems, coverage_check, detail_paths


def main(argv=None):
    require_python()
    prepare_runtime()
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("context", "inventory", "validate", "render", "deliver"):
        command = commands.add_parser(name)
        command.add_argument("--source", type=Path, required=True, help="repository root")
        if name not in {"context", "inventory"}:
            command.add_argument("--ir", type=Path, required=True)
        if name != "validate":
            command.add_argument("--output", type=Path, required=True)
        if name in {"render", "deliver"}:
            command.add_argument("--format", action="append", choices=("mermaid", "plantuml", "drawio", "archify"),
                                 help="requested diagram format; repeat for multiple formats")
            command.add_argument("--svg-for", action="append", choices=("mermaid", "plantuml", "drawio"),
                                 help="also deliver SVG for this selected format; repeat if needed")
            command.add_argument("--render-receipt", action="store_true", help="bind editable sources to rendered exports")
            command.add_argument("--export-for", action="append", metavar="ENGINE:FORMAT",
                                 help="repeat as needed: Mermaid/PlantUML svg,png,pdf; drawio svg,png,jpg,pdf; "
                                      "Archify svg,png,jpg,webp,webm,pdf")
            command.add_argument("--archify-cli", type=Path, help="require this official Archify CLI")
            for kind in ("mermaid", "plantuml", "drawio"):
                command.add_argument(f"--{kind}-cli", type=Path, help=f"require this official {kind} CLI")
        if name == "context":
            command.add_argument("--focus", action="append", default=[],
                                 help="CodeGraph symbol whose direct callees should be included; repeat as needed")
        if name == "inventory":
            command.add_argument("--scope-prefix", action="append", default=[],
                                 help="repository-relative path prefix; repeat for a scoped module")
        if name == "validate":
            command.add_argument("--strict-coverage", action="store_true",
                                 help="require a fresh candidate inventory and complete decisions")
    args = parser.parse_args(argv)
    if args.command in {"render", "deliver"}:
        if not args.format:
            parser.error(f"{args.command} requires at least one --format")
        selected = list(dict.fromkeys(args.format))
        svg_for = list(dict.fromkeys(args.svg_for or []))
        if any(kind not in selected for kind in svg_for):
            parser.error("each --svg-for requires a matching --format")
        exports = {kind: set() for kind in EXPORT_FORMATS}
        for value in args.export_for or []:
            kind, separator, fmt = value.partition(":")
            if not separator or fmt not in EXPORT_FORMATS.get(kind, ()):
                parser.error(f"unsupported --export-for {value}; see --help for supported engine formats")
            if kind not in selected:
                parser.error(f"--export-for {value} requires --format {kind}")
            exports[kind].add(fmt)
        for kind in svg_for:
            exports[kind].add("svg")
        if args.command == "render" and args.render_receipt and not any(exports.values()):
            parser.error("--render-receipt requires a requested export")
        for kind in ("archify", "mermaid", "plantuml", "drawio"):
            if getattr(args, f"{kind}_cli") and kind not in selected:
                parser.error(f"--{kind}-cli requires --format {kind}")
    root = args.source.resolve()
    if not root.is_dir():
        parser.error(f"source directory does not exist: {root}")

    if args.command == "context":
        context = build_context(root)
        graph, graph_warnings = load_codegraph(root, focus=args.focus)
        if graph is not None:
            context["codeGraph"] = graph
            context["stats"]["codeGraphClasses"] = len(graph["classes"])
            context["stats"]["codeGraphRoutes"] = len(graph["routes"])
        context["warnings"].extend(graph_warnings)
        _write(args.output.resolve(), json.dumps(context, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({"context": str(args.output.resolve()), "stats": context["stats"], "warnings": context["warnings"]}, ensure_ascii=False))
        return 0
    if args.command == "inventory":
        try:
            inventory = discover_candidates(root, args.scope_prefix)
        except ValueError as error:
            parser.error(str(error))
        _write(args.output.resolve(), json.dumps(inventory, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({"inventory": str(args.output.resolve()),
                          "candidates": len(inventory["candidates"]),
                          "scopePaths": inventory["scopePaths"]}, ensure_ascii=False))
        return 0

    try:
        ir = json.loads(args.ir.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(json.dumps({"valid": False, "problems": [f"IR is unreadable: {error}"]}, ensure_ascii=False))
        return 1
    problems, coverage_check, detail_paths = _inspect_ir(
        ir, root, args.ir, strict_coverage=args.command == "deliver" or getattr(args, "strict_coverage", False))
    if problems:
        print(json.dumps({"valid": False, "problems": problems}, ensure_ascii=False, indent=2))
        return 1
    if args.command == "validate":
        summary = ({"profile": ir["profile"], "elements": len(ir["elements"]),
                    "coverageCheck": coverage_check}
                   if ir["version"] == 2 else {"domains": len(ir["domains"])})
        if coverage_check == "pass":
            summary["coverageSummary"] = _coverage_summary(ir)
        print(json.dumps({"valid": True, **summary}, ensure_ascii=False))
        return 0
    if args.command == "deliver":
        if ir["version"] != 2 or ir["profile"] != "architecture-landscape":
            print(json.dumps({"valid": False, "problems": ["deliver requires an architecture-landscape IR v2 overview"]},
                             ensure_ascii=False))
            return 1
        return _deliver_bundle(args, root, ir, detail_paths)

    if ir["version"] == 2:
        unsupported = [kind for kind in selected if kind not in CAPABILITIES[ir["profile"]]]
        if unsupported:
            print(json.dumps({"valid": False, "problems": [
                f"unsupported {ir['profile']} diagram with {kind}; choose {sorted(CAPABILITIES[ir['profile']])}"
                for kind in unsupported]}, ensure_ascii=False))
            return 1

    return _render_and_publish(args, root, ir, selected, exports, coverage_check, detail_paths)


def _render_inputs(root, source, ir, details):
    inputs = {source.resolve(), *details}
    coverage = ir.get("coverage", {})
    if isinstance(coverage, dict) and isinstance(coverage.get("inventoryFile"), str):
        inputs.add((source.parent / coverage["inventoryFile"]).resolve())
    pending = [ir]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if isinstance(value.get("path"), str) and "quote" in value:
                inputs.add((root / value["path"]).resolve())
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return inputs


def _relocate_archify_receipt(stage, destination, receipt, *, stem="architecture"):
    """Keep official content hashes while relocating the staged delivery pair."""
    def relocate(receipt):
        for key, filename in (("input", f"{stem}.archify.json"), ("output", f"{stem}.archify.html")):
            if isinstance(receipt.get(key), str) and Path(receipt[key]).resolve() == stage / filename:
                receipt[key] = str(destination / filename)

    if isinstance(receipt, dict):
        relocate(receipt)
    provenance = stage / f"{stem}.archify.delivery.json"
    if provenance.is_file():
        recorded = json.loads(provenance.read_text(encoding="utf-8"))
        if not isinstance(recorded, dict):
            raise ValueError("invalid Archify delivery provenance")
        relocate(recorded)
        _write(provenance, json.dumps(recorded, ensure_ascii=False, indent=2) + "\n")
        return provenance
    return None


def _render_and_publish(args, root, ir, selected, exports, coverage_check, details):
    from lifecycle_record import _cleanup_or_warn

    destination = args.output.resolve()
    source = args.ir.resolve()
    warnings = []

    def check_inputs():
        if args.output.is_symlink() or root.is_relative_to(destination):
            raise OSError("architecture output overlaps source or is a symlink")
        inputs = _render_inputs(root, source, ir, details)
        names = {_portable_path(path) for path in inputs}

        def identity(path):
            data = path.stat()
            return data.st_dev, data.st_ino

        files = {identity(path) for path in inputs if path.is_file()}
        for filename in RENDER_OUTPUTS:
            target = destination / filename
            if _portable_path(target) in names or target.is_file() and identity(target) in files:
                raise OSError(f"architecture output overlaps an input: {target}")

    def verify_source(_stage):
        check_inputs()
        if args.ir.resolve() != source or json.loads(source.read_text(encoding="utf-8")) != ir:
            raise OSError("architecture IR changed before publication")
        problems, _, _ = _inspect_ir(ir, root, args.ir, strict_coverage=getattr(args, "strict_coverage", False))
        if problems:
            raise OSError("architecture source changed before publication: " + "; ".join(problems))

    try:
        check_inputs()
        destination.parent.mkdir(parents=True, exist_ok=True)
        with ExitStack() as cleanup:
            temporary = tempfile.TemporaryDirectory(prefix="architecture-render-", dir=destination.parent)
            cleanup.callback(_cleanup_or_warn, temporary.cleanup, warnings)
            stage = Path(temporary.name) / "view"
            stage.mkdir()
            result = _render_view(args, ir, selected, exports, coverage_check, stage)
            if result["valid"]:
                provenance = _relocate_archify_receipt(stage, destination, result.get("archifyReceipt"))
                if provenance:
                    result["artifacts"].append(str(provenance))
                if args.render_receipt:
                    bindings = {}
                    for kind in selected:
                        rendered = [stage / f"architecture.{kind}.{fmt}" for fmt in sorted(exports[kind])]
                        if not rendered:
                            continue
                        editable = stage / NATIVE_FILENAMES[kind]
                        pages = [page.id for page in read_drawio_pages(editable.read_bytes())] if kind == "drawio" else ["1"]
                        binding = stage / f"architecture.{kind}.render.json"
                        _write(binding, render_receipt(kind, editable, [(path, pages) for path in rendered]))
                        result["artifacts"].append(str(binding))
                        bindings[kind] = str(destination / binding.name)
                    if bindings:
                        result["renderReceipts"] = bindings
                _record_render(stage, {Path(path).relative_to(stage) for path in result["artifacts"]})
                result["artifacts"].append(str(stage / RENDER_MANIFEST))
                if destination.exists() or destination.is_symlink():
                    _publish_bundle(stage, destination, {}, verify_source, warnings, single_view=True)
                else:
                    # A freshly created view inside an outer bundle has no shared directory to lock.
                    verify_source(stage)
                    stage.rename(destination)
                result["artifacts"] = [str(destination / Path(path).name) for path in result["artifacts"]]
    except (OSError, ValueError) as error:
        result = {"valid": False, "artifacts": [], "problems": [str(error)]}
    if warnings:
        result["cleanupWarnings"] = warnings
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["valid"] else 1


def _render_view(args, ir, selected, exports, coverage_check, output):
    archify_specification = render_archify(ir) if "archify" in selected else None
    if archify_specification and "webm" in exports["archify"]:
        archify_specification["meta"]["animation"] = "trace"
    native = {
        "mermaid": render_mermaid if ir["version"] == 1 else lambda value: render_view(value, "mermaid"),
        "plantuml": render_plantuml if ir["version"] == 1 else lambda value: render_view(value, "plantuml"),
        "drawio": render_drawio if ir["version"] == 1 else lambda value: render_view(value, "drawio"),
        "archify": lambda value: json.dumps(archify_specification, ensure_ascii=False, indent=2) + "\n",
    }
    artifacts = {"architecture.ir.json": json.dumps(ir, ensure_ascii=False, indent=2) + "\n"}
    for kind in selected:
        artifacts[NATIVE_FILENAMES[kind]] = native[kind](ir)
    drawio_quality = (check_drawio_quality(artifacts["architecture.drawio"], flow_layout=ir.get("profile") == "bpmn-process")
                      if "drawio" in selected else None)
    if drawio_quality and drawio_quality["status"] == "fail":
        return {"valid": False, "artifacts": [], "drawioQuality": drawio_quality,
                "problems": drawio_quality["problems"]}
    for filename, content in artifacts.items():
        _write(output / filename, content)
    result = {"valid": True, "artifacts": [str(output / filename) for filename in artifacts],
              "archifyRendered": False, "rendererChecks": {}}
    if drawio_quality:
        result["drawioQuality"] = drawio_quality
    if ir["version"] == 2:
        result["profile"] = ir["profile"]
        result["visualReview"] = "required"
        result["coverageCheck"] = coverage_check
    failures = []
    warnings = []
    export_read_checks = {}
    if ir["version"] == 2 and ir["profile"].startswith("c4-") and "mermaid" in selected:
        warnings.append("Mermaid C4 syntax is experimental; inspect output and pin the Mermaid version")
    for kind, input_name in (("mermaid", "architecture.mmd"),
                             ("plantuml", "architecture.puml"),
                             ("drawio", "architecture.drawio")):
        if kind not in selected:
            continue
        target_svg = output / f"architecture.{kind}.svg"
        requested_formats = exports[kind]
        requested = getattr(args, f"{kind}_cli")
        executable = find_engine(kind, requested)
        if not executable:
            required = bool(requested or requested_formats)
            result["rendererChecks"][kind] = "fail" if required else "skipped"
            if required:
                failures.append(f"{kind} CLI is unavailable: {requested or kind}")
            else:
                warnings.append(f"{kind} CLI is unavailable; {input_name} was not engine-validated")
            continue
        error = _check_diagram(kind, executable, output / input_name,
                               target_svg if "svg" in requested_formats else None)
        if not error:
            if "svg" in requested_formats:
                result["artifacts"].append(str(target_svg))
            for fmt in EXPORT_FORMATS[kind]:
                if fmt == "svg" or fmt not in requested_formats:
                    continue
                target = output / f"architecture.{kind}.{fmt}"
                checks = export_read_checks.setdefault(target.name, {}) if fmt in READ_CHECKED_EXPORTS else None
                page_count = 1 if kind == "drawio" and fmt == "pdf" else None
                export_error = _render_export(kind, executable, output / input_name, target, fmt, checks=checks,
                                              drawio_args=("--crop",) if page_count else (), expected_pages=page_count)
                if export_error:
                    error = f"{fmt}: {export_error}"
                    break
                result["artifacts"].append(str(target))
        result["rendererChecks"][kind] = "fail" if error else "pass"
        if error:
            failures.append(f"official {kind} render failed: {error}")
    target = output / "architecture.archify.html"
    archify = None
    if "archify" in selected:
        target.unlink(missing_ok=True)
        archify = find_engine("archify", args.archify_cli)
    if archify:
        process = subprocess.run([archify, "deliver", "architecture", str(output / "architecture.archify.json"),
                                  str(target), "--quality", "showcase", "--json"], text=True, capture_output=True)
        try:
            receipt = json.loads(process.stdout)
        except ValueError:
            receipt = None
        validation = receipt.get("validation", {}) if isinstance(receipt, dict) else {}
        if not isinstance(validation, dict):
            validation = {}
        check_count = validation.get("checkCount")
        accepted = (process.returncode == 0 and target.is_file() and isinstance(receipt, dict) and
                    receipt.get("ok") is True and receipt.get("command") == "deliver" and
                    validation.get("compositionProfile") == "showcase" and
                    validation.get("compositionStatus") == "pass" and
                    isinstance(check_count, int) and check_count > 0 and
                    validation.get("checksPassed") == check_count and
                    validation.get("errors") == 0 and validation.get("warnings") == 0)
        if accepted:
            result["artifacts"].append(str(target))
            result["archifyRendered"] = True
            result["archifyReceipt"] = receipt
            if exports["archify"]:
                node = shutil.which("node")
                if not node:
                    failures.append("Node.js is required for Archify viewer exports")
                else:
                    with tempfile.TemporaryDirectory(dir=output) as directory:
                        requested_formats = [fmt for fmt in EXPORT_FORMATS["archify"] if fmt in exports["archify"]]
                        command = [node, str(Path(__file__).with_name("export_archify.mjs")),
                                   archify, str(target), directory, *requested_formats]
                        try:
                            exported = subprocess.run(command, text=True, capture_output=True, timeout=180)
                            if exported.returncode:
                                failures.append("official Archify viewer export failed: " +
                                                (exported.stderr.strip() or f"exit code {exported.returncode}"))
                            else:
                                for fmt in requested_formats:
                                    temporary = Path(directory) / f"architecture.archify.{fmt}"
                                    checks = export_read_checks.setdefault(temporary.name, {}) if fmt in READ_CHECKED_EXPORTS else None
                                    error = _check_export(temporary, fmt, checks=checks)
                                    if error:
                                        failures.append(f"official Archify {fmt} export failed: {error}")
                                        break
                                else:
                                    for fmt in requested_formats:
                                        destination = output / f"architecture.archify.{fmt}"
                                        (Path(directory) / destination.name).replace(destination)
                                        result["artifacts"].append(str(destination))
                        except (OSError, subprocess.TimeoutExpired) as error:
                            failures.append(f"official Archify viewer export failed: {error}")
        else:
            target.unlink(missing_ok=True)
            detail = process.stderr.strip() or (receipt.get("error") if isinstance(receipt, dict) else "")
            failures.append("official Archify delivery failed: " + (detail or "invalid delivery receipt or missing HTML"))
    elif "archify" in selected:
        warnings.append("Archify CLI is unavailable; schema-v1 JSON is ready for the official renderer")
        if args.archify_cli or exports["archify"]:
            failures.append(f"Archify CLI is unavailable: {args.archify_cli or 'archify'}")
    if warnings:
        result["warnings"] = warnings
    if export_read_checks:
        result["exportReadChecks"] = export_read_checks
    if failures:
        result.update(valid=False, artifacts=[], problems=failures)
    return result


if __name__ == "__main__":
    from diagram_diagnostics import run_with_diagnostics
    sys.exit(run_with_diagnostics(main, "architecture", sys.argv[1:]))
