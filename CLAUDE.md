# Brain

The `brain/` directory is an Obsidian vault — persistent memory across sessions.

Skills live in `.claude/skills/` so Claude Code can load them. Invoke `/brain`, `/reflect`, `/ruminate`, `/meditate`, `/brain-plan`, or `/brain-review`. The planning and review skills are named `brain-plan` and `brain-review` so they do not collide with the built-in `/plan` and `/review` commands.

- **Read first.** Read brain files relevant to your task before acting.
- **Write** after mistakes, corrections, or notable codebase learnings.
- **Structure:** One topic per file. Directories with `[[wikilink]]` indexes — no inlined content.
- **Maintain:** Delete outdated notes and stale artifacts.
- **Index:** Do not hand-edit `brain/index.md`. Rebuild it with `python3 "${CLAUDE_PROJECT_DIR}/.claude/hooks/brain_index.py" --rebuild`.
