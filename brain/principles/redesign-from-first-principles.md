# Redesign From First Principles

When integrating a change that the current design cannot carry cleanly, don't bolt it on. Redesign as if the change had been a foundational assumption from the start. The result should be the most elegant solution that would have emerged if we'd known about this requirement on day one. This does not apply to local bug fixes or changes with one viable approach.

- Read all affected files and understand the current design holistically
- Ask: "if we were writing this from scratch with this new requirement, what would we build?"
- Propagate the change through every reference — types, docs, examples, rationale sections
- The redesign should be thought of holistically but delivered incrementally

This is the method for preserving option value when integrating changes into an existing design.
