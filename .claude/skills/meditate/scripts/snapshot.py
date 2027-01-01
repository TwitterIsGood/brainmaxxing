#!/usr/bin/env python3
"""Build a private markdown snapshot of a directory.

Python 3.9+.
Usage:
  snapshot.py INPUT_DIR [OUTPUT_FILE]
  snapshot.py --cleanup OUTPUT_FILE

If OUTPUT_FILE is omitted, a private temporary file is created.
The last stdout line is the snapshot path.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile


MARKER = "brainmaxxing-snapshot"
MAX_BYTES = 400_000
HEADER_PREFIX = "=== "
EXCLUDED_DIR_NAMES = {".git", "node_modules", "__pycache__"}
EXCLUDED_REL_PREFIXES = (
    "plans/archive/",
    ".backup/",
    ".archive/",
)


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def is_hidden_rel(rel: str) -> bool:
    return any(part.startswith(".") for part in rel.split("/"))


def should_skip(rel: str) -> bool:
    if is_hidden_rel(rel):
        return True
    if any(rel.startswith(prefix) for prefix in EXCLUDED_REL_PREFIXES):
        return True
    if rel.endswith(".md"):
        # Completed plans stay on disk but are left out of routine audits.
        pass
    return False


def collect_files(root: str) -> list[str]:
    files: list[str] = []
    root = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            name
            for name in dirnames
            if name not in EXCLUDED_DIR_NAMES and not name.startswith(".")
        ]
        for name in filenames:
            if not name.endswith(".md") or name.startswith("."):
                continue
            path = os.path.join(dirpath, name)
            if os.path.islink(path):
                continue
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            if should_skip(rel):
                continue
            files.append(path)
    files.sort()
    return files


def file_is_completed_plan(path: str, root: str) -> bool:
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    if not rel.startswith("plans/"):
        return False
    try:
        with open(path, encoding="utf-8") as fh:
            head = fh.read(2000)
    except OSError:
        return False
    lowered = head.lower()
    return "status: completed" in lowered or "status: archived" in lowered


def render_snapshot(root: str) -> str:
    chunks = [f"{HEADER_PREFIX}{MARKER} ===\n"]
    total = 0
    for path in collect_files(root):
        if file_is_completed_plan(path, root):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                body = fh.read()
        except OSError as exc:
            raise RuntimeError(f"could not read {path}: {exc}") from exc
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        piece = f"{HEADER_PREFIX}{rel} ===\n{body}"
        if not piece.endswith("\n"):
            piece += "\n"
        piece += "\n"
        if total + len(piece.encode("utf-8")) > MAX_BYTES:
            chunks.append(f"{HEADER_PREFIX}truncated ===\nSnapshot exceeded {MAX_BYTES} bytes.\n")
            break
        chunks.append(piece)
        total += len(piece.encode("utf-8"))
    return "".join(chunks)


def write_private(path: str, content: str) -> None:
    if os.path.islink(path):
        raise RuntimeError(f"refusing to write through symlink: {path}")
    directory = os.path.dirname(path) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".snapshot.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def cleanup(path: str) -> int:
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        eprint(f"snapshot: file does not exist: {path}")
        return 1
    try:
        with open(path, encoding="utf-8") as fh:
            first = fh.readline()
    except OSError as exc:
        eprint(f"snapshot: could not read {path}: {exc}")
        return 1
    if MARKER not in first:
        eprint("snapshot: refusing to delete a file without the snapshot marker")
        return 1
    os.remove(path)
    parent = os.path.dirname(path)
    if os.path.basename(parent).startswith("brainmaxxing-snapshot-"):
        try:
            os.rmdir(parent)
        except OSError:
            pass
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a private markdown snapshot")
    parser.add_argument("input_dir", nargs="?")
    parser.add_argument("output_file", nargs="?")
    parser.add_argument("--cleanup", metavar="OUTPUT_FILE")
    args = parser.parse_args(argv)

    if args.cleanup:
        return cleanup(args.cleanup)

    if not args.input_dir:
        eprint("snapshot: input directory is required")
        return 1

    root = os.path.abspath(args.input_dir)
    if not os.path.isdir(root):
        eprint(f"snapshot: input directory does not exist: {root}")
        return 1

    if args.output_file:
        output = os.path.abspath(args.output_file)
        real_root = os.path.realpath(root)
        real_out = os.path.realpath(output)
        if real_out == real_root or real_out.startswith(real_root + os.sep):
            eprint("snapshot: refusing to write the snapshot inside the input directory")
            return 1
        parent = os.path.dirname(output)
        if parent:
            os.makedirs(parent, exist_ok=True)
    else:
        private_dir = tempfile.mkdtemp(prefix="brainmaxxing-snapshot-")
        os.chmod(private_dir, 0o700)
        output = os.path.join(private_dir, "snapshot.md")

    try:
        content = render_snapshot(root)
        write_private(output, content)
    except Exception as exc:
        eprint(f"snapshot: {exc}")
        return 1

    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
