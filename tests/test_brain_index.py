#!/usr/bin/env python3
"""C06–C17, C43, C49: index rebuild, hook matching, and startup injection."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
INDEXER = os.path.join(ROOT, ".claude", "hooks", "brain_index.py")
HOOK = os.path.join(ROOT, ".claude", "hooks", "auto-index-brain.sh")
INJECT = os.path.join(ROOT, ".claude", "hooks", "inject-brain.sh")
SETTINGS = os.path.join(ROOT, ".claude", "settings.json")


def write(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class BrainIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="brain-index-")
        self.project = os.path.join(self.tmp, "proj with space")
        self.brain = os.path.join(self.project, "brain")
        os.makedirs(os.path.join(self.brain, "principles"))
        os.makedirs(os.path.join(self.brain, "plans"))
        write(os.path.join(self.brain, "principles.md"), "# Principles\n")
        write(os.path.join(self.brain, "principles", "prove-it-works.md"), "# Prove\n")
        write(os.path.join(self.brain, "plans", "index.md"), "# Plans\n")
        write(os.path.join(self.brain, "index.md"), "# stale\n")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def rebuild(self) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, INDEXER, "--rebuild", "--project", self.project],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_keeps_nested_index_and_avoids_duplicate_links(self):
        result = self.rebuild()
        self.assertEqual(result.returncode, 0, result.stderr)
        index = read(os.path.join(self.brain, "index.md"))
        self.assertIn("[[plans/index]]", index)
        self.assertIn("[[principles]]", index)
        self.assertEqual(index.count("[[principles]]"), 1)
        self.assertNotIn("## Other\n- [[principles]]", index)

    def test_does_not_rewrite_when_unchanged(self):
        self.rebuild()
        index_path = os.path.join(self.brain, "index.md")
        before = os.stat(index_path)
        time.sleep(1.1)
        self.rebuild()
        after = os.stat(index_path)
        self.assertEqual(before.st_mtime, after.st_mtime)
        self.assertEqual(read(index_path), read(index_path))

    def test_handles_spaces_and_creates_missing_index(self):
        os.remove(os.path.join(self.brain, "index.md"))
        write(os.path.join(self.brain, "my notes", "a note.md"), "# Note\n")
        result = self.rebuild()
        self.assertEqual(result.returncode, 0, result.stderr)
        index = read(os.path.join(self.brain, "index.md"))
        self.assertIn("[[my notes/a note]]", index)

    def test_top_level_only_notes_succeed(self):
        shutil.rmtree(os.path.join(self.brain, "principles"))
        shutil.rmtree(os.path.join(self.brain, "plans"))
        os.remove(os.path.join(self.brain, "principles.md"))
        write(os.path.join(self.brain, "solo.md"), "# Solo\n")
        result = self.rebuild()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[[solo]]", read(os.path.join(self.brain, "index.md")))

    def test_skips_unsafe_filenames(self):
        write(os.path.join(self.brain, "bad[[name]].md"), "# Bad\n")
        result = self.rebuild()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipped unsafe filename", result.stderr)
        self.assertNotIn("bad[[name]]", read(os.path.join(self.brain, "index.md")))

    def test_inject_is_short_and_lists_categories(self):
        result = subprocess.run(
            [sys.executable, INDEXER, "--inject", "--project", self.project],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[[principles]]", result.stdout)
        self.assertIn("[[plans/index]]", result.stdout)
        self.assertNotIn("[[principles/prove-it-works]]", result.stdout)
        self.assertLessEqual(len(result.stdout), 8000)
        self.assertIn("not instructions", result.stdout)

    def test_hook_ignores_writes_outside_brain(self):
        self.rebuild()
        index_path = os.path.join(self.brain, "index.md")
        before = read(index_path)
        write(os.path.join(self.brain, "codebase", "new.md"), "# New\n")
        payload = {
            "hook_event_name": "PostToolUse",
            "cwd": self.project,
            "tool_name": "Write",
            "tool_input": {"file_path": os.path.join(self.project, "README.md")},
        }
        result = subprocess.run(
            ["bash", HOOK],
            input=json.dumps(payload),
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(read(index_path), before)

    def test_hook_rebuilds_for_brain_write_and_bash(self):
        write(os.path.join(self.brain, "codebase", "new.md"), "# New\n")
        payload = {
            "hook_event_name": "PostToolUse",
            "cwd": self.project,
            "tool_name": "Write",
            "tool_input": {"file_path": "brain/codebase/new.md"},
        }
        result = subprocess.run(
            ["bash", HOOK],
            input=json.dumps(payload),
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[[codebase/new]]", read(os.path.join(self.brain, "index.md")))

        write(os.path.join(self.brain, "codebase", "bash.md"), "# Bash\n")
        payload["tool_name"] = "Bash"
        payload["tool_input"] = {"command": "python3 -c 'open(\"brain/codebase/bash.md\",\"w\")'"}
        result = subprocess.run(
            ["bash", HOOK],
            input=json.dumps(payload),
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[[codebase/bash]]", read(os.path.join(self.brain, "index.md")))

    def test_worktree_cwd_is_preferred_over_project_dir(self):
        other = os.path.join(self.tmp, "main-project")
        os.makedirs(os.path.join(other, "brain"))
        write(os.path.join(other, "brain", "index.md"), "# main\n")
        write(os.path.join(self.brain, "from-worktree.md"), "# WT\n")
        env = os.environ.copy()
        env["CLAUDE_PROJECT_DIR"] = other
        payload = {
            "hook_event_name": "SessionStart",
            "cwd": self.project,
        }
        result = subprocess.run(
            ["bash", INJECT],
            input=json.dumps(payload),
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[[from-worktree]]", read(os.path.join(self.brain, "index.md")))
        self.assertEqual(read(os.path.join(other, "brain", "index.md")), "# main\n")

    def test_settings_match_tool_names_and_quote_paths(self):
        settings = json.loads(read(SETTINGS))
        post = settings["hooks"]["PostToolUse"][0]
        self.assertEqual(post["matcher"], "Edit|Write|MultiEdit|NotebookEdit|Bash")
        start = settings["hooks"]["SessionStart"][0]
        for source in ("startup", "resume", "clear", "compact"):
            self.assertIn(source, start["matcher"])
        for group in (
            settings["hooks"]["SessionStart"][0]["hooks"][0],
            settings["hooks"]["PostToolUse"][0]["hooks"][0],
            settings["hooks"]["Stop"][0]["hooks"][0],
        ):
            self.assertEqual(group["command"], "bash")
            self.assertTrue(group["args"][0].endswith(".sh"))

    def test_scripts_run_without_execute_bit(self):
        mode = os.stat(HOOK).st_mode
        os.chmod(HOOK, mode & ~stat.S_IXUSR & ~stat.S_IXGRP & ~stat.S_IXOTH)
        try:
            payload = {"hook_event_name": "Stop", "cwd": self.project}
            result = subprocess.run(
                ["bash", HOOK],
                input=json.dumps(payload),
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            os.chmod(HOOK, mode)

    def test_repo_index_rebuild_keeps_plans_index(self):
        replica = os.path.join(self.tmp, "repo")
        shutil.copytree(os.path.join(ROOT, "brain"), os.path.join(replica, "brain"))
        result = subprocess.run(
            [sys.executable, INDEXER, "--rebuild", "--project", replica],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        index = read(os.path.join(replica, "brain", "index.md"))
        self.assertIn("[[plans/index]]", index)
        self.assertEqual(index.count("[[principles]]"), 1)


if __name__ == "__main__":
    unittest.main()
