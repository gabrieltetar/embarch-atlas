---
name: atlas-build
description: Builds an embarch-atlas for one firmware target at one git commit - its own worktree and build, the pin/net map, the mismatch report and MAP.md - joined to the translated hardware documents, then runs the second, independent look on the facts that atlas uses. Run when the engineer asks for an atlas of a given commit, usually HEAD.
argument-hint: "<target> [<commit>, default HEAD]"
---

# atlas-build

An atlas is pinned to **one target + one firmware commit** and never edited
afterwards. A later commit gets a new atlas (`/atlas-update`). Contract:
`DESIGN.md` in the embarch-atlas repo.

**Hard rules:**
- The engineer's working tree, branch, index and `embarch/build/` dirs are never
  touched. The build runs in a git worktree under `embarch/atlas/.work/`, and
  `git worktree add/remove` there is the only git write allowed.
- No flashing, no hardware. Never fetch anything.
- Mismatches are **candidates** for the engineer, never facts. Say which source
  each side comes from.

Current state:
!`embarch-atlas status 2>&1 | head -40`

## Steps

```
- [ ] 1 preflight  atlas.toml has the target; inventory is fresh (else run /atlas-translate-docs first); boards/<label>/netlist.json exists for the target's schematic_boards
- [ ] 2 build      embarch-atlas build <target> <commit>        (minutes; fails loudly if the build did not come from the worktree; a target with `no_board = true` skips the west build, see below)
- [ ] 3 join       embarch-atlas join <atlas>                   (dt.json, in_use.json, pins, checks, mismatches, MAP.md)
- [ ] 4 RM         embarch-atlas mcu rm-sections <atlas>; if the worklist has sections with no frozen distillation, run /atlas-translate-docs rm-worklist <atlas>
- [ ] 5 2nd look   queue --top N, one blind subagent per batch (prompt), compare, record (below)
- [ ] 6 re-join    embarch-atlas join <atlas>                   (so the report reflects the second look)
- [ ] 6b map       on request: name groups and draft features in this session, the engineer confirms (below)
- [ ] 7 report     lead with the checks that passed, then candidates by class; the atlas id; stale inputs; open questions
```

## A target with no Zephyr board yet

When the PCB's board files are still being written, the target says so in `atlas.toml`
(`no_board = true`, with no `board`; `build --no-board` states it for one run). A forgotten
`board` is still an error, so never set `no_board` to get past one. `build` then writes an atlas
whose stamp says there is no build and why, with no worktree and no west build; step 3 joins
from the schematic and the datasheets, step 4 (RM worklist) has nothing to read and is skipped.
`status` and `MAP.md` list what is absent and what is reduced; say so in the step 7 report and
do not ask that atlas for `config`, `dt_node`, `footprint` or `stacks`. Once the target has a
board, set it, drop `no_board`, and `build` supersedes the atlas.

## Step 5: the second look

```
embarch-atlas second-look queue <atlas> --top <N>      # ranked; groups the N most important items into page batches
embarch-atlas second-look prompt <atlas> <batch#>      # the blind reader's instructions for one batch
embarch-atlas second-look compare <atlas> readings.jsonl -o verdicts.jsonl
embarch-atlas second-look record <atlas> verdicts.jsonl
```

The queue lists facts this atlas **uses** that need an independent look, ranked: straps and
pins the join reads first, then figure-only and `llm-unverified` facts, units printed once
per row group, quirks and conflicts (the PRD's too), register semantics, condition-bearing
limits. Items with a frozen
verdict for the same content hash are skipped, so each round only pays for new facts. Pick
`N` from the budget: one batch is one set of pages, about 1.5K tokens a page to view.

For each batch, spawn a **fresh subagent** (Agent tool) and give it exactly the output of
`second-look prompt`: the PDF, the pages and what to extract, **never the first-pass
values**. Collect its JSON Lines into `readings.jsonl`. **The verdict is not yours to
make**: `second-look compare` decides it deterministically (numbers equal, same unit,
same strap address, same bits; for quirks, rules and conflicts the reader's
supports/contradicts):

- `confirmed`: the record becomes `llm-verified` evidence (or stays `deterministic+crosschecked`).
  An LLM `conflict` record is held at `llm-unverified` by `doc check` until this verdict, and
  `record` runs `doc check` again on its document so it becomes `llm-verified`;
- `conflict`: both readings are kept, and the fact appears in the mismatch report as a
  document-reading conflict;
- `unresolved`: the reader could not find it; the record stays `llm-unverified`.

Batch independent pages in parallel subagents; do not show one reader another's output.

## Step 6b: circuit groups and features (on demand)

`join` already wrote the rule drafts: `boards/<label>/roles.json` (one role per small part), the `deterministic`
groups in `boards/<label>/groups.json` (sheet first, anchors with their satellites, private nets) and the chain to
firmware in the atlas's `chain.json`. They are drawn dotted and are useful as they are. The two LLM reads below run only
when the engineer asks for names or features, never on a timer or in a hook. You are the LLM; nothing in the CLI calls one.

1. **Name the groups**, one sheet at a time: `embarch-atlas groups worklist [--board <label>]`, then read
   `groups-worklist.md` (members with their roles, ports, the chain, the heads of the anchors' cards, the requirement and
   design lines that name the group's parts or nets). For each group you can name from that evidence, write a short name
   and one sentence of purpose, each with a cite you opened (`sch:<board>` and a page, or a datasheet page). Leave a group
   out rather than guess. Write the answer in the shape the worklist gives and run `embarch-atlas groups ingest <file>`:
   the names land as `llm-unverified`, drawn dashed and tagged "proposed".
2. **Draft the features**, once per product: `embarch-atlas features worklist`, read `features-worklist.md`
   (requirements, design headings, modules, devicetree labels, each group with what its chain reaches). Cut the product
   into 5 to 12 top-level features, commons (power tree, MCU core, debug) included, one sub-level at most; give each a
   purpose and a cite, its modules, nodes and requirements, then each group's home and the features it serves. A group you
   cannot place stays out: it is `unassigned`, which is an answer. `embarch-atlas features ingest <file>`.
3. **The engineer confirms**, as a struck list: show one table per sheet (group id, proposed name, purpose, members) and
   one table of features, each row with ✓ / ✕ / rename / move. Apply the answers with `declare-group <board> <group>`
   (`--confirm`, `--name`, `--rename`, `--merge`, `--split ... --into`, `--move`, `--home`, `--serves`) and
   `declare-feature <feature>` (`--confirm`, `--new`, `--link`, `--parent`). Never confirm on the engineer's behalf.
4. `embarch-atlas join <atlas>` again, so the checks, `MAP.md` and `graph.json` show the result. A rebuild never
   overwrites what an LLM drafted or the engineer confirmed; a group whose members moved says `confirmed-members-changed`.

## Step 6c: the product story and the question round (on demand)

The story says what the product is for, so the map can put the core at the centre. It runs after the features exist, and
only when the engineer asks; once confirmed, it is in every later groups and features worklist (`story` key), so drafts
are written toward the core.

1. **Draft the story**: `embarch-atlas story worklist`, read `story-worklist.md` (the eight tier tests in order, every
   top-level feature with its groups, peripherals and rule hints, the requirements, the stages the atlas can resolve).
   Write one purpose sentence, what enters and leaves, each chain from the physical world to an output (stages in order,
   `made_at`: the stage after which the result only travels, and the pivot where it crosses the MCU), and a tier per
   top-level feature by walking the tests in order. Every claim needs a cite you opened; a claim you cannot cite stays out
   and becomes a question. Never draft `dormant`, and give a `rejects` cite when you go past a rule hint.
   `embarch-atlas story ingest <file>`; read its `refused` and `gaps` lines.
2. **Ask the round**: `embarch-atlas story ask` prints at most seven questions, ranked, each with its options and the
   recommendation first. Put them to the engineer through the session's question prompt, four at a time, the options as
   given, "I don't know yet" always offered. **You relay a question; you never answer one**, not even from what you read in
   the code: write that reading into the story as a cited draft instead.
3. **Record the answers exactly as the engineer gave them**: `embarch-atlas story answer Q1=2 Q3="a sentence"`. A split
   option prints commands and applies nothing: show them to the engineer. `story answer --undo <question id>` takes an
   answer back. `embarch-atlas story confirm` confirms the remaining drafts when the engineer says so, never on their behalf.
4. `embarch-atlas join <atlas>`: the floor is laid around the MCU's origin once a feature is core, and the next round
   asks only what is still open.

## Step 7: what the engineer sees

`checks.md` first: how many checks ran and passed, per class. Then the candidates,
ranked, with evidence and "what would settle it". Expected ones (SWD, NRST,
test-point-only nets) are folded into counts. End with the questions only the
engineer can answer: mating rules, rework, which build is the reference.
