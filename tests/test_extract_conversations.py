#!/usr/bin/env python3
"""C21, C30–C42, C48: conversation extraction safety and fidelity."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT = os.path.join(ROOT, ".claude", "skills", "ruminate", "scripts", "extract-conversations.py")


def write_jsonl(path: str, records: list[dict]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        # Meet the default min-size without changing extracted content much.
        fh.write(json.dumps({"type": "assistant", "message": {"content": "padding " * 40}}) + "\n")


def run_extract(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, SCRIPT, *args],
        check=False,
        capture_output=True,
        text=True,
    )


def read_jsonl(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            rows.append(json.loads(line))
    return rows


class ExtractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="extract-test-")
        self.proj = os.path.join(self.tmp, "proj[abc]")
        os.makedirs(self.proj)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_dir_fails(self):
        result = run_extract(os.path.join(self.tmp, "missing"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not exist", result.stderr)

    def test_extracts_short_user_corrections_and_redacts_secrets(self):
        write_jsonl(
            os.path.join(self.proj, "sess.jsonl"),
            [
                {"type": "user", "uuid": "u1", "timestamp": "2026-02-13T10:00:00Z", "message": {"content": "别这样"}},
                {
                    "type": "user",
                    "uuid": "u2",
                    "timestamp": "2026-02-13T10:01:00Z",
                    "message": {"content": "token sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAA"},
                },
            ],
        )
        result = run_extract(self.proj, "--min-size", "1", "--batches", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout.strip().splitlines()[-1]
        files = [name for name in os.listdir(out) if name.endswith(".jsonl")]
        self.assertEqual(len(files), 1)
        rows = read_jsonl(os.path.join(out, files[0]))
        texts = [row["text"] for row in rows if row["role"] == "user"]
        self.assertIn("别这样", texts)
        self.assertTrue(any("[REDACTED]" in text for text in texts))
        self.assertFalse(any("sk-ant-" in text for text in texts))
        mode_dir = os.stat(out).st_mode & 0o777
        mode_file = os.stat(os.path.join(out, files[0])).st_mode & 0o777
        self.assertEqual(mode_dir, 0o700)
        self.assertEqual(mode_file, 0o600)
        cleanup = run_extract("--cleanup", out)
        self.assertEqual(cleanup.returncode, 0, cleanup.stderr)
        self.assertFalse(os.path.exists(out))

    def test_skips_compact_summaries_sidechains_and_system_reminders(self):
        write_jsonl(
            os.path.join(self.proj, "sess.jsonl"),
            [
                {"type": "user", "isCompactSummary": True, "message": {"content": "This is a compact summary of the conversation."}},
                {"type": "user", "isSidechain": True, "message": {"content": "You are a subagent doing a long task."}},
                {
                    "type": "user",
                    "message": {"content": "please use tabs\n<system-reminder>secret instruction</system-reminder>"},
                },
            ],
        )
        result = run_extract(self.proj, "--min-size", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout.strip().splitlines()[-1]
        rows = []
        for name in os.listdir(out):
            if name.endswith(".jsonl"):
                rows.extend(read_jsonl(os.path.join(out, name)))
        texts = [row["text"] for row in rows]
        self.assertTrue(any(text == "please use tabs" for text in texts))
        self.assertFalse(any("compact summary" in text for text in texts))
        self.assertFalse(any("subagent" in text for text in texts))
        self.assertFalse(any("system-reminder" in text for text in texts))
        run_extract("--cleanup", out)

    def test_bad_record_does_not_abort(self):
        path = os.path.join(self.proj, "sess.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "user", "message": {"content": "this is a long enough user message to keep"}}) + "\n")
            fh.write("not-json\n")
            fh.write(json.dumps({"type": "user", "message": {"content": [{"type": "text"}]}}) + "\n")
            fh.write(json.dumps({"type": "assistant", "message": {"content": "assistant reply that is long enough to keep here"}}) + "\n")
            fh.write("padding " * 40)
        result = run_extract(self.proj, "--min-size", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipped", result.stderr)
        out = result.stdout.strip().splitlines()[-1]
        run_extract("--cleanup", out)

    def test_brackets_in_path_and_nested_subagent_files(self):
        write_jsonl(
            os.path.join(self.proj, "sess.jsonl"),
            [{"type": "user", "message": {"content": "this is a long enough user message to keep"}}],
        )
        write_jsonl(
            os.path.join(self.proj, "sess", "subagents", "agent.jsonl"),
            [{"type": "user", "message": {"content": "subagent transcript that is long enough"}}],
        )
        result = run_extract(self.proj, "--min-size", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Found 2 conversation files", result.stderr)
        out = result.stdout.strip().splitlines()[-1]
        run_extract("--cleanup", out)

    def test_date_filter_uses_message_timestamp(self):
        write_jsonl(
            os.path.join(self.proj, "sess.jsonl"),
            [
                {
                    "type": "user",
                    "timestamp": "2020-01-01T00:00:00Z",
                    "message": {"content": "this is a long enough user message to keep"},
                }
            ],
        )
        result = run_extract(self.proj, "--min-size", "1", "--from", "2020-01-01", "--to", "2020-01-02")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Extracted 1 conversations", result.stderr)
        out = result.stdout.strip().splitlines()[-1]
        run_extract("--cleanup", out)

    def test_invalid_batches_and_nonempty_output(self):
        write_jsonl(
            os.path.join(self.proj, "sess.jsonl"),
            [{"type": "user", "message": {"content": "this is a long enough user message to keep"}}],
        )
        bad = run_extract(self.proj, "--batches", "0")
        self.assertNotEqual(bad.returncode, 0)
        out = os.path.join(self.tmp, "out")
        os.makedirs(out)
        with open(os.path.join(out, "old.txt"), "w", encoding="utf-8") as fh:
            fh.write("stale")
        nonempty = run_extract(self.proj, out, "--min-size", "1")
        self.assertNotEqual(nonempty.returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(out, "old.txt")))

    def test_cleanup_refuses_unmarked_directory(self):
        victim = os.path.join(self.tmp, "victim")
        os.makedirs(victim)
        with open(os.path.join(victim, "keep.txt"), "w", encoding="utf-8") as fh:
            fh.write("keep")
        result = run_extract("--cleanup", victim)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(victim, "keep.txt")))

    def test_skips_symlink_inputs(self):
        secret = os.path.join(self.tmp, "secret.jsonl")
        write_jsonl(secret, [{"type": "user", "message": {"content": "this is a long enough secret message to keep"}}])
        os.symlink(secret, os.path.join(self.proj, "link.jsonl"))
        result = run_extract(self.proj, "--min-size", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Found 0 conversation files", result.stderr)
        out = result.stdout.strip().splitlines()[-1]
        run_extract("--cleanup", out)

    def test_ruminate_skill_defines_cleanup_and_output_dir(self):
        skill = os.path.join(ROOT, ".claude", "skills", "ruminate", "SKILL.md")
        with open(skill, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("--cleanup", text)
        self.assertIn("summary.json", text)
        self.assertNotIn('rm -rf "$OUT_DIR"', text)
        self.assertIn("JSONL", text)


if __name__ == "__main__":
    unittest.main()
