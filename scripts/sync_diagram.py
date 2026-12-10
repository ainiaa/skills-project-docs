#!/usr/bin/env python3
"""Verify or update the drawing sources vendored from a pinned upstream tag."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

if __package__:
    from .publication_files import _record_lock
else:
    from publication_files import _record_lock


ROOT = Path(__file__).resolve().parents[1]
SKILL = Path("skills/project-docs-diagram")
LOCK = Path("diagram-upstream.json")
UPSTREAM = "https://github.com/ainiaa/skills-project-docs-diagram.git"
SUITE_OWNED = {Path("LICENSE"), Path("references/audience.md")}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def runtime_path(value):
    path = PurePosixPath(value)
    if (not path.parts or path.is_absolute() or ".." in path.parts
            or path.as_posix() != value or "\\" in value or ":" in value or ".bundle" in path.parts
            or not (path.parts[0] in {"scripts", "docs"} or SKILL in Path(value).parents)):
        raise ValueError(f"invalid diagram runtime path: {value}")
    return Path(value)


def checkout_path(root, relative):
    path = root / relative
    if path.is_symlink() or path.resolve() != path:
        raise ValueError(f"refusing to use a linked diagram runtime path: {relative}")
    return path


def check(root, lock):
    if (not isinstance(lock, dict) or set(lock) != {"repository", "tag", "commit", "files"}
            or lock["repository"] != UPSTREAM
            or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", lock["tag"])
            or not re.fullmatch(r"[0-9a-f]{40}", lock["commit"])
            or not isinstance(lock["files"], dict) or not lock["files"]):
        raise ValueError("invalid diagram upstream lock")
    for name, expected in sorted(lock["files"].items()):
        path = checkout_path(root, runtime_path(name))
        if not path.is_file() or digest(path.read_bytes()) != expected:
            raise ValueError(f"missing or changed upstream drawing file: {name}")


def git(repository, *args):
    return subprocess.check_output(["git", "-C", str(repository), *args], timeout=120)


def read_release(tag, commit, repository):
    git(repository, "init", "--quiet")
    git(repository, "fetch", "--quiet", "--no-tags", "--depth=1", UPSTREAM, f"refs/tags/{tag}")
    if git(repository, "rev-parse", "FETCH_HEAD^{commit}").decode().strip() != commit:
        raise ValueError(f"upstream tag {tag} does not resolve to the requested commit")
    if git(repository, "show", f"{commit}:VERSION").decode().strip() != tag[1:]:
        raise ValueError(f"upstream VERSION does not match {tag}")

    manifest = git(repository, "show", f"{commit}:diagram-runtime.txt").decode().splitlines()
    paths = {runtime_path(name) for name in manifest if Path(name) not in SUITE_OWNED}
    if not paths:
        raise ValueError("upstream diagram runtime manifest has no files")
    files = {}
    for path in sorted(paths):
        record = git(repository, "ls-tree", "-z", commit, "--", path.as_posix())
        fields, _, name = record.rstrip(b"\x00").partition(b"\t")
        mode, kind, oid = fields.decode().split()
        if mode not in {"100644", "100755"} or kind != "blob" or name.decode() != path.as_posix():
            raise ValueError(f"upstream runtime entry is not a regular file: {path}")
        files[path] = git(repository, "cat-file", "blob", oid)
    return files


def replace_files(root, staged, files):
    previous = {}
    for index, (relative, data) in enumerate(files.items()):
        destination = checkout_path(root, relative)
        if not destination.parent.is_dir():
            raise ValueError(f"diagram runtime directory is missing: {relative.parent}")
        target = staged / str(index)
        target.write_bytes(data)
        if destination.exists():
            backup = staged / f"{index}.previous"
            backup.write_bytes(destination.read_bytes())
            backup.chmod(destination.stat().st_mode & 0o777)
            target.chmod(backup.stat().st_mode & 0o777)
        else:
            backup = None
        previous[destination] = (target, backup)
    replaced = []
    try:
        for destination, (target, backup) in previous.items():
            os.replace(target, destination)
            replaced.append((destination, backup))
    except OSError:
        for destination, backup in reversed(replaced):
            if backup is None:
                destination.unlink()
            else:
                os.replace(backup, destination)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_mutually_exclusive_group(required=True)
    command.add_argument("--check", action="store_true")
    command.add_argument("--update", metavar="TAG")
    parser.add_argument("--commit")
    parser.add_argument("--verify-upstream", action="store_true",
                        help="fetch the locked tag and verify the source digests as well")
    args = parser.parse_args()
    if args.verify_upstream and not args.check or args.commit and args.check:
        parser.error("use --verify-upstream with --check or --commit with --update")
    lock_path = checkout_path(ROOT, LOCK)
    try:
        if args.check:
            lock = json.loads(lock_path.read_bytes())
            check(ROOT, lock)
            if args.verify_upstream:
                with tempfile.TemporaryDirectory(prefix="diagram-verify-") as directory:
                    upstream = read_release(lock["tag"], lock["commit"], Path(directory))
                if lock["files"] != {path.as_posix(): digest(data) for path, data in upstream.items()}:
                    raise ValueError("locked diagram sources differ from the upstream release")
        else:
            if (not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", args.update)
                    or not args.commit or not re.fullmatch(r"[0-9a-f]{40}", args.commit)):
                parser.error("--update requires a version tag and full --commit")
            git_dir = Path(git(ROOT, "rev-parse", "--absolute-git-dir").decode().strip())
            with _record_lock(git_dir / LOCK), tempfile.TemporaryDirectory(prefix=".diagram-sync-", dir=ROOT) as directory:
                stage = Path(directory)
                remote = stage / "upstream"
                remote.mkdir()
                files = read_release(args.update, args.commit, remote)
                if lock_path.exists():
                    previous = json.loads(lock_path.read_bytes())
                    check(ROOT, previous)
                    if set(previous["files"]) != {path.as_posix() for path in files}:
                        raise ValueError("upstream runtime file list changed and needs explicit migration")
                lock = {"repository": UPSTREAM, "tag": args.update, "commit": args.commit,
                        "files": {path.as_posix(): digest(data) for path, data in files.items()}}
                files[LOCK] = (json.dumps(lock, ensure_ascii=False, indent=2) + "\n").encode()
                replace_files(ROOT, stage, files)
                check(ROOT, lock)
            print(f"Synced drawing runtime from {args.update} ({args.commit})")
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
