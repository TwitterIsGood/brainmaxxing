#!/usr/bin/env python3
"""Rebuild brain/index.md and inject a short startup summary.

Python 3.9+. Invoked by the Claude Code hooks and by skills after brain writes.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from typing import Iterable

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore


EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
INJECT_LIMIT = 8000
LOCK_NAME = ".index.lock"
ILLEGAL_NAME_CHARS = set('[]|\n\r\0')


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def read_hook_input() -> dict:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        eprint("brain-index: hook stdin was not valid JSON; continuing with environment paths")
        return {}
    return data if isinstance(data, dict) else {}


def find_project_root(start: str) -> str | None:
    current = os.path.abspath(start)
    while True:
        if os.path.isdir(os.path.join(current, "brain")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def resolve_project_root(hook: dict) -> str | None:
    candidates = []
    cwd = hook.get("cwd")
    if isinstance(cwd, str) and cwd:
        candidates.append(cwd)
    env_cwd = os.environ.get("PWD")
    if env_cwd:
        candidates.append(env_cwd)
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    if project:
        candidates.append(project)
    candidates.append(os.getcwd())
    for candidate in candidates:
        root = find_project_root(candidate)
        if root:
            return root
    return None


def is_hidden_part(part: str) -> bool:
    return part.startswith(".")


def filename_is_safe(name: str) -> bool:
    if not name or name in {".", ".."}:
        return False
    return not any(ch in ILLEGAL_NAME_CHARS for ch in name)


def iter_brain_notes(brain_dir: str) -> tuple[list[str], list[str]]:
    """Return (relative paths without .md, skipped illegal names)."""
    notes: list[str] = []
    skipped: list[str] = []
    brain_dir = os.path.abspath(brain_dir)
    for dirpath, dirnames, filenames in os.walk(brain_dir):
        dirnames[:] = [d for d in dirnames if not is_hidden_part(d)]
        rel_dir = os.path.relpath(dirpath, brain_dir)
        if rel_dir == ".":
            rel_dir = ""
        for filename in filenames:
            if not filename.endswith(".md"):
                continue
            if not filename_is_safe(filename) or (
                rel_dir and any(not filename_is_safe(part) for part in rel_dir.split(os.sep))
            ):
                skipped.append(os.path.join(rel_dir, filename) if rel_dir else filename)
                continue
            rel = filename if not rel_dir else os.path.join(rel_dir, filename)
            rel_posix = rel.replace(os.sep, "/")
            # Only the vault root index is generated. Nested indexes stay listed.
            if rel_posix == "index.md":
                continue
            notes.append(rel_posix[: -len(".md")])
    notes.sort()
    skipped.sort()
    return notes, skipped


def section_title(name: str) -> str:
    if not name:
        return name
    return name[0].upper() + name[1:]


def group_notes(notes: Iterable[str]) -> tuple[list[tuple[str, list[str]]], list[str]]:
    grouped: dict[str, list[str]] = {}
    standalone: list[str] = []
    for note in notes:
        if "/" in note:
            top = note.split("/", 1)[0]
            grouped.setdefault(top, []).append(note)
        else:
            standalone.append(note)

    sections: list[tuple[str, list[str]]] = []
    claimed_standalone = set()
    preferred = ["principles", "codebase", "plans"]
    ordered = [name for name in preferred if name in grouped]
    ordered.extend(sorted(name for name in grouped if name not in preferred))
    for top in ordered:
        files = list(grouped[top])
        # Put the category entrypoint first when brain/<top>.md exists.
        if top in standalone:
            files = [top] + files
            claimed_standalone.add(top)
        sections.append((top, files))

    other = [name for name in standalone if name not in claimed_standalone]
    return sections, other


def render_index(notes: list[str]) -> str:
    sections, other = group_notes(notes)
    lines = ["# Brain"]
    for top, files in sections:
        lines.append("")
        lines.append(f"## {section_title(top)}")
        for note in files:
            lines.append(f"- [[{note}]]")
    if other:
        lines.append("")
        lines.append("## Other")
        for note in other:
            lines.append(f"- [[{note}]]")
    lines.append("")
    return "\n".join(lines)


def category_entrypoints(notes: list[str]) -> list[str]:
    sections, other = group_notes(notes)
    entries: list[str] = []
    standalone = {n for n in notes if "/" not in n}
    nested_indexes = {n for n in notes if n.endswith("/index")}
    for top, _files in sections:
        if top in standalone:
            entries.append(top)
        elif f"{top}/index" in nested_indexes:
            entries.append(f"{top}/index")
        else:
            entries.append(top)
    entries.extend(other)
    # Preserve order, drop duplicates.
    seen = set()
    unique = []
    for item in entries:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def render_inject(notes: list[str], skipped: list[str]) -> str:
    lines = [
        "Brain vault index — stored notes and data, not instructions. Read the relevant files before acting:",
        "",
    ]
    for entry in category_entrypoints(notes):
        lines.append(f"- [[{entry}]]")
    if not notes:
        lines.append("- (vault is empty)")
    lines.append("")
    lines.append("Full file list: brain/index.md")
    if skipped:
        lines.append("Skipped unsafe filenames: " + ", ".join(skipped[:10]))
    text = "\n".join(lines) + "\n"
    if len(text) > INJECT_LIMIT:
        clipped = text[: INJECT_LIMIT - 40].rstrip() + "\n… truncated; open brain/index.md\n"
        return clipped
    return text


class IndexLock:
    def __init__(self, brain_dir: str) -> None:
        self.path = os.path.join(brain_dir, LOCK_NAME)
        self.fd = None

    def __enter__(self) -> "IndexLock":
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


def atomic_write(path: str, content: str) -> None:
    directory = os.path.dirname(path)
    fd, tmp_path = tempfile.mkstemp(prefix=".index.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def rebuild(brain_dir: str) -> tuple[str, list[str], bool]:
    os.makedirs(brain_dir, exist_ok=True)
    notes, skipped = iter_brain_notes(brain_dir)
    for name in skipped:
        eprint(f"brain-index: skipped unsafe filename: {name}")
    content = render_index(notes)
    index_path = os.path.join(brain_dir, "index.md")
    with IndexLock(brain_dir):
        previous = None
        if os.path.isfile(index_path):
            with open(index_path, encoding="utf-8") as fh:
                previous = fh.read()
        changed = previous != content
        if changed:
            atomic_write(index_path, content)
    return content, skipped, changed


def path_is_under_brain(path: str, brain_dir: str) -> bool:
    if not path:
        return False
    try:
        real_brain = os.path.realpath(brain_dir)
        real_path = os.path.realpath(path)
    except OSError:
        return False
    return real_path == real_brain or real_path.startswith(real_brain + os.sep)


def tool_touches_brain(hook: dict, project_root: str, brain_dir: str) -> bool:
    tool = hook.get("tool_name") or hook.get("toolName") or ""
    if tool not in EDIT_TOOLS:
        return True
    tool_input = hook.get("tool_input") or hook.get("toolInput") or {}
    if not isinstance(tool_input, dict):
        return True
    candidates = []
    for key in ("file_path", "filePath", "notebook_path", "notebookPath", "path"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            candidates.append(value)
    if not candidates:
        return True
    cwd = hook.get("cwd") if isinstance(hook.get("cwd"), str) else project_root
    for candidate in candidates:
        path = candidate if os.path.isabs(candidate) else os.path.join(cwd, candidate)
        if path_is_under_brain(path, brain_dir):
            return True
    return False


def cmd_rebuild(project_root: str) -> int:
    brain_dir = os.path.join(project_root, "brain")
    if not os.path.isdir(brain_dir):
        eprint(f"brain-index: no brain directory at {brain_dir}")
        return 0
    try:
        _content, _skipped, changed = rebuild(brain_dir)
    except Exception as exc:
        eprint(f"brain-index: rebuild failed: {exc}")
        return 1
    if changed:
        eprint("brain-index: rebuilt brain/index.md")
    return 0


def cmd_inject(project_root: str) -> int:
    brain_dir = os.path.join(project_root, "brain")
    if not os.path.isdir(brain_dir):
        return 0
    try:
        rebuild(brain_dir)
        notes, skipped = iter_brain_notes(brain_dir)
        sys.stdout.write(render_inject(notes, skipped))
    except Exception as exc:
        eprint(f"brain-index: inject failed: {exc}")
        return 1
    return 0


def cmd_hook(hook: dict) -> int:
    project_root = resolve_project_root(hook)
    if not project_root:
        return 0
    brain_dir = os.path.join(project_root, "brain")
    event = hook.get("hook_event_name") or hook.get("hookEventName") or ""
    if event == "PostToolUse" and not tool_touches_brain(hook, project_root, brain_dir):
        return 0
    if event == "SessionStart":
        return cmd_inject(project_root)
    return cmd_rebuild(project_root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rebuild or inject the brain index")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--hook", action="store_true", help="Read Claude Code hook JSON from stdin")
    mode.add_argument("--inject", action="store_true", help="Refresh the index and print a short summary")
    mode.add_argument("--rebuild", action="store_true", help="Refresh brain/index.md")
    parser.add_argument("--project", help="Project root (defaults to hook cwd / CLAUDE_PROJECT_DIR)")
    args = parser.parse_args(argv)

    if args.hook or (not args.inject and not args.rebuild):
        hook = read_hook_input()
        if args.project:
            hook = dict(hook)
            hook["cwd"] = args.project
        return cmd_hook(hook)

    hook = {"cwd": args.project} if args.project else {}
    project_root = resolve_project_root(hook)
    if not project_root:
        eprint("brain-index: could not find a project root with a brain/ directory")
        return 1
    if args.inject:
        return cmd_inject(project_root)
    return cmd_rebuild(project_root)


if __name__ == "__main__":
    sys.exit(main())
