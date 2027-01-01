#!/usr/bin/env python3
"""C45–C47, C50–C55: snapshot safety and remaining workflow cleanup."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SNAPSHOT = os.path.join(ROOT, ".claude", "skills", "meditate", "scripts", "snapshot.py")


def write(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class SnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="snapshot-test-")
        self.src = os.path.join(self.tmp, "brain")
        os.makedirs(self.src)
        write(os.path.join(self.src, "note.md"), "# Note\nhello\n")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_snapshot(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, SNAPSHOT, *args],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_missing_input_fails(self):
        result = self.run_snapshot(os.path.join(self.tmp, "missing"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not exist", result.stderr)

    def test_private_temp_snapshot_and_cleanup(self):
        result = self.run_snapshot(self.src)
        self.assertEqual(result.returncode, 0, result.stderr)
        path = result.stdout.strip().splitlines()[-1]
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(path)).st_mode & 0o777, 0o700)
        text = read(path)
        self.assertIn("=== note.md ===", text)
        self.assertIn("brainmaxxing-snapshot", text)
        cleanup = self.run_snapshot("--cleanup", path)
        self.assertEqual(cleanup.returncode, 0, cleanup.stderr)
        self.assertFalse(os.path.exists(path))

    def test_refuses_output_inside_input(self):
        result = self.run_snapshot(self.src, os.path.join(self.src, "out.md"))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.src, "out.md")))

    def test_excludes_hidden_and_completed_plans(self):
        write(os.path.join(self.src, ".hidden", "secret.md"), "# Secret\n")
        write(os.path.join(self.src, "plans", "done.md"), "# Done\n\nStatus: completed\n")
        write(os.path.join(self.src, "plans", "active.md"), "# Active\n\nStatus: active\n")
        result = self.run_snapshot(self.src)
        self.assertEqual(result.returncode, 0, result.stderr)
        path = result.stdout.strip().splitlines()[-1]
        text = read(path)
        self.assertNotIn("secret.md", text)
        self.assertNotIn("plans/done.md", text)
        self.assertIn("plans/active.md", text)
        self.run_snapshot("--cleanup", path)

    def test_failed_read_does_not_leave_partial_output(self):
        output = os.path.join(self.tmp, "out.md")
        write(output, "previous\n")
        unread = os.path.join(self.src, "locked.md")
        write(unread, "# Locked\n")
        os.chmod(unread, 0)
        try:
            result = self.run_snapshot(self.src, output)
            if os.access(unread, os.R_OK):
                self.skipTest("running as a user that can still read mode 000 files")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(read(output), "previous\n")
        finally:
            os.chmod(unread, stat.S_IRUSR | stat.S_IWUSR)

    def test_docs_cover_remaining_workflow_items(self):
        review = read(os.path.join(ROOT, ".claude", "skills", "brain-review", "SKILL.md"))
        plan = read(os.path.join(ROOT, ".claude", "skills", "brain-plan", "SKILL.md"))
        brain = read(os.path.join(ROOT, ".claude", "skills", "brain", "SKILL.md"))
        meditate = read(os.path.join(ROOT, ".claude", "skills", "meditate", "SKILL.md"))
        principles = read(os.path.join(ROOT, "brain", "principles.md"))
        claude = read(os.path.join(ROOT, "CLAUDE.md"))
        self.assertIn("git diff --cached --stat", review)
        self.assertIn("Needs revision", review)
        self.assertIn("brain/todos.md", brain)
        self.assertIn("Status", plan)
        self.assertIn("snapshot.py", meditate)
        self.assertNotIn("/tmp/brain-snapshot.md", meditate)
        self.assertIn("When principles conflict", principles)
        self.assertIn("brain/preferences/", claude)
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "brain", "todos.md")))


if __name__ == "__main__":
    unittest.main()
