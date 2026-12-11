#!/usr/bin/env python3
"""Install or update the single official Diagram Skill from its latest release."""

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import tarfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import NamedTuple
from urllib.request import Request, urlopen

from publication_files import _exchange_directories, _record_lock


NAME = "project-docs-diagram"
REPOSITORY = "https://github.com/ainiaa/skills-project-docs-diagram.git"
LATEST = "https://api.github.com/repos/ainiaa/skills-project-docs-diagram/releases/latest"
TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
RECORD = ".diagram-release.json"
RUNTIME = ("generate_architecture.py", "render_native_diagram.py", "diagram_render_receipt.py", "drawio_quality.py", "install_renderers.py")
GUIDE = f"skills/{NAME}/GUIDE.md"
SUITE_GUIDE_LINK = "](https://github.com/ainiaa/skills-project-docs/blob/main/README.zh-CN.md)"
_termination_requested = None

COMPATIBILITY_V1 = r"""
import hashlib
from importlib.machinery import ModuleSpec
from importlib.util import module_from_spec
import json
import sys

spec = ModuleSpec('_diagram_candidate', loader=None, is_package=True)
spec.submodule_search_locations = [sys.argv[1]]
sys.modules[spec.name] = module_from_spec(spec)
from _diagram_candidate.drawio_quality import drawio_material, drawio_visible_cells, read_drawio_pages
from _diagram_candidate.diagram_render_receipt import validate_render_binding

source = b'''<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>
<mxCell id="lane" parent="1" vertex="1" style="swimlane" value="Review"/>
<mxCell id="step" parent="lane" vertex="1" value="Start"/>
<mxCell id="loop" parent="lane" edge="1" source="step" target="step" value="Retry"/>
<mxCell id="hidden-layer" parent="0" visible="0"/>
<mxCell id="hidden" parent="hidden-layer" vertex="1" value="Hidden"/></root></mxGraphModel>'''
pages = read_drawio_pages(source)
page, = pages
assert isinstance(page.id, str) and isinstance(page.name, str) and isinstance(page.settings, dict)
assert 'hidden' in page.cells and not page.unreadable
assert {'lane', 'step'} <= drawio_visible_cells(page).keys() and 'hidden' not in drawio_visible_cells(page)
assert set(drawio_material(pages, flow_only=True)) == {'cell:step', 'cell:loop', 'cell:hidden'}
items = drawio_material(pages, flow_only=True, visible_only=True)
assert set(items) == {'cell:step', 'cell:loop'}
assert items['cell:step'][0] == 'step' and 'Start' in items['cell:step'][1]
assert items['cell:loop'][0] == 'loop' and 'Retry' in items['cell:loop'][1]

def ref(path, content):
    return {'path': path, 'sha256': hashlib.sha256(content).hexdigest()}

figure = ref('flow.drawio', source)
preview = dict(ref('flow.svg', b'preview'), format='svg', pages=[page.id])
receipt = {'schemaVersion': 1, 'engine': 'drawio', 'source': figure, 'exports': [preview]}
binding = {'source': figure, 'exports': [preview], 'renderReceipt': {'path': 'flow.render.json'}}
assert validate_render_binding(json.dumps(receipt), binding, drawio_source=source, load_json=json.loads) == {}

plantuml = b'@startuml\n!include lib/model.puml\n@enduml\n'
dependency = ref('lib/model.puml', b'Alice -> Bob')
figure = ref('flow.puml', plantuml)
preview = dict(preview, pages=['1'])
receipt.update(schemaVersion=2, engine='plantuml', source=figure, exports=[preview], dependencies=[dependency])
binding.update(source=figure, exports=[preview])
assert validate_render_binding(json.dumps(receipt), binding, plantuml_source=plantuml,
                               dependency_digest={dependency['path']: dependency['sha256']}.__getitem__,
                               load_json=json.loads) == {dependency['path']: dependency['sha256']}
"""


class InstallationInterrupted(Exception):
    def __init__(self, signum):
        self.signum = signum
        super().__init__(f"received {signal.Signals(signum).name}")


def request_termination(signum, frame):
    # Defer the exception until the current filesystem operation has been recorded.
    global _termination_requested
    if _termination_requested is None:
        _termination_requested = signum


def check_termination():
    if _termination_requested is not None:
        raise InstallationInterrupted(_termination_requested)


def git(path, *args, text=True):
    result = subprocess.run(["git", "-C", str(path), *args], text=text, capture_output=True, timeout=90,
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    check_termination()
    if result.returncode:
        detail = result.stderr if text else result.stderr.decode(errors="replace")
        raise ValueError(f"Diagram release Git operation failed: {detail.strip()}")
    return result.stdout.strip() if text else result.stdout


def latest_release():
    fixture = os.environ.get("PROJECT_DOCS_DIAGRAM_RELEASE_REPO")
    if fixture:
        repository = Path(fixture).resolve(strict=True)
        tags = [tag for tag in git(repository, "tag", "--list").splitlines() if TAG.fullmatch(tag)]
        if not tags:
            raise ValueError("local Diagram release repository has no stable tags")
        return str(repository), max(tags, key=version_key)
    request = Request(LATEST, headers={"Accept": "application/vnd.github+json", "User-Agent": "project-docs-diagram-installer"})
    with urlopen(request, timeout=20) as response:
        release = json.load(response)
    if not isinstance(release, dict):
        raise ValueError("invalid Diagram release response")
    tag = release.get("tag_name", "")
    if not TAG.fullmatch(tag) or release.get("draft") is not False or release.get("prerelease") is not False:
        raise ValueError("Diagram latest release is not a published stable version")
    return REPOSITORY, tag


def version_key(tag):
    return tuple(map(int, TAG.fullmatch(tag).groups()))


def release_files(text):
    return [GUIDE if entry == f"skills/{NAME}/SKILL.md" else entry for entry in text.splitlines()]


def runtime_directory(skill, files=()):
    scripts = skill / ".bundle/scripts"
    required = [skill / "SKILL.md", skill / ".bundle" / GUIDE, *(scripts / name for name in RUNTIME)]
    for path in required:
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"incomplete Diagram Skill: missing or empty {path}")
    for entry in files:
        path = skill / ".bundle" / entry
        if not path.is_file():
            raise ValueError(f"incomplete Diagram Skill: missing manifest file {path}")
    frontmatter = (skill / "SKILL.md").read_text(encoding="utf-8").split("---", 2)
    if len(frontmatter) != 3 or frontmatter[0] or not re.search(r"^name:[ \t]*project-docs-diagram[ \t]*$", frontmatter[1], re.M):
        raise ValueError(f"invalid Diagram Skill entry: {skill}")
    return scripts.resolve()


def verify_compatibility(runtime):
    probe = subprocess.run([sys.executable, "-I", "-B", "-c", COMPATIBILITY_V1, str(runtime)],
                           capture_output=True, text=True, timeout=30)
    check_termination()
    if probe.returncode:
        detail = probe.stderr.strip().splitlines() or probe.stdout.strip().splitlines()
        raise ValueError(f"incompatible Diagram interface v1 at {runtime}: {detail[-1] if detail else probe.returncode}")


def file_signatures(directory):
    signatures = {}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory)
        if relative == Path(RECORD):
            continue
        if "__pycache__" in relative.parts and not path.is_symlink() and (path.is_dir() or path.suffix == ".pyc"):
            continue
        if path.is_symlink():
            raise ValueError(f"linked Diagram resource: {path}")
        if path.is_file():
            with path.open("rb") as contents:
                signatures[relative.as_posix()] = (path.stat().st_mode & 0o111, hashlib.file_digest(contents, "sha256").digest())
        elif not path.is_dir():
            raise ValueError(f"invalid Diagram resource: {path}")
    return signatures


def fingerprint(directory):
    digest = hashlib.sha256()
    for name, (mode, contents) in file_signatures(directory).items():
        digest.update(json.dumps([name, mode]).encode())
        digest.update(contents)
    return digest.hexdigest()


def validate_manifest_paths(files):
    if (not isinstance(files, list) or not files or not all(isinstance(entry, str) and entry and "\\" not in entry
            and not PurePosixPath(entry).is_absolute() and ".." not in PurePosixPath(entry).parts
            and PurePosixPath(entry).as_posix() == entry for entry in files) or len(set(files)) != len(files)):
        raise ValueError("invalid Diagram runtime manifest")
    return files


def stage_release(repository, tag, destination):
    prefix = PurePosixPath("skills") / NAME
    with tempfile.TemporaryDirectory(prefix="diagram-release-") as temporary:
        git(temporary, "init", "--quiet")
        git(temporary, "fetch", "--quiet", "--depth=1", "--no-tags", repository, f"refs/tags/{tag}")
        commit = git(temporary, "rev-parse", "FETCH_HEAD^{commit}")
        if git(temporary, "show", f"{commit}:VERSION") != tag[1:]:
            raise ValueError(f"Diagram release VERSION does not match {tag}")
        paths = validate_manifest_paths(release_files(git(temporary, "show", f"{commit}:diagram-runtime.txt")))
        archive = git(temporary, "archive", commit, prefix.as_posix(), text=False)
    destination.mkdir()
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        for member in files:
            path = PurePosixPath(member.name)
            if path in prefix.parents and member.isdir():
                continue
            if not path.is_relative_to(prefix) or ".." in path.parts:
                raise ValueError(f"invalid Diagram release entry: {member.name}")
            target = destination / path.relative_to(prefix)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                with files.extractfile(member) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
                target.chmod(0o755 if member.mode & 0o111 else 0o644)
            else:
                raise ValueError(f"unsupported Diagram release entry: {member.name}")
    runtime = runtime_directory(destination, paths)
    verify_compatibility(runtime)
    for name in ("generate_architecture.py", "render_native_diagram.py"):
        probe = subprocess.run([sys.executable, "-B", str(runtime / name), "--help"], capture_output=True,
                               text=True, timeout=30, cwd=destination)
        check_termination()
        if probe.returncode:
            raise ValueError(f"invalid Diagram entry point {name}: {probe.stderr.strip()}")
    record = {"tag": tag, "commit": commit, "repository": REPOSITORY, "fingerprint": fingerprint(destination), "files": paths}
    (destination / RECORD).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def checked_record(skill):
    path = skill / RECORD
    if not os.path.lexists(path):
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"invalid Diagram release record: {path}")
    record = json.loads(path.read_bytes())
    if (not isinstance(record, dict) or record.get("repository") != REPOSITORY or not TAG.fullmatch(record.get("tag", ""))
            or not re.fullmatch(r"[0-9a-f]{40}", record.get("commit", ""))
            or not re.fullmatch(r"[0-9a-f]{64}", record.get("fingerprint", ""))):
        raise ValueError(f"invalid Diagram release record: {path}")
    if "files" in record:
        validate_manifest_paths(record["files"])
    return record


def has_suite_guide(candidate):
    entry = candidate / "SKILL.md"
    return entry.is_file() and SUITE_GUIDE_LINK in entry.read_text(encoding="utf-8")


def suite_owned(candidate, legacy_suite):
    if candidate.is_symlink():
        target = candidate.resolve()
        if legacy_suite and target == legacy_suite / "skills" / NAME:
            return True
        if target.name != NAME or target.parent.name != "skills":
            return False
        candidate = target
    marker = candidate / ".project-docs-managed.json"
    if marker.is_file() and not marker.is_symlink():
        record = json.loads(marker.read_bytes())
        if isinstance(record, dict) and record.get("source") == "project-docs":
            return True
    return not (candidate / RECORD).exists() and has_suite_guide(candidate)


def legacy_lock_record(entry, lock):
    if not isinstance(entry, dict):
        return False
    source = entry.get("sourceUrl") or entry.get("source")
    if not isinstance(source, str) or not source:
        return False
    if entry.get("sourceType") == "local":
        checkout = lock.parent / Path(source).expanduser()
        project = checkout / "skills/project-docs"
        drawing = checkout / "skills" / NAME
        if os.path.lexists(drawing):
            return (project / "SKILL.md").is_file() and suite_owned(drawing, None)
        return has_suite_guide(project)
    source = source.split("#", 1)[0].rstrip("/").removesuffix(".git")
    return source in {"ainiaa/skills-project-docs", "https://github.com/ainiaa/skills-project-docs",
                      "git@github.com:ainiaa/skills-project-docs"}


class LockChange(NamedTuple):
    path: Path
    original: bytes
    updated: bytes
    mode: int


def legacy_lock_changes(paths):
    changes = []
    seen = set()
    for path in paths:
        if path.is_symlink() or not path.is_file():
            continue
        physical = path.resolve()
        if physical in seen:
            continue
        seen.add(physical)
        original = path.read_bytes()
        try:
            lock = json.loads(original)
        except ValueError:
            continue
        skills = lock.get("skills") if isinstance(lock, dict) else None
        if not isinstance(skills, dict) or not legacy_lock_record(skills.get(NAME), path):
            continue
        del skills[NAME]
        updated = (json.dumps(lock, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        changes.append(LockChange(path, original, updated, stat.S_IMODE(path.stat().st_mode)))
    return changes


def replace_skill_lock(path, expected, contents, mode):
    with tempfile.NamedTemporaryFile(prefix=f".{path.name}.diagram-", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(contents)
            file.close()
            temporary.chmod(mode)
            if path.is_symlink() or path.read_bytes() != expected:
                raise ValueError(f"Skill lock changed during Diagram migration: {path}")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def installation_plan(root, visible, legacy_suite):
    default = root / NAME
    available = {}
    legacy = []
    for directory in dict.fromkeys([root, *visible]):
        candidate = directory / NAME
        if not os.path.lexists(candidate):
            continue
        if suite_owned(candidate, legacy_suite):
            legacy.append(candidate)
        elif candidate.is_symlink() and candidate.resolve() == default.resolve() and not candidate.exists():
            if candidate != default:
                legacy.append(candidate)
            else:
                raise ValueError(f"broken Diagram installation: {candidate}")
        else:
            if not checked_record(candidate):
                runtime_directory(candidate)
            physical = candidate.resolve()
            if physical in available:
                previous = available[physical]
                if candidate.is_symlink():
                    legacy.append(candidate)
                    continue
                legacy.append(previous)
            available[physical] = candidate
    if len(available) > 1:
        raise ValueError(f"multiple independent Diagram installations: {', '.join(map(str, available))}")
    target = next(iter(available.values()), default)
    # Publish to the same location used by the official installer when the prior copy belonged to the suite.
    return target, [path for path in legacy if path != target]


def backup_directory(root):
    backup_root = root.parent / ".diagram-backups"
    if os.path.lexists(backup_root) and (backup_root.is_symlink() or not backup_root.is_dir()):
        raise ValueError(f"unsafe Diagram backup directory: {backup_root}")
    return backup_root


def preserve(path, root):
    backup_root = backup_directory(root)
    backup_root.mkdir(parents=True, exist_ok=True)
    bucket = Path(tempfile.mkdtemp(prefix=f"{NAME}-", dir=backup_root))
    backup = bucket / NAME
    try:
        path.rename(backup)
    except OSError:
        bucket.rmdir()
        raise
    return backup


@contextmanager
def retire_old_entries(entries, lock_changes):
    for path in entries:
        if not path.is_symlink():
            backup_directory(path.parent)
    retired = []
    updated_locks = []
    try:
        check_termination()
        for path in entries:
            if path.is_symlink():
                link = path.readlink()
                path.unlink()
                retired.append((path, str(link), True))
            else:
                retired.append((path, preserve(path, path.parent), False))
            check_termination()
        for change in lock_changes:
            replace_skill_lock(change.path, change.original, change.updated, change.mode)
            updated_locks.append(change)
            check_termination()
        yield
    except BaseException as error:
        failures = []
        for change in reversed(updated_locks):
            try:
                replace_skill_lock(change.path, change.updated, change.original, change.mode)
            except (OSError, ValueError) as failure:
                failures.append(f"{change.path}: {failure}")
        for path, previous, was_link in reversed(retired):
            try:
                if os.path.lexists(path):
                    raise FileExistsError(f"could not restore over an existing path: {path}")
                if was_link:
                    path.symlink_to(previous, target_is_directory=True)
                else:
                    previous.rename(path)
                    previous.parent.rmdir()
            except OSError as failure:
                failures.append(f"{path} (previous entry: {previous}): {failure}")
        if failures:
            raise ValueError(f"{error}; Diagram migration rollback incomplete: {'; '.join(failures)}") from error
        raise
    for _, previous, was_link in retired:
        if not was_link:
            print(f"Diagram previous installation preserved at {previous}")
    for change in updated_locks:
        print(f"Removed former Project Docs Diagram entry from {change.path}")


def workspace_copies(workspace, target, legacy_suite):
    owned, unrecorded = [], {}
    for directory in dict.fromkeys(workspace):
        candidate = directory / NAME
        if not os.path.lexists(candidate):
            continue
        if suite_owned(candidate, legacy_suite) or (candidate.is_symlink() and candidate.resolve() == target.resolve()):
            owned.append(candidate)
            continue
        if candidate.is_symlink():
            raise ValueError(f"separate workspace Diagram link: {candidate}")
        record = checked_record(candidate)
        runtime_directory(candidate, (record or {}).get("files", ()))
        observed = fingerprint(candidate)
        if record:
            if observed != record["fingerprint"]:
                raise ValueError(f"workspace Diagram has local changes: {candidate}")
            owned.append(candidate)
        else:
            unrecorded[candidate] = observed
    return owned, unrecorded


def verify_workspace_copies(copies, expected):
    for candidate, observed in copies.items():
        if observed != expected:
            raise ValueError(f"workspace Diagram differs from the official release: {candidate}")


def repair_signatures(target, record, repository, staged, expected):
    original = staged
    baseline = expected
    if record["tag"] != expected["tag"]:
        original = staged.parent / "previous-release"
        baseline = stage_release(repository, record["tag"], original)
    observed = file_signatures(target)
    if ((record["commit"], record["fingerprint"]) != (baseline["commit"], baseline["fingerprint"])
            or not observed.items() <= file_signatures(original).items()):
        raise ValueError(f"damaged Diagram also has local changes or the original release differs: {target}")
    return observed


def check_installed_snapshot(target, record, repairing):
    unchanged = file_signatures(target) == repairing if repairing is not None else fingerprint(target) == record["fingerprint"]
    if checked_record(target) != record or not unchanged:
        raise ValueError(f"Diagram installation changed during preparation: {target}")


def publish_candidate(staged, target, *, replace, back_up_previous=False):
    if back_up_previous:
        backup_directory(target.parent)
    if not replace and os.path.lexists(target):
        raise ValueError(f"Diagram installation appeared during preparation: {target}")
    check_termination()
    if replace:
        _exchange_directories(staged, target)
    else:
        staged.rename(target)
    backup = None
    try:
        check_termination()
        if back_up_previous:
            backup = preserve(staged, target.parent)
        check_termination()
    except BaseException:
        if backup:
            backup.rename(staged)
        if replace:
            _exchange_directories(staged, target)
        else:
            target.rename(staged)
        if backup:
            backup.parent.rmdir()
        raise
    return backup


def synchronize(root, visible, workspace, legacy_suite, release, *, check=False, user_locks=()):
    target, old_entries = installation_plan(root, visible, legacy_suite)
    host_roots = {directory.resolve() for directory in (root, *visible)}
    physical_workspace = (directory.resolve() for directory in workspace)
    retired, unrecorded = workspace_copies((directory for directory in physical_workspace if directory not in host_roots),
                                           target, legacy_suite)
    old_entries.extend([*retired, *unrecorded])
    # A symlink can move the skill directory, while the CLI lock stays in the workspace.
    lock_paths = [directory.parent.parent / "skills-lock.json" for directory in workspace
                  if directory.name == "skills" and directory.parent.name in (".agents", ".claude")]
    lock_changes = legacy_lock_changes([*lock_paths, *user_locks])
    present = os.path.lexists(target)
    legacy = suite_owned(target, legacy_suite) if present else False
    record = checked_record(target) if present and not legacy else None
    if check:
        runtime = runtime_directory(target, (record or {}).get("files", ()))
        verify_compatibility(runtime)
        remnants = [*old_entries, *(change.path for change in lock_changes)]
        if remnants:
            raise ValueError(f"old Diagram entries remain: {', '.join(map(str, remnants))}")
        print(runtime)
        return
    repository, tag = release
    link = target.readlink() if target.is_symlink() else None
    linked_to_retired = link is not None and any(path.resolve() == target.resolve() for path in old_entries)
    damaged = False
    if record:
        try:
            current_runtime = runtime_directory(target, record.get("files", ()))
        except ValueError:
            damaged = True
            tag = max(tag, record["tag"], key=version_key)
    up_to_date = record and not damaged and version_key(record["tag"]) >= version_key(tag)
    if up_to_date and not linked_to_retired:
        verify_compatibility(current_runtime)
        verify_workspace_copies(unrecorded, record["fingerprint"])
        with retire_old_entries(old_entries, lock_changes):
            print(f"Diagram {record['tag']} already installed at {target}")
    else:
        if record and not damaged and fingerprint(target) != record["fingerprint"]:
            raise ValueError(f"local Diagram changes need to be backed up before upgrading: {target}")
        if present and not record and not legacy and REPOSITORY.removesuffix(".git") not in (target / "SKILL.md").read_text():
            raise ValueError(f"cannot identify the existing Diagram installation: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        # Stage beside the skills directory so a host scan cannot discover provisional entries.
        with tempfile.TemporaryDirectory(prefix=".diagram-stage-", dir=target.parent.parent) as directory:
            staged = Path(directory) / NAME
            if up_to_date:
                tag = record["tag"]
                shutil.copytree(target, staged, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
                expected = checked_record(staged)
                if expected != record or fingerprint(staged) != record["fingerprint"]:
                    raise ValueError(f"Diagram installation changed while preparing migration: {target}")
                verify_compatibility(runtime_directory(staged, record.get("files", ())))
            else:
                expected = stage_release(repository, tag, staged)
            verify_workspace_copies(unrecorded, expected["fingerprint"])
            repairing = repair_signatures(target, record, repository, staged, expected) if damaged else None
            if record and linked_to_retired:
                check_installed_snapshot(target, record, repairing)
            with retire_old_entries(old_entries, lock_changes):
                if linked_to_retired and (not target.is_symlink() or target.readlink() != link):
                    raise ValueError(f"Diagram installation link changed during migration: {target}")
                if present and not record and not legacy and not linked_to_retired and fingerprint(target) == expected["fingerprint"]:
                    if not target.is_symlink():
                        registration = target / RECORD
                        os.link(staged / RECORD, registration)
                        try:
                            check_termination()
                        except InstallationInterrupted:
                            registration.unlink()
                            raise
                    message = f"Diagram {tag} already installed at {target}"
                elif not present:
                    publish_candidate(staged, target, replace=False)
                    message = f"Installed Diagram {tag} at {target}"
                else:
                    if record and not linked_to_retired:
                        check_installed_snapshot(target, record, repairing)
                    backup = publish_candidate(staged, target, replace=True,
                                               back_up_previous=not record and not target.is_symlink())
                    if backup:
                        print(f"Diagram previous installation preserved at {backup}")
                    action = "Repaired" if damaged else "Migrated" if linked_to_retired else "Updated"
                    message = f"{action} Diagram to {tag} at {target}"
            print(message)


def main(argv=None):
    global _termination_requested
    parser = argparse.ArgumentParser(description=__doc__)
    if sys.version_info < (3, 11):
        parser.error("Diagram installation requires Python 3.11 or newer")
    parser.add_argument("--host", choices=("codex", "claude-code"), default="codex")
    parser.add_argument("--skill-root", action="append", type=Path)
    parser.add_argument("--visible-root", action="append", type=Path, default=[])
    parser.add_argument("--legacy-suite", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    home = Path.home()
    codex = home / ".agents/skills"
    claude = Path(os.environ.get("CLAUDE_HOME") or home / ".claude").expanduser() / "skills"
    default = codex if args.host == "codex" else claude
    roots = list(dict.fromkeys(p.expanduser().resolve() for p in (args.skill_root or [default])))
    legacy_suite = args.legacy_suite.resolve() if args.legacy_suite else None
    global_locks = [home / ".agents/.skill-lock.json"]
    if state_home := os.environ.get("XDG_STATE_HOME"):
        # The skills CLI uses XDG for new records. Also retire stale records from its previous default location.
        global_locks.insert(0, Path(state_home) / "skills/.skill-lock.json")

    def user_locks(root):
        return global_locks if root in (codex.resolve(), claude.resolve()) else ()

    def visible_roots(root):
        visible, workspace = [], []
        codex_legacy = (Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser() / "skills").resolve()
        if root == codex.resolve():
            visible.append(codex_legacy)
            relative = Path(".agents/skills")
        elif root == claude.resolve():
            relative = Path(".claude/skills")
        else:
            relative = None
        if relative:
            current = Path.cwd()
            for ancestor in (current, *current.parents):
                if ancestor == home.resolve():
                    break
                workspace.append(ancestor / relative)
                if (ancestor / ".git").exists():
                    break
        if len(roots) == 1 or root == codex.resolve():
            workspace.extend(path.expanduser().absolute() for path in args.visible_root)
        return visible, workspace

    previous_handlers = {sig: signal.signal(sig, request_termination) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        if args.check:
            for root in roots:
                synchronize(root, *visible_roots(root), legacy_suite, None, check=True, user_locks=user_locks(root))
            return 0
        release = latest_release()
        guard = home / ".agents" / "diagram-install"
        guard.parent.mkdir(parents=True, exist_ok=True)
        with _record_lock(guard):
            for root in roots:
                installation_plan(root, visible_roots(root)[0], legacy_suite)
            for root in roots:
                synchronize(root, *visible_roots(root), legacy_suite, release, user_locks=user_locks(root))
    except InstallationInterrupted as error:
        parser.exit(128 + error.signum, f"Diagram installation interrupted: {error}\n")
    except (OSError, TypeError, ValueError, tarfile.TarError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Diagram installation failed: {error}\n")
    finally:
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)
        _termination_requested = None
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
