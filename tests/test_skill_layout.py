#!/usr/bin/env python3
"""C01–C05: skills live where Claude Code loads them, and removed tools are gone."""

from __future__ import annotations

import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SKILLS = os.path.join(ROOT, ".claude", "skills")
EXPECTED = {
    "brain": "brain",
    "reflect": "reflect",
    "ruminate": "ruminate",
    "meditate": "meditate",
    "brain-plan": "brain-plan",
    "brain-review": "brain-review",
}


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def frontmatter_name(text: str) -> str:
    match = re.search(r"^name:\s*(\S+)\s*$", text, re.M)
    if not match:
        raise AssertionError("missing name in frontmatter")
    return match.group(1)


class SkillLayoutTests(unittest.TestCase):
    def test_skills_live_under_claude_skills(self):
        self.assertFalse(os.path.isdir(os.path.join(ROOT, ".agents", "skills")))
        for dirname, expected_name in EXPECTED.items():
            skill_md = os.path.join(SKILLS, dirname, "SKILL.md")
            self.assertTrue(os.path.isfile(skill_md), skill_md)
            self.assertEqual(frontmatter_name(read(skill_md)), expected_name)

    def test_plan_and_review_do_not_use_builtin_names(self):
        names = []
        for dirname in os.listdir(SKILLS):
            skill_md = os.path.join(SKILLS, dirname, "SKILL.md")
            if os.path.isfile(skill_md):
                names.append(frontmatter_name(read(skill_md)))
        self.assertNotIn("plan", names)
        self.assertNotIn("review", names)

    def test_ruminate_uses_agent_not_teamcreate(self):
        text = read(os.path.join(SKILLS, "ruminate", "SKILL.md"))
        self.assertNotIn("TeamCreate", text)
        self.assertIn("Agent", text)

    def test_plan_and_review_do_not_require_task_tools(self):
        for dirname in ("brain-plan", "brain-review"):
            text = read(os.path.join(SKILLS, dirname, "SKILL.md"))
            self.assertNotIn("TaskCreate", text)
            self.assertNotIn("AskUserQuestion", text)
            self.assertIn("optional", text.lower())
            self.assertIn("Unattended", text)

    def test_script_paths_use_claude_dir_variables(self):
        ruminate = read(os.path.join(SKILLS, "ruminate", "SKILL.md"))
        meditate = read(os.path.join(SKILLS, "meditate", "SKILL.md"))
        self.assertIn("${CLAUDE_SKILL_DIR}", ruminate)
        self.assertIn("${CLAUDE_PROJECT_DIR}", ruminate)
        self.assertIn("${CLAUDE_SKILL_DIR}", meditate)
        self.assertIn("${CLAUDE_PROJECT_DIR}", meditate)
        self.assertNotIn(".agents/skills/", ruminate)
        self.assertNotIn(".agents/skills/", meditate)

    def test_claude_md_documents_skill_location(self):
        text = read(os.path.join(ROOT, "CLAUDE.md"))
        self.assertIn(".claude/skills/", text)
        self.assertIn("brain-plan", text)
        self.assertIn("brain-review", text)


if __name__ == "__main__":
    unittest.main()
