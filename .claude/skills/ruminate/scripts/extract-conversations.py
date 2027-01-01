#!/usr/bin/env python3
"""Extract user and assistant messages from Claude Code conversation JSONL files.

Python 3.9+.

Usage:
  extract-conversations.py --locate [PROJECT_DIR]
  extract-conversations.py PROJECT_DIR [OUTPUT_DIR] [options]
  extract-conversations.py --cleanup OUTPUT_DIR
  extract-conversations.py --topics BRAIN_DIR

If OUTPUT_DIR is omitted, a private temporary directory is created.
The last stdout line is the output directory.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import date, datetime, timezone
from typing import Any, Iterable

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore


MARKER_NAME = ".brainmaxxing-extract"
LOCK_NAME = ".extract.lock"
USER_LIMIT = 3000
ASSISTANT_LIMIT = 800
SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\b(sk-ant-[A-Za-z0-9_\-]{8,}|sk-[A-Za-z0-9]{8,})\b"),
    re.compile(r"\b(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"\b(AKIA[0-9A-Z]{16})\b"),
    re.compile(r"\b(xox[baprs]-[A-Za-z0-9-]{10,})\b"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password)\b\s*[:=]\s*['\"]?[^\s'\"]{8,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*"),
]
SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S | re.I)


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def redact(text: str) -> str:
    redacted = text
    for pattern in SECRET_PATTERNS:
        redacted = pattern.sub("[REDACTED]", redacted)
    return redacted


def strip_system_reminders(text: str) -> str:
    return SYSTEM_REMINDER_RE.sub("", text).strip()


def ensure_private_dir(path: str) -> None:
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


def write_private(path: str, content: str) -> None:
    if os.path.islink(path):
        raise RuntimeError(f"refusing to write through symlink: {path}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
    os.chmod(path, 0o600)


def parse_timestamp(value: Any, tz) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    text = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(tz)


def message_texts(content: Any) -> list[tuple[str, str]]:
    """Return (kind, text) pairs. kind is text or tool."""
    items: list[tuple[str, str]] = []
    if isinstance(content, str):
        items.append(("text", content))
        return items
    if not isinstance(content, list):
        return items
    for part in content:
        if not isinstance(part, dict):
            continue
        part_type = part.get("type")
        if part_type == "text" and isinstance(part.get("text"), str):
            items.append(("text", part["text"]))
        elif part_type == "tool_result":
            status = "error" if part.get("is_error") else "ok"
            items.append(("tool", status))
        elif part_type == "tool_use":
            name = part.get("name") if isinstance(part.get("name"), str) else "tool"
            items.append(("tool", f"called {name}"))
    return items


def clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + " …[truncated]"


class ExtractStats:
    def __init__(self) -> None:
        self.skipped_records = 0
        self.skipped_files = 0
        self.warnings: list[str] = []

    def warn(self, message: str) -> None:
        self.warnings.append(message)
        eprint(f"extract: {message}")


def extract_messages(
    fpath: str,
    stats: ExtractStats,
    tz,
    from_date: date | None,
    to_date: date | None,
    seen_uuids: set[str],
) -> list[dict]:
    messages: list[dict] = []
    try:
        handle = open(fpath, encoding="utf-8")
    except OSError as exc:
        stats.skipped_files += 1
        stats.warn(f"could not read {fpath}: {exc}")
        return messages

    session_id = os.path.splitext(os.path.basename(fpath))[0]
    with handle:
        for line_no, line in enumerate(handle, 1):
            raw = line.strip()
            if not raw:
                continue
            try:
                record = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                stats.skipped_records += 1
                stats.warn(f"{fpath}:{line_no}: invalid JSON")
                continue
            if not isinstance(record, dict):
                stats.skipped_records += 1
                stats.warn(f"{fpath}:{line_no}: record is not an object")
                continue

            if record.get("isSidechain") or record.get("isCompactSummary"):
                continue
            if record.get("isMeta"):
                continue

            uuid = record.get("uuid")
            if isinstance(uuid, str) and uuid:
                if uuid in seen_uuids:
                    continue
                seen_uuids.add(uuid)

            stamp = parse_timestamp(record.get("timestamp"), tz)
            if stamp is not None:
                day = stamp.date()
                if from_date and day < from_date:
                    continue
                if to_date and day > to_date:
                    continue
            elif from_date or to_date:
                # Fall back to file mtime only when the record has no timestamp.
                mtime = datetime.fromtimestamp(os.path.getmtime(fpath), tz).date()
                if from_date and mtime < from_date:
                    continue
                if to_date and mtime > to_date:
                    continue

            msg = record.get("message", {})
            if not isinstance(msg, dict):
                stats.skipped_records += 1
                stats.warn(f"{fpath}:{line_no}: message is not an object")
                continue

            msg_type = record.get("type", "")
            role = None
            if msg_type == "user":
                role = "user"
            elif msg_type == "assistant":
                role = "assistant"
            else:
                continue

            for kind, text in message_texts(msg.get("content", "")):
                if kind == "tool":
                    if role == "user":
                        messages.append(
                            {
                                "role": "tool",
                                "session_id": session_id,
                                "uuid": uuid if isinstance(uuid, str) else None,
                                "timestamp": stamp.isoformat() if stamp else None,
                                "text": f"tool_result:{text}",
                            }
                        )
                    continue

                clean = strip_system_reminders(text)
                if not clean:
                    continue
                if role == "assistant" and not clean:
                    continue
                limit = USER_LIMIT if role == "user" else ASSISTANT_LIMIT
                messages.append(
                    {
                        "role": role,
                        "session_id": session_id,
                        "uuid": uuid if isinstance(uuid, str) else None,
                        "timestamp": stamp.isoformat() if stamp else None,
                        "text": redact(clip(clean, limit)),
                    }
                )
    return messages


def iter_jsonl_files(project_dir: str) -> list[str]:
    files: list[str] = []
    for dirpath, dirnames, filenames in os.walk(project_dir):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if not name.endswith(".jsonl"):
                continue
            path = os.path.join(dirpath, name)
            if os.path.islink(path):
                continue
            files.append(path)
    files.sort()
    return files


def encode_project_path(path: str) -> list[str]:
    absolute = os.path.abspath(path)
    dashed = absolute.replace(os.sep, "-")
    sanitized = re.sub(r"[^A-Za-z0-9]", "-", absolute)
    variants = [dashed, sanitized]
    if not dashed.startswith("-"):
        variants.append("-" + dashed)
    if not sanitized.startswith("-"):
        variants.append("-" + sanitized)
    # Preserve order, drop duplicates.
    seen = set()
    unique = []
    for item in variants:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def locate_project_dir(project_dir: str) -> str | None:
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    root = os.path.join(config, "projects")
    if not os.path.isdir(root):
        return None
    for name in encode_project_path(project_dir):
        candidate = os.path.join(root, name)
        if os.path.isdir(candidate):
            return candidate
    return None


def load_progress(path: str) -> set[str]:
    if not os.path.isfile(path):
        return set()
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return set()
    done = data.get("processed") if isinstance(data, dict) else None
    if isinstance(done, list):
        return {item for item in done if isinstance(item, str)}
    return set()


def save_progress(path: str, processed: Iterable[str]) -> None:
    payload = {"processed": sorted(set(processed))}
    write_private(path, json.dumps(payload, indent=2) + "\n")


def topics_from_brain(brain_dir: str) -> list[str]:
    topics = []
    if not os.path.isdir(brain_dir):
        return topics
    for dirpath, dirnames, filenames in os.walk(brain_dir):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.endswith(".md") and name != "index.md":
                rel = os.path.relpath(os.path.join(dirpath, name), brain_dir).replace(os.sep, "/")
                topics.append(rel[: -len(".md")])
    topics.sort()
    return topics


def create_output_dir(requested: str | None, project_dir: str) -> str:
    if requested:
        output_dir = os.path.abspath(requested)
        if os.path.islink(output_dir):
            raise RuntimeError(f"output directory is a symlink: {output_dir}")
        if os.path.exists(output_dir):
            if not os.path.isdir(output_dir):
                raise RuntimeError(f"output path exists and is not a directory: {output_dir}")
            if os.listdir(output_dir):
                raise RuntimeError(f"output directory is not empty: {output_dir}")
        else:
            ensure_private_dir(output_dir)
        os.chmod(output_dir, 0o700)
    else:
        output_dir = tempfile.mkdtemp(prefix="brainmaxxing-extract-")
        os.chmod(output_dir, 0o700)

    real_out = os.path.realpath(output_dir)
    real_in = os.path.realpath(project_dir)
    if real_out == real_in or real_out.startswith(real_in + os.sep) or real_in.startswith(real_out + os.sep):
        raise RuntimeError("output directory overlaps the conversation directory")

    write_private(os.path.join(output_dir, MARKER_NAME), "brainmaxxing-extract\n")
    return output_dir


def cleanup_output_dir(output_dir: str) -> int:
    output_dir = os.path.abspath(output_dir)
    marker = os.path.join(output_dir, MARKER_NAME)
    if not os.path.isdir(output_dir):
        eprint(f"extract: output directory does not exist: {output_dir}")
        return 1
    if os.path.islink(output_dir) or not os.path.isfile(marker):
        eprint("extract: refusing to clean a directory without the extract marker")
        return 1
    shutil.rmtree(output_dir)
    return 0


class DirLock:
    def __init__(self, output_dir: str) -> None:
        self.path = os.path.join(output_dir, LOCK_NAME)
        self.fd = None

    def __enter__(self) -> "DirLock":
        self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        if fcntl is not None:
            fcntl.flock(self.fd, fcntl.LOCK_EX)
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


def batch_by_size(paths: list[str], batches: int) -> list[list[str]]:
    if not paths:
        return []
    batches = max(1, min(batches, len(paths)))
    sizes = [os.path.getsize(path) if os.path.isfile(path) else 0 for path in paths]
    total = sum(sizes) or len(paths)
    target = total / batches
    groups: list[list[str]] = [[] for _ in range(batches)]
    index = 0
    running = 0
    for path, size in zip(paths, sizes):
        if index < batches - 1 and groups[index] and running >= target:
            index += 1
            running = 0
        groups[index].append(path)
        running += size or 1
    return [group for group in groups if group]


def positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract messages from Claude Code conversation JSONL files.")
    parser.add_argument("project_dir", nargs="?", help="Directory containing .jsonl conversation files")
    parser.add_argument("output_dir", nargs="?", help="Directory to write extracted conversations")
    parser.add_argument("--batches", type=positive_int, default=5, help="Maximum number of batch manifests")
    parser.add_argument("--from", dest="from_date", type=date.fromisoformat, help="Include messages on or after this date")
    parser.add_argument("--to", dest="to_date", type=date.fromisoformat, help="Include messages on or before this date")
    parser.add_argument("--tz", default="UTC", help="Timezone for date filters (default: UTC)")
    parser.add_argument("--min-size", type=int, default=500, help="Minimum file size in bytes (default: 500)")
    parser.add_argument("--locate", action="store_true", help="Print the Claude Code conversation directory")
    parser.add_argument("--cleanup", metavar="OUTPUT_DIR", help="Remove a marked extraction directory")
    parser.add_argument("--topics", metavar="BRAIN_DIR", help="Print a short topic list from the brain vault")
    parser.add_argument("--progress", help="Path to a progress file of already processed session IDs")
    parser.add_argument("--exclude-session", action="append", default=[], help="Session ID to skip")
    parser.add_argument("--incremental", action="store_true", help="Skip sessions already listed in --progress")
    return parser.parse_args(argv)


def resolve_tz(name: str):
    if name.upper() == "UTC":
        return timezone.utc
    if ZoneInfo is None:
        raise RuntimeError("this Python build cannot load named timezones")
    return ZoneInfo(name)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.cleanup:
        return cleanup_output_dir(args.cleanup)

    if args.topics:
        for topic in topics_from_brain(args.topics):
            print(topic)
        return 0

    if args.locate:
        project = args.project_dir or os.getcwd()
        found = locate_project_dir(project)
        if not found:
            eprint("extract: could not find a conversation directory for this project")
            eprint("extract: looked under $CLAUDE_CONFIG_DIR/projects or ~/.claude/projects")
            return 1
        print(found)
        return 0

    if not args.project_dir:
        eprint("extract: project_dir is required")
        return 1

    project_dir = os.path.abspath(args.project_dir)
    if not os.path.isdir(project_dir):
        eprint(f"extract: conversation directory does not exist: {project_dir}")
        return 1

    if args.from_date and args.to_date and args.from_date > args.to_date:
        eprint("extract: --from date is after --to date")
        return 1

    try:
        tz = resolve_tz(args.tz)
    except Exception as exc:
        eprint(f"extract: invalid timezone: {exc}")
        return 1

    try:
        output_dir = create_output_dir(args.output_dir, project_dir)
    except Exception as exc:
        eprint(f"extract: {exc}")
        return 1

    stats = ExtractStats()
    processed_now: list[str] = []
    previously = load_progress(args.progress) if args.progress else set()
    exclude = set(args.exclude_session)

    try:
        with DirLock(output_dir):
            files = []
            for path in iter_jsonl_files(project_dir):
                try:
                    size = os.path.getsize(path)
                except OSError as exc:
                    stats.skipped_files += 1
                    stats.warn(f"could not stat {path}: {exc}")
                    continue
                if size < args.min_size:
                    continue
                session_id = os.path.splitext(os.path.basename(path))[0]
                if session_id in exclude:
                    continue
                if args.incremental and session_id in previously:
                    continue
                files.append(path)

            files.sort(key=lambda path: os.path.getmtime(path), reverse=True)
            eprint(f"Found {len(files)} conversation files")

            extracted: list[str] = []
            seen_uuids: set[str] = set()
            for idx, fpath in enumerate(files):
                session_id = os.path.splitext(os.path.basename(fpath))[0]
                out_path = os.path.join(output_dir, f"{idx:03d}_{session_id}.jsonl")
                try:
                    messages = extract_messages(
                        fpath, stats, tz, args.from_date, args.to_date, seen_uuids
                    )
                except Exception as exc:
                    stats.skipped_files += 1
                    stats.warn(f"failed to extract {fpath}: {exc}")
                    continue
                if not messages:
                    continue
                write_private(out_path, "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in messages))
                extracted.append(os.path.abspath(out_path))
                processed_now.append(session_id)

            eprint(f"Extracted {len(extracted)} conversations with content")

            batch_dir = os.path.join(output_dir, "batches")
            ensure_private_dir(batch_dir)
            groups = batch_by_size(extracted, args.batches)
            manifest_index = os.path.join(output_dir, "batches.json")
            manifest = []
            for batch_no, group in enumerate(groups):
                manifest_path = os.path.join(batch_dir, f"batch_{batch_no}.txt")
                write_private(manifest_path, "\n".join(group) + "\n")
                manifest.append({"batch": batch_no, "path": os.path.abspath(manifest_path), "count": len(group)})
                eprint(f"Batch {batch_no}: {len(group)} conversations")
            write_private(manifest_index, json.dumps(manifest, indent=2) + "\n")
            write_private(
                os.path.join(output_dir, "summary.json"),
                json.dumps(
                    {
                        "conversations": len(extracted),
                        "batches": len(groups),
                        "skipped_records": stats.skipped_records,
                        "skipped_files": stats.skipped_files,
                    },
                    indent=2,
                )
                + "\n",
            )

            if args.progress:
                save_progress(args.progress, previously.union(processed_now))

            if stats.skipped_records or stats.skipped_files:
                eprint(
                    f"extract: skipped {stats.skipped_records} record(s) and {stats.skipped_files} file(s)"
                )
    except Exception as exc:
        eprint(f"extract: {exc}")
        cleanup_output_dir(output_dir)
        return 1

    print(output_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
