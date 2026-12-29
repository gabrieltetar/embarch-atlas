---
name: atlas-update
description: Brings embarch-atlas up to date after new firmware commits or changed hardware documents - re-translates only what changed, builds a new atlas for the new commit reusing every unchanged translation and verdict, and diffs it against the previous atlas. Run when the engineer asks to update the atlas or when status reports it stale.
argument-hint: "<target> [<commit>, default HEAD]"
---

# atlas-update

Atlases are immutable: an update **builds a new one** and leaves the old one in
place, so two commits can always be compared. Contract: `DESIGN.md` in the
embarch-atlas repo.

Current state:
!`embarch-atlas status 2>&1 | head -40`

## Steps

```
- [ ] 1 what moved  embarch-atlas status: which atlas is current for <target>, what is stale (commit, documents, schematics)
- [ ] 2 documents   if any source changed: embarch-atlas inventory; then /atlas-translate-docs for the changed documents only
                    (per-page hashes: only changed pages go back to the LLM; frozen output of the rest is reused)
- [ ] 3 schematics  if a board PDF changed: embarch-atlas schematic <pdf> --board <label>; diff the netlist; if a connector's nets changed, re-run embarch-atlas interfaces and ASK the engineer to re-confirm the mating rule; record the answer with embarch-atlas declare-interface <board>:<ref> <board>:<ref> --rule <rule> --prov engineer-confirmed --note <source>, never by editing boards/system.json
- [ ] 4 bump        embarch-atlas update <target> <commit>
                    (build, join, RM worklist, second-look queue, diff). It stops while a translation is behind
                    its source (a doc not re-prepped, frozen units on changed pages, a netlist from an older PDF),
                    or before building while a west project is not at the manifest's revision (`west update`),
                    naming each; documents with no distillation are listed, not blocking. Exit 3: another bump
                    (the hook's, see `embarch-atlas status`) holds the bump lock; wait for it, do not force
- [ ] 5 RM          if it reports RM units to distil: /atlas-translate-docs rm-worklist <atlas>, then update again
- [ ] 6 2nd look    the batches it wrote hold only the diff (new or changed facts): one blind subagent per batch,
                    exactly as atlas-build step 5 (prompt, compare, record), then embarch-atlas join <atlas>.
                    After a plain build instead of update: embarch-atlas second-look queue <atlas> --diff-from <previous>
                    The backlog update leaves alone: embarch-atlas second-look queue <atlas> --used embarch/atlas/usage.jsonl --top <N>
                    batches the unverified facts sessions' answers actually returned, most used first
- [ ] 6b map        the join re-derived the rule drafts in boards/<label>/groups.json and kept every LLM-drafted and
                    confirmed group; report each group `confirmed-members-changed` (a new part joined it, or a member
                    is `missing`) and ask the engineer to re-confirm it (`declare-group <board> <group> --confirm`).
                    New rule drafts get names only on request, as atlas-build step 6b; `group`, `feature` and the
                    info-level coverage checks (part-not-grouped, group-unassigned, ...) say what is left
- [ ] 6c story      the join refreshed organize.json and changes.json; `embarch-atlas story ask` prints the questions the
                    new build reopened or raised (a changed cited page, a hop that vanished, a new orphan); relay them
                    as atlas-build step 6c, never answer them; `embarch-atlas q near --changed` lists what changed since
                    the previous atlas, core first. When changes.json renames an activity that has a claim,
                    `embarch-atlas activity follow` moves the claim to the new id (the old one stays an alias)
- [ ] 6d issues     when the engineer exported hardware issues into the sources folder: draft one record per issue in
                    an answer file (`id` issue:<key>, `title`, `board`, `source {file, key}`, `kind` electrical or
                    mechanical, silkscreen, layout, process; `subject` the parts, pads or declared nets it names,
                    `prov: llm-unverified`, `status: proposed`), then `embarch-atlas issues ingest <file>`. Ingest refuses
                    a subject the netlist does not hold; never invent a refdes. The next join marks each issue caught or
                    open, and an open electrical one is an `issue-not-caught` row: found by an engineer, not by the atlas
- [ ] 6e reworks    for every exported issue or bring-up note that names a part: draft one rework in an answer file
                    (`id` rw:<board>:<slug>, `name`, `base` the revision, `ops` from cut, wire, fit, dnp, swap, value,
                    note, each with `expect` its pre-state; `issues`, `cites`), then `embarch-atlas rework ingest <file>`.
                    Drafts are `proposed` and silence nothing. A second schematic PDF of a board: `rework draft
                    --from-pdf <file> --board <b> --out <file>` prints the question (rework, revision or variant): relay
                    it, never answer it. Ingest refuses a ref, pin or net the revision lacks and an `expect` that does
                    not hold; never invent one. Only the engineer runs `declare-rework <id> --confirm --basis`
- [ ] 7 report      diff-from-<previous>.md in the new atlas: what changed in firmware (pins, DT, drivers), in the
                    documents, in the board; new and resolved mismatch candidates; the backlog it did not batch
```

## Rules

- Never edit an existing atlas. Never delete one unless the engineer asks.
- A document revision that supersedes another keeps the old distillation in place,
  marked superseded in the manifest. Facts keyed by native names survive page
  moves, and their citations are re-derived.
- If nothing moved, say so and stop: no rebuild.
- Never confirm a group or feature for the engineer, and never edit `groups.json` or `features.json` by hand:
  `declare-group`, `declare-feature` and the two `ingest` verbs are the only writers besides the join.
- Never answer a story question for the engineer, and never edit `story.json` by hand: `story ingest`, `story answer`,
  `story confirm` and `declare-story` are its only writers; a join never touches it.
