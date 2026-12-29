"""`embarch-atlas mcp`: what a project's `.mcp.json` starts. It is the six lookups of `serve/`.

Below is the server of atlas 0.x, forty-six tools over the old files and the live module's `reg_read` when
embarch-core answers. `mcp` starts it only with one of its own flags (`--atlas`, `--no-live`, `--without`), as the
agent eval does for its 0.x arms.

Thin on purpose: every tool is a function in `query.py`, which the `q` CLI verbs call
too, so an agent, a script and a human get the same bytes. Files stay the primary
door (an agent's own Read/Grep reach them for free); the server carries what files
cannot: joins, register lookups across documents, fact search, the mismatch report.

Register it for a project (local scope keeps it out of every tracked file):

    claude mcp add --scope local embarch-atlas -- embarch-atlas --atlas-dir <fw>/embarch/atlas mcp

and set `"alwaysLoad": true` on its entry so its tools skip deferred tool search.

A tool declares `readOnlyHint` only when it cannot change the board: a host (plan mode, an
auto-approval rule, a classifier) trusts the hint. `shell` runs only commands the `[live] read_only`
list marks as reads; `shell_run` (any command) and `reg_read_clear` (a read that clears something)
carry no hint, so the host asks.
"""
from __future__ import annotations

from pathlib import Path

from . import common, corestate, live as live_mod, measured, query
from . import query as query_mod

INSTRUCTIONS = (
    "Hardware atlas of this firmware project: schematics, datasheets, the MCU reference "
    "manual and the PRD, distilled, page-cited and joined to one pinned firmware build. "
    "Use it before answering any hardware question. Protocol: MAP.md (already in context) "
    "-> part_card -> doc_section (find_fact, then find_text for page text) -> Read the PDF page to verify. Every answer starts with a "
    "`src:` line: cite it. prov=llm-unverified and figure facts are leads, not truth. "
    "An answer's provenance label is the weakest prov the atlas printed for the facts it uses; an answer that "
    "rests on a fact you did not look up or did not check is labelled llm-unverified, never verified; when one lookup "
    "would settle the fact, make it instead. A fact a lookup printed is checked to its provenance, and the freshness "
    "footer is the working-tree check. "
    "A lookup that ends `end: not covered` is outside the atlas: say the atlas does not cover it, then search by hand; "
    "`end: answered in part` names the hop it could not make. "
    "Mismatches are candidates for the engineer, never facts. For C source the build compiled (Zephyr or firmware), "
    "`code` and `states` answer from that build's own files: use them instead of grep and sed. "
    "An answer that ends `truncated: call again with offset=N` "
    "continues by calling the same tool again with that `offset`; every tool takes one."
)


def build_server(atlas_dir: Path, atlas: str | None = None, live: bool | None = None):
    """`live`: list the live tools; None asks embarch-core once, at start (off unless it answers)."""
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    server = MCPServer(name="embarch-atlas", instructions=INSTRUCTIONS)
    READ_ONLY = ToolAnnotations(read_only_hint=True)
    WRITE = ToolAnnotations(read_only_hint=False)

    def view() -> query.Atlas:
        # Re-read per call: an atlas rebuilt while the server runs is picked up.
        from embarch_atlas import hw, hwview
        a = query.Atlas(atlas_dir, atlas)
        if hw.declared(a.dir) and (hwview.primary_dir(a.dir) / hwview.MARK).is_file():
            return query.Atlas(hwview.primary_dir(a.dir), a.atlas.name if a.atlas else None)
        return a

    @server.tool(annotations=READ_ONLY)  # appends to the atlas's usage log; changes no answer
    def part_card(part: str, board: str | None = None, offset: int = 0) -> str:
        """A part's card (<=1.5K tokens): role, key limits, register summary, quirks, section index.
        `part` is an MPN, doc id or document number; `board` ("all" for every board, or one board's label) adds its refs and nets; omit it for the card alone."""
        return query.part_card(view(), part, board, offset)

    @server.tool(annotations=READ_ONLY)
    def doc_toc(doc: str, under: str | None = None, depth: int = 2, offset: int = 0) -> str:
        """A document's outline: section id | title | pages | tokens | distilled file. `under` narrows to a section,
        by id, title, or a word of the title (the shallowest section holding it)."""
        return query.doc_toc(view(), doc, under, depth, offset)

    @server.tool(annotations=READ_ONLY)
    def doc_section(doc: str, section: str | None = None, page: int | None = None,
                    tier: str = "distilled", offset: int = 0) -> str:
        """A distilled section file (tables one condition per row, page-cited), or tier="text" with `page`
        for one page's text layer. Long answers end with next=<offset>."""
        return query.doc_section(view(), doc, section, page, tier, offset)

    @server.tool(annotations=READ_ONLY)  # appends to the atlas's usage log; changes no answer
    def find_fact(query_text: str, part: str | None = None, kind: str | None = None, limit: int | None = None, offset: int = 0) -> str:
        """Search every document's facts (one per line, with cite and provenance), ranked lexically.
        A part named in the query narrows to it, like `part`. Without `limit`: the best 10 above 0.4x the
        top score. `kind`: limit, timing, pin, rule, register, field, quirk, strap, requirement, conflict,
        applicability, state, transition."""
        return query.find_fact(view(), query_text, part, kind, limit, offset)

    @server.tool(annotations=READ_ONLY)  # appends to the atlas's usage log; changes no answer
    def find_text(doc: str, pattern: str, section: str | None = None, context: int = 2, offset: int = 0) -> str:
        """Search every page of a document's text layer for plain words or a regex (case-insensitive): one block per
        hit with the page, the deepest section holding it, whether that section is distilled, the line and `context`
        lines around it. The step after find_fact, for a term it reports as unmatched or a section with no
        distillation. `section` limits the search to one section's pages. Long answers end with next=<offset>."""
        return query.find_text(view(), doc, pattern, section, context, offset)

    @server.tool(annotations=READ_ONLY)
    def schematic_text(pattern: str, board: str | None = None, context: int = 2, offset: int = 0) -> str:
        """Search the text of every schematic PDF page for plain words or a regex (case-insensitive): a pin name, a
        net, a refdes. One block per hit with the board, the PDF file, the page, the sheet and the line with
        `context` lines around it. `board` limits it to one board. Long answers end with next=<offset>."""
        return query.schematic_text(view(), pattern, board, context, offset)

    @server.tool(annotations=READ_ONLY)  # appends to the atlas's usage log; changes no answer
    def register(target: str, field: str | None = None, offset: int = 0) -> str:
        """A register with its fields, rules, quirks, SVD/RM conflicts and firmware references.
        `target` is `PERIPH.REG` for the MCU (I2C1.TIMINGR) or `<part>.<REG>` for an external part; a register
        split into `<REG>_MSB`/`_LSB` bytes is also found by `<REG>`, as one 16-bit view."""
        return query.register_lookup(view(), target, field, offset)

    @server.tool(annotations=READ_ONLY)
    def pin_trace(pin_or_net: str, board: str | None = None, offset: int = 0) -> str:
        """MCU pin -> net -> far-end part pins (through connectors) -> DT use -> driver, one line per pin.
        Accepts an MCU port (PB9), a net name, or a board-qualified part pin (A:U3-6)."""
        return query.pin_trace(view(), pin_or_net, board, offset)

    @server.tool(annotations=READ_ONLY)
    def net_trace(net_or_pin: str, board: str | None = None, offset: int = 0) -> str:
        """Any net (rails, sense lines, enables), part pin (A:U7-EN, A:U3-6) or part (A:R12) on any
        board: members across connector mates, then what feeds it (only from datasheet pin `flow`),
        its enables and where they come from, and the datasheets still needed. pin_trace covers MCU pins."""
        return query.net_trace(view(), net_or_pin, board, offset)

    @server.tool(annotations=READ_ONLY)
    def net_find(pattern: str, board: str | None = None, offset: int = 0) -> str:
        """Every net whose name matches a pattern on every board, with its pins: `<board>:<net>  <ref-pin> ...`,
        sorted by board then net. A case-insensitive substring, or a glob when it holds `*`, `?` or `[`;
        `board` narrows to one. Use it to list a bus family (SPI*, *_EN); net_trace follows one net."""
        return query.net_find(view(), pattern, board, offset)

    @server.tool(annotations=READ_ONLY)
    def parts(board: str, refs: list[str], offset: int = 0) -> str:
        """Schematic parts by reference on one board: `<board>:<ref> mpn= value= tol= rating= dni= | <pin>=<net> ...`.
        Tolerance and rating (voltage, power) come from the schematic's parameters or its BOM description and read
        `unknown` when neither carries them. Names the references not found. Use it for a worst-case divider or filter."""
        return query.parts(view(), board, refs, offset)

    @server.tool(annotations=READ_ONLY)
    def config(symbol: str | None = None, symbols: list[str] | None = None, build: str | None = None,
               vs: str | None = None, offset: int = 0) -> str:
        """A Kconfig symbol (CONFIG_X or X): value, the fragment that set it, depends on and whether it is
        met, selected/implied by, the default that applies, where defined. Several at once in `symbols` (or
        comma-separated in `symbol`), `USB_*` patterns too: one line each, value, the fragment line or
        select/default that set it, an unmet depends on. `vs` (a build dir, or "pinned"): only the symbols
        that differ from that build, both values and where each was set; no symbol compares all.
        `build`: a build dir (absolute or relative to the fw repo); default the atlas's pinned build."""
        return query.config(view(), [*([symbol] if symbol else []), *(symbols or [])], build=build, vs=vs, offset=offset)

    @server.tool(annotations=READ_ONLY)
    def dt_node(node: str | None = None, build: str | None = None, vs: str | None = None, offset: int = 0) -> str:
        """A devicetree node by path, label, alias, chosen name or compatible: status, binding, the driver
        compiled for it, whether its device is in the ELF, each property with the file:line that set it,
        its pins, children. `vs` (a build dir, or "pinned"): only what differs from that build, both values
        and the line that set each; no node compares every node. `build`: a build dir; default the atlas's
        pinned build."""
        return query.dt_node(view(), node, build=build, vs=vs, offset=offset)

    @server.tool(annotations=READ_ONLY)
    def footprint(build: str | None = None, vs: str | None = None, by: str = "dir", offset: int = 0) -> str:
        """Flash image and RAM against the flash, SRAM and code partition (headroom left), then the largest
        contributors by dir, file or symbol; `vs` (a build dir, or "pinned") gives the change against that
        build instead. `build`: a build dir; default the atlas's pinned build."""
        return query.footprint(view(), build, vs, by, offset)

    @server.tool(annotations=READ_ONLY)
    def stacks(build: str | None = None, offset: int = 0) -> str:
        """Every thread stack in the image: size, symbol, the line that defined it, and the *_STACK_SIZE
        option it most likely comes from (inference). Static sizes; high-water marks need the board."""
        return query.stacks(view(), build, offset)

    @server.tool(annotations=READ_ONLY)
    def code(symbol: str, build: str | None = None, show: str = "all", match: str | None = None,
             vs: str | None = None, offset: int = 0) -> str:
        """A C symbol as the build compiled it (function, struct, enum, typedef, macro, enumerator, file-scope
        variable): each definition's file:line and compiled unit, its body with line numbers, then every
        reference in the compiled sources as `file:line function`. `<file>:<symbol>` narrows to a file,
        `<file>:<line>` returns the definition holding that line, `<file>:<a>-<b>` those lines, a file alone lists
        its definitions, `x_*` lists names, `a,b,c` answers each. `show`: "all", "def" (bodies only) or "refs"
        (references only). `match`: a regex or words; only matching lines (and one around each) of each body, or
        of a file. `vs`: a second build dir or "pinned": each definition's diff between the builds (a file: its
        changed, added, removed definitions). Use it instead of grep, sed -n and git diff on the source.
        `build`: a build dir (a variant, a patched Zephyr worktree, a version bump); default the pinned build."""
        return query.code(view(), symbol, build, show, match, vs, offset)

    @server.tool(annotations=READ_ONLY)
    def states(table: str, build: str | None = None, offset: int = 0) -> str:
        """Zephyr SMF state machines: a table name (pe_states), or a directory or file (subsys/usb/usb_c) for
        every table in it. One row per state the build compiles: parent, entry/run/exit with file:line, and the
        states each moves to (smf_set_state targets, through setters like pe_set_state, and one helper call down).
        `build`: a build dir; default the atlas's pinned build."""
        return query.states(view(), table, build, offset)

    @server.tool(annotations=READ_ONLY)
    def mismatch_report(scope: str | None = None, cls: str | None = None, build: str | None = None,
                        offset: int = 0) -> str:
        """Checks run and passed, then candidate mismatches between schematic, DT, driver, datasheet and a
        standard's requirements, each with evidence and what would settle it. `scope` filters by substring, `cls`
        by class. `build` (a build dir, or "pinned"): the config-vs-standard checks only, run now against it."""
        return query.mismatch_report(view(), scope, cls, offset, build=build)

    @server.tool(annotations=READ_ONLY)
    def applies(doc: str, role: str | None = None, item: str | None = None, cond: str | None = None,
                offset: int = 0) -> str:
        """What a standard's applicability tables require of a role, one cell per line with its page.
        `role` (the table's column: Source, Sink): every sequence and message for it, grouped by level
        (Normative, Recommended, Optional, Shall Not, N/A, as printed). `cond` keeps the cells under that
        condition and the unconditional ones. `item` (a sequence or message name): its level for every
        role. Neither: the roles, conditions and tables. A miss lists the nearest names."""
        return query.applies(view(), doc, role, item, cond, offset)

    @server.tool(annotations=READ_ONLY)
    def transitions(doc: str, state: str | None = None, on: str | None = None, machine: str | None = None,
                    offset: int = 0) -> str:
        """A document's state machines (a standard's, a datasheet's). `state`: its entry actions (messages
        sent, timers started or stopped, counters reset), its exits with the event that takes each, and the
        states that lead to it. `on` (a message or timer name): every state that reacts to it, and the
        states whose entry actions name it. `machine` narrows to one machine; a state name two machines
        share asks for it. Neither: each machine and its states. A miss lists the nearest names."""
        return query.transitions(view(), doc, state, on, machine, offset)

    @server.tool(annotations=READ_ONLY)
    def decode(node: str, data: str, offset: int = 0) -> str:
        """Decode the reply frame of a command-then-read part, one with no register map, from bytes you already
        read (e.g. with the shell's `i2c direct_read`). `node`: the part's devicetree label. `data`: the bytes in hex.
        Prints each status bit by name, the count in decimal and the physical value from the datasheet's transfer
        function, range and unit from the node's properties, pages cited. A count outside the range gives the
        equation's own (negative or over-range) value and is said to be out of range, never clamped. Sends nothing
        to the board. A part whose frame layout or transfer function is not distilled gets what is missing."""
        return query.decode(view(), node, data, offset)

    @server.tool(annotations=READ_ONLY)
    def rc_timing(node: str, margin: float | None = None, rail: str | None = None, gate: str | None = None,
                  r_tol: float | None = None, c_tol: float | None = None, offset: int = 0) -> str:
        """Worst-case time range for a board node `<board>:<net>` to cross the receiving pin's guaranteed VIH (charging
        from 0 V through an R to a rail) or VIL (discharging from the rail), `t = tau * ln(V / (V - Vth))`, over the
        R and C tolerances (bom.json), the capacitor's EIA temperature characteristic and the rail's range from the
        regulator's datasheet. Every input is cited or named ASSUMED; `(derived)`. `margin` (percent) is printed beside
        the result, never folded in. `rail` names the supply of a discharging node, `gate` (`<ref>-<pin>`) the receiving
        pin when several, `r_tol`/`c_tol` (percent) supply a tolerance bom.json lacks, marked assumed. A node that is
        not one series R and one C, or a missing tolerance, regulator or threshold fact, is named, never approximated."""
        return query.rc_timing(view(), node, margin, rail, gate, r_tol, c_tol, offset)

    @server.tool(annotations=READ_ONLY)
    def shell_commands(command: str | None = None, build: str | None = None, offset: int = 0) -> str:
        """The Zephyr shell commands the image has, read from its zephyr.elf (never the sources, so a subcommand
        compiled out by Kconfig is absent). `command` names a root command (`i2c`): every subcommand with its
        mandatory and optional argument counts, help text and the source line of its table; a dynamic set names its
        getter and, for the device list, the image's devices. Without `command`, the root commands. `build` names a
        build dir instead of the pinned one. Says STALE when the ELF changed since the inventory was read.
        Nothing is sent to the board."""
        return query.shell_commands(view(), command, build, offset)

    @server.tool(annotations=READ_ONLY)
    def group(query_text: str, board: str | None = None, offset: int = 0) -> str:
        """A circuit group, found by its id (grp:main:u4), slug, a refdes (R17, main:R17) or a net (ICHG_SENSE): its name
        and purpose (tagged proposed while drafted), every member with its role sentence ("pull-up of U2 on CHG_STAT_N"),
        its ports, the feature it is drawn in and serves, the deterministic chain from its ports to MCU pins, devicetree
        nodes, drivers and calling modules, the confirm command and its map address. Use it to say what a circuit is for."""
        return query.group(view(), query_text, board, offset)

    @server.tool(annotations=READ_ONLY)
    def feature(name: str | None = None, offset: int = 0) -> str:
        """A product feature by id (feat:charging), slug or name: its circuit groups, the groups it is served by, modules,
        devicetree nodes, requirements with their text, each link with provenance: everything to read before changing it.
        No name lists every feature and the unassigned groups, with the 5-12 warning."""
        return query.feature(view(), name, offset)

    @server.tool(annotations=READ_ONLY)
    def why(entity: str, offset: int = 0) -> str:
        """Why something is on the board, upward: a part's role, its group, the group's feature, what it serves, the
        requirement that needs it, the firmware that reads it, problems on it; each rung with provenance, basis and cite.
        `entity`: an address (hw:main:R17, grp:main:u4, net:main:VBAT, dt:isense, code:fw:drivers/isense) or a bare refdes or net."""
        return query.why(view(), entity, offset)

    @server.tool(annotations=READ_ONLY)
    def map_link(entities: list[str], note: str | None = None, offset: int = 0) -> str:
        """The Atlas tab address that opens the map on a spot: `#atlas?focus=<first>&mark=<rest>&atlas=<id>`, every id
        checked against this atlas (unknown ones are named and left out), with the focus's why ladder as text. End an answer
        that points at the hardware with it, so the engineer can open the place."""
        return query.map_link(view(), entities, note, offset)

    @server.tool(annotations=READ_ONLY)
    def near(query: str | None = None, move: str | None = None, to: str | None = None, matrix: bool = False,
             changed: bool = False, in_flight: bool = False, offset: int = 0) -> str:
        """The cheap first call: an entity's neighbours as pointers (address, short label, mark: ? drafted, ! a problem)
        along up and down (containment), above and below (devicetree, driver, module, requirement), next and prev (the
        flow), beside, with its tier, feature, chain stage and grid cell. `move` lists one move whole; `to` the shortest
        path to another entity; `matrix` the features against the planes; `changed` what changed since the base atlas, by
        tier, core first; `in_flight` what unmerged branches add, by tier (never what the build has); `move` `flight` the
        branch pointers of one entity; `query` `product` or `origin` starts there."""
        return query_mod.near(view(), query, move, to, matrix, changed, in_flight, offset)

    @server.tool(annotations=READ_ONLY)
    def card(address: str, mark: list[str] | None = None, offset: int = 0) -> str:
        """One entity as a glance, the cheap first answer to "how do I probe X": why it is here, its net with every part pin
        and role, the MCU pin and peripheral it reaches, the nearest ground test point, the parts beside it on the sheet,
        the board side when a placement file was read, problems, work in flight and the map link. Wiring and binding with
        cites, never a runtime value."""
        return query_mod.card(view(), address, mark, offset)

    @server.tool(annotations=READ_ONLY)
    def flight(ref: str | None = None, all: bool = False, offset: int = 0) -> str:
        """Work in flight: the firmware repo's unmerged branches read from local refs (no fetch) and from their changed
        lines as text, never built. No `ref`: every ref with its state, ahead and behind, last commit and the chain breaks
        it would close, then the skipped, dormant and landed ones. With `ref`: what it adds and changes by feature, gates
        and links. Cite each fact as "on branch X at <tip>, not in the built commit", with its evidence word."""
        return query_mod.flight(view(), ref, all, offset)

    @server.tool(annotations=READ_ONLY)
    def product(offset: int = 0) -> str:
        """What the product is for: purpose (tagged and cited), inputs and outputs, each chain as a line of stages with its
        breaks, every top-level feature's tier, the count of open story questions."""
        return query_mod.product(view(), offset)

    @server.tool(annotations=READ_ONLY)
    def chain(name: str | None = None, offset: int = 0) -> str:
        """A product-story chain stage by stage: what each stage is in this atlas, its feature, and the hop from the stage
        before (net, MCU pin, caller, connector) or the break where the atlas found none."""
        return query_mod.chain(view(), name, offset)

    @server.tool(annotations=READ_ONLY)
    def story_questions(offset: int = 0) -> str:
        """The product story's open questions for this round (at most seven, ranked), each with its fact, evidence and
        numbered options, the recommendation first. Relay a question to your engineer; never answer one yourself."""
        return query.story_questions(view(), offset)

    @server.tool(annotations=WRITE)
    def story_answer(answers: list[str] | None = None, undo: str | None = None, offset: int = 0) -> str:
        """Record the engineer's answers to story questions, exactly as the engineer gave them: `Q1=2` (an option number)
        or `Q3=a sentence`, or `undo` a question id to restore the files as they were before its answer. Only for answers the
        engineer gave you: an LLM agent relays questions and never answers them."""
        return query.story_answer(query.Atlas(atlas_dir, atlas), answers, undo, offset)

    @server.tool(annotations=READ_ONLY)
    def activity(name: str | None = None, offset: int = 0) -> str:
        """What the firmware does, read by rule from the build's ELF: one activity (act:<slug>, its slug, its claimed name, or
        a feature for all of its activities) with its trigger, thread, declared period, reach class (product, bench-only,
        init-only, unreached), its steps through driver APIs (with the device and the basis) and queues, the states that
        start it, its feature and requirements. No name: every activity under its feature. What the image allows, never
        what runs: say "declares", not "runs every"."""
        return query.activity(view(), name, offset)

    @server.tool(annotations=READ_ONLY)
    def threads(offset: int = 0) -> str:
        """The firmware's runtime: threads by priority with stack, entry, declared period and home feature, the state
        machines and the states that start nothing, and the queues and buses between modules."""
        return query.threads(view(), offset)

    @server.tool(annotations=READ_ONLY)
    def flow(a: str, to: str | None = None, offset: int = 0) -> str:
        """The flow graph around one activity, module (code:fw:...), kernel object (obj:msgq:...), thread or devicetree
        node: API callers and targets, writers and readers, reach. With `to`: the shortest path between the two, or the
        break when the image joins them by nothing (a fact, not a gap in the atlas)."""
        return query.flow(view(), a, to, offset)

    @server.tool(annotations=READ_ONLY)
    def violations(rule: str | None = None, cls: str | None = None, severity: str | None = None, entity: str | None = None,
                   state: str | None = None, offset: int = 0) -> str:
        """The rule check's violations of this atlas (the rows of `embarch-atlas drc`), filtered by rule id, class, severity
        (error, warning, info), an address the violation names, or state (open, waived, lapsed, fixed, excepted). The
        counts come first. A violation is two cited sources that disagree, never a measurement of the board."""
        return query.violations(view(), rule, cls, severity, entity, state, offset)

    @server.tool(annotations=READ_ONLY)
    def hardware(ident: str | None = None, offset: int = 0) -> str:
        """The hardware configurations this atlas computed (revisions, reworks, variants, units), one line each with live
        and fixed counts; with an id, expression, cfg: or unit:, that configuration and its differences from the primary.
        Every hardware answer is for the primary configuration unless it says otherwise."""
        return query.hardware(view(), ident, offset)

    @server.tool(annotations=READ_ONLY)
    def rework(rid: str, offset: int = 0) -> str:
        """One rework (rw:<board>:<slug>): its operations in words, the source, its status and provenance, what it fixes and
        introduces where the join computed it, the units that carry it and its state on each later revision."""
        return query.rework(view(), rid, offset)

    @server.tool(annotations=READ_ONLY)
    def unit(uid: str, offset: int = 0) -> str:
        """One physical unit (unit:<slug> or its hardware id): its configuration and the dated history of its reworks, as
        declared, never measured."""
        return query.unit(view(), uid, offset)

    @server.tool(annotations=READ_ONLY)
    def connected(pin_a: str, pin_b: str, config: str | None = None, unit_id: str | None = None, board: str | None = None,
                  offset: int = 0) -> str:
        """Whether two pins (<ref>-<pin>) or nets are one net in a hardware configuration (default: the primary; a unit's
        with unit_id), which rework made it so, the answer without the reworks, and the weakest provenance. Connectivity
        is declared by the schematic and the reworks, never measured."""
        return query.connected(view(), pin_a, pin_b, config, unit_id, board, offset)

    @server.tool(annotations=READ_ONLY)
    def platform(project: str | None = None, timeline: bool = False, vs: str | None = None, offset: int = 0) -> str:
        """The Zephyr and west projects this atlas was built on: version, patches, which projects the build used, whether
        the build is the platform the commit pins (exact, mixed or unverified) and since when the firmware has been on it.
        `project`: one west project with its patches. `timeline`: the runs of firmware commits that share one platform.
        `vs`: another atlas: what moved from it to this one (projects, patches, files this image reads, bindings,
        findings)."""
        return query.platform(view(), project, timeline, vs, offset)

    @server.tool(annotations=READ_ONLY)
    def binding(compatible: str, vs: str | None = None, offset: int = 0) -> str:
        """A devicetree binding as this atlas's build read it (patched where a patch touched it): its file, project and
        properties with type, required, deprecated and default. `vs`: another atlas: each property added, removed, moved
        to or from the child binding, retyped, newly required or newly deprecated."""
        return query.binding(view(), compatible, vs, offset)

    @server.tool(annotations=READ_ONLY)
    def rule(rule_id: str, offset: int = 0) -> str:
        """One rule of the rule check's catalogue: its passing condition, what it reads, its severity, how to settle it and
        the exceptions it honours."""
        return query.rule(view(), rule_id, offset)

    @server.tool(annotations=READ_ONLY)
    def ontology(offset: int = 0) -> str:
        """What this atlas can answer: its classes (part, net, pin, devicetree node and property, register, document record ...),
        the predicates that relate them (on-net, powers, enables, uses-pin, configures, limits ...) with how many of each this
        atlas holds, the named walks (power, probe, signal, interrupt, limit, register, config, init, identity, code, impact,
        cause) and the coverage boundary. Call it when a question may be outside what the atlas covers."""
        return query.ontology(view(), offset)

    @server.tool(annotations=READ_ONLY)
    def about(thing: str, offset: int = 0) -> str:
        """Anything by name: a part reference (U5, head:U1), a net, an MCU pin (P0.30), a devicetree label, a Kconfig symbol, a part
        number or a register. Prints its address, every relation the atlas holds for it in both directions, and the default walk
        for its kind: for a part, which rail feeds it, what regulates that rail and which MCU pin and devicetree property enable
        it; for a net, where to probe it; for a pin, where the signal goes across boards and who uses it. Multi-hop answers in
        one call, each hop cited."""
        return query.about(view(), thing, offset)

    @server.tool(annotations=READ_ONLY)
    def trace(start: str, via: str, to: str | None = None, offset: int = 0) -> str:
        """Answer a multi-hop hardware question from one thing: `via` is the question. power: which rail feeds this part, what
        regulates and enables it. probe: where to probe this rail or signal. signal: which MCU pin and devicetree property a
        signal reaches, across boards. interrupt: which pin carries this part's interrupt and whether it can raise one.
        limit: the configured values against the fitted part's limits. register: the peripheral instance and register
        addresses. config: the value the build uses and where it is set. init: what must be powered or enabled first.
        identity: which part a node is, its bus address and strap. code, impact, cause. `to` keeps the hops that name it."""
        return query.trace(view(), start, via, to, offset)

    @server.tool(annotations=WRITE)
    def waive(rule: str, entity: str, reason: str, basis: str | None = None, offset: int = 0) -> str:
        """Record your engineer's waiver of one violation: the rule, the entity it names, the engineer's reason, and the basis
        (who said it and where). Refused without a basis. Only for a waiver the engineer gave you: never waive a violation on
        your own judgment. It lapses when what it covered changes, or when the violation rises in severity."""
        return query.waive(query.Atlas(atlas_dir, atlas), rule, entity, reason, basis, offset)

    if live is None:
        live = live_mod.available(atlas_dir) is None
    if live:
        @server.tool(annotations=READ_ONLY)
        def reg_read(target: str, allow_clear: bool = False, role: str | None = None,
                     lease_token: str | None = None) -> str:
            """Live: an MCU register (`PERIPH.REG`, e.g. RCC.APBENR1) or a whole peripheral (`UCPD1`) read on
            the running board through embarch-core and decoded field by field against the SVD; or an external
            part's register (`<DT label>.<REG>`, e.g. vbus_sense.VBUS, or `<part>.<REG>` when it has one
            instance) read with the board shell's `i2c read`, decoded against its datasheet. `*` marks a
            field not at its reset value. A running core is halted for the read (about 20 ms over a J-Link) and let run
            again. A register whose read clears something (a FIFO data register, a read-to-clear flag) is
            refused, or left out of a peripheral read; `reg_read_clear` reads those.
            `lease_token`: the token `lease_take` returned when this session holds the bench lease; it goes to the
            CLI's environment for this call only and is never logged or echoed."""
            if allow_clear:
                return ("src: none\n\nRefused: allow_clear=true can clear a latched flag or pop a FIFO, so it is "
                        "not a read-only call. Use `reg_read_clear`.\n")
            with live_mod.lease(lease_token, "reg_read", "mcp"):
                return live_mod.reg_read(atlas_dir, target, False, role)

        @server.tool(annotations=WRITE)
        def reg_read_clear(target: str, role: str | None = None, lease_token: str | None = None) -> str:
            """Live: `reg_read` with allow_clear=true. Reads registers whose read clears a flag or pops a FIFO,
            and says what the read cleared. Not read-only: a host asks before it runs.
            `lease_token`: the token `lease_take` returned when this session holds the bench lease; it goes to the
            CLI's environment for this call only and is never logged or echoed."""
            with live_mod.lease(lease_token, "reg_read_clear", "mcp"):
                return live_mod.reg_read(atlas_dir, target, True, role)

        @server.tool(annotations=WRITE)
        def reg_read_bank(target: str, role: str | None = None, lease_token: str | None = None) -> str:
            """Live: `reg_read` of a banked register (`<label>.<REG>@<bank>`) on a paged external part, with
            allow_bank_select=true: writes the part's page-select register to the bank, reads, then writes the
            previous page back (even when the read fails). Not read-only: a host asks before it runs.
            `lease_token`: the token `lease_take` returned when this session holds the bench lease; it goes to the
            CLI's environment for this call only and is never logged or echoed."""
            with live_mod.lease(lease_token, "reg_read_bank", "mcp"):
                return live_mod.reg_read(atlas_dir, target, False, role, True)

        @server.tool(annotations=WRITE)
        def write_back(seq: list[int] | None = None, value: str | None = None, fact: str | None = None,
                       entity: str | None = None, unit: str | None = None, note: str | None = None,
                       build: str | None = None, via: str = "live", zip: str | None = None,
                       measurement: str | None = None, lease_token: str | None = None) -> str:
            """Live: write a finding back as a `measured` fact (`via: live`) with its receipt. `seq`: the Core
            call-log entries the finding rests on (the `core` array of a live-log line, or `call_log`); the receipt
            (the calls, the board, the time, the image) is read from Core's entries, never from you, and an entry
            Core does not hold is refused. `fact`: the id of the fact it bears on, or `entity`: what it bears on
            when it is no fact; `value` (and `unit`): what was read. The image is named "read back" (the board's
            flash matches the pinned build, one halted read), else "as last flashed by Core", else "unknown"; a
            finding on another build is written and marked "measured on a different build". Appends to
            measured.jsonl and never rewrites it. A `via: live` fact is development evidence, not citable.
            `via` `study` or `test` with `zip` (a published zip) and `measurement` (a name in its measurements.json,
            whose value is the fact's) writes a fact whose zip is verified with `embarch-api verify` each time it is
            shown; it takes no `seq` and no `value`.
            `lease_token`: the token `lease_take` returned when this session holds the bench lease; it goes to the
            CLI's environment for this call only and is never logged or echoed."""
            with live_mod.lease(lease_token, "write_back", "mcp"):
                return measured.write_back(atlas_dir, seq or [], fact, entity, value, unit, note, build, via, zip, measurement)

        @server.tool(annotations=READ_ONLY)
        def live_stacks(build: str | None = None, role: str | None = None, lease_token: str | None = None) -> str:
            """Live: every thread's stack peak on the board (`kernel thread stacks` over the shell), joined to
            its stack symbol, the line that defined it and the *_STACK_SIZE option (inference) once a few flash
            words read through embarch-core show the board runs that build; `!` marks 90 % and above.
            `build`: the build dir the board runs; default the atlas's pinned build.
            `lease_token`: the token `lease_take` returned when this session holds the bench lease; it goes to the
            CLI's environment for this call only and is never logged or echoed."""
            with live_mod.lease(lease_token, "live_stacks", "mcp"):
                return live_mod.live_stacks(atlas_dir, build, role)

        @server.tool(annotations=READ_ONLY)
        def core_state(halt: bool = False, samples: int = 8, build: str | None = None,
                       role: str | None = None, lease_token: str | None = None) -> str:
            """Live: where the core is, as symbols. DHCSR (and with `halt` SCB_ICSR) decoded by bit name; the
            `samples` DWT_PCSR PC samples (default 8, 1 ms apart, no halt) as a histogram of functions with
            file:line, or with `halt=true` the core is stopped once (it is let run again) and PC, LR, SP and the
            registers read. Names a symbol only when words read through embarch-core show the board runs the ELF
            of `build` (default: the atlas's pinned build); otherwise addresses stay raw and the answer says why.
            The ELF check is one halted read.
            `lease_token`: the token `lease_take` returned when this session holds the bench lease; it goes to the
            CLI's environment for this call only and is never logged or echoed."""
            with live_mod.lease(lease_token, "core_state", "mcp"):
                return corestate.core_state(atlas_dir, build, role, halt, samples)

        @server.tool(annotations=READ_ONLY)
        def shell(command: str, role: str | None = None, timeout_ms: int | None = None,
                  lease_token: str | None = None) -> str:
            """Live: one read-only command on the board's shell (the console signal the role declares), through
            embarch-core; returns its output with escape codes stripped. Runs only commands matching the
            `[live] read_only` list in atlas.toml (default: device list, kernel thread stacks, kernel uptime,
            i2c read, i2c read_byte); anything else is refused, use `shell_run`.
            timeout_ms (default 3000, max 10000) bounds the wait for the prompt.
            `lease_token`: the token `lease_take` returned when this session holds the bench lease; it goes to the
            CLI's environment for this call only and is never logged or echoed."""
            with live_mod.lease(lease_token, "shell", "mcp"):
                return live_mod.shell_read(atlas_dir, command, role, timeout_ms)

        @server.tool(annotations=WRITE)
        def shell_run(command: str, role: str | None = None, timeout_ms: int | None = None,
                      lease_token: str | None = None) -> str:
            """Live: any command on the board's shell, through embarch-core. It can change the board's state
            (switch a power path, drive a GPIO), so it is not read-only: a host asks before it runs.
            timeout_ms (default 3000, max 10000) bounds the wait for the prompt.
            `lease_token`: the token `lease_take` returned when this session holds the bench lease; it goes to the
            CLI's environment for this call only and is never logged or echoed."""
            with live_mod.lease(lease_token, "shell_run", "mcp"):
                return live_mod.shell(atlas_dir, command, role, timeout_ms)

    return server


def server_for(args):
    from . import project
    adir = common.atlas_dir(args.atlas_dir)
    try:
        project.status(adir)    # current.json and the MAP's stale line are right for the session this starts
    except Exception:           # noqa: BLE001  (a status failure must not keep the lookups from serving)
        pass
    server = build_server(adir, args.atlas, live=False if getattr(args, "no_live", False) else None)
    names = {t.name for t in server._tool_manager.list_tools()}
    for name in getattr(args, "without", None) or []:
        if name not in names:
            raise SystemExit(f"mcp: no tool named {name!r} to leave out")
        server.remove_tool(name)
    return server


def six_lookups(args):
    """The 1.0 server on the project's stores, for the working tree this process runs in, else the project's main checkout."""
    from . import project
    from .serve import cache, server
    adir = common.atlas_dir(args.atlas_dir)
    try:
        repo = project.fw_dir(adir, project.load_config(adir))
    except (OSError, ValueError):       # no atlas.toml yet, or a broken one: the lookups then say what is missing
        repo = adir.parents[1]
    stores = adir / "states"
    return server.Server(stores, repo, miss_log=server.MISS_LOG, held=cache.beside(stores))


def _cmd_mcp(args) -> int:
    if args.atlas or args.no_live or args.without:
        server_for(args).run("stdio")
        return 0
    from .serve import server
    return server.serve(six_lookups(args))


def register(sub, groups) -> None:
    p = sub.add_parser("mcp", help="serve the six lookups as an MCP server over stdio: what .mcp.json starts. With a flag below, "
                                   "the forty-six tools of atlas 0.x")
    p.add_argument("--atlas", help="0.x: atlas id (default: the one matching HEAD, else the newest)")
    p.add_argument("--no-live", action="store_true",
                   help="0.x: list no live tool and never ask embarch-core, even when it would answer (an eval, a sandbox)")
    p.add_argument("--without", action="append", metavar="TOOL",
                   help="0.x: leave this lookup out of the server (repeatable): an eval arm measuring what a lookup adds")
    p.set_defaults(func=_cmd_mcp)
