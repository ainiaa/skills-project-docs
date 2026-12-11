"""Resolve the installed Diagram Skill for suite features that use its runtime."""

import argparse
import hashlib
import importlib
from importlib.machinery import ModuleSpec
from importlib.util import module_from_spec
import json
import os
import sys
from pathlib import Path


NAME = "project-docs-diagram"
HOSTS = ("codex", "claude", "zcode", "dsh", "gemini", "grok", "pi", "opencode")


def host_skill_roots():
    home = Path.home()

    def configured(variable, default):
        return Path(os.environ.get(variable) or default).expanduser()

    dsh_home = os.environ.get("DSH_HOME", "")
    if dsh_home.startswith("~\\"):
        dsh_home = str(home / dsh_home[2:])
    xdg_home = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    if not xdg_home.is_absolute():
        xdg_home = home / ".config"
    return {
        "codex": configured("CODEX_HOME", home / ".codex") / "skills",
        "claude": configured("CLAUDE_HOME", home / ".claude") / "skills",
        "zcode": home / ".zcode/skills",
        "dsh": (Path(dsh_home).expanduser() if dsh_home.strip() else home / ".dsh") / "skills",
        "gemini": configured("GEMINI_CLI_HOME", home) / ".gemini/skills",
        "grok": configured("GROK_HOME", home / ".grok") / "skills",
        "pi": configured("PI_CODING_AGENT_DIR", home / ".pi/agent") / "skills",
        "opencode": xdg_home / "opencode/skills",
    }


def active_host(roots):
    explicit = os.environ.get("PROJECT_DOCS_HOST")
    if explicit:
        host = "claude" if explicit == "claude-code" else explicit
        if host not in roots:
            raise ValueError(f"无法识别 PROJECT_DOCS_HOST={explicit}，请选择 {', '.join(HOSTS)}")
        return host
    # Keep the lexical invocation path: resolving the Skill symlink loses its host.
    for directory in Path(sys.argv[0]).absolute().parents:
        if not directory.name.startswith("project-docs") or directory.parent.name != "skills":
            continue
        scope = directory.parent
        for host, locations in roots.items():
            if scope.resolve() in (location.resolve() for location in locations):
                return host
        return {".agents": "codex", ".claude": "claude"}.get(scope.parent.name)
    return None


def available_runtimes(candidates):
    runtimes = []
    for skill in candidates:
        runtime = skill / ".bundle/scripts"
        if ((skill / "SKILL.md").is_file() and (runtime / "render_native_diagram.py").is_file()
                and (runtime / "diagram_render_receipt.py").is_file()):
            runtimes.append(runtime.resolve())
    return list(dict.fromkeys(runtimes))


def release_identity(runtime):
    try:
        record = json.loads((runtime.parents[1] / ".diagram-release.json").read_bytes())
        commit, fingerprint = record["commit"], record["fingerprint"]
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return (commit, fingerprint) if isinstance(commit, str) and isinstance(fingerprint, str) else None


def runtime_signature(runtime):
    files = {}
    for path in runtime.rglob("*"):
        if path.is_symlink():
            raise OSError(f"linked file in Diagram runtime: {path}")
        if "__pycache__" not in path.relative_to(runtime).parts and path.is_file():
            files[path.relative_to(runtime)] = file_sha256(path)
    return files


def equivalent_runtimes(runtimes):
    identities = {release_identity(runtime) for runtime in runtimes}
    if None in identities or len(identities) != 1:
        return False
    try:
        expected = runtime_signature(runtimes[0])
        return all(runtime_signature(runtime) == expected for runtime in runtimes[1:])
    except OSError:
        return False


def installed_runtime():
    override = os.environ.get("PROJECT_DOCS_DIAGRAM_ROOT")
    host = None
    if override:
        runtimes = available_runtimes([Path(override).expanduser()])
    else:
        home = Path.home().resolve()
        roots = {name: [path] for name, path in host_skill_roots().items()}
        roots["codex"].insert(0, home / ".agents/skills")
        host = active_host(roots)
        selected = [host] if host else roots
        runtimes = available_runtimes(location / NAME for name in selected for location in roots[name])
        if not runtimes and host in (None, "codex", "claude"):
            workspace = []
            current = Path.cwd()
            for directory in (current, *current.parents):
                if directory == home:
                    break
                if host in (None, "codex"):
                    workspace.append(directory / ".agents/skills" / NAME)
                if host in (None, "claude"):
                    workspace.append(directory / ".claude/skills" / NAME)
                if (directory / ".git").exists():
                    break
            runtimes = available_runtimes(workspace)
    if not runtimes:
        scope = f"（宿主 {host}）" if host else ""
        raise ValueError(f"未找到 project-docs-diagram{scope}。请运行 Project Docs 安装器安装官方 Diagram 依赖。")
    if len(runtimes) > 1 and not equivalent_runtimes(runtimes):
        if host:
            raise ValueError(f"宿主 {host} 有多个不同的 Diagram 安装，请运行该宿主的安装诊断")
        raise ValueError("检测到多个不同的 Diagram 安装，请设置 PROJECT_DOCS_HOST 为当前宿主")
    return runtimes[0]


def drawing_module(name):
    runtime = installed_runtime()
    try:
        directory = runtime.stat()
        # An atomic upgrade at the same path gets a new module namespace.
        identity = os.fsencode(runtime) + f"\x00{directory.st_dev}:{directory.st_ino}".encode()
        package = "_project_docs_diagram_" + hashlib.sha256(identity).hexdigest()
        if package not in sys.modules:
            spec = ModuleSpec(package, loader=None, is_package=True)
            spec.submodule_search_locations = [str(runtime)]
            sys.modules.setdefault(package, module_from_spec(spec))
        return importlib.import_module(f"{package}.{name}")
    except (ImportError, OSError) as error:
        raise ValueError(f"Diagram 运行时不可用，请运行 Project Docs 安装器更新依赖：{error}") from error


def validate_render_binding(*args, **kwargs):
    return drawing_module("diagram_render_receipt").validate_render_binding(*args, **kwargs)


def file_sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--runtime", action="store_true")
    action.add_argument("--host-roots", choices=(*HOSTS, "both", "all"))
    args = parser.parse_args()
    try:
        if args.host_roots:
            roots = host_skill_roots()
            selection = {"all": HOSTS, "both": ("codex", "claude")}.get(args.host_roots, (args.host_roots,))
            for host in selection:
                print(f"{host}\t{roots[host]}")
        else:
            print(installed_runtime())
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
