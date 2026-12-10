#!/usr/bin/env python3
"""Verify or update the drawing sources vendored from a pinned upstream tag."""

import argparse
import hashlib
import json
import os
import re
import shutil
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
TRANSACTION = Path(".diagram-sync-transaction")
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
        files[path] = (git(repository, "cat-file", "blob", oid), mode == "100755")
    return files


def file_state(path):
    if path.is_file():
        return [digest(path.read_bytes()), path.stat().st_mode & 0o777]
    if path.exists():
        raise ValueError(f"expected a regular drawing file: {path}")
    return None


def discard_transaction(transaction):
    # Remove the journal from its active location before cleaning up its files.
    with tempfile.TemporaryDirectory(prefix=".diagram-sync-clean-", dir=transaction.parent) as directory:
        transaction.rename(Path(directory) / "finished")


def recover_files(root, transaction):
    if transaction.is_symlink() or not transaction.is_dir():
        raise ValueError(f"invalid diagram sync recovery directory: {transaction}")
    try:
        journal = json.loads((transaction / "journal.json").read_bytes())
        entries = journal["files"]
        if not isinstance(entries, list) or not entries or not isinstance(journal["created_directories"], list):
            raise ValueError("invalid recovery journal")
        directories = [checkout_path(root, runtime_path(name)) for name in journal["created_directories"]]
        pending = []
        all_published = True
        for index, (name, before, after) in enumerate(entries):
            relative = LOCK if name == LOCK.as_posix() else runtime_path(name)
            destination = checkout_path(root, relative)
            current = file_state(destination)
            if current not in (before, after):
                raise ValueError(f"file changed after the interrupted update: {relative}")
            all_published = all_published and current == after
            if current == before:
                continue
            backup = transaction / f"{index}.previous" if before is not None else None
            if backup is not None and (backup.is_symlink() or file_state(backup) != before):
                raise ValueError(f"missing or changed backup for {relative}")
            pending.append((destination, backup))
        if not all_published:
            for destination, backup in reversed(pending):
                if backup is None:
                    destination.unlink()
                else:
                    descriptor, temporary = tempfile.mkstemp(prefix="restore-", dir=transaction)
                    os.close(descriptor)
                    restore = Path(temporary)
                    shutil.copy2(backup, restore)
                    os.replace(restore, destination)
            for directory in directories:
                if directory.is_dir() and not any(directory.iterdir()):
                    directory.rmdir()
        discard_transaction(transaction)
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise ValueError(f"diagram sync recovery needs attention at {transaction}: {error}") from error


def replace_files(root, transaction, files, *, executable=None):
    if transaction.exists() or transaction.is_symlink():
        raise ValueError(f"diagram sync recovery must run first: {transaction}")
    with tempfile.TemporaryDirectory(prefix=".diagram-sync-prepare-", dir=root) as directory:
        staged = Path(directory) / "transaction"
        staged.mkdir(mode=0o700)
        entries = []
        created_directories = set()
        for index, (relative, data) in enumerate(files.items()):
            destination = checkout_path(root, relative)
            parent = destination.parent
            while not parent.exists():
                created_directories.add(parent.relative_to(root))
                parent = parent.parent
            if not parent.is_dir():
                raise ValueError(f"diagram runtime parent is not a directory: {relative.parent}")
            target = staged / f"{index}.incoming"
            target.write_bytes(data)
            before = None
            if destination.is_file():
                backup = staged / f"{index}.previous"
                shutil.copy2(destination, backup)
                before = file_state(backup)
                target.chmod(before[1])
            elif destination.exists():
                raise ValueError(f"expected a regular drawing file: {relative}")
            if executable is not None and relative in executable:
                mode = target.stat().st_mode & 0o666
                if executable[relative]:
                    mode |= (mode & 0o444) >> 2
                target.chmod(mode)
            entries.append((relative.as_posix(), before, file_state(target)))
        directories = sorted(created_directories, key=lambda path: (-len(path.parts), path))
        journal = {"files": entries, "created_directories": [path.as_posix() for path in directories]}
        (staged / "journal.json").write_text(json.dumps(journal), encoding="utf-8")
        staged.rename(transaction)

    try:
        for index, relative in enumerate(files):
            destination = checkout_path(root, relative)
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(transaction / f"{index}.incoming", destination)
    except BaseException:
        recover_files(root, transaction)
        raise
    discard_transaction(transaction)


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
                if lock["files"] != {path.as_posix(): digest(data) for path, (data, _) in upstream.items()}:
                    raise ValueError("locked diagram sources differ from the upstream release")
                if os.name == "posix":
                    for path, (_, executable) in upstream.items():
                        if bool((ROOT / path).stat().st_mode & 0o100) != executable:
                            raise ValueError(f"executable flag differs from the upstream release: {path}")
        else:
            if (not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", args.update)
                    or not args.commit or not re.fullmatch(r"[0-9a-f]{40}", args.commit)):
                parser.error("--update requires a version tag and full --commit")
            git_dir = Path(git(ROOT, "rev-parse", "--absolute-git-dir").decode().strip())
            with _record_lock(git_dir / LOCK):
                transaction = ROOT / TRANSACTION
                if transaction.exists() or transaction.is_symlink():
                    recover_files(ROOT, transaction)
                with tempfile.TemporaryDirectory(prefix="diagram-fetch-") as directory:
                    upstream = read_release(args.update, args.commit, Path(directory))
                files = {path: data for path, (data, _) in upstream.items()}
                modes = {path: executable for path, (_, executable) in upstream.items()}
                if lock_path.exists():
                    previous = json.loads(lock_path.read_bytes())
                    check(ROOT, previous)
                    previous_paths = {Path(path) for path in previous["files"]}
                    if removed := previous_paths - files.keys():
                        raise ValueError(f"upstream removed runtime files and needs explicit migration: {sorted(removed)}")
                    for path in sorted(files.keys() - previous_paths):
                        if checkout_path(ROOT, path).exists():
                            raise ValueError(f"upstream addition conflicts with an existing suite file: {path}")
                lock = {"repository": UPSTREAM, "tag": args.update, "commit": args.commit,
                        "files": {path.as_posix(): digest(data) for path, data in files.items()}}
                files[LOCK] = (json.dumps(lock, ensure_ascii=False, indent=2) + "\n").encode()
                replace_files(ROOT, transaction, files, executable=modes)
                check(ROOT, lock)
            print(f"Synced drawing runtime from {args.update} ({args.commit})")
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
