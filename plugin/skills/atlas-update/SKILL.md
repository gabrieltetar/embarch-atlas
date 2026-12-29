---
name: atlas-update
description: Brings a project's hardware atlas up to date after a changed document, schematic, translator or firmware build - a script redoes everything it can, and only the pages whose content changed go to an LLM. Run when the engineer asks to update the atlas, adds or replaces a document, or when an answer reads stale.
argument-hint: "[<sources folder>]"
---

# atlas-update

Contract: `DESIGN.md` in the embarch-atlas repo. No atlas yet: `/atlas-build`.

1. **Run** `embarch-atlas update`. No LLM: it translates again each board whose drawing or translator changed, carries over every
   record whose pages say the same, loads the held builds again, and prints what changed, the questions and the cost.
   Exit 3: another update is running; wait for it. Exit 1: a step failed and is named; the others were done.
2. **Tell the engineer** the lines that need them:
   - a board *not translated again*: its PDF is gone, and a pad may be on the wrong net. Ask for the file.
   - *to confirm again*: a rework or a second look rested on something that moved.
   - *from the new drawing*: the file under a board changed. If it is a new board revision, put the old file back and use
     `embarch-atlas schematic <new pdf> --board <label> --rev <rev>`.
   - a build that is gone or not covered: build with the EmbArch build tool. The atlas never builds a tree with edits.
3. **Pages listed**: say how many and what they cost, then `/atlas-translate-docs`. None: say so, and read nothing.
4. **Second look** when it lists facts: as in `/atlas-build`. Then `update` again.
5. **Report** what changed, what is still open, and the seconds, pages and tokens.

Exported hardware issues or bring-up notes: `reference/issues-and-reworks.md`. When a group reads `confirmed-members-changed`, or
`embarch-atlas story ask` prints a question, relay it: never answer a story question, and never confirm for the engineer.
Never edit what the atlas generated; the `declare-*`, `ingest` and `answer` verbs are the writers.
