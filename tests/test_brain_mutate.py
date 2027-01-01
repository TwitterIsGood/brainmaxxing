#!/usr/bin/env python3
"""C18–C20, C23, C28, C29, C44: backup, archive, hashes, and approval docs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MUTATE = os.path.join(ROOT, ".claude", "hooks", "brain_mutate.py")


def write(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class BrainMutateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="brain-mutate-")
        self.project = os.path.join(self.tmp, "proj")
        os.makedirs(os.path.join(self.project, "brain", "codebase"))
        write(os.path.join(self.project, "brain", "codebase", "keep.md"), "# Keep\n\nSee [[codebase/gone]]\n")
        write(os.path.join(self.project, "brain", "codebase", "gone.md"), "# Gone\n")
        write(os.path.join(self.project, "CLAUDE.md"), "# Brain\n")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_mutate(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, MUTATE, "--project", self.project, *args],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_backup_copies_files_privately(self):
        result = self.run_mutate("backup", "brain/codebase/gone.md", "CLAUDE.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        dest = result.stdout.strip()
        self.assertTrue(os.path.isfile(os.path.join(dest, "brain", "codebase", "gone.md")))
        self.assertTrue(os.path.isfile(os.path.join(dest, "CLAUDE.md")))
        mode = os.stat(dest).st_mode & 0o777
        self.assertEqual(mode, 0o700)

    def test_archive_moves_instead_of_deleting(self):
        result = self.run_mutate("archive", "brain/codebase/gone.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.project, "brain", "codebase", "gone.md")))
        dest = result.stdout.strip()
        self.assertTrue(os.path.isfile(os.path.join(dest, "codebase", "gone.md")))

    def test_hash_verify_detects_concurrent_change(self):
        manifest = os.path.join(self.project, "brain", ".hashes.json")
        result = self.run_mutate("hashes", "brain", "--output", manifest)
        self.assertEqual(result.returncode, 0, result.stderr)
        write(os.path.join(self.project, "brain", "codebase", "keep.md"), "# Changed\n")
        verify = self.run_mutate("verify", manifest)
        self.assertEqual(verify.returncode, 2)
        self.assertIn("stop and re-review", verify.stderr)

    def test_check_links_reports_broken_targets(self):
        self.run_mutate("archive", "brain/codebase/gone.md")
        result = self.run_mutate("check-links")
        self.assertEqual(result.returncode, 1)
        self.assertIn("[[codebase/gone]]", result.stderr)

    def test_skills_require_approval_and_provenance(self):
        brain = read(os.path.join(ROOT, ".claude", "skills", "brain", "SKILL.md"))
        reflect = read(os.path.join(ROOT, ".claude", "skills", "reflect", "SKILL.md"))
        meditate = read(os.path.join(ROOT, ".claude", "skills", "meditate", "SKILL.md"))
        ruminate = read(os.path.join(ROOT, ".claude", "skills", "ruminate", "SKILL.md"))
        plan = read(os.path.join(ROOT, ".claude", "skills", "brain-plan", "SKILL.md"))
        review = read(os.path.join(ROOT, ".claude", "skills", "brain-review", "SKILL.md"))
        principle = read(os.path.join(ROOT, "brain", "principles", "never-block-on-the-human.md"))
        self.assertIn("Wait for approval", reflect)
        self.assertIn("disable-model-invocation: true", reflect)
        self.assertIn("disable-model-invocation: true", meditate)
        self.assertIn("disable-model-invocation: true", ruminate)
        self.assertNotIn("Apply all changes directly", meditate)
        self.assertIn("brain_mutate.py", brain)
        self.assertIn("Source:", brain)
        self.assertIn("brain/rejected.md", brain)
        self.assertNotIn("find-skills", plan)
        self.assertNotIn("install it", plan)
        self.assertIn("Do not invoke `reflect`", review)
        self.assertIn("skill approval rules beat this principle", principle)
        agent = read(os.path.join(ROOT, ".claude", "agents", "brain-auditor.md"))
        self.assertIn("tools: Read, Grep, Glob", agent)


if __name__ == "__main__":
    unittest.main()
