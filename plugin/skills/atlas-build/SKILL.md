---
name: atlas-build
description: Makes a project's hardware atlas from nothing - a script reads the schematics, documents, SVD and firmware builds, an LLM reads only the pages the script lists, and a blind second look settles what two sources disagree on. Run when the project has no atlas yet, when the engineer asks to build one, or for the atlas of a commit nobody built.
argument-hint: "[<sources folder>] | <commit>"
---

# atlas-build

One atlas covers a project and all its commits. Making it and keeping it current are the same command, `embarch-atlas update`;
this skill is its first run. Contract: `DESIGN.md` in the embarch-atlas repo.

**Rules**
- Never fetch a document. A missing one is a question for the engineer.
- Never touch the engineer's tree, index or build folders. No flashing, no hardware.
- A finding is a candidate, never a fact: say which source each side comes from.
- Relay the engineer's questions; never answer one for them, and never confirm anything on their behalf.

## Steps

1. **Run it**: `embarch-atlas update --fw <repo> --sources <folder>`. It writes `atlas.toml` if there is none, and ends with
   questions, the pages an LLM has to read, and their cost.
2. **Ask** the engineer what it lists under "for the engineer", put the answers in `atlas.toml` (`[mcu]`, `[[boards]]`,
   `[[targets]]`) or through the verb it names, and run `update` again, until only questions they cannot answer yet are left.
   Which connectors mate is recorded with `declare-interface <board>:<ref> <board>:<ref> --rule <rule> --prov engineer-confirmed
   --note <source>`, a part's document with `missing --confirm`, `--reject` or `--answer`.
3. **Say the cost** (pages, tokens) before any LLM reads, then run `/atlas-translate-docs`.
4. **Firmware**: every build made with the EmbArch build tool is loaded by itself. A commit nobody built:
   `embarch-atlas states build <commit>`, only when the engineer asks about it. Never build a tree with edits for the atlas.
   A project with no build yet has a store of its hardware alone. After the first build run `update` again: the reference
   manual's sections follow the peripherals in use.
5. **Second look** (below), then `update` once more.
6. **Report**: what the stores hold (`embarch-atlas states check`), findings by class, what failed, the open questions, and
   the seconds, pages and tokens it took.

Names for circuit groups, features and the product story only on request: `reference/map-and-story.md`.

## The second look

`update` writes `second-look/` in the atlas folder: the pads whose net the PDF and its drawing disagree on, and the conflicts
between documents nobody settled. Batches count from 0.

```
embarch-atlas second-look prompt  <atlas dir>/second-look <batch>
embarch-atlas second-look compare <atlas dir>/second-look readings.jsonl -o verdicts.jsonl
embarch-atlas second-look record  <atlas dir>/second-look verdicts.jsonl
```

Give each batch to a **fresh subagent**, with exactly what `prompt` prints: never the first reading, the nets in question or
another reader's output. Put their JSON Lines in `readings.jsonl`. `compare` decides the verdict, not you. A fact it does not
confirm stays `proposed`: report it, do not ask a second time.
