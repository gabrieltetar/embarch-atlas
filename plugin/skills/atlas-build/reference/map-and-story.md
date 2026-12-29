# Names, features and the product story

Only when the engineer asks for them, never on a timer or in a hook. You are the LLM; nothing in the CLI calls one.

## Circuit groups and features

`update` already wrote the rule drafts: `boards/<label>/roles.json` (one role per small part) and the `deterministic` groups in
`boards/<label>/groups.json` (sheet first, anchors with their satellites, private nets). They are useful as they are.

1. **Name the groups**, one sheet at a time: `embarch-atlas groups worklist [--board <label>]`, then read
   `groups-worklist.md` (members with their roles, ports, the heads of the anchors' cards, the requirement and
   design lines that name the group's parts or nets). For each group you can name from that evidence, write a short name
   and one sentence of purpose, each with a cite you opened (`sch:<board>` and a page, or a datasheet page). Leave a group
   out rather than guess. Write the answer in the shape the worklist gives and run `embarch-atlas groups ingest <file>`:
   the names land as `llm-unverified`.
2. **Draft the features**, once per product: `embarch-atlas features worklist`, read `features-worklist.md`. Cut the product
   into 5 to 12 top-level features, commons (power tree, MCU core, debug) included, one sub-level at most; give each a
   purpose and a cite, its modules, nodes and requirements, then each group's home and the features it serves. A group you
   cannot place stays out: it is `unassigned`, which is an answer. `embarch-atlas features ingest <file>`.
3. **The engineer confirms**, as a struck list: show one table per sheet (group id, proposed name, purpose, members) and
   one table of features, each row to keep, drop, rename or move. Apply the answers with `declare-group <board> <group>`
   (`--confirm`, `--name`, `--rename`, `--merge`, `--split ... --into`, `--move`, `--home`, `--serves`) and
   `declare-feature <feature>` (`--confirm`, `--new`, `--link`, `--parent`). Never confirm on the engineer's behalf.
4. `embarch-atlas update` loads the result into the stores. It never overwrites what an LLM drafted or the engineer
   confirmed; a group whose members moved says `confirmed-members-changed`.

## The product story and the question round

The story says what the product is for. It runs after the features exist; once confirmed, it is in every later groups and
features worklist (`story` key), so drafts are written toward the core.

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
4. `embarch-atlas update`: the stores hold the answers, and the next round asks only what is still open.
