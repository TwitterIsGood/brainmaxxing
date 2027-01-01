#!/usr/bin/env python3
"""Backup, archive, hash, and lock helpers for brain mutations.

Python 3.9+. Skills must call this before destructive edits.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore


LOCK_NAME = ".mutate.lock"


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def project_root(explicit: str | None) -> str:
    if explicit:
        return os.path.abspath(explicit)
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return os.path.abspath(env)
    return os.getcwd()


def brain_dir(root: str) -> str:
    return os.path.join(root, "brain")


def ensure_private_dir(path: str) -> None:
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def iter_files(root: str) -> list[str]:
    files: list[str] = []
    if not os.path.isdir(root):
        return files
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.startswith("."):
                continue
            files.append(os.path.join(dirpath, name))
    files.sort()
    return files


class MutateLock:
    def __init__(self, root: str) -> None:
        self.root = root
        self.path = os.path.join(brain_dir(root), LOCK_NAME)
        self.fd = None

    def __enter__(self) -> "MutateLock":
        ensure_private_dir(brain_dir(self.root))
        self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        if fcntl is not None:
            deadline = time.time() + 10
            while True:
                try:
                    fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.time() >= deadline:
                        raise TimeoutError(f"timed out waiting for {self.path}")
                    time.sleep(0.05)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.fd is not None:
            if fcntl is not None:
                try:
                    fcntl.flock(self.fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(self.fd)
            self.fd = None


def cmd_backup(root: str, paths: list[str]) -> int:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest_root = os.path.join(brain_dir(root), ".backup", stamp)
    ensure_private_dir(os.path.join(brain_dir(root), ".backup"))
    ensure_private_dir(dest_root)
    copied = []
    with MutateLock(root):
        for raw in paths:
            src = raw if os.path.isabs(raw) else os.path.join(root, raw)
            src = os.path.abspath(src)
            if not os.path.exists(src):
                eprint(f"brain-mutate: missing {src}")
                return 1
            if os.path.islink(src):
                eprint(f"brain-mutate: refusing to follow symlink {src}")
                return 1
            rel = os.path.relpath(src, root)
            if rel.startswith(".."):
                rel = os.path.join("_external", os.path.basename(src))
            dest = os.path.join(dest_root, rel)
            ensure_private_dir(os.path.dirname(dest))
            if os.path.isdir(src):
                shutil.copytree(src, dest, symlinks=False)
            else:
                shutil.copy2(src, dest)
                os.chmod(dest, 0o600)
            copied.append(rel)
    print(dest_root)
    eprint(f"brain-mutate: backed up {len(copied)} path(s)")
    return 0


def cmd_archive(root: str, paths: list[str]) -> int:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest_root = os.path.join(brain_dir(root), ".archive", stamp)
    ensure_private_dir(os.path.join(brain_dir(root), ".archive"))
    ensure_private_dir(dest_root)
    with MutateLock(root):
        for raw in paths:
            src = raw if os.path.isabs(raw) else os.path.join(root, raw)
            src = os.path.abspath(src)
            brain = os.path.realpath(brain_dir(root))
            real = os.path.realpath(src)
            if not (real == brain or real.startswith(brain + os.sep)):
                eprint(f"brain-mutate: archive only accepts paths under brain/: {src}")
                return 1
            if not os.path.exists(src):
                eprint(f"brain-mutate: missing {src}")
                return 1
            rel = os.path.relpath(src, brain_dir(root))
            dest = os.path.join(dest_root, rel)
            ensure_private_dir(os.path.dirname(dest))
            shutil.move(src, dest)
    print(dest_root)
    return 0


def cmd_hashes(root: str, targets: list[str], output: str | None) -> int:
    records = {}
    search = targets or [brain_dir(root)]
    for target in search:
        path = target if os.path.isabs(target) else os.path.join(root, target)
        if os.path.isfile(path):
            records[os.path.relpath(path, root)] = sha256_file(path)
        elif os.path.isdir(path):
            for file_path in iter_files(path):
                records[os.path.relpath(file_path, root)] = sha256_file(file_path)
        else:
            eprint(f"brain-mutate: missing {path}")
            return 1
    payload = json.dumps(records, indent=2, sort_keys=True) + "\n"
    if output:
        with open(output, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.chmod(output, 0o600)
    else:
        sys.stdout.write(payload)
    return 0


def cmd_verify(root: str, manifest: str) -> int:
    with open(manifest, encoding="utf-8") as fh:
        expected = json.load(fh)
    changed = []
    missing = []
    for rel, digest in expected.items():
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            missing.append(rel)
            continue
        if sha256_file(path) != digest:
            changed.append(rel)
    if changed or missing:
        if changed:
            eprint("brain-mutate: files changed since snapshot:")
            for rel in changed:
                eprint(f"  {rel}")
        if missing:
            eprint("brain-mutate: files missing since snapshot:")
            for rel in missing:
                eprint(f"  {rel}")
        eprint("brain-mutate: stop and re-review before applying changes")
        return 2
    print("brain-mutate: hashes match")
    return 0


def cmd_check_links(root: str) -> int:
    brain = brain_dir(root)
    notes = set()
    for dirpath, dirnames, filenames in os.walk(brain):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.endswith(".md"):
                rel = os.path.relpath(os.path.join(dirpath, name), brain).replace(os.sep, "/")
                notes.add(rel[: -len(".md")])
    broken = []
    for dirpath, dirnames, filenames in os.walk(brain):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if not name.endswith(".md"):
                continue
            path = os.path.join(dirpath, name)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            start = 0
            while True:
                left = text.find("[[", start)
                if left < 0:
                    break
                right = text.find("]]", left + 2)
                if right < 0:
                    break
                target = text[left + 2 : right].split("|", 1)[0].split("#", 1)[0].strip()
                start = right + 2
                if not target:
                    continue
                if target not in notes:
                    broken.append(f"{os.path.relpath(path, root)} -> [[{target}]]")
    if broken:
        eprint("brain-mutate: broken wikilinks:")
        for item in broken:
            eprint(f"  {item}")
        return 1
    print("brain-mutate: no broken wikilinks")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backup and lock helpers for brain mutations")
    parser.add_argument("--project", help="Project root")
    sub = parser.add_subparsers(dest="cmd", required=True)

    backup = sub.add_parser("backup")
    backup.add_argument("paths", nargs="+")

    archive = sub.add_parser("archive")
    archive.add_argument("paths", nargs="+")

    hashes = sub.add_parser("hashes")
    hashes.add_argument("paths", nargs="*")
    hashes.add_argument("--output")

    verify = sub.add_parser("verify")
    verify.add_argument("manifest")

    sub.add_parser("check-links")

    args = parser.parse_args(argv)
    root = project_root(args.project)
    if args.cmd == "backup":
        return cmd_backup(root, args.paths)
    if args.cmd == "archive":
        return cmd_archive(root, args.paths)
    if args.cmd == "hashes":
        return cmd_hashes(root, args.paths, args.output)
    if args.cmd == "verify":
        manifest = args.manifest if os.path.isabs(args.manifest) else os.path.join(root, args.manifest)
        return cmd_verify(root, manifest)
    if args.cmd == "check-links":
        return cmd_check_links(root)
    return 1


if __name__ == "__main__":
    sys.exit(main())
