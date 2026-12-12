---
name: atlas-use
description: How to answer a hardware question in a firmware repo that has an embarch-atlas (an `embarch/atlas/MAP.md` exists in this repo or, from a git worktree, in its main clone; if it is the "No hardware atlas is built yet" placeholder, there is no atlas yet) - which pin, net, part, register, limit, timing or quirk; what the schematic, a datasheet or the MCU reference manual says; whether the devicetree or a driver agrees with the hardware. Use before writing or reviewing a driver, a devicetree node or board code, and whenever a question depends on the hardware.
---

# Using the hardware atlas

The atlas holds the project's schematics, datasheets, MCU reference manual and PRD,
distilled, page-cited and joined to one firmware build. Read it; do not read the
PDFs whole, and never answer a hardware question from memory.

## In a git worktree

A worktree does not carry the atlas (git-excluded), so `embarch/atlas/` is missing here and
the MAP is not auto-loaded. That is not "no atlas": the main clone has it. Find it with
`git rev-parse --path-format=absolute --git-common-dir` (strip the trailing `/.git`) and `Read`
`<main clone>/embarch/atlas/MAP.md`; use that folder wherever this skill says `embarch/atlas/`.
The `embarch-atlas` CLI and MCP server already resolve it from a worktree, so `find_text` and
the other queries need no `--atlas-dir`. Never fall back to reading a PDF with an inline script.

## The protocol: MAP → card → section → page

1. **MAP** (`embarch/atlas/MAP.md`, usually already in context). It names the atlas
   (target + commit), the parts on the board with their doc ids and card paths, the
   documents tied to no part (standards, specifications, the PRD), the MCU and the
   peripherals in use, the boards and their interfaces, and where the pin map and the
   mismatch report are. If its first lines say it is **stale** (HEAD moved past the
   atlas's commit), say so in your answer and suggest `/atlas-update`; when the line says a
   bump to HEAD is running, say the atlas is being bumped instead, and when it says the bump
   stopped or failed, quote its reason (the fix it names, e.g. `west update`).
   **If its first line is `# No hardware atlas is built yet`, there is no atlas**: no
   cards, no pins, no facts. Say so, name the next steps (`/atlas-translate-docs`, then
   `/atlas-build`), do not answer the hardware question from memory, and **stop** - do
   not go on to step 2 or look for cards.
2. **Card** (`docs/<doc_id>/card.md`, ≤ 1.5K tokens). The part's role, key limits,
   register summary, the **quirks**, and a section index. A standard's card lists the
   sections distilled; for any other section read `toc.md` and the pages, cite them, and
   suggest `/atlas-translate-docs standard <doc_id> <section>` when the answer depended on it.
3. **Section** (`docs/<doc_id>/s/<secid>.md`). Tables follow one condition per row with
   the symbol and unit repeated, so `grep` returns whole rows. `docs/<doc_id>/facts.txt`
   has one fact per line (`<id> key=value; ...; cite=<doc> p<N>; prov=<class>`):
   `grep -r <symbol> embarch/atlas/docs/*/facts.txt` finds a fact across every part.
4. **Page**. To verify, or when a section is missing, `Read` the PDF with `pages=<N>`
   (about 1.5K tokens a page). The PDF is under the project's sources dir named in
   `docs/<doc_id>/doc.json`.

Board wiring is not in the datasheet docs. It is in `atlases/<id>/pins.md` (every MCU
pin → net → far-end part pin → DT node → driver) and `boards/<label>/nets.md`,
`parts.md`. Keys are board-qualified (`B:U3-12`, net `A:VBUS`).

A lookup that is longer than its budget ends with `… truncated: call again with offset=N`.
Call the same tool again with the same arguments and `offset=N` (`--offset N` on the `q` verb):
every lookup takes it, and you get the rest of the body, not a repeat. Repeat until no
truncation line remains; do not fall back to reading files by hand.

## Rules

- **Cite every hardware fact** as `<doc_id> p<N>` (or `<board>:<ref>` for wiring).
  If you cannot cite it, say you do not know.
- **Respect provenance.** `prov=llm-unverified` or `src=figure` facts are leads, not
  truth: check the page before relying on one. `deterministic` and `llm-verified` facts
  can be used directly.
- **An answer's label is its weakest fact.** When you label an answer with a provenance, use
  the weakest provenance the atlas printed for the facts the answer uses (`prov=` on a fact
  or derived line, `weakest:` in a walk footer, `(proposed, llm-unverified)` on a group),
  weakest first: `proposed` and `llm-unverified`, then `llm-verified`, then `deterministic`,
  then `engineer-declared`. A fact you used but no lookup printed has no provenance yet.
- **Unchecked is never verified.** An answer that rests on a fact you did not look up, or
  did not check (a strap level you did not trace, a net you did not follow, a page you did
  not read), is labelled `llm-unverified`, never `llm-verified`, `deterministic` or
  `engineer-declared`, and it names what was not checked. Look the fact up first when one
  call would settle it: a pin's polarity or a part's colour (`part_card`, `find_fact`), what a
  net joins (`net_trace`), what powers a part or what a rail powers (`trace <part> power`,
  `trace <regulator> impact`), a node's flags or links (`dt_node`). Write "not checked" only
  for what no lookup holds.
- **A printed fact is checked to its provenance.** A fact a lookup printed with its page and
  provenance can be used without opening the page by eye; do not write that you did not open
  it. The freshness footer ("the working tree was checked against the build") is the
  working-tree check; do not write that you did not check the tree. What would not change
  this answer (a driver's behaviour, another part's limit the question does not ask about)
  is outside it: leave it out, or give it after the answer under "Outside this question:";
  it does not lower the label.
- **Answer a yes/no question as asked.** The verdict answers the question's direct sense,
  about the thing it names: "is X controlled by Y?" asks whether Y acts on X itself (its own
  enable, switch, reset or pin), not whether Y can reach X through something broader. Start
  the answer with the bare verdict, `yes` or `no`, never "yes, indirectly" or "yes, but
  only". An indirect path (a pin that cuts an upstream rail, a reset that takes the whole
  board down) goes in the basis, stated apart from the verdict.
- **A quirk beats a table.** Read the card's quirks before trusting a limit or a
  register reset: conditions in footnotes, values that differ between tables,
  figure-only behaviour, silent defaults.
- **Mismatches are candidates.** `atlases/<id>/checks.md` lists what passed and what
  disagrees (schematic vs DT vs driver vs datasheet). Report a candidate with both
  sides' sources; never "fix" one side to match the other without the engineer.
- **A lookup ends in one of three states.** No `end:` line: answered. `end: answered in part (<the missing hop>)`:
  use what it gave and say which hop the atlas could not make. `end: not covered (<reason>)`: the atlas does not
  cover this; say so in your answer, then search by hand. Both are logged as coverage gaps for the engineer
  (`embarch-atlas gaps`); a hand search is the right move only after one of them.
- **Never infer a board fact.** If the atlas does not have it (a mating rule not yet
  declared, a part without a datasheet), say it is missing and name the document or the
  answer the engineer would need to supply. Missing documents are listed in
  `inventory/missing.md`.
- **Groups, roles and features carry provenance.** A role is a rule's reading of the netlist (`deterministic`); a
  group or feature marked `(proposed, llm-unverified)` is an LLM's draft the engineer has not confirmed: say so when
  you use it, and never call a drafted purpose a fact. `unassigned` means no feature reaches the group; do not guess one.
- **The atlas is pinned.** It describes one commit. Code you are changing may already
  differ; say which you are describing.
- **Work in flight is not the firmware.** A fact from `flight` (or a `near` `flight` line, a `⇢` in `chain`) is
  never cited as what the firmware has: cite it as "on branch X at `<tip>`, not in the built commit" with its
  evidence word (`text` reads the branch's changed lines and builds nothing; `path` only says the file exists). When
  a question about a broken hop offers "It is in flight on `<branch>`", relay it; never pick it for the engineer.

## Quick lookups

| Question | Where |
|---|---|
| What a circuit is for: a part's role, the group it belongs to, its ports, its feature, the firmware that reads it | `group <refdes, net or group id>` (CLI `q group`): every member with its role sentence ("pull-up of U2 on CHG_STAT_N"), the chain from its ports to MCU pins, devicetree nodes, drivers and calling modules. Use it before a trace by hand |
| Everything to read before changing a feature (its circuits, modules, devicetree nodes, requirements) | `feature <name>` (no name: every feature and the unassigned groups) |
| What the rule check raises: electrical, supply, datasheet, devicetree and firmware-coverage violations, fixed, waived and excepted ones | `violations` (filter by `rule`, `cls`, `severity`, `entity`, `state`; CLI `embarch-atlas drc`), `rule <id>` for what a rule checks. A violation is two cited sources that disagree, never a measurement: say so when you relay it, and never waive one on your own judgment |
| Why a part, net, module or devicetree node is there | `why <entity>`: role, group, feature, serves, the requirement that needs it, the firmware that reads it, problems on it |
| How to probe a test point, a net or a pin: what it is, the parts on the net, the MCU pin and peripheral it reaches, a ground reference, the board side | `card <address or refdes>` (CLI `q card`): one cheap call instead of `why`, `group` and a netlist read; wiring and binding with cites, never a runtime value. The side is "not known" until a placement file is read (`placement`) |
| What unmerged branches add, and which chain break one would close | `flight` (no ref: every branch with its state and the breaks it would close; a ref: what it adds by feature, gates, links); `near <entity> flight`, `near --in-flight`. Read from local refs, never fetched, never built |
| Point the engineer at a spot on the map | `map_link <entity> [<more>...]` gives `#atlas?focus=<id>`; end an answer about a part, net, group or feature with it. A mismatch row already carries its own |
| Which MCU pin drives X / what is on pin P | `atlases/<id>/pins.md` (or `pin_slice.txt`) |
| Part on a net, its MPN, DNP | `boards/<label>/nets.md`, `parts.md` |
| What feeds a rail, what enables it, a net no MCU pin reaches | `net_trace <board:net>` (MCP or `embarch-atlas q net-trace`) |
| Tolerance, rating (voltage, power), MPN, value, DNP and pin nets of named parts (a divider, RC filter or sense resistor worst case) | `parts <board> <ref> [<ref> ...]` (CLI `q parts`): one line per ref, `tol=` and `rating=` read `unknown` when neither the schematic nor its description carries them; refs not on the board are named |
| How long an RC node takes to cross the receiving pin's guaranteed VIH or VIL, worst case, from the parts' tolerances and the rail's accuracy | `rc_timing <board:net>` (CLI `q rc-timing`): min .. max time, `(derived)`, every input cited or ASSUMED; `margin=` is printed beside the result, not folded in; a node that is not one series R and one C, or a missing tolerance, regulator or threshold fact, is named, not approximated |
| Which shell commands the image has and how each is called (subcommands, mandatory and optional argument counts, help, the devices a device list offers), instead of `nm` and `compile_commands.json` by hand | `shell_commands <root>` (CLI `q shell-commands i2c`; no root lists the roots; `build=<dir>` for another build): read from the ELF, so a subcommand its Kconfig compiled out is absent; says `STALE` when the ELF was rebuilt since the atlas read it |
| Every net whose name matches a pattern, on every board, with its pins (a bus family, all `*_EN`) | `net_find <pattern>` (substring, or a glob with `*` `?` `[`; `board=` narrows; CLI `q net-find`): `<board>:<net>  <ref-pin> ...`; trace one with `net_trace` |
| A Kconfig symbol's value and why; several at once instead of a `grep` of `.config` | `config <SYM> [<SYM> ...]`: several in one call, a `*` pattern too; `symbols=[A, B, USB_*]` (CLI `q config A B USB_*` or `q config A,B,USB_*`) gives one line each: value, the fragment or select/default that set it, an unmet `depends on`; `--vs pinned` lists only the differences; add `build=<dir>` for a branch build |
| A devicetree node: properties and where each was set, driver, pins | `dt_node <label or path>`; `build=<dir>` likewise |
| What two builds differ in, instead of a `diff` of two `.config` or `zephyr.dts` | `config vs=<dir or pinned>` and `dt_node vs=<dir or pinned>`, with `build=<dir>` for the other side: only the differences, both values and where each was set; a symbol list or a node narrows it. A `[not given: ...]` mark says what a build on another Zephyr than the workspace's could not answer |
| Flash/RAM use, headroom in the code partition, what grew between two builds | `footprint` (`vs=<dir or pinned>`, `by=dir|file|symbol`) |
| Thread stack sizes and where each is defined | `stacks` (static); peaks on the board: `live_stacks` (pass `build` when the board runs another build than the atlas) |
| A Zephyr or firmware function, struct, enum value, macro or typedef as compiled; who calls or uses it | `code <symbol>`: each definition with its compiled unit and body, then every use as `file:line function`. `<file>:<line>` for the definition around a line, `<file>:<a>-<b>` for a range, `<file>` for a file's definitions, `a,b,c` for several in one call, `show=refs` for uses only, `show=def` for bodies only, `match=<regex or words>` for only the matching lines of a body or a file; `build=<dir>` for a variant, a patched Zephyr worktree or a version bump. Use it instead of `grep -n` then `sed -n` |
| What changed in a function, a struct or a whole file between two builds (a version bump, a patch set, a branch) | `code <symbol or file> build=<dir> vs=<other dir or pinned>`: a unified diff per definition with both sides' file:line; a file lists its changed, added and removed definitions. Use it instead of `git diff` between tags |
| A Zephyr state machine (SMF): its states, parents, entry/run/exit functions, where each state can move | `states <table>` or `states <directory>` (e.g. `subsys/usb/usb_c` gives the PE, TC and PRL tables); states and moves under a `CONFIG_` the build turns off are left out |
| MAP.md has a "No build" section (the target has no Zephyr board yet) | Do not ask it for `config`, `dt_node`, `footprint`, `stacks`, `code`, `states` or the DT columns of `pins.md`: they answer that there is no board, and an empty cell there is absence, not a pass. The schematic and datasheet lookups above work as usual |
| Where a running or hung core is (PC, LR, exception, lockup) | `core_state` (live, no halt: PC samples as functions; `halt=true`: PC, LR, ICSR). Names symbols only when the flash matches the ELF; pass `build` otherwise |
| A limit / threshold / timing, or any behaviour | `find_fact` (records and distilled prose), or `grep -r <SYMBOL> embarch/atlas/docs/*/facts.txt embarch/atlas/docs/*/s/`, then the section |
| A term `find_fact` reports as `unmatched=`, or anything in a section `doc_toc` shows with no distilled file | `find_text <doc> <pattern>` (`section=<id>` narrows, `context=<n>` lines around each hit): every page's text layer, each hit with page and section; cite the page and Read the PDF page to verify. Use it instead of `pdftotext`/`grep` dumps |
| A pin name, a net or a refdes as printed on a schematic page (not in the netlist, or to see its sheet) | `schematic_text <pattern>` (`board=<label>` narrows, `context=<n>`): every schematic PDF page's text, each hit with board, PDF file, page and sheet; Read the page to verify. Use it instead of `pdftotext -bbox` by hand |
| A register or field of an external part | `docs/<doc>/s/` register section, or `grep` the register name in `facts.txt` |
| An MCU register or field | `docs/<svd-doc>/s/<PERIPH>.md`; conflicts between the SVD and the RM are `conflict` records under the RM doc |
| What an MCU register holds on the running board | `reg_read PERIPH.REG` (or a whole `PERIPH`), listed when embarch-core answers: read through Core with the core halted about 20 ms, decoded field by field; a read-to-clear register is refused unless `allow_clear` |
| What an external part's register holds on the board | `reg_read <DT label>.<REG>` (or a whole small part): the shell's `i2c read` through Core, decoded against the datasheet; a device that does not answer is reported with its `device list` state |
| A command on the board's shell | `shell <command>` for reads (only the project's `read_only` commands run; it refuses the rest and names `shell_run`), `shell_run <command>` for anything that can change the board; both Core's exchange on the role's console, not a hand-written serial script. `reg_read_clear` is the write tool for a read that clears a flag |
| How an MCU peripheral must be programmed | `docs/<rm-doc>/s/<ch>.must.md`, then the section |
| Does DT/driver agree with the board | `atlases/<id>/checks.md` |
| A product requirement | `docs/<prd-doc>/s/`, `facts.txt` (`requirement` records) |
| What a standard requires of a role: is a sequence or message Normative, Recommended or Optional for it | `applies <std-doc> role=<role>` (`cond=<condition>` for a conditional column), or `item=<name>` for one item across roles; quote the level as it answers it, never a synonym. No records yet: read the table's pages and suggest `/atlas-translate-docs standard <doc> <section>` |
| What a protocol or a part's state machine does in a state, or which states react to a message or timer | `transitions <doc> state=<name>` (entry actions, exits, predecessors; `machine=` when two machines share the name), `transitions <doc> on=<message or timer>` |
| The raw reply of a part with no register map (command, wait, read a frame): its status bits, count and physical value | `decode <DT label> <hex bytes>` (CLI `q decode`): from bytes you already read, e.g. with `i2c direct_read`; a count below the minimum is shown as the negative value the equation gives, not clamped; a part with no `frame` record answers with what is missing |
