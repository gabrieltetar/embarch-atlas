# Hardware issues and reworks

When the engineer put exported hardware issues or bring-up notes in the sources folder. Both verbs refuse a part, pin or net the
netlist does not hold: never invent one.

**Issues**: one record per issue in an answer file (`id` issue:<key>, `title`, `board`, `source {file, key}`, `kind` electrical,
mechanical, silkscreen, layout or process, `subject` the parts, pads or declared nets it names, `prov: llm-unverified`,
`status: proposed`), then `embarch-atlas issues ingest <file>`.

**Reworks**: one draft per issue or note that names a part (`id` rw:<board>:<slug>, `name`, `base` the revision, `ops` from cut,
wire, fit, dnp, swap, value, note, each with `expect`, its state before; `issues`, `cites`), then `embarch-atlas rework ingest
<file>`. A draft is `proposed` and silences nothing. Only the engineer runs `declare-rework <id> --confirm --basis`.

**A second schematic PDF of a board**: `embarch-atlas rework draft --from-pdf <file> --board <board> --out <file>` prints the
question (a rework, a revision or a variant). Relay it, never answer it.
