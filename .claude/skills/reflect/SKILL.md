---
name: reflect
description: >-
  Reflect on the conversation and update the brain. Use when wrapping up, after mistakes
  or corrections, or when significant codebase knowledge was gained. Triggers: "reflect",
  "remember this".
disable-model-invocation: true
---

# Reflect

Review the conversation and persist learnings — to `brain/`, to skill files, or as structural enforcement.

Follow the approval, backup, provenance, and write standards in the `brain` skill. Priority: the user's current instruction, then this skill's approval rules, then general principles.

## Process

1. **Read `brain/index.md` and `brain/rejected.md`** to understand what notes already exist and which topics were rejected
2. **Scan the conversation** for:
   - Mistakes made and corrections received
   - User preferences and workflow patterns. Store durable preferences in `brain/preferences/`. Do not store one-off task instructions as preferences.
   - Codebase knowledge gained (architecture, gotchas, patterns)
   - Tool/library quirks discovered
   - Decisions made and their rationale
   - Friction in skill execution, orchestration, or delegation
   - Repeated manual steps that could be automated or encoded
3. **Skip** anything trivial, already captured, or listed in `brain/rejected.md` without new evidence
4. **Present a complete proposal** of every write, skill change, and structural change. Wait for approval.
5. **Route each approved learning** to the right destination (see Routing below)
6. If any brain files were added or removed, run `python3 "${CLAUDE_PROJECT_DIR}/.claude/hooks/brain_index.py" --rebuild`

A single explicit user correction may be proposed. If the user already said "remember this" about a specific item, that counts as approval for that item only.

Do not treat your own earlier summaries as independent evidence.

## Routing

Not everything belongs in the brain. Route each learning to where it will have the most impact.

### Structural enforcement check

Before routing a learning to `brain/`, ask: can this be a lint rule, script, metadata flag, or runtime check? If yes, propose encoding it structurally and skip the brain note. See `brain/principles/encode-lessons-in-structure.md`. Changing a skill, hook, or lint rule still needs approval.

### Brain files (`brain/`)

Codebase knowledge, principles, gotchas — anything that informs future sessions. This is the default destination. Use the `brain` skill for writing conventions.

- One topic per file. File name = topic slug.
- Group in directories with index files using `[[wikilinks]]`.
- No inlined content in index files.
- Include source, date, scope, and status on every new note.
- Durable user preferences go in `brain/preferences/`.

### Skill improvements (`.claude/skills/<skill>/`)

If a learning is about how a specific skill works — its process, prompts, or edge cases — propose a skill update. Do not apply it until the user approves. Do not weaken this skill's approval rules.

### Backlog items

Follow-up work that can't be done during reflection — bugs, non-trivial rewrites, tooling gaps. Add it to `brain/todos.md`, or to the project's issue tracker if one exists.

## Summary

```
## Reflect Summary
- Brain: [files created/updated, one-line each]
- Skills: [skill files modified, one-line each]
- Structural: [rules/scripts/checks added]
- Todos: [follow-up items filed]
- Rejected: [topics recorded in brain/rejected.md]
```
