"""Small tagged release for Project Docs installation tests."""

import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path


def diagram_release(repository, *, source=None):
    skill = repository / "skills/project-docs-diagram"
    runtime = skill / ".bundle/scripts"
    if source:
        shutil.copytree(source, skill, ignore=shutil.ignore_patterns("__pycache__"))
    else:
        runtime.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: project-docs-diagram\ndescription: Test Diagram\n---\n"
                                       "https://github.com/ainiaa/skills-project-docs-diagram\n")
        for script in ("render_native_diagram.py", "generate_architecture.py"):
            (runtime / script).write_text("# Fixture runtime\n")
        (runtime / "drawio_quality.py").write_text(
            "from types import SimpleNamespace\n"
            "def read_drawio_pages(source):\n"
            "    return [SimpleNamespace(id='0', name='1', settings={}, unreadable='', cells={'hidden': None})]\n"
            "def drawio_visible_cells(page):\n"
            "    return {'lane': None, 'step': None}\n"
            "def drawio_material(pages, *, flow_only=False, visible_only=False):\n"
            "    items = {'cell:step': ('step', 'Start'), 'cell:loop': ('loop', 'Retry')}\n"
            "    if not visible_only:\n"
            "        items['cell:hidden'] = ('hidden', 'Hidden')\n"
            "    return items\n")
        (runtime / "diagram_render_receipt.py").write_text(
            "def validate_render_binding(receipt, diagram, *, drawio_source=None, plantuml_source=None,\n"
            "                            dependency_digest=None, load_json=None):\n"
            "    return {item['path']: dependency_digest(item['path']) for item in load_json(receipt).get('dependencies', [])}\n")
        (runtime / "install_renderers.py").write_text(
            "import json, os, sys\nfrom pathlib import Path\n"
            "if '--auto' in sys.argv and (Path(os.environ['UNDERSTAND_RENDERER_HOME']) / 'no-auto-install').exists():\n"
            "    sys.exit('auto install disabled')\n"
            "if 'UPDATE_TEST_LOG' in os.environ:\n"
            "    with Path(os.environ['UPDATE_TEST_LOG']).open('a') as output:\n"
            "        output.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "sys.exit(int(os.environ.get('UPDATE_TEST_FAIL', '0')))\n")
        guide = skill / ".bundle/skills/project-docs-diagram/GUIDE.md"
        guide.parent.mkdir(parents=True)
        guide.write_text("# Diagram guide\n")
    bundle = skill / ".bundle"
    guide = bundle / "skills/project-docs-diagram/GUIDE.md"
    manifest = [((path.with_name("SKILL.md") if path == guide else path).relative_to(bundle)).as_posix()
                for path in sorted(bundle.rglob("*")) if path.is_file()]
    (repository / "diagram-runtime.txt").write_text("\n".join(manifest) + "\n")
    (skill / "fixture-origin").write_text("standalone\n")
    (repository / "VERSION").write_text("0.1.0\n")
    for argv in (("init", "-q"), ("add", "-A"), ("-c", "user.name=Jeff.Liu", "-c", "user.email=fixture@example.invalid",
                 "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "Diagram release fixture"), ("tag", "v0.1.0")):
        subprocess.run(["git", "-C", str(repository), *argv], check=True, capture_output=True, timeout=30)
    return repository


@lru_cache
def fixture_release():
    temporary = tempfile.TemporaryDirectory(prefix="diagram-release-fixture-")
    diagram_release(Path(temporary.name))
    return temporary


def release_environment(env=None):
    return {**(env or os.environ), "PROJECT_DOCS_DIAGRAM_RELEASE_REPO": fixture_release().name}
