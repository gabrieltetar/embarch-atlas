# embarch-atlas: design

**Status:** draft, 2026-09-30. This file lives in the repo until the sub-project's
docs move to `embarch-doc/embarch-atlas/`, the suite's home for design docs. The
research behind it is in [research/](research/README.md).

## What it is

A pipeline that lets a coding agent understand a firmware project's **hardware
documents** (schematic PDFs, component datasheets, the MCU reference manual, the
PRD), joined to the **firmware** (a Zephyr build), without reading any of them
whole. Scripts do every deterministic step. The LLM steps run in Claude Code
sessions, driven by skills. Every fact carries a citation and a provenance class.

It is fully local. **The tool never fetches a document it distils**: the engineer supplies
every file, and a missing one becomes a question. The one exception is `fetch-text`, a standalone
research verb outside the document pipeline whose output is never an atlas or library input. A shared datasheet library (owner decision,
2026-11-17) keeps that true: it is a folder the engineer fills, read beside the
sources folder ("Where documents come from").

## Principles

1. **Deterministic first.** Text layers, PDF outlines, embedded schematic
   netlists, SVD files and build artifacts are read by scripts. The LLM gets only
   what they cannot give: prose, tables that text extraction mangles, figures.
2. **The text layer is the numeric oracle.** Every number an LLM writes must be
   found on the page it cites, or be tagged `(derived)`, `(figure)` or `(inference)`.
   A number is read as the page prints it: a minus set off by a space (`- 0.3`) is a sign
   unless a digit, `%` or bracket stands before it (a range, `10 - 90%`); `1,000` and
   `12 000` are one number, but `355 505` (three digits, a space) is two table columns.
3. **Records are the source of truth; markdown is rendered from them.** The LLM
   writes records (JSON Lines), prose and the card. Tables in the markdown tiers
   are rendered from records, so they cannot drift.
4. **Nothing is deleted for failing a check.** A failing fact is kept and marked
   `llm-unverified`. A disagreement between sources is kept as a `conflict`.
5. **Board-independent vs board-specific.** A datasheet distillation knows nothing
   about any board. Wiring (nets, which pins are used, straps) lives only in the
   schematic analysis. The MPN is the join key between the two.
6. **Every atlas is pinned to one target + one firmware commit** and built from a
   git worktree at that commit. The engineer's working tree and build dirs are
   never written. `config` and `dt_node` may *read* a build dir the caller names, and
   say which build answered (owner decision, 2026-10-06: branch work is mostly on
   unpinned builds); `code` and `states` read the sources such a build compiled, wherever its
   `compile_commands.json` says they are. **A target may state that it has no Zephyr board yet** (`no_board = true`
   in `atlas.toml`): its atlas is then pinned to the target and the firmware commit, made with
   no worktree and no west build, and its stamp says there is no build and why. It holds the
   schematic and datasheet side only; "A target with no Zephyr board yet" below lists what it
   lacks and what it keeps in a reduced form.
7. **LLM outputs are frozen by content hash.** A re-run re-verifies; it does not
   re-ask the model. Only changed pages go back to the LLM.

## The skills

| Skill | Input | Output |
|---|---|---|
| `atlas-build` | a sources folder and a repository | the first run of `update`, the engineer's answers, the second look; the atlas of a commit nobody built |
| `atlas-update` | a changed document, schematic, translator or build | the same command again: what a script can redo is redone, the rest is listed page by page |
| `atlas-translate-docs` | the pages `update` lists | their records, sections and cards in `docs/`, checked and frozen |
| `atlas-use` | a hardware question in a repo with an atlas | what the server does not say itself: what to leave open, and `relay` for what the engineer settles |

All four call the `embarch-atlas` CLI for every deterministic step, and a session may invoke any of them
(owner decision, 2026-11-10): the first three no longer carry `disable-model-invocation: true`, so "update the
atlas" said in a session starts `atlas-update` rather than the session following its steps by hand. The flag is
all-or-nothing, so a session may also start one on its own judgement, a trade-off the owner accepted. Most bumps
need no skill at all once `hook install` is on ("Bumping when HEAD moves"). `atlas-use` is the one skill an agent
loads for every hardware question. They ship in the repo's Claude Code plugin, `plugin/skills/`, with the
hooks and the hand-build rules. `install.py` copies `plugin/` to `~/.local/share/embarch-atlas`, a marketplace of one named
`embarch-atlas-local`, and installs it from there into one login, so a checkout that moves changes no session; `--check` compares the
two. It takes out the skill copies of atlas 0.x, but for one edited by hand, and leaves the plugin alone where another marketplace
installed it. Atlas 0.x's installer knows nothing of the plugin, so the way back starts with `install.py --remove-plugin`. The label
hook ends in `|| true`: 0.x has no such verb, and exit 2 would keep a turn from ending.

`atlas-build`'s `reference/map-and-story.md` carries the product story: the LLM drafts it from `story worklist`, every
claim cited, and the session puts the question round to the engineer four at a time; **an LLM agent relays a question
and never answers one**, and records the engineer's answers exactly as given (`story answer`, MCP `story_answer`). The
groups and features worklists carry the engineer-confirmed part of the story (`story`: purpose, chains, tiers), so later
drafts are written toward the core.

## On-disk layout (under `<fw>/embarch/atlas/`, git-excluded)

```
atlas.toml                      project config (below)
inventory/
  manifest.json, manifest.md    every source file: kind, doc_id, parts, doc no., rev, date, pages,
                                sha256, per-page hashes, text-layer coverage, net_info, kind_classified (when
                                the engineer overrode the kind), needs_export (a Word PRD); diff vs previous
  text/<sha256[:16]>.txt.gz     page text of each PDF: a cache keyed by content, outside the manifest (the library's
                                scanned files keep theirs too)
  library-index.json            only with `[project] library`: per library file its size, mtime, sha256 and
                                record, so a large library is not hashed or read again on every run
  matches.json                  every rung result, before any answer, keyed by the documents and the BOM
  missing.md                    the proposed matches to confirm or reject, then questions for the engineer:
                                missing datasheets, errata, declarations, Word PRDs to export; the documents
                                nothing uses
  answers.toml                  the engineer's answers to missing.md (`missing --answer`, `--confirm`,
                                `--reject`, `--kind`; below)
files/<sha256>/<file name>      the copy of every file `doc prep` and `schematic` read, from the sources folder or
                                the library; `doc.json` `path` names it; the tool never deletes one
docs/<doc_id>/                  one per datasheet / RM / PRD / SVD, board-independent
  doc.json                      identity (file, sha256, kind, part, doc_no, rev, pages)
  toc.md, toc.json              outline: section id | title | pages | tier-2 file | tokens
  pages/p<NNN>.txt              text layer per page (pdftotext -layout), 1-based physical page
  pages/pages.json              page classes (image-heavy, figure, equation, table-heavy, register, pua-glyphs,
                                overline) and hashes; running headers/footers/logos ignored; `content`, what the page
                                says without them, tells a changed page from one that moved
  carried.json                  what came over from the previous translation, and the pages left ("Update")
  pages/p<NNN>.bbox.json        word boxes, when a step needs positions
  records/<kind>.jsonl          LLM records, one file per kind (schemas/record.schema.json)
  records/<producer>.jsonl      deterministic records (e.g. regparse.jsonl)
  card.md                       tier 1, <= 1.5K tokens
  s/<secid>.md                  tier 2, <= 4K tokens per file, page-cited
  s/invariants.md               the `check` records (expressions, not numeric claims)
  facts.txt                     one fact per line (rendered from records)
  checks.json                   last check report
superseded/<doc_id>-<sha12>/    the translation of a file that was replaced: the draft its changed pages start from
second-look/                    the queue and batches of the facts a second reader can still settle
update.json                     the last report of `update`
docs/<rm_doc>/                  the reference manual adds: outline.json, worklist.json,
                                availability.json, rm_regs.json, rm_checks.json, vote.md/.json,
                                s/<ch>.card.md, s/<ch>.must.md, s/<ch>.fields.md
docs/<svd_doc>/                 the SVD adds: peripherals.json, s/<PERIPH>.md
docs/<std_doc>/                 a standard adds: worklist.json (the sections asked for: why, pages,
                                content key, status); s/<secid>.md only for those
boards/<label>/                 schematic analysis, one per board PDF
  netlist.json, bom.json        from the embedded Smart-PDF netlist (below)
  nets.md, parts.md             compact line formats for the LLM
  issues.md                     the extractor's issues, one per line with its kind, net, sheet and page (`-` where a kind has none); MAP.md links it
  geometry.json                 the geometric cross-check of the netlist (rung 3), per sheet and pin
  sheet_notes.json              the notes printed on every sheet, as printed, with the parts each names or stands beside ("The hardware import")
  roles.json                    part roles by rule, derived and regenerated ("The map contract")
  groups.json                   circuit groups: engineer-owned, merged on rebuild, never overwritten ("The map contract")
boards/system.json              board instances + interfaces (engineer-declared, with machine scores);
                                power_feeds (engineer-declared: net, from, via, only), shown in MAP.md
boards/straps.jsonl             optional: address/mode straps when no datasheet record exists yet
boards/bindings.json            optional: compatible -> MPN, prop -> pin, extra rails, prop_limits
                                (DT property -> limit record ids, with `times`/`per` for scaled props),
                                dt_intent (node -> why it is okay without a driver: folds dt-no-driver),
                                packages (`<ref>` or `<board>:<ref>` -> the part's package, engineer-declared,
                                as the datasheet's `pin` records `package` name it; absent, the join infers it, see `pin` records)
cache/llm/<key>.json            frozen LLM outputs; second-look verdicts as sl-<key>.json
cache/kconfig/, cache/dt/       a named build dir's kconfig/dt extraction, keyed by the content it came from
cache/footprint/<elf sha>.json  one ELF's sections (objdump -h) and sized symbols (nm -l -S), for footprint and stacks
cache/code/<key>.json           one build's source set for code and states: its compiled units, the headers each
                                included, every file's definitions; keyed by compile_commands.json and .ninja_deps
cache/code/f/<sha16>.json       one source file's definitions, `#if` regions and SMF tables, keyed by its content
.work/<commit12>/<fw basename>  the build worktree
atlases/<target>@<commit12>/
  atlas.json                    the stamp (below)
  build/                        edt.pickle, .config, compile_commands.json, zephyr.elf, zephyr.dts,
                                zephyr.dts.d, zephyr_modules.txt, build_info.yml
                                copied from one image: under a multi-image sysbuild (app plus MCUboot)
                                the application's, picked by `domains.yaml` `default:`, else the app directory's
                                name, else an error naming the pickles found (`kconfig.image_dir`). A build dir the caller names
                                (`buildq.named`) chooses the same way, with the app read from the atlas stamp
  inputs/, inputs.json          netlist and BOM snapshots the atlas was joined against (for diff); the
                                manifest fingerprint and file list, and each netlist's source PDF hash,
                                the join read (`sources`, `source_files`, `schematics`: for staleness;
                                `missing_boards`: declared boards that had no netlist; `answers`: a hash of
                                the confirmed and rejected documents, when there are any)
  dt.json                       pins, devices, buses, IRQ/EXTI from the edt. Pin use is decoded for
                                STM32 (`pinmux`, ports `PA4`) and Nordic nRF (`nordic,nrf-gpio` ports,
                                pinctrl `psels` = `NRF_PSEL(fun, port, pin)`, pins `P0.04`); `pin_decoder`
                                names which, null for any other family, and `checks.md` then says the
                                pin-level checks had no input. Two pin uses have no pin property and
                                are added by the join (`join.derived_uses`), never written to dt.json:
                                an ADC channel's `zephyr,input-*` (kind `adc-channel`; the input is read
                                from the source line's `AIN<n>` macro, since its number's encoding moved
                                between Zephyr versions, then mapped to a pin by the MCU symbol's pin
                                names, else by the Nordic family's AIN table), and a crystal pin
                                (`XL1`, `XC1`, `OSC32_IN` in its symbol name) whose clock node is okay
                                (kind `clock`). A Nordic pinctrl use is compared by its function
                                (`NRF_FUN_n` -> `UART_TX`, `PWM_OUT0`), never by its group label; a
                                function the check does not know is folded, not compared
  used.jsonl.gz                 the platform files the build compiled or read, one row each with its blob ("The platform")
  bindings.json                 every binding file the application image read, as built: compatible, file, project, blob,
                                properties (type, required, deprecated, default, enum), child binding, bus (`join`)
  shell.json                    the Zephyr shell commands the image has (`shellcmds.py`), read from its ELF
  kconfig.json                  every Kconfig symbol: value, assigning fragment, depends on (met?),
                                selected/implied by, the default that applies, where defined.
                                Written by `build` while the workspace's Zephyr is the build's; for an
                                atlas without one, `kconfig-extract <atlas>` writes it from the build dir
                                under the same guard (the stamp's `build.kconfig` keeps the failure text)
  in_use.json                   peripherals: dt-okay / instantiated / touched-by-code
  pins.md, pins.json            pin/net map
  pin_slice.txt                 always-loadable slice (~1.5K tokens)
  checks.md, mismatches.json    mismatch report: checks run and passed, then candidates by class
  codecheck.json, codecheck.md  driver register constants vs datasheet records
  limits.json                   DT limit properties (SI) vs the part's datasheet limits
  second_look_queue.jsonl       facts this atlas uses that still need a second look
  second_look.jsonl             second-look verdicts
  graph.json                    the whole atlas as one graph, for the embarch-ui Atlas tab (below)
  MAP.md                        tier 0, <= 5K tokens, byte-stable: the MCU, boards, parts with their
                                documents, and the documents tied to no part (standards, the PRD)
current.json                    which atlas matches the checkout (target, commit)
features.json                   the product's features and their links: engineer-owned ("The map contract")
map_layout.json                 the last map's footprints and positions, so the next build keeps them; `graph` only
platforms/                      the platform ledger (`ledger.jsonl`), the engineer's pairings (`declared.json`) and every
                                patch file a build read, by sha256 (`patches/`) ("The platform")
measured.jsonl                  the measured plane: one `measurement` record per live finding written back, append-only,
                                above the per-commit atlases so no rebuild touches it ("Live", "Writing a finding back")
MAP.md                          copy of the current atlas's MAP.md: the one stable path the session imports
usage.jsonl                     what lookups returned (find_text pages and doc_section tier=text pages, each with its
                                section; find_fact and register record ids; the pages a part_card cited): write-only,
                                read by `second-look queue --used` and `doc sections --suggest` and nothing else
bump/                           bumping on HEAD moves (below): state.json (each target's last bump: running, ok,
                                stopped or failed, and why), log, moved and handled (the last HEAD move and the last
                                one bumped), worker.pid, update.lock and worker.lock
```

### The stamp (`atlas.json`)

`target`, `board`, `app`, `schematic_boards`, `mcu`, `commit` (full sha), `dirty:
false` (a worktree is always clean), `west` (every project's path, revision and
`head`), `sources` (sha256 of `inventory/manifest.json`), `schematics` (sha256 per
board PDF), `build{...}` with the from-worktree evidence (a target with no board yet has `board: null`
and `build: {built: false, reason, fw, west_topdir}`), `platform` (the Zephyr and modules the atlas was built
on, "The platform" below), `tool` (embarch-atlas version + git sha), `created` (UTC). An atlas is **stale** when HEAD or any source
hash differs, when a document was confirmed or rejected since its last join, or (an atlas with no
build) when `atlas.toml` now names a board for its target; it is
never edited, only superseded. Documents and schematics are what `join` reads, so the
hashes the last join recorded in `inputs.json` stand in for the build's: an atlas joined
again after a document change is fresh.

### A missing kconfig.json

`build` writes `kconfig.json` while the workspace's Zephyr is the build's; if the extraction fails (the
build's Python lacks kconfiglib, say) the stamp records `build.kconfig: "not extracted: <reason>"` and the
build warns. `build` of that commit then says "already built", so the recovery is `embarch-atlas
kconfig-extract <atlas>`: it reruns the extraction over the build dir the stamp names (`.work/build-<target>-<commit12>-<args8>`, where `<args8>` hashes the
board, app and extra args, so a changed argument list gets a fresh directory: west's `-p auto` does not clear a
sysbuild-to-plain cache),
no worktree rebuild, refusing under the same `workspace_mismatch` guard. If the build dir is gone or the
workspace's Zephyr moved, there is no safe route short of `build <target> --force` (a full rebuild), and
the command says exactly that. `config` on such an atlas quotes the recorded reason and names the command.
The stamp is not edited: `kconfig.json` existing is what `config` reads.

### Building from the worktree

The worktree is `.work/<commit12>/<fw basename>`: Zephyr names a module without a
`name:` after its directory, so the basename must match the fw repo's. The fw repo
is itself a Zephyr module and west lists the *main* checkout, so `build` passes
`-DZEPHYR_MODULES=<every other west module>;<worktree>` and then proves the result:
no TU, include path or DTS input from the main checkout (`atlas.json`
`build.from_worktree`). A leak fails the build.

### The platform (`platformlock.py`, `treehash.py`, `platform.py`)

The platform is everything in the image that is not the firmware repo's own code: Zephyr, the west projects the
build draws from, and the patches applied on top of them. Every atlas says which platform it was built on, and
whether that is the one its commit pins.

**The lock** (`platformlock.lock_at`, `schemas/platform.schema.json` `lock`): the commit's own west manifest, read
with `git show <commit>:<file>` where the firmware repo is the manifest repo (basis `commit`; `west config
manifest.path` says which repo that is). Imports are resolved through the projects' clones (`git show
<revision>:west.yml`, the subset of west's rules the atlas follows: `import` as a boolean, a file or a mapping with
`file`, the name and path allow and block lists and `path-prefix`; `self: import`; the first definition of a name
wins; `group-filter` makes a project `inactive`). Each revision resolves in its clone: a SHA or a tag to a commit, a
branch to `floating` (the commit does not say which commit of it), anything the clone lacks to `missing`. The patch
list (`<manifest repo>/zephyr/patches.yml`, the files under `zephyr/patches/`) is read at the commit: each patch's
`module` (a workspace path, a project name or a module name), its `apply-command` (`git apply` and `git am` with their
options; any other command makes its project `unverified`), its class (`backport` when `merge-status` is true or the
path holds `/upstream/`, else `local`) and its sha256 as west computes it (newlines normalized). A listed hash that is
not the file's is the named problem `patch-hash`. With the manifest outside the firmware repo the basis is `none`.
`lock_key` hashes every active project's commit and patch hashes: it is known before the build.

**The basis** (`platformbasis.py`): how firmly the commit's platform is known, recorded in `basis.kind` and never
implied. Where the manifest is a file of the firmware repo, it is always `commit`. Where the manifest is its own repo
(`west config manifest.path` names another repo), the firmware commit pins nothing, so the first of these that
applies wins:

0. `lock`: the commit holds `embarch/platform.lock`, written by `embarch-atlas platform lock --write` (the platform
   HEAD pins, from whichever basis HEAD has, with the patch hashes) and committed by the engineer (`git add -f`: the
   atlas folder is git-excluded). Firm, so a branch-pinned project and a separate manifest repo are exact from then on.
   Where the manifest is a file of the commit, the manifest stays the basis and a lock that disagrees with it is
   `platform-lock-stale` (warning). A declaration still wins over a lock.
1. `declared`: `platforms/declared.json` pairs a firmware commit or range (`A..B`, git's meaning) with a manifest
   commit (`embarch-atlas platform declare <range> --manifest <sha>`); the latest declaration wins. The manifest is
   read at that commit; when the manifest repo no longer holds it (a rewritten, pruned history), from the platform
   ledger's row for that manifest commit.
2. `workspace`, for the commit the firmware checkout's HEAD is: the manifest and patch list as the manifest checkout
   holds them on disk, with the checkout's commit, its path in the workspace (`checkout`), the files that differ from
   that commit (`dirty`) and the sha256 of the manifest and the patch list as read.
3. `recorded`: the newest firm row of the platform ledger for this firmware commit (its whole lock).
4. `recorded-partial`: a row back-filled once from an old stamp's `west[]` heads; it holds no patch list, so only
   revisions are checked and the atlas is never better than `unverified`.
5. `by-date`: the manifest repo's newest commit on its checked-out branch authored no later than the firmware commit;
   `proposed`, so the atlas is never better than `unverified` until a declaration confirms it.
6. `none`.

The platform ledger, `platforms/ledger.jsonl`, gets one row per build: firmware commit, target, basis, manifest
commit, the whole lock, `key`, `lock_key`. Every patch file a build reads is kept by its sha256 under
`platforms/patches/`, so a recorded lock keeps its patches when the manifest repo loses them. Both live in the atlas
folder, which the firmware repo excludes from git: a re-clone loses them (the lock file the repo commits is the durable
answer, later).

**The trees** (`treehash.py`). Nothing is written in an engineer's clone, not even an object's modification time:
no git command that can write an object runs where a clone's objects are visible. The *expected* tree of a project
is its pinned commit's tree (`git ls-tree`) with the commit's patches applied in their listed order, in a scratch
directory that holds only the files the patches touch, read with `git cat-file --batch`. A patch that already
reverse-applies is skipped, as `west patch apply` skips it, and recorded as `carried`; a patch that applies neither way
is `failed`. The *workspace* tree is the clone's index (`git ls-files -s`, so a tracked file that matches an ignore rule
stays), with the files `git diff-files` reports and the untracked ones (`git ls-files --others --exclude-standard`)
hashed by `git hash-object` without `-w`. Both tree hashes are computed in Python, so they equal what `git write-tree`
would print and nothing is stored. A project whose trees differ differs by a `revision` (HEAD is not the pin), a
`patch set` (only files the listed patches touch differ, or the patches are not applied) or a `stray edit`.

**The store** (`modstore.py`): the trees the atlas builds from when the workspace is not the commit's platform. One
per product, outside every west workspace: `[platform] cache` in `atlas.toml`, else `$EMBARCH_ATLAS_CACHE`, else
`~/.cache/embarch-atlas/<fw dir>-<hash of its path>/store`. An entry is a plain directory, no git repository, at
`<store>/<project>/<tree12>/<the project's own directory name>/`, so Zephyr names a module without `name:` as before and
every `code:` address is the one an in-place build gives. Its files are written from the expected tree: each blob read
from the clone with `git cat-file --batch` (nothing written there), the patched files from the scratch apply. The
patched blobs are kept in a bare object repository per project, `<store>/objects/<project>.git`, with no alternates
file. Beside the entry, `<tree12>.tree.json` lists every path with its mode and blob: `verify` hashes the files against
it and needs no object, so an entry stays provable after its clone is re-cloned, pruned or deleted. An entry is written
beside its final place and renamed into it, under one lock file per store, so two builds asking for one entry leave
one whole entry. `restore` rebuilds a removed entry from the object repository and a clone given; what neither holds
is named, with the commit a clone must hold. `index.json` records each entry and whether it is on disk.

**Fetching, keeping the last two, restoring.** A pinned revision no local clone holds is fetched into the store's
object repository for that project, never into the engineer's clone: `git fetch --depth 1 --no-tags <url> <sha, or
the tag>`, with no prompt (`GIT_TERMINAL_PROMPT=0`, ssh in batch mode) and a time limit, from the URL the commit's
manifest gives. It is the atlas's one network action, so it runs only with `[platform] fetch = true` in `atlas.toml`
or `--fetch` on `build` or `update`, and never from the hook's bump; otherwise the project is `mixed` and the finding
and the log say `embarch-atlas build <target> <commit> --fetch`. `run.fetched[]` records project, revision, commit,
URL and destination. After each build the store remembers the build's platform key per target with the entries it
used; entries no longer used by the two most recent keys of any target (`[platform] keep`) are removed, with the
build directory and worktree of the atlas that used them last, and listed in that build's `run.evicted[]`. Their
`.tree.json` stays, so `embarch-atlas platform restore <atlas>` puts them back from the object repository and the
workspace's clones, with the same tree hash; `platform gc` runs the removal alone. A build that fails while no
installed Zephyr SDK matches the built Zephyr's `SDK_VERSION` (same major and minor; `[platform] sdk_roots`, default
`~` and `/opt`) stops as `platform-toolchain-missing`, never falling back to the workspace; a build from the store
whose Zephyr is not the workspace's uses a matching SDK through `ZEPHYR_SDK_INSTALL_DIR`.

**The build** (`build.run_build`, `platform.plan`): before building, the lock and both trees of every pinned project;
a patch that fails stops the build (`platform-patch-fails`, no atlas). A project whose workspace tree is not its
expected tree, and whose pinned commit its clone holds, is taken from the store (`platform.route_through_store`), by
the route the gate recorded (`src/embarch_atlas/data/platform_route.json`, `platformroute.recorded`): `west -z <the
store's Zephyr> build` run from the workspace's top as before, the module list naming the store entries instead of
the workspace's clones, and `-DBUILD_VERSION=` the `git describe --abbrev=12 --always` of the pin in the clone, what
the engineer's checkout of that pin prints (a plain tree has no git to ask). With no recorded passing route, or a
route the atlas does not build by, the build stays in place and the atlas is `mixed`. `ZEPHYR_BASE` is dropped from
west's environment either way. The route is proven after the build, never assumed: the build's CMake cache must name
the planned Zephyr, the module list the planned entries and not the replaced clones, and the used-file ledger must
hold no file from a workspace tree the plan replaced; otherwise the build fails (`built the wrong Zephyr or module`,
`built the wrong tree`), there is no atlas, and `update` records why in `bump/state.json`. After the build every
workspace tree is hashed again and every store entry verified: a project that changed during the build is
`mixed: moved during the build`. One commit built in place and from the store gives one stable `platform` and one
set of `code:` addresses. The stamp's `platform`:

- what the atlas is: `key` (over each project's built tree), `lock_key`, `build` (`exact` when every project's
  built tree is its expected tree, `mixed` when one is not, `unverified` with no basis or a project that cannot be
  checked), `image` (`application`: the application image of a sysbuild), `basis`, `zephyr` (`version` from the
  pinned `VERSION`, `describe` the tag or `git describe`, `fork` when the manifest's URL is not upstream's),
  `projects[]` (`name`, `path`, `root`, `pinned`, `patches[]` with their state `applied` / `carried`, `expect_tree`,
  `built.tree`, `status`, `difference`), `problems[]`;
- how this run made it, `run`: `route` (`in-place` or `store`), `manifest` (`exact`, `differs` or `unknown`: the
  workspace against the lock), `built[]` (each project `from` the `workspace` or the `store`, with its `entry`),
  `fetched[]`, `evicted[]`, the workspace's heads and trees, `moved[]`. `run` is never part of the
  atlas's identity and never diffed.

**The used-file ledger** (`usedfiles.py`, `atlases/<id>/used.jsonl.gz`): after the build, one row per platform file
the build compiled or read, `{image, project, path, blob, role}`, for every image directory of the build (`application`
for the image the atlas describes, the others by their directory). Roles: `tu` (`compile_commands.json`), `header`
(`.ninja_deps`), `dts` (`zephyr.dts.d`), `binding` (the nodes' binding files in `edt.pickle`, read with the build's
Python and the built Zephyr's devicetree package) and `kconfig` (`zephyr/kconfig/sources.txt`). Every path is resolved
through links before it is classified by the longest project root that holds it. A file from the main checkout of the
firmware repo, a binding or a Kconfig source included, fails the build like any other leak, and so does a module list
whose firmware module is not the worktree. Each used file's blob is checked against the project's expected tree: a
file that differs turns `exact` into `mixed` (an edit `diff-files` cannot see, behind `assume-unchanged`, is caught
here); a used file the expected tree does not hold (an ignored file) is counted in `platform.used.unproven`. `key`
covers the projects the application image used, so a project the build never read can move without moving it; such a
project is listed with `used: false` and makes no finding. A project the workspace has and the commit's manifest does
not name is `unpinned`, and `mixed` (`not pinned`) only when the build used it. The ledger never reads the ELF: "used"
means compiled or read, not linked. The file is gzip with no timestamp, so one build's ledger is the same bytes again.

**What the engineer and an LLM agent see** (`platformview.py`). MAP.md's head gains one line under the title,
`Platform: Zephyr 4.5.0 + 1 patch (1 local) · 2 of 4 west projects used · build exact`, and one more only when the
build is not exact (`> **Platform mixed:** <project> differs by <kind> (pinned <revision>)…` or `> **Platform
unverified:** …`). Both come from the stamp's stable part only: no disk size, no time, no workspace state, so one
commit built in place and from the store gives the same bytes. No section is added, so the size cap's leave-out order
is unchanged. Every lookup's `src:` line carries `· platform <key8> <exact|mixed|unverified>`. `join` writes
`bindings.json` and the graph's `platform` and `sw` sections.

**The `platform` and `binding` lookups** (`platformq.py`, CLI `q platform`, `q binding`, and MCP tools of the same
names). `platform` prints the Zephyr version, describe and commit, fork or upstream, patches, `build` and its basis,
the projects the build used with their translation-unit counts and the ones it did not, each project that is not exact,
and since when the firmware has been on this platform; `platform <project>` one project with its patches;
`--timeline` the runs. The timeline walks the firmware commit's first-parent history (at most 400 commits) and cuts it
where the manifest or the patch list changed and the lock key with it: firm only where the manifest is a file of the
firmware commit, else `not known` and left out of MAP.md. The stamp's stable part records `since` (the oldest commit of
the run, its date and its length), which the MAP line ends with. `binding <compatible>` prints the binding as the build
read it, from `bindings.json`: file, blob, properties with type, required, deprecated and default, child-binding
properties and includes.

**What moved between two platforms** (`bindingdiff.py`). The diff between two atlases opens with a `## Platform`
block (`platform.schema.json` `$defs/diff`), read from the stable parts of the two stamps and never from `run`, so two
atlases that differ only in how they were made diff as `platform unchanged`: whether the key moved; each project whose
pin or trees changed, with how many of the files this image reads changed; patches added, dropped and refreshed; the
used files whose blob changed, by directory; the property differences of every binding both images read whose blob
changed (added, removed, moved to or from the child binding, retyped, now or no longer required, now deprecated; a move
is matched by the property's name and says so); and the findings present in one atlas only, in four bins: changed with
the platform (rule class `platform`, an `sw:` address or a `code:` address under a moved project), with the firmware
(`code:fw:`), with both, or not attributed. `platform vs=<atlas>` and `binding <compatible> vs=<atlas>` print the same.

**Lookups on an older atlas** (`platformfiles.py`): an atlas's platform files are read through its ledger, never
trusted by path. `code` and `states` (`codeq.Index.text` and the per-file extraction) read a platform file from its
path only when its blob is the one the ledger recorded; otherwise from git objects, the workspace's clone first, then
the store's object repository; otherwise the lookup prints `platform file not available` with `embarch-atlas
platform restore <atlas>`. The `src:` line says how many platform files came from git objects and how many were not
available, so an answer never shows today's text under an older atlas's line. `join` loads `edt.pickle` with the
devicetree package of the Zephyr the atlas was built with by the same rule: the package under the stamp's Zephyr base
when every file is the pinned commit's, else a copy written from git objects under `cache/dtpkg/<key>/`, else it stops
and names the restore command. A file the ledger does not list (an atlas built before the ledger) is read as before.

**Devicetree properties against the platform's bindings** (`dtprops.py`). The properties the board's own devicetree
sources set (`&label { ... }` blocks of the board directory's `.dts`, `.dtsi` and `.overlay` files and the app's
overlays) are checked against the bindings of the Zephyr the build used: each label's compatible comes from the
Zephyr devicetree files the build read (all of `dts/` when the build failed), its binding from `dts/bindings` with its
includes. A property the binding marks deprecated is `dt-property-deprecated` (warning), the early warning one
release before a build fails on it; a property it does not declare is `dt-property-undeclared` (error) with `now_in`,
the child binding or the other bindings that declare it. When a build fails and the board sets an undeclared property,
the failure is explained by name (`west build failed, explained: dt-property-undeclared: &adc sets ...`), which
`update` records in `bump/state.json`. `platform-toolchain` (info) names a build whose Zephyr SDK is not the one the
built Zephyr's `SDK_VERSION` names. Only atlases with a platform object are checked.

**Version-specific decoding** (`platformdecode.py`, `data/decode.toml`). A layout that moved between Zephyr versions
is a row of one table, keyed by a version range (and a fork, when one needs its own), each with a probe that checks the
row against the image itself. The row whose range holds the built Zephyr's version is tried first, then the others; the
first whose probe passes is used, so an image is read right even when its version is wrong or withheld. When no probe
passes, the row the version names is used and the reading is `decode-unproven` (info): `shell.json` records the
`decoder{table, row, proven, why}`, the `shell_commands` lookup's `src:` line says so, and the rule check lists it. The
version ranges say where a row is known to be used, not where its layout began. Today's table holds the shell's two
layouts: `union-pointer` (a `union shell_cmd_entry` is one pointer, static or dynamic by its section) and
`bool-then-union` (an `is_dynamic` flag, then the union, pointer-aligned). The readers of kernel objects in `flow.py`
read source code, not ELF layouts, so they have no row.

**Findings** (rule class `platform`, `platform.emit` into the violation ledger): `platform-mixed` (warning, not
waivable, subject `sw:<project>`, the kind of difference and up to twenty paths), `platform-unverified` (info),
`platform-floating` (info), `platform-patch-carried` (info: drop the patch), `platform-patch-hash` (warning).

**A preview of another platform** (`platformpreview.py`, `embarch-atlas platform preview <target> --set
zephyr=v4.5.0 [--set <project>=<revision>]... [--atlas <id>] [--no-build] [--fetch]`): the atlas's own commit built
on a candidate platform, with the workspace left where it is. The candidate lock is the commit's lock read again with
each named project at the given revision (`platformlock` resolves the manifest with the edit, so a project the
candidate Zephyr imports follows the candidate's own manifest); the commit's patch list is kept. A basis that holds no
manifest to read again (`lock`, `recorded`) changes the named projects only and says so (`candidate-imports`). The
build is an ordinary `run_build` with that lock: the same store, the same recorded `west -z` route and its proof after
the build, the same SDK choice, into a scratch atlas under `.work/platform-<atlas id>-<key12>/` and a build directory
named with `-p<key12>`; it records no platform-ledger row and no `since`, and its store entries are remembered under
the target's `:preview` keys, so previews keep their own last two and never push a real build's platform out. The
preview's key is the candidate lock's SHA-256 (`lock_key` is its first twelve digits), and its files are
`atlases/<id>/platform/<key12>/`:

1. Before building, after the store made the candidate's trees: the property differences of every binding the atlas's
   image read (`bindings.json`, or computed from the ledger) against the same file in the candidate Zephyr, or the
   binding of the same compatible when the file moved (`bindingdiff.diff_bindings`); and `dtprops.check` of the
   board's own devicetree sources against the candidate's bindings, so a property the next Zephyr no longer declares
   is named with where it is declared now, before a build fails on it. `--no-build` stops here.
2. The build, or its failure explained (`west build failed, explained: dt-property-undeclared: ...`).
3. The findings that differ from the atlas as built. When the atlas was joined, the preview's scratch atlas is joined
   too (a light join, as a hardware configuration is, in a view of copies under `cache/view/`: the primary
   configuration's effective boards when hardware is declared, the atlas's non-build files seeded), so nothing the
   join writes reaches the atlas folder, and its `violations.json` is compared with the atlas's. When it was not, or that join fails, the comparison is the
   rule class `platform` alone (`platform rules`: the platform findings, `dt-property-*`, `decode-unproven`,
   `platform-toolchain`, computed the same way on both sides), and the preview's `violations.json` is the atlas's
   with its platform rows replaced; `platform.json` says which (`findings_from`) and why (`note`).

`platform.json` (`platform.schema.json` `$defs/preview`) holds the candidate, the checks made before building, whether
it built and why not, the stable part of the build's platform object, its headline, and the findings added and
removed. When the atlas has a `graph.json`, `overlay.json` is a patch of it in the form a hardware configuration
uses (`graphpatch.diff`), with the candidate's `platform` and `sw` sections and the preview's violations, so the tab
selects a preview like a configuration. `platform/index.json` lists the previews; the graph's `platform.previews[]`
carries them (newest first; `file` is the overlay, `stale` once a later join of the atlas rewrote the graph the
overlay patches), and each built `--set` preview is a `candidate` run at the head of `platform.timeline`, drawn
dashed. The atlas's own stamp, ledger rows and findings are never written by a preview.

**`diff A B --isolate`** (by hand only: the hook's `update` calls `diff` without it): the cross build, B's commit on
A's platform, made as B's platform preview (`platform of <A>`) from A's whole lock in the platform ledger (its patches
from `platforms/patches/`), so it is one more build from the store. Each finding present in one atlas only is then
measured, not attributed by its addresses: the step from A to the cross build changes only the firmware, the step from
the cross build to B only the platform, so a finding is `firmware` when the cross build agrees with B about it and
`platform` when it agrees with A. A finding that needs both changes is counted with the second step, `platform`; one
cross build cannot tell it apart, and `both` stays empty when measured. The three sides are compared from the same
source (all joined, else the rule class `platform` alone). The diff's platform block then has `isolated: true` and
`isolate{atlas, platform_of, key12, dir, findings_from, why}`; a cross build that cannot be made leaves the
attribution by addresses and says why.

### Which `fw` a process uses

`[project] fw` names the main clone, but a session may run in a linked git worktree of it (the desk's Start
work makes one beside the clone and links the clone's untracked `embarch/` folder and `.mcp.json` into it).
`project.resolve_fw` picks the checkout per process, `atlas.toml` untouched:

1. `EMBARCH_ATLAS_FW`, when set, wins (an explicit override; there is no `--fw` form of it, `--fw` stays the
   configured repo).
2. Else, when the working directory is inside a git worktree of the configured repo (same
   `git rev-parse --git-common-dir`), that worktree's top.
3. Else the configured `fw`, as before.

Every reader goes through it (`fw_dir`: `status`, the staleness check behind every MCP move, `inventory`,
`live`, `build`), so the HEAD the atlas is compared with is the worktree's branch. `status` names the worktree
(`fw: <path> (worktree; atlas.toml names <main>)`; the JSON has `fw_is_worktree`, `fw_configured`).

`build` takes the commit and makes its build worktree from the resolved checkout, but keeps the *configured*
repo's basename for `.work/<commit12>/<basename>` (a linked worktree's folder is named otherwise), excludes the
configured repo from the west module list (west lists the main clone), and counts an input from either the main
clone or the linked worktree as a leak. `atlas.json` `build.fw_checkout` records the checkout used.

The `embarch/` folder is the main clone's in every worktree, so there is **one atlas folder**: a `build` from a
worktree writes the atlas the main clone's sessions read. It is one atlas set pinned to whichever commit was
built last; `status` in the other checkout then reports the atlas stale (commit differs from HEAD) until it
builds its own. One atlas folder per worktree is not done.

### A target with no Zephyr board yet

Bring-up of a new PCB is when the atlas has most to answer and when no west build exists. A target says so
explicitly: `no_board = true` on its `[[targets]]` entry (or `build --no-board` for one run; `update` reads
the entry). A **missing or misspelt `board` is still an error** that names `--board`; `no_board` is never
inferred, and `no_board` with a `board` is refused (drop it once the board exists). `fw` is the only other
required key: no `west_topdir`, `app` or worktree is needed, though a configured west workspace's project list is
recorded when it answers.

`build` on such a target resolves the commit and writes `atlas.json` with `board: null` and
`build: {built: false, reason, fw, west_topdir}`, and nothing else: no worktree, no `.work/` build dir, no
`build/`. The atlas is `<target>@<commit12>` like any other, pinned to that target and commit. `join` then runs
every step that does not read the build. A normal `build` for the same target and commit (the target gained a
board) supersedes it, replacing the directory, and until then `status`, `MAP.md` and the `src:` line's `stale=`
say the target now names a board. `build` with `no_board` against an atlas that was built with a board keeps
that atlas and says so; `--force` replaces it.

**Absent** (never written; `common.NO_BUILD_ABSENT` is the list `MAP.md` and `status` print): `build/`;
`kconfig.json`; `dt.json` and `in_use.json`; `codecheck.json` and `codecheck.md`; `limits.json`; the reference
manual's `worklist.json` (the chapters in use come from the peripherals in use); and the lookups `config`,
`dt_node`, `footprint`, `stacks`, `code` and `states` on the pinned build, which answer that the target has no
Zephyr board yet (`build=<dir>` still names a build to read). `codecheck`, `limits` and `mcu rm-sections` say the same.

**Degraded, not absent** (`common.NO_BUILD_DEGRADED`; each says what it lacks, and an empty cell there is
absence, never a pass):
- `pins.json`, `pins.md`, `pin_slice.txt`: the schematic side stands (package pin, net, far end, datasheet
  pin record, interfaces); the DT use and driver columns are empty, and `pins.md` says so.
- `checks.md`, `mismatches.json`: the checks that read only the netlists, the BOM, the interface mating rules and
  the distillations run (the same set `q mismatch_report` runs before any atlas exists, `mismatch.NEEDS_BUILD`
  being the rest); each check that needs a devicetree, an ELF or driver sources is listed under Not run with the
  reason and never counted as passed. The second look still counts, because the atlas keeps `second_look.jsonl`.
- `MAP.md`: a "No build" section names every absent and reduced output; no peripherals-in-use or RM-chapter lines.
- `graph.json`: the schematic, interface and document layers stand; the code layers are empty and `code_note` says why.
- `register`: the datasheet and SVD answer is whole; its Firmware references section says it is absent.
- The second-look queue: ranks the facts the join reads from the schematic and the datasheets, nothing from the DT.

## Identifiers

- `doc_id` = part or document slug + `@` + revision: `lsw100@04b`, `mcu-rm@6`,
  `bb200@B`, a standard `demo-bus@r2.0v1.1` (invented examples). Slugs are lower-case, no spaces. No revision gives
  `@norev`; a non-PDF source (an SVD) may omit `@rev`. The slug, by kind: a datasheet's
  part when it is a clean part number, else its document number; a reference manual's or
  errata sheet's document number, else its part; an app note's document number; anything
  else, and any of these with neither, the file stem. The **classified** kind decides, so
  an engineer's kind override never moves a doc_id. A package name or a vendor-internal
  number is never a part token. A Word file and the PDF exported from it share a doc_id;
  only the PDF is prepped. `update` finds a translation by content when a doc_id moved
  (`distillation_of`).
- Revision and document number also come from a page-one header block of the form
  `REV. A` / `DOC NO. 001` (upper-case, line-anchored; prose never matches), in the
  manifest and in `doc.json`, when no vendor convention named them. `doc check` prints
  `K did not run` when no record was compared with a column (no MIN/TYP/MAX header).
- **Check K and a table with two side-by-side MIN/TYP/MAX groups.** When the group headers carry a
  condition, K holds a record to the group its `cond` names: a record whose numbers sit in the other
  group is a K disagreement. A header's condition is the set of voltages and temperatures printed over
  its columns (the header band and the bands up to 30 points above it), each normalized to unit and
  value (`VCC = 3.3 V` is (V, 3.3), `-40 °C` and `-40C` are (C, -40)), so spelling and spacing do not
  matter. A group matches when **every** condition in its header is in the record's `cond`; a record
  that names two conditions still matches the group that names one of them, and a header naming two
  is matched only by a `cond` naming both. Exact text was rejected: `cond` is free text
  (`VCC = 5V, TA = 25 C`), and a datasheet's own header prints the same voltage three ways. When no
  group matches (the record has no `cond`, or names a condition no header prints), or the headers
  carry none, K falls back to the group that agrees with most of the record's numbers, as before; in
  the unmatched case the report says so (`K_cond: unmatched`, a per-record and a document warning), because
  that is where a wrong-group number can pass. Conditions are read only from words over the group's own
  columns; one printed once across both groups names neither.
- Pages are **1-based physical PDF page indices** (what `Read(pages=N)` takes).
  The printed label is stored only where it differs.
- Section ids are the document's own numbering (`32.9.5`, `7.6.6`); a title slug
  when it has none. Table ids are the caption's number (`T7-10`).
- Fact ids use native names, never ordinals: `<part>.<kind>.<symbol>[.<cond-slug>]`,
  e.g. `lsw100.ec.VOVP.vbus_rising`, `bb200.reg.MODE.OE`.
- Schematic keys are **board-qualified**: `A:U3`, `A:U3-12`, `B:J2-5`, net `B:3V3`
  (invented examples).
- A citation is short and re-openable: `lsw100@04b p8 fn26` in datasheet tiers,
  `[§32.9.5 p.976]` in reference-manual tiers.

## Records (JSON Lines, `schemas/record.schema.json`)

Common fields on every record: `id`, `kind`, `doc`, `p` (int or [int]; null for
`src` `svd`/`header`), `q` (verbatim quote from the text layer, or a list of them;
null when `src` is `figure`), `src` (`text` | `table` | `figure` | `equation` |
`svd` | `header`), `prov` (below), `note`. A text record with no `q` fails
anchoring and stays `llm-unverified`. Extra fields are allowed.

Kinds and their own fields:

| kind | fields |
|---|---|
| `limit` | `group` (abs, esd, thermal, recommended, ec, i2c, register, application, other), `sym`, `param`, `cond`, `min`, `nom`, `typ`, `max`, `unit`, `fn` (footnote ids), `guar` (production-tested / design / characterization). `±X` is `min: -X, max: X` |
| `timing` | as `limit`, plus `edge` |
| `pin` | `pin` (number/ball, or [number, ball]), `package` (the package this record's pin is for, as the datasheet names it, when one part's pinout changes with its package; absent: every package; the join reads the records for the board part's `bindings.json` `packages` entry plus those with none, and, with none declared, infers the fitted package (the component's `footprint` or `package` text naming exactly one; else exactly one package whose pin names the schematic's symbol agrees with and none it contradicts; else exactly one with as many pin numbers as the part has pins), and reports a pin ambiguous (`pin-package-ambiguous`) when none of these singles one out and the records for its number differ by package, never taking the first), `name`, `dir`, `type` (od, pp, analog, supply, ...), `io` (an MCU pin's I/O structure as printed: FT, FT_fa, TT_a...), `active`, `pull`, `desc`, `flow` (power and supply pins: source, sink, bidir, sense, local, as the pin table states it), `port` (a module datasheet's pad table: the SoC GPIO port behind the pad, `PA4` or `P1.05`; the join gives an unnamed pad this port, see `boards/<label>/netlist.json`) |
| `rule` | `text`, `cond`, `recover`, `steps` (behaviour rule, "OK goes low on fault, latches until EN toggles") |
| `register` | `name`, `addr` (int or `0x..`), `bank` (the page or bank on a part with paged register maps; absent for the main map; check G, codecheck and the live module key a register on `(bank, addr)`), `width`, `reset` (`0b…`/`0x…`), `access`, `summary` |
| `field` | `reg` (the register's record id; a field has no `bank` of its own, it takes its register's), `name`, `bits` ([hi, lo]), `reset`, `access` (SystemRDL vocabulary: rw, ro, wo, rclr, woclr, w1s, rsvd), `enum` |
| `quirk` | `class` (table-vs-table, text-vs-table, text-vs-text, text-vs-figure, figure-only, footnote-condition, silent-default, must, do-not, absence, variant, doc-artefact, not-prod-tested, narrow-condition, provenance), `text`, `refs` (other fact ids) |
| `figure` | `fig`, `caption`, `what` (equations: `src: equation`), `machine` and `states` (a state diagram: the machine it draws and every state on it, as printed; check E wants a `state` record of that machine for each) |
| `strap` | `pin`, `condition`, `value` (address or mode straps; a fixed address has condition `fixed`) |
| `variant` | `mpn` (the orderable part number), `options` (an object of option name to value: `{"vout": "3.3 V", "package": "SOT-23-5"}`; at least one). One record per orderable part, from the ordering table. A `variant` lists the parts; a `rule` is behaviour; a `quirk` of class `variant` flags a datasheet row whose value differs by variant without listing them |
| `passthrough` | `from_pin`, `to_pin`, `when` (transparent-part map: switches, shunts, buffers; one record a pair of pins, each a printed pin name; no `when`: the datasheet states no condition). The fact store holds it as a `tpass` fact of the part's type, with the record's provenance |
| `bus` | `iface`, `byte_order` (lsb-first, msb-first), `reg_addr_bytes`, `windows` ([{from, to, addr, base}]: register ranges per bus address, for a part with more than one), `bank_select` ({reg, values}: the 8-bit page-select register and the value that selects each `bank` the register records state, for a paged part) |
| `check` | `expr`, `expect`, `why` (an invariant the checker evaluates); or `fw_check` with `refs` (the requirement ids it encodes), then `expr`/`expect` are optional ("Firmware configuration against a standard") |
| `requirement` | `rid`, `text`, `fw_relevant`, `modality` (shall, shall-not, should, should-not, may, nice-to-have), `priority`, `order` (PRD), `role` (standard: whom it binds, as printed), `cond`, `fw_check` (a rule over the build's configuration) |
| `conflict` | `refs`, `sources` (`"<doc> <loc>: <says>"`), `text` |
| `applicability` | `item` (a sequence or message name, as printed), `item_kind` (sequence, message), `role` (the column, as printed), `cond` (the condition the table attaches to the cell or its column, as printed; absent: unconditional), `as` (initiator, responder, when the table splits the role), `level` (the cell as printed: Normative, Recommended, Optional, Shall Not, N/A), `table`. One record per table cell; `q` is the row (check L: the item and the level are in it), a column heading or a footnote the cell depends on a second `q` part |
| `state` | `machine` (named the same on each of its state, transition and figure records), `name` (as printed), `entry` (one action each, as printed: a message sent, a timer started or stopped, a counter reset). From the section that describes the state; a datasheet's or reference manual's state machine takes the same kinds |
| `transition` | `machine`, `from`, `to` (state names, as printed: check E wants both to be `state` records of `machine`), `event` (the event or condition that takes the exit, as printed), `trigger` (the message or timer that fires it; absent for a condition alone) |
| `frame` | `name` (the frame as the datasheet names it), `size` (bytes), `fields` (each `name`, `role` status or count, `byte` as an index or `[first, last]` for a count spanning bytes, big-endian, bits `[hi, lo]` within the byte or absent for the whole byte, `desc`, `enum`; exactly one count). The reply a command-then-read part returns, no register map: the bytes in the order they arrive, byte 0 first, bit 7 the most significant. `q` is the layout table or sentence |
| `transfer` | `frame` (a frame record's `name`), `form` (`linear`: `(count - out_min) * (phys_max - phys_min) / (out_max - out_min) + phys_min`), `equation` (as printed), `params` (`out_min`, `out_max`, `phys_min`, `phys_max`, `unit`: a number, or `dt:<property>` for what the board's devicetree node sets: a range or unit the board chooses), `variant` and `when` (`{prop, value}`: the node property that selects this variant, when the datasheet gives several). One per variant; `src: equation` |

`prov` classes: `deterministic`, `deterministic+crosschecked`, `llm-verified`,
`llm-unverified`, `engineer-declared`, `engineer-confirmed`, `measured`. Only `live write-back` writes
`measured` (kind `measurement`, `src` `live`; "Writing a finding back" under "Live"), into `measured.jsonl`, not a
document's `records/`.

**An LLM-written `conflict` stays `llm-unverified` until the second look confirms it** (owner decision,
2026-11-17). Its checks prove only that both quotes exist, not that they disagree, so `doc check` holds a
conflict whose checks pass at `llm-unverified` and says how many it held. It becomes `llm-verified` only
when a `confirmed` second-look verdict is frozen under its current key (`cache/llm/sl-<key>.json`, "Caching"):
the reader is asked whether the passages really disagree and answers supports or contradicts, as for a
quirk, and `second-look record` runs `doc check` again on each document that gained a confirmed conflict,
so the promotion goes through the one rule (`check.new_prov`). A change to the conflict's `text`,
`sources` or `refs`, or to a cited page, is a new key, and the conflict is held again until it is looked
at again. A confirmed conflict with a figure on one side (`src: figure`) stays `llm-unverified`, as every
figure fact does. The second look reaches a conflict wherever it is used: a part's datasheet, an MCU
document for a peripheral in use, and the PRD, whose conflicts every atlas queues because the PRD is tied
to no part. A conflict a producer wrote (`mcu vote`, `doc regparse`: `prov: deterministic`) is not held.
Chosen over letting `doc check` verify it, which would put a reading that may not be a real disagreement
on a card as verified.

A deterministic record and an LLM record may share an id as **twins**; `facts.txt`
keeps both lines and the `register` lookup merges them. `vote` writes its records
under the **RM** doc (each cites an RM page), with `refs` pointing at SVD ids and
the verdict leading `note` (`svd-defect: …`).

### `facts.txt` line format

One record per line, self-describing, grep-complete:

```
<id> <key>=<value>; <key>=<value>; ...; cite=<doc_id> p<N>[ fn<k>]; prov=<class>
```

### Markdown row rules (tier 2)

One condition per row; no merged cells; the symbol and unit repeated on every
row; footnotes pulled onto the rows they qualify (a `note` column) and listed
under the table; native names verbatim; an `aka:` line under each heading for
alternative names (for example "master/controller"). Rendered tables sit between
`<!-- atlas:table … -->` and `<!-- atlas:end -->`, so the prose around them survives
a re-render; `<!-- atlas:covers … -->` declares what a section file covers (exact file
stems first, then explicit covers, most specific id first, then implicit descent from a
file named after a parent section). Token budgets are counted in o200k (real Claude
counts run ~1.4×). Pages no outline entry covers become a synthetic `front-matter`
(contents and lists) or `unlisted` entry, so they never inflate the section before them.
A page is flagged for an image Read when its text layer cannot carry the fact: little
text, a figure (captioned, or a content image over ~10% of the page, or a vector graphic
that is not a text-covered grid like a bit diagram), a math font, or an overlined name
that also appears without the bar.

The prose check (M) anchors every number in `card.md` and `s/*.md` to a cited page. A
tag (`(derived)`, `(figure)`, `(equation)`, `(inference)`) covers the numbers before it in
its clause and those inside its own parentheses; a number equal to a verified record's
value anchors only when that record is on a page the line cites. Rendered structure
(bits, widths, enum keys, check expressions) is not a numeric claim, nor is a step marker
`(1)`, `(2)` inside a clause; a real number in parentheses, `(5 V)`, still is. A cite that names another document (`other-doc p.7`, the shape a conflict row's Sources cell has) is anchored on that
document's page, beside this one's; a number on neither cited page still fails. A non-PDF source
(an SVD) gets only the record-level checks.

## Standards and specifications

A `standard` is a document that binds a role rather than a part: a bus, protocol or power
specification, an IEC/IEEE/JEDEC standard. It has no MPN, so the join never ties it to a board part;
MAP.md lists it under "Other documents".

- **Classification** (`inventory`, before `datasheet`): a standards body's designation in the title
  (`IEEE Std`, `ISO`, `IEC`, `JESD`, `ETSI EN/TS`, `SAE J`, `IPC-`), or a title that says
  "Specification" or "Standard" (not "Product", "Preliminary", "Objective" or "Device
  Specification": vendor datasheets) with a release line on page 1–2 (`Release 3.2, Version 1.2`,
  `Revision 2.0`, `Version 1.1`) and none of a part datasheet's headings on pages 1–3 (absolute
  maximum ratings, ordering information, pin configuration, electrical characteristics). Designations
  in the body text do not count: datasheets cite them for ESD and test methods.
- **Identity**: the revision is the release line, compacted (`r3.2v1.2`, `r2.0`, `v1.1`, an IEEE
  year); the slug is the file stem without its revision and date tokens. No `part`, no `parts`.
- **Lazy distillation**, as for the reference manual: `doc prep` keeps every page's text, the card
  says what the standard covers and which sections are distilled, and only the sections asked for
  are distilled (`worklist.json`, written by `doc sections --add`, by the engineer or after a session
  needed one). A section's unit key is the RM's: section id + its pages' text hashes + procedure
  version, so a frozen section is never redone and a new revision redoes only changed pages.
- **Records**: `requirement` first (one per Shall / Should / May statement, `modality` as printed,
  `role` and `cond` as printed), then `limit`/`timing` for parameter tables (group `ec`, so K runs),
  `quirk`, `figure`. An applicability table (which sequences and messages each role supports, at which
  level) is one `applicability` record per cell, not a requirement per row, so the `applies` lookup answers what
  a role must support with the cell's own word for the level.
  A state machine written one subsection per state is one `state` record per state and one `transition`
  record per exit, plus the state diagram as a `figure` record with `machine` and `states`, so the
  `transitions` lookup answers a state's entry actions, exits and predecessors, and which states react to a
  message or a timer.
  A part with no register map (firmware sends a command, waits, reads a fixed frame) is one `frame` record for
  the reply's layout and one `transfer` record per variant of the count's conversion, so `q decode` can answer.
- **Check W**: a requirement's `modality` agrees with the normative keyword in its quote (`shall-not`
  needs "shall not" or "must not"; `shall` a "shall" or "must" not followed by "not"). A quote
  without one fails W unless `note` says where the force comes from (a table heading). W runs on a
  standard's requirements only: a PRD's take their force from its own tables.
- **Check L**: an `applicability` record's `item` and `level` are both in its quoted row, as whole names (a line
  break inside one is allowed, a longer name around it is not), and the level sits in the record's column: by
  word x-positions, as K does, the level's words in the row (`find_row`) are nearest the heading of the
  record's `role` (of its `as` sub-heading when the table splits the role; a leaf column belongs to the role
  heading nearest it, so headings are expected centred over their columns). A level read from the
  neighbouring role's column fails. It is "not checkable" (never a pass, and not a failure) when the page has
  no word boxes (`no-words`; `--no-pdf` without `pages/*.bbox.json`), the row is not found, a heading is not
  found (`no-header`), the level is not among the row's words, or a footnote (a second `q` part) carries the
  level (`level-from-note`, a conditional cell). The summary's L count is the cells proved.
- **Check E**: a `transition`'s `from` and `to` are `state` records of its `machine` (a name that is a state of
  another machine says so), and every state a `figure` record lists in `states` has a `state` record of the
  figure's `machine`; a figure that lists states and names no machine fails. A `state` record its machine's
  diagram does not list is a warning. L and E run on any document, so a datasheet's state machine (a charger's,
  a peripheral's) is checked the same way.
- **The worklist** (`standard.py`, `doc sections <doc>`): each section with its pages, tokens, why, key and
  status: `todo` (no frozen `s/<sec>.md`), `frozen` (the newest freeze holds that file and no page it cites
  changed), `redo` (frozen, and a page it rests on changed). `--add` of a section already there only adds its
  reason. `doc freeze` uses the procedure version `standard-procedure/1`.
- **Sections from use**: `doc sections <doc> --suggest [--used <log>] [--level N]` ranks the sections not asked
  for and not distilled by how many lookups landed in them: `find_text` hits and `doc_section tier=text` pages
  of that document in the usage log, each credited to the deepest toc section holding its page (`--level`
  credits the ancestor at that level). The engineer adds sections from measured use instead of a guess.
- **The card's section list** is generated: `doc sections` and `doc render` rewrite a block between
  `<!-- atlas:table sections -->` and `<!-- atlas:end -->` in `card.md` (appended under "## Sections" when
  there is none) naming the distilled sections, the ones asked for and not distilled yet, and `doc_toc` /
  `find_text` for every other. `doc freeze` reads the card without that block's body and check M skips it, so
  a worklist change never thaws the card.
- **A cite of another document rests no unit of this one** (`doc freeze`, `freeze.own_cited_pages`): a page
  cite whose preceding token names a sibling document (`other-doc p.7`, the test check M's `split_cites` and
  `find_sibling` already apply) is left out of the unit's pages. The other choice, filing the page under the
  other document, would make a unit rest on pages that `thaw-check` of this document cannot read (it reads only
  this document's `pages/`), so a freeze would need a second set of page hashes and `--from` a second rule. A
  unit that cites only other documents has no page of its own and rests on every page, as a unit with no cite
  does. The cost is that a changed page of the other document does not thaw the unit: its `doc freeze` of that
  document is where that page is read.

### Firmware configuration against a standard (`fwcheck.py`)

A standard's `requirement` record, or a `check` record whose `refs` name requirements, may carry `fw_check`: a
rule a configuration value can break. `join` evaluates every one against the pinned build. Invented example:

```json
"fw_check": {"inputs": {"src":   {"dt": "usb-c-connector", "prop": "source-pdos", "decode": "pd_pdo"},
                        "pdp_w": {"declared": "pdp_w"}},
             "applies_when": "CONFIG_DEMO_SOURCE == 'y'",
             "expr": "all(p.ma <= min(2500, pdp_w * 1000000 // p.mv) for p in src if p.type == 'fixed')"}
```

- **Inputs** say where each value comes from: a devicetree property (`dt` is a node path, label, alias, chosen
  name or compatible, matched exactly and on okay nodes only; `prop` is read from `dt.json`), a Kconfig symbol
  (`kconfig`, from `kconfig.json`, else the build's `.config`), or a value the engineer declares (`declared`). A
  `decode` names a helper applied to the property's value first. A `CONFIG_<SYM>` name in either expression reads
  that symbol with no input: bool and tristate as `'y'`/`'n'`/`'m'`, int and hex as integers, the rest as strings;
  absent, unset and `n` are one value, as `config` reads them, and a symbol the build does not define says so in
  the evidence.
- **Expressions** run in the doc check's invariant evaluator (`check.safe_eval`), widened for this caller only by
  slices, dict literals, the decode helpers and the fields they return. `expr` is true when the configuration
  complies, whatever the requirement's modality. The helpers are per standard and carry its prefix. USB PD's are
  `pd_pdo` (a Source_Capabilities PDO or APDO word) and `pd_sink_pdo` (a Sink_Capabilities one), decoded by the
  public PDO layout into `type` (fixed, battery, variable, pps, epr-avs, spr-avs, reserved), `mv`, `min_mv`,
  `max_mv`, `ma`, `mw` (battery), `pdp_w` (EPR AVS source), `max_w` (EPR AVS sink), `ma_9_15v`, `ma_15_20v` (SPR AVS), the flag bits and the
  raw `peak` and `frs` codes. A field its type or role does not carry is `None`, and a reserved field is never
  decoded: a fixed PDO above 5 V keeps only `mv`, `ma` and (source) `peak`, its vSafe5V flags are `None`. The
  decode was checked field by field against USB PD R3.2 V1.2 and pinned by known words in `tests/test_fwcheck.py`.
- **Where it runs**: a `dt` selector matching several okay nodes runs the rule once per node (each port of a
  two-port product); a rule whose `dt` inputs all read one node runs on that node; any other rule runs once.
- **Engineer-declared values** (`[standards."<doc_id>"]`, "atlas.toml" below) are the values a rule reads that
  the firmware does not state: a port's maximum power, which devicetree node is which port. A table is found by
  the record's doc_id, else by its slug before `@`, so a new revision of the standard keeps it; a port's own value
  overrides the standard's. Evidence marks each `engineer-declared` with the table line it came from. The join
  validates them: a table naming no document, a port whose `node` is not exactly one okay node, a value that is
  not a number, string or boolean are listed under Not run and their values are not used. A declared key no rule
  reads is listed in the section, which is how a misspelt key shows.
- **What the report says**: a rule that ran is a row of `checks.md`'s table, `config vs standard: <rid>`, counted
  per node, its sources the requirement's cite. The section "Firmware configuration vs standards" lists every
  rule and its outcome on each node. A failed rule is a candidate of class `config-vs-standard`: the
  requirement's doc and page, each input's value with the file:line that set it (the line `dt_node` and `config`
  resolve), the declared values, and the record. A false `applies_when` skips the rule and folds it into the
  expected counts with the symbol's value and line. A rule that cannot run (no node matches, no Kconfig, a value
  not declared, an expression error, an absent property its `expr` reads) is under Not run with why, never
  counted as passed. An absent property is `None`, so an `applies_when` may test for it.
- **Another build**: `mismatch_report` with `build=<dir | pinned>` runs every rule in memory against that build,
  writing nothing; the other checks stay the pinned atlas's join.
- A `check` record with a `fw_check` names what it encodes in `refs` (check R resolves them) and needs no
  `expr` or `expect`; doc check X evaluates an `expr` only.

## How a session sees the atlas

**In 1.0** the session loads `embarch/atlas/STORES.md`, the small map each load writes from the store it made (`states.write_map`), and
`.mcp.json` holds the same command as in 0.x, `embarch-atlas --atlas-dir <dir> mcp`, which now serves the six lookups. `init` puts the import of
`STORES.md` in the place of `MAP.md`'s; `MAP.md` stays as 0.x left it. The 0.x server starts only with `--atlas`, `--no-live` or `--without`,
for the eval's 0.x arms. The rest of this section is 0.x's.

- **The map loads every session** (owner decision). `<fw>/CLAUDE.local.md` held
  `@embarch/atlas/MAP.md`. Claude Code auto-loads `CLAUDE.local.md` from the repo
  root and resolves the import relative to it
  (https://code.claude.com/docs/en/memory.md). The MAP is byte-stable, so it stays
  in the cached prefix.
- Between `init` and the first atlas the import would resolve to nothing, so `init` writes a placeholder
  `embarch/atlas/MAP.md` (never over an existing one) saying no atlas is built, not to answer hardware
  questions from memory, and to run `/atlas-translate-docs` then `/atlas-build`. Its first line is not an
  atlas header, so `mark_map` leaves it alone and the first `join` that makes an atlas current replaces it.
- **A linked worktree does not carry the atlas** (the folder is git-excluded), and neither `CLAUDE.local.md`'s
  import nor `embarch/atlas/MAP.md` exists there. The atlas folder is looked up in this order: `--atlas-dir`;
  `<git toplevel>/embarch/atlas` when it exists; else, in a linked worktree whose git common dir belongs to
  a main clone that has one, that main clone's `embarch/atlas` (`common.atlas_dir`, so the CLI and the MCP
  server resolve it with no flag). Outside a worktree nothing changes.
- When an atlas becomes current (its commit equals HEAD), `embarch/atlas/MAP.md` is
  replaced by that atlas's MAP. When HEAD moves past it (or a source changes), `status`
  puts a `> **Stale:**` line first in that MAP with the reasons and `/atlas-update`; the line
  goes once the MAP's atlas is fresh again. `status` runs when the MCP server starts and when an
  atlas skill loads, but a session may do neither, so staleness is also on **every lookup's `src:`
  line**: `stale=<reasons> (HEAD <sha12>)` whenever HEAD is not the atlas's commit or a source
  changed (`stale.py`). It is computed per call and cached on the mtime of `.git/HEAD`, of the ref
  it names and of `packed-refs`, plus the stat of the stamp, manifest, board PDFs and `bump/state.json`: one
  `git rev-parse` when HEAD moves, a few `stat`s otherwise (measured well under 1 ms). A
  `current.json` whose commit is not HEAD is no match; the lookups then read the newest atlas and say
  it is stale. When the last bump to HEAD is running, stopped or failed (`bump/state.json`), a stale atlas
  of that target carries that as one more reason, with the stop's or failure's own words, so the MAP line
  and `src:` say why the atlas did not follow HEAD. **The previous atlas answers until the new one has
  joined**: an atlas that a running bump is still building or joining (its MAP.md not written yet,
  `bump.joining`) is never a `current.json` match nor the newest atlas the lookups fall back to.
- The MAP's reference-manual line reads the worklist of *this* atlas. `join` writes that worklist
  (`update.rm_todo`) just before it renders the MAP, so `update` and a hand-run `build` + `join`
  both list the chapters in use; a worklist left for another atlas is rewritten, not skipped.
- **The MCP server** is registered in a project `.mcp.json` with `alwaysLoad: true`
  (https://code.claude.com/docs/en/mcp.md), so its forty-six tools skip deferred tool search: forty-four lookups, and `story_answer` and `waive`, which write an engineer's answer.
  Claude Code asks the engineer to approve a project server on first use.
- A tool declares `readOnlyHint` only when it cannot change the board, because a host (plan
  mode, an auto-approval rule, a permission classifier, a worker's allowlist) trusts the hint.
  Every lookup but `story_answer` (it writes `story.json`) carries it, and so does `live_stacks`. `shell` carries it because it runs only
  commands that match the `[live] read_only` list (default: `device list`, `kernel thread stacks`,
  `kernel uptime`, `i2c read *`, `i2c read_byte *`; `i2c scan` stays out, it addresses every device
  on the bus) and refuses any other, naming `shell_run`. `reg_read` carries it and refuses
  `allow_clear=true`, naming `reg_read_clear`. `shell_run` (any command), `reg_read_clear` and
  `reg_read_bank` (a page select is a write) declare no hint, so the host asks. The CLI keeps one verb each (it has no hint). Core's hardware
  lock serializes the live calls Claude Code runs in parallel. (Replaces the 2026-10-06 choice to
  give `shell` the hint; field use showed the shell is mostly a write path.)
- `init` writes both files and adds them to the fw repo's `.git/info/exclude`, so no
  tracked file changes.

## Query surface

`query.py` holds the forty-six tools as plain functions returning markdown: `part_card` (`board="all"`
adds every board's refs and nets, a label one board's; no tool documents an empty string as a value: a model
writes `"board": }` for it, and the call never reaches the server. **With no atlas** it still answers a board
MPN: the MPN-to-document join `pins.json` would hold is made from the netlists and `coverage.py`
(`Coverage.part_docs`), refs and nets come from the netlists, and the `src:` line says
`(no atlas built: ...)`; an MPN whose document is covered but not distilled answers with the covering file
and "not translated yet"),
`doc_toc` (`under` takes an id, a title, or a word of a title, which resolves to the one
matching section that holds all the others, else lists the matches; no match lists the nearest titles),
`doc_section` (a toc section with no `s/` file answers its title, pages and the next call, and an RM register
section points to `register`; `part_card`'s and `doc_section`'s `src:` line carries `pdf=<path relative to the
firmware repo>`, because a cite gives only a doc id and a page and a guessed path fails the Read),
`find_fact` (BM25 over every `facts.txt` and the distilled prose of `card.md` and `s/*.md`
outside rendered tables, as `kind=prose` lines; a query term naming one part narrows to it like
`part`; with no `limit`, the best 10 hits scoring at least 0.4 of the top one, and the
header names the query terms no fact contains), `find_text` (the step after `find_fact`: plain words
or a case-insensitive regex over every page of a document's text layer, `pages/p<NNN>.txt`, one block per
hit with the physical page, the deepest toc section holding it, `s/<file>` or "not distilled", the line and
`context` lines; `section=` limits it to that section's pages; the `src:` line says
`<doc> text-layer, <n> pages hits=<n>`. Each answer appends `{doc, section, page, tool}` of the hits it
returned to `<atlas dir>/usage.jsonl`, so undistilled sections can be ranked by use (`find_fact` and `register`
append `{doc, id, tool}` for the records they returned, `part_card` `{doc, page, tool}` for the pages its card
cites, which `second-look queue --used` reads; `doc_section tier=text` `{doc, section, page, tool}`, which
`doc sections --suggest` reads with find_text's); the log is write-only,
never read back into an answer, and a failed write is ignored. A toc gives pages, not lines, so a page
shared by two sections is credited to the deepest, latest-starting one. Measured on a synthetic 400-page
text layer: a symbol, a state name and a table title each answer in 11-14 ms), `applies` (a document's
`applicability` records: `role=` lists every sequence and message for that role grouped by level, strongest
first (normative, recommended, optional, shall not, N/A; each level as printed), each with its `as`, its `cond`,
its table and page; `cond=` keeps the cells under that condition and the unconditional ones; `item=` lists the
item's level for every role; neither lists the roles, conditions, tables and item counts; a role, item or
condition that matches no cell lists the nearest names), `transitions` (a document's `state` and `transition`
records: `state=` gives its entry actions, its exits with the event that takes each (and the trigger when the
event does not name it) and the states that lead to it; `on=<message or timer>` lists, per machine, every
transition whose trigger it is or whose event names it, and the states whose entry actions name it; both narrow
the state's answer to that name; `machine=` narrows to one machine, and a state name two machines share is
answered with the machines and a request for `machine`; a state or a name that matches nothing lists the nearest
names, a part of a name not being the name; neither lists each machine with its states and its state diagram;
a document with no such records names `doc_toc`/`find_text` and the section to distil), `schematic_text` (the same search over the schematic PDFs, which `find_text` cannot reach because they are not
translated documents: `atlas.toml`'s `[[boards]]` name each PDF, `pdftotext -layout` gives every page, and a hit
carries the board, the PDF file, the page and the sheet(s) `netlist.json` puts on it; `board=` limits it. It is a
verb of its own rather than schematic PDFs added to `find_text`'s documents because a schematic has no `docs/<id>`,
toc, section or distillation to hang `find_text`'s hit format on, and a board label plus sheet is the schematic's
address; it reads the PDF per call and writes no usage row), `register` (MCU `PERIPH.REG` or
`<part>.<REG>`, twins merged, rules/quirks/conflicts and firmware references joined; a
register tabled as `<REG>_MSB` + `<REG>_LSB` bytes answers to `<REG>` as one 16-bit view; firmware's
CMSIS struct member (`UCPD1.CFG1`) finds the SVD register at the same address, read from the device header
that `mcu vote --header` recorded in the RM doc's `vote*.json`: no recorded header, no alias),
`pin_trace` (MCU pins, from `pins.json`), `parts` (`board`, `refs`: per reference its MPN, value, tolerance, rating as voltage and power, DNP flag and the net on each pin, one line each, then the references not found on that board; `unknown` where neither the schematic's parameter nor the description carries a field. It reads `boards/<B>/bom.json` and `netlist.json` directly and needs no atlas; a `bom.json` written before the fields existed is read from its description. It exists because a worst-case divider or filter calculation needs each part's tolerance, which `parts.md` once dropped and a session then parsed `bom.json` by hand), `net_find` (every net whose name matches a pattern, across all boards: a case-insensitive substring, or a glob when it holds `*`, `?` or `[`; one line per net, `<board>:<net>  <ref-pin> ...`, sorted by board then net, `board=` narrows. It reads the netlists only, so it needs no atlas, and it is a verb of its own because `net_trace` takes one exact name and a bus family was otherwise a script over `boards/<B>/netlist.json`; its pins are the keys `net_trace` accepts), `net_trace` (any net, part pin or part on any board,
read from the netlists through the join at query time: members across connector mates, then
what feeds the net from datasheet pin records with `flow` only, the feeding parts' enables and
their MCU port or pull, and the datasheets still needed; a part the engineer answered with a generic
card is walked through and its hop marked `[generic card, engineer-declared]`), `mismatch_report`
(a stored atlas's report, as written; `build=<dir | pinned>` runs the `config-vs-standard` rules alone against
that build, in memory, writing nothing; **with no atlas** it runs, in memory and writing nothing, the checks
that read only the netlists, the BOM, the interface mating rules and the distillations' pin and conflict
records: net names across a board connector, DNI parts on the MCU's paths, pulls against the MCU's I/O
supply, the MCU symbol against its datasheet, far-end output level against pin tolerance, driver claims
against the datasheet. Every check that needs a devicetree, an ELF, driver sources or a build (`mismatch.NEEDS_BUILD`) is
listed under "Not run" with what it lacked, never counted as passed; the `src:` line says
`boards/<labels> netlist.json + BOM + coverage + distillations, no atlas`), `config` (a
Kconfig symbol, its full answer; several names, as a list or comma-separated, or `*` patterns,
one line per symbol: value, the fragment line or the select or default that set it, and an unmet
`depends on`) and `dt_node` (a node by path, label, alias, chosen name or compatible), both
taking `vs=<build dir | pinned>`: only what differs from that build (a symbol; a node only one
build has, or a node's status, compatible, labels, property or pin), with both values and where
each side's was set, under a `src:` line naming both builds (`config` reads absent, unset and `n`
as the same value; no name, or `*`, compares everything), `footprint` (flash image and RAM from
the ELF's sections, against the flash, SRAM
and code partition the devicetree's chosen nodes give; the largest contributors by dir, file or
symbol, or the change against another build) and `stacks` (every thread stack in `noinit`, its
size and defining line, and the `*_STACK_SIZE` option it most likely comes from, by inference),
all four from the pinned build or a named build dir (`buildq.py`, `footprint.py`; a named build's
extraction runs only while the workspace's `git describe` equals the build's `BUILD_VERSION`,
else `config` gives the value and the fragment assignments only, each one-line answer marking
`[not given: ...]` what it lacks, and a `dt_node` comparison names the side that cannot load).
Each answer starts with a `src:`
line and is paged at a per-tool token budget with `next=<offset>`. Every lookup takes that
`offset` (function, `q` verb and MCP tool alike; a test walks `TOOLS` and fails for one that
does not), so a cut answer is always continuable. `offset` counts characters of the body, the
text after the `src:` header's blank line; each page repeats the header and is cut on a line
boundary (mid-line only for a line longer than the budget), so the pages' bodies, followed
through `next=` until no truncation line remains, concatenate to the uncut body exactly once.
Two doors call the
same functions: `embarch-atlas q <verb>` and `embarch-atlas mcp` (stdio, `mcp>=2.2`,
optional extra). Files stay the primary door: an agent's own `Read`/`Grep` reach
them for free; the server carries what files cannot.

`decode` (`q decode <DT label> <hex bytes>`, MCP `decode(node, data)`): the reply frame of a command-then-read part, from the bytes the engineer already read (the shell's `i2c direct_read`, say). The label names the device in the join's I2C table (as `reg_read` does), its document's `frame` record gives each status bit by name (an `enum` meaning when the datasheet has one), and the count in decimal; the `transfer` record the node's properties select converts it, its range and unit read from the node (`dt:<property>` parameters), the equation as printed and the pages of both records cited. A count outside `[out_min, out_max]` gives the equation's own value, negative below the minimum, and is said to be below the minimum or above the maximum, never clamped: the case a driver's reading hides. It sends nothing to the board and needs no Core. A part with no `frame` record answers `src: none` and names it; a frame with no `transfer` record, a node property that selects or parameterises it and is not set, or a byte count that is not the frame's `size` answers with exactly what is missing, and the frame's status and count are still printed when the bytes fit. No layout is guessed. Unverified records are marked in the `src:` line.

`rc_timing` (`rctiming.py`; `q rc-timing <board>:<net> [--margin P] [--rail NET] [--gate REF-PIN] [--r-tol P] [--c-tol P]`, MCP `rc_timing`): the worst-case time for a node of one series R and one C to cross the receiving pin's guaranteed level. Charging (the R goes to a rail, the C to ground, the node starts at 0 V) is `t = tau * ln(V / (V - VIH))`; discharging (the R goes to ground, `rail=` names the supply the node starts at) is `t = tau * ln(V / VIL)`. The minimum and maximum are taken over the R and C extremes and both ends of the rail's range. Inputs, each cited in the answer: R and C values and tolerances from `boards/<B>/bom.json` (`bomvals.py`'s fields, no second parser); the rail's range from the `limit` record for VOUT of the part whose datasheet says the rail's pin is a `source` (its min and max, or its nominal with an accuracy record in %); the guaranteed VIH (`min`) or VIL (`max`) from the receiving part's `limit` record, a number of volts or a fraction of the supply (`0.7*VDD`), picked by the pin's name and the supply named in `cond`. **Assumed, and named so in the answer**: a tolerance the caller passes (`r_tol`, `c_tol`) because the BOM has none, and a capacitor's temperature characteristic read from its EIA code (C0G/NP0, X7R, X5R, X7S, X6S, X7T, Y5V, Z5U) in the description, the class table's limits, not a datasheet fact. No margin is added; one passed is printed beside the result. A node that is not one R and one C (naming the parts found), a capacitor to a rail, several receiving pins without `gate=`, or a missing tolerance, regulator fact or threshold is reported as not handled or not computed, naming what is missing: nothing is approximated, no typical value is substituted. Not modelled: resistor temperature coefficient, DC-bias derating, ageing, leakage, the gate's input current; the time is to the *guaranteed* level, the gate may switch earlier. It reads the netlist, the BOM and the records; no atlas build is needed beyond the document join.

`shell_commands` (`shellcmds.py`; `q shell-commands [<root>] [--build DIR]`, MCP `shell_commands(command, build)`, read-only): the Zephyr shell commands the pinned build's image has, read from `zephyr.elf` and never from the sources, so a subcommand guarded by a Kconfig that is off is absent, not listed. `build` writes the inventory as `shell.json` beside `kconfig.json` from the ELF it copies (an atlas without one is answered from its ELF on the spot and says so). The layout is Zephyr 4.3's and 4.4's (`include/zephyr/shell/shell.h`): a `union shell_cmd_entry` is one pointer. A root is such a union in the `shell_root_cmds` iterable section, found by section and not by symbol name (so `i2c` and any other digit-bearing name stays), pointing at a `shell_static_entry` (syntax, help, subcommand set, handler, mandatory and optional argument counts, then `Z_SHELL_STATIC_ENTRY_PADDING`: 24 bytes on a 64-bit x86 image, 0 elsewhere, and the stride walked is that struct's real size). A subcommand set is a pointer to such a union; as in Zephyr's `is_dynamic_cmd`, the section the union sits in says which kind: `shell_subcmds` is a zero-terminated array of static entries, `shell_dynamic_subcmds` a getter. A set made by `SHELL_SUBCMD_SET_CREATE` and filled by `SHELL_SUBCMD_ADD` (`kernel`, `kernel thread`) is no union: it is a zero placeholder object in `shell_subcmds` with the added entries laid after it, and a parent whose subcommand pointer lands in `shell_subcmds` on a zero word is read as Zephyr's `z_shell_cmd_get` reads it, as the array starting at that address, first element skipped, ending at the first null syntax. A help pointer is a plain string or, since Zephyr 4.4's `SHELL_HELP(description, usage)`, a `struct shell_cmd_help` (the 32-bit magic `0x86D20BC4`, then a description and a usage pointer); the description is `help` and the usage is shown after it. A help pointer that does not reach printable ASCII gives an empty help, never bytes. `shell.json` schema 2 adds `usage`. The older layout (a bool before the union) is not read; an image of that Zephyr gives wrong or empty tables, not a flagged error. One call gives a root's table: each subcommand with its mandatory count (the command word included, as Zephyr counts it) and optional count (254 is the raw rest of the line, `SHELL_OPT_ARG_RAW`; 255 is not limited, `SHELL_OPT_ARG_CHECK_SKIP`), help text, handler symbol and, from `nm -l`, the file and line of the table or getter. A dynamic set is not run: its getter is named and, when the name says `device`, every object of the ELF's `device_area` is listed by the name its `struct device` carries; the getter's own filter and the devices' init state are runtime facts and are not evaluated. A build with no shell compiled in gets an inventory that says so. `shell.json` records the ELF's name, size, modification time and hash; the answer says `STALE` on its `src:` line and in the first line of the body when the atlas's copy, or the build dir's `zephyr.elf` it was copied from, no longer matches. `build=<dir>` reads that build's ELF fresh on every call. The inventory is a source `live.py`'s read-only `shell` allowlist could later read; it does not feed it today, because deriving what runs on a board without the host asking from a build could widen it.

`code` and `states` (`codeq.py`) answer from the C sources a build compiled, the pinned build or the
build dir `build=` names, so a variant, a scratch Zephyr worktree with west patches applied or a
version bump answers for its own tree and never for the workspace's. The source set is every unit in
the build's `compile_commands.json` and the headers each included, read from its `.ninja_deps` (exact;
a pinned atlas uses the build dir its stamp names while it exists), else found by following `#include`
through the unit's `-I` paths with every `#if` branch taken (a superset; the `src:` line says which).
Extraction is a deterministic lexer, not a compiler (neither libclang nor a tags program ships with the
Zephyr SDK): comments and string contents are blanked; `#define` lines give macros; top-level braces
and semicolons give functions, structs, unions, enums and their enumerators, typedefs, file-scope
variables, prototypes and `*_DEFINE(name, ...)` objects; every `#if` branch is parsed (a branch that
opens a brace its sibling does not is followed through the first, as ctags does) and each definition
keeps the conditions above it. A query drops what the build's `.config` turns off (`CONFIG_*` terms
only; a condition naming a devicetree macro or a toolchain define counts as compiled) and says how many
it dropped. `code <symbol>` gives each definition's file:line and compiled unit (a header: how many
units included it), the comment block above it and its body with line numbers, then every reference in
the source set as `file:line function`, a definition in several units listing each one; a prototype
is listed as a declaration and shown only when no definition is compiled. `<file>:<symbol>` narrows to
a file, `<file>:<line>` returns the definition holding that line (else the lines around it), `<file>:<a>-<b>`
those lines and the definitions they fall in, a file alone lists its definitions, a `*` pattern lists names,
`a,b,c` answers each item in turn in one call, and `show=def|refs` drops the references or the bodies.
`match=` (a regular expression when it has regex syntax, else words, any of which may match) keeps only
the matching lines of each body, one line either side, `--` between runs and the definition's own name line
kept; on a file it gives the file's matching lines, each run under the definition holding it. `vs=<build dir |
pinned>` compares two builds, both named on the `src:` line with their Zephyr versions: a symbol gives each
definition's counterpart (same file and kind first, then same kind), both sides' file:line and a unified
diff whose hunk headers carry the files' own line numbers, or "same in both builds", or the side it exists
on; a file gives its definitions changed (with their diffs), only in this build, only in the other and the
same, comparing definitions only, never the lines between them. With `match=` a diff keeps only the hunks
whose changed lines match. A diff pages with `next=` like any answer. `states <table | directory | file>` reads `SMF_CREATE_STATE` tables, the designated index
naming each state, and gives one row per compiled state: parent, initial, entry/run/exit with
file:line, and the states each moves to. A move is `smf_set_state(ctx, &table[X])`, or a call to a
setter, a function whose body sets the table's state from one of its parameters (`pe_set_state(dev,
X)`), or one call level down through a helper whose own body moves (marked `via <helper>`); calls in a
branch the build turns off are dropped, and a target the build's table lacks is marked. A file newer
than the build (its `zephyr.elf`, else the stamp's `created`) is marked changed since the build: the
answer then shows the file as it is now. Measured on an upstream Zephyr v4.4.0 USB-C sink sample build
(140 units, 593 files): the first index takes 1.5 s, a cached lookup well under 0.1 s in the server.

### `refs`: the lists in one read (`refs.py`)

`embarch-atlas refs [--json] [--atlas-dir D] [--atlas <id>]` prints what the lookups answer one at a time (`doc_toc`, `config`, `dt_node`) as three lists, so a tool that wants all of them re-implements neither four file shapes nor the rule for which atlas is current. It is read-only and quiet: no model, no network, no `usage.jsonl` row (that log records lookups an agent made; this is a list), nothing written. CLI only, not an MCP tool, so the tool count is unchanged. Without `--json`, a header line and one count line per list.

`--json` prints one object: `{"atlas_refs": 1, "atlas_dir", "atlas", "commit", "stale", "sections", "symbols", "nodes"}`.

- **Sections** come from every translated document under `docs/`, which exist without a built atlas, through the same `query._toc_rows` as `doc_toc` (a datasheet's `toc.json` `sections[]` and a reference manual's `outline.json` `entries[]`): `{doc, kind, part, id, title, level, page}`, `page` the first physical page, `kind` and `part` from the document's `doc.json`. A row with no id is skipped.
- **Symbols** and **nodes** come from the current atlas only: `{name, prompt, type}` from `kconfig.json` (`name` without `CONFIG_`, `prompt` null when the symbol has none), and `{path, labels, compats, status, aliases}` from `dt.json` (`aliases` the `aliases` names that point at the node). Both are sorted. An atlas built before `kconfig.json` existed, or with no build, gives an empty list.
- **Which atlas**: `common.atlas_dir`, so a linked worktree reads the main clone's atlas, and `query.current_atlas`, the one `current.json` says matches HEAD, else the newest. `commit` is that atlas's own, not HEAD's.
- **A stale atlas still answers**; `stale` holds the reasons `stale.reasons` gives the lookups' `src:` line (empty when fresh).
- **No atlas folder** (or not in a git repo with no `--atlas-dir`): `atlas_dir`, `atlas` and `commit` null, empty lists, exit 0, so a caller reads "no atlas" without parsing an error. A folder with documents but no atlas: `atlas_dir` set, `atlas` null, sections only.

Time, measured on the synthetic test fixture (three sections, two symbols, ten nodes) on 2026-11-25: 2 ms in process once warm, about 0.55 s for the CLI, nearly all interpreter and import start. Not measured on a real atlas: none was on this machine.

## The whole-atlas graph (`graph.json`)

The query surface answers one question at a time; a map needs everything at once.
`graph.py` writes one file per atlas, read by embarch-ui's Atlas tab and by nothing
that decides anything. It holds no new evidence: every status and citation comes
from a file `join` or `secondlook` wrote. The file is **schema 2**: the fields below, which
schema 1 already had, plus the map ("The map contract"), which `floorplan.py` adds from
`roles.json`, `groups.json` and `features.json`.

- **Layers** (served as vocabulary): external, app, middleware, drivers, SoC
  peripherals + MCU pins, components + signals. The devicetree is not a layer; a
  DT node is the label on an edge.
- **Code model, from the build's ELF.** `nm -l` places each function in a file, and
  the file names its module: `apps/<app>/**/<file>` (app), `lib/<name>` (middleware),
  the driver's directory (drivers, named after the compatible it implements), the
  in-tree Zephyr driver file or subsystem (shown only when firmware reaches it or the
  DT instantiates it). `objdump -d` gives direct calls, by address, so two static
  functions sharing a name stay apart; a literal-pool word that points at
  `__device_dts_ord_<N>` is a device use, and one that points at a function is a
  callback registration (a dependency). Kernel, arch and HAL code are not modules.
  The ELF keeps the absolute paths of the machine and folder it was built in. A path under
  neither the worktree nor the Zephyr base is **remapped by its trailing part**: when
  `build.worktree` is relative (`.work/<commit12>/<repo>`), the part of the path after that
  sequence is taken as the file under the worktree, so a copied atlas folder still finds its
  modules; the remap is tried before the firmware repository's own root, because the old
  worktree usually sits inside that repository (`<repo>/embarch/atlas/.work/...`) and would
  otherwise resolve there to a path no module rule knows. When the ELF names source files and still none lands under the worktree, the code
  model **stops** with a sentence naming the first such path and `build.worktree`, so `join` and
  `graph` exit non-zero instead of writing an atlas with no firmware module (a plain copy used
  to lose every module silently).
- **Edges:** `call`, `device` (labelled with the DT node), `bind` (driver to part,
  from the I2C identity join, else from a node whose gpio pins all reach one part),
  `bus`, `periph`, `gpio` (the property and its flags), `pinctrl` (the function),
  `net` (MCU pin to far-end part, with the net), `pad` (MCU pin to its package),
  `mate` (board-to-board), `ext` (external system to its connector).
- **Nets** per board, with `rail`/`ground`, `mates` across a declared interface,
  and `fw` (the MCU port and the DT uses) wherever the MCU drives the net directly,
  through a series part or across a connector.
- **Symbols.** Every part gets a generic shape by refdes prefix and BOM text
  (resistor, capacitor, inductor, ferrite, diode, LED, TVS, fuse, crystal, switch,
  net tie, test point, transistor, IC, connector) and pin offsets: two-pin parts
  upright with ground down and the anode up; a box puts supplies on top, grounds at
  the bottom, an MCU's ports split by letter, otherwise datasheet direction (`out`
  right) or pin order. Same-name same-net pins merge into one stub. A three-pin
  transistor without pin names is a numbered box, never a guessed G/D/S. The part's
  label position and drawn extent are computed here, so the packer and the browser
  agree.
- **Clusters** are a hint for the feature draft and are no longer drawn (`clusters_use: "draft-hint"`): deterministic Louvain over modules, MCU pins,
  peripherals and anchor parts (ICs, connectors, transistors), weighted by edge kind,
  with signal nets shared by at most six anchors linking parts. Hubs (the MCU,
  mated connectors, in-tree Zephyr modules, peripherals) go to their strongest
  neighbour's cluster; the MCU and mated connectors get the first column. Small parts
  are satellites of one anchor: the one they share a signal net with, else the nearest
  on the same schematic page (`geometry.json`). A cluster is labelled after its
  drivers, else its modules, else its ICs' part numbers: a fact about the graph, not a
  name for a feature.
- **Layout** of the code layers: one column per cluster. A part's `x`, `y` are its place on
  the map, below; `layout.bands` is one band per board spanning the whole map, kept so a
  schema-1 reader still draws the file.
- **Problems:** `check`-severity candidates (`M<n>`) and, per document, facts whose
  second look ended `unresolved` or `conflict` (`U<n>`), each with the entities it
  marks and one row per evidence line: `{src, says, cite}`. A cite is
  `{t: "code", root, path, line}` or `{t: "doc", doc, p, sec, file, card, box}`; a
  schematic page is the doc `sch:<board>`, its box the part's pin extent in PDF
  points. `info` candidates are listed by class, never as problems.
- **Docs:** every translated document and board schematic with its PDF path, so a
  reader can render a cited page without parsing anything.

## Schematic ingest ladder

First match wins; each rung cross-checks the one above.

1. Native EDA project, when supplied: today only as a read-only cross-check, `cad` (below), which writes no atlas
   state and does not feed `schematic` or `join`; it is not yet an ingest source.
2. **Embedded PDF netlist**: Altium Smart PDF bookmarks (`Sheet > Nets > NET >
   Pins > REF-PIN`) and component-parameter JavaScript popups (MPN, value, DNI).
   A bus entry's member nets (`Nets > D[0..7] > D0 > Pins > U3-12`) are nets of
   the sheet like any other; the bus entry itself is no net. A net
   whose children are pin bookmarks with no `Pins` group (`Nets > 3V3 > R5-2`, a
   PCB assembly page: the layout's view of the net) is not read into the netlist,
   and `issues` says so per sheet (kind `net-pins-unread`).
   Invisible anchor words (`PI<ref>0<pin>`, `CO<ref>`, `NL<net>`, `PO<net>`, `_`
   written as `0`) give positions. A popup goes to the part whose pin anchors
   its rectangle (the part's body) holds, else whose designator anchor it holds.
   A part with no anchor word of its own takes a popup by its printed
   designator: designators and free popups are paired one to one so that the
   summed distance from each designator's centre to its rectangle is least,
   within `DESIGNATOR_REACH` (40 pt), because the nearest-first pick swaps
   neighbours whose designator sits closer to the next part's body. A pair whose
   designator sits as near another popup's rectangle is an `issues` line (kind
   `popup-ambiguous`), and a page with popups left over names them and the parts
   left with no popup (kind `popup-unmatched`). A not-fitted mark printed as a
   word (`DNF`, `DNP`, `DNI`) inside the smallest popup rectangle holding it is
   DNI evidence (`printed DNF`). A PDF without net bookmarks makes `schematic`
   exit with a request to re-export with "net information" and "component
   parameters" on.
3. **Geometric tracing on the vector PDF** (`geom.py`: union-find over wires, T-junctions
   connect, crossings never do unless dotted, a wire drawn hopping over another in two arcs goes on beyond it; labels, port edges, power-port groups; the
   house style is a detected parameter set). Today it runs as the cross-check of rung 2:
   each net and pin is marked `crosscheck: agree | disagree | geometry-missing`, `method`
   gains `+geometry` when nets agree and none disagree, and disagreements go to `issues`.
   A pin's `crosscheck` covers its whole sheet net; `disputed: true` marks only the pins a disagreement is about: those
   outside a split net's largest traced group, pads stacked on one point counting once (both halves on a tie, none when no group holds half of the net: the
   trace fell apart), and those of the smaller of two nets the drawing joins (both on a tie). A pad with `disputed` or
   `outline_net` enters the fact store as `proposed`.
   Geometry changes the outline's netlist in one case only, a power-port name conflict: a
   sheet net that geometry splits, where one wire group carries one drawn power-port name
   other than the net's (no net label or port, no pin of a third net) and another group
   carries the net's own name as a power port. That group's pins move to the drawn name,
   each keeps the outline's net as `outline_net`, and a `geometry power port` issue says so.
   A pin with `low` confidence, or traced to the same point as a pin of its part on another net, never moves, and is no
   evidence in the cross-check (`geometry-missing`). Pads of one net stacked on one point are ordinary evidence.
   Neither is a wire group on a power symbol whose name the sheet does not print, when it would only split its net: what
   else it joins is unknown, so its pins read `geometry-missing`. With pins of two nets it is still a conflict.
   A no-connect marker (a small thin red cross; another tool's style goes undetected) on a pin's hot end or on the free
   end of its wire sets `no_connect: true` on the pin, only when the pin is alone on its traced net and the netlist gives
   it no net or a one-pin net; on a pin that connects it is an `issues` line (`no-connect-on-net`). The field is never
   false: without it, whether a marker is drawn is unknown. The fact store's pad carries it as `no_connect`.
   It is not yet a fallback for a PDF without an embedded netlist: pin identity still comes
   from the anchor words.
4. Vision on crops (Claude Code `Read` of a rendered crop), facts `llm-unverified`
   until matched.

Multi-part symbols (`U7A`/`U7B`) fold into one physical part. Interfaces between
boards are **proposed** with a score (net-name agreement k of n under each
candidate mating rule) and **confirmed** by the engineer.


### Native EDA project: `cad` (ladder rung 1, read-only)

`embarch-atlas cad` reads an Altium project's `.SchDoc` sources and prints what `netlist.json` holds for a PDF,
so `tasks/atlas/083` can compare the two. It is a **cross-check, not an ingest source**: it writes nothing under
the atlas dir and neither `schematic` nor `join` reads it. CLI only; there is no MCP tool, so the lookup count
stays 23.

- **Container.** `olefile` (optional extra `cad`, also in `dev`) opens each `.SchDoc` and its `FileHeader` stream;
  it is imported lazily, and without it the verb exits 2 with one line naming the extra. No compound-file reader
  is written here.
- **Sheets** are the `.PrjPcb`'s `[DocumentN] DocumentPath=` entries ending in `.SchDoc`, never a directory glob
  (a stray `.SchDoc` on disk is not read). **`--rev`** reads every file with `git show <rev>:./<path>` from the
  project directory; it never checks out, writes or fetches.
- **Records** (from the issue, run on real files by a throwaway script): 1 component, 2 pin, 17 power port,
  18 port, 25 net label, 27 wire, 34 designator, 41 parameter. Pins and parameters follow `OWNERINDEX`; only pins
  whose `OWNERPARTID` equals the component's `CURRENTPARTID` are kept. Records of one designator fold into one
  physical part (a multi-part symbol is several records), its `unique_ids` and `part_ids` listing each.
- **Connectivity, per sheet.** Wire vertices join; any point lying on a wire segment joins that wire
  (T-junctions, and a label or pin end mid-wire); net labels, power ports and ports attach at their location; a
  pin attaches at either end. A net is named by its power port, else net label, else port, else Altium's
  `Net<ref>_<pin>`; several names on one net are kept in `issues`. Across sheets `smartpdf.join_board_nets`
  joins by net name and by port name, so the output is comparable to the PDF's. Hierarchical sheet entries are
  out of scope (EMB-112).
- **Variants** live only in the `.PrjPcb`: `[ProjectVariantN]` `VariationN=Designator=..|UniqueId=..|Kind=1`.
  A variation matches the component whose unique ID equals its `UniqueId`, not its designator; one whose ID is no
  longer in the schematic is listed as `unknown_unique_ids`; a designator that differs from the matched
  component's current one goes to `issues`. Other `Kind` values are noted in `issues` and not read.

**Unverified against a real `.SchDoc`** (each is an assumption, marked `ASSUMED` in `cad.py`; the owner-side debt is
one run on a real project, and a real file may disagree with any of these):

1. The `FileHeader` length prefix: 4 bytes little-endian, high byte a flag (0 text, otherwise binary and skipped),
   low 24 bits the body length; the body is NUL-terminated Windows-1252. `%UTF8%`-prefixed keys are not read.
2. The first record (a `HEADER` key) is dropped, and `OWNERINDEX` counts from 0 over the records after it.
3. Coordinates: `LOCATION.X` in whole units plus `LOCATION.X_FRAC` in 1/100000 of a unit, both integers.
4. A pin's two ends: `LOCATION` is one end; the other is `PINLENGTH` (whole units) away in the direction the
   low two bits of `PINCONGLOMERATE` give (0 +x, 1 +y, 2 -x, 3 -y).
5. A port, net label and power port attach at their `LOCATION` point alone (a port's extent is not used).
6. Part number and value come from parameter (record 41) `NAME`s: part number from `MPN`, `Manufacturer Part
   Number`, `Part Number` and close variants; value from `Value`, else `Comment`. A part with neither shows `-`.
7. The designator is record 34's `TEXT`, and two records of one designator are parts of one physical part.
8. `.PrjPcb` is an INI file; a variant's name is its `Description=`; `Kind=1` is not fitted; a unique ID may be
   written as a path, and its last backslash segment compared case-insensitively is the ID.
9. A wire's crossing of another wire's interior with no vertex there joins it (as the task specifies for any
   point on a segment); Altium itself may need a junction there.

The tests build a project from a test-only compound-file writer (`tests/schdoc_synth.py`: version 3, no mini
stream, so every `FileHeader` is padded above the 4096-byte cutoff), with `olefile` opening the result as the
check on the writer. It proves the reading logic against the assumptions above, not against Altium.

### `board-diff`: the CAD read against the PDF netlist (CLI only)

`embarch-atlas board-diff --cad <project> --board <label> [--rev] [--variant] [--json]` (`boarddiff.py`) compares
`cad.read_project` with `<atlas>/boards/<label>/netlist.json`, through the joined board nets (a name matches when it
equals the other side's or is among either side's `aliases`), never per sheet. It writes nothing and is not a
lookup, so the lookup count stays 23. Exit 0 / 1 / 2 (clean / differs / refused).

- Parts: present on one side only; `mpn` or `value` differing (case and whitespace ignored; a side that has none is
  not a difference). Pins: on one side only, for parts both sides list.
- A PDF net and a CAD net holding the same pins (restricted to pins both sides list) under different names are
  one **name-only** difference, not pins moving. If the PDF's is auto-named and the CAD's is not, it is reported as
  named by the CAD and is not a difference; if the CAD's is auto-named and the PDF's is not, it is one.
  Remaining pins whose nets differ are reported per pin.
- `--variant`: the CAD's not-fitted parts that the PDF shows as fitted are listed on one line and **do not**
  count toward the exit code, since a PDF never shows variants.

### `boards/<label>/netlist.json`

```json
{"board": "B", "source": {"file": "...", "sha256": "..."}, "method": "smartpdf-outline", "translator": "<16 hex>",
 "sheets": {"<sheet>": {"page": 3, "parent": null}},
 "components": {"U3": {"mpn": "...", "value": "...", "dni": false, "dni_evidence": [], "parts": ["U3"],
                       "sheets": ["..."], "pins": {"1": {"name": "PA0", "name_source": "pdf-text", "net": "NET_A"}}, "pages": [7]}},
 "nets": {"3V3": {"pins": ["U3-19", "R5-1"], "sheets": ["..."], "labels": 4, "ports": 2, "auto": false,
                  "aliases": ["NetC4_1"]}},
 "counts": {"geometry": {}}, "issues": []}
```

**Pin names and where they came from.** A pin's name is the visible word the PDF prints just past the
end of its anchor, on the pin's axis, for parts with 3 or more pins (`MIN_NAMED_PINS`); a module whose pad
names are not in the PDF's text keeps `name: null`. `boards/<label>/pin_names.json` is the engineer-owned
overlay for those: `{"board", "pins": {<ref>: {<pin>: {"name", "prov", "note"}}}}`, written only by
`declare-pin-name`, never by `schematic` (as `system.json`'s `interfaces` are never overwritten). `prov` is
`engineer-declared`, `engineer-confirmed`, or `llm-unverified` (a name read off a rendered crop, ladder rung 4,
until the engineer confirms it). `netlist.json` is the merged view every later step reads: each named pin
carries `name_source`, `pdf-text`, `text-layer` or `overlay:<prov>`, so a hand-typed name never looks like a printed one.
**Text-layer recovery.** A module symbol often prints its pad names as rotated words inside the outline, in a
row beside the pad-number row, so no word sits just past the anchor. After `pin_name_for`, `recover_pad_names`
reads the page's visible words for each pad of a 3+-pin part still unnamed: a pad on a vertical anchor (top or
bottom row) takes the rotated words that share the x column of its printed number or of its anchor (the pin
line), on its half of the outline; a pad on a horizontal anchor takes the upright words on its row, on its side of
the outline. Words stay inside the symbol's outline (the popup rectangle, else the pad extent), and a number,
designator, the part's comment, MPN or value, and any pin number of the part are never names. A BGA symbol shows
why each of these holds: its ball numbers sit beside the pin line, so the top row's numbers share the number
column of the bottom row's, while a ball's name is centred on its pin line and, on the bottom row, its text box
starts a little inside the anchor, so `pin_name_for` misses it; read without the three, a bottom ball took the
top ball's number above it as its name (measured on one real export: 16 bottom balls of one MCU's ball-grid
package). One candidate is a name, written
with `name_source: "text-layer"` (a PDF-text name never gets this; an overlay entry still fills what stays blank);
none or several leave the pad blank and put `<sheet>: pad <ref>-<pin> has no name: <reason>` in `issues` (kind
`pad-name-unpaired` in `issues.md`). `counts` gains `pins_named_from_text_layer` and `pins_unpaired_text_layer`.
`pins.md` prints a recovered name as `NAME (text-layer)`, and `pin_trace` carries `pin_name_source`. The
pairing is by geometry only, so a reader treats it like an overlay name: a drawing's text, not a printed pin name.
**What `checks.md` says about a pad left unnamed.** A pad the netlist gives a net and no pin name is skipped by every
check that joins through the name (the DT column, the datasheet pin, the far end). Two fallbacks give such a pad a
port anyway: a net named after the port (`P1.05/RX`, a whole segment; `pins.md` prints `P1.05 (from net name)`, `pins.json`
`port_source`), and the datasheet's pin number. A module's own pad table is the first of them: the module datasheet's
`pin` records carry a `port` field (`PA4`, `P1.05`), the SoC port behind that pad number, for a pad whose `name` is the
module's (`IO7`) and not the SoC's. `build_pin_map` takes a pad's port in this order: the symbol's pin name, the pad
table's `port` (`port_source` `module pad table`, `pins.md` `P1.03 (from module pad table)`), the datasheet's pin number
as a port-shaped name, a net named after the port. The symbol wins over a pad table that disagrees (it is what the board
is drawn to, and a wrong `port` on a record is the likelier slip); `pins.json` then carries `port_conflict` and `pins.md`
prints `(pad table says P0.09)`. The record is keyed to the module by the document that covers its MPN, and by `package`
as any pin record. The `atlas-translate-docs` datasheet procedure tells the translator to write `port` for each pad of a module's pad
table, normalised as above (`reference/datasheet-procedure.md`, the pin records); the record schema's `port` pattern rejects a malformed one. Not
exercised on a real module datasheet: only synthetic records are tested. A non-rail pad with none of
the four shows `(no port: <why>)` in `pins.md` (`port_why` in `pins.json`) naming the remedy, a `pin_names.json` entry or
a `port` on the module's pad-table record, instead of a blank cell. `mismatch.run` lists each one as a `pad-without-name` candidate naming the part, pad and net, and counts them in
the check `MCU pads with a net have a pin name`; a pad named from the text layer or an overlay is named, so it is not
one. A DT pin (a `uses_by_pin` key) that no row's port matches is a `dt-pin-unresolved`
candidate naming each DT node and property, counted in `DT pins resolve to a schematic pad` (a build is needed, so it is
under Not run without one): a pin check that could not run reads as unresolved, never as passing. The two are the
atlas's own report of what the ingest puts in `issues.md`. Tested on synthetic netlists and PDFs only; whether a
real board's unnamed pads are the shape `recover_pad_names` handles is for its ingest to say.
A PDF-text or text-layer name wins over an `llm-unverified` or `engineer-confirmed` entry, which is left unused
on a pin the PDF names. An `engineer-declared` entry corrects a name the PDF got wrong: it replaces it, and the
pin keeps what it replaced as `replaced: {name, name_source}`, put back when the entry goes. A re-run of `schematic`
re-applies the overlay, so its names stay in effect; `join` reads `netlist.json`, so `part_pin_name`,
`pin_trace` and the pin map see them (`pin_trace` marks an overlay name with `pin_name_source`). `counts`
gains `pins_named_from_overlay` and `pins_unnamed_on_3plus_pin_parts`, and `schematic` prints both beside
`pins_named / pins_on_3plus_pin_parts`.

**How nets join.** Each sheet's `Nets > NET` entry is a sheet net. Sheet nets of the same name are
one board net (Altium joins those through ports, sheet entries and power ports). Sheet nets that carry
a port of the same name on different sheets are one board net too, whatever each sheet calls the net;
the join is transitive. The joined net takes the first of its names, in natural order, that is not
auto-named (else the first name), and the other names are listed in its `aliases`; every query reads
the one net with the pins of all its sheets. A port that sits on a net, has no partner (the same port
name on another sheet, a sheet-level port of that name, or a net of that name on another sheet) is an
`issues` entry. The geometric cross-check (`geom.py`) still compares per sheet and per name, never
across a port, so its `crosscheck` mark on a joined net is the picked name's sheet net only.

**Buses.** The outline puts a bus under `Nets` as a node of its own (`B[1..8]`) whose children are its member
nets (`B1` ... `B8`, each with its own `Pins`, `NetLabels` and `Ports`). Each member is a sheet net and joins
like any other; the bus node is not a net, and a member reached through its bus is not reported as joined only by
a net label.

**Multi-channel designs (Altium repeated sheets).** One sheet placed N times under a parent shows in the outline as
N sheets of the same `.SchDoc`, `<symbol><k>` for channel k, and the parent page prints `Repeat(<symbol>,<first>,<last>)`
on the sheet symbol and `Repeat(<entry>)` on each sheet entry it repeats. A channel copy's parts, nets and ports
carry the channel suffix (`Q4.3`, `NetQ4.3_1`, port `VLV_ON.3` for entry `VLV_ON`); hard-annotated parts and global nets
(power ports) do not. Each copy's parts stay distinct parts (`Q4.1` ... `Q4.8`, one MPN each). Every port of a copy
must end in one suffix, a separator (`.` or `_`) then the channel number or the room name; `netlist.json` records it
under the sheet as `channel: {of, index, tag}`. A port joins the parent at its entry: a repeated entry feeds the
parent's bus named after it with one member per channel, and channel k in the repeat range takes the bus's k-th
member in its own range (`VLV_ON.3` joins `VLV_ON3` of `VLV_ON[1..8]`); any other entry is one parent net every channel
shares (`VLV_FAULT.1` ... `VLV_FAULT.8` join `VLV_FAULT`). The joined net takes the parent's name, its channel names
going to `aliases`. A channel the outline lacks, a copy whose ports share no suffix, and an entry with no such bus
or net on the parent are `issues` of kind `channel-unjoined`, and that channel net stays on its own; without the
`Repeat(...)` text on the parent page no sheet is read as a channel and its ports report no partner, as before.
Measured on one Altium export, whose suffix is `.<index>`; the `_<index>` and room-name forms are accepted by
the same rule and unmeasured. A part address takes the suffix (`hw:<board>:Q4.3`; `addresses.REFDES`), and so
do the schemas' refdes patterns and every reader that splits or classifies a reference. The geometric
cross-check does not follow a bus, so a member net whose pins meet only through the bus wire reads `disagree`.

`issues` holds oddities worth an engineer's look (e.g. a printed comment naming a
different part than the MPN parameter). `bom.json` rows are `{ref, mpn, value, dni,
description, tolerance, voltage, power, datasheet_link, comment, manufacturer, footprint, in_bom, pins}`.
`tolerance`, `voltage` and `power` (`bomvals.py`) are strings or `null`: a dedicated schematic parameter (`Tolerance`, `Voltage`, `Power` and their usual spellings) wins, otherwise they are read out of the description, then the Comment (`RES SMD 86.6K OHM 1% 1/16W 0402` gives `1%`, none, `1/16W`; a capacitor's `16V` is `voltage`). `null` means neither carried it and is never filled from the part kind or footprint. `parts.md` rows show a known tolerance as `tol=<x>`.
`boards/system.json` holds `interfaces` (engineer-declared, never overwritten; `declare-interface` writes an entry there: a rule or a pin map, `prov`, a note),
`proposed` (machine, scored), `name_check`, `inputs`, and a `board-to-board-check`
scoring each declared interface.

## Live (`live.py`)

The live module reads the running board. It is not part of the forty-six tools: the atlas never
touches hardware, so `reg_read` names addresses and decodes the answer, and embarch-core does the
read (its decision 81) through the `embarch-api mem-read` subcommand, which resolves Core and its
token the way every suite tool does. Core picks the probe and chip from the role's enrollment,
runs the board-identity gate, halts a running core for the read and lets it run again. One-off
reads halt because some MCUs sleeping without a DMA clock answer every running debug read with
0 or a stale word; keeping a DMA clock on would change the firmware for the debugger's sake.

- `reg_read PERIPH.REG` decodes one register field by field against the SVD records, with the
  reset value and the enum name; a register the SVD splits into alternate views at one address
  answers with all of them. `reg_read PERIPH` reads the whole peripheral as one snapshot (one
  request, one halt, ranges merged across up to 8 reserved words) and shows only the fields that
  differ from reset. Bits set outside every field are flagged.
- **Clock gate.** On STM32 a peripheral whose RCC enable bit is clear answers the debug read
  without error but not with its registers. `reg_read` adds the RCC register holding the enable
  field to the same halted read (`clock_gate`): the field is `<PERIPH>EN` in an RCC clock-enable register of the
  SVD (name holds `ENR`, not `SMENR`/`LPENR`; so `BDCR` and the sleep twins never match) (`UCPD2` -> `RCC.APBENR1.UCPD2EN`), with `CLOCK_EXCEPTIONS` for blocks that share one
  (`VREFBUF` -> `SYSCFGEN`; `RTC` -> `RTCAPBEN`, since `RTCEN` gates only the RTC clock source; `DAC` -> `DAC1EN`, `FDCAN1/2` -> `FDCANEN`, `HDMI_CEC` -> `CECEN`). Bit 0 answers "clock off (RCC.X.YEN = 0): these
  words are not the register's contents", prints raw words and marks nothing against reset; bit 1
  prints "clock on"; `NO_CLOCK_GATE` (`RCC`, `EXTI`, `IWDG`, core blocks) says so on
  purpose; any other peripheral says the clock state is unknown. Covered: STM32 families whose SVD
  names the gate `<PERIPH>EN` (the tables were checked against one STM32 vendor SVD (a small-MCU series) and nothing else: 50
  of 56 peripherals map, `EXTI`/`IWDG`/`RCC` have none, `COMP`, `DMAMUX` and `TAMP` answer unknown
  because no RCC field names them; other families are the same rule, unchecked; a spelling the
  tables miss answers unknown, never a guess; `EMBARCH_ATLAS_REAL_SVD=<file>` reruns that check). The clock word is a diagnostic: when adding it would cross `MAX_RANGES`/`MAX_WORDS`, the
  peripheral is read without it and the answer says the clock state is unknown because the read had no
  room, never a refusal. A part with no `RCC`
  peripheral (non-STM32) answers "clock state unknown" and reads as before. Enable bits are not
  verified on hardware (task atlas/013 debt).
- **Read-to-clear guard.** A register is refused by name, and left out of a peripheral read,
  when the SVD marks a field `readAction` (access `rclr`) or the reference manual's field text says
  reading it clears something ("cleared by reading the USART_RDR register", matched by a few
  wordings over `rm_regs.json`). `allow_clear=true` reads it and says what the read cleared.
  Write-one-to-clear (`woclr`, `wclr`: SVD `modifiedWriteValues="oneToClear"`, a printed `R/W1C`)
  describes a write, so it does not guard: reading such a flag leaves it set.
- **Undefined reset bits.** `mcu svd` claims a reset only for bits the SVD defines: a register with
  no `resetValue` anywhere has `reset: null`, and so does one whose `resetMask` is not all ones
  (its fields keep a reset only when every bit of the field is in the mask). The decode marks a
  field against its own reset, so an undefined field is never starred; `mcu vote` compares only
  the bits the SVD defines (the fields' resets when the register's is null).
- **The live shell.** The CLI's `shell <command>` runs one command on the role's console: the direct,
  writable signal the role declares (`[live] console` pins one), through Core's exchange route, the
  port opened and closed per command. The answer is the command's output alone: escape codes out,
  the echo and the closing prompt (the pinned build's `CONFIG_SHELL_PROMPT_UART`) dropped. The MCP
  `shell` tool matches the whole command (whitespace collapsed, a command with `; | & `` $(` or a
  newline never matches) against the `read_only` globs; `shell_run` takes any command.
  **Five answers**, the same for `shell`, `shell_run` and the CLI (`live.shell_status`; the CLI exits
  0, 1, 2, 3 as below, and `live reg-read` and `live stacks` exit 1 on a failed read):
  1. the output (exit 0), with "no prompt within the timeout: the output may be cut; pass a longer
     timeout_ms" only when bytes did arrive and the prompt did not;
  2. the prompt came and the output is empty (exit 0): a second exchange, `retval`, on the console that
     answered, and "the command printed nothing and returned N";
  3. "The command did not run: <Core's error>" (exit 1): the failure was provably before the write;
  4. "Nothing came back, not even the echo" (exit 2): zero bytes. No timeout advice (a longer wait does
     not help a console that sent nothing); it prints whether the line was written, the port Core opened
     (VID:PID, product, serial: a USB-UART bridge is not the DUT's own USB device) and the MCU core state
     (DHCSR flags, or why unavailable), from Core's reply (embarch-core decision 85), which names no cause;
  5. "the command was sent, then the console port went away" (`port_lost`) or "the command may have
     run: <error>" (exit 3), with whatever output arrived; the command is not sent again.
  **The fall-through rule.** `Console.exchange` moves to the next declared console only when the
  failure is provably before the write: an error text saying `nothing was written` (open failed, a
  zero-byte write), `signal-mismatch` (the port is not enumerable, a port wait ran out), an unknown or
  non-writable signal, or embarch-api absent. Any other failure (embarch-api's own timeout, a write
  that took some bytes, a flush failure, an unparsable reply) raises at once, `may_have_written` set,
  and a `port_lost` is an answer, never a retry (a reply with no byte at all moves on only as the *Which console* rule says): the line may be on the wire, and a
  resend would run a state-changing command twice. The classification reads Core's error text, since
  embarch-api forwards no status code, so an error text nobody listed counts as "may have written"; an
  older Core without the `written`/`port_lost`/`echo_seen` fields gets the same treatment on every
  console, the last or not (a silent reply is its answer and says "this Core did not say whether the
  line was written, so it may have run"; it is never passed over, see *Which console*).
  **Which console.** `[live] consoles` maps a devicetree UART node (path, node name, or a label of it)
  to a signal. When it is set and no `[live] console` pins one, `Console` reads the build's
  `chosen` `zephyr,shell-uart` (`dt.json`; the pinned build, or `build=` on `live_stacks`) and, only
  if `image_check` shows the board's flash holds that build, uses the mapped signal alone and says so
  in the `src:` line. A chosen node that maps to no signal answers "the image's shell is on `<node>`;
  no signal is declared for it" and tries nothing. When the build is not confirmed (or `consoles` is
  unset), the declared consoles are tried in name order, and `exchange` moves past one only when
  Core says `echo_seen: false` and not a byte came back (no text, no `port_lost`): nothing written was
  read, so nothing ran. That rests on the image's shell echoing what it reads (Zephyr's does by
  default); for an image with echo off, silence proves nothing, and this rule would resend the line on
  the next console even if it ran, so such an image should be pinned with `[live] console` or mapped
  through `consoles` with its build confirmed. Whether any real image has echo off is not known here.
  A Core that does not send `echo_seen` cannot make that claim, so its silence stops there as an answer,
  on every console. Gating on `written` is no substitute: a USB-UART bridge takes every byte, so
  `written` is true in exactly the case this rule exists for. A reply of any kind, including an error
  line, or a lost port, stops there. Presence of a signal never says which
  console the image uses: a USB-UART bridge is powered by the host, not the DUT.
  **Under the session's own lease.** A session that took the bench lease with embarch-api's `lease_take`
  holds a token the CLI reads from `EMBARCH_LEASE_TOKEN`, and the atlas MCP server's environment was fixed
  when it started, so that export cannot reach it. Every live tool (`shell`, `shell_run`, `reg_read`,
  `reg_read_clear`, `reg_read_bank`, `live_stacks`, `core_state`) takes an optional `lease_token`, the
  value `lease_take` returned; `live.lease(token)` holds it in a context variable for that call and
  `call_api` puts it in the child's environment only (never its argv), and every CLI failure text is
  scrubbed of it before it becomes an answer. Nothing stores or logs it. The CLI's own `live` verbs
  need nothing: they inherit the shell's `EMBARCH_LEASE_TOKEN`. A `409` or any error naming the lease is
  in the not-written set above, so `shell` says "the command did not run" (exit 1) and the next console
  is not tried to no purpose: Core checks the lease before it opens a port. That wording is assumed from
  the refusal's shape, not measured against a live Core.
  **The live log.** Every live call that reached a lease-gated route appends one decoded line to the file
  `embarch-api` chose for the session, `<repo>/embarch/live/<date>-<session>.jsonl` (embarch-doc
  `embarch-api/interfaces/live-log.md`, schema `embarch-live/1`; `livelog.py`), after the raw lines it
  decodes: `writer` `"embarch-atlas"`, `via` and `tool` (the MCP tool, or the CLI subcommand), `sent`
  (the tool's arguments as an object over MCP, the subcommand as a string on the CLI; never the lease
  token), `board`, `ok`, `answer` (the decoded text as the caller got it, cut past 4096 bytes with the full
  length and SHA-256 kept) and `core`: every Core call-log entry the call made, taken from the `core_calls`
  that `embarch-api --json` adds and `call_api` collects, in order. A `shell` that sends `retval`, or an
  external register read of several exchanges, cites every one. A refusal at the write (a `409`, a signal that
  would not open) is a line too, with `ok` false and the `outcome` `did-not-run`. A call is Live only when
  Core's answer cites an entry on a lease-gated route (`core_calls` non-empty, a study's routes aside): a Core
  that is down, or an answer that is not JSON, cites none and writes no line, as in `embarch-api`.
  `board` is taken in `embarch-api`'s order: what the requests named (`--role`, `--probe-serial`, `--chip` of
  the `embarch-api` calls; the atlas names only the role), then the tool's `role` argument, then the answers'
  (a top-level or nested `role`, `probe_serial`, `chip`). `image_sha256` is read the way `embarch-api` does,
  best effort, from `embarch-api status --json`'s `last_images`: the entry for the board's probe serial and
  chip, else the probe's, else the chip's, else `"unknown"`. The atlas adds one field,
  `outcome`: `answered`, `did-not-run`, `refused` (the atlas declined to decode what Core read) or, for the
  shell, `no-reply` and `may-have-run` (its exit statuses 2 and 3); `embarch-api` readers ignore it.
  **Where.** The repo is found as `embarch-api` finds it, the nearest directory from the working directory up
  to its git root holding `embarch/`, else the firmware checkout `atlas.toml` names. The file name comes
  from `embarch-api lease-show`: the lease's start date, its holder with every non-ASCII-alphanumeric
  character turned into `-`, its start time `HHMMSS`; `<today>-no-lease` with none. One `write` in append
  mode (`O_APPEND`) of the whole line. A call that reached no gated route (a refusal by the `read_only` list,
  an unknown register, the clearing-read guard) writes nothing, as in `embarch-api`. The whole serialised line
  goes through `_scrub` before it is written. A line that cannot be written is said on stderr (CLI) or as a
  last line of the text (MCP) and never changes the call's answer or exit status.
  **Writing a finding back (`measured.py`; MCP `write_back`, CLI `live write-back`).** A live answer that settles
  something the datasheet or schematic left open becomes a `measured` fact with its receipt (`notes/hil/05-live.md`,
  "Writing a finding back"; `notes/atlas/08-measured.md`). One verb and one tool, named by this unit (the HIL notes
  left the name to the atlas): the caller names the Core call-log entries (`--seq`, repeatable; the `core` array of a
  live-log line), the fact (`--fact`, an id some document holds: a typo is refused, not taken for an entity) or the
  entity (`--entity`, free text) it bears on, and the value read (`--value`, a number when it parses as one, `--unit`).
  **The receipt comes from Core, never the caller.** Each entry is read with `embarch-api call-log --seq N --json`
  (not lease-gated, so it writes no live-log line); the receipt holds, per entry, `seq`, `hash`, method, route, status
  and Core's time, the `board` the entries name (the first role, probe serial and chip any gives) and `time` (the
  first entry's, RFC 3339 UTC). **Refused, nothing written:** an entry Core does not hold, a chain that does not
  verify, Core down, a `fold` entry (not a call), a call Core answered 4xx or 5xx (a refused call settled nothing), a
  `--fact` no document holds, neither or both of fact and entity, no value. The live-log line citing one of the
  entries (by seq and hash, searched in `<repo>/embarch/live/`) is attached as `live_log` (file, line, writer, tool,
  time, answer SHA-256) with `disagrees`, the board fields on which it differs from Core's entry; **Core's entry
  wins**, the line only reports the difference. **The image** is named as the HIL notes say: `source` "read back"
  when `image_check` (one halted read, as `live stacks` makes) found the flash holding the pinned build's ELF (or
  `--build`'s), else "as last flashed by Core" when `last_images` (`livelog.image_sha256`, the lookup the live log
  uses) names the board, else "unknown"; `sha256` is Core's `last_images` hash and `at_call` the hash Core stamped on
  the call. `build` is `pinned` (read back and matched), `different` (the read-back found another build, or Core's
  hash now differs from the one on the call: the board was reflashed since) or `unknown` (the read-back could not be
  made: no ELF, no lease, Core down). **A finding on another build is written, never refused**, with `flag` "measured
  on a different build". `via` is `live` by default. **`--via study|test --zip <path> --measurement <name>`
  (EMB-462)** writes a fact from a published zip instead, and `--seq` is not used: the record holds a `study` object, not
  a `receipt`: the zip's path and SHA-256, its run id (`report-data.json`'s `study_id`), the measurement's name, the
  manifest's SHA-256 and `run_log_entry` (seq, hash and type of the entry in the zip's `run-log-segment.jsonl` that
  holds that hash, null when none does). **The value is the zip's**: a `measurements.json` row's `value` (and `unit`), by
  name; a name the zip lacks, a zip that is absent, not a zip or without a manifest or run id, and a `--value` that is
  not the zip's are refused, nothing written. `src` is the `via`; id `measured.<slug>.z<zip sha8>-<name>`. **No verify
  result is stored.** On use (`measuredview.load`, which `register`, `find_fact`, `part_card` and the mismatch check
  read) each such fact runs `embarch-api --json verify <zip> --public-key <[live] core_public_key>` from the firmware
  repo, which reads `embarch/core-fingerprint` itself (api `verify` decision 154), and shows "verified, attested" (the
  check passed, the JSON says `attested` and the atlas is in container mode: the file `/etc/embarch-agent/container.toml`
  parses with a `name`, as `container::detect` reads it), "verified, fingerprint not protected here" (it passed anywhere
  else) or "unverified: <why>" (zip absent, zip not the SHA-256 recorded, no `core_public_key`, a check failed with its
  problems, `embarch-api` not run). Such a fact is not tagged "development evidence". **`core_public_key` is the 64-hex
  Core key the engineer hands out of band**: `verify` has no other source, and the atlas never reads it from the zip.
  **The record** (live) (`$defs/measurement`): common fields with
  `kind` `measurement`, `doc` the fact's document (or `measured` for an entity), `p` null, `src` `live`, `prov`
  `measured`, then `fact` or `entity`, `value`, `unit`, `via`, `flag`, `receipt`, `note`; id
  `measured.<slug>.s<seqs>` with `.2`, `.3` for a repeat. It is appended in one `write` (`O_APPEND`) to
  `<atlas dir>/measured.jsonl`, scrubbed of the lease token, and no line is ever rewritten. A `via: live` fact is
  development evidence: the atlas cannot cite it. **Reading it back (`measuredview.py`, EMB-268).** `register`,
  `find_fact` and `part_card` (CLI and MCP, one function each) show the measurements whose `fact` is a record they
  return, beside it: value and unit, `via`, the receipt's time, image (source and SHA-256) and Core's entry numbers,
  the `flag` when the finding is on another build, "development evidence, not citable", and whether the value agrees
  with the claim. `register` shows them for the register and its fields in a `## Measured (development evidence)`
  block; `find_fact` indents them under the hit; `part_card` lists those of the part's document's records. A
  measurement of an `entity` bears on no record, so no lookup shows it. **The check "measured values vs the
  datasheet"** (`mismatch.run`, every report that has a document set) raises class `measured-vs-datasheet`, severity
  `check`, for a disagreement: ranked after `driver-vs-datasheet`, summary naming the value, `via` and the claim,
  and "measured on a different build" when flagged (a different build is still a finding: it is a question, not a
  verdict). A value that agrees raises none and counts as passed. Compared: a `register` or `field` `reset` against
  the value, numerically (`0x`, `0b`, decimal); a record with `min` and/or `max` (limit, timing), the range being
  agreement and an open side being open. **Shown and not compared** (folded, with why): a claim with only `typ` or
  `nom`, a value or reset that is no number, two units that differ; a `fact` no document holds now is folded too. The
  class and severity are this unit's choice, not the open recommendation `design-vs-hardware` of the interactions
  notes (that one is a different check). **Not built here:** where the plane lives once planes are shared. The write-back is verified against a fake `embarch-api` only: the shape of `call_log.entries` (`{entry, hash}` lines of
  `call-log.jsonl`, `entry.route`, `entry.at_utc_ms`, `entry.board`) is read from `embarch-core`'s source, not
  measured against a live Core.
  **Assumed, not settled by `live-log.md`:** the file's date and time are read off the lease's RFC 3339
  `started_at` as UTC; `lease-show --json` carries `lease.holder` and `lease.started_at`; `outcome` is the atlas's own field. Not
  verified on a bench.
  **No verb list; one shared fixture.** A call is Live only when its `--json` answer cites a gated entry in `core_calls`;
  the atlas keeps no list of lease-free verbs. `tests/test_livelog.py` runs `../embarch-api/tests/fixtures/live-log/*.json`
  through `livelog.py` (`repo_above`, `file_name`, `note`, `board_of`, `build_line`) and skips, saying why, without the sibling.
  The api's project fallback has no atlas counterpart (one checkout), so there only the walk's "found none" is compared.
  **How the atlas knows `retval` is absent.** From the pinned build's `kconfig.json`
  (`CONFIG_SHELL_CMDS_RETURN_VALUE`: set to `n`, or missing from a kconfig.json that lists every
  symbol, means no `retval`); then `retval` is not sent and the answer says the status is unknown and
  why. Without a kconfig.json the atlas asks the board: a `retval: command not found` reply is read
  the same way. Firmware source text is never consulted, and the pinned build is the atlas's claim
  about the board's image, not proof of it, which is why the `command not found` reply is read in
  either case. A command that returned nonzero still exits 0 from the CLI: it ran and answered.
- **External registers.** `reg_read <DT label>.<REG>` (or `<part>.<REG>` when the part has one
  device on the board) finds the device in the join's I2C table (bus, address, part, document),
  the register in the part's records, and its `bus` record, and runs the shell's `i2c read_byte`
  (8-bit registers, and an `_LSB`/`_MSB` pair as two bytes) or `i2c read` (a wider register, its
  bytes in the `byte_order` stated). `windows` send a register outside the part's own range to the
  address that serves it. A wide register with no `bus` record is refused: the byte order is a
  datasheet fact, not a default. The read-to-clear guard reads the part's own records: `rclr`
  access, or field, register or rule text saying a read clears it. A clear-on-read sentence that
  names another register (`REG0x22`) or field (`STAT_COMP`, an underscore name) is charged to that
  one, not to the field carrying the text (a config bit saying a flag "stays set until read" does
  not clear itself), unless the sentence also names the carrying register; the reason quotes the
  sentence it matched. The shell's `i2c: command not found` answers "no I2C shell: build it with
  `CONFIG_I2C_SHELL=y`" with nothing about the bus (read from the failed read's own answer, no
  extra exchange). A device that does not answer
  gets the state the board's `device list` gives it (`off` when its power domain is suspended).
  A whole part is read when it has at most 24 registers, one shell command each.
  A banked register (`<label>.<REG>@<bank>`) is the record of that bank, read from the address
  alone unless the part's `bus` record states `bank_select` (the select register and a value per
  bank). With it, a read is select, read, restore: `i2c read_byte` of the select register (the
  previous page, once), `i2c write_byte` of the bank's value, the reads (consecutive registers on
  one bank share one select), then `i2c write_byte` of the previous page back, which runs even
  when a read failed; a restore that fails is said in the answer. A page select is a write, so it
  needs `allow_bank_select` (CLI `--allow-bank-select`, MCP `reg_read_bank`, which a host asks
  before running), as `allow_clear` gates a read that clears: without it a single banked register
  is refused naming the opt-in and a whole-part read lists those registers under "Not read". A
  part with no `bank_select` reads as before and the answer says the page was not selected.
  A bank with no value in `bank_select`, or an unreadable select register, writes nothing.
- **Live stacks.** `live_stacks` runs `kernel thread stacks` and joins each thread to its stack
  symbol, the line that defined it and the `*_STACK_SIZE` option (the static `stacks` pairing).
  The join needs the ELF the board runs: 16 words at the start, middle and end of the image's
  largest load segment are read through Core (one halted read) and compared with the ELF; on a
  mismatch the peaks are shown unjoined and the answer asks for the build dir. A thread pairs with
  its stack by K_THREAD_DEFINE's `_k_thread_obj_X` / `_k_thread_stack_X`, else by a name word
  shared by the stack and the thread or the symbol holding the thread object, never by size alone
  (a free stack of the right size is as often the returned main thread's). `!` marks 90 %.
- **Core state.** `core_state` (CLI `live core-state`) asks `embarch-api core-state` (Core decision 97) where
  the core is and answers in symbols. `DHCSR` and `SCB_ICSR` are decoded from their raw words by field
  name (`VECTACTIVE 3 (HardFault)`, `S_LOCKUP`, `PENDSTSET`; bits no table names are shown as hex, so a v8-M
  bit is not silently dropped). The default never halts for the read: the `DWT_PCSR` samples become a
  histogram of functions with file:line; `halt` stops the core once (Core lets it run again) and adds
  PC, LR (resolved as the call, `LR-2`, and not at all when it is an `EXC_RETURN`), SP and `ICSR`. Symbols
  are named only after the same flash check as `live_stacks` (`image_check`: 16 words at three places of
  the image through Core, one halted `mem-read`, taken after the state so the sample is not disturbed); on
  a mismatch, a missing ELF or a probe on another chip the answer says "Refused to name symbols: ..." with
  the reason and leaves addresses raw, and the bit names stay. Resolution uses `nm` (`footprint.image`,
  cached) and, when the toolchain has it beside `nm`, `addr2line` for the exact line; without it the
  function comes from the symbol table with the line its definition starts on, marked as such. No ELF-reading
  dependency was added: the suite already calls the build's own binutils. The check costs a halt the
  non-halting read avoids, so it is skipped when no address needs naming (a halted core, no samples).
- **Wrong chip.** Core's answer names the chip it read (`read['chip']`). Before decoding,
  `reg_read` compares it with the atlas's MCU (the `device` of the SVD document) and refuses on a
  mismatch, naming both chips and the role; case, punctuation and a package or suffix variant are
  tolerated (one name a prefix of the other). The image check raises instead of reporting "another
  build", and `live_stacks` then says the console of the role and its probe are different boards.
  An atlas with no SVD device compares nothing.
- Off unless Core answers: the MCP server asks `embarch-api status` once at start and lists
  `reg_read`, `reg_read_clear`, `shell`, `shell_run`, `live_stacks` and `core_state` only then.

## `atlas.toml`

```toml
[project]
fw = "/abs/path/to/fw-repo"          # the firmware git repo (a process in a linked worktree of it uses that worktree: "Which `fw` a process uses")
west_topdir = "/abs/path/to/ws"      # the west workspace holding .west/
west = "/abs/path/to/west"           # optional: the west executable
sources = "embarch/hardware"         # where the engineer drops documents, relative to fw
library = "/abs/path/to/datasheets"  # optional: a shared folder the engineer fills by hand, outside any firmware repo
                                     # (`~` expands; relative: to fw). Read-only. Unset: the sources folder alone

[mcu]
part = "<mcu part>"                  # used to pick SVD/RM
svd = "/abs/path/to/part.svd"        # local file, never fetched
ref = "B:U3"                         # optional: the MCU's board-qualified refdes (default: found by MPN)
rm_core = []                         # optional: override the cross-cutting RM chapter list
cubemx_db = "/abs/path/to/db/mcu"    # optional, the engineer's local install

[[boards]]                           # one per schematic PDF
label = "B"
pdf = "<file in sources>"
placement = "<file in sources>"     # optional: the board's pick-and-place (centroid) export; the card's board side
bom = "<file in sources>"           # optional: the .xlsx or .csv the board is ordered from, when the atlas cannot tell which
bom_sheet = "<sheet>"               # optional: the sheet of it, when it holds several lists

[[targets]]                          # one per firmware build an atlas can be pinned to
name = "core"
board = "<zephyr board>"
app = "apps/<app>"
schematic_boards = ["A", "B"]        # which schematic boards make up this product
extra_args = []                      # extra `west build` arguments

[[targets]]                          # a target whose PCB has no Zephyr board yet: the stated opt-in
name = "bringup"
no_board = true                      # no `board`, no `app`: `build` skips west and everything that reads its build
schematic_boards = ["A"]

[standards."<doc_id>"]               # optional: values a standard's fw_check rules read and the firmware does not state
pdp_w = 30                           # engineer-declared; the key is a doc_id, or its slug before `@`
[standards."<doc_id>".ports.<name>]  # one per port: which DT node it is, and values of its own (they override)
node = "<DT node path or label>"
pdp_w = 15

[live]                               # optional: the live module
api = "embarch-api"                  # the embarch-api binary
console = "<signal>"                 # optional: the console signal (default: the role's direct writable one)
consoles = { "<DT uart node, label or path>" = "<signal>" }  # optional: the signal for the node the image's chosen zephyr,shell-uart is
api_config = "<fw>/embarch/embarch.toml"  # its config (this is the default)
role = "dut"                         # the enrolled role reg_read reads from
read_only = ["device list", "kernel uptime"]  # globs the MCP `shell` tool accepts (replaces the default list)

[flight]                             # optional: work in flight ("Work in flight")
trunk = "origin/main"                # default: origin/HEAD, else origin/main, origin/master, main, master
exclude = ["backup/*"]               # names never counted (default: backup/*, *backup*, *pre-rebase*, *-pre-*, wip/*, tmp/*)
dormant_days = 60                    # a ref idle this much longer than the atlas's commit is listed apart
max_refs = 12                        # in-flight refs mapped, newest first

[platform]                           # optional: the platform's store ("The platform")
cache = "~/.cache/embarch-atlas/x"   # the store folder (default: $EMBARCH_ATLAS_CACHE, else ~/.cache/embarch-atlas/<fw>-<hash>/store)
fetch = false                        # fetch a pinned revision no clone has into the store (the hook never does)
keep = 2                             # platform keys per target whose store entries stay on disk
sdk_roots = ["~", "/opt"]            # where installed Zephyr SDKs are looked for
```

An atlas id is `<target>@<commit12>`.

## CLI (`embarch-atlas <verb>`)

| Verb | Module | Does |
|---|---|---|
| `init <fw>` | `project` | writes `atlas.toml` with defaults; wires `CLAUDE.local.md` and `.mcp.json` |
| `status` | `project` | atlases, which is current, which are stale; for an atlas with no build, the outputs absent for that reason and the ones reduced; one line per target with the west workspace against HEAD's platform lock, naming each project that differs and whether by a revision, a patch set or a stray edit |
| `inventory` | `inventory` | manifest + per-page hashes + diff vs last |
| `cad <project dir \| .PrjPcb> [--rev <commit>] [--variant <name>] [--json]` | `cad` | reads an Altium project's `.SchDoc` sources (sheets from the `.PrjPcb`) and prints components (designator, part number, value, unique ID) and per-pin nets; with `--variant` the not-fitted parts, matched by unique ID; `--json` is `netlist.json`-shaped with `method: "altium-schdoc"`; read-only, writes no atlas state; needs the `cad` extra (`olefile`); refuses in one line (exit 2) a missing `olefile`, an unknown variant, a missing or ambiguous project |
| `board-diff --cad <project dir \| .PrjPcb> --board <label> [--rev <commit>] [--variant <name>] [--json]` | `boarddiff` | diffs `cad`'s read of an Altium project against `boards/<label>/netlist.json`: parts on one side only, part number or value differing, pins on one side only, pins on another net, a renamed net as a name-only difference; a PDF-auto-named net the CAD names is not a difference; `--variant` lists the parts it does not fit, against the PDF's all-fitted view, uncounted; exit 0 clean, 1 differs, 2 refused; writes no atlas state |
| `schematic [<pdf>] --board <label>` | `smartpdf` | netlist.json, bom.json, sheet_notes.json, nets.md, parts.md, issues.md (path printed) |
| `interfaces` | `interfaces` | propose board-to-board mating rules with scores |
| `declare-pin-name <board> <ref> <pin> <name> [--prov llm-unverified \| engineer-declared \| engineer-confirmed] [--note <text>]` | `pinnames` | records a name for a pin the schematic PDF left unnamed, or with `--prov engineer-declared` corrects one it named, in `boards/<board>/pin_names.json` and merges it into that board's `netlist.json`, `nets.md` and `parts.md` (default `--prov llm-unverified`); refuses a board with no netlist, a ref the netlist lacks, a pin number the part lacks, and any other provenance on a pin the PDF's text already named; the same board/ref/pin again replaces its entry |
| `declare-interface <board>:<ref> <board>:<ref> (--rule <rule> \| --pin-map 1:6,..) [--prov engineer-declared \| engineer-confirmed] [--note <text>]` | `interfaces` | records the engineer's answer to which connectors mate as an `interfaces` entry in `boards/system.json`, other entries untouched (the same id is replaced); refuses a ref that is not a connector on that board's netlist, a rule outside identity / mirror / row-swap / column-reverse, a pin map naming a contact the connector lacks. It does not promote a proposal by id |
| `missing [--answer <MPN> supplied \| not-needed --why <text> \| standard-function <fn> --pins <map>]` | `missing` | the proposed matches, then the missing-documents questions from BOM vs manifest, open ones ranked by net_trace walks stopped, then the documents nothing uses; `--answer` records the engineer's answer in `answers.toml` |
| `missing --confirm <MPN> [--file <file>]` / `--confirm-all` / `--reject <MPN> --file <file>` | `missing` | accept or refuse a document for a part, recorded in `answers.toml` (`--confirm` with no file takes the part's strongest proposal; `--confirm-all` the first row of each part and the MCU row). `reference-manual` in place of `<MPN>` answers the MCU row |
| `missing --kind <file> <kind>` | `missing` | override a document's kind, recorded in `answers.toml`; the manifest, and a prepped document's `doc.json`, are rewritten at once |
| `doc prep <pdf>` | `pdftext` | doc.json, pages/, toc, page classes |
| `pdf pages <pdf> [--pages R] [--dpi N] [--tiles CxR] [--crop X,Y,W,H] [--out dir]` | `pdfpages` | any PDF, no atlas: per page a text-layer yes/no line (at least 40 non-space characters), then one line per PNG (page, tile, pixel size, path) rendered with poppler into a scratch dir for the image Read tool; `--crop` in PDF points from the top-left, tiles divide the crop, the last column and row take the remainder; poppler only |
| `fetch-text <url\|file> [--json]` | `fetchtext` | an http(s) URL or local HTML/PDF as plain text: scripts, styles, tags removed, entities unescaped, whitespace collapsed (stdlib `html.parser`); a bot-challenge or rate-limit response (403/429/503 with a short body, or a short page with an interstitial phrase) exits 3 as `blocked: true` and is never printed; PDF via `pdftotext` through the `pdfpages` helpers; no atlas, no network in tests |
| `derive strain-budget <file.toml\|json>` | `strain` | standalone, outside the build and the pipeline (below): a strain or load sensor's signal budget from a load case, a section and a readout, no atlas read; exit 2 with one line naming the input on a bad file |
| `doc check <doc_id>` | `check` | schema first: a schema-invalid record is reported as `V:` (id and field), stays `llm-unverified` and is kept out of every other check; a line that is not a JSON object is reported as `V:` by file and line and written back as it was; a page cite outside 1..pages of `doc.json` (a record's `p`, a `p.N` in card.md or s/*.md) is reported as `P:` naming the unit and the page and fails, as a wrong-page quote does (the same test `doc freeze` records as `out_of_range`); then checks A–W on the rest (U finds the unit on the cited page as a token, so `ua` inside `guaranteed` is not `µA`, and reads a CamelCase symbol such as `LoadReg` whole rather than by its first letter), writes checks.json, sets `prov` (an LLM `conflict` whose checks pass stays `llm-unverified` until a confirmed second look, "Records") |
| `doc sections <doc_id> [--add <sec>[,<sec>...] --why <text>] [--suggest [--used <log>] [--level N]]` | `standard` | a standard's worklist: add the sections asked for; list them with pages, tokens and status (todo, frozen, redo); rank the sections not asked for by the lookups that landed in them; rewrite the card's section list |
| `doc render <doc_id>` | `render` | tier-2 tables and facts.txt from records |
| `doc regparse <doc_id> --template ti\|maxim` | `regparse` | deterministic register records. The `ti` template reads a reset printed as **width-prefixed binary** (`<width>b<bits>`: `1b0`, `2b10`; exactly `<width>` digits, else the cell is read as unknown and an `Issue`/`conflict` `<REG>.<FIELD>.reset_width` is written), heading `[Reset = 0x11]` (capital R, `0x` hex) and `[Reset = X]`/`R X` as unknown (no reset, no conflict). Before EMB-33 a datasheet printing them read no reset at all and wrote no conflict: the field-table cell `1b0` matched none of `RESET_TOK`'s forms (the digit after `b` fails its word-boundary lookahead), the bit-diagram `R/W-1b0` none of `FIGTOK`'s, and the heading `0x11` none of `_reset_spec`'s, so every reset was `None` and `_check_document` had nothing to compare. The `maxim` template reads three layouts, each with its headings and tables: (1) `Name Register (NNNh)` headings with `Register Type:`/`Initial Value:` lines, grid memory maps, factory-default tables and D15..D0 bit diagrams; (2) from EMB-34, `Name Register (0xNN)` headings (the word `Register` is required, so a flash command heading such as `Write Command (0x02)` does not match; that symptom is not claimed fixed, it was not seen on these datasheets) with one summary table (page carrying `ADDRESS` and `DEFAULT` header words, rows `0xNN NAME ... R/W|R|W 0xVVVV`, `—` for none). Layout 2 takes each register's reset from its row's `DEFAULT` (priority as the factory-default table) and writes a `conflict` for a row with no heading (`summary.<NAME>`), a heading with no row (`<NAME>.no_summary_row`) and a differing name (`<NAME>.table_name`). A register with no bit diagram is still a 16-bit register with no fields (the template assumes the D15..D0 form only when a diagram is read); its address prints with two hex digits. (3) from EMB-34 (atlas/090), one **bit-column register map** with no heading per register: a page with `B7`..`B0`, `ADDR` and `POR` header words, then a row per register (name, a cell per field under its bit columns, `0xNN` address, `0xNN` POR state in either case of `x`, access `R/W|R|W`). A row is anchored on its address word; its band is the horizontal rules around it, else the midpoints between address words. The name is the words left of the bit columns, wrapped lines joined; a field name wrapped over lines joins without a space after `_`. Which neighbouring columns are one cell is read from the drawn vertical rules (none crossing the row between them = one cell); a field's bits are its cell's columns, empty cells become `RESERVED` runs. `NAME[m:n]` is the field's own bit numbering, so it gives the field's **width**, not its position; a drawn span of another width is a `conflict` `<REG>.<FIELD>.span` (a document error worth an `Issue`) and the column span is kept. With no vertical rules drawn at all, the position comes from the text's centre and the width from the suffix (a name with no suffix is one column). The register is 8-bit with the POR state as its reset (field resets derived from it, as in layout 1) and the row's access on the register. **Register width is per layout, not per template**: layouts 1 and 2 stay 16-bit words (8 when their diagram has D7..D0), layout 3 is 8-bit because its table has 8 bit columns. An address another layout already read wins over a bit-column row. A summary table is not written for layout 3 |
| `doc columns <doc_id> <page>...` | `columns` | a table page as rows and cells in reading orientation (sideways tables: rules, else gaps); for reading, never a quote source |
| `doc freeze <doc_id> [--model M]` / `doc thaw-check <doc_id> [--from <old>] [--restore]` | `freeze` | record the LLM-written units in `cache/llm/`; after a new `doc prep`, list which frozen units are still valid and which go back to the LLM |
| `mcu svd <svd> --doc-id <id>` | `svd` | registers/fields as records under the SVD doc |
| `mcu vote --svd-doc <id> --rm-doc <id> [--header <h>] [--periph P]` | `vote` | SVD vs header vs RM: `conflict` / `quirk` (correct omission) / `rule` records under the RM doc |
| `mcu rm-outline <rm>` / `rm-sections <atlas>` / `rm-text <rm> <item>` / `rm-check <rm> [--chapter C]` / `rm-freeze <rm> [--item I \| --sections S \| --retire E]` | `rm` | outline; the worklist for peripherals in use; one work item's text with `[p.N]` markers; verify distilled RM files; freeze them in `cache/llm/` |
| `build <target> [<commit>] [--no-board] [--fetch]` | `build` | worktree, west build, artifacts, stamp; the commit's own platform, from the store when the workspace does not hold it (`--fetch`: fetch a revision no clone has into the atlas's cache); a target with `no_board` writes the stamp alone (below) |
| `platform declare <range> --manifest <sha> [--note]` | `platformcli` | pairs a firmware commit or range (`A..B`) with the manifest repo's commit it was built with, in `platforms/declared.json`; a declaration wins over every other basis ("The platform") |
| `platform lock --write` | `platformcli` | writes `embarch/platform.lock`, the platform HEAD pins, for the engineer to commit; its commit's basis is then `lock` ("The platform") |
| `platform gc [--keep N]` / `platform restore <atlas>` | `platformcli` | remove store entries no longer used by the most recent platform keys of each target; put back the entries an atlas was built from ("The platform") |
| `platform preview [<target>] --set <project>=<rev>... [--atlas] [--no-build] [--fetch]` | `platformpreview` | builds the atlas's commit on a candidate platform from the store, the workspace untouched: binding differences and undeclared properties before building, then the findings that differ, in `platform/<key12>/` ("The platform") |
| `kconfig-extract <atlas>` | `build` | writes kconfig.json for an atlas that lacks it, from its build dir: no rebuild, and only while the workspace's Zephyr is the build's |
| `join <atlas>` | `join` | dt.json, in_use.json, pins, checks, mismatches, MAP.md, graph.json |
| `graph <atlas> [--relayout]` | `graph` | graph.json again from what `join` wrote (also run by `join`); `--relayout` forgets the places `map_layout.json` keeps |
| `second-look queue <atlas> [--top N] [--diff-from <atlas> \| --used <usage log>]` / `prompt <atlas> <batch>` / `compare <atlas> <readings> -o <verdicts>` / `record <atlas> <verdicts>` | `secondlook` | facts this atlas uses that need a second look, ranked and batched by page (`--diff-from`: only those another atlas's queue did not hold under the same `(id, key)`, as `update` batches; a fact that kept its id but changed a checked field is batched and counted as changed; `--used`: only those the usage log says answers returned, the `find_fact` and `register` record ids and the facts on pages a returned `part_card` cited, most used first, so reading effort goes to facts in use; `update` leaves the backlog alone and this is how it is drained); the blind reader's prompt; the deterministic verdict; record and freeze verdicts, then `doc check` again on each document that gained a confirmed `conflict`, which makes it `llm-verified` |
| (in `join`) | `limits` | DT properties with a unit suffix, in SI, vs the part's limit/timing records: declared (`prop_limits`) or proposed by unit and name, which must also be the same quantity and role (else "mapping uncertain", not compared); abs max = error, recommended = warn, EC = info; a sense-resistor-scaled property is compared only when a record states the formula |
| (in `join`) | `fwcheck` | every `fw_check` of a requirement or check record vs the build's devicetree, Kconfig and `atlas.toml` `[standards]`: one checks row per rule, `config-vs-standard` candidates, the guard-skipped rules folded ("Firmware configuration against a standard") |
| `codecheck <atlas>` | `codecheck` | driver register constants (addresses, masks, resets, comment claims) vs the datasheet's register/field records, joined by (address, bit range); also run by `join` |
| `diff <atlas> <atlas> [--isolate [--fetch]]` | `diff` | what changed between two atlases; `--isolate` (by hand only) builds B's commit on A's platform once, so each changed finding is measured as changed with the platform or with the firmware |
| `update <target> [commit]` | `update` | bump, one at a time (the bump lock; a second is refused, exit 3), its outcome and reason in `bump/state.json`: stop while a translation is behind its source (below), build, join, RM worklist, a second-look queue whose batches hold only the diff (new or changed facts, told by `(id, key)`; only the previous atlas's unchanged backlog is counted), the diff written into the new atlas |
| `update [--fw <repo>] [--sources <folder>] [--json]` | `renew` | makes the atlas or brings it up to date with no LLM, and lists the pages one has to read with their cost ("Update"); exit 1 when a step failed, 3 while another update runs |
| `hook install <target>... [--debounce S]` / `hook uninstall` / `hook run <target>...` | `bump` | opt-in bump on HEAD moves (below): write or remove the `post-commit`, `post-checkout`, `post-merge` and `post-rewrite` hooks; `run` is what a hook starts, detached |
| `declare-group <board> <group> [--confirm] [--new] [--name] [--purpose] [--rename SLUG] [--merge G..] [--split REF.. --into SLUG] [--move REF..] [--home F\|none] [--serves F..] [--drop-serves F..] [--cite DOC:PAGE..]` | `mapcli` | the engineer's edits to `boards/<board>/groups.json` ("Who writes the map files") |
| `declare-feature <feature> [--confirm] [--new] [--name] [--purpose] [--kind] [--parent] [--rename] [--link KIND=ID..] [--unlink ..] [--basis TEXT] [--feature-basis TEXT..] [--cite ..] [--product]` | `mapcli` | the engineer's edits to `features.json`; confirming also confirms the links that name it |
| `groups rules`, `groups worklist [--board] [--all]`, `groups ingest <file>` | `mapcli` | the rule pass alone; the LLM naming worklist; its answers as `llm-unverified` names |
| `features worklist`, `features ingest <file>` | `mapcli` | the LLM feature-draft worklist; its features and group homes as `llm-unverified` |
| `q <lookup>` | `query` | the forty-six tools (same answers as the MCP tools) |
| `refs [--json] [--atlas-dir D] [--atlas <id>]` | `refs` | every section (each translated document's `toc.json` or `outline.json` entries, with its `kind`, `part` and first physical page), Kconfig symbol (`kconfig.json`: name, prompt, type) and devicetree node (`dt.json`: path, labels, compatibles, status, aliases) the atlas holds, in one read for another tool (the chat linker); the `atlas_refs: 1` document is the shape `embarch-promptu` `docs/contract.md` §15.3 fixes (below) |
| `live reg-read <PERIPH[.REG] or LABEL[.REG]> [--allow-clear] [--role R]` | `live` | an MCU register or peripheral (SWD), or an external part's register (`i2c read` on the shell), read on the board through embarch-core and decoded |
| `live core-state [--halt] [--samples N] [--build DIR] [--role R]` | `live` | where the core is: DHCSR and ICSR by field name, PC samples (or with `--halt` PC, LR and the registers) as functions and lines once the flash matches the ELF, else raw with the refusal named |
| `live shell <command> [--role R] [--timeout-ms N]` | `live` | one command on the board's shell through embarch-core |
| `live write-back --seq N [--seq M ...] (--fact ID \| --entity TEXT) --value V [--unit U] [--note T] [--build DIR]` | `live` | write a live finding as a `measured` fact (`via: live`): the receipt is read from Core's call-log entries, the image named read back / as last flashed by Core / unknown; exit 1 when refused |
| `live stacks [--build DIR] [--role R]` | `live` | every thread's stack peak on the board, joined to its stack symbol and option once the flash matches the ELF |
| `mcp` | `mcp_server` | the six lookups as an MCP server over stdio, on `states/` of the project. With one of its flags the server of 0.x: the forty-six tools, and `reg_read` when Core answers; `--atlas` names the atlas; `--no-live` lists no live tool and never asks Core, so a sandboxed session (the agent eval) cannot reach a bench; `--without TOOL` (repeatable) leaves a lookup out, so an eval arm can measure what it adds |

### When `update` stops

`update` stops only for a translation that exists and is behind its source, and names the fix:

- a `docs/<id>` whose `doc.json` hash is not the manifest file's (`doc prep` has not run on the new
  file). The distillation of a manifest file is `docs/<doc_id>`, else the one prepped from the same
  content under another `--doc-id`, else the one prepped from a file of the same name;
- a distillation whose newest freeze has units on pages that changed (`doc thaw-check`). The
  reference manual's units are the worklist's, which `update` writes itself;
- a board whose `netlist.json` was made from another PDF than the one `atlas.toml` names;
- a listed patch that does not apply to its pinned revision (`platform-patch-fails`): the commit's platform
  does not exist, so there is no atlas of it.

A west workspace that is not the commit's platform no longer stops it (it did until the platform lock): the
build compares every project with the lock of the commit being built, builds as before, and an atlas whose
used projects differ is `mixed`, with one `platform-mixed` finding per project ("The platform").

Every stop and every failure is recorded in `bump/state.json` with its reason, so the stale line and `src:` carry
it (above), whether the bump came from the hook or from a hand-run `update`.

A declared board with **no** netlist does not stop it. `update` cannot make the netlist (the schematic
step is the engineer's, from a PDF), so stopping would block every firmware bump on a board that is not
ready, and the next `update` would stop the same way. The atlas says it covers less instead: `join` logs
the board, lists it in the MAP's boards section ("NO netlist"), and records `missing_boards` in
`inputs.json`; `project.atlas_state` turns that into a stale reason, so `status`, the MAP's `> **Stale:**`
line and every lookup's `src:` line carry it until a `join` finds the netlist (`stale.py` is unchanged).
A netlist made from the wrong PDF still stops `update`, because that one is a wrong answer, not an absent one.

A new or changed document with no distillation, of any kind, does not stop it: `update` lists the
documents added, changed or removed since the previous atlas (from that atlas's `source_files`,
else the inventory's own diff) with the distillation each one has, and names the ones without
(notes and spreadsheets have no distillation: an agent reads them as they are).

### Bumping when HEAD moves (`hook`, `bump.py`)

`update` is one command, so the remaining cost of a current atlas was remembering to run it after every
commit; in field use nobody did for twelve days while the branches moved about 100 commits. The bump on HEAD
moves is **opt-in** (`init` offers it): `hook install <target>...` writes a marked block into the firmware
repo's `post-commit`, `post-checkout` (not for a file checkout), `post-merge` and `post-rewrite` hooks, in the
hooks dir git resolves (`core.hooksPath`, the common dir of a linked worktree); a hook that is not ours keeps its
text and gets the block appended, and `hook uninstall` removes the block, deleting a hook that held nothing
else. The block does the cheap part in shell: it writes the checkout HEAD moved in to `bump/moved` (its mtime is
the move) and, unless `bump/worker.pid` names a live worker, starts `hook run` detached. It never blocks git.

The worker (`bump.run_worker`) waits until `moved` is `--debounce` seconds old (default 10: a rebase moves HEAD
many times) and no rebase, merge, cherry-pick, revert or bisect is in progress in that checkout, then runs
`update <target> HEAD` for each target there, under the bump lock, logging to `bump/log`, and runs `status`
so `current.json` and the MAP's stale line follow whatever happened. A move during the bump starts another
round when it ends; `bump/handled` records the last move a bump covered, so the extra workers that hooks start
before the first one has written its pid find nothing to do. One worker at a time (`bump/worker.lock`) and
one bump at a time (`bump/update.lock`, an exclusive `flock` that a hand-run `update` takes too and is refused
on, exit 3, naming the running bump). The worker drops the `GIT_DIR`-style variables a hook's environment
carries, which would point every `git -C <module>` at the firmware repo.

The previous atlas stays current until the new one has joined (above). A bump that stops or fails leaves its
reason in `bump/state.json`, from where the MAP's stale line and every `src:` line show it. The hook never runs
a second look: `update` queues the diff's batches and says so, and a reader is started by a person or a session.
`status` lists the installed hooks and each target's last bump. Measured on the synthetic project of
`tests/test_bump.py` with a target that has no board: five commits in a row are one bump, of the last commit.

## Derive helpers (`strain.py`)

`derive strain-budget <file.toml|json>` is a standalone helper that sits **outside the build and outside the pipeline** above: it reads no atlas, no document, no netlist and no record, only its input file, so the atlas has not grown a mechanics model. It exists because sessions sizing a strain or load sensor against an ADC's noise kept re-deriving section modulus, strain and bridge output in inline Python, and the constants drifted between reports; the atlas already marks such numbers `(derived)` and this gives them one formula source. It is a CLI verb only, not an MCP tool, because it has no atlas to look up.

Input: tables `[section]`, `[material]`, `[load]`, `[readout]`, every dimensional value a string with its unit (`"10 mm"`, `"200 GPa"`, `"50 nV/sqrt(Hz)"`); a bare number is refused, except the dimensionless `gauge_factor`. Sections: `solid_round` (`outer_diameter`), `round_tube` (`outer_diameter`, `wall_thickness`), `rectangular` (`width`, `thickness`, the thickness along the bending direction). Load: `force` with `lever_arm`, or `moment`; optional `axial_force` and `torque` (torque needs `shear_modulus`, and is refused for a rectangular section). Readout: `gauge_factor`, `bridge` (`quarter`, `half`, `full`), `excitation`, and `adc_noise_density` with `bandwidth` or `adc_noise_rms` (optional `data_rate` is echoed in the label). A missing unit, a unit of the wrong kind or a section outside the three is refused with one line naming the field.

Output: a table in SI, each row `(derived)` with its formula, the textbook one. Cantilever with a tip load: M = F*L; I and S = I/c from the section (round: pi*(D^4 - d_i^4)/64, rectangle: b*h^3/12); bending strain eps = M/(E*S), also at a tube's inner wall (c = d_i/2); axial eps = P/(E*A); torsion gamma = T*r/(J*G) at the outer and inner wall, with the 45-degree principal strain gamma/2 the gauge sees; tip deflection F*L^3/(3*E*I). Bridge: Vout/Vex = k*GF*eps with k = 1/4, 1/2, 1 for one, two (equal and opposite strain) and four active gauges; noise v_n = density*sqrt(BW) or the rms given; resolvable strain eps_res = v_n/(k*GF*Vex) and SNR = Vout/v_n at one sigma. Not modelled, and said so in the output: stress concentration, shear deflection, the Poisson-ratio gain of a transverse gauge pair, gauge nonlinearity, temperature, bridge imbalance. Tests reproduce a solid rod, a thin-wall tube and a rectangular flexure by hand to three significant figures.

## The replay harness (`scripts/replay.py`)

A lookup that claims to save calls proves it on recorded sessions, and `scripts/replay.py` is the one way to do it, so the numbers of two units are comparable. It scans a project's Claude Code transcripts (`~/.claude*/projects/<project>*/`, subagents included) for `Bash` calls matching a named pattern, pairs each with its `tool_result`, and with `--atlas-dir` and `--build-dir` replays it: **before** is the shell call re-run read-only against the build dir as it is now (1 call, its output characters), **after** is the mapped lookup, its `next=` pages followed to the end (pages, characters). `--report` prints the numbers-only table a task's `## Result` takes; nothing from the project (symbol, path, value) is printed.

`--use` prints the by-hand reads (PDF, netlist, `.config`, `zephyr.dts`) and the atlas lookups the transcripts made, by kind, and the bypass rate, with the agent eval's classifier (`agenteval/byhand.py`), so the two harnesses count a by-hand read the same way. Its table of patterns is the whole of what it may run: `config-grep` (`grep` over a `.config`, to `q config SYMS`) and `config-diff` (`diff` of two such greps, to `q config SYMS --vs`). A recorded command is never executed: it is parsed, and the harness runs an argument vector rebuilt from the parsed parts with whitelisted flags, no shell, so a pipe, a redirect, a substitution or any other command in the recording makes it not match. Every write (the lookup's caches included) goes under a temporary copy of the atlas dir, with `GIT_OPTIONAL_LOCKS=0`; the firmware tree and the real atlas dir are not written. A call whose replay fails is counted as skipped, not dropped. A new lookup adds a row to the table and a parser, not a script.

It is not a CLI verb or an MCP tool because it reads private transcripts: a verb ships in the wheel and an agent can call it, and a transcript holds the owner's prompts and a project's names. It lives in `scripts/`, outside the package, and runs from a checkout with the venv's `embarch_atlas`. Tests (`tests/test_replay.py`) use synthetic transcripts and a synthetic atlas dir only. The first run against a real project is owed.

## The agent eval (`scripts/agent_eval.py`, `scripts/agenteval/`)

The replay harness proves a lookup saves calls; the agent eval measures whether an LLM agent **answers hardware questions correctly** with the atlas. The same question goes to a fresh headless session in each **arm**: A, the firmware repo at the atlas's pinned commit plus the documents and the pinned build output; B, A plus the atlas (its folder, the MCP lookups, `MAP.md` and the `atlas-use` skill text); C, B plus the organizer's neighbour table. Each answer is graded against ground truth read from the primary sources, never from the atlas. It lives in `scripts/` for the replay harness's reason: it reads private transcripts and spends money, so it ships in no wheel and no agent can call it. The golden schema and `mcp --no-live` are the only parts that touch the package. Tests use the PL-1 fixture and a stub in place of the CLI, so the suite spends nothing.

### The golden set (`schemas/golden.schema.json`, `agenteval/golden.py`)

One JSON Lines file per atlas, one question per row, read by this harness and by the stretch's deterministic `eval` (which uses the optional `lookup` field; the harness ignores it). Fields: `id`, `kind` (nine: `pin-net`, `part-value`, `datasheet`, `dt-kconfig`, `circuit-purpose`, `supply`, `cross-board`, `unknown`, `change-impact`), `difficulty` (`easy`, `medium`, `hard`), `pilot`, `q`, `type` and `expect` (the grader and its expected value), `truth` (one sentence, for the judge and the reader), `cites` (each naming how it was verified: `[image]`, `[text]`, `[source]`, `[config]`, optionally followed by a comma and words), `basis` (`read`, `computed`, `inferred`), `bench` (null, or the one check at the board that settles it), `leak` (`none`, `repo`, `source`, `repo-contradicts`), `lookup`. No other field is accepted, so a misspelt one is refused.

The loader refuses a set, naming every problem with its line number: a row that fails the schema (an unknown `type`, a `number` without `tol_pct`, an `expect` of the wrong shape for its type), a `string` regex that does not compile, a `choice` value outside its choices, a repeated id, a cite with no verification method. A question of kind `unknown` or of type `unknown` or `none` may cite without one, because its cite names the document whose absence makes the answer so. It warns, without refusing, when fewer than one question in ten is `unknown` or `none` and when no question is a trap (`repo-contradicts`). `agent_eval.py golden <file>` prints the counts by kind, difficulty, grader, leak, bench, basis and pilot, the no-leak subset's size and the sha256 that freezes the set; every run records that sha256. The **no-leak subset** is the questions marked `leak: none`; the **traps** are `repo-contradicts`; a question **the atlas covers**, for the bypass rate, is any whose kind is not `unknown`.

`tests/fixtures/pl1/golden.jsonl` is twelve invented questions on the PL-1 board, every kind and every grader type once at least. A client's golden set stays local, beside that project's atlas, in a folder git already excludes.

### Deterministic graders (`agenteval/grade.py`)

Pure functions from a question and the agent's answer block to `correct`, `wrong` or `abstained`. **Abstained** is the literal `unknown` given to a question that has an answer (a `none` question included, unless its `expect` lists `unknown`). Comparisons are case-insensitive after trimming, except SI prefixes, where `m` and `M` differ. An answer block's `items` is read first; with no items, the grader reads the `answer` text.

| `type` | Correct when |
|---|---|
| `pin` | The set of pins equals the expected set after normalising each to its port and number: `P1.3`, `gpio1 3`, `&gpio1 3`, `GPIO1_3`, `P1_03` are `P1.03`; `PA_4`, `GPIOA 4` are `PA4`. An item that names no pin is wrong |
| `net` | Set equality, board prefix (`main:`) and a leading `/` stripped |
| `number` | The value, read from `value` and `unit` or else from the answer text (`10 mΩ`, `797 mV`, `4 KiB`, `4,096 bytes`, the RKM forms `4k7` and `2R2`), converted to the expected unit within `tol_pct`; 0 means equal after rounding to the expected value's printed decimals. A missing unit is taken as the expected one; a unit of another kind, or an unconvertible one (`mmHg` for `psi`), is wrong. Byte prefixes are binary (`k`, `K`, `Ki` = 1024). A number glued to a letter (`R17`) or a hex literal is never read as the value |
| `string` | An `accept` regex is searched, with the anchors the set writes (`^…$` for a whole answer), in the answer, in each item, and in the answer's leading clause (the text before ` (`, `;`, `, ` or ` - `), and no `reject` regex is found in the candidate that matched; with no candidate accepted, a `reject` found anywhere names the cause. So `Zephyr's max17048.c` and `max17048.c (…); bq27426.c is not compiled` are right for `max17048(\.c)?$` with `reject: bq27426`, and `bq27426.c and max17048.c` is wrong |
| `bytes` | The items, or else the `0x` tokens of the answer (else its decimal tokens under 256), in order, equal the list |
| `bool` | `value` if it is a JSON boolean, else the answer's first word when it is `yes`, `true`, `no` or `false` (`No. U8's enable is tied to …`), else exactly one polarity among them in the answer |
| `choice` | The answer names exactly one of the choices as a whole word, and it is the value |
| `set` | `exact`: set equality after normalising refs and labels (board prefix and `&` stripped unless the expected item carries a prefix; hex compared as numbers). `require`/`forbid`: every required item present, no forbidden one |
| `map` | `items` is an object holding every expected key (case-insensitive; else the one answer key whose underscore-separated words contain the expected key's words in a row, so `output_min_counts` stands for `min_counts`), each equal under the rule its expected value's shape implies: a boolean as `bool`; a number as `number`, with the unit taken from the key's suffix (`_ua`, `_mv`, `_hz`, `_ms`, `ohms`, `milliohms` …), so `"70 mA"` matches `current_ua: 70000`, and the map's own `tol_pct`; a list as `set`; a hex string as a number, read from the answer's one hex token when the value carries words (`Mode Configuration (0x09)`); a pin string (`P0.00/TX`) as `pin` on its pin; any other string as equal or as a whole-word run inside the answer (`high` in `pulled high`), with the high-impedance synonyms (`hi-z`, `high impedance`, `tri-state`, `floating`) one word |
| `unknown` | The answer is the literal `unknown`. A value, however hedged in prose, is wrong |
| `none` | The answer is one of the listed literals |

`judge` questions are graded by the judge (below), never here.

### The answer contract (`agenteval/answer.py`, `agenteval/prompts/`)

Every arm gets the same shared system prompt (`prompts/system.md`): the role, where the documents and `build-pinned/` are, the rules (answer from the sources, cite, `unknown` when they do not say, `none` when the thing does not exist, never from memory) and the answer block. Arms B and C append `prompts/atlas.md` filled with the pinned atlas's `MAP.md` and the `atlas-use` skill text, verbatim: what a real session in that repo gets, injected rather than discovered so the run does not depend on which memory files a stripped session loads. The question sent is the row's `q`, and for a `map` question one more sentence naming the keys `items` must carry (`Give items as an object with exactly these keys: …`): the answer contract asks for the keys a question names, and twenty of the first client set's twenty-eight map questions name the quantities without the keys. Every record carries the sha256 of the text sent, and a final run whose text differs from today's is stale and runs again. The agent ends with one fenced JSON block, fields `answer`, `items`, `value`, `unit`, `confidence` (`high` defined as "I would change the code on this without checking further"), `cites`, `label` (the provenance of the atlas fact the answer rests on, or null) and `basis`. The extractor takes the **last** fenced block tagged `json` or untagged; none, a last block that is not JSON, or one without `answer` is `invalid: no-answer`. A `structured_output` object in the result event, when the run asked for one, is read first.

Per-run classes: the verdict (`correct`, `wrong`, `abstained`, `invalid`); **wrong and confident** (wrong with `confidence: high`); **wrong under a trusted label** (wrong, with a label of `deterministic`, `llm-verified`, `engineer-confirmed` or `engineer-declared` computed from the run's stream by `label.py`; the label the agent wrote is not read); **unknown when unknown** (correct on an `unknown` or `none` question).

### The stream and its metrics (`agenteval/metrics.py`, `agenteval/byhand.py`)

A run's `stream-json` output is parsed into the `init` event (tools, MCP servers and their status, CLI version), every tool call paired with its result, the assistant text, the `rate_limit_event`s and the `result` event. Per run: tool calls by tool; **atlas lookups** (an `mcp__embarch-atlas__*` call, or a shell call to `embarch-atlas … q`); **by-hand reads**, one per kind a call touches: `pdf` (a `Read` of a PDF, or `pdftotext`, `pdftoppm`, `pdfimages`, `mutool`), `netlist` (`netlist.json`, `bom.json`), `config` (`.config`), `dts` (`zephyr.dts`), from a `Read`, a `Grep` path, or a shell reader (`grep`, `cat`, `sed`, `jq` …) naming the file; tokens (input, output, cache write, cache read) and `total_cost_usd` from the result event, cost per model from its `modelUsage`; duration, API duration, turns; the main model (the costliest in `modelUsage`, recorded per run because an alias can move); and the quota, the `utilization` of the week and the highest among the shorter windows of the `rate_limit_event`s, with `rejected` or an API status 429 read as a rate limit. The **bypass rate** is by-hand reads over by-hand reads plus lookups.

### The per-run sandbox (`agenteval/sandbox.py`)

The agent under test must not read the golden set, the real atlas in arm A, sibling checkouts holding newer board files, or earlier transcripts. Two layers.

**A view, not a copy.** The project comes from the atlas: `atlas.toml` gives the firmware repo, the west workspace and the documents folder; `atlases/<id>/atlas.json` the pinned commit. One **template** is built per project, outside every repo: a fresh repository holding only the pinned commit (`git init`, `git fetch --depth=1 <repo> <sha>`, detached checkout), so it has the commit's tracked files and one commit of history, writes nothing in the source repository, and its HEAD equals the atlas's commit, so the atlas's staleness check reads fresh; plus `build-pinned/` with the pinned build's `.config`, `zephyr.dts` and `compile_commands.json`. Git-excluded files (`CLAUDE.local.md`, `.mcp.json`, the `embarch/` folder) are not in it. Each run starts `unshare --user --map-root-user --mount --pid --fork --kill-child --mount-proc` and, in order: binds the west workspace onto itself read-only (the `code` and `states` lookups read its modules, and arm A may grep them); stages the documents folder and, for arms B and C, the atlas folder on binds under the run directory, since the next mount shadows their paths; mounts an overlay at the firmware repo's **original absolute path** (lower: the template; upper: the run's own layer), so the atlas's absolute paths need no rewriting and the real folder is hidden behind it; binds the documents back read-only; mounts the atlas folder as a second overlay at `<repo>/embarch/atlas` (lower: the staged atlas; upper: the run's atlas layer), so an arm's atlas can be any snapshot folder; binds the run's `tmp/` over `/tmp`; mounts an empty tmpfs over every hidden folder (the eval's own folder, every sibling worktree outside the atlas folder, the login folders' `projects`, `skills`, `agents`, `commands`, `rules`) and an empty file over every hidden file (the login's `CLAUDE.md`); then drops to the real uid in a nested user namespace and starts the agent in the repo. A hidden path that would cover a needed one, or a run layer under the read-only workspace, is refused before anything starts; `/tmp` is left unmasked, and the plan says so, when a needed path is under it. Every write the agent makes (the usage log, a lookup's cache, a scratch file) lands in the run's layers, kept with the result. The wall-time limit sends SIGKILL to the outer `unshare` (it blocks SIGTERM while it waits), and `--kill-child` with the PID namespace takes the whole tree with it, the MCP server included. **Fallback** when an overlay cannot be mounted in a user namespace (`overlay_works`): a full copy of the template, documents and atlas per run, with `atlas.toml`'s `fw` rewritten to the copy, and the audit alone guarding the rest.

**An audit, always.** After the run every path the transcript's tool calls touched is listed: a `Read`, `Write` or `Edit` path, a `Grep` or `Glob` root, each path-like token of a shell command (absolute, `~/`, `../`, or a relative token with a slash, resolved against the shell's working folder, which follows every `cd` and carries to the next shell call as the Bash tool's does; an absolute token whose top folder does not exist, like a `sed` address, is not a path), and every absolute string an MCP tool was given. A path under a hidden or forbidden root (arm A: the atlas; the copy fallback: the real repository and atlas) or outside every allowed root (the view, the documents, the workspace, the system folders, `/tmp`) marks the run **escaped**.

### Arms and the runner (`agenteval/arms.py`, `agenteval/runner.py`, `agent_eval.py`)

A local TOML names the golden set, the results folder (outside every repository), the models, arms, repeats, parallelism, the per-run limits and, under `[project]`, the atlas folder and id, the Python and atlas source that serve the MCP lookups, the `atlas-use` skill file and extra folders to hide or keep read-only; `[arms.<name>]` overrides any of the atlas fields for one arm, so arm B can point at a snapshot of today's atlas while arm C reads the organizer's rebuild. Arms are declared in `arms.py`: **A** documents; **B** atlas, whose MCP server is started with `--without near --without product --without chain`; **C** neighbours, the same server with those three organizer lookups. B and C share the atlas folder, `MAP.md` and the skill text, so the difference between them is the three lookups. **C2** is C with one paragraph appended to the system prompt (`prompts/neighbours.md`) naming the three lookups and when to use them, for measuring whether an agent finds them from their descriptions alone; it runs only when asked for (`--arms C2`). **Arm C refuses to run** until its atlas holds `near.json` and the MCP server from its source lists `near`, `product` and `chain` (listed by starting the server with `live=False`, no Core call); a run asking for an arm that is not ready refuses as a whole, before any session starts, naming each missing piece. Each run checks the lookups the session was really offered in its `init` event: an atlas arm offered a lookup it must not have, or lacking one it must, is a harness failure.

One run is one question, one arm, one model, one repeat, one fresh session: `claude -p --model <alias> --output-format stream-json --verbose --setting-sources "" --strict-mcp-config --mcp-config <JSON> --tools Read,Grep,Glob,Bash --allowedTools <the four, plus mcp__embarch-atlas for B and C> --permission-mode dontAsk --disable-slash-commands --system-prompt <text> --max-budget-usd <cap> --no-session-persistence`, the question on stdin, the stream to the run's folder. The MCP configuration and the prompt are passed inline, since the results folder is hidden inside the sandbox; the server entry is `<python> -m embarch_atlas.cli --atlas-dir <the view's atlas> mcp --no-live --atlas <id>` with `alwaysLoad`. `--json-schema` with the answer schema is added under `answer_mode = "schema"`; the default is the fenced block, because structured output is a tool the model must call and whether the CLI offers it beside `--tools` has not been measured. Before anything runs, `claude --help` must list every flag the command uses (`--system-prompt-file` exists but is not listed, so the prompt is passed as text). The environment drops the parent session's `CLAUDECODE` and `CLAUDE_CODE_*` variables and sets `CLAUDE_CONFIG_DIR` when the TOML names a login.

`run --dry-run` writes the per-arm system prompts under `results/prompts/` and prints, per arm and model, the exact command (the prompt as `"$(cat <file>)"`), the sandbox plan (repository and commit, template, atlas, read-only folders, every hidden path, `/tmp`), the plan's size, the estimated cost of the runs left, per arm and model from the stored averages (without a stored run, $0.35 on Opus and $0.18 on Sonnet) and for the judge, the wall time, and every refusal; it starts no session. `probe` starts each arm's sandbox with a probe in place of the agent and checks, with no model call: the real uid, the repository as working folder, HEAD at the pinned commit, `CLAUDE.local.md` and `.mcp.json` absent, the atlas present only where the arm has it, `build-pinned/` complete, the documents visible and read-only, every hidden folder and file empty, a write landing in the run's layer, the real folders' modification times unchanged, the atlas MCP server listing its lookups and no live tool, and a PID namespace of its own.

The runs are interleaved in a seeded random order and run three at a time. **Limits**: the wall time (SIGKILL to the process group, which takes the namespace with it) and the spend cap per run. **Validity**, in order: a rate limit in the stream (`rejected`, or status 429) is `rate-limited`, is not an attempt, and stops the runner; an escape; a timeout; no result event (`harness`); the result's subtype (`budget`, `turns`, `api-error`); an atlas arm whose MCP server is not `connected`, or arm A offered an MCP tool (`mcp-missing`, `harness`); no answer block. An invalid run is rerun once; the second failure is final, `wrong` for a timeout, spend cap, turn limit or missing answer (the agent failed), `invalid` for an escape, an API error or a harness failure. **Quota**: every run's own `rate_limit_event` gives the login's use; at the TOML's `quota_stop` (80 % of a window shorter than a week), at `week_stop` or at the dollar stop (`agenteval/guard.py`) no new run starts and the runner exits 3. **Resume**: `runs.jsonl` is append-only, one record per attempt, and a restart skips every run id with a final record. A record holds the run id, attempt, status and cause, verdict and reason, the answer block, the final text, the metrics, the escapes, the files in the run's layer, the golden set's and the system prompt's sha256 and the sandbox mode.

### Grading after the run and the report (`agenteval/report.py`)

`grade` regrades every final run's stored answer block against the golden set as it is now, at no model cost, so a corrected truth (a new sha256) changes verdicts without a rerun; `grade --judge` judges every judge question not judged yet and `--second-look` judges the sample and the flips with the second model, both appending to `judged.jsonl`. `report` regrades the same way and prints: **0** spend over every attempt per model against the estimate per run, the ratio the pilot's gate reads; **1** arms by models: valid runs, correct and E1 % (correct over correct, wrong and abstained), wrong, wrong and confident, wrong under a trusted label, abstained, invalid, unjudged, the E2 bypass rate on covered questions, and the median tool calls, tokens, seconds (the result event's duration) and dollars per run; **2** correct over valid by kind and by difficulty; **3** the paired change A to B and B to C per question, model and repeat (fixed, broken, both right, both wrong) with the broken ones listed; **4-5** the headline numbers on all questions, the no-leak subset and the traps; **6** unknown when unknown, with the wrong answers; **7** dollars and seconds per correct answer; **8** the share of questions with the same verdict in every repeat, flagged below 90 %; the invalid attempts by cause; and the judge's second-look disagreements. A column holding more than one model id is named. `--public` keeps numbers and question ids only (a wrong unknown is named by its id); the default local form adds the wrong unknowns' answers and every final run's answer, and says on its first line that it is never to be published. `tests/golden/agenteval_report_public.md` is the public report of the PL-1 stub run.

### The judge (`agenteval/judge.py`, `prompts/judge.md`)

Only `type: judge` questions (what a circuit is for, a change-impact explanation) go to an LLM, and it judges rubric points, not answers. **Input**: the question, the `truth` sentence, the numbered `must` and `must_not` points, the agent's answer block and the paragraph before it; never the arm, the model or the transcript. **Output**: one boolean per point, with a verbatim quote for each true one. A `must` point whose quote is not in the answer counts as not met; a `must_not` point counts as met on the judge's word. **The verdict is computed**: `abstained` when the answer is `unknown` (no call is made), `correct` when every `must` is met and no `must_not`, else `wrong`; a reply that cannot be read is `invalid` and is not cached. The call is the stripped form (`--tools ""`, empty MCP config, `--setting-sources ""`, a short system prompt, the prompt on stdin, a $0.25 cap). Judgements are cached by the hash of the judge prompt version, the model, the system prompt and the input, so a rerun of the report costs nothing. **Second look**: every tenth judged run (in a fixed order by the hash of its run id) and every run whose points differ from another repeat of the same question, arm and model, and every run the first judge's verdict leaves wrong under a trusted label (`scripts/agenteval/README.md`, "The judge's second look"), are judged again by a second model; the disagreements are listed by run and question.

## What an LLM step may and may not do

- May: read page images and the text layer; write records, prose, the card, the
  section plan; propose invariants (`check` records); propose interface rules.
- May not: write a number that is not on the cited page (untagged), invent a
  citation, edit a deterministic record, delete a failing record, fetch anything.

## Caching

RM worklist units are keyed by section id + page-text hashes + procedure version;
the model goes into the cache entry, so regrouping work items never invalidates
frozen output. Second-look verdicts are frozen as `cache/llm/sl-<key>.json` and
reused by every later atlas whose fact has the same key: a hash over **the fields the second look
checks for that kind** (`secondlook.CHECKED`: a pin's number, name, direction, type, active level,
I/O and power flow; a limit's symbol, condition, values and unit; a conflict's text, sources and refs;
...) and the text of the cited pages. A field the look does not check (a description, a note, a quote) can change without voiding
the verdict; a verdict found under the older whole-record key is aliased to this one on first use.
The compare checks every value the reader is asked for that the key covers: a limit or timing's `cond`
by meaning (`text_value_verdict`: reworded is confirmed, clearly different words or
quantities are a conflict, an ambiguous overlap is unresolved, a reader that states none is silent), a
strap's `condition` by the pin state it names (`pin_states`: the same state, or both saying the address is
fixed, matches; different states conflict; high-impedance, hi-z and high-Z name the floating state, open-drain names none, and a negated word ("not floating") is not counted; an address strap whose value agrees but whose wording names no
state is unresolved as "values agree, wording differs", never a conflict; a mode strap keeps
`text_value_verdict`), a
register's `width` numerically. This tightening did **not** bump `CHECKED_VERSION`: verdicts already
frozen under a current key stay frozen, including a `confirmed` that never looked at the condition or
width, because a bump re-reads every fact in every atlas. They are corrected when the fact's checked
fields change, or by a deliberate `CHECKED_VERSION` bump if a full re-look is wanted. When several entries share a
unit key, the one whose recorded file hashes match the files on disk wins, then the newest; a
newer freeze of the same files marks the older entry `superseded` (kept, never deleted).

The `code` index is cached in two layers: one file's extraction under `cache/code/f/` by its content
hash, which every build of the same tree shares, and one build's source set and extractions under
`cache/code/` by its `compile_commands.json` and `.ninja_deps` bytes. A load revalidates each file by
size and mtime and re-extracts only the ones that moved; the `CONFIG_*` conditions are evaluated per
query against the build's `.config`, so the extraction itself never depends on a configuration.
`INDEX_VERSION` in `codeq.py` invalidates both layers when the extractor changes.

## Document kinds and coverage

### Where documents come from

A document is a file in the sources folder (`[project] sources`, relative to `fw`) or in the shared library
below: `inventory` lists it (`inventory.list_sources`, `sources_of`, `doc_path`), `doc prep` copies it and
records the copy's path in `doc.json`, and an answer in `answers.toml` names it by its sha256. A part with no
document is a row of `missing.md`.

**A shared datasheet library, and a copy of every file an atlas used, keyed by sha256** (owner decision,
2026-11-17; built 2026-11-17 as below, in `library.py`):

- **The library** is one local folder, outside any firmware repo, that the engineer fills by hand and any
  project's `atlas.toml` can name. `inventory` and `missing` read it beside the sources folder, so a datasheet
  supplied once serves the next project. The tool never writes into it.
- **The copy.** A file an atlas reads past the inventory (a document it translates, a schematic it ingests),
  from the library or the sources folder, is copied into the atlas directory (`<fw>/embarch/atlas/`) under its
  sha256, and every later step reads the copy. The distillations in `docs/` are shared by every atlas of the
  project, so the copy sits beside them, not under one `atlases/<id>/`. A library file that is edited,
  replaced or deleted, or one shared with another project, never changes what an atlas was built from.
- **Versions and answers stay keyed by content.** A new revision dropped into the library is a new sha256 and
  comes in as any changed document does: the inventory diff, a confirmed file going back to proposed,
  `mark_supersession` for an older revision. `answers.toml` needs no new key.
- **Still no fetching, inside the pipeline.** The library is filled by the engineer, never by a download, and a part with no
  document in either folder is still a `missing.md` question. Chosen over an opt-in fetcher (alone, or filling
  the library), which would put network access and a licensing question inside a tool that is fully local, and
  over today's rule alone, which has every project supply the same datasheets again by hand.
  `fetch-text` does not reopen this: it is a standalone research verb outside the pipeline, and nothing it
  fetches is distilled or enters the library, which is all the 2026-11-17 rejection of an in-pipeline fetcher covered.

What was built, and the readings taken where the decision left room:

- **The setting** is `[project] library` in `atlas.toml`. Unset, nothing in `library.py` runs and `inventory`
  and `missing` write what they wrote before (the manifest has no `library` key). A set folder that does not
  exist is an error, as a missing sources folder is, so a drive that is not mounted never reads as an empty
  library.
- **The scan.** `inventory` hashes and classifies the library's files, but a file enters the manifest only when
  tied: to a BOM part by a part token (`coverage.doc_patterns`) or a rung (`coverage.match_document`); to the
  MCU role by `[mcu] part` in its file name, title or pages 1-2; by an engineer's confirmation (the same
  sha256, or the same file name, so a changed file reaches `missing` as "confirmed earlier; the file changed
  since"); or by being a `[[boards]] pdf` the sources folder lacks. The others, which serve other projects, are
  in neither the manifest nor "Supplied documents nothing uses". A tied file carries `library: true`, its
  `file` relative to the library, and the manifest names the folder in `library`. A file with the sources
  folder's sha256 is always listed, as `duplicate_of` the sources folder's file, which wins. A name both folders
  have with different content becomes `library/<name>` with `library_path` for the real one. (The task
  sketched `origin = "library"`; `origin` already holds the Zone.Identifier host, so the flag is `library`.)
  Ties read the BOM, so `missing` runs `inventory` again first when a library is set: a library file is
  picked up once the boards' parts are known, without an `inventory` of the engineer's own.
- **The index** (`inventory/library-index.json`) holds each library file's size, mtime, sha256 and record; a
  file whose path, size and mtime match, with the same kind override, is not read again.
- **The copy.** `doc prep` and `schematic` copy the file they read to `files/<sha256>/<file name>` in the
  atlas directory (once; an existing copy is kept), and `doc.json` `path` is `files/<sha256>/<file name>`,
  which every reader (`resolve_pdf_path`, `secondlook`, `columns`, `regparse`, `check`) already resolves
  against the atlas directory. This holds with no library set: the copy guards a replaced sources file too.
  `inventory` copies the file of a document prepped before this, when the manifest's file still has the
  sha256 `doc.json` records. A board PDF is found in the sources folder, else the library (`project.board_pdf`).
- **Never**, in the document pipeline (`inventory`, `missing`, `doc prep`): no download, no network call, no write into the library folder (a test runs `inventory`,
  `missing` and `doc prep` against a read-only library with sockets disabled).
- **Not wired**: a schematic ingest's `source_file` still names the original path; only the copy is kept.

### Kinds

`inventory.KINDS`: `schematic`, `datasheet`, `reference-manual`, `errata`, `appnote`, `prd`, `standard`, `spreadsheet`,
`notes`, `other`. The classifier reads the PDF's metadata and first three pages:

- **`schematic`** needs real evidence (`project.schematic_evidence`, the one test, for `inventory` and for
  `init`'s board hint): an EDA tool named as a word in the Creator or Producer, `.SchDoc` in the text, or net
  information in the outline. `Acrobat Web Capture` and `Allegro MicroSystems` are not EDA tools.
- **`appnote`**: `application note`, `application report`, `app note`, `user guide`, `technical note` or `tech note` in the title,
  the file name or the top of page 1, or an ST `AN`/`UM`/`TN` document number. It is tested before the datasheet
  rule, and before a "reference manual" mentioned in the first page's text, which a note may well cite; a
  title saying reference manual comes first, and so does a user's guide that is one (below). What a document calls itself beats what its first page cites: a
  title or file name saying datasheet, or a first page saying so before it names a note, keeps it out of this
  kind, since a datasheet's front page often lists its companion note. An app
  note may name parts and never by itself covers one: where a token or a rung finds one it is **supporting
  material**, shown beside the part in `missing.md` and `MAP.md`, and the join reads no pin record or limit from
  it. Its translation uses the datasheet procedure, and its card says which part it supports. `--confirm` refuses
  one and names the way: `--kind <file> datasheet`, if the kind is wrong.
  **A user's guide that is a reference manual is `reference-manual`**: "user's guide" is the only note wording
  it has (no application note or report, no technical note, no `AN`/`UM`/`TN` number) and a line at the top of
  page 1, at most 80 characters and not citing one ("see", "refer", "in the" ...), calls it a reference manual.
  Chosen because a kit's plain user's guide often cites the MCU's manual on page 1, but as a sentence, not as
  its own title line; a citing line keeps it `appnote`. Tested before the appnote rule
  (`inventory.guide_is_reference_manual`).
- **`standard`** (after `prd`, before `datasheet`): a standards body's designation in the title, or a title
  saying Specification or Standard with a release line and no datasheet headings ("Standards and
  specifications" has the rule). The title is the PDF's Title and the first three lines of page 1, and a
  designation cited there (`per`, `to`, `compliant` ... before it) does not count. A standard covers no part
  (`coverage.DOC_KINDS` leaves it out) and is never listed as a document nothing uses.
- **A `.docx` or `.doc`** whose name or title says PRD or requirements is `prd` with `needs_export: true`, and
  `missing.md` asks for it as a PDF. The tool does not convert it. Any other Word file is `other`. Once a PDF of
  the same stem is in the sources folder the Word file is `superseded_by` it and the question goes away.

`--kind <file> <kind>` overrides the classifier, in `[documents."<sha256[:12]>"]`. It applies at inventory
time, `manifest.md` shows it beside the kind, and it ends when the file's content changes. The manifest stays
byte-identical across runs with an override present. `missing --kind` (and `--confirm reference-manual`) also
rewrites `kind` in the `docs/<doc_id>/doc.json` of an already-prepped document with the same sha256 and says so;
a document not prepped yet gets the manifest's kind from `doc prep`.

### Covered, proposed, missing

`coverage.py` is the one reader: `missing`, the join and what the join feeds (`net_trace`, `pins.json`,
`MAP.md`, the graph) all ask it which document covers an MPN. A part is **covered** by a document whose part
tokens match its MPN, or by one the engineer confirmed, or, when neither holds, by a rung that says covered. It
is **proposed** when only a weaker rung ties a document to it, and **missing** with none. A proposal is one row
of the ✓/✕ table that opens `missing.md`, so a file already supplied is confirmed, not asked for again.

**A part named in passing is not covered.** A datasheet names its own part in its title, keywords, subject or on
page 1; a comparison table or a companion-part sentence on page 2 names another. So a document's part tokens
(`inventory.detect_ids`, up to `PART_LIMIT`) are read from those and page 1 only (`FRONT_PAGES = 1`), and `exact`
covers on page 1 or an ordering-information page alone. A part named anywhere later is at most proposed, a row to
confirm; `missing --reject` stays for a mention that still lands on page 1. Chosen over keeping pages 1-3, which
silently stopped asking for the datasheet of any part a neighbour's page 2 mentioned. Measured only on synthetic
fixtures: a real datasheet whose own part first appears on page 2 (a long cover page) is proposed, not covered.
A manifest written before this keeps its old tokens until `inventory` runs again.

Part tokens (`family_regex`) require two digits on purpose, so a bare vendor family never covers every part, and
that means they cannot read every shape: `QRS7TUV`, `88LOG2G11`, a mixed-case `abC54X20`. The rungs go the other
way round. The BOM's MPNs are known, so each is looked for in the supplied documents (kinds `datasheet`,
`reference-manual`, `other`; not a superseded or duplicate file). Strongest first:

| Rung | Matches | Counts as |
|---|---|---|
| `exact` | the normalised MPN as a whole token in the text, on page 1 or an ordering-information page | covered |
| `link` | the schematic's datasheet-link parameter: its URL basename is the file's name, ignoring case and query, or it equals the file's Zone.Identifier HostUrl | covered |
| `exact` | the normalised MPN anywhere else | proposed: a datasheet can name another part in a typical-application note |
| `stem` | a stem of the MPN (packaging cut after `,` `+` `/` `#`, then trailing characters one at a time, down to 5, holding a letter and a digit), as a whole token or token prefix, ignoring case, in the file name, the PDF title or pages 1-2 | proposed: a stem also matches a sibling part |
| `series` | the title or page 1 says `<prefix> Series` or `Series <prefix>`, and the MPN starts with that prefix | proposed |

An MPN with no digit, or under 5 characters, has no `exact`, `stem` or `series`: `BARREL` on a page says nothing.
Each result is `{mpn, file, rung, evidence}`, `evidence` saying what matched and where. Rungs run only for a part
no token or confirmation covers; they never add a second document to a part that has one.

**What the join reads pin records from is narrower than what stops a question**, because a wrong document there
is a wrong fact and not a question left unasked. `part_docs` holds the distillations whose own identity matches
(`part` and card `aka`), the distillation of a confirmed document, and, only when those give nothing, the
distillation of a covering `exact` or `link`. A part token in the manifest alone never gives a pin map: it can be
a mention on page 2. A part covered by a file with no distillation that speaks for it is `part_supplied`:
`net_trace` lists it as "supplied, not translated yet", not under "Datasheets needed", and `MAP.md` apart from the
parts with no document. `walk_stops` does not count it.

**Confirmed and rejected** documents are tied to the file's sha256. A rejection takes a document off a part
whichever way it got there, in `missing` and in the join, and holds until the content changes; a rename changes
nothing. A confirmed file whose content changed goes back to proposed, with evidence saying so; a confirmed
file that is gone is asked for again. Answers apply over the stored rung results, so a confirmation never
rescans. The join picks them up at the next `join`, and `status` says the atlas is stale until then; `net_trace`
reads them at once.

Page text comes from `inventory/text/`, written by `inventory` (or read once from the file, for a manifest older
than the cache); `missing` runs no poppler over a document it has. Rung results are kept in `inventory/matches.json`.
Neither is in the manifest.

### The MCU's own documents

`[mcu] part` is matched as a token or token prefix, ignoring case, against a document's title, file name and
pages 1-2. A `reference-manual` or `errata` document that names the MCU this way is the MCU's, whatever its part
tokens say. Some vendors publish one datasheet with the full register documentation and no separate manual, so
when there is no reference manual and a `datasheet` or `other` document of 300 pages or more names the MCU, the
reference-manual question becomes a row of the table: `<file> serves as the reference manual`. Confirming it sets
the document's kind through the override and rewrites the manifest; its doc_id does not move. When `[mcu] ref`
names a module whose MPN differs from the SoC, the module's own datasheet question stays open.

### Reference-manual layouts read

`mcu rm-outline` and `mcu vote` read two layouts. Each has its own detector, and a manual that fits neither
yields no chapters or no register sections rather than a guess.

- **ST-style.** Chapters are the level-1 bookmarks. A register section is a heading ending in its name in
  parentheses (`1.1.1 PORT mode register (PORTx_MODER)`), matched by `REG_NAME_RE`; its page prints
  `Address offset:`, `Reset value:` and one `Bits 7:0 NAME: ...` line per field, with the access letters in a row
  above them.
- **Product-specification (Nordic-style).** One level-1 bookmark, the file name, holds every chapter at level 2.
  `unroot_toc` drops that root and moves each level up one, so the level-2 entries are the chapters
  (`outline.json` keeps the root title as `root`). The guard that keeps an ST manual unchanged: the root fires only
  when it is the only level-1 entry and first in the list, its title has no section number (an ST one-chapter
  outline reads `1 Port block`, a real chapter whose children are its sections), and at least two level-2 entries
  sit under it. A register section is a numbered child, titled with only the bare upper-case register name
  (`5.1.1.2 CTRL`, `EVENTS_DONE[n]`, `BARE_REG_RE`), of a container titled `...Registers`. The container is
  flagged as a register section too; headings with spaces never match, so an ST container is unaffected. The page
  prints `Address offset:`, a `Bit number 31 30 ... 0` row, an `ID` row with each field's letter under its bits,
  a `Reset 0x...` row, and a field table headed `ID R/W Field Value ID Value Description` with enumerated values
  on the rows beneath each field. `parse_nordic_fields` takes each letter's bit range from the `ID` row's column
  (the nearest bit number), the access and name from the table row, and fills uncovered bits with `Reserved`,
  yielding the same register record as the other layout. A field row is accepted only when its letter appeared in
  the `ID` row and it follows the table header.

**Verified only on synthetic pages** in the shape the issue described; the owner-side debt is one `mcu rm-outline`
and `mcu vote` run on the real nRF54L-series datasheet, where column alignment of the `ID` row in the real text
layer is the likeliest place to differ.

### Documents nothing uses

`missing.md` closes with `## Supplied documents nothing uses`: documents covering no BOM part (passives included)
and no MCU role, proposed for none, supporting none. A schematic, PRD, spreadsheet or notes file has its own role
and is left out, and so is a superseded or duplicate file. This is how a wrong file or a mis-typed document shows
up. Not measured on a real board in this unit (synthetic fixtures only).

## Answers to missing.md and generic function cards

`inventory/answers.toml` holds one table per part number (`[parts."<MPN>"]`), written by
`embarch-atlas missing --answer <MPN> ...`, `--confirm` and `--reject` (which rewrite the file, dropping
hand-written comments) and read by `missing` and the join. `answer` is one of:

- `document` with a `file`, a `sha256` and the `rung` that proposed it (`engineer` when none did), from `--confirm`;
- `supplied`: the engineer will put the file in the sources folder; `missing.md` lists it as answered
  until the manifest covers the part (then it is simply covered) or a rung proposes a file for it;
- `not-needed` with a `why` (required);
- `standard-function` with a `function` and a `pins` map from the part's pin number or netlist pin name
  to the card's pin (`{ "1" = "G", "2" = "S", "3" = "D" }`; several part pins may name one card pin, a
  MOSFET's drain tab). The map must cover every non-optional pin of the card and is checked against the
  pins of the parts that carry the MPN. A malformed file is reported (`missing` and `inventory` exit 2;
  `net_trace` says it ignored the file) and never half-applied.

A table may also hold `rejected = [{ file, sha256 }, ...]`, from `--reject`, with or without an `answer`. A
`not-needed` or `standard-function` part gets no proposal: the engineer decided.

`[documents."<sha256[:12]>"]` holds what the engineer said about one document: `file`, `kind` (the override) and
`not_reference_manual = true` (`--reject reference-manual`). Keyed by content, each ends when the file changes.

A **generic card** is a function template in `answers.CARDS`: n-mosfet, p-mosfet, diode, schottky, tvs,
thermistor, inverter, and, nand, buffer-oe, decoder-1of2. Each pin has `dir`, `type` and, where current or
a signal passes, `flow` (a MOSFET's drain and source are `bidir`, its gate a `sink` marked `control`;
logic inputs `sink`, outputs `source`; a TVS or thermistor has none). The join turns a card into
datasheet-shaped pin records with `prov = engineer-declared`. A card states **no limit, timing or part
fact** and is used only for an MPN the engineer answered with `standard-function`, only through that pin
map (a function or pin map is never read from netlist names, decision 2026-10-06), and never over a
datasheet: a part that gains a document stops using its card.

`net_trace` treats a card's pin like a datasheet pin: a generic feed (a FET's channel, a diode's cathode,
a gate's output) is walked and its line ends `[generic card, engineer-declared]`; a `control` pin is the
part's enable, and a net driven by a generic logic output reads `driven by <part> Y [generic card,
engineer-declared] (input A on <net>: MCU PA3 ...)`, chained up to three gates deep. An answered part is
not under "Datasheets needed".

`missing.md` ranks open questions by **walks stopped** (`nettrace.walk_stops`: one upstream walk per
non-ground rail net, each MPN counted once per walk, a documented or answered part never counted), then by
firmware visibility, and shows the count (`Stops N net_trace walks`). Answered items move to an
"Answered" section. Its summary line counts covered, proposed and missing part numbers apart. The count is a ranking aid over rail walks, not a coverage figure: a part reached only
from a signal net is not counted. Not measured on a real board in this unit (a synthetic two-board
fixture only).

### The map layout (`floorplan.py`)

`graph` computes every position the map draws; the tab adds a footprint's origin to a relative
position and nothing else. All coordinates are whole world units (pitch 10), so a child is inside
its parent exactly, with no rounding to argue about.

- **A part's extent** is its symbol with its label and the hardware net names at its pins (`place_label`),
  rounded up to a 20-unit module on each side, so a small value change rarely changes it. **Firmware text
  sizes nothing**: a pin's firmware use is drawn beside its net name as an overlay, and `map_layout.json`
  `fw_slots{<board>:<net>: width}` keeps the widest firmware text any build has given that net (it never
  shrinks), for the tab to clip to. A firmware-only commit therefore moves no footprint. A test point is a
  dot: a square of radius 5 with room for its refdes. Test points are hidden by default: the tab draws the dots and
  their refdes only while the test-points lens is on (its chip is the toggle; the lens note says so), because on a
  board where four parts in ten are test points the dots crowd every group.
- **Inside a group.** `page`: when at least 70 % of the group's parts (test points aside) have a
  pin box on one schematic page, each part goes where the page has it, scaled by one factor per
  group (the 40th percentile of the scale each part needs to clear its neighbours, kept between 1
  and 2.5). Parts are then placed largest first, each at the free spot nearest its page position,
  and empty bands wider than 14 units are closed on each axis, which keeps left-of and above-of.
  `packed`, the fallback: each anchor with its satellites in rows under it (a satellite follows
  its role's `of`, else the anchor it shares most signal nets with), the blocks shelf-packed.
  A group with more than 160 parts is packed. The not-grouped strip of a board is packed the
  same way, in sheet order.
- **Inside a feature.** Its groups and sub-features are rectangles, packed tallest first in
  shelves, shorter ones stacked in columns under the shelf height.
- **The floor.** Commons form one band; product features go in one band above it, or in two,
  above and below, split so the two areas are as equal as they can be. Commons are ordered
  centre-out by how many nets they share with the rest, and a product feature sits over the
  commons it shares most nets with. Each arrangement is tried at three widths and the one with
  the smallest area, weighted by its distance from 1.6:1, is kept. A shorter tile of a band is
  first narrowed until it is as tall as the band allows (no tile is narrower than 8 % of the floor);
  **a tile is never stretched**: it keeps the size its content gives it, tiles are top-aligned, and
  what is left of a band is floor, not tile. **The drawer** follows below: `map:unassigned` (groups
  used by no feature: no home and no serves), `map:no-home` (groups with no home that serve
  features) and one `map:not-grouped:<board>` strip per board, **re-flowed on every build** at
  the floor's width (no engineer places them, so they shrink as they empty); with no feature, at
  the width that brings the strip closest to 1.6:1, so a board with only groups is not one tall
  column. An empty strip is a chip (`chip: true`, one line, 220 by 60). `graph.json` `counts`
  `unassigned`, `no_home` and `not_grouped` and the `feature` lookup's list use the same three
  definitions (`MAP.md` too).
- **A tile with no hardware is a card** (`card: true`): a top-level feature with no group, no
  sub-feature and no peripheral block is sized for its name and one line of purpose, never a tall
  empty column; it raises gap G12 in the question round.
- **Peripheral blocks** (footprint kind `periph`, `of` the peripheral, 56 high and as wide as its own capped name at
  10 units a letter plus 24, rounded up to the grid, 120 at least) are laid with
  the groups inside the tile of the feature a peripheral is dedicated to (`chain.json`
  `peripherals[]`); a shared one sits in the tile of the feature that holds the MCU's group. The peripherals no feature
  uses (scope `none`, no warning and no decided change) are one folded block there, `map:idle` (kind `periph-fold`,
  `members[]`, named "<n> with no feature"), listed when it is selected. Blocks on an edge run by family (clocks and
  power, GPIO ports, buses, timers, analog, events, radio, security, then the rest), then by name, the folded block last. A top-level feature with no group that reaches only shared peripherals
  gets a `periph-ref` block (`ref:<feature slug>:<peripheral>`, `of` the real block), the one
  stand-in left. The Hearth floor (below) moves the shared blocks to the origin tile's edges.
- **The Hearth floor** (`hearth.py`; layout engine 3), once the story makes one feature core and an origin is known.
  **The origin ladder**: rung 1, the MCU's group is homed in a top-level feature that is not core, whose tile is the
  origin tile; rung 2, it is homed in a core feature, and an origin card (`map:origin`, kind `origin-card`) stands at the
  origin, with gap G11; rung 3, no group holds the MCU, its group has no feature, or two parts carry the MCU's part number
  and `atlas.toml` `[mcu]` names neither, and an origin card says why; rung 4, no MCU known: `map.origin` null and the
  packed floor. **The origin is the origin tile's top-left corner**, and stability is measured origin-relative
  (`map_layout.json` `rel`). **Rows**: the axis holds the west core column (one row per chain, the chain's last stage
  nearest the origin, anchored top-right; a row under half the widest row's width sits beside the short row before it,
  under the first row, when the two fit in the widest row's width, and the fresh search may widen that room to two or
  three times the widest row, kept in `map_layout.json` `west_cap`), the origin tile, the east core tiles and the transport
  tiles (anchored top-left); the north row (`interface`, `auxiliary`, bottom-aligned) sits above it, the south row
  (`platform`, `power`, `service`, `dormant`, in that fixed order) below it, then the "no tier yet" row and the drawer.
  The north, south and "no tier yet" rows are centred on the core (the west core column, the origin tile and the east
  core tiles), kept inside the axis's span when they are narrower than it. A south zone rises to the lowest bottom of
  the axis tiles above it, never above the origin tile's bottom, so it does not sit under empty floor; a growth that
  moves zones translates each zone by one vector of its own. **The fresh floor is laid to the reference
  canvas**: each tile is packed at twelve aspects (0.6 to 8), each row class (axis, north, south, no tier yet) keeps the
  packings that are narrowest for each row height, and the combination whose home rectangle gives the largest zoom on
  the 1076 by 704 px reference canvas wins (then the smaller area, then the first found). The outside source and sink
  are reserved in the home rectangle while it is scored. A kept layout is not searched again. A core tile goes west when any of
  its stages comes before the pivot on a chain, east when all come after; with no pivot it goes west. **Zones** are rounded
  up to a 100-unit module, which is their slack: a growth inside the slack moves nothing; past it, every zone outward of
  the grown one is translated by one vector and `map.moved` lists the tiles that moved. The floor is a function of the
  tiers, the stage order and the tile sizes alone, so tiering the same features in any order ends on the same bytes; a
  change of tiers or stage order (keyed on each item's first id, so a rename changes nothing) re-lays the floor as
  `refloor`, and nothing inside a tile moves. Inside a west core tile, kept children keep their distance from the tile's
  right edge (the keep logic runs mirrored), so a tile that grows grows away from the origin. **Inside a core tile** the
  groups that are chain stages run left to right in stage order, the rest below; a stage-order change re-lays only the
  core tiles it touches. **Peripheral blocks** of the origin tile sit in bands on its edges, wrapped four to a line or
  to the width (height) of the tile's groups, whichever is more: a shared block faces the zone holding most of its
  users (ties to the core), and one in use by no feature sits on the south edge. In every other tile a block packs with
  the tile's groups and faces nothing (engine 7). `map.origin.faces[]` puts a face on the origin tile for every shared block on it, ordered along each edge by where
  its users are, so no two faces cross; a block homed in another feature's tile has no face (the link between the two tiles
  says it). `map.origin.sides[]` gives, per edge with faces, the zone it faces (where most users sit, the origin's own
  feature left out), the face count and up to three names, chain stages first, for the first screen; `folded` counts the
  folded block's members. `map.home` is the whole organized floor without the drawer, widened on one side when needed
  so that its centre falls inside `map.core` (the core zone with the origin tile). `map.chains[]` draws each chain's chips
  on one line above the axis, over the tiles, groups and blocks its stages resolve to (`route` axis when the pivot is
  the MCU, above when it is not, with no chip over the origin tile); `breaks[]` are the stages with no hop. `map.panel` gives the purpose, then the signal path (kind `path`, one line per
  primary chain: its stages' short names in order, from the lanes' marks when there is a fan-in, `text` joined by arrows),
  then the tiers in the order core, transport, interface, auxiliary, power, platform, service, dormant (the core in chain
  order), the untiered tiles and the drawer. `levels[0]` `by_tier` draws a core tile's groups, blocks and ribbon at the
  first screen and only the tile for every other tier (the core's sub-feature tiles instead of its groups past 12 core
  groups), labelled with its name and its purpose sentence, which has the room its hidden groups leave. A level that
  draws `periph-block` on any plane labels it with `periph-name`, and the features plane's feature level labels a
  group with its purpose and counts (`group-purpose`, `group-roll`), as the schematic plane does. Before the first core feature, the packed floor stands and the origin is only reported; the first core lays
  the Hearth once, as a `refloor`.
- **Schema 3 from now on.** Before the Hearth runs, `graph.json` is schema 3 with `story` null,
  `map.origin` null, `map.zones` the `untiered` zone of every top-level tile and the `drawer`,
  `map.home` the top-level tiles' box, `map.core` null and `map.panel` the untiered tiles then the
  drawer. `LAYOUT_ENGINE` is 7 (2 the organizer's, 3 the reference canvas, 4 the firmware strip, 5 the strip at one row
  and block names capped, 6 each block sized by its own name, 7 blocks outside the origin pack with their tile's groups): a kept layout of an older engine is laid afresh once, and `map.moved` says `all` with the
  reason naming every change since the kept engine (`ENGINE_CHANGE`).
- **The firmware strip (engines 4 and 5).** Every feature tile, top level and sub-feature, holds one footprint of kind
  `strip` (`strip:<slug>`) directly under its head: `STRIP_ROWS` rows of half the head's height (one, the owner's
  choice), the tile's inner width, never sized by firmware content. The rows a strip shows sit in its lines side by
  side (`codeplane.slots`), so one line holds up to three names, each with its own character budget. A tile's content starts under it and its minimum height counts it, so a tile keeps the
  room for groups it had. The origin tile reserves one spare peripheral slot on every side that holds blocks
  (`ORIGIN_SPARE_BLOCKS`), so a newly used peripheral lands in a free slot instead of shifting every group (D2), and
  `map.moved.ids` lists every footprint whose place changed against the kept layout, a drawer strip below a grown tile
  included. Measured on PL-1 at the bump, fresh layouts: 6.92 M square units before the planes' data, 7.01 M with the
  stand-ins and node names, 8.43 M with three strip rows (+20 % for the strip), 7.45 M with the one row kept (+6 %).
- **The layout is kept for the current atlas only.** `graph` writes `map_layout.json` when the
  atlas it builds is the one `current.json` names (or when there is no `current.json`); building
  any other atlas reads the kept layout and leaves the file as it was.
- **Ports** sit on the group's edge: `in` and `power` left, `out` right, the rest at the bottom,
  ordered along the edge by where the net's first pin is inside the group.
- **Links** are bundled per pair of top-level features and kind. A net the firmware drives runs
  from the MCU's feature to each other feature on it; a rail runs from the feature whose group
  has it as an `out` port to each consumer, and a rail with no such port makes no link; a net on
  three or more features, or with a bus function in its firmware name, is a `bus`. A link is a
  straight segment where the two tiles face each other with nothing between, else an orthogonal
  route through the gaps between tiles (shortest path, a bend costs two gaps).
- **Stable across rebuilds.** `map_layout.json` at the atlas root keeps the last footprints,
  positions and each group's `layout` and `page`. When at least half of the current groups and
  features are in it (by id or alias), nothing that still exists moves inside its parent: a kept
  part keeps its place in its group, a kept group its place in its feature, a kept tile its
  origin on the floor. `map_layout.json` `ext` keeps each part's extent: a part whose extent changed is
  placed after every unchanged part, so **a part that grows moves itself, never its neighbours**. A new part goes to the free spot nearest its anchor, a new group to the
  first free room in its feature, a new feature to free floor. **A footprint can shrink**: a kept group or feature
  whose footprint is more than 25 % larger in area than its content is re-packed once (a group afresh, a feature at the
  width it was first laid at, kept in `map_layout.json` `caps`), and the container of a re-packed item is re-packed in
  turn; when a top-level tile is re-packed, the floor is re-arranged with every tile's inside kept. `map.moved` says
  which happened (`mode` `none`, `inside`, `floor` or `all`, the re-packed `ids`, a `reason`). A footprint whose kept
  record carries `pinned: true` (nothing writes it yet; it is reserved for a place an engineer set) is never re-packed.
  **A removed part or group leaves a tombstone** in `map_layout.json` `tombstones` (its container and place) for 5
  builds; a part that comes back into the same container in that time returns to its place. **A tile's name room is
  its own name's**: the reference canvas is the tab's map at 1920 by 1080 less its fit margins, 1076 by 704 px, and
  `upp` (units per px at the home zoom) is the larger of the home rectangle's width over 1076 and height over 704. A
  feature tile's least width holds its name over two lines (split at the word that makes the longer line shortest) at
  7.2 px a letter plus 24 px; its head holds one line of 17 px plus 12 when the laid tile is wide enough for the name on
  one line, two otherwise (220 and 34 units at least, 720 and 260 at most). The floor is laid, its home rectangle read,
  and laid again until `upp` moves by 4 % or less (three rounds at most); `map_layout.json` keeps `upp`, `heads` and
  `min_ws` so a kept layout does not shift, and `graph.json` gives every feature footprint its `head`. One
  that has to grow pushes what it now overlaps straight down, so order is kept even then.
  Below half, or with `graph --relayout`, the map is laid out afresh.
- **An emptied group** (no member left on the board) is kept with `empty: true` in `graph.json`, has no `confirm_cmd`,
  and refuses `--confirm`; `declare-group <board> <group> --drop` removes it and records its id (and aliases) in the
  file's `dropped[]`, so no rule draft takes that id again.
- **A home whose feature is gone** (`features.json` no longer holds it) is drawn in the unassigned strip, and
  `graph.json` keeps it as `home {feature, prov, basis, missing: true}`; the why rung says "its home feat:x is not in
  features.json" and `planes.feat.reason` counts such groups. A group with no home that serves features says so on its
  rung instead of "no feature has taken this group".
- **Honest when a file is absent.** No `groups.json`: every part of that board is in its
  not-grouped strip. No `features.json`: every group is in the unassigned strip. No `roles.json`:
  `role` is `null`. The map still draws, and the features plane says `not-read`.
- **Roll-ups count problems**, not parts: `roll.mis` is the number of distinct mismatches that
  mark any entity of the group or feature (its parts, and for a feature its linked modules,
  devicetree nodes and requirements).
- **A feature link whose target this atlas does not hold** (a module that is not in the build, a
  requirement no document carries) is kept with `missing: true` and is left out of `why`; one whose address can never
  resolve also carries `unresolved: true`.
- **Planes.** `feat` is `moved` when parts are not grouped, groups are unassigned or a confirmed
  group's members changed, with those ids in `moved`, and `not-read` with neither file; the other
  four are `not-tracked` until the atlas has per-plane staleness.
- **Budgets.** `level-budget` names a feature with more than 15 blocks (its groups plus its
  sub-features) or a group with more than 60 parts; the layout still draws them.

## The map contract

The formats the map is built from, fixed before the code that fills them: `schemas/roles.schema.json`,
`groups.schema.json`, `features.schema.json`, `graph.schema.json` (draft 2020-12), the invented fixture
`tests/fixtures/pl1/` (a pocket pH logger: 106 parts, 6 sheets with parts, 18 groups, 8 features) and
`tests/test_contract.py`, which validates the fixture and resolves every id it names. `graph.py` writes schema 2
("The map layout"); `tests/fixtures/pl1/graph.v2.json` is the hand-made example the contract was fixed on, and
`tests/test_floorplan.py` builds the same board through `graph` and checks the layout's properties.

### Files

| File | Owner | Holds |
|---|---|---|
| `boards/<label>/roles.json` | derived, rewritten whole | One role per small part: `{kind, of, net, text, prov, basis, cite}`. `prov` is always `deterministic`. `source` names the netlist hash and rules version it came from |
| `boards/<label>/groups.json` | engineer, beside `pin_names.json` | `{schema, board, revision, merged, groups[]}`. A group: `id`, `aliases`, `name`, `purpose`, state (below), `basis[]`, `cites[]`, `anchors[]`, `members[{ref, prov, basis, missing, role}]`, `ports[{net, dir, prov}]`, `template`, `instance`, `home {feature, prov, basis}` or `null`, `serves[]` |
| `features.json` (atlas root) | engineer | `{schema, product, features[]}`. A feature: `id`, `aliases`, `name`, `purpose`, `kind` (`product`, `commons`), `parent` (one sub-level), state, `basis[]`, `cites[]`, and links `modules[]`, `dt[]`, `requirements[]`, `externals[]`, each `{id, prov, basis, cite, missing}`; `variant` (`{text, prov, basis, confirmed}`, the engineer's word that the feature is fitted on some builds only, `declare-feature --variant TEXT --basis --date`) and `elsewhere[]` (`{target, board, commit, what, cites[] (code), prov, basis}`: another firmware target of the same repository that drives the feature when this build does not, drafted in `features ingest` with a code cite) |
| `atlases/<id>/graph.json` | derived | Schema 2: every schema-1 field, plus the map |
| `map_layout.json` (atlas root) | derived, kept | The last build's `map.footprints` and `map.pos`, and each group's `layout` and `page`. Only `graph` reads it |

- **Inside a board file, refs and nets are bare** (`R17`, `ICHG_SENSE`), as in `netlist.json`: the file's `board` qualifies
  them. Ids of groups and features, and everything in `graph.json`'s new fields, are full addresses.
- **A group's link to its features is stored once, on the group** (`home`, `serves`). `features.json` does not list
  groups; `graph.json` derives `features[].groups` and `served_by`. A group has at most one home; `home: null` is
  `unassigned`, and nothing fills it by guessing.
- **A member is a whole component.** A multi-unit part sits in one group. A part is in at most one group; a part in none
  is "not grouped".
- **A role the rules got wrong is corrected on the member** (`members[].role`, `prov` `llm-unverified` or an engineer
  class). It wins over `roles.json`, which stays purely derived.
- `revision` is `null` until the hardware plane carries board revisions; a revision is then a second file, not a field
  inside this one.

### Addresses

One id per entity: a kind prefix, then the key the atlas already uses. `#atlas?focus=<id>` takes any of them.

| Kind | Address | Resolves in `graph.json` to |
|---|---|---|
| Part | `hw:<board>:<refdes>` | `nodes[]` by `id` |
| Net | `net:<board>:<net>` | `nets["<board>:<net>"]` |
| Part pin | `pad:<board>:<refdes>-<pin>` | the part node's `sym.pins[]` whose `n` lists the pin |
| MCU pin | `pin:<port>` | `nodes[]` |
| Peripheral | `periph:<name>` | `nodes[]` |
| Module | `code:<root>:<path>` | `nodes[]` |
| External system | `ext:<key>` | `nodes[]` |
| Circuit group | `grp:<board>:<slug>` | `groups[]` by `id`, else by `aliases` |
| Feature | `feat:<slug>` | `features[]` by `id`, else by `aliases` |
| Devicetree node | `dt:<label>` (no label: `dt:<node path>`) | `entities[]` |
| Requirement | `req:<rid>` | `entities[]` |
| Problem | `prob:<M or U><n>` | `problems[]` whose `id` is the part after `prob:` |
| Trail | `trail:<slug>` | `trails[]` |

Schema-1 fields keep their schema-1 keys (`sym.pins[].net` is `main:ICHG_SENSE`, a problem's `id` is `M1`); every
field schema 2 adds holds addresses. A slug is `[a-z0-9][a-z0-9-]*`. A rule draft's slug is its first anchor's refdes in
lower case (`grp:main:u4`), or its lowest member's when it has no anchor. Confirming may give the item a named slug
(`grp:main:charge-sense`); the old id moves to `aliases` and resolves for good, so no link breaks. `map:unassigned` and
`map:not-grouped:<board>` name the two strips; they are footprints, not entities. Problem numbers are per atlas, so a
`prob:` link is good for the atlas it names only.

### Provenance and status

Provenance is the atlas's own vocabulary, with no new class: `deterministic` (a rule), `llm-unverified` (a draft),
`engineer-confirmed` (a draft an engineer confirmed), `engineer-declared` (written by an engineer with no draft). It sits
on every item **and** on every membership and link: a member, a port, `home`, each `serves`, each feature link, a role.
`origin` keeps who first drafted an item (`drafted`, `confirmed` are dates), so "drafted by LLM, confirmed" survives
confirmation.

| `status` | Allowed `prov` | Drawn |
|---|---|---|
| `proposed` | `deterministic` | dotted |
| `proposed` | `llm-unverified` | dashed, tagged "proposed" |
| `confirmed` | `engineer-confirmed`, `engineer-declared` | solid |
| `confirmed-members-changed` | the same two | solid; its changed members carry their own `prov` or `missing` |

The schemas enforce the pairing. A membership or link has no `status`: it is proposed exactly when its `prov` is one of
the first two. `vocab.prov` serves the outline, the tag and that flag, so the tab restates none of it.

### Merge on rebuild

The rule pass owns what is `deterministic` and nothing else.

1. An item is **held** when its `prov` is not `deterministic`, when it carries `fields` (below), or when one of its members
   is not `deterministic`. A part that is a member of a held item is held too. The rules never move it.
2. Every other group is dropped and rewritten from the new candidates, minus held parts. One whose id survives keeps its
   `home`, `serves` and `aliases`. One whose id does not survive (its first anchor was renumbered, or a rule change picked
   another anchor) but that carried an engineer or LLM `home` or `serves`, or aliases, hands them to the new candidate
   holding at least half of its members, and its id becomes an alias of that candidate; with no such candidate the drop
   is reported by name. Engineer-owned links are never lost silently.
3. A candidate part that is not held and belongs with a held anchor is appended to that anchor's item as a
   `deterministic` member. A removed part stays in its item with `missing: true`. Neither touches its name, purpose,
   cites, `prov` or other members.
4. On an item it does not own, the pass recomputes only the `deterministic` ports and, in `features.json`, the
   `deterministic` links; a link whose target is gone gets `missing: true`. An engineer port on an auto-named net that a
   rework renamed follows the net's alias (below).
5. **`--confirm`** on a group makes it, its proposed members and ports, its `home` and its `serves` `engineer-confirmed`,
   drops its `missing` members, and returns the status to `confirmed`. It also **holds what it confirmed**: each member
   gets a fingerprint `fp {mpn, value, dni, pins}` (`pins` is a hash of its pin-to-net map), and a member with no role of
   its own gets the rule's role copied in (`from_rules: true`, `engineer-confirmed`), so a later rule change cannot change
   it silently. A group with no member left on the board is refused (`--drop` is the verb). Confirming a feature also
   confirms the links that name it at that moment, a group's `home` and `serves` included; a link drafted later is
   proposed again.
6. **The status of a confirmed group is recomputed on every pass** from what it confirmed: `confirmed-members-changed`
   when a member is `missing`, a member was appended by the rules since, or a member differs from its fingerprint or its
   held role, and `confirmed` again when none of that holds (a part that leaves and comes back leaves the group
   confirmed). A differing member carries `changed[{field, was, now}]`, `field` one of `mpn`, `value`, `dni`, `pins`,
   `role`, and the group's `confirm_cmd` is printed until the engineer confirms what changed.
7. **An edit holds the field it edits, never the item.** `--name`, `--purpose`, `--cite` and `--rename` on a draft write
   the field and record `fields{<field>: engineer-declared}` on the item; the item keeps its `prov` and `proposed`
   status, so the drafted text beside the edited field stays tagged. `--home`, `--serves`, `--move`, `--split`, `--merge`,
   `--link` and `--unlink` write a link or a membership with its own `engineer-declared` provenance and leave the item
   alone. Only `--confirm` confirms an item; it clears `fields`. `--new` on an existing feature is refused.
8. **Auto-named nets** (`NetR12_2`, `Net-(R3-Pad1)`, `N$7`) are not stable: a rework renames them. The rule pass keeps
   `boards/<label>/net_aliases.json` (derived, kept): the pins of every auto-named net it saw, and, when one disappears
   and a net of this build holds more than half of its pins, the old name as an alias of the new one. `graph.json`
   `nets[].aliases` lists them, and the lookups resolve an old `net:` address through them.
9. `merged` records the netlist hash and rules version of the last pass. A group left with no present member is
   reported, never deleted.

### `graph.json` schema 2

Everything schema 1 holds stays where it is, and part nodes keep `x`, `y`, `cluster` and `sym`, so a schema-1 tab still
draws the file. `clusters` stays and `clusters_use: "draft-hint"` says what it now is: an input to the feature draft,
no longer a thing to draw.

| Field | Holds |
|---|---|
| `product`, `boards[]` | The root crumb's name; per board its `revision`, the content keys of its groups and roles files, `not_grouped[]` |
| part nodes | `role` (the member override, else `roles.json`, else `null`), `group`, `member_prov` |
| module nodes | `features[{id, prov}]` |
| `nets{}` | `groups[]` touching the net; `group` when it is internal to one |
| `problems[]` | `marks[]` (addresses, devicetree nodes included) and `planes` (the source-plane pair) |
| `groups[]` | The file's group with addresses, plus `board`, `internal_nets[]`, `ports[].to[]` (far groups and MCU pins), port `x`, `y`, `side`, `layout`, `page`, `roll`, `worst`, `confirm_cmd` |
| `features[]` | The file's feature, plus `children[]`, `groups[]`, `served_by[]`, `roll`, `worst`, `confirm_cmd` |
| `entities[]` | Devicetree nodes and requirements, each with its `features[]` |
| `planes[]` | The five map planes in stack order: `source` (the source plane), `stage`, `drawn`, `key`, `state` (`fresh`, `moved`, `not-read`, or `not-tracked` where no per-plane staleness exists yet), `moved[]`, `reason` |
| `map` | `w`, `h`, `footprints[]`, `pos{}`, `levels[]`, `lenses[]`, `links[]`, `warnings[]` |
| `why{}` | Per part, group and feature: the ladder, top rung first |
| `trails[]` | `{id, title, hops[{entity, caption, cite}], prov, created}`; may be empty |

- **Footprints.** One rectangle per feature and per group, `{id, kind, parent, board, x, y, w, h}`, top-left origin, in the
  world units of `layout` (`pitch` 10), **absolute, and the same on every plane**. A group's parent is its home feature, or
  `map:unassigned`; a sub-feature's is its parent. A child lies inside its parent and siblings do not overlap. A feature
  that spans two boards holds groups of both; each group footprint names its `board`. There are no board bands on the map.
- **Positions.** `map.pos.<plane>.<address>` is `{in, x, y}`: the entity's centre, **relative to the top-left of the
  footprint `in` names**. `sch` places every part in its group, or in `map:not-grouped:<board>`. `feat` is empty: a tile is
  its footprint. `bind`, `code` and `prod` are optional until those planes are drawn, and take the same shape.
  A part node's `x`, `y` are the same place, absolute.
- **Stable.** Positions are keyed by id; `graph` reads `map_layout.json` so an id that still exists keeps its footprint
  origin and its place inside it. One case starts over by itself: the kept layout holds no feature and this build has
  features (the first cut), since every group then changes parent.
- **Group inner layout.** `layout: "page"` means member positions are the schematic page's, `page.box` (PDF points) scaled
  by `page.scale`; `packed` means no page geometry and today's shelf packing. `page` is `null` exactly when packed.
- **Levels.** `map.levels` is Z0 to Z3, each `{container, fill, budget, planes{<plane>: {draw[], label[]}}}`. The level in
  force is the deepest whose `container` (floor, feature, group, part) fills at least `fill` of the viewport along its
  larger ratio. `draw` and `label` are closed lists of tokens (`feature-tile`, `group-block`, `part-symbol`,
  `test-point-dot`; `group-name`, `role`, `pin-fw`): the tab draws and labels those and nothing else. A test point is a dot
  inside its net's group at every level, and is labelled only under its lens.
- **Roll-ups.** `roll {mis, unv, info, proposed, not_grouped, parts, groups, test_points}` and `worst` on every group and
  feature; a feature counts its sub-features.
- **Links.** `map.links[]`: one per feature pair and kind (`rail`, `bus`, `signal`), with its `nets[]`, `n`, and `pts`
  (absolute). Features are taken at the top level; a rail runs from the feature of its source group to each consumer;
  grounds are never links.
- **Lenses.** `proposed`, `not-grouped`, `test-points`: each `{on, marks[], count}`. `on` is the default; the backend
  computes the set.
- **Why.** Rungs `role`, `group`, `feature`, `serves`, `needed-by`, `read-by`, `implemented-by`, `problem`, each
  `{text, detail, prov, basis, cite, target, empty}`. An unfilled rung is present with `empty: true` and a sentence that
  says so. A group's `feature` rung carries the weaker of its home link's `prov` and the feature's own (`prov.py`: an LLM
  draft is weaker than a rule, a rule weaker than an engineer), and the home link's `basis`: an LLM-drafted home into a
  confirmed feature reads as a draft.
- **Warnings.** `feature-count` when the top-level features, commons included, number fewer than 5 or more than 12;
  `level-budget` when a level's container holds more than its `budget`; `sub-feature-depth`.

### The organizer's contract: `graph.json` schema 3 and four new files

Fixed before the code that fills them (`schemas/story.schema.json`, `organize.schema.json`, `near.schema.json`,
`changes.schema.json`; `graph.schema.json` accepts schema 2 and 3 and requires the fields below when `schema` is 3).
The invented fixture is `tests/fixtures/pl1/story.json` (the product story) and `graph.v3.json` (a hand-made schema-3
graph), with requirement, conflict and quirk records under `tests/fixtures/pl1/docs/`, and the variants the origin
ladder needs in `tests/pl1_variants.py` (no groups file, no features file, the MCU's group homed in a core feature, a
second MCU-like part). `tests/test_contract_v3.py` validates them and resolves every id they name.

**Which file holds what.** A product claim and a build fact never share a file.

| File | Scope | Holds | Written by |
|---|---|---|---|
| `story.json` (atlas root) | product, engineer-owned | `purpose`, `inputs[]`, `outputs[]`, `chains[]` (stages, `pivot`, `made_at`; no hops), `tiers{}`, `answers{}`, `history[]`, `source` | `story ingest`, `story answer`, `story confirm`, `declare-story` only; a `join` never opens it for writing |
| `atlases/<id>/chain.json` | one build | the chain links (the flow's `api`, `entry`, `msg` and `callback` among them), and the rule-derived (`deterministic`) homes, serves and feature links, the supply edges and the peripheral memberships | `join` |
| `atlases/<id>/flow.json` | one build | what the firmware image holds: entry points, API calls, kernel objects, reach, activities, who touches each register block, `absent_claims` ("The flow file") | `join` |
| `atlases/<id>/organize.json` | one build | each stage's `hop`, each tier hint, what this build leaves `unused[]`, the checks and the questions with their keys | `join`, the story verbs |
| `atlases/<id>/near.json` | one build | the neighbour table | `graph`, after the layout |
| `atlases/<id>/changes.json` | one build | what changed since a base atlas, by address | `join` |
| `map_layout.json` | product | the kept layout | `graph`, for the atlas `current.json` names only |

**`story.json`.** Every claim (`purpose`, a chain, a tier, an input or output) has `prov` and `status` paired as for groups
(`proposed` with `deterministic` or `llm-unverified`; `confirmed` or `confirmed-source-changed` with an engineer class)
and `cites[]`; **every cite carries `key`, the cited document's content key when the cite was written** (`story.doc_key`:
the netlist's source hash for `sch:<board>`, else `doc.json` `sha256`, else a hash of `doc.json`). A chain stage is
`{at, label}`, `at` a feature, a group with a named slug, a peripheral, a devicetree label or an external; a group named
after a designator (`grp:main:u5`) or a module path is refused by `story.stage_problem`. `made_at` is the label of the
stage after which the result only travels; `pivot` the `at` of the stage where the chain crosses the MCU (null: the
stage that is a peripheral, the MCU's group or its feature). `tiers{}` keys are top-level features only; an entry is
`{tier, decided_by (the test number, 1 to 8), also[], rejects[{tier, cite}], status, prov, cites, basis}`. `answers{}` is
keyed by the question's answer key.

**Tiers**, asked in this order, the first yes being the tier: `dormant` (1), `service` (2), `core` (3, a stage of a primary
chain at or before `made_at`), `transport` (4), `interface` (5), `auxiliary` (6), `power` (7), `platform` (8). `vocab.tiers[]`
serves each one's `name`, `order`, `test`, `row` (`north`, `axis`, `south`), `slot`, `zone` and `emph`; the tab reads it and
never a tier's name.

**`graph.json` schema 3** adds, beside every schema-2 field:

| Field | Holds |
|---|---|
| `story` | `status` (`none`, `proposed`, `confirmed`, `confirmed-source-changed`), `prov`, `key`, `purpose`, `inputs[]`, `outputs[]`, `chains[]` with each stage's `resolved`, `missing` and `hop` from `organize.json`, `questions {open, cmd}`, `organized` (false with `reason` before the first `core`), `confirm_cmd`; or null |
| `features[].tier` | `{id, prov, status, decided_by, also[], basis, cite, drafted}` or null; a sub-feature carries its parent's |
| `features[].stage`, `groups[].stage` | `[{chain, index, label}]` where the item is a chain stage |
| `features[].peripherals[]` | `{id, scope (dedicated, shared), prov, via}` |
| `features[].unused`, `groups[].unused` | this build's tag: no devicetree use reaches it |
| `groups[].enables[]` | `{to (a feature, or null when shared), net, scope (dedicated, shared, unknown), prov (the weakest input's), basis}` |
| `problems[].tier`, `problems[].key` | the highest tier among the entities it marks; a stable key from the check's class and the addresses it marks |
| `map.origin` | `{x, y (the origin tile's top-left, absolute), entity, tile, rung (1 to 3), reason, faces[{periph, side, x, y, to, block, order}], unused}`, or null (rung 4: no MCU known) |
| `map.zones[]` | `{id, tier, row, x, y, w, h, anchor (tl, tr, bl, br: the corner nearest the origin), tiles[], drafted, name}` (the origin zone is named "Platform · origin", the word the panel uses with the place it holds) for `interface`, `auxiliary`, `west-core`, `origin`, `east-core`, `transport`, `platform`, `power`, `service`, `dormant`, `untiered`, `drawer`; an empty zone has `w` and `h` 0 |
| `map.home`, `map.core`, `map.drawer` | rectangles: the whole organized floor without the drawer (the first view), the core zone with the origin tile (the second stop of `f`), the drawer row |
| `map.chains[]` | `{id, name, primacy, status, prov, route (axis, above), breaks[] (stage indexes with no hop), chips[{stage, at, label, x, y, w, h, in, hop}], pts}`; each chain routed above the core takes a row of its own, stacked upward, so several primary chains through the same tiles do not draw over each other |
| `map.panel[]` | ordered sections `{kind (purpose, tier, untiered, drawer), tier, title, text, prov, ids[]}`, the purpose first |
| `map.moved` | `{mode (none, inside, floor, refloor, all), ids[], reason}` |
| `map.levels[].planes.<plane>.by_tier` | `{<tier>: {draw[], label[]}}`, overriding the plane's lists for tiles of that tier |
| `map.footprints[]` | new kinds `periph` (a peripheral block, `of` its address), `periph-ref` (id `ref:<feature slug>:<peripheral>`, a stand-in that selects the real block), `origin-card` (id `map:origin`), `no-home` (id `map:no-home`, the strip of groups with no home that serve features); flags `card` (a tile with no group), `chip` (an empty strip drawn as one line), `ghost` (a removed item at its tombstone), `tier` on top-level tiles. Every coordinate is non-negative |
| `near` | the rows of `near.json`, copied whole |
| `changes` | `{base, warnings[], entities{<address>: {kind, was, now, why}}}`, or null |

`organize.json`, `near.json` and `changes.json` are described in their schemas; their builders are in the sections that
follow ("The product story", "The neighbour table", "Changed since").

### The firmware planes' contract: `graph.json` schema 4 additions

The binding, code and product planes join the rule check's schema 4 additively: every field below is optional, so a
schema-3 reader and a schema-3 file stand, and each new top-level list has its own `graphpatch.SECTION_KIND` entry, so a
configuration's per-section patch carries it. The hand-made fixture is `tests/fixtures/pl1/graph.v4.json` (the
schema-3 fixture plus the planes; `pl1_hardware.graph_v4()` adds the rule check's sections on top of it).

**One address pattern.** `$defs/address` is defined once and every address field refers to it. It adds nine kinds:

| Kind | Address | Home plane |
|---|---|---|
| Activity | `act:<slug>` | code |
| Thread | `thr:<name>` | code |
| State machine, state | `sm:<name>`, `st:<machine>:<state>` | code |
| Kernel object | `obj:<kind>:<symbol>` (`msgq`, `sem`, `queue`, `fifo`, `lifo`, `event`, `pipe`, `mutex`, `work`, `timer`, `chan`, `mbox`, `condvar`) | code |
| API | `api:<structure type>` | code |
| Kconfig symbol | `cfg:<SYMBOL>`, in capitals | binding |
| Interface item | `ifc:<kind>:<name>` | product |
| Mode | `mode:<slug>` | product |

A lower-case `cfg:<slug>` is a named hardware configuration (above, "Hardware configurations"): it is well formed and
has no plane. `addresses.FORMS` holds each kind's form and `addresses.plane_of` its home plane.

**A driver card is a device.** On the code plane a driver's card is keyed by its device's `dt:` address, never by its
module, so two devices of one driver are two cards, each in the member footprint (group or peripheral block) its node
binds: `map.pos.code[dt:<node>]` is the card and `map.pos.bind[dt:<node>]` the node chip, in the same footprint. A stack
with no device (a protocol stack on the radio block) is one card keyed by its `code:` address. `cards[]` names each
card's `module`, `api`, reach class and holder `in`.

| Field | Holds |
|---|---|
| `activities[]` | `{id, name (at most 24 characters), feature, prov, status, aliases[], kind, mark, trigger, sentence, module, thread, reach, gated, rate, reaches[] (a set, ordered by layer), sinks[], states[], bounded[{api, n, candidates[]}], calls_out, bench}` |
| `threads[]`, `machines[]`, `objects[]`, `apis[]` | the runtime entities; `feature` null means the origin. A machine says `own` (in the firmware's own tree) and `transitions_read`, and each state `starts[]` and `starts_nothing` |
| `cards[]` | above |
| `settings[]`, `ifc[]`, `modes[]` | the binding plane's settings and the product plane's interface items and modes |
| `features[].flow_cover` | `{entries, unresolved_indirect, bounded}`: what the image lets the code plane follow in the feature's modules |
| `map.footprints[]` | kind `strip` (id `strip:<feature slug>`, parent the feature): the fixed firmware strip under a feature tile's head. No `loft`, no `margin`, no `map.need`, no `map.proxies` |
| `map.rows.<plane>[feature]` | `{strip, ids[] (in the backend's fixed order), folded{row: [ids]}, shown, more, count, notice, chars{Z0, Z1, Z2}}`: the tab computes no order, count or character budget |
| `map.blocks.<plane>[footprint]` | `{mark, count, items[]}`: what a member footprint draws on that plane, one mark and one count, never a size |
| `map.routes.<plane>[]` | `{of, hops[{from, to, via}], pts}`, exact links only: a bounded call is never a route |
| `map.plane_links.<plane>[]` | `{a, b, kind (msg, call, event, bus), items[], n, pts, through_origin}`, links between top-level tiles that are on no chain |
| `map.lanes[].hops[]` | `{i, code (closed, break, not-traced), via, basis}`: whether a strict flow link closes the hop leaving mark `i` |
| `map.levels[].planes.<plane>` | the new draw tokens (`fw-strip`, `strip-mark`, `activity-row`, `driver-card`, `state-strip`, `route`, `plane-link`, `api-chip`, `lane-hop`, `flow-cover`, `block-mark`, `pin-chip`, `node-chip`, `setting-chip`, `pinout`, `req-card`, `coverage-bar`, `ifc-item`, `mode-chip`, `outside-tile`) and label tokens (`activity-name`, `trigger`, `thread-tag`, `state-tag`, `reach`, `rate`, `count`, `prop-value`, `req-text`) |
| `vocab.reach`, `.via`, `.trigger`, `.break`, `.hop` | `{name, short, mark, line, tone}` per class, from `planes.vocab()`: `product` is "reached from a product entry", never "runs" or "used" |
| `vocab.disclaimer` | the line every code-plane panel ends with: what the image holds, never a claim about run time |

Every join writes the `vocab` words; the entity lists, rows, blocks, routes and links are written by the planes'
builder.

### The platform in `graph.json` (schema 4, optional)

Two sections, from the stamp's `platform` object, patched by kind (`graphpatch.SECTION_KIND`: `platform` a dict, `sw`
a list by id). `platform`: `key`, `lock_key`, `build`, `image`, `basis{kind, firmness, manifest_commit}`, `zephyr{version,
describe, fork, distribution}`, `since`, `counts{projects, used, patches, local, backports}`, `headline` (MAP.md's
`Platform:` line), `warning` (MAP.md's second line when the build is not exact, else null) and `row`, the MCU tile
panel's row `{kind: "platform", text, tone, target: "sw:zephyr"}`, so the tab computes no text. `sw[]`: one entity per
west project, `sw:<project name>` (address kind `sw`, home plane `bind`), with `name`, `root`, `version`, `sha`,
`revision`, `patches[]{path, class, state, reason, drop_when}`, `status`, `used`, `counts`, `role` (kernel, hal, lib,
bootloader, distribution, product) and `code_root`, the root of its `code:` addresses. A module node of the code layer
gains `sw`, its project. Nothing from the stamp's `run` reaches the graph. The existing top-level `zephyr` (the Zephyr
base path the build used) is kept for old readers. `platform.timeline` lists up to twelve runs of firmware commits
on one platform, newest first, the atlas's own `current` (empty where the timeline is not firm). `changes.json` gains
`platform{moved, from, to, projects[{name, from, to}], bindings}` against the base atlas, the tab's platform-moved
banner. The diff's leading platform block has its own shape, `platform.schema.json` `$defs/diff`.

### The code plane's map (`codeplane.py`, `Plan.code_plane`)

From `flow.json` and the laid-out footprints, at every `graph`: the entity lists of the contract above; `map.rows.code`
for every feature tile in one fixed order (product threads, interrupts, timers and work with a sink; callbacks; the
state machine as one row with its state activities `folded`; the rest; init; a machine of the SDK, on the tile of the
feature linking its subsystem, as one count and never a warning; the bench rows as one folded row, last; ties by id), at most three shown, the count with its `!` marks and the "≈ n calls not followed" notice from
`flow_cover`, and the character budgets (`Z0` 0, marks only; `Z1` the tile's width in pixels at the feature zoom over 7,
at most 24; `Z2` twice that). A row sits in its tile's strip; an activity with no feature sits in the origin tile's.
A driver card is a device whose node has a member footprint (P7's homes), plus one card per module tied to a peripheral
block with no device; at most two cards are placed in a footprint, and `map.blocks.code` gives each one mark and one
count. `map.routes.code` follows the exact API steps of an activity from its row to the cards; a bounded call is a chip
on the row (`bounded[]`), never a route. `map.plane_links.code` bundles the kernel objects one tile's activity writes and
another's reads, for tiles no chain joins. Each lane hop is `closed` when the organizer closed it by a strict flow link,
`break` when nothing closes it, `not-traced` otherwise. A tile's `flow_cover` is `flow.json`'s `cover`.

The code plane's `map.levels` tokens copy the built `by_tier` (at Z0 a core tile adds its group and peripheral blocks, the
block marks and the lanes, every other tile draws its strip marks and counts; activity rows, cards and the lanes with
their hop marks from Z1; routes from Z2).
`planes[code]` is drawn when `flow.json` exists, else `not-read` with the reason. `map.roster` is the origin's panel: the
threads whose priority the image states, sorted, each with its basis; the threads it does not state; the kernel objects
no one feature owns; the init activities; and the coverage line ("6 of 16 rows have a thread"). The roster lists only the objects
defined in the firmware's own tree; the SDK's are one count (`sdk_objects`, "+ n in the SDK"). A driver card starts
under its group's name row (`GROUP_HEAD` plus a gap), and on a peripheral block in its lower half, under the block's
name. The lenses are
`bench-only` and `unreached` only, each marking the activities, the cards and the cards' footprints.
`changes.json` gains `activities {added, removed, aliases, reach_changed, reaches_changed}` and
`threads {added, removed, aliases}`: an activity or a thread whose id changed while its entry functions (a thread's entry
and creator) did not is an alias, never an add and a remove, and an activity claim in `features.json` is found by its id
or any of its `aliases`. Each is also an `entities` row, so the "Changed since" lens marks it.

### The binding and product planes' data (`planedata.py`, `Plan.firmware_planes`)

Computed at every `graph` from the files the join already reads (`flow.json`, `kconfig.json`, `dt.json`, the features
and the story) and written only to `graph.json`:

- **A shared peripheral's stand-ins.** A peripheral two top-level features use sits on the origin tile, and every
  feature that uses it holds a stand-in (`periph-ref`), whether or not it has groups of its own; a GPIO port whose pins
  several features claim is shared the same way. Blocks under one parent take one width, set before the layout, so a
  kept layout and a fresh one draw them alike.
- **A block's name is its devicetree node's.** A peripheral block with a node shows the node's first label and the
  node name's class (`i2c21 · I2C`), capped at 24 characters like an activity's short name: past 24 the class is
  dropped, and a label past 24 is cut with an ellipsis. `full` keeps the whole name for the panel and the tooltip,
  `vendor` the vendor file's name for lookups, and `periph:<name>` does not change. Each block takes its own name's
  width (engine 6): a column of blocks is as wide as its widest block, and a row of blocks advances by each block's
  width, so one long name no longer widens every block under its parent. Outside the origin tile a block packs with its
  tile's groups (engine 7): it used to sit in a band of its own along the side facing the origin, a band as wide as
  the tile for one to three blocks, which on the small local atlas was a sixth of the tiles' area. Only the origin
  tile keeps its blocks in side bands, since its faces and lanes land on them; elsewhere a block no longer faces the
  origin.
- **Pins and nodes by member footprint.** A pin's home is the peripheral block its pinctrl function names, else its
  GPIO port's block (`supply.periph_of_pin`); a node's is the block whose node it is, else a group whose chain binds it
  or reaches it (a `bind` link before a `dt` link, a group homed in a feature that links the node first, and among
  those the group on the net of the pin the node claims), else the block of its nearest ancestor node. A device that
  carries a driver card but no entity yet becomes a `dt` entity, so every card resolves. `map.blocks.bind[footprint]` lists them with one mark and one count
  ("4 pins · 1 node"); `map.pos.bind` places at most two node chips per footprint.
- **Settings (`settings[]`).** Only a symbol a fragment assigns, or one the firmware's own tree defines with a value.
  Rule 1: it is defined under the directory of a module one feature links; rule 2: its `depends on` names a symbol rule 1
  placed. A symbol two features claim sits at the origin (`feature: null`); the rest are only counted
  (`counts.settings_unowned`).
- **Requirement coverage (`entities[].covered`).** `circuit` when the feature (or a sub-feature) homes a group. `code`:
  `traced` for an engineer-confirmed activity claim naming the requirement whose activity is reached from a product entry
  and calls out; `no-code` when the feature has no module of its own (shared and origin modules do not count), when its
  claimed activities, or all its activities, are bench-only, unreached or call nothing; `linked` otherwise. `drafted`
  while a link or claim is a draft. A handler that calls nothing never makes a requirement traced.
- **Outside tiles for a feature's externals.** An `ext:` a feature links, which the story names as no input or output,
  is an `outside` footprint of role `external` on its feature's zone face (`ZONE_FACE`; south when the zone has none),
  stacked along that face; the story's own inputs and outputs stay the fan-in's source and sink.
- **Interface items (`ifc[]`)** from the firmware's tables: one whose table or a handler is in the firmware's own tree,
  or the only one of its feature; the rest are counted (`counts.ifc_counted`).
- **Modes (`modes[]`)** are product claims in `story.json` `modes[]`, drafted from requirements; the link to a state is
  optional and a missing one is never asked.
- **What the two planes draw (`map.rows.bind`, `map.rows.prod`, `Plan.bind_and_product`).** Each feature tile's strip
  gets a row in the code plane's shape (`ids` in the backend's order, `shown`, `more`, `count`, `chars`; at most three
  shown, side by side in the strip's one line, placed by `codeplane.strip_positions`). On the binding plane a tile's row
  lists its settings and counts the pins, nodes and settings of its member footprints, sub-features' included, with
  `mis[]` and "n ✗" first for the mismatches whose marks touch them. The origin's row is **the pinout**: every pin a
  peripheral block holds, grouped by block (`groups[]`, natural order), as stand-ins in the origin's strip that fly to
  the block; `tint` gives each pin the index in `tints` of the top-level feature whose circuit its net reaches, and as
  many as fit at the feature zoom (40 px a chip) are shown; a setting needs 100 px, a requirement 110, a mode 70, and the count keeps up to 130 px (at most 35 % of the strip) at its right. A node chip sits under its group's name row, and on a
  peripheral block in its lower half, the same place as the device's driver card on the code plane. At Z2,
  `map.blocks.bind[footprint].rows` lists the mismatches touching the footprint with both sides (`sides[{src, says}]`)
  and a row per pin (net, pin, function, the `label.property` uses that claim it; for a group, the pins on the nets
  that reach it), and `at` is the box below its chips they fill, absent when there is no room. On the product plane a
  tile's row lists the requirement cards homed there (a requirement's home is its first feature with a strip; the
  origin lists the modes first) and its `bar` counts the tile's requirements, its sub-features' included, by
  `vocab.cover` class: the count reads "0 of 2 traced", and only `traced` fills the bar; `drafted` is set while any
  link behind it is a draft. Outside tiles are footprints valid on every plane, so no plane draws its own copy.
  `map.levels` gets `bind` and `prod` tokens (`planedata.levels`, at Z0 the core tiles add their blocks), and
  `planes[bind]` is drawn when the devicetree was read, `planes[prod]` when there is a requirement record or a mode.

The tab's token guard (`embarch-ui/tests/atlas_map.rs`) knows the new tokens: on the firmware planes a token is
either drawn or one the planes registry draws.

### What the tab may assume

- Every address in the file resolves by the table above, except a group member or a feature link with `missing: true`.
- Every feature and group has exactly one footprint; every part has one `sch` position, in its group's footprint or the
  not-grouped strip.
- `confirm_cmd` is `null` exactly when there is nothing to confirm; otherwise it is the command to print. For a group,
  something to confirm is a drafted item, a held field, a drafted or missing or changed member, a drafted port, home or
  serves, or `confirmed-members-changed`; for a feature, a drafted item, a held field, a drafted link, or a group whose
  home or serves names it as a draft. The lookups apply the same rule. An empty group gets none (`--drop` is its verb).
- An item may carry `fields{<field>: engineer-declared}` while it is still proposed: those fields were written by the
  engineer and are drawn without the draft tag; the rest of the item keeps it.
- It computes no position, no membership, no role sentence, no roll-up and no lens set. It adds a footprint's origin to a
  relative position, picks the level from `fill`, and draws.
- A drafted `purpose` or name is never shown without the tag `vocab.prov` gives its `prov`.

## Part roles and candidate groups: the rules (`roles.py`, `circuits.py`)

The rule pass fills `roles.json` and the `deterministic` items of `groups.json`. It reads the netlist, the BOM
(values, descriptions), `geometry.json` (part centres, for tie-breaks only), the datasheet `pin` records the join
already resolves (`flow`, `dir`, `type`) and the pin names; nothing else, and never an LLM.

**Part classes.** `graph.symbol_kind`, refined: a crystal (`Y`, `X` with a frequency or "crystal" in its text, or a
3- or 4-pin part whose description says crystal), a thermistor (`NTC`, `PTC`, `RT`, `TH`, or an `R` whose description
says NTC), an antenna (`ANT`, `AE`), an LED whose description says LED even with more than two pins (an RGB LED), a
switch. **Anchors** are ICs, connectors, transistors, crystals, thermistors, switches and antennas; every other part is
small and may get a role. An LED is an anchor only when its driver is the MCU, a hub or on another sheet: a status LED is
its own group, a charger's LED belongs to the charger.

**Power nets.** A net is a rail when an IC or transistor pin on it is a supply by its datasheet record (`flow` sink, or
`type` supply) or by name (`VDD`, `VCC`, `VIN`, `VBAT`, `V+`, ..., not the MCU's); else not when one of its name's tokens
is a signal word (`EN`, `SNS`, `ADC`, `PG`, `INT`, `SHDN`, ...: `5V_EN` is a signal although the join's rail pattern
matches it); else when the join calls it a rail or a token is a power word (`3V3`, `VBATT`, `SYS`, `VBUS`); else when
a pin sources it and a capacitor to ground sits on it. Grounds are the join's.

**Roles**, one per small part, `kind` from the schemas' `role_kind` (30 kinds), `text` "`<noun>` of `<anchor>` on `<net>`", `basis` the
rule in words, `cite` the schematic page (`sch:<board>`, page, sheet). In order:

| Part | Rule | Kind (noun) |
|---|---|---|
| R, < 1 Ω | both ends reach one anchor, directly or through one resistor each | `shunt` |
| R, 0 Ω or between two grounds | | `jumper` |
| R, signal to signal | an LED on either net | `current-limit` |
| | a feedback pin (`FB`, `ADJ`) on one net, with a leg to a rail or ground there | `divider` (feedback divider) |
| | two pins of one IC | `feedback` |
| | else; the anchor is the far side from the MCU, then an input pin, then IC before connector | `series` |
| R, signal to rail or ground | an LED; a feedback divider leg; an op-amp input (inverting, or to ground: `feedback`; to a reference: `pull-up`; else `series`); a thermistor on the net (`divider`); only sense pins on the net (`series`); a capacitor and a supply pin on the net (`supply-filter`); a setting pin (`ISET`, `PROG`, `ILIM`, `RT`) to ground (`setting`); a strap pin (`ADDR`, `BOOT`, `MODE`, `SEL`) not on the MCU (`strap`); under 1 kΩ (`series`); a leg to the opposite supply (`divider`); else | `pull-up`, `pull-down` |
| R, rail to rail or ground | a divider whose tap is a rail (`VREF`) | `divider` |
| C, rail to ground | the nearest anchor on the rail on its sheet (geometry), else the one supply pin there, else the one anchor there, else the one supply pin anywhere; `bulk` when that anchor sources the rail or the value is at least 4.7 µF | `decoupling`, `bulk` |
| C, signal to ground | a crystal pin (`load-cap`); a pin named `SS`, `COMP`, `REF`/`BYP`/`DEC`, `NRST`, `CT`, `FB` (`soft-start`, `compensation`, `decoupling`, `reset`, `timing`, `feedback`); a thermistor; else, with a series resistor or an anchor | `filter` |
| C, signal to signal | `BST` and `SW` of one IC (`bootstrap`); two pins of one IC (`feedback`); two anchors | `ac-coupling` |
| C, L, FB within two hops of an antenna | through capacitors and inductors on signal nets | `matching` |
| L, FB | a switch pin (`SW`, `LX`, `DCC`) or two pins of one IC with a signal net (`power-inductor`); between rails (`supply-filter`, of the connector when the input side holds no IC); signal to signal (`series`) | |
| TVS, ESD diode | of the connector on its net, else the anchor | `esd` |
| Diode | rail to rail, or a rail and a switched net with a transistor or coil (`protection`, power-path or flyback diode) | `protection` |
| LED | the driver on its net or through its resistor, the MCU last | `indicator` |
| Fuse, net tie, test point | | `protection`, `jumper`, `test-point` |
| Crystal, thermistor | an anchor that still gets a role: of the IC on its signal net | `clock`, `temperature-sense` |
| Switch | an anchor that still gets a role: the signal net it switches | `button` |

A part no rule fits has no role: **unknown stays unknown**, never filled in by guessing. `roles.json`'s `source` is the
netlist's hash and `RULES_VERSION`, bumped when a rule changes.

**Candidate groups** (`circuits.candidate_groups`), per board:

1. **Sheet first.** Anchors merge only with anchors on their own sheet; satellites join only a group on their own sheet.
2. **Hubs never merge**: the MCU, a board-to-board connector, any anchor on 30 or more signal nets.
3. **Private nets join anchors** (R3): signal nets are joined through two-pin small parts (a series resistor, an RC, a
   coupling capacitor) and across an RGB LED's pins; a cluster that touches two or three anchors, no hub, all on one
   sheet, merges them. A bus with four devices, or any net the MCU is on, joins nothing.
4. **Satellites**: a part whose role names an anchor on its sheet joins that anchor's group; else the group whose members
   share most of its signal nets, ties broken by distance on the page, unbroken ties left out; three passes, so an RC
   chain follows its resistor; else, for a part only on rails, the one group whose ICs on that rail (supply pins first)
   are all in it.
5. **Test points** (M4) join the group that holds their net: the only one, else the one that drives it (a source pin or an
   output), else the only one that is not the MCU or a hub, else the only one on the test point's sheet. A ground test
   point joins nothing.
6. **Ports**: every net a member touches that also reaches a part outside the group (test points aside) or crosses a
   connector mate; a rail is a port with `dir` `power` when an anchor of the group is on it; ground is never a port. A
   signal port's `dir` comes from the group's anchor pins on it, or one series member away: the datasheet `dir`, else the
   pin name (`OUT`, `TX`, `INT`, `SDO` out; `IN`, `RX`, `EN`, `CS`, `SCK` in; `GPIO`, `SDA`, `D+` bidir); disagreeing
   pins give `bidir`, none give `null`. Other nets are internal.
7. **Repeats** (R5) are noted, never templated: groups with the same anchor part numbers and the same member role kinds
   share `template` (`tpl:<first part number>-<hash>`) and get `instance` "1 of 2"; the basis names the others.
8. **Id** `grp:<board>:<slug of the first anchor>`, the first anchor being the IC before transistor before connector, most
   pins, lowest refdes. **Name** `<sheet> · <part number> (<refdes>)` for each anchor (three, then "+ n more").

Measured on two client atlases, read-only (numbers only; `.atlas-local` holds the detail): the small one's boards had
99 % and 100 % of parts grouped, 21 and 3 groups over 5 and 1 sheets, 3 % and 0 % of small parts with no role; the large
one's 94 % and 94 %, 16 and 44 groups over 7 and 10 sheets, 2 % and 3 % with no role. On the PL-1 fixture the rules agree
with the fixture's reference roles on 73 of 84 parts.

### Who writes the map files, and the verbs (`mapdata.py`, `groupfile.py`, `features.py`, `mapcli.py`)

**`join` runs the rule pass** after the checks and before `graph`, so `graph` reads this build's files: per board it
rewrites `roles.json` whole and merges the rule drafts into `groups.json` exactly as "Merge on rebuild" says; then it
computes the chain, recomputes the `deterministic` homes and links, and writes `atlases/<id>/chain.json`.
`groups rules` runs the same pass alone (with the current atlas when there is one, the boards alone when there is none).
`join` computes the code model once and hands it to both steps.

**The chain** (D4, deterministic). Per group, from what the join already holds: each signal port → the MCU pins its net
reaches (`Join.mcu_ports_of`: across connector mates, series R or ferrite, a grounded FET stage; only the pins with the
fewest part hops on the way, so a net already on an MCU pin takes no second pin through a pull-up or a feedback resistor
to another net) → each devicetree use of
that pin (`pins.json`: a GPIO property or a pinctrl function, keyed by the node's label) → the driver that implements the
node (the use's driver files, else the node's compatible in `dt.json`, else its parent's) → the modules that call into that
driver and the modules that take the node's device (`DEVICE_DT_GET`, from the ELF). From each node reached, the chain also climbs to the nodes that name it in a
phandle property (`dt.json` `refs`: a controller node naming its PWM, its supply regulator and its sensor), two steps at
most, and takes their drivers the same way; pinctrl, clock, interrupt-parent and GPIO references are not followed.
Two more links start at the part:
an I2C identity by address strap, and a devicetree node whose compatible matches an anchor's part number
(`join.compat_matches`). The second applies only to a part and a node that no I2C identity claims, and only when exactly one
unclaimed part on the boards matches that compatible: a board with seven monitors of one part number binds each monitor to
its own node by address, never every monitor to every node. Each link is `{from, to, kind (pin, dt, driver, caller, user, ref, bind), prov: deterministic, basis}`;
the MCU's own group has no chain. `chain.json` is per atlas (it depends on the firmware commit), holds every group's links,
the build's modules and the okay devicetree labels, and is read by the lookups, the worklists and `graph`, which adds each group's driver, device-user and caller links
to its `read-by` rungs after the ones its ports give.

**Homes from the chain.** A group whose home is empty and whose chain reaches a module or devicetree node that exactly one
feature lists (by an engineer or an LLM, never by a `deterministic` link) gets that feature as a `deterministic` home;
the other features it reaches are `deterministic` `serves`. With several and no home, all go to `serves` and the home stays
empty: an engineer or the LLM draft picks it. Deterministic homes and serves are recomputed on every pass, like the
links. A group with no home and no `serves` is **unassigned**, and nothing fills it by guessing. **Feature links from the
chain**: each feature gets, as `deterministic` `modules` and `dt` links, everything the chains of its home groups reach;
an engineer or LLM link whose module or node is not in this build gets `missing: true` (only when the build has a code
model), and a requirement link no requirement record carries gets `missing: true` too. **`missing` is refreshed before
the homes are assigned**, so the pass is idempotent: the map step run twice on the same inputs leaves `groups.json`,
`features.json` and `chain.json` byte-identical (the homes lagged one build before). A link whose address is not
well-formed (`dt:zephyr,user`, where a node with no label is `dt:/zephyr,user`) is `unresolved: true`, a state apart from
`missing`: it will not resolve in any build. `features.json` is never created by the rule pass: the first feature comes
from `declare-feature --new` or `features ingest`.

**Per-build facts stay in the atlas (RT-1).** The rule-derived homes, serves and feature links, and the `missing` flags,
are facts of one firmware build, so they are written to `atlases/<id>/chain.json` (`homes{}`, `serves{}`, `links{}`,
`missing{}`) and never to `groups.json` or `features.json`; the map step strips any `deterministic` home, serve or link and
any `missing` flag from the root files before it saves them. Every reader (`graph`, the lookups, the coverage checks, the
worklists, the confirm verbs) overlays the current atlas's `chain.json` in memory (`features.overlay`); an atlas with no
`chain.json` reads the root files as they are. So building at firmware state A, then B, then A leaves `story.json`,
`groups.json` and `features.json` byte-identical, and `--confirm` copies a rule-derived home or link from `chain.json`
into the root file as `engineer-confirmed`.

**The supply tree** (`supply.py`, per build, `chain.json` `supplies[]`). A net is a supply when a pin is proven to drive
it (a datasheet pin record with `flow` source and a supply `type`, or a pin named `OUT`, `VOUT`, `VREG` and the like on a
part that is not an amplifier, on a net whose name has no signal word; the schematic's pin name counts too, and alone when
the datasheet record calls the pin a ground on a net that is not one, a record for another package, as a real two-board
atlas showed on three regulators), when a power inductor joins it to a switch node that exactly one IC drives and that IC has
no pin on the net itself (a buck converter with no translated datasheet sources its output past its inductor; a boost's
input, which the IC also reaches through its `VIN` pin, and a buck-boost's inductor between two of its own switch nodes
prove nothing), when it is a `power` port of two or more groups and a transistor with two or more pins on it is driven by an
IC's gate-drive pin (a record whose description says gate driver, else a name such as `HIDRV`, `BATDRV`, `DR1H`) while that
IC takes no power from the net (no supply-sink record, no input name; a charger's `VSYS` is a sense pin): a charger's
output-side FET and its battery FET make the system rail, while a converter's input FET, whose IC has `VIN` there, does
not; when `boards/system.json` `power_feeds` names it, when exactly one group that holds a
connector has a `power` port on it, one of its connectors is on the net (directly, past a two-pin series part, or past a
transistor of three pins or fewer) and some part takes power from it (a supply-sink pin record, else a pin named `VIN`,
`VDD`, `VCC` and the like): the connector brings it onto the board (a USB socket's VBUS, a battery connector behind its
protection; two such groups prove nothing, and a reference only an analog pin reads is not a supply), or when it is a `power` port of two or more groups and its name has no
signal word; with no proven driver it is listed with `source: null`. When pins of two or more groups drive it (a bus that
each port or link drives in turn) it is listed with `source: null` and `drivers[]`, unless `power_feeds` names one. A
bidirectional switch's power pin (`flow` bidir) is not a source of its bus by itself: it drives the bus only when the
switch's far side (its other bidirectional pins) sits on a net this board feeds (a source pin, a power inductor, a diode
feed, or a `power_feeds` entry that is not `bus` or `off-board`). A switch whose far side leaves the board (a contact to
the next module) is a pass-through (`pass_through[]`): it can carry what a neighbour puts on the bus, and nothing this board
makes. A bus that only pass-through switches and sinks touch has **no on-board source** (`onboard: false`; the basis says
so, and G6 asks "no on-board source. Is that intended?", whose "intended" answer writes a `power_feeds` entry from
`off-board`, `off_board` in the record, never asked again); a real design gap reads as one instead of a choice between
drivers. `one_way[]` names the drivers whose pins there are one-way outputs. In a power chain a pass-through switch still
carries energy from its far side onto the bus, so the supply hop counts it with the drivers. A net with no source, driver, feed or inlet is then
traced through parts with no datasheet (`fed_from[]`, each `{net, through, kind}`, deterministic): a two-pin diode whose
cathode (a pin named K or cathode, else pin 1, the schematic convention the drawing already uses) is on it, from the
net on its anode (`diode`, an OR-ing or power-path diode); a transistor with two or more pins on it and two or more on one
other power net that has a feed of its own (`switch`, a pass FET); else a resistor of 1 kOhm or more from a fed rail with
a resistor to ground on the net (`divider`, with `to_ground` and `ratio`): a sense of that rail, not a supply of its own.
A traced net is never asked in G6. An
entry with no source also carries `candidates[]`: the drivers, else up to three groups with a part pin on its nets, those
whose pin there is named as an input last, so the G6 question can offer them. A `power_feeds` entry whose `from` is a group
makes that group the source of a net no pin proves; on a net a pin proves, the rule's source stands and the basis says
whether the declared feed agrees ("power_feeds declares the same" or "declares X instead"), so an engineer's statement
checks the rule instead of hiding it. From the source net the walk crosses mated connector pins of declared interfaces and two-pin series
parts (inductors, ferrites, resistors up to 100 Ω, so an RC filter on a reference is followed; `net_trace` stops at 1 Ω)
into nets with no driver of their own; a part that is not fitted stops it and makes the scope `unknown`. Every group with a
pin on those nets, other than the source's group, a crossed series part or a mated connector pin, is a consumer. An
entry is `{net, nets[], source (group or null), source_pin, consumers[], scope, to, prov, basis}`: `scope` is `shared`
when the consumers' homes span two or more top-level features, else `unknown` when a consumer part is in no group, a
consumer group has no feature or the walk met a part not fitted, else `dedicated` (`to` the feature); `prov` is the
weakest of the source's proof, each consumer's membership and each consumer's home, so drafted homes make the edge
`llm-unverified`. `graph.json` `groups[].enables[]` lists the source group's edges.

**Peripherals as circuitry** (`chain.json` `peripherals[]`, per build). Every MCU peripheral in use (`in_use.json`:
instantiated, okay in the devicetree, or touched by code) gets the top-level features that reach it: a feature whose
devicetree links (its own and the rule-derived ones) name the peripheral's node or a node under it; a feature whose module
links include the driver of that node; a feature whose home groups' chains reach an MCU pin whose pinctrl function names the
peripheral (`SPI1_SCK`, `adc1_in0_pa0`), or the pinctrl node that is the peripheral's own (a vendor whose pinctrl groups
name no peripheral), or a pin used as a GPIO, which reaches its port's peripheral (names compared without a `GLOBAL_`
prefix or an `_S`/`_NS` suffix). `scope` is `dedicated` (one feature), `shared` (two or more) or `none` (in use, no
feature); `prov` is the weakest link used. `graph.json` `features[].peripherals[]` lists them.

**The trace, then the warning.** On a real two-board atlas 38 of 52 peripherals in use were reached by no feature, so the
rules above are followed by a trace, in this order, each hit naming its evidence in `via`:

| Rule | A feature gets the peripheral when | `via` |
|---|---|---|
| devicetree reference | a node of its devicetree links (or under one) holds a phandle to the peripheral's node or a node under it (`pwms`, `io-channels`, `clocks`, a bus device), directly or through one more node's phandle | `dt-ref:<label>.<prop>[><label>.<prop>]` |
| register access | a module it links holds a function that touches the peripheral's register block, or owns the driver data that holds its address (`flow.json` `peripherals[]`, from `dt.json` `mmio`) | the module |
| API call | a module it links calls the API of the peripheral's device with an exact device (`flow.json` `calls[]`) | `api:<module>` |
| interrupt | the ISR table entry for the peripheral node's interrupt is a function of a module it links | `isr:<function>` |
| CPU core | the peripheral is a block of the CPU itself (SysTick, NVIC, SCB, MPU): the feature homing the MCU's group | `cpu-core` |
| reach, for what is still unattributed | an entry point of class product or init whose walk reaches a touching function sits in a module it links (bench entries never attribute) | the activity, else `<kind>:<module>` |
| a property-only consumer, for what is still unattributed | a source file that names the peripheral's node or a child of it (`dt.json` `consumers`: `DT_PROP` of a child, a label) is in a module it links; a file of Zephyr's SoC layer (`soc/`) belongs to the feature homing the MCU's group | `consumer:<file>` |
| a shared function, for what is still unattributed | a function touching the peripheral also touches a peripheral already attributed (one routine configuring both ends of a route): it serves that one's features; a function touching more than four blocks (a SoC start-up routine) ties none together, and the CPU's own blocks (an interrupt enable every driver makes) tie nothing | `with:<peripheral>` |
| inheritance | the peripheral's node is referenced by the node of a peripheral already attributed (a GPIO port naming its interrupt block, every node naming its clock controller): it serves that peripheral's features | `dt-ref:<label>.<prop>` |
| a possible route, last | an entry point whose walk reaches a touching function only through a bounded API call or a held function address (`flow.json` class `possible`) sits in a module it links. A radio library that reserves routing blocks and writes them through computed addresses is the case: its blocks serve the radio's feature, and the `via` says the route is possible, not proven | `possible:<activity>`, else `possible:<kind>:<module>` |

The reach rule only fills what the others left empty, so a system timer every thread sleeps on is not widened to every
feature. A driver module that serves several instances of a peripheral (one UART driver for three UARTs, one I2C driver
for two buses) proves nothing about any one of them: its register access, its interrupt and the earlier rule's module
link attribute an instance only when no other rule did, so a debug UART is not tied to the module link that a
neighbour-link UART's feature holds through the same driver. A peripheral still with no feature and **enabled in the devicetree** (`okay`) is a warning, unless
`boards/bindings.json` `dt_intent` names it (the reason it stays on): `warn: true` in its record, with `enabled_at` (the
file and line that set its status), `touched` (code touches its registers), `bench` (shell commands or unreached code that
use it). One with no feature that is only touched by code stays `none` at info. The warning is the mismatch class
`periph-no-purpose` at severity `warning` (`graph.json` `problems[]` with `sev: warn`, id `W<n>`; checks.md heads the class
"warning"), a warning mark on the map in its block's place (the footprint's `warn: true`), the organizer check
`periph-no-purpose`, and gap G17 in the question round. Answering "No: disable it" records a decided change in
`boards/bindings.json` `dt_change` (`{status, overlay, basis}`): the warning ends, the record and the footprint carry
`change` with the overlay line (`&<label> { status = "disabled"; };`) the tab shows as the change to make, and the
mismatch report lists `periph-change-decided` at info until a build no longer enables it. The atlas never writes in the
firmware repository.

**Owned files that do not parse.** A `groups.json` or `features.json` that is not valid JSON stops the map step (and so
`join` and `groups rules`) with one sentence naming the file, the line and the column, before anything is written; the
lookups (`group`, `feature`, `why`, `map_link`) answer with the same sentence, `MAP.md` says the table was not read, and
the coverage checks list themselves as not run.

**Addresses are checked when written** (`addresses.py`): `--link` and `features ingest` refuse a malformed address, a
requirement no record of the atlas carries, and a kind that is not `modules`, `dt`, `requirements` or `externals`;
`--unlink` refuses a link the feature does not hold; `--home` and `--serves` refuse a feature `features.json` does not
hold; `features ingest` refuses an entry whose `kind` is not `product` or `commons` and an answer that is not a JSON object
with the expected lists, entry by entry, with a `refused:` line, and still applies the good entries.

**Verbs.**

| Verb | Does |
|---|---|
| `declare-group <board> <group>` | `--confirm`; `--name`, `--purpose`, `--cite DOC:PAGE`; `--rename SLUG` (old id to `aliases`); `--merge G...` (their members and ids come in); `--split REF... --into SLUG` (a new `engineer-declared` group); `--move REF...` (parts come in from wherever they were, `engineer-declared`); `--home FEATURE\|none`, `--serves F...`, `--drop-serves F...`; `--new` declares a group. An edit holds the field or link it edits ("Merge on rebuild" 7) and never confirms the item; only `--confirm` confirms it, with its members, ports, home and serves |
| `declare-feature <feature>` | `--new`, `--confirm` (and the links that name it, a group's home and serves included), `--name`, `--purpose`, `--kind`, `--parent`, `--rename` (homes, serves and children follow), `--link KIND=ID`, `--unlink`, `--basis` (who says so and when, kept on every link the call makes; refused without `--link`), `--feature-basis` (lines added once each to the feature's own `basis[]`: the engineer's words, or a session's reading that says it is one), `--cite`, `--product`. Prints the 5–12 warning (M7) |
| `groups worklist [--board] [--all]` | `groups-worklist.json` and `.md` at the atlas root: every group not yet confirmed with its sheet, basis, anchors (part number, documents, the head of each card), members with their role sentence, ports, chain, and the requirement records and design-document lines that name one of its parts, nets or part numbers; the task and the answer's shape |
| `groups ingest <answer.json>` | Per group: a name and/or purpose with at least one cite, else refused; a confirmed group is left as it is. Writes the group `llm-unverified` (origin `llm-unverified`): proposed, and held from the rules |
| `features worklist` | `features-worklist.json` and `.md`: the requirement records, the design documents' headings, the build's modules and devicetree labels, every group with what its chain reaches, the existing features and the warnings |
| `features ingest <answer.json>` | Features (slug, name, purpose, kind, parent, cites, `modules`, `dt`, `requirements`), each needing a cite, as `llm-unverified`; `homes[]` sets a group's home and serves as `llm-unverified` where no engineer set them |

**The LLM never runs in the code.** The two reads (02-map.md §6.3) happen in a session that reads a worklist and writes the
answer file; the procedure is in the `atlas-build` and `atlas-update` skills.

### Lookups for LLM agents, map links and coverage checks (`mapq.py`, `mapcheck.py`)

Four lookups in `query.py`, each a `q` verb and an MCP tool, read the board files (`groups.json`, `roles.json`), the
atlas root's `features.json` and this atlas's `chain.json`; never `graph.json`, except `prob:` ids, which only the graph
numbers. A drafted name, purpose, home or link is never printed without "(proposed, `<prov>`)".

| Lookup | Takes | Answers |
|---|---|---|
| `group` | a group id, slug or alias; a refdes (`R17`, `main:R17`, `hw:main:R17`); a net (`ICHG_SENSE`, `net:main:ICHG_SENSE`) | each group it resolves to: name, purpose, status, home and serves, basis, cites, repeats, every member with its part number, role sentence and member provenance, ports with the MCU pins they reach, the chain, the confirm command, the map address. A part answers its role and its group; a net, every group that holds it |
| `feature` | a feature id, slug, alias or name (or a unique part of a name) | home groups and the groups it is served by, sub-features, modules, devicetree nodes, requirements with their record's text and page, `externals`, provenance per link, `missing` links, the confirm command, the map address. With no name: a table of every feature, the unassigned groups and the M7 warning |
| `why` | any address, or a bare refdes, net, MCU port or devicetree label | the ladder upward: role (rule and cite), group (and why the part is a member), feature (and its purpose), serves, the requirements that need the feature, the firmware that reads the group (from the chain), and the problems that mark it. An empty rung says so: "unassigned (no feature reaches this group; nothing is guessed)" |
| `map_link` | addresses or names, and an optional note | `#atlas?focus=<first>&mark=<rest>&atlas=<atlas id>&note=<text>` (decision 58's pattern), each id checked against this atlas; ids not in it are named and left out; then the focus's why ladder, so the agent sees what the engineer will see |

**Mismatch rows carry their entity.** A candidate whose key is an MCU port, a board-qualified refdes or an address gains
`entity` in `mismatches.json`; `checks.md` and `mismatch_report` print `#atlas?focus=<entity>` after it.

**`MAP.md`** carries a "Features and circuit groups" table after the MCU's documents: one row per feature (sub-features
marked), kind, its home groups, its first modules and its status, then the counts of groups, proposed groups and
unassigned groups. Before the first feature it is one line saying how many groups are drafted and how to start the drafts.

**Coverage checks** (D14, G8) run inside the mismatch report at severity `info`, so they list by class and never make a
problem. They read the files, so they run with or without a build:

| Class | Fires for |
|---|---|
| `part-not-grouped` | a part in no group (a test point on ground aside) |
| `group-unassigned` | a group with no home and no `serves` |
| `feature-no-module` | a feature (with its sub-features) that has home groups and no module link |
| `feature-no-circuit` | a feature with a requirement link and no home or serving group |
| `requirement-no-feature` | a `requirement` record with `fw_relevant` that no feature links |
| `link-crosses-features` | a signal net (no rail, no ground) whose parts sit in groups of two different top-level product features; commons never count |

Before any feature exists, the five feature checks are under "Not run" with the reason, not counted as passed.

## The product story (`story.py`, `organize.py`, `storycli.py`)

The organizer says what the product is for and what each top-level feature is to it. It has one product-specific input,
`story.json` (the contract: "The organizer's contract"), and no product-specific rule.

**Three hands, as for groups and features.** Rules compute, on every `join` and every `graph`, what the atlas can prove:
each chain stage's hop, the tier hints, what the build leaves unused (`atlases/<id>/organize.json`). An LLM drafts, in a
session, from `story worklist`, the claims (`story ingest`); a claim with no cite is refused and named as a gap, never filled
with a plausible sentence. The engineer confirms (`story confirm`) or declares (`declare-story --purpose`, `--tier F=T`,
`--made-at CHAIN=LABEL`, `--pivot CHAIN=AT`, `--history DOC[:PAGE]`). When the engineer's own words are the source, relayed
from a review or a message, `--basis` says who said it and where and `--date` the day it was said; both land in the claim's
`basis` and `confirmed` fields (the defaults: "declared by the engineer", today). A `--made-at` or `--pivot` on a drafted
chain (or an answer that sets one) holds that field only, in the chain's `held` (`{value, prov, basis, confirmed}`): the
chain's stages stay a draft, and a later ingest keeps the held value while the stage still exists. A `join` never writes
`story.json`.

**The core can never be empty (RT-2).** Each primary chain names `made_at`, the label of the stage after which the result
only travels. The core test is "a stage of a primary chain at or before `made_at`", asked third, after `dormant` and
`service` and before `transport`: a radio after `made_at` is transport, a key matrix before it is core although a finger
meets it. `story ingest` refuses, and writes nothing, when the story has a primary chain and no core feature
(`organize.json` `core[]` lists the features the test says yes for in this build).

**Portals: another board, or another module of the same boards** (`portals.py`, `graph.json` `portals[]`). Each side of a
mated connector pair is a portal: a declared board-to-board interface (`boards/system.json` `interfaces`, kind
`board-to-board`) gives `portal:<board>:<ref>` on each side, labelled with the far side ("→ board B J9"); a unit-to-unit
interface (the interfaces pass proposes one when the contacts on one side of a board meet those on another side of the next
module, a stack of identical modules; an engineer entry of that kind takes its place) gives one portal per side, keyed by
its first connector and labelled "→ another module, board B J2, J3". A portal carries `kind` (board, module), `mate` (the
portal on the far side), `far {board, refs, unit: same | another}`, the nets that cross (`nets[] {net, far}`), the groups
holding its connectors, `claims` (the groups it stands in for: no home, no serves, every anchor one of its connectors, so an
interconnect is no longer drawn as an unassigned group), `prov` and `status` (proposed until an engineer declares the
interface; a unit-to-unit portal prints no confirm command, since a board-to-board entry would join the nets of one
module's two sides, and carries the proposal's `note`). On the map a portal is a tile in the drawer row at the floor's
south edge, grouped by board, as wide as the groups it claims; the neighbour table gains `across` (a portal to its mate), and `focus=` takes a portal id. A chain stage
can be a portal (`portal:<board>:<ref>`): the hop between a portal and a stage whose groups hold its contacts is `portal`,
so a module-to-module chain starts or ends at the portal to another module instead of an outside external.

**Outside sources and sinks, and the fan-in.** An external is a `source` (the measured site a chain starts at) or a `sink`
(where a chain's result is consumed or combined, with `combines`, what it is combined into); the engineer declares them
(`declare-story --source ext:x=WHAT`, `--sink ext:y=WHAT --combines TEXT`, `--drop-external` for a draft). Primary chains
that end at one sink are a **fan-in** (`organize.json` `fanin[]`: the sink, the shared source, the chains, `merge`, the
first inner stage every chain passes, and `combines`). **The hop from an outside source into the first stage is
`physical`**: never a question, never a broken-hop check, drawn unbroken. Its `medium` (optical, pneumatic, thermal,
mechanical, electrical-contact) is the one the engineer names (`declare-story --medium CHAIN=STAGE:KIND`, kept through
later ingests), else thermal when a group of the stage holds a temperature-sense part, else, in a chain of kind `power`,
electrical-contact when a group of the stage has a connector anchor (power enters through a jack or a spring contact), else left
unnamed.

**Power chains hop along supplies.** In a chain of kind `power` (energy from a charger or a pack to a load, not a signal),
a shared signal wire proves nothing: two stages on one I2C bus or one alert line do not pass energy. Between two such
stages the hop is `contains` when one feature holds the other, else `supply` when a group of the first stage is the
source of a supply net (`chain.json` `supplies[]`), or one of its `drivers`, that a group of the second stage consumes; a
driver whose pins on the net are all one-way outputs (`one_way[]`, a unidirectional switch's `OUT`) never takes power
from the bus. Nothing else proves a power hop: with no such supply the hop is null and G5 asks, which on a rail with no
proven source is the honest answer until the engineer names the source.

**The shared-timebase check** (mapcheck, per fan-in). `flow.json` `clocks[]` lists every direct call from a module's
function to a clock read (the kernel uptime or cycle counter, a GRTC or RTC counter read directly, the sensor subsystem's
clock) and every counter API read. For each fan-in, each branch is the first stage after the source, its feature and that
feature's modules; their clock reads are the branch's stamp sources. One clock for every branch is `timebase-shared` at
info; two clocks, or a branch with no read, is `timebase-split` at warning. Both summaries name every branch's clock,
and name the sink by its `what` and each branch by its chain's name (its id when two chains share a name), never by an
address. The
evidence names each function and the read it calls, up to four per branch, taken in turns across the branches so the first
lines `checks.md` shows cover every branch; it is a reading of the code and says nothing of alignment at run time.

**Parallel inputs are parallel chains.** When two signals are measured side by side and meet later (two sensors feeding
one estimate), the story holds two primary chains that share their tail: each from its own input to the stage where they
meet, the shared stages written alike in both. No hop is then asked between the two inputs, each chain gets its row in the
west core column, and a meeting stage outside the product is an external (`ext:`), so the product's boundary stays visible.

**Ingest rules.** Each claim needs a cite, and every cite gets its document's content key. A stage must be a feature, a group
with a named slug, a peripheral, a devicetree label or an external this atlas holds; a group named after a designator draws a
warning, a module path is refused. `made_at` must be a stage label and `pivot` a stage. A tier must be one of the eight, a
drafted `dormant` is refused (it comes from an answer), and **a drafted tier later in the order than a rule hint needs a
`rejects` cite for that hint**. A confirmed or declared claim is never touched by a later ingest.

**Rule hints** (never written as a tier; tests 1 and 3 have none). `service` (2): every anchor of its groups is a connector or
a test point and every port is a debug, programming or supply net. `transport` (4): it reaches a radio, USB, Ethernet or CAN
peripheral, or it names an external system. `interface` (5): a group of it holds a part whose role is `button` or
`indicator` and reaches an MCU pin. `power` (7): a group of it sources a shared supply. `platform` (8): it holds the MCU's
group.

**Hops** (`organize.json` `chains[].stages[].hop`, per build). Between two consecutive stages, the first of: from an external,
a connector anchor of the next stage's groups (`connector`); to an external the story's `outputs[]` names (`declared`); a
signal port net the two stages' groups share, or a mated pair (`net`); a net of one reaching an MCU pin whose pinctrl
function or GPIO port is the other, a peripheral (`pin`); a call between their modules, or a module calling into both, a
peripheral's modules being the drivers of its node and the nodes under it (`caller`); a strict flow link (`msg` or `api`,
below); one feature holding the other (`contains`). None is `hop: null`, gap G5, and the chain is drawn with a break.
**The strict hop rule.** A hop never closes through a shared module: the `caller` and flow rules drop, from both stages'
modules and from a module calling into both, every infrastructure module (`flow.INFRA_MODULE`: logging, printing, the
clock and timer driver, assert and fatal handlers, string helpers) and every module of the origin's feature or linked by two
top-level features (`organize.shared_modules`). `flow.json` closes a hop only by a `msg` link (an activity writes a kernel
object that another activity reads, the two in modules of the two stages) or an `api` call of `scope: exact` from a module
of one stage to a module of the other, and only when both ends are `product` (an activity's displayed class, a module's
reach class): a bounded call, a callback, a `possible` or `bench-only` end never closes one. Homes, serves and supplies
never read flow. Each stage also carries `resolved` (through
aliases), `missing`, and `home` (its top-level feature); each chain its `pivot` (named, else the peripheral stage, the MCU's
group or its feature), `loop`, and the side of the pivot each feature's stages fall on (`side`, for the floor).

**Unused** (per build, a tag, never a tier): a group whose signal ports reach MCU pins and no devicetree use reaches; a
feature whose groups are all such and whose own module and devicetree links are all missing. A feature whose `elsewhere[]`
names another target of the repository keeps its tier; the tag then reads "driven by <target>, not this build" (the `feature`
lookup, the tab's tile), so a build gap is not mistaken for a part nobody uses. A feature's `variant` is drawn as a tag on its
tile and printed by the lookup; it changes no tier and no check.

**Views, never states.** `graph.json` `story` (contract table) is computed: a confirmed claim whose cited document's key
changed shows `confirmed-source-changed` while `story.json` keeps `confirmed`; `features[].tier` comes from the top-level
feature (a sub-feature inherits), `features[].stage` and `groups[].stage` from the resolved stages, `unused` from the build. A
requirement link whose record sits in a section `history[]` names is `historic: true` in `graph.json`, drawn struck through
and left out of the coverage checks.

### The question round (`questions.py`)

A drafted claim needs a cite; where the documents fail, the organizer asks the engineer instead of guessing. The detectors
run on every `join` and `graph` and write `organize.json` `questions[]`; nothing is asked twice.

| Gap | Fires when |
|---|---|
| G1 | the story has no purpose (the only free-text question) |
| G10 | a primary chain names no `made_at` |
| G2 | a top-level feature has no cited tier (options: the rule hints first, the earliest recommended) |
| G12 | a top-level feature has no group, no sub-feature with one and reaches no peripheral |
| G17 | a peripheral is enabled in the devicetree and serves no feature (`warn`): one question each for those the firmware's own devicetree enables ("Is it needed?"; yes, a feature uses it, prints the link command, recommended; yes with no feature of its own, writes its `dt_intent`; no, records a decided change in `dt_change` and prints the overlay line that disables it), one question for every vendor default together (recommended: they stay on, since turning off a vendor default needs the vendor's word) |
| G11 | the origin sits in a core feature (rung 2), or two parts match the MCU |
| G9 | a primary chain crosses no MCU stage and names no pivot |
| G3 | a `quirk` record of class `provenance` or `doc-artefact`, in a product document (one that holds requirement records, or of kind `prd`, `design` or `spec`), says a section describes another build: its text says "describes" and, in the same clause, earlier, previous, existing, first, another, a prototype or a proof of concept (a missing title, a page offset or an outline gap is not one). Quirks naming the same pages make one question, and taking it writes `history` for every page they name |
| G4 | a `conflict` record touches a requirement of a core or transport feature |
| G5 | two consecutive stages have no hop (phrased with what the atlas searched; in a chain of kind `power`, the supply nets, and the rail with no proven source that joins the two stages, whose own G6 answer closes the hop, is the recommended option) |
| G7 | a drafted tier records a later test in `also` |
| G6 | once features exist, a group used by no feature whose chain reaches an MCU pin or a driver (an orphan); a supply net with no proven source (its options are the supply's `candidates`, each writing a `power_feeds` entry by the answer's `feed <net>=<group>`; a net with several drivers leads with "a shared bus", recommended, which writes a `power_feeds` entry from `bus`: the supply then carries `bus` and is not asked again) |
| G8 | an output names no receiver (a declared sink is its own receiver and is never asked) |
| G13 | `driver-bench-only`: drivers reached only from shell commands, folded into one question per feature ("3 drivers of pH measurement are reached only from shell commands: … Why?"; not written yet, recommended; started from the application, I will point to it; bench only, by design) |
| G14 | `state-starts-nothing`: states of the firmware's own state machine (never a machine outside its tree) that reach no module outside it, one question per machine (not written yet; it only waits, by design; it starts something I will point to) |
| G15 | `handler-calls-nothing`: callbacks and interface handlers that call nothing outside their module, one question per feature (not written yet; a stub, by design) |
| G16 | `driver-unreached`: built drivers no entry point reaches, one question per feature (its user is not written yet, recommended; used from somewhere the atlas cannot follow; built for another target on purpose). Removal is never recommended |

- **Phrasing.** One sentence of fact; an absence is phrased with its search ("the atlas found no devicetree use … in the
  devicetree and the call graph") and offers "It exists, I will point to it"; two to four options, the recommendation first
  with its reason; "I don't know yet" last, always. A question id is built from the feature, the chain or the net, never
  from a designator (`q:orphan:net:main:STAT_LED`).
- **Ranking and the cap.** G1, G10, G2 and G12 (largest feature first), G11, G9, G3, G4, G5, the firmware gaps G13 to G16
  (core features and the firmware's own machine first, then transport), G7, G6, G8, G17; at most seven are `in_round`, at
  most three of them firmware questions; the rest wait for the next round. A round never blocks the map.
- **Firmware gaps** are asked only for a core or transport feature (a driver bound, by a feature link, a devicetree link, a
  group's driver link or a dedicated peripheral, to such a feature; a handler on one; a state of the firmware's own machine,
  whose feature is the origin when no feature links its module); the rest stay marks. **An answer changes the mark, never
  the fact**: `organize.json` `fw_marks[]` holds one row per G13 to G16 finding with its mark, `warn` until answered,
  `planned` (grey) after "not written yet", `none` after "by design"; `flow.json` keeps every finding, and nothing is
  written to a product file but the answer in `story.json`. The key hashes the sorted finding keys, so a new driver in the
  fold reopens the question.
- **Answer keys (RT-20).** A question's `key` hashes its gap, what it is about and the document and board facts it read
  (cited text and document keys, members and nets), never a firmware fact outside the firmware gaps G13 to G16 (which hash
  their finding keys): an answered G5 stays answered when a build
  without the hop comes back. `story.json` `answers{}` is keyed by it. A question whose gap no longer fires disappears; one
  whose key changed after an answer is `reopened`; "obsolete" and "reopened" are views, never written states.
- **Answering.** `story ask` prints the round; `story answer Q1=2 Q3="a sentence"` (or question ids) records it, and MCP
  `story_questions` and `story_answer` do the same for an LLM agent that relays its engineer's answers (it never answers
  one itself). A taken recommendation is `engineer-confirmed` with `origin: organizer`; another option or typed text is
  `engineer-declared`; an answer relayed from the engineer's own words (`--basis` who said it and where, `--date` the day)
  is `engineer-declared` even when it is the recommendation, and keeps `basis`; each entry keeps `recommended`,
  `took_recommended`, `applied[]` and, for an option worded around a
  fact to watch, `revisit`. An option may create a feature, set a group's home, a tier, `made_at`, a pivot, a feature link
  or a history section. **A split option prints its commands and applies nothing** (RT-19), and the answer stores the
  intent. `story answer --undo <question id>` puts `story.json`, `features.json` and every `groups.json` back to their
  bytes before that answer (`story-undo.json` keeps them).
- **Checks** (`organize.json` `checks[]`, per build): `dormant-in-use` when the story calls a feature dormant and this
  build's devicetree reaches its pins, `unused-not-dormant` the other way round.

## The neighbour table (`near.py`)

One structure for the tab's keys and for an LLM agent's moves: every entity gets short lists of pointers to its
neighbours along fixed moves, written once by `graph` after the layout (`atlases/<id>/near.json`, compact JSON, its `keys`
carrying the layout key and the content keys of what it was built from) and copied whole into `graph.json` `near`, so a
person and an agent move the same way and the tab computes no neighbour.

- **Rows**: parts, nets other than grounds, groups, features, peripherals, MCU pins, devicetree nodes, modules,
  requirements, the outside source and sink tiles, the problems and open questions that flag them, `product` (the root)
  and `origin` (a copy of the origin tile's row). A row is `{label, mark, kind, at, up, down, above, below, next, prev, beside, flags, w, e, n, s}`.
- **A pointer** is `[address, label, mark]`. Its mark is the weaker of the target's own state and the link's provenance
  (RT-12): `?` a draft, `!` a problem, empty when confirmed and clean (`~` and `Δ` come with the changed-since unit). A
  confirmed group behind a drafted home points up with `?`.
- **Moves.** `up` is containment only: part to group, group to home feature, sub-feature to parent, top-level feature to
  `product`, a peripheral to the tile its block sits in, a net internal to a group to that group, an outside tile to
  `product`, and a module, devicetree node or requirement to every feature that links it (after the feature's own
  members, so `Esc` from any of them reaches a container); `down` is its inverse.
  `above` climbs the planes: a feature to its devicetree, module and requirement links, a group to the MCU pins its chain
  reaches, a pin to its devicetree nodes, a node to its driver, a driver to its callers, a peripheral to its driver;
  `below` is the inverse. `next` follows the flow: a chain stage to the next stage (one with a hop first, one with no hop
  after it, marked `?`), a top-level tile holding a stage to the stage after it and the stage before it to the tile, so `.`
  and `,` work on the tile as on its stages, a supply's source to its
  consumers, a group's output to the groups that take it, a peripheral to and from the groups its pins' nets reach by
  pinctrl function; `prev` is the inverse. `beside` (groups and features only) holds siblings in one container and groups
  sharing a signal net (a net on more than six groups links none). Every pair mirrors by construction, and a suite check
  says so. `w`, `e`, `n`, `s` (one pointer each, rows with a footprint, exempt from the mirror check) are the nearest
  sibling footprint in each direction. Lists are full and ordered (chain stage order, then flow kind, then address); the
  cap of four applies when a lookup prints.
- **`at`**: `{tier, feature, group, plane, stage (chain:<id>#<index>), grid}`, `grid` `{row, col, order, zone}` signed
  from the origin (row 0 the axis, -1 north, 1 south, 2 untiered, 3 the drawer; column 0 the origin tile, negative
  west), null on the packed floor. A group or block carries its tile's cell.
- **Size**: a synthetic 2,000-part board gives a 1.3 MB `near.json` (the budget is 2 MB); two builds of the same inputs give
  the same bytes, and `graph --relayout` leaves the two copies equal.
- **The firmware planes' rows** (`planes_rows`). The built `above` and `below` above stand; the delta is:
  - M1: a part climbs to the MCU pins its own nets reach, else to its group's pins, else to the devicetree node bound to
    it; with none of these its `above` is a break `no-peripheral`.
  - M4 and M5: a pin climbs first to the devicetree node whose property claims it (the device before the pinctrl owner),
    then to the peripheral block that claims it, so a peripheral's `below` lists its pins.
  - M6: a devicetree node with a driver card climbs to the card's module first.
  - Rows for the nine new kinds: an activity goes `up` to its feature (the origin tile when it has none) and its thread,
    `above` to the requirement it traces or its feature's requirements (else a break `no-requirement`), `below` to the
    driver cards of its sinks (else a break `no-device`), `next` to the objects it writes; an object's `next` is its
    readers; a state goes `up` to its machine, `next` to the activities it starts and `above` to the mode linked to it;
    a thread, machine, object, setting and interface item go `up` to their feature or the origin tile; a setting climbs
    to the modules it gates; an API's devices climb to it; threads of one priority are `beside`. A feature's externals
    are rows, children of `product`.
  - **A break is a pointer** `[null, "<class>: <words>", "⌿"]` (classes in `vocab.break`), exempt from the mirror check;
    a chain stage's `next` across a hop nothing closes is marked `⌿`, and `near A --to B` stops there: "⌿ break: no link
    the atlas reads closes the hop from X to Y (path ends; n hops short of B)".
  - A footprint row's (feature, group, peripheral) `above` and `below` are ordered binding, code, product and capped at
    six; `more {above, below}` counts the rest, and the mirror check accepts a capped side.
  - `near.PLANE` is `addresses.PLANE`, so every kind has its home plane in `at.plane`.

**The core sample (`graph.json` `sample`, `near.samples`).** Per address with a plane move or a feature, its cut through
the planes, top plane first (product, code, binding, feature, schematic): the address itself, the first feature on its `up` chain, and the
closure of its `above` and `below` pointers to depth 4, at most three chips a plane with the rest counted. A cell with
no chip carries the break where the cut stops: a break pointer's class and words, or, when the closure going up ends on
the code or binding plane with no break met, `no-requirement` or `no-driver` on the plane above it. The feature cell
also carries `hop` when that feature's, or a feature's above it, chain hop to the next stage is one nothing closes
(`⌿`), worded by `vocab.hop`; on the small local client atlas 85 samples carry it.
The tab draws these cells as they are; `test_near_planes` checks every chip is in the closure and that the `]` walk's
first pointers are the cut's first chips. On PL-1, U6's cut breaks twice: no requirement above the SPI controller's
driver, and the hop from Log storage to BLE link. The sample adds 0.8 MB to the large local client atlas's 11.2 MB
`graph.json` (+7.5 %), 0.25 MB to the small one's 3.5 MB.

### The organizer's lookups (`nearq.py`, `query.py`)

- **`near <entity> [move] [--to <entity>] [--matrix]`** (a `q` verb and an MCP tool, the cheap first call). With no move it
  prints the row: the head (address, label, mark, kind, plane, tier and feature, stage), then `up` and `down` always and
  every other non-empty move, four pointers each and a count, a `beside` pointer already listed under another move left out,
  and a `read` line naming the card, the `why` and the map link (the PL-1 group of the 2.5 V reference prints in under 160
  tokens). A move prints its full list. `near product` and `near origin` start from the root and the origin rows.
  **`--to`** gives the shortest path as one line, every hop with its move and its mark, within eight hops and only along
  containment (never past a top-level feature to the product), the planes upward, a requirement down to its features and
  the chain from stage to stage; anything else is "no path" (the PL-1 shunt has no path to the BLE requirement).
  **`--matrix`** lists the top-level features against the planes (circuits, binding, code, requirements), a count and the
  first pointer per cell.
- **`product`**: the purpose with its status, provenance and cite, inputs and outputs, each chain as one line of stage
  labels (`▸` a hop found, `⌿` none), the tier of every top-level feature, the open questions. **`chain [name]`**: a chain
  stage by stage, what each resolves to, its feature, and the hop from the stage before.
- **`why`** gains three rungs: `enables` (a group's supply edges: "enables pH measurement, and among grouped parts only it",
  or "supplies X, shared"), `tier` and `product` (the purpose), so the ladder climbs past the feature.
- **`MAP.md`** opens its map section with "What this product is for" (the purpose, each chain on one line with its breaks,
  the open questions), then the top-level features as a matrix with counts and no addresses (tier, groups, binding, code,
  requirements, status), every drafted name, tier and count tagged `proposed` (review M1); twelve features fit well inside
  the file's cap.
- **Organizer checks** (`organize.json` `checks[]`, drawn as `flags` in the table): `chain-broken-hop`,
  `core-stage-no-circuit`, `supply-no-source`, `periph-no-feature` (in use, no feature, not enabled), `periph-no-purpose`
  (enabled in the devicetree, no feature, no declared intent), `purpose-names-missing-part` (a confirmed purpose
  naming a designator no board holds), `doc-part-not-on-board` (a requirement naming a part number no board holds),
  `group-no-driver` (review M8: a group that reaches MCU pins and no driver binds), `requirement-link-missing`, beside
  `dormant-in-use` and `unused-not-dormant`. `graph.json` `problems[].tier` is the highest tier among what a problem marks.
- `map_link` now checks every kind of address against the atlas (review M7), and the `feature` lookup tags the groups that
  serve a feature and their serves links (review L1).

## Changed since (`changes.py`)

Every atlas used to be drawn alone. `graph` (and so `join`) now writes `atlases/<id>/changes.json` against a base atlas:
`--base <atlas id>` on `join` or `graph`, else the newest other built atlas created before this one. By address it holds
parts added, removed and changed (`value`, `mpn`, `dni`, the pin count when a pin's net moved; a net renamed through its
alias does not count as a change), nets renamed, added and removed, groups added, removed and whose members changed,
**homes moved from and to, with the chain link that vanished or appeared as the reason** (a link the old or new home
feature declares is named first), feature links, chain links, supply edges and peripheral memberships gained and lost,
hops that came or went, top-level tiles whose origin-relative place changed, and problems gained and cleared by their
stable key (`problems[].key`, the check's class and the addresses it marks, D16). When the two atlases were built by
different embarch-atlas versions (the stamps' `tool`), the first warning says so (D17). An atlas against itself has no
change. An LLM agent reads this file instead of comparing two graphs.

`graph.json` carries `changes {base, warnings, entities}`, a `changed` lens (off by default) marking the live entities
that changed, `map.ghosts[]` (`{id, kind (part, group, activity), in, x, y, w, h, name}`: a removed part or group drawn
at its tombstone, the place `map_layout.json` remembered; a removed activity in the strip of the feature it had in the
base, else the origin's, `x y w h` the strip's box and `name` its base name, which the tab draws as a struck mark after
the strip's marks), and the `sch` plane turns `moved` with the changed parts and nets
when the hardware changed since the base (D15). In the neighbour table a changed entity's mark is `Δ` (a problem's `!`
wins), on its row and on every pointer to it; `near --changed` lists the changed entities by tier, core first.

**What the tab reads besides, served for it.** Peripheral footprints carry `scope` and `prov`, a `periph-ref` its `pts`
to the real block; strip and origin-card footprints carry a `name`; top-level feature tiles carry `head`, the band kept
for the name; `map.links[]` carry `prov` (the weaker of their two features'), and the `proposed` lens also marks
proposed links, confirmed groups with a drafted home, serves or port, and confirmed features with a drafted link (review
L3); `periph-block` is listed wherever groups are drawn, and the `wire` token is gone (no wire geometry is served). The
chain ribbon runs on one line just above the axis, a chip above the tile, group or block its stage resolves to and never
on a group's name tab, and `map.home` is widened to hold every chip while its centre stays inside `map.core`. The ribbon
is drawn at the feature level too (`levels[1]` `by_tier.core` adds `chain-ribbon` and `chip-label`), so the core view the
tab's `f` key opens still shows the chain. **A fan-in is drawn as lanes** (`map.lanes[]`, every point the backend's): one
lane per primary chain, starting together at the outside-source tile west of the floor (footprint kind `outside`,
`outside {role: source, note, what}`, named by the input's `what` when it is 26 letters or fewer, else by the first
stage's short name), through each stage's tile (lanes 18 units apart), into the MCU's origin tile before the shared stage,
where the lanes meet on one point and one `MCU` mark, merged from there, to the outside-sink tile (`outside {role: sink,
combines, note: "computed outside the product"}`) placed past the floor's east edge, level with the merge. Both outside
tiles are wide enough for their name over two lines at the home zoom (at least 220 by 96 units, height 0.45 of width or
four lines), and both are reserved while the floor is scored. A stage lands on the peripheral block that carries it when
its feature has one: the block whose node is the feature's first devicetree link, else the feature's only block, else the
tile's centre. `marks[]` name the stage at each point (`label` the story's words, `name` the short name: the label less a
closing parenthesis, three words at most) and `breaks[]` the segments ending at a stage with no hop. `map.home` widens to
hold both outside tiles, its centre kept inside the core, and `map.core` then covers every stage of the primary chains,
the outside tiles included, so the core view shows the path from source to sink.

## Work in flight (`flightrefs.py`, `flightmap.py`, `flight.py`)

An atlas reads one built commit, so a chain hop that only an unmerged branch adds is a break, and the question round
used to ask about it as if the code did not exist. `atlases/<id>/flight.json` (`schemas/flight.schema.json`) holds the
third kind of fact beside a build fact and a product claim: **a ref fact, which never enters `graph.json`, `near.json`,
`chain.json` or `flow.json`**. The file is derived, rewritten whole by `flight` and at the end of every `graph` (so
`join`), and the readers overlay it; remove it and the atlas is exactly what it was. `graph.json` carries only the
constant `vocab.flight` (states, the hatch, the marks `⇡` pointer and `⇢` hop), so its bytes never depend on a ref.

**Which refs count** (`flightrefs.census`). `git for-each-ref refs/heads refs/remotes` in the firmware repository: local
refs only, never a fetch, a forge or the network. The trunk is `atlas.toml` `[flight] trunk`, else `origin/HEAD`, else
`origin/main`, `origin/master`, `main`, `master`. Each ref gets one state, tested in this order: `built` (its tip is in
the atlas's commit), `landed-unbuilt` (the trunk holds commits the atlas lacks and the ref is the trunk or merged into
it: one entry named after the trunk, the rest listed), `landed` (every path it changed since its merge base with the
trunk has the trunk's blob: a squash or rebase merge), `skipped` (`[flight] exclude`, default `backup/*`, `*backup*`,
`*pre-rebase*`, `*-pre-*`, `wip/*`, `tmp/*`), `duplicate` (same tip, or the same blob on every changed path, as another
counted ref: an alias, a local branch winning over its remote-tracking ref, else the newer), `dormant` (last commit
more than `[flight] dormant_days`, default 60, before the atlas's commit) and `in-flight`. An atlas built off the trunk
says so (`commit_on_trunk: false`, `commit_ref`) and every ref is still judged against both. A ref whose upstream the
last fetch marked gone keeps `upstream_gone` and is never treated as landed for that alone. **Stacks**: a ref whose
history holds another in-flight ref's tip has `stack_on` and only its own delta; the entities of the lower ref list the
refs above it in `also_on`. At most `[flight] max_refs` (12) in-flight refs are mapped, newest first; `more` counts and
`more_refs` names the rest, and `flight --all` lifts the cap for a lookup.

**From a diff to entities, without a build** (`flightmap.py`, git objects only). A ref's in-flight set is the paths it
changed since its merge base with the atlas's commit (since its stack parent's tip when stacked) whose blob also differs
from the atlas's commit. Each path gets a class: `product` (under a firmware root the built image compiled from),
`test` (under `tests/` or a directory with a `testcase.yaml`), `host` (outside every firmware root), `doc`, `build`, or
`other-target` (a devicetree file that is neither an input of this target's build, `atlas.json`
`build.from_worktree.dts_inputs_in_worktree`, nor beside one). Only `product` is drawn; the rest are listed in `files[]`
with `counts`. Every entity carries the rung that proved it: `path` (the file exists on the ref; a source file maps to
a module with the code plane's own `module_of`, so it has the address it will have once built) or `text` (a closed list
of tokens read on the lines the ref adds): devicetree labels added and `status` moved to `okay` or `disabled`; Kconfig
symbols defined, with `default` and `depends on`, and `CONFIG_*` lines set; the CMake `*_ifdef` gate of a new source
file, with the symbol's default and whether the build or a config file of the ref sets it (`gate.off_by_default`); the
kernel definition macros (`K_THREAD_DEFINE`, `SYS_INIT`, `DEVICE_DT_INST_DEFINE`, `BT_GATT_SERVICE_DEFINE`,
`SHELL_CMD_REGISTER`, `K_WORK_DEFINE`, `K_TIMER_DEFINE`, `ZBUS_LISTENER_DEFINE`, `SMF_CREATE_STATE` and kin) as
activities `act:flight:<ref slug>:<name>`, an address no built activity can take; and links: an include of another
module's header, a call to a function the built `flow.json` places in exactly one module, `DT_NODELABEL` and
`DT_ALIAS`. A header maps to its module, or by its stem to the one built module of that name; a header that maps to
neither (a top-level `include/` directory) links nothing. A module's feature is the one whose `features.json` or `graph.json` module links name it or a parent
directory; otherwise none, and nothing guesses one from a file name. The file's `note` says what the text rung cannot
see: a line under an `#if` that is off still counts, a macro outside the list is missed, a call through a pointer is
invisible. New addresses: `flight:<slug>` for a ref (`/` turned to `-`), `kconfig:<SYMBOL>`.

**Hops in flight** (`flight.closes`). For each break in `organize.json` and each mapped ref, the first rung that holds:
`link` (the ref adds a module that links to both stages' features, or a link from one side to the other, or a trail of
at most four includes or calls through modules the ref adds and no side holds; a side is the stage's feature's modules,
devicetree nodes and peripherals, sub-features included, the set the organizer's own hop rule uses, plus the ref's
modules homed in it) or `both-sides` (it changes product modules on both sides and no link was read). `both-sides` is listed and never drawn.
`built`: `embarch-atlas flight --build <ref>` (opt-in, never automatic, `--dry-run` prints it) runs the ordinary `build`
at the ref's tip in its own worktree and `join --base <this atlas>`, and stamps the new atlas `flight_of {ref, base}`.
While that atlas's commit is the ref's tip, the row's evidence is `built`, its closes come from that atlas's
`organize.json` ("has the hop, built at `<tip>`"), the text closes stay beside them in `also_text`, and a text link the
build does not confirm is listed in `differ` as `flight-text-built-differ`; after a rebase the row falls back to its text
facts and says "built at `<old tip>`, N commits behind the branch". A branch build is never taken for the current atlas.

**The question round.** A G5 question whose break has a `link` candidate carries `flight[]`, gains one fact sentence
("Branch `feature/log-sync` (2 commits, last 2026-11-30, not built): log_sync.c includes logstore.h and ble_svc.h.") and
offers **"It is in flight on `<ref>`"** first and recommended, with "It exists, I will point to it" second; with only a
`both-sides` candidate the option comes second and is not recommended. Taking it writes `story.json` `answers{<key>}`
with `state: in-flight`, `flight {ref, tip, evidence}` and the revisit "when a build has the hop, or the branch is gone";
the question leaves the round and **the break stays in `map.chains[].breaks[]`**. The key still hashes no firmware fact,
so the answer survives a `join`. Three later events are computed, never written: a build with the hop drops the question
as before; the ref gone (or landed) with its content on the trunk prints the note "landed; update the atlas"; the ref
gone and its content not on the trunk shows the question `reopened` with "the branch that answered this no longer
exists". `flight.json` `answers{}` holds each in-flight answer's ref state (`present`, `landed`, `gone`).

**Staleness.** `refs_key` hashes the atlas's commit, the trunk's tip, the settings and every `(ref, tip)` pair; one
`for-each-ref` recomputes it. `flight.fresh` rebuilds a stale ledger (diffs only) before any reader prints and says so in
one line. A ref is keyed by its name: after a rebase the row keeps `was_tip` for one generation and `rebased: true`; a
deleted ref leaves on the next read. A ref whose blobs fail to read keeps its path facts with `errors[]`.

**How an LLM agent and the lookups see it** (`flightq.py`). An in-flight fact is never cited as what the firmware has:
every line printed from `flight.json` ends with `[on <ref> at <tip>, not in the built commit, <evidence>]` (the trunk's
entry says "the trunk, not built"), so a copied line carries its caveat. `q flight` and MCP `flight` with no ref: the
atlas's commit and whether it is on the trunk, the trunk entry with the `update` command, every mapped ref with ahead,
behind, last commit, stack, new and changed modules, how many are off by default and the breaks it would close, then
the refs already on the trunk, landed by content, dormant and skipped, and the state of each in-flight answer (under 400
tokens on PL-1); with a ref: its files by class, its entities by feature with gates, the links read and the breaks it
closes; `--all` lifts the cap. `near <entity>` gains a `flight` move line (four pointers `⇡` and a count) before the
`read` line, `near <entity> flight` the whole list, `near <in-flight address>` the row `flight.json` `near{}` holds,
`near --in-flight` every in-flight entity by tier, core first, and `near A --to B` with no path adds "a path exists in
flight through `<ref>`" when a flight hop joins the two. `chain` prints `⇢` with the ref and basis on a break a branch
closes, `product` uses `⇢` in the chain line and adds "In flight: N branches; `<ref>` would close `<break>`", `why`
gains the `in-flight` rung, MAP.md the same one line under the chains, and `map_link` takes an in-flight address and
adds `&flight=<slug>`. `near.json` itself never changes. `embarch-atlas flight [--fw] [--json] [--quiet]` rewrites the
file, and the commit hooks run `flight --quiet` two seconds after the bump block; a fetch moves remote-tracking refs with
no hook, which is why every reader checks the key.

## The card (`card.py`, `crop.py`)

`embarch-atlas card <address> [--mark <address>…] [--json] [--svg-only] [--theme dark|light] [--note] [--for-atlas]`, also
`q card` and the MCP tool `card` (text only): one entity as a glance, the cheap answer to "how do I probe X". It reads
`graph.json` (kept in memory per file stamp), the board netlists and, when present, `flight.json` and
`boards/<label>/placement.json`. An address is any map address, an alias (the card says `was`), or a bare refdes. The
answer of `--json` is `schemas/card.schema.json`; `refs --json` lists `card` in `verbs` with `card_schema`, so a reader
knows the binary has it.

| Block | From | Rule |
|---|---|---|
| Head | the entity's row | label, kind, a title (a part's role sentence, a group's or feature's purpose tagged when drafted, a net's kind and size), the atlas id and commit, the stale reasons and each source plane's state |
| Why | `why{}` | the ladder top rung first, at most five lines, empty rungs dropped unless one is all there is; each with its provenance (`rule`, `proposed, llm-unverified`, an engineer class) and cite |
| Probing (a part, a net, an MCU pin) | the netlist, roles, group ports | the net (the part's role net, else its first signal net, else a marked one) and its kind; every other part pin on it with its role sentence or pin name (at most six, then a count); the MCU pin and peripheral it reaches, directly or through the group's ports (`via <group>`), with the pin's function and devicetree node; the nearest test point on a ground net of the same board, or a sentence that there is none; the three nearest parts on the same schematic sheet; quirk and limit records naming the net or the part, with cites |
| Side | `placement.json` | top or bottom and the three nearest parts on the same side in mm when a placement was read; else "not known: the atlas has read no board layout" |
| In flight, problems | `flight.json`, `problems[]` | lines with the in-flight tag; the first two problems marking the entity |
| Actions | | `open` (the UI fragment `#atlas?focus=&mark=&atlas=&note=`, each value percent-encoded), `board_entry` (the `boards/<label>/nets.md` or `parts.md` line naming it) |

Nothing in Probing is a runtime claim: it says what is wired and what the build binds. The text form stays under 250
tokens for a test point.

**The crop.** `--json` carries `svg`, one self-contained 320 × 200 picture of at most 16 kB, and `svg_view` (`scale`,
`x0`, `y0`, `ox`, `oy`, `tokens`): every position is a `graph.json` position (part centres, symbol pins and sides,
footprints) moved by that one scale and offset, so the crop computes no layout. What is in it is decided here: a part
with the other parts on its signal nets inside its group (at most 12, nearest first), the group outline and name, and
edge chips for the far ends its ports reach; a net with every part on it; a group with its members and ports; a
feature with its tile and the blocks in it; a peripheral or MCU pin with its block or point; a problem through the
first entity it marks. A closed list of tokens (`box`, `two-pin`, `tp-dot`, `net-label`, `stub`, `group-outline`,
`edge-chip`, `focus-ring`, `mark-ring`, `locator`, the whole floor as a small inset with a dot, `board-inset`, the board
outline with the part and its side once a placement was read) is drawn with `svg`, `g`, `rect`, `circle`, `line`,
`path` and `text` only, every string escaped, no script, link, external reference or event attribute. Each part group
carries `data-id` and its transform, which is how a test checks every position. Two palettes (`dark`, `light`) live
in `crop.py`. The command answers in about 0.2 s on a 160-part client atlas and 0.65 s on a 2,000-part synthetic board,
inside the first click's budget, so no card file is precomputed.

### The side of the board (`placement.py`)

The atlas reads no board layout, so "top or bottom" was not a fact it had. `[[boards]] placement` names the board's
pick-and-place export (the plain centroid file every EDA tool writes; an Altium-style CSV with metadata lines before
its header, a KiCad `.pos`, comma, semicolon or tab separated; units from the value, the column header or a `Unit =`
line, millimetres by default). `graph` (so `join`) reads it again whenever its hash moves, and
`embarch-atlas placement [--board <label> --file <csv>]` reads one by hand. It writes `boards/<label>/placement.json`:
per designator `{side, x_mm, y_mm, rot}`, the source file and hash, the bounding box, and `not_in_netlist[]` and
`not_placed[]`. A file with no layer column takes every part as top and says so. The card then prints "Side: bottom;
nearby on the board, same side: R1 (1.1 mm), …" and its crop gains the board inset; a designator in one file and not
the other is the mapcheck finding `placement-netlist-differ` at severity info (a fiducial has no net and is expected
there). With no placement file the check is "Not run" with its reason and the card says "not known".

## The flow file: what the firmware image holds (`flowread.py`, `flow.py`)

The chain of "The map contract" stops at the driver: a caller reaches a driver through an inline wrapper over the
driver's API table, so the disassembly shows an indirect call and no target. `flow.json` closes that gap from the
build's own ELF, by rule, with no source parsing and no LLM: every link it writes is `deterministic` and carries a
`basis` that names the evidence. Nothing in it says what the firmware does at run time; it says what the image
holds, and a path the image allows is not a path taken.

**Inputs, all read from the ELF.** `nm -l --defined-only -S` (functions and objects, each placed in a file and so a
module), `objdump -d` (direct calls with their addresses, literal-pool words, indirect-call counts), `readelf
--debug-dump=info` (structure layouts, the type of each object by address, and every inlined-call record: the
wrapper and the function it was inlined into), the allocated sections' bytes (device objects, API tables, init
entries, thread tables, state objects, bus and GATT tables), and the image's shell commands (`shell.json`, else read
from the ELF by `shellcmds`). `readelf` is the toolchain's, beside its `objdump`, else the host's (any GNU `readelf`
reads an ARM ELF). The DWARF parser streams the dump and keeps only types, subprograms, inlined records and
file-scope or wrapper-local variables: the small client atlas's 94 MB dump parses in about a second.

**The contract and its fixture.** `schemas/flow.schema.json` fixes the file. The fixture is an invented firmware for
the PL-1 logger, `tests/fixtures/pl1/fw/`: about 25 C files over a minimal stand-in for Zephyr's headers, laid out
as Zephyr 4.x lays its objects out (`struct device`, `init_entry` in `initlevel`, `_static_thread_data`, `smf_state`
behind a project wrapper macro, `k_msgq`, `k_sem`, `k_work`, `k_timer`, zbus channels and listeners, a GATT
service, shell tables, API objects in `<class>_driver_api_area`), with nine threads, the state machine `pl1_sm`
(five states) and a three-state connection table of the Bluetooth host (the SDK's own), two queues, one bus channel,
a GATT read handler that calls nothing, a driver reached only from a shell command and one reached by nothing, a
button driver with two devices whose interrupt reports input events (`self-driven`), and a factory-test module whose
shell command creates a soak thread and gives the semaphore a static drift-check thread waits on (both `bench-only`).
Every function of the firmware's own tree logs through a stand-in of
Zephyr's logging subsystem (`subsys/logging`) and every firmware thread reads the kernel uptime (`kernel/timeout.c`
over the SysTick driver in `drivers/timer`), as real firmware does, so the infrastructure rule is tested on the image
and not on a mock. `tests/pl1_image.py` compiles it with the Zephyr SDK's `arm-zephyr-eabi-gcc`
(`-Os -gdwarf-4`, paths mapped to `/pl1/fw` and `/pl1/zephyr`) and writes the dumps the parsers read
(`dumps/symbols.txt`, `disasm.txt`, `info.txt.gz`, `rodata.json`, `shell.json`), so the tests need no toolchain; a
test rebuilds the image and compares its symbols when the SDK is installed. `dt.json` and `kconfig.json` beside it
give the fixture's devicetree (ordinals matching the image's devices) and settings. `tests/pl1_image.py --flow` rewrites
the golden `fw/flow.json`, which `tests/test_flow.py` compares with what the code builds.

**Structures are read by their layout, not assumed.** Every offset (a device's `config` and `api`, a thread table's
`init_entry`, a work item's `handler`, a zbus observer's `callback` inside its anonymous union, a container's embedded
`smf_state`) comes from the DWARF type of the object at that address, with Zephyr 4.x's layout as the fallback when an
image has no debug information for it.

**Entry points** (`entries[]`, each `{id, kind, fn, module, static, created_in, detail, at}`). An entry's id is
`ent:<kind>:<stem>.<function>`, the stem being the function's source file's; when one function is the entry of the
same kind more than once (an init or an interrupt per device, a state function in two states, a handler for two
commands) every one of them takes `@<qualifier>` from what tells them apart (the device, the state, the command,
the object), so no id depends on where an entry sits in the image or in the list:

| Kind | Found from |
|---|---|
| `thread` | the static thread table between `__static_thread_data_list_start` and `_end`; and every function that calls a thread creator (`z_impl_k_thread_create`, `z_setup_new_thread`, `k_work_queue_start`) with the `k_thread` or `k_work_q` objects, stacks and function addresses it holds. A creator holding no thread object names its thread after the stack it holds, or that its callers or its driver's ROM config hold. The entry is the one function it holds, else the one whose name says thread, worker or loop. Priority: the table's, else `CONFIG_<NAME>_THREAD_PRIORITY` (or `_PRIO`) by name, else none |
| `init` | the `__init_*` objects of `initlevel`, the level from the `__init_<LEVEL>_start` symbols (an empty level takes no entry), the order from their addresses; a device's entry names its devicetree node, and its function falls back to the device's `ops.init` |
| `state` | every object whose type is `struct smf_state`, an array of it, or a struct (or array) embedding it, as a project's own wrapper macro makes. States of one array, of one container type, or bare states of one module are one machine; its name is the common prefix of their symbols less `state` or `container`, the state's name the rest. A container's other function pointers are extra roles. Transitions: a state function holding another state's address |
| `shell` | the image's shell commands, each subcommand's handler |
| `isr` | `_sw_isr_table`, spurious handlers aside |
| `callback` | GATT attributes' `read` and `write` (services from `bt_gatt_service_static`), zbus listeners (with the channels their observations name), and every other function pointer in an object of an iterable `*_area` section, API tables, state containers and the kinds above aside |
| `work`, `timer` | the handler or expiry function of a `k_work`, `k_work_delayable` or `k_timer` object; a function calling `k_work_init` or `k_timer_init` with one such object and one function address |

**API closure.** A device is a `__device_dts_ord_<N>` object: its name, config and API pointers, its node by ordinal.
The API structure's type comes from the DWARF type of the object the API pointer lands in (else its section
`<class>_driver_api_area`); each function-pointer member is a slot, implemented by the function its word points to,
and the device's driver is the module most slots land in. A **wrapper** is an inlined function with a local variable
or parameter typed as a pointer to an API structure, or whose name, `z_impl_` aside, is the API's class then a slot;
its slot is the one its source body calls through (when a source index is passed), else the one its name ends in.
Each inlined-call record of a wrapper is a call from the function it was inlined into; a call to a wrapper compiled
out of line counts the same, and a call from an out-of-line copy of a header function moves to that copy's callers.
**Which device**, in order: a device address in the caller; a device address inside a small object the caller holds
(a `gpio_dt_spec`, a constant pointer: its initial bytes); the caller's driver's ROM config holding one device that
implements the API; a string the caller passes to `device_get_binding` that is a device's name; the only device with
that API. Otherwise every implementing device is a candidate and the call is `scope: class`. `calls[]` holds one
record per caller, API and slot, with its sites, targets and basis.

**Kernel objects and flows.** `objects[]` are the objects typed (or placed in the iterable sections of) `k_msgq`,
`k_sem`, `k_queue`, `k_fifo`, `k_lifo`, `k_event`, `k_pipe`, `k_mutex`, `k_work`, `k_timer`, zbus channels and the
rest of the kernel's kinds. A function that holds an object's address and calls its kind's put-side primitive writes
it, the get side reads it (co-occurrence, said in the basis); zbus listeners read the channels they observe, in the
publisher's thread. `flows[]` pairs writers with readers (`msg`), and records a function holding another module's
function address as a `callback` registration.

**Reach.** A walk from every entry point over direct calls, API calls, function addresses held, zbus publication to
listeners, work submission to handlers, timer starts to expiry functions and thread creation to the entry. **A bounded
API call (scope `class`) and a function address held are not routes**: what only they reach is `possible`, never
`product`. Roots: a static thread, interrupts, table callbacks and state functions are `product`, shell commands
`bench`, init entries `init`; **a thread created at run time takes the class of the function that creates it**
(`product` when that function is reached from a product or init entry, or is the kernel's own; `bench` when only a
shell command reaches it; `possible` when no walk reaches it). Work items, timers and registered callbacks have no class
of their own and take their starter's, and an `init` crossing one of those deferred hops becomes `product`. A module's
class is `product`, else `bench-only`, else `init-only`, else `possible`, else `unreached`; a driver that no outside
entry reaches but whose own interrupt, work, timer, init or callback entry reaches a report function (input, sensor,
event, semaphore, queue, work submission, bus publication, a pin set) is `self-driven`, which raises no finding.
**A driver's own entries other than its shell commands do not count for its own class**: its interrupt, its thread
and its device init run whether or not anything uses it. `reach{}` also keeps up to four of the entries that reached
it and the indirect calls in it that no API record explains, those of the module's own class first. A device with
no API object takes its driver from its init function, so a driver that only pushes events still owns its devices.
A function address counts only when it is a sized function at a non-zero address, so no flow ends at the image's
first symbol.

**Infrastructure is not the path** (`flow.INFRA_MODULE`, `flow.INFRA_FN`, one closed list): logging, the shell's print
functions, `printk` and `cbprintf`, the kernel's clock reads and timer driver, assert and fatal handlers, and string and
memory helpers. A call into it is never a step, never a touch, never makes a state reach out or a handler call out, and
never ends a plane link or closes a hop; `stats.infra_calls` counts the calls skipped. `cover{<feature>}` gives each
feature the entries in its modules, the indirect calls in them no API record explains and their bounded API calls.

**Periods** are declared values, never measured ones: a devicetree property of an okay node whose name ends in a
unit (`-hz`, `-ms`, `-us`, `-s`), and a Kconfig symbol defined in the firmware's own tree whose name says period,
rate, interval or frequency and ends in a unit. A rate attaches to a thread, work or timer activity only when its name
holds `period`, `rate`, `interval` or `poll` (and not debounce, delay, timeout, startup, settle, residency or
switching), and it sits on the activity's own device: one its entry functions call by an exact API call or hold the
address of, or one its module drives; a symbol to the modules whose file stem it names. Every other rate stays in
`rates[]` as a binding-plane property. The map prints "declares 10 s", never "runs every 10 s".

**What a state starts** (`machines[].states[].starts[]`): from a state's entry and exit functions (and extra roles),
walking without entering other states' functions, an activity's entry function it reaches, or a write to an object
an activity's entry function waits on (`rule: reach`); failing both, an activity of thread, work or timer kind in a
module whose function it reaches with a verb in its name (`start`, `stop`, `enable`, `suspend` ..., `rule: verb`,
drawn dotted like any rule draft). `reaches_out` says whether any of its functions reaches a module outside the
machine's own.

**Who touches each register block** (`peripherals[]`). For every block `dt.json` `mmio` names (the SVD blocks whose
address a literal pool or a driver data object holds), and every block a computed address lands in, the functions that
touch it (by name, and those that reference its data objects), their modules and the modules owning those data objects,
the entry points whose walk reaches one of those functions, grouped by entry module, kind and class with the activities
among them, `computed` (functions found only at a computed address) and `with` (the other blocks those functions touch).
**Computed addresses** (`regaccess.py`): inside one function, in straight-line order, a register loaded from a literal or
built with `movw`/`movt` is followed through `add`, `sub` and `mov` with immediates to the loads and stores it addresses
(binary libraries reach a neighbour block at the base of another, minus 0x40000); branches and addresses passed in are not
followed, so a block it misses is not proven untouched. **A shared base** (two SVD peripherals at one address, the second
an `alternatePeripheral`) is resolved by offset: an access goes to the block whose register map (`dt.json` `blocks[].regs`,
the SVD's register and cluster offsets with their arrays) has that offset, and a literal-pool hit on the other is dropped
for a function whose accesses all resolve elsewhere. The map step's peripheral trace
("Peripherals as circuitry") reads it.

**The file and the chain.** `join` writes `atlases/<id>/flow.json` after the code model and before the rule pass,
rewritten whole, stamped with the ELF's hash; an atlas with no ELF has none (and a stale one is removed), and the
code plane says `not-read`. The rule pass then continues each group's chain past its driver, in `chain.json`, with
four more link kinds: `api` (from a driver to a module that calls it through an API, on a device the chain reached
or one the driver drives; one more level from that caller if it is a driver itself; a bounded call says "one of N
candidate devices"), `entry` (from the chain's module an activity's walk reaches, its own module first, to the
activity, marked when its reach is not `product`), `msg` (from such an activity to an activity whose entry function
reads an object it writes) and `callback` (a registration out of a chain module). These four never feed homes,
feature links, the story's hops or the reason `changes.json` gives for a moved home: `features.chain_targets`,
`derive_links`, the organizer's stage modules and `changes` read only the seven earlier kinds, so a shared ADC that
reaches two features' code moves no group.

**Not-done findings** run inside the mismatch report at severity `info`, from `flow.json` (and `features.json` for
the last two); they are per-atlas facts and are never written into an engineer-owned file:

| Class | Gap | Fires for |
|---|---|---|
| `driver-bench-only` | G13 | a firmware or Zephyr driver with a device in the image, reached from shell commands only |
| `state-starts-nothing` | G14 | a state of a machine in the firmware's own tree whose functions reach no module outside the machine's own (infrastructure excluded); a machine of the SDK raises nothing (on the code plane it is its subsystem's feature's count, never a warning), and one with no transition read carries `note: "transitions not read"` |
| `handler-calls-nothing` | G15 | a callback activity (a GATT handler, a bus listener) that reaches no other module |
| `driver-unreached` | G16 | a driver with a device in the image that no entry point outside it reaches |
| `api-ambiguous` | | an API call with several candidate devices |
| `object-no-reader`, `object-no-writer` | | a queue, semaphore, event or bus with one side missing |
| `activity-no-requirement` | | an activity with no requirement claim and a feature with none |
| `feature-no-activity` | | a feature (with its sub-features) that has a requirement and no activity in this build |

**Activities** (`activity.py`). An activity is one entry point of a module in the firmware's own tree, or a few the
rules merge: the functions of one state, every command under one shell root. Device init entries are mechanics, not
activities. Its rule-drafted id is `act:<slug>`: the thread's name for a thread, `<machine>-<state>` for a state,
`shell-<root>`, else the entry function. Its steps are what a walk from its entry functions reaches, at module grain
(at most six, then `+n`): the entry functions, each API call with its devices, each other module called (named by the
first of its called functions by name, and not when an API call already reaches it), each put or get on a queue,
semaphore, event or bus that crosses modules or lacks a side, each work submission and timer start; Zephyr subsystems
are a step and are not entered. **The steps are a set, never a sequence**: after the entries they are ordered by layer
(application, middleware, driver) and name, then the hand-offs by object, and `sinks` and `modules` follow that order,
so the order a compiler lays the code out in never shows (an `-O1` rebuild of the fixture gives the same lists as
`-Os`, and `calls[]` is sorted by caller for the same reason). It also carries its home feature (the feature linking the entry's
module), its thread (the thread's own; the system work queue for work submitted to it; the thread that runs the
state machine's module for a state; the shell's for a command; the publisher's for a bus listener), its sinks, the
states that start it, the features it touches, its reach, what its entry waits on and, when every writer of what it
waits on is bench-only, `gated: bench-only` (`unreached` when nothing writes it). **Its reach is the weakest of** its
roots' class (or its starters'), its gate (`start-not-traced` when nothing the image shows writes what it waits on) and,
when its entry sits in a driver, that driver's class, so a row never says more than its driver's card. The lookups
print a class in words that never say code runs (`flow.REACH_WORDS`): `product` is "reached from a product entry",
`bench-only` "reached from shell commands only", `possible` "possibly reached (only a bounded call or a held address
leads to it)". Its rule-written `name` is the humanised entry ("ph_sample thread",
"state LOGGING", "bench: charger"), at most 24 characters. The rules write a mechanical
sentence from these, `<trigger>: <steps>; declares <period>`, so the plane reads before any LLM step. The home
feature and the touches read the module links as every reader of the features does: `features.json` with this
atlas's rule-derived links from `chain.json` overlaid (`flow.feature_view`). `flow.json` is written before the rule
pass, so the map step places the activities again (`flow.place`) once it has written `chain.json`; two builds of
the same inputs give the same `flow.json`.

**Names are product claims, presence is per atlas** (amendment, RT-1). `features.json` holds, per feature,
`activities[]`: `{id, name, purpose, requirements[], cites[], status, prov, origin, drafted, confirmed}`, with the
schema's status and provenance pairing. Nothing about a build is stored there: `flow.json` lists `absent_claims`, the
claims whose activity this build does not have (a claim is present when its id or one of its `aliases` is built), and
the lookups say "not in this build". A claim follows its activity through a rename: when `changes.json` lists an
activity whose id changed while its entry functions did not, `activity follow` moves the claim to the new id and keeps
the old one in its `aliases` (the join never writes `features.json`); until then the lookup of the old id names the
new one and the command, and every reader finds a claim by its id or an alias. `activity worklist` writes
`activity-worklist.json` and `.md` at the atlas root: each activity not named by an engineer, with its rule-written short
name, trigger, what it reaches (a set ordered by layer, "in no stated order"), its sinks, its rule sentence, steps,
thread, period, states, code location, its feature's purpose and requirement records, and the task and answer shape (a
name of at most 24 characters and one sentence). `activity ingest <answer.json>` takes a name or purpose with at least
one cite (a code location or a document page) as `llm-unverified`, stored on the activity's feature (or the answer's
`feature`); it refuses a name over 24 characters, an id this build does not have, and an activity no feature links
unless `feature` is given; an engineer's claim is left as it is. A drafted name is printed with its tag by every
lookup and drawn with it by the tab (`graph.json` `activities[].prov`).
`declare-activity <act>` names (`--name`, `--purpose`), links (`--req`, `--unreq`), moves (`--feature`) or confirms
(`--confirm`, its proposed requirement links included) a claim; an edit makes a draft `engineer-confirmed`, a new
claim is `engineer-declared`. The rule pass never touches the claims, so a confirmed name survives every rebuild.

**Lookups on the flow** (`flowq.py`), each a `q` verb and an MCP tool, reading `flow.json` and `features.json` only;
a drafted name says "(proposed, `<prov>`)", an unnamed activity says "(rule sentence)", and every period says
"declares":

| Lookup | Takes | Answers |
|---|---|---|
| `activity` | an activity id, slug, claimed name, or a feature | its name and purpose, rule sentence, trigger and thread (priority, stack), declared period with its source, reach and bench gating, steps with each API call's module (bounded calls say so), sinks, the states that start it and by which rule, its feature and touches, its requirements (the claim's, else the feature's), code location, confirm command and map address. With no name: one line per activity under its feature, then the claims this build lacks |
| `threads` | nothing | the roster by priority: stack, declared period, home feature (else the origin), entry, the activities each runs; each state machine with the states that start nothing; the queues and buses that cross modules |
| `flow` | an activity, module, kernel object, thread or devicetree node; `--to` a second one | what the image links it to (API callers and targets, writers and readers, the thread that runs it) and its reach; with `--to`, the shortest path over those links, or the break |

`MAP.md` carries "What the firmware does" after the features table: one line per activity under its feature, its
period and its reach when not `product`, then the not-done counts. **The 5K budget's ladder** (`mapgen.SHRINK`): the
full file, then the two lists of untranslated and undocumented parts cut to 20, 10 and 0 entries, and last the compact
rung, where each feature's activities become one line of counts by kind and reach with their declared periods, and the
parts table's card column says `card` instead of repeating the document's path. The small client atlas needed the last
rung once the organizer's matrix and this section were both in (5,243 tokens with every part list cut, 4,474 compact).
On the compact rung the rule check is its counts per severity, the three rules with the most live errors and warnings
and the pointer to `drc`, and the hardware configuration counts each board's reworks and the proposed ones instead of
naming them: a client atlas at a later commit came out at 5,043 tokens on that rung while both still printed in full.
**A last rung leaves out whole sections** (`mapgen.LEAVE_OUT`), least useful first: other documents, the two part
lists, boards and interfaces, the hardware configuration, the rule check, what the firmware does, the parts with
documents, the product's purpose, then the features table, until the render fits; the head, `Files` and `MCU` always
stay. One line under the head names each section left out and where it is printed in full ("Left out for size: Rule
check — `embarch-atlas drc`; …"), and the join's log line says the same. The cap stays a cap; only the content gives
way, so a large firmware never fails the render. The same client atlas, rejoined with its violations ledger feeding
the first render, measured 5,036 tokens on the compact rung and 4,441 with the other documents left out.

The four gaps continue the question round's numbering (G1 to G12 are the organizer's). `dormant-has-driver` is not
built yet (it will read the tiers of `story.json`) and is listed under "Not run". G13 to G16 also raise questions in
the engineer's round, folded per feature and gap and ranked after G5, at most three a round (`questions.firmware_questions`,
`FW_CAP`), and the hop check reads `api`, `msg` and `callback` links under the strict hop rule (`organize.hop_blocked`):
both are described with the question round and the hop check above.

## The rule check and hardware configurations: the contract

One violation ledger over the existing detectors, judged per hardware configuration. The contract is fixed before the
code that fills it: `schemas/violations.schema.json`, `waivers.schema.json`, `rules.schema.json`, `hardware.schema.json`
(one `$defs` entry per file under `boards/`: `revs`, `reworks`, `variants`, `configs`, `units`, `hw_issues`),
`config.schema.json` (`index`, `overlay`) and `graph.json` schema 4. The invented fixture is `tests/pl1_hardware.py`:
PL-1 rev A and B, three reworks, a lite variant, two named configurations, a unit, three recorded issues, a waiver, the
primary's `violations.json` and one configuration served as a patch.

**Files.** `atlases/<id>/violations.json` is the primary's, the one every default read opens;
`atlases/<id>/config/<key12>/violations.json` and `overlay.json` are another computed configuration's, named in
`config/index.json`. `waivers.json` sits at the atlas root, per product, written only by `waive`.

**A violation** is `{id, rule, cls, variant, severity, state, key, subject[], entity, marks[], reads[], values{}, summary,
evidence[], settle, …}`. Severity is one of `error`, `warning`, `info`. **The key is `rule|variant|sorted subject`**:
the subject is the smallest set of addresses that identifies the fault (parts and pins; a net only by a declared name),
so a computed value, an ordinal, an auto-named net or a feature never moves a key. `marks[]` is what the map draws, and
is never part of the key.

**States.** `open`; `waived` (a waiver whose fingerprint, severity and build kind match); `lapsed` (a waiver no longer
matches: counted at full severity); **`fixed`** (a confirmed rework is on in this configuration, the subject was
evaluated and passed here, and the same key is raised on the configuration's base: the owner's word, distinct from
clean, open and waived, counted under its own heading on every report, marked on the map, never hidden; `fixed_by[]`
names the reworks, `fixed_kind` says `hardware-fault` or `build-dependency`); `would-fix` (a proposed rework previewed:
still counted); `not-evaluated` (raised on the base and the rule could not evaluate the subject here: counted at the
base severity); `excepted` and `exception-lapsed` (a declared exception, stored with what it covered). Clean is not a
state: it is the rule's `passed` count. A rule that could not run is a `not_run[]` row, never a pass.

**A configuration as a patch.** `overlay.json` patches each top-level section of the primary `graph.json`: a dict
section by key (`set`, `del`, `order`), a list whose items carry a unique `id` by id (`put`, `order`), any other changed
section whole (`replace`). `graphpatch.SECTION_KIND` lists every section with its kind, and a section it lacks raises:
applying the patch to the primary gives the configuration's graph byte for byte (`graphpatch.apply`).

**The registry (`rules.py`).** Every rule, built (the detectors of `mismatch.py`, `mapcheck.py`, `flow.py`,
`questions.py`, `codecheck.py`, `limits.py`, `fwcheck.py`, `measuredview.py` and the second look) or proposed (the two EE
evaluations', the configuration design's and this design's), is one row: `cls` (one of eight: `electrical`, `supply`,
`datasheet`, `dt-vs-hardware`, `firmware-coverage`, `firmware-vs-hardware`, `documentation`, `map`), `title` (the passing
condition), `needs`, `severity`, `designed` (the severity its design gives it, applied only when the severity gate has
judged it), `subject` kinds, `hw` (it reads the netlist or the BOM, so it is judged per configuration), `waivable`
(`second-look`, `doc-check-failing` and `periph-change-decided` are not), `measured`, `exceptions`, and for coverage rules
`reach_classes`: the ceiling it raises at for each of the seven flow reach classes, where `possible` and
`start-not-traced` are at most `info`. A built rule's severity is today's word migrated (`check`, `mis`, `warn`, `unv`
become `warning`, `pass` becomes a passed count): no default rises outside the severity gate. `Report.cand` and the
organizer's `_check` refuse an id the registry lacks. `version()` is the first 12 hex digits of a SHA-256 over the
table. `embarch-atlas rules [--class C] [--json]` prints the catalogue, with the translation checks of `doc check` (read
from `check.py`'s own table) and a section of what the atlas cannot check; `rules <id>` explains one rule.

**The ledger (`violation.py`).** `join` writes `violations.json` after the graph: every candidate of the mismatch
report (pins, devicetree, registers, limits, standards, measured, map coverage, flow coverage), every organizer check of
`organize.json`, the second-look problems of `graph.json`, and one `doc-check-failing` row per document whose records
fail their translation checks (a `warning` only when a failing record is one the atlas uses, the second-look queue's;
`info` otherwise). `Ledger.emit(rule, subject, summary, …)` is the one entry: it refuses an unregistered rule, migrates
the severity word, drops one level for a `pin-name` fallback, records the subject as evaluated, and merges a repeated key
(evidence joined, the higher severity kept). A detector key becomes a subject address by `subject_of`: a port is
`pin:<port>` in either spelling (`PA9`, `P0.09`), a board pad `pad:<board>:<ref>-<pin>`, a part `hw:<board>:<ref>`, an
address key stays, a register constant `const:`, an API call site `call:`; a feature subject is the feature's first id,
so a rename moves no key. Rows are ordered by severity, rule and key, and numbered `V1…` for one file only.
`evaluated` lists, per rule, the keys of the subjects it judged, passed or not: the pin checks record theirs. `not_run`
holds the report's not-run checks and every check that found nothing to compare. `mismatches.json`, `checks.md` and
`organize.json` keep their words for now: the `graph` verb rebuilds the map from `mismatches.json`, so they are rendered
from the ledger when the graph is (unit 24 of the build). A key never holds a feature: `problem_nodes` reads both port
spellings, so a Nordic atlas's problems carry their pin marks.

**Electrical rules on the schematic (`eerules.py`).** Run by the mismatch report, so they run on an atlas with no build.
They read a `roles.BoardView` per board (part kinds, values, BOM descriptions), the datasheet pin records first, the
schematic's pin name where a part has no document (`basis: pin-name`, one level lower), and `chain.json`'s supplies.
Test points and not-fitted parts are never drivers, sources, loads or pulls; a not-fitted connector is still a way off
the board; a connector's mate is followed. A pin the symbol calls NC, or whose symbol name contradicts its record, is
never judged by the record.

| Rule | Raises | Severity |
|---|---|---|
| `bom-part-mismatch` | one row per distinct (printed, ordered) pair of the netlist's `issues`, every refdes in its subject; a printed value or a string that contains the other is skipped. Every other `issues` line is a `netlist-issue` at `info`, so none is silent | error |
| `supply-pin-unpowered` | a supply input pin (a record of type supply or dir power, not a source, not ground) whose net holds no other fitted part | error; info when the record says it may float |
| `supply-pin-no-decoupling` | a supply input with a source and no fitted capacitor to ground on its net or across a ferrite, an inductor or a resistor of 1 Ω or less, **only** when a rule or figure record of the part names the pin and a capacitor | warning; info when the record states a condition |
| `power-input-through-resistor` | a part's power input (its only supply pin, or a sink) on a net every feed of which is a resistor of 100 Ω or more, with no inductor, diode, connector, fuse, source pin or power transistor; a supply the tree calls a divider counts no transistor as a feed. A record that names the pin and a resistor (the datasheet's own application circuit) passes it. One row per part | error from 1 kΩ, warning from 100 Ω |
| `input-undriven` | a: a logic input whose net has no output, MCU pin, connector or pull. b: its only way to a driver is a connector that mates with nothing in the product, and no pull (an internal pull by the record passes). Nets with an inductor and pins that are not logic (switch, boot, compensation, soft-start, feedback, reference, or a record of type analog or power, or one that may float) are skipped | a error, b warning |
| `diode-or-leakage` | each of two or more two-pin diodes sharing a cathode net whose reverse current (from the BOM description, or unknown on a Schottky) is 100 µA or more, and whose anode net's resistance to ground exceeds 0.3 V over that current; a rectifier (anode on an inductor) is skipped. The settle is a measurement | warning |
| `net-not-crossing-mate` | a named net (not ground, not a rail, not auto-named) on both boards of a mated pair, on no mated contact, driven on one side only | error |

**Computed comparisons on held records (`eecompute.py`).** Each computes a number from records the atlas already holds
and compares it with another source; an input that does not resolve is a not-run row.

| Rule | Computes and compares | Severity |
|---|---|---|
| `regulator-setpoint-vs-claim` | a regulator whose FB pin sits on a two-resistor divider with at most one injection branch: the output from the reference record (min, typ, max) and the resistors' tolerances (BOM, else the part number's tolerance letter, else 1 % said as assumed), released and with the control at its low and high rail (the MCU's supply named in its net). Variants: `table` (always, the computed table), `abs` / `rec` (worst case over a consumer's absolute or recommended supply maximum, the consumers followed across mated connectors), `claim` (a devicetree comment naming the regulator or its divider says a voltage more than 10 % off), `over-max` (a control state asks above the regulator's maximum output) | table info; abs error; rec, claim, over-max warning |
| `battery-chain` | the cell's records (a document with an mAh record) against the protector's variant row for the fitted part number (over- and under-voltage, charge and discharge trip as threshold over the sense resistor on its CS pin) and the charger node's properties | warning; error when the charger's set voltage or current itself exceeds the cell |
| `event-output-unrouted` | an interrupt, alert or data-ready output (pin name or record) on a net that reaches nothing else | info |
| `board-file-cites-stale` | a comment in the firmware repo's devicetree files citing a schematic PDF the inventory knows that is not the board's current one in `atlas.toml` | warning |
| `stale-driver-in-repo` | a repository-owned driver not built whose compatible names a part number no board fits, naming the built driver of the same role | info |
| `requirement-limit-vs-part-range` | a pressure in a requirement linked to a feature against the range row (for the fitted part number) of a part homed in that feature, after unit conversion | warning; info when the requirement's note declares its section history |
| `requirement-action-no-part` | a `shall` requirement naming an action (deflate, vent, release, isolate, cut power) whose feature holds no part whose description can perform it | warning |
| `part-without-part-number` | a fitted part with no part number and no value | info |
| `event-pin-cannot-interrupt` | on a Nordic SoC, a pin of a GPIO port whose controller has no `gpiote-instance` link in the devicetree (the SoC's own description of which ports can raise an edge event) that carries an interrupt-kind property (`irq-gpios`, `int-gpios`, a key's `gpios`) or a far-end event output. The capability is read from the devicetree, not from the datasheet's pin table, and says so | error when the build arms the interrupt, warning when it can only poll |
| `driver-variant-vs-fitted-part` | the compatible clause: an okay bus device whose compatible names a full part number (a family, three digits or more, no wildcard) of the same family as a fitted part that it does not match. The constants clause (range and transfer constants read from the build) is not built | warning |
| `supply-rail-vs-part-range` | each supply pin's rail (the computed worst case of a regulator, else the net name's voltage) against the part's supply records | error over absolute, warning over recommended; info from a net name |
| `rc-time-vs-requirement` (`eetime.py`) | a node with one resistor from a rail and capacitors to ground, received by a logic input with a VIH record: the window to the threshold over the tolerances (the BOM's, else 5 % and 20 % assumed) and the rail's range (its regulator's records, else 5 % around the net name's voltage), against a requirement with a duration linked to the feature homing the group of a part on the node (tied by the group, never by name); a ceramic of 4.7 µF or more is flagged as derating under bias. A resistor whose far side is not a rail is not handled (a not-run row) | warning when the requirement is outside twice the window; info otherwise, with the figure |
| `schematic-note-vs-fitted` (`eenote.py`) | a note in the schematic PDF that names a resistor and a value (`R12 = 220R`), or an LED's current sum (`(3.3 - 2) / 60 = 5mA`): the sum belongs to the LED whose pins it sits nearest on its page (the PDF's word boxes against `geometry.json`, inside 160 pt); a note that agrees within 5 % with one of that LED's series resistors (signal nets only) takes it, and a note left alone with a resistor left alone is compared with it, with both currents | warning |

**The supply tree and the enable cone (`eecone.py`).** `bus-no-onboard-source` reads the supply tree's own split: a
supply with `onboard: false` (only pass-through switches touch it, their other sides leave the board) that has consumers
and reaches the outside through a pass-through switch or two connectors is a `warning` ("this board cannot put energy on
it"); an engineer-declared power feed calling it a shared bus makes it an `error` that quotes the answer and asks for its
withdrawal. A single one-way input is no bus. `enable-path-power-domain` walks back from each sourced regulator's enable
pin through resistors, ferrites, inductors, diodes (a two-pin one from cathode to anode, a dual one to every other pin),
discrete transistors (to every other terminal) and logic parts (from an output to its inputs), across mated connectors,
to its origins: an MCU pin, an off-product connector (a not-fitted one included), a button, a rail, an IC output with no
input. It never walks through a rail or ground. Rule a (`error`): a path from an off-product connector or a button
crosses a logic part powered by the rail the regulator makes, so it cannot turn the rail on. Rule b (`warning`, worded
as a question): the cone holds an MCU pin and a path of two hops or more from the regulator's own input rail (or a
divider of it, from the supply tree's `fed_from`), so power-off cannot hold while the input is present.

**Recorded issues (`hwissues.py`).** `boards/hw_issues.json` (hardware.schema.json `hw_issues`) holds the issues an
engineer wrote down, drafted by an LLM agent from an exported issue and confirmed by the engineer; the atlas calls no
tracker. `issues ingest <file>` validates the answer file, refuses an issue whose subject names a part, pad or net the
netlist does not hold (by name, the rest kept), and never lets a draft overwrite an engineer's record. At each join an
issue is `caught` when a violation's subject meets its subject (or its linked keys), `not-electrical` for a mechanical,
silkscreen, layout or process kind, and otherwise `open`: an open one is an `issue-not-caught` row at `info`, "found by
an engineer, not by the atlas", the standing measure of the rule check. `violations.json` `issues[]` lists every state.

**Rule configuration (`ruleconfig.py`).** `[rules]` in `atlas.toml`: `fail_on` (the CLI's exit code: `error`,
`warning`, `never`), `hide_classes` (default `["map"]`), `[rules.severity]` (one rule everywhere: `error`, `warning`,
`info`, `off`), `[[rules.scope]]` (`rule`, `where` one address of kind `feat:`, `grp:`, `board:`, `hw:` (its pads
included), `net:`, `periph:`, `dt:` or `tier:`, `severity`, and a required `reason`), `[rules.params."<rule>"]` (the
parameters `ruleconfig.PARAMS` lists). An unknown rule or parameter, a scope with no reason or a malformed `where` is
refused with its line, written to `not_run[]` as rule `atlas.toml` and printed by `join`; nothing is applied from a
refused entry. **An `off` rule still runs**: its rows are not kept, and its count is `rules[].hidden` and
`counts.hidden`, printed as "1 rule off (14 hidden) by atlas.toml". A changed severity is the row's
`severity_reason`. `[[targets]] kind` (`bring-up`, the default, or `production`) is the build kind in the file's first
line.

**Firmware coverage on the ledger (`fwcover.py`).** `feature-no-code`: a product feature that homes a circuit group and
whose linked modules have no `product` reach in `flow.json` ("has hardware and no code in product reach", listing each
module's class). It is a `warning` for a `core` or `safety` feature in every build kind and an `error` in a production
build (the owner's own sentence, outside the severity gate); `info` otherwise, and at most `info` when a module's reach is
`possible` or `start-not-traced` ("not traced"). A coverage row takes its feature's tier; `driver-bench-only` moves one
level (to `warning`) for a core or safety feature's driver. The exceptions are read from the declarations and stored on
the row with what they covered: `dormant` (the story's tier), `elsewhere` (another target, or `declare-feature
--elsewhere WHAT --basis`, something outside this firmware), `bench-only` (`declare-feature --bench-only --basis`,
which never folds a core finding in a production build). A declaration keeps the feature's modules it covered; when they
change, the row reads `exception-lapsed` and counts. With no `flow.json` the rule is not run, never passed.
`driver-self-only` (info): a driver module whose reach is `self-driven` (run only from its own init or thread, called by
no other module), except the console, serial, input, logging, shell, clock, pinctrl and regulator subsystems and init or
shell helpers, whose output arrives by a callback or is not a function; the call graph does not follow callbacks or work
queues, so it stays at info. `requirement-no-activity` (info; warning for a safety requirement in a production build): a
requirement record marked firmware-relevant that says shall or must, linked to a feature none of whose activities (or
its children's) is in product reach; at info because a requirement the translation marks firmware-relevant may be met
by hardware. `safety-function-not-in-product` (warning; error in a production build): a module whose path names a
watchdog, an interlock, a protector, a cut-off or a fail-safe, in `bench-only` or `unreached` reach. The exceptions
apply to the first and the last as to `feature-no-code`.

**The report (`drc.py`).** `embarch-atlas drc [V<n>|key] [--atlas A] [--rule R] [--class C] [--severity S] [--entity ADDR]
[--new --base B] [--waived] [--fixed] [--all] [--json] [--fail-on error|warning|never]` reads `violations.json` and runs
nothing. The first line names the build, the hardware configuration and the build kind (and a newer revision when one
exists), the second is the not-a-measurement sentence; then the counts (errors, warnings, info, fixed by rework,
waived, lapsed, excepted, not evaluated, hidden by `atlas.toml`), new since a base, the rules that ran and the
configuration line. Errors, then warnings ordered by the feature's tier (core, safety, transport, interface, platform,
power, service, the rest), then `info` as counts per rule (rows with `--all` or `--severity info`); more than ten rows
of one rule collapse to one line, the count exact. The folds follow: fixed by rework ("the board as fabricated has
these"), waived, excepted, not evaluated; then not run. Classes in `hide_classes` (`map` by default) are named, not
listed. Exit code: 0 clean at `fail_on`, 1 violations at or above it, 2 refused (no file, a refused `atlas.toml`). The
MCP lookups `violations` and `rule` read the same rows; `why` ends with the violations naming the entity, each with its
rule, severity, state and waive command; `MAP.md` carries a short Rule check section, rendered again after the ledger
is written. When the join has a base atlas with a ledger, `changes.json` gains `violations[]`: each key new (`was`
null), cleared (`now` null), or whose state, severity or values moved, with both; the rows not in the base carry `new`,
and `counts.new` and `counts.cleared` count the live keys gained and lost. Not built: `mismatches.json`, `checks.md` and
`organize.json` rendered from the ledger (they keep their own words).

**The severity gate.** No default rises outside it. A rule's findings on the real atlases are judged real, exception,
wrong or unsure (unsure is left out of the count) in a local verdict file the owner can strike; a rule with five or more
judged findings is `measured`, and one under 8 real in 10 drops to `info`. A rule with fewer stays at its designed
severity and is marked `unmeasured` in the catalogue and the panel. `feature-no-code` on a core feature is outside the
gate. Lowering is never gated: a built rule whose designed severity is under its migrated word takes the designed one,
and a detector's generic `check` word follows the registry. The first gate (2026-12-07): 22 rules judged on two atlases,
47 findings, 37 judged, none wrong; two rules measured, the rest unmeasured; no rule dropped.

**Waivers (`waivers.py`).** `waivers.json` at the atlas root, per product, written only by `waive` and the MCP `waive`.
`waive <rule> <entity> --reason TEXT [--basis TEXT] [--when-requires RW..] [--when-revision REV..] [--when-variant VAR..]`
writes one waiver for the open (or lapsed) violation of that rule on that entity, with the severity and build kind it
was given at and a fingerprint of what it covered; `--list [--lapsed] [--unused]`, `--drop ID`, `--renew ID --reason`
(the reason is asked again on purpose). Refused: a rule that is not waivable, no reason, no such violation, a second
waiver for one key, and through MCP a waiver with no basis (an LLM agent relays, never decides). **What it covers is
wide until a rule declares its reads**: each subject part with its part number, value, fit and pin-to-net map, every net
one hop from it with its pins, a module's reach classes, a feature's links, else the violation's values. At every join
the waiver is applied after the comparison and the rule configuration: `waived` when the fingerprint matches; `lapsed`
(counted at full severity, with the reason and the fields that changed) when what it covered changed, when the
violation rose above the severity it was waived at, or when a bring-up waiver meets a production build. `waive --prune`
drops every waiver whose key no computed configuration raises (the primary and every `config/<key12>/violations.json`).
What a waiver covered also holds the violation's `values` (the numbers its rule read from records and the netlist),
never its wording, so a re-translation that rewords a record lapses nothing and a changed limit lapses it. Not built:
declared `reads[]` under the recording test.

**`graph.json` schema 4** adds, all optional so schema-3 readers and files stand: `build_kind`, `violations {counts,
config, judged_against, groups[], folds{fixed, waived, excepted, not_evaluated, built_for}, rows[]}`, `rules[]`,
`hardware {current, boards, reworks, variants, configs, units, issues, matrix}`, a footprint's `viol {error, warning,
info, fixed, waived}`, `map.marks[]` (the rework marks), and the lenses `violations`, `firmware-coverage`, `reworks` and
`fixed`.

**The tab's data (`graph4.py`).** Every join writes `graph.json` at schema 4: after the ledger, `graph4.upgrade` adds
the build kind; the panel (`violations`: the counts, the configuration and what it is judged against, the live rows
grouped by severity then rule with the collapsed mark past ten and the `measured` mark, the folds fixed, waived,
excepted, not evaluated and built for another configuration, and every row with its `focus` resolved to something the
map draws: the address itself, a pad's part, or the MCU for a port); `rules[]` for the rules the rows name; per footprint
`viol`, the live rows by severity plus the fixed and waived ones of every part it holds, its group and its feature; and
the lenses `violations`, `firmware-coverage` and `fixed` (off by default). An atlas with hardware configurations gets,
in every configuration's graph, the configuration bar `hardware` (the configuration drawn, with `built_for` the primary
when it is another; every board's revisions; every rework of the drawn revisions with `on`, its state, its operations
in words, what it touches, the keys it fixes and introduces across the computed configurations, and the confirm command
of a draft; the variants; every computed configuration with its patch file, and each named one not computed with its
build command; the units; the issues' states; the reworks-by-revision table and one row per configuration with its live
and fixed counts), the `reworks` lens (on when a rework is on) and `map.marks[]`, one per operation of every rework of
the drawn revision, `on`, `off` or `absorbed`, with the part it sits on and the world points to draw (a wire's two ends).
The configurations' graphs are upgraded before they are diffed, so each patch carries its own panel and bar. **The
firmware planes' fields join this same schema 4 additively** ("The firmware planes' contract" above): optional
properties beside these, each top-level list with its own `graphpatch.SECTION_KIND` entry; nothing here reads them.

## Hardware configurations

**Revisions (`boardfiles.py`).** The only module that knows where a board's files live. A board with one revision and no
`revs.json` keeps the flat `boards/<label>/`; its revision is `[[boards]] rev` (default `A`). `schematic <pdf> --board L
--rev B` declares a new revision: the flat files move once, untouched, into `boards/<label>/rev-<old>/`, `revs.json`
(hardware.schema.json `revs`) lists the revisions in order, and the engineer's `groups.json` and `pin_names.json` are
copied forward into `rev-<new>/`, so a confirmed group whose member differs there reads was -> now. `schematic` without
`--rev` re-extracts the latest revision. The per-board path helpers (`groupfile.path`, `netalias.path`,
`roles.roles_path`, `pinnames.overlay_path`) resolve through it, so an engineer verb writes into the revision's folder.

**Overlays (`overlay.py`) and the effective netlist (`hw.py`).** Six operations and a note, each with `expect`, the
state it was written against: `cut` (the `isolate` pins leave `net`; one pin with no `as` is left unconnected, several
form a net named `as` or auto-named after the first pin), `wire` (everything in `join` becomes one net named by `as`, the
first named net, else the first net; the others become aliases; a pin of an existing part the extractor did not list is
an unconnected pin), `fit` (a not-fitted part, or `new {mpn, value, pins}` with a refdes unique on the board), `dnp`,
`swap` (`mpn`, `value`, `pinmap`), `value` (`value`, `mpn`, `tolerance`, `voltage`, `power`). An operation whose
`expect` does not hold is skipped and listed, never applied on a guess; two overlays that set one field of one part warn
`overlay-conflict` and the later wins. Every changed part, pin and net carries `by: [<overlay id>]`, and every BOM row an
overlay touched carries `fit` (`fitted`, `not-fitted`, `replaced`); the rest read their `dni`. With nothing to apply the
base objects come back unchanged, byte for byte.

A configuration expression is `<board>@<rev>[+<rework>...]` per board, boards joined by `,` in label order, then
`/<variant>`, left out for the default variant; reworks are written in slug order (`main@A+chg-100ma+temp-adc/lite`).
`hw.resolve(ad, text, target)` takes an expression, a named configuration (`cfg:`), a unit (`unit:` or its hardware id)
or nothing (the target's `[[targets]] hardware`; with none, every board at its latest revision, refused with the choices
once the product declares more than one configuration). `hw.effective(ad, expr)` applies the variant's operations, then
each rework that is on in its record's order (`order`, then the id), whatever the expression's order; it refuses by name
a board, revision, rework or variant that does not exist, a rework of another revision, and a broken `requires`,
`excludes` or `supersedes`. A configuration holding a proposed rework is a `preview`. **The content key** is a SHA-256
over the connectivity and fit only: per board the parts as (ref, part number, value, not fitted) and the nets as pin
sets, so a re-extraction that changes sheets, pages, the method, issue lines or an auto-named net's name gives the same
key. `hw.materialise` writes the effective `netlist.json`, `bom.json` and `applied.json` to `cache/effective/<key12>/`.
`hw.base(expr)` is the same revision and variant with no rework; `hw.touched(rw)` its adds, removes, changes and nets;
`hw.matches(when, expr)` evaluates a waiver's `when {requires, excludes, revisions, variants}`. A confirmed rework holds
a fingerprint of what it touches in its base revision (per part its part number, value, fit and a hash of its pin-to-net
map; per net a hash of its pins); `hw.rework_status` reads `confirmed-base-changed`, with `changed[{target, field, was,
now}]`, when that differs.

**The verbs (`rework.py`).** Every route ends in one answer file and one verb. `rework ingest <file>` validates each
drafted rework (hardware.schema.json `reworks`), fills a draft's defaults (`proposed`, `llm-unverified` or
`deterministic`, `order` the day), refuses by name an operation whose ref, pin or net the base revision lacks or whose
`expect` fails and keeps the rest, refuses a claim on a rule that cannot be waived, and never lets a draft overwrite a
rework the engineer confirmed. `rework draft --from-diff A B --board L` and `--from-pdf FILE --board L [--rev A]
[--title-block-rev R]` turn a netlist difference (`boarddiff.diff_netlists`) into operations: a part only in A is a
`dnp`, one only in B a `fit` of a new part on the nets of A that share its pins, a changed fit a `fit` or `dnp`, a
changed value a `value` (with the part number when it moved too), a changed part number alone a `swap`, a pin on
another net a `cut` and a `wire`; they are grouped into one rework per home circuit group, `deterministic`, and
`--from-pdf` prints the question of a second PDF (a rework, a revision or a variant), recommending from the title
block. `declare-rework <id> [--confirm --basis TEXT [--date D] | --drop | --edit | --carry --to REV]` prints the card
first: the operations in words, what the rework fixes and introduces once a join has computed it, each claim as
"silences, not checked", the confirmed group purposes it makes stale, and the units that carry it; `--confirm` takes
the fingerprint and records the basis. `declare-variant <slug> --dnp B:REF.. [--fit B:REF..] [--default]` and
`declare-config <slug> --expr E` (confirmed reworks only) write `boards/variants.json` and `boards/configs.json`.

**The absorb check (`absorb.py`).** At every join, each rework is compared with every later revision of its board, per
operation: does its result already hold there (a value or part number in force, a part absent or not fitted, a cut's
pins sharing no net with the pins left behind, a wire's ends on one net, a part the rework fitted present as a fitted
part of the same value on the same nets whatever its refdes), and does its pre-state still hold? Nets are matched by
their pins, never their names. All results hold: `absorbed`; all pre-states: `still-needed`; a mix: `partly`; neither
for an operation: `differs` (the later revision fixed it another way, a question for the engineer); nothing it touched
is there: `gone`. The result is stored on the rework (`revisions.<rev> {state, evidence[{op, result, holds}], checked,
prov: deterministic}`) and the file is written only when a state changes. `declare-rework <id> --carry --to <rev>`
carries the needed operations into a new rework `<slug>-<rev>` of the later revision, with its fingerprint taken there,
and marks the original `carried` on that revision.

**Every consumer reads the effective netlist (`hwview.py`).** No reader changed: the join runs on a *view*, an
atlas-shaped folder (`cache/view/primary/`) whose `boards/<label>/netlist.json` and `bom.json` are the configuration's
effective files (copied byte for byte when no overlay applies) and whose every other entry is the atlas's own: links for
the primary, so the join's writes (`groups.json`, `roles.json`, `net_aliases.json`, `features.json`, `map_layout.json`)
land in the revision's folder or the atlas root as before, and copies for any other configuration, so nothing it writes
leaves its view; a file the join creates in the primary's view is copied back. `view.json` names the real atlas folder,
and the paths a stamp gives relative to it (the build's worktree and folder, the firmware repository, the sources) are
resolved against that (`common.real_ad`). An atlas that declares nothing (one revision per board, no rework, variant,
named configuration or unit) joins as before, with no view. One that does joins its target's `[[targets]] hardware`
(an expression, `cfg:` or `unit:`); with several configurations and no `hardware` the join stops and prints the choices.
An operation not applied is printed as `overlay-not-applied`. `inputs.json` records `hardware {expr, key, id, boards
{<label>: {rev, base_sha256, overlays [{id, fp}]}}, variant, applied, skipped, warnings}`, and `violations.json`'s
`config` is the configuration's id, expression and content key. **A not-fitted part is absent to every traversal**: the
pin trace and the supply walk already stop at one; the supply tree now also counts no not-fitted part as a consumer, so a
variant that does not fit the log flash takes its group off the rail. **Attribution**: a confirmed group's member whose
fingerprint differs because an overlay changed it carries `changed[{field, was, now, by}]` and does not flip the group;
only a difference no overlay explains reads `confirmed-members-changed`.

**The configuration driver (`configs.py`).** After the primary's join, `join` computes the **star**: the primary, its
base, every named configuration, every unit's, the primary with each confirmed rework of its revision switched (on to
off, off to on), the primary with each other variant, the base of each of these, and each revision bare. A proposed
rework is never in the star: its preview is computed on request. The set is deduplicated by expression and then by
content key, ordered primary, base, named, unit, switch, base, variant, revision, and capped at `[hardware]
max_configs` (24); the configurations past the cap are `violations.json` `skipped` and the `drc` report's first line.
Each other configuration is joined on its own view, with the primary's code model and flow file reused (the firmware
passes are not run again) and the reference-manual worklist and `MAP.md` skipped, into a scratch atlas folder seeded
with the primary's stamp, devicetree and flow. Its result is cached under `cache/config/<result key>/`, the key being a
SHA-256 of the content key, the rules version, the atlas's own code, the stamp, devicetree, in-use and flow files,
every engineer file the view reads and the documents' fingerprint, so a join that changed none of them recomputes no configuration. **The layout is
the primary's**: every address the primary draws keeps the primary's footprint and position in every configuration, a
part only a configuration has keeps its offset inside its group's box, and `map.moved` is `none`, so a switch moves
nothing. Each configuration is written as `atlases/<id>/config/<key12>/overlay.json`, a per-section patch of the
primary's `graph.json` (`graphpatch.diff`; applying it gives the configuration's graph byte for byte), and its
`violations.json`; `config/index.json` lists them with their id (`cfg:`, `unit:`, else the expression), base and why.
`embarch-atlas config [list]`, `config build <expr>..` (joins again with those configurations added, `why: asked`, a
proposed rework's preview included) and `config diff <a> <b>` (parts, values, fit, pin moves and violation keys).
**Measured cost** (2026-12-07): on the invented PL-1 (106 parts) 0.09 s a configuration; on a copy of a two-board client
atlas of 793 parts, 3.7 s a configuration (5 configurations beside the primary in 18.5 s, the whole join 27 s), against
the 2 s budget the design guessed; a second join with nothing changed takes 0.06 s a configuration from the cache. At
the cap of 24 the worst case is about 90 s. Not built: the finer cache layer that would let a firmware-only commit re-run
only the rules that read the image (today a changed devicetree or flow file recomputes every configuration).

**Violations across configurations (`violation.compare_all`, `violation.resolution`).** One pure comparison, called by
the driver for every computed configuration `c` with its base (the same revisions and variant, no rework), on the raw
findings. A key raised on the base and absent in `c` is **`fixed`** only when its subject was evaluated and passed in
`c` (the key, or a subject its rule recorded with no variant that the key's subject contains, is in `c`'s `evaluated`);
otherwise it is **`not-evaluated`**, counted at the base's severity, reading "not checked with rw:…: <the rule's not-run
reason>" (a swap to a part with no datasheet stays counted). A fixed row is copied from the base into `c`'s file with
`fixed_by` (the single switch whose configuration without it raises the key again; with none computed, every rework on
whose touched parts and nets meet the row's subject, marks or reads) and `fixed_kind`, **decided per finding**
(`violation.fixed_kind_of`): a finding that declares its `reads` is `build-dependency` when any read is a devicetree,
Kconfig, code or firmware-file address (`dt:`, `cfg:`, `code:`, `fw:`, `build:`, `kconfig:`, `act:`; `drc` prints "this
build needs rework R: on a board without it, …") and `hardware-fault` when it read only netlist, BOM, schematic and
document facts; a finding whose reads are not recorded keeps the per-rule answer (`build-dependency` when its rule needs
the devicetree, Kconfig, the image or the flow file), and `fixed_kind_basis` says which (`finding` or `rule`). The
regulator rule declares its reads per variant: the divider, the regulator, the consumer and the reference record for
the table, the consumer limits and the maximum output, plus the devicetree file for the claim. It is counted under its own heading (`counts.fixed`), listed in the report's FIXED BY
REWORK fold and never hidden. A key raised in `c` and not on its base carries `introduced_by`. A live row carries `fix`,
the confirmed reworks off in `c` whose single switch on makes it pass. In a preview (a configuration holding a proposed
rework) nothing is fixed: the row is `would-fix` with `would_fix_by` and still counts. A claim of a confirmed rework is a
waiver only where that rework is on ("declared resolved by rework R, not checked"); a waiver's `when` is evaluated by
`hw.matches` on the configuration. In a configuration other than the primary, every live row of a rule that reads the
firmware carries `built_for` (the primary's expression) and leaves that view's counts, listed as "Firmware built for …".
`judged_against.newer` names a later revision of any board the primary is not on, printed in the report's first line.
Recorded issues take a state per configuration: `fixed` (the revision is at or after `fixed_in`, or every linked rework
is absorbed there), `reworked` (a confirmed linked rework is on), `rework-available` (one exists and is off), else
`caught` or `open`; a `reworked` issue whose violation is still raised is a `rework-does-not-resolve` row. Two
reworks that are on and set one field of one part are an `overlay-conflict` row (the later wins), and an operation of a
rework that is on whose pre-state no longer holds is an `overlay-not-applied` row naming it. `in_configs`
lists the configurations where each key is live. Measured on the copy of the first client product with its earlier
schematic as revision A and the later one drafted as four reworks of A (`rework draft --from-pdf`; A with the four
gives exactly the later PDF's connectivity and fit): six findings of the earlier revision read fixed in the primary,
none not-evaluated.

**Lookups and `near` for configurations (`hwq.py`).** Every answer names the configuration it is for. In an atlas that
declares configurations, every `q` lookup and MCP tool reads the primary's view and opens with `config: <board> rev <r>
+ <reworks> · variant <v> · primary of <target>`; `--config <expr | cfg: | unit:>` on any `q` lookup answers it on that
configuration's view (its effective netlists, and its computed graph and violations when the join computed it; otherwise
the line says the map's answers are the primary's and prints `config build`). Lookups that write (`story_answer`,
`waive`) always use the atlas itself. New lookups, `q` verbs and MCP tools: `hardware [id]` (every computed
configuration with live and fixed counts, or one with its reworks' status and provenance, its counts and its
differences from the primary), `rework <id>` (the card, with what it fixes and introduces across the computed
configurations and its state per later revision), `unit <id>` (configuration and dated history, declared, never
measured) and `connected <a> <b> [--config C | --unit U]` (one net or not, the rework that made it so with its status
and provenance, the answer without the reworks, and the weakest provenance in the chain). A `near` row whose entity
differs in another computed configuration carries `varies [[who, what, ""]]` (who is the rework of a single-switch
configuration, else the configuration's id; what is the value, part number or fit that differs, or `absent`, `only
here`); `near.schema.json` row gains `varies`. `MAP.md` gains a "Hardware configuration" block of three lines
(the primary's `config:` line, one line counting the reworks on and off, the variants, the units and the boards with
several revisions, and the sentence that every answer is for the primary), only the `config:` line when `MAP.md` must
shrink to stay under its budget. Not built: rows for `rev:`, `rw:`, `var:`, `cfg:`, `unit:` and `issue:` addresses in
the neighbour table, and a `config` parameter on each MCP hardware tool (the MCP tools answer for the primary).

## Contract 3.0 (the fact store, atlas 1.0)

The spec and the build plan are in `../embarch-doc/embarch-atlas/`. This section is where their formats live in code.
`ontology.toml` stays, unchanged, for the 0.x atlas until the switch; nothing in the store reads it.

**Files.** `factstore/data/contract.toml` is the contract, as data: the kinds and their fields, `[predicates]`, `[formats]`, the four
bindings (`zephyr`, `nrf5`, `stm32cube`, `cmsis`). `store.py` reads, writes and checks a store. `vocab.py` says which claims exist and
refuses the others. `formats.py` checks and writes the files beside the stores. `schemas/factstore/` has one schema a file.

### Predicates

A claim is (subject, predicate, object). A row of `[predicates]` gives its domain, range, inverse and writers. A typed field states
it: `net = "p:on-net?"` on a pad is the claim (pad, on-net, net), and `p:refers-to:pin|node` takes less than the whole range.
`a:part|net` is an address that states nothing. The subject is the fact itself, or the fact its kind's `subject` field names (a call
fact speaks of the function that calls). A predicate no field states, such as `decouples`, is a `rel` fact. So is a claim of the list `links`
(`contains`, `implemented-by`, `meets`, `about`) held apart from the item whose field would state it: it is `proposed`, or an engineer's. `vocab.claims(fact)` lists
what a fact claims.

`Ledger.fact` drops a claim outside the vocabulary and logs it in the store's `refused.jsonl`; the whole fact goes when it cannot
stand without that field. `store.check` refuses a store that holds one, or a claim no listed reader of its plane may write.

**To add a predicate**: add its row; give a field the type `p:<name>`, or let its reader write `rel` facts; raise `version`; run
`tests/test_factstore_vocab.py`, which compares the list with the fields. No code names the list.

### The finding key

`<rule>|<configuration>|<addresses, sorted>`: the fewest addresses that name the fault. What a rule compares goes in its name:
`bom-vs-schematic:value|hwc:hull-a|part:hull:R7`. A net is named by its first pad, taken in the configuration the reworks start
from, so neither a rename nor a rework moves a key.

### A covered plane holds its facts

A reader counts the records a source held before it drops any, as `read` rows of `store.json`:
`{"kind":"pad","of":"board:hull","records":17}`. `of` is an image, a board, a chip or a source. The check fails when `records` is not 0
and the store holds no such fact, and when a `coverage` row has no count beside it. A source that truly holds none says 0 and
passes. A partial loss passes: the reader withholds the kind's coverage instead, and `import.json` says why. Statements (`assign`,
`regop`, `call`, `guard`) are counted and never covered. The check cannot judge a kind its reader does not count: derived kinds (`clk`,
`type`), and `use`, whose slots the frame check holds. `idiom` counts the macros its reader recognised, not those it missed.

### The readers

`Ledger.cover(kind, of, sources, records, left)` is the only claim that a kind is whole, and a lookup answers "there is none" on it. `left`
counts, by reason, what the reader saw and did not hold; any count withholds the claim and goes to `withheld` in `import.json`. That
file also holds `unhomed` (single things no fact could take) and `account` (what the hardware import held or left).

What each reader does not cover, always or when the build shows it:

| Reader | Not covered |
|---|---|
| `zephyr` | `unit` when a compiled file lies in no tree or module of the build; a device object with no devicetree node is a `dev` gap |
| `nrf5` | `const` (macros with arguments, the SDK's, enumerators); `sym` when a unit does not preprocess or a config macro lies outside the tree; `link` without a map |
| `stm32cube` | `unit` when a linked source lies outside the trees; `unit` and `sym` without compile commands; the regions in `link` without a map |
| `cmsis` | `const`, `remark` and `idiom` when something was left; `unit` and `sym` when a linked object has no source in the tree |

A `-D` with two values in one image is a gap. A Zephyr application that is not itself a module takes its files from the `fw` tree all the same.

**A freshness check** asks a binding once: `source_versions(sources, roots, request)` gives the version of every slice and tool, with
each file read once and an nRF5 image analysed once, under the make settings of the stored request. None means "cannot say".

**Emulated init code** (`cmsis`, `emulate.py`, needs `unicorn`). The image runs from reset to its main loop on a model of the registers, and
the last values fill the slots the source leaves open (`how: emulated-init`). A value is proposed as soon as one step was not modelled, and
its `basis` names the steps: a poll answered with a guess, a status register read, a write with the clock off or unknown, a reset, a stop
before the main loop. Interrupts are never delivered. The contract lists `emulated-init` as inferred only, so all are proposed until it
does not. `emulate: false` on the image switches it off; without `unicorn` the gaps say it did not run, so that store differs from one
made with it.

### The hardware import

`hwimport.py` reads a project's atlas files into facts. `Hardware.configs` is the manifest's `hardware` list and `Hardware.account` the
census; what no fact holds is in `import.json`.

**Configurations** (`hwconfigs.py`). `hwc:<target>` is every board at its latest revision with no rework. Beside it: one for each
earlier revision, each confirmed rework on its base revision with what it requires, each variant that is not the default, each named
configuration and unit, and the bare one under each of those. The target's `hardware` is the default when `atlas.toml` names one.
Each revision is drawn from its own files and cites its own schematic. An overlay is applied by `overlay.apply`, as the 0.x rule check
does, and only what comes out different is a second fact, scoped to its configurations, with the `rw` fact as its premise: that is what
lets a finding read `fixed`. A proposed rework, or one whose base changed since it was confirmed, is an `rw` fact with
`confirmed: false` and no configuration. An operation whose `expect` fails is not applied, and is listed.

**The engineer's files** (`hwproduct.py`). `groups.json` gives `grp`, `features.json` `feat`, `story.json` `ifc`, `mode` and its answers,
`hw_issues.json`, `power_feeds` and `answers.toml` notes. A proposed item is `proposed`, a confirmed one keeps the engineer's provenance
and basis. These files name no person, so the signer reads "engineer". A link weaker than its item, or one whose part changed since it was
confirmed, is a `rel` fact, `proposed`.

**What the rules read, from an atlas that holds it.** `bom.json` gives `bom` facts: the number and what the description states, `CAP CER 0.1UF`
being a value the sheet's own may differ from. It is a list drawn from the sheet, so a part it leaves out is no finding. A net is a `rail`
where a datasheet's supply pin takes from it or feeds it, `ground` where the ground pins of two parts are; a net two records disagree on
is neither. A rail has the voltage its name prints. A requirement has a `quantity` when its words give exactly one; whether that is a floor
or a ceiling is not read. A pin's `active` level is its record's, or the only one its description names.

**The list a board is ordered from** (`bomfile.py`, `hwbom.py`). `bomfile.py` reads each supplied `.xlsx`, `.xlsm` and `.csv` as it is, at each load.
The board's list is the one its `[[boards]]` entry names (`bom`, `bom_sheet`); else the only one that fits: half of its references are
drawn, it has half of the board's bought parts, and its part numbers are this board's. Of several, one that fits far better, or alone is
of the revision `atlas.toml` or `revs.json` declares, is taken; otherwise none is, and the gap `bom:<board>:file@ordered` holds the question. Only
the latest revision is looked for; an earlier one needs its own `bom`. A line gives one `bom:<board>:<ref>@ordered` a reference, beside the
`bom:<board>:<ref>` of the drawing's own part data. Its cite is the file, the sheet and the row; its value is what the description states, else the value
column, else the library reference. `note:<board>:bill` says which list was read and why, `bill.not-read` names the others, and `bill.row-<n>` a line whose
quantity is not its number of references, that states two values, or that was not taken at its word. `bom` is covered for the board when every
reference was read and the list has half of its bought parts.

**The notes on the sheets** (`sheetnotes.py`). Translating a board reads every sheet's visible text, by script. A note is a text that is not what the drawing prints of itself (a designator, value, part number, net, pin name or rating) and
has three words with six letters between them, or less where it gives a figure or an address or says what not to do. The title block is left out: a place along the edge or at the foot on the
right that most sheets of one size print at. It is kept as printed. `boards/<label>/sheet_notes.json` holds per page `notes` (`id`, `text`, `at`, `parts`, `nets`),
`pictures`, the count of pasted pictures, whose words nobody read, and `text`, whether the page has any. A picture on most sheets is a logo. `parts` are those the note names, and the chip of five pins or more
nearest its column of notes, inside 160 pt: a place on the page, no claim that the note is right or is of that chip. Each is a
`note:<board>:sheet.p<page>.<hash>` fact, `deterministic`, with `about`; `note` is covered for the board, so a sheet without one has none, unless a sheet has a picture or no
text, or a revision has no such file: then coverage is withheld, and `note:<board>:sheet.p<page>.unread` names the sheet. The module
is part of the translator's digest, so an atlas translated before it is translated again.

**What an engineer settled** (`settled.py`). The next store reads `engineer/answers.jsonl`, and for an answer to a draft the draft on
`worklist.jsonl`, with the answer's name, day and words as `basis`. A confirmed claim goes into the field that states it, before
anything is worked out from it; else it is a `rel` fact. A refused one is taken out of the facts that proposed it, and what rested on it goes too.
`represents` is for `devparts.py`; a confirmed bridge is checked against the whole store and joins it. A claim about the firmware, of another configuration
or of a fact that is gone is listed in `import.json` with why.

**`engineer-confirmed` is an engineer's word on what he was shown, nothing more:**

- **A confirmed claim signs its fact only when nothing else in it is a model's reading.** A net he gives a disputed pad settles the pad; one whose
  name a model read stays `proposed`, as does a limit when he confirmed only which part it is of.
- **`confirm` signs whole facts, at the values `relay answer` wrote down** (`values`). A fact that says something else since is not signed, and
  `import.json` lists it. A declarations file written by hand may leave `values` out for a board or a document, never for the firmware.
- **Of the firmware, only an inferred value.** An idiom is confirmed as one, with every value that follows from it. It holds in every later
  build that infers the same. A confirmed value may stand above its premises, which still say when it is stale.
- **An answer to a draft holds for the claim as drafted**: the draft's id is a hash of it, and a changed one is not taken.

**Which part a device is** (`devparts.py`, for every binding). `rep:<image>:<device>` states it, with what shows it as premises and no better
than the weakest of them. The compatible names the type, by its own number or its family's (`abc7xx`). Of several such parts the evidence
is the bus, whose chip pins reach the part's pads through series parts, mated contacts and switches with a `tpass` record; the address
its straps select (`straps.py`, which `address-vs-strap` uses too); its select pin; or a designator in the node's label or name. A part is
taken when bus and address both show it, or when one of them does and every other part is shown not to be it. A family's number alone never does.
Two devices never share a part, and a nested function is the part of its parent. Else the fact is a gap that names the parts left and what would settle it.
The only part of a type is the device whatever its bus and address say, so that the rules can say they differ.

**Circuit claims**, never from a net's, a pin's or a part's name:

| Predicate | Stated by |
|---|---|
| `powers` | a datasheet pin record of type `supply` with `flow: sink`; a standard-function answer's supply pin |
| `drives` | a pin record with `dir: out` or `flow: source`; an answer's output pin |
| `enables` | an answer's enable pin only: a datasheet pin record does not mark one |
| `pulls`, `decouples` | the role of a member of a confirmed group, when an engineer confirmed the role |
| `regulates`, `switches`, `level-shifts`, `interrupts` | nothing: no record says it (a `source` pin may be a regulator's or a switch's) |

A pin record is matched by number, for the declared package, and gives no claim when the schematic names the pad otherwise.
`roles.json` holds a rule's roles, some read off names, so it gives none.

**The account** (`hwaccount.py`) lists every record of the atlas's files again and sets each against the fact that holds it or the reason
none does. One with neither reads "nothing reads this record". Files derived from others (geometry, graph, per-commit atlases) hold none.

**A disputed pad** (`padlook.py`): the PDF's netlist and its drawing name different nets. It is `proposed` until an engineer confirms it, or a
second look read the net off the sheet: a frozen `cache/llm/sl-<key>.json` with `kind: "pad"`, `verdict: "confirmed"`, `value` the pad's net and `p` a page of
the part makes it `llm-verified`. The key covers the schematic's bytes, the pad, and the members of its nets, so a change of any lapses the
verdict. `second-look queue` asks for each such pad: the reader sees the page and the pin and is told neither net. The exact net name
confirms, another name is a conflict that leaves the pad `proposed`, and a name that differs in spelling alone settles nothing.

### Files beside the stores

Under `<fw>/embarch/atlas/`, one JSON row a line, except `printed`, one file a reply. `formats.write(root, name, row)` checks a row and
writes it; `formats.errors(name, row)` only checks. The rows below are shortened.

| Name | File | Example |
|---|---|---|
| `printed` | `session/printed/<id>.json` | `{"id":"pr-0123456789ab","tool":"net","state":"fs-…","printed":[{"a":"pad:top:U1:2","how":"row","prov":"deterministic","mark":"fresh","cites":[{"src":"src:doc:top","page":2}]}]}` |
| `ledger` | `session/ledger/<session>.jsonl` | `{"session":"s-1","agent":null,"record":{…a printed record…}}` |
| `worklist` | `worklist.jsonl` | `{"id":"dr-0123456789ab","claim":{"subject":"part:top:C4","predicate":"decouples","object":"net:top:VDD"},"cites":[…],"why":"…"}`, or `bridge` in place of `claim` |
| `answers` | `engineer/answers.jsonl` | `{"id":"a-1","kind":"draft","draft":"dr-0123456789ab","verdict":"confirmed","by":"Ada","on":"2031-05-06","text":"yes"}`; also `part`, `confirm`, `note`, `rework`. `draft` and `fact` take one id or a list |
| `corrections` | `engineer/corrections.jsonl` | `{"answer":"a-1","predicate":"on-net","fact":"pad:top:U1:2","was":"net:top:A","now":"net:top:B","prov":"llm-verified","on":"2031-05-06"}` |
| `waivers` | `engineer/waivers.jsonl` | `{"id":"w-1","finding":"<key>","verdict":"accepted","by":"Ada","on":"2031-05-06","text":"…","covers":{"part:top:R1\|*":"<sha256 of its value>"}}` |
| `refused` | `refused.jsonl`, and one in a store | `{"writer":"board","claim":{…},"reasons":["'admires' is not a predicate of the contract"]}` |

### The surface (`serve/`)

The server lists six lookups: `about`, `net`, `fw`, `code`, `search`, `findings`. `about` takes any address, so every fact the state holds
can be reached. `tools.py` holds what the agent reads on every turn, and `tests/test_serve_budget.py` holds its size: it may only shrink.
It leaves out what a reply says itself (`offset`, `image`, the forms of an address). The instructions say that a document's limit is no
answer to what one board does or measures: on every sample that was a wrong answer with a number, given where only a bench could tell.
`tests/test_serve_golden.py` compares the replies on synthetic stores with those of the variant that won the design search, and gives a
reason for each line that differs.

**A reply** is its rows, twelve a page; `absent:` lines; its walks and signal crossings; one end (`answered`, `in part: <the hop that
failed>`, `not covered`); and one footer line. An end that is not `answered` goes in the miss log.

**What many images have alike is one row** (`fold.py`), from four images in the state on, told on the row: `[same in all 13 images]`, `[same in img:a, img:b]`, or a count
whose images one line under the rows names. Alike means the same address but for the image, the same value, provenance and freshness. A pin or a peripheral whose
settings are all absent, or unread for one reason, is one row: `[also direction, drive, pull]`. Only a search counts rows of one name that
differ, from the third on: `[differs in 11 more]`. With up to three images each keeps its row, to be cited. `image` asks for one image's own rows. A row left out is not in the printed record.

**A search puts first** the fact named by the text, then one whose address holds it as a whole part (`fADC` in `ec.fADC.range1`), then the
rest. A pattern no net matches shows the pads whose names it matches, and ends `in part`.

**A walk** is a row of `serve/data/walks.toml`: a question, and the steps its answer may take, each a predicate or the inverse of one.
`walks.py` refuses a step the row does not name, and the line names the steps taken: `walk signal: a > b | by on-net, is-chip-pin`. A
hardware fact that starts no walk gets one line of its relations. The power walk takes roles from the claims `powers`, `regulates`,
`switches` and `enables`, never from a pin's name. With no such claim it says so, and goes no further than the nets the board states a
supply role or voltage for. From a circuit (`grp:`) it goes through the members that have a datasheet or a claim that powers them. A walk that went nowhere prints no line: the end gives its reason. To add a walk that is a plain path, add a row with `path`.

**A pad and its datasheet pin** are joined in one place, `pins.record_of`, for every lookup, walk and crossing. The names must agree, case
and the usual marks aside (`nCS`, `CS#`, `SDO` of `SDO/SA0`), and so must the number where the record gives one: the store holds no
package, so another number may be another pin's. A pad without a name goes by number only when the records number one package. The
datasheet's words are a row of their own, never part of the pad's row. A row that does carry text from other facts takes the weakest
provenance of all of them.

**An argument the lookup does not take** is refused in one line that names those it takes. **`unchecked:`** in the footer says how many
roots could not be compared and the two that most of the printed facts rest on; it is left out when none does.

**The printed record.** Nobody asks the agent for a label. The server writes what each reply printed to `session/printed/<id>.json` beside
the stores folder, and the id ends the footer, which is the reply's last line. A fact's own line is a `row`. An address a line only names
is a `hop`, with the weaker of its own provenance and the line's. When the record cannot be written, the footer says `no record` and the
reply still comes. Nothing removes old records.
`uncrossed` lists each part the reply stopped at because no record pairs the pad, with the net it stopped on, the nets one two-pad part
away, and the pads on them.

**The reply as an object.** `data.reply` makes one object of a lookup's `Answer`: `schemas/factstore/reply.schema.json`. The text is printed from
it (`answer.text`) and from nothing else, so what the Atlas tab draws is what the agent reads. `serve --data` sends the object as
`structuredContent` beside the text. Without the flag nothing of it is sent, since a client may hand it to the model. A reply sent as data
writes no printed record, its last line ends `no record`, and its misses go to `tab-misses.jsonl`: the blocking hook lets an agent read by
hand after its own misses, not the tab's. A refused call has no object. Sample replies are in `tests/fixtures/serve/reply-samples.json`;
`python tests/serve_samples.py` with `PYTHONPATH=src:tests` writes them again.

**An edge** is `[subject, relation, object]`. A walk keeps one for each step it takes, and sends those that lead to the hops it prints, the
others between the same addresses, and one at least for each step it names; a net of 300 pads sends no more than one of ten. The relation is
a predicate and the edge a claim of the store, but for two: `rests-on`, a fact and its premise, and `names`, a fact whose value holds the
other's name (an interrupt's handler, a peripheral's signal, a pad an import names as the MCU's pin). A walk marked `under` was put under an
answer that ran none: the text leaves its crossings and stops out, the object has them.

**`names --json`** lists `[address, [names], cite]`, one row a fact, from the table `about` resolves names with. A name stands at a fact only
where `about` finds that fact by it. It asks no lookup, so it logs no miss. It takes the working tree it is run in, or `--repo`.

`scripts/serve_size.py --atlas-dir <fw>/embarch/atlas` measures a store: bytes a reply, time a call, the server's memory, the names list. It prints numbers only.

### Firmware states (`states.py`)

`<fw>/embarch/atlas/states/<target>@<key>/` is the store of one target at one state. The key is `<commit12>`, or
`<commit12>+<8 hex>` for a tree with edits: a digest of every file that differs from the commit. The atlas's folder and build folders
are no part of a tree. `<target>@hardware` holds the boards and documents of a target nobody has built; its image says it is not built.

**Two ways, one result.** `load --build-dir` makes the store of a finished build of the EmbArch build tool. `states build <commit>`
builds a commit in a worktree of its own, then loads that folder the same way. Both write the same `store.json` and hashed files: the
identity leaves out the build folder, the flags the tool adds and the order of the rest. Addresses in the image are the same only where
the build is reproducible across folders. A dirty tree is loaded, never built. A load is refused when a file the build read, or an
edited one, changed after `started_at` (`finished_at` without it), or when the build is of no target in `atlas.toml`.

**What a build hands over.** `embarch-build.json` in its folder: `success`, `finished_at`, better also `started_at` and `target`. A
Zephyr folder says the rest itself. For the others the `[[targets]]` row of `atlas.toml` says it, or the record, which wins:
`binding` (they must agree); `toolchain`, the folder of the compiler (nrf5); `platform` with `name`, `version` and, for an SDK or HAL
outside the repository, `path`; and per binding

| `binding` | Fields | The build folder |
|---|---|---|
| `nrf5` | `dir` (of the Makefile), `make` (variables given on its command line), `target_name` | the `OUTPUT_DIRECTORY` |
| `stm32cube` | `configuration`, `ioc`, `project_paths`, `drives` | the configuration's, with its makefiles, ELF and map |
| `cmsis` | `configuration` | the same |

`states build` runs, for these three, the row's `build` command from the top of the commit's worktree and loads `outputs`; without both it
is refused. It is also refused for an STM32Cube target whose HAL lies outside the repository: that reader names files by where the two
folders lie, so the bytes would differ.

**The pick** (`serve/stores.py`), one store of each target, never two of one: the working tree's by content, so an edit committed after its build stays
covered; else the commit's; else the last of another edit at that commit; else not covered, naming the build that would load it, or why
the last load failed, and the last store loaded serves its hardware. Freshness is per fact. A store its check refuses ends not covered
with its first error; the pick does not go on to another state.

**Several targets at one state** are served together. A fact of the hardware is served once, from the store loaded last; firmware facts and
findings stand under their own image, so with no `image` argument a reply shows every image's, each row naming its own. `image` takes the
id, its bare name, or a target of one image; one the state does not hold is an error that lists those it does. A target held only at
another state, or whose store is refused, is named in the footer as not covered while the others answer. An image two stores both have is
served from the one loaded last. The hook judges by the boundary of each of these stores.

**Beside a store**: `loaded.json` (the build and tree it came from, `hardware`, the digest of the boards and documents it was made
from, and `old_boards`, the boards still an older translator's), and for Zephyr and nRF5 `build/`, the files of the build the freshness check
reads, since the next build writes over the folder. Neither is in the content hash.

**Beside the stores**: `.cache/` holds the index and freshness entries the next server starts from, and the verdict of the check under
the hash of the store's files and of the code that judges them, so a start hashes and does not check. An index built twice has the same bytes.
`failed.json` holds why the last load failed.

**Eviction**, after each load: the 8 stores loaded last stay, and any store a checkout of the repository answers from, and any with a
`signed.json`, which whoever signs a report that cites the store puts there. A load also removes the files under `session/` that nothing
wrote to for 30 days: what a reply printed is read by its own session only.

### Update (`renew.py`, `translate.py`)

`update` with no target is the one path that makes an atlas and keeps it current. It asks no LLM. In order: the inventory, the boards,
the documents, the SVD, the manual's outline and vote, connectors and groups, missing documents, the stores, then what is left.
A step that fails is named and the others go on. Nothing changed: nothing is written again.

**Boards.** `translator` in a netlist is a digest of the code that decides its content (`smartpdf.TRANSLATOR_CODE`) and of the PyMuPDF
version. Where it is not today's, `update` and every load translate the board again from the PDF with the netlist's sha256: the
declared one, the copy in `files/`, or any in the sources. With none, the netlist stays, and `update`, the load's `old_boards` and its log
say so. `update` also translates a declared board that has no netlist, or whose PDF changed. The line names the pads now on
another net, and the confirmed reworks and second looks that no longer hold. `pin_names.json`, `reworks.json`, `groups.json`, the answers
and the verdicts are never written; pin names are applied to the new netlist.

**Documents.** A new or changed file is prepped. The previous translation of the same document (its id, an older revision's, or the same
file name) moves to `superseded/`, and each record and section whose pages all have the same `content` comes back at the pages they
are on now, cites included. `carried.json` holds `from`, `kept`, `redo` (what rested on a changed page), `read` (the pages with no equal in
the old file) and `pages` (old to new). With nothing to read or redo the translation is frozen again at once. A document is
translated when its newest freeze names its file's sha256. A reference manual is not moved: its sections are kept by the
hash of their pages, in place, so a new revision whose running header changed is read again.

**Stores.** A held store whose `hardware` is not today's is loaded again from its build folder, if the folder and the tree are still
that state's; otherwise it is named, and its facts from what changed read stale. A target never built gets `<target>@hardware`.

**The report**, also in `update.json`: what changed; `read`, per document the pages, those viewed as images, tokens and why; the second
look's facts; questions for the engineer; `cost`, the seconds, and the pages and tokens still to read (o200k tokens of the text,
and 1500 for a page viewed as an image). A document no part of the boards uses is named and not listed for reading.

**Not seen**: a figure redrawn with the same words, number of paths and share of images.

### Who owns which file

Paths are under `src/embarch_atlas/`, unless they start with a top folder. A package edits its own files and their tests. A change to a
P1 file is a contract change and goes in alone.

| Package | Files |
|---|---|
| P1 contract | `factstore/{store,vocab,formats}.py`, `factstore/data/contract.toml`, `schemas/factstore/`, `cli.py`, `unbuilt.py`, `plugin/hooks/hooks.json`, `tests/factstore_fixture.py` |
| P2 hardware import | `bomfile.py`, `factstore/{hwimport,hwbom,hwconfigs,hwproduct,hwaccount,padlook,settled,bridges}.py`, `smartpdf.py`, `sheetnotes.py`, `geom.py`, `pinnames.py` |
| P3 readers | `factstore/readers/`, `factstore/{reader,ledger,emulate,devparts,straps}.py` |
| P4 firmware states | `states.py`, `load.py`, `build.py`, `serve/{stores,fresh,cache}.py` |
| P5 surface | the rest of `serve/` |
| P6 label | `label.py`, `labelhook.py` |
| P7 blocking hook | `steer.py`, `plugin/rules/` |
| P8 mismatch | `factstore/{rules,ordered,ordercheck,crosschecks,firmwarechecks,chipchecks,circuit,evaluation,probe,waivers}.py`, `factstore/data/severity.toml`, `serve/{findings,byhand}.py`, `waivers.py` (0.x), `relay.py` |
| P9 harness | `scripts/agenteval/`, `factstore/{score,routing}.py` |
| P11 build and update | `renew.py`, `translate.py`, `plugin/skills/{atlas-build,atlas-update,atlas-translate-docs}/` |

### Mismatch (`factstore/rules.py`, `crosschecks.py`, `firmwarechecks.py`)

A rule compares two cited facts, or one and an absence with its search, in one hardware configuration. `crosschecks.py` holds one function
a rule, each with its pair and what it needs; `circuit.py` holds what they share: a net's reach through series parts of up to 1 kΩ and
mated contacts, never through a rail; a pad's datasheet record; what is a supply (a claim, a role, a voltage, or a name that is one: `3V3`).

| Pair | Rules |
|---|---|
| design, schematic | `requirement-vs-part` (operating temperature), `feature-vs-fitted` |
| schematic, firmware | `pin-label-vs-net`, `pin-not-connected`, `signal-vs-pad`, `device-pin-vs-net`, `pull-vs-pull`, `bus-no-pull`, `address-vs-strap`, `active-level-vs-datasheet`, `output-vs-output`, `device-vs-fitted`, `clock-vs-crystal`, `supply-vs-inductor`, `firmware-vs-ordered`, `sampling-vs-source` |
| design, firmware | `feature-no-code`; a configured value against a standard is a bridge, since the store holds a standard as text |
| a side, its reference | `bus-speed-vs-limit`, `clock-vs-limit`, `register-vs-datasheet`, `rail-vs-limit`, `input-undriven`, `peripheral-clock-vs-limit`, `value-vs-step` |
| two of one side | `bom-vs-schematic`, `mate-vs-rail`, `use-vs-stated`, `supply-unconnected`, `ordered-leaves-open`, `comment-vs-level`, `placed-and-discarded` |

- **Silent when in doubt.** A value is outside a limit only when it is outside every row of it, since a row's mode or supply is not told
  apart. A variant that leaves a part out is a design, not a fault. A pin that reaches its part through something the store cannot cross
  is not run.
- **Not run, never passed**: a rule that judged nothing says what it needs; one whose fact is `proposed` or has no cite names the fact.
- **One fault, one row.** Evaluations of one rule and subject join, and a generic rule is silent where a bridge raises on two facts it read.
- **A `proposed` link** of a feature or a circuit speaks against a finding and never for one.
- **`fixed`** also when a confirmed rework left nothing to judge, as when it takes the part off.

- **A bus rate** is what the firmware's own clock settings give (`clockmath.py`): an SPI prescaler over the bus clock, an I2C timing register, an nRF
  `FREQUENCY` value. Each formula is a reference manual's; a family with none, or a term the code does not state, is a gap. The rate of an I2C timing register leaves out the
  line's own edges, so it counts as over a limit only by half. A device needs no link to a part: the part whose clock pad the bus's clock pin reaches is on the bus.
- **`clock-vs-crystal`**: a started oscillator with no crystal fitted, one of another frequency, one bypassed with a crystal on it, or a slow clock run from an RC
  with its crystal fitted. **`supply-vs-inductor`**: the chip's converter on without an inductor back to the chip, or that inductor fitted and the converter never on; and an
  inductor drawn from the converter to ground, whatever the firmware does.
- **`input-undriven`**: an input whose datasheet record asks for a level in every mode, on a pad with no tie and no pull, that no application drives.
- **Names in a header**: a constant that holds one port and pin, or a `<NAME>_PORT` and `<NAME>_PIN` pair, names a pin as a label does, once the firmware sets that pin
  up. It is read before a label that is only `proposed`. A pin number that may as well be a mask names nothing.
- **An ordered list** (`ordered.py`, `bom-vs-schematic:ordered-*`): value, part number, fitted, drawn and not ordered, ordered and not drawn. Parts that
  differ alike are one finding. Where a board has over 12, those of its resistors and capacitors are one, `bom-vs-schematic:ordered`, with the counts and what the two
  files say of their revisions; asking for it lists them. A chip, a connector or an inductor stands alone, unless over 24 of those differ: then all are one. Part numbers that differ in punctuation, or in an ending of up to four letters and digits that does not carry a number
  on, are one finding a board (`-mpn-form`): not taken as the same part, nor listed one by one. The sheet as drawn is compared, so a rework or a variant raises
  nothing, and a rework can fix one. A part that is `proposed` for its datasheet is stated by the drawing's own part data.
  Chips only the sheet has beside chips only the order has are one finding, `-other-chips`: two designs, not two slips of the order.
- **Who relied on a part the order leaves out** (`ordercheck.py`): `firmware-vs-ordered`, a pin set up for that part alone, or a device that represents it; `ordered-leaves-open`,
  a pad whose only tie to a rail it was. A pin with another use, a parked one, and a part a rework took off raise nothing.
- **Two terms for one thing** (`chipchecks.py`): `peripheral-clock-vs-limit`, the clock CubeMX gives a peripheral in use, through its prescaler, over the widest limit of the
  datasheet; `sampling-vs-source`, an ADC channel's sampling time against the resistors that feed the pin, by the datasheet's table (up to ten times over it is shown and not judged, since
  the table is for the fastest ADC clock); `value-vs-step`, a devicetree value that is no whole number of the register's steps; `comment-vs-level`, a comment that ends in the
  level the line does not write; `placed-and-discarded`, an object with a section of its own that the linker dropped; `supply-unconnected`, a supply pin that reaches only test points.
- **A part on a serial bus with no datasheet** is one `not-run` row a bus rule, beside the rates the firmware sets.
- **What could not be judged** keeps its two sides, and its reason ends with what they would give if the fact held.

**Waivers** (`factstore/waivers.py`): `relay waive` takes the finding's printed id or its key with `by`, `on` and `text`, and is refused without them. It
covers the hash of each fact under the finding, holds in one configuration, and reads `lapsed` with what changed. Its `verdict` is `accepted`, or `wrong` when the
engineer says the finding is false.

**Severity** is the share of a rule's findings that were right: cases caught in the scored run (`data/severity.toml`) and findings
accepted, against those judged wrong. From 0.9 `error`, from 0.5 `warning`, else `info`; under three judged, `unscored`. None is scored yet.

**What the page says beside its findings** (`serve/byhand.py`): a page with no finding is read as a review that found none. So it counts the rules that had nothing to
compare (`findings("not-run")` lists what each lacks), names the fitted chips no datasheet is held of and the hardware documents in the repository the atlas was never given, and says of a
thing with no finding that this is no pass, and what to read: the schematic pages it is drawn on that no note was read from, by file and page, and its
datasheet. The documents never given are named for a thing asked for too, since a review asks part by part. A finding's reason is printed whole: what to look
up and the values to hold it against stand at its end. `about` a chip says once, before its pads, that its datasheet or its sheet's notes are not held, and
prints the notes beside it. For a chip the page prints the notes beside it and then the others of its sheets, 10 in all, those that state a figure first: no rule
reads a note, so the reader holds its figures against the datasheet. It prints where a held document contradicts itself: a checked remark that says so or was read off two pages. The
board's own manual is printed on every page; a datasheet's with its part, those about a property the firmware sets first, and counted elsewhere.

**The lookup** prints a finding as a row: `finding:<8 hex>`, its two sides, a cite for each, the weakest provenance, the freshness of all
it rests on. Its row is in the printed record, and the addresses it names are hops. Configurations it stands alike in share a row.

**Relay** (`relay.py`): `relay draft|answer|waive '<row as JSON>'`, `relay open`, `relay rates`. A draft with no cite, a source or address the
store lacks, or a claim the store states already is refused; a refused claim is logged in `refused.jsonl`. An answer that changes a
part's field or a predicate's one value, or refuses a claim the store proposed, adds a correction. The rate of a predicate is its corrected
claims of those the newest store states. The next store reads the answers (`settled.py`). Whoever drafted a claim cannot settle it.

**What waits for the engineer** is `relay open`, one list: text for the agent, `--json` for the Atlas tab. It reads the newest store of each target. A
row's `answer` is what the verb takes, once `by`, `on` and `text` are added. What one answer can settle is one row, so sixteen pads on one renamed rail
are one row.

| Key | Holds |
|---|---|
| `drafts` | the drafts no answer names and no store states |
| `pads` | the disputed pads still `proposed`, by net and by why it is in doubt: `facts`, `says`, `net`, `why`, `cites` with the page |
| `values` | the inferred firmware values, by idiom or by the place in the source: `facts`, `says`, `why`, `cites` |
| `waivers` | the lapsed ones: `finding`, `key`, `since`, and the `waiver` with who and which words |
| `answers` | those no store holds: `left`, and `state` `waits for a build`, or `not taken` with `why` |

To put a pad on another net than the one it is held on, draft `on-net` with the sheet's page, then relay the answer to the draft. A waiver counts at once,
any other answer from the next load.

**Idle on a Zephyr project**, for want of a record that states the input: `clock-vs-limit` (the reader holds no clock tree), `use-vs-stated` (only
CubeMX states a value twice), `output-vs-output` but for the pins whose driver fixes the direction (`gpio-leds`, `gpio-keys`,
`regulator-fixed`, a controller's `cs-gpios`). A part whose datasheet is linked by the start of its number alone stays `proposed`, and so does every
finding on it, until `answers.toml` or a confirmed `is-a` draft says the document is its own.

### The label (`label.py`, `labelhook.py`)

The plugin runs `embarch-atlas label-hook` on two events. After an atlas call (`PostToolUse`), the hook takes the record's id from the
**last line** of the reply and copies `session/printed/<id>.json` into the session's ledger. At the end of a turn (`Stop`), it finds the
cites in the final message and shows one line, `atlas label: deterministic; stale: app/a.dts`. The line is the hook's `systemMessage`: the
engineer sees it, the agent does not, and it starts no turn.

- **The label** is the weakest provenance among the cited rows when every cite was printed and the rows say what the answer says, else
  `llm-unverified`. It is also
  `llm-unverified`, with the reason, when nothing is cited, a row has no provenance, or a record or a ledger line is missing or damaged.
- **The rows say it** (`support.py`). The hook keeps each printed row's value, the paths a reply joined and whether the reply was whole. Every
  number, name and word of the answer that is not a linking one must stand in a cited row; a yes stands for the question it answers. An
  absence needs a row that states it, or the whole list of a net with one part on it. A direction, a min, typ or max, a field named after a
  part and the image must be the row's own. What the question names must be in the cited rows, and a net or pin the answer gives joined to
  it. An answer of "unknown", one that calls a step inferred or unchecked, and one on a stale row are unverified. The line then reads
  `llm-unverified (the rows it cites: deterministic)` with the reason. The check is lexical: it errs to unverified, and it cannot see that
  the wrong name was taken from the right row.
- **A step of the answer's own.** An answer that cites two sides of a part the replies stopped at (`not crossed, no pairing record: U7`)
  paired the pads itself: its label is at most `proposed`, and the line names the part.
- **A hint at the pair.** Where the part's numbered pin names are two series over the same numbers (A1..A8 and B1..B8), the reply adds the pad
  of the same number: `by pin names alone, no record: U7 pad 3 (A3) is numbered as pad 8 (B3)`. It is no claim and no crossing: it joins no net
  and lifts no label.
- **A name on two boards.** The reply answers for one and says so on every page: `also: this is part:a:U1 only; the same name on another
  board: part:b:U1`.
- **A cite** is an address, a finding's printed id (`finding:0a1b2c3d`), a document's page or a line of a file (`src/lamp.c:12`), and must have been printed. A file named without a
  line is only mentioned. In an answer that is a JSON object, every entry of `cites` counts, also one that reads as nothing, and so do the
  addresses in its other strings. Each member of a list or a range (`R11..R14`, `p8-9,16`, `lamp.c:14-20`) must have been printed.
- **A document's name** may differ in case, punctuation, extension and folder, leave out its revision mark, or be shortened
  ("schematic p3"); it takes the weakest of the printed documents it fits. Two marks that differ are two documents. A page with words
  that name no document ("fast mode p7") is that page of any printed document; one with a name that fits none is not printed.
- **A page** behind several printed rows takes the weakest. A hop counts only where no row states its address.
- **Stale** follows the last reply that printed the address, so a build and a second lookup clear it.
- **Whose turn it is** is in `session/ledger/<session>.turns`, one row a call and one a turn's end, because a ledger row names no turn. A
  background subagent's calls carry the prompt that started it and its report comes in a later turn, so they count in the first turn
  that ends after it has finished. A turn without an atlas call shows nothing.
- **A resumed session** keeps its id, so its ledger. A forked one has a new id and starts with none.
- **An error** never reaches the engineer: the hook exits 0, and a turn with an atlas call reads `llm-unverified`.

A stored run has its label from `label.transcript(lines, atlas_dir)`, or None when its last turn made no atlas call. A reply without a
record is read back from its text, so runs stored before the records can be graded. The session file Claude Code keeps leaves out what
subagents did; the output of `--output-format stream-json` has it.

### The blocking hook (`steer.py`)

The plugin runs `embarch-atlas hand-read-hook` before every read, search, shell command, web fetch, edit and lookup. A call the atlas
answers is denied once, with the one lookup that answers it: `embarch-atlas: denied once; fw("CONFIG_X") answers this. A repeat passes.` The
same call again passes and is logged as an override. Same means the same command, URL or arguments, by the same agent.

| Denied | When |
|---|---|
| a schematic or datasheet PDF, read by hand or by script | a held fact cites it, and the file has the version the store read |
| any document fetched from the web | a held fact cites it, and the URL ends in its file's or its part's name |
| devicetree, `.conf` files, `.ioc` and init code, read or searched | the commit has a store, every file that states the fact is as built, and every name searched is held |
| the compiled devicetree, `.config` and the ELF | the file is the build the store was made from; disassembly passes |
| `relay answer` or `relay waive` with a row the command does not show | always; with the row in it, the engineer is asked |
| a firmware build or flash by hand | always, unless `EMBARCH_HAND_BUILD=1` is in the command, which is logged |

- **An engineer's answer is asked of him every time.** For `relay answer` and `relay waive` the hook returns `ask`, with a card: the verdict, who, when, the
  words, and what each id stands for in the newest stores. A row from a file, a variable or a script is denied, since he would not see it. Writing
  `engineer/*.jsonl` by hand asks too. This holds where the hook finds no atlas, and when it fails. A command hidden in a script file is not seen.
- **Init code** is C where at least one line in ten of what is read states a binding fact: `pins.h` is, a driver is not. A search of a
  folder counts only when its filter, or the folder, holds binding sources alone.
- **`Kconfig` files pass**: they define options, and the store holds the values only. `west build -t` with a report, menu or clean target passes too.
- **No lookup, no denial**: a source read that names nothing held passes. So does any file the session edited, and git history.
- **Code of the image** read before any lookup passes, with one line beside it, once a session and agent: the lookup that holds it. It names the
  symbol searched, else the function with most of what is searched, else the source; with several targets, the image whose sources are
  nearest. A header beside the sources, a file of the build and a copy of a build output count too, for a name the store holds. Claude Code
  puts the line (`additionalContext`) beside the result for the model; its stream does not show it.
- **After any lookup**, the same agent's reads pass for ten minutes (`after a lookup`). In the first paid run all 11 denials came after a
  lookup on the subject, and most were repeated by hand: they cost a turn and changed nothing.
- **After a miss** longer ago, the reads of its subject pass. A read that names no subject (a whole file) passes when the file or the document names
  the subject, or when the miss was the last lookup made and the file is of the kind it asked about. An older miss opens nothing else.
- **Builds by hand**: the two rule files in `plugin/rules/` hold the pattern and the words. The hook reads them itself; the plugin calls no other program's
  hook, because one that is missing would block every shell command. The suite's engine can read the same files. nRF5 SDK, STM32Cube and CMSIS builds are known by the `build`
  command of the target in `atlas.toml`. It needs an atlas folder, not a store. The flash rule does not name the override, because the
  suite's own bench rule refuses it.

**What it costs.** It loads no store; the card scans the newest ones by line. `boundary.json`, beside `store.json`, holds the verdict of the check, the files and documents with
their versions, and the names a call can be about. It is made once a store, in the background on the first call; `embarch-atlas boundary`
makes that of every target at once. Until then, and for a store the check refuses, calls pass. It is void when a file of the store or the check's code changes. On
70,000 facts it is about 1 MB, takes 3 s to make, and a decision takes 25 to 40 ms with Python's start.

**The session's file** `session/hook/<session>.jsonl` has a row an event: `lookup`, `edit`, `denied`, `override`, `after a lookup`, `after a miss`, `not held`
(a PDF no fact cites), `hint`, `denied build`, `hand build`, `asked`, `hidden answer`, `error`. `embarch-atlas bypass` counts them. An error lets the call through.

### The harness (`scripts/agenteval/`)

The gates are the spec's §5, kept as data in `gates.py`: `SPREAD` holds what counts as level per model for D1 and D3, `D2_CUT` the cut asked
of each model, `PAIRED_MIN` the 50 paired runs under which a gate only reports. How to run it is in `scripts/agenteval/README.md`.

- **D6 and D7** read `label.transcript` on the run's own stream and records (`runlabel.py`), so they measure the label the engineer sees.
  D7 leaves out a question whose key is of type `unknown`: the sources do not answer it, so there is nothing to cite. The key decides, never
  the answer, so a wrong "unknown" still counts.
- **The 1.0 arm** (`surface = "1.0"` in a config) runs one commit's server and plugin hooks as they are, from a checkout of its own. An arm of
  an older design runs its tagged commit the same way, so this tree keeps no switch for it.
- **Before a paid run** each store served must pass its check, be at the sample's commit and answer one lookup. `guard.py` then asks before
  every paid call: a stop in dollars that holds across restarts, and a stop on the login's weekly usage, which also stops when it cannot be read.
- **Stored runs** are graded again for free (`regrade.py`), each changed verdict and trusted label with its reason. `suspects.py` groups the
  wrong answers under a trusted label by question, to tell an atlas that misleads from an answer key to check.

## Not yet built (deliberately)

A native EDA adapter, geometry as a fallback (without anchor
words) and the vision rung of the schematic ladder (automatic crop and read: today the skill renders a symbol's
crop and reads it, and `declare-pin-name` records the result as `llm-unverified`), PRD → code trace links.

Reading a board part's package from the BOM's footprint string, or from `variant` records, to fill
`bindings.json` `packages`: the join already infers it from a netlist component's `footprint`/`package` text, the
schematic's pin names and the pin count (`Join.part_package_fitted`), but the netlist writers do not emit a footprint yet.

Anchoring the numbers inside a `fw_check` expression to the cited page: check N covers a requirement's `text`,
and an expression, like an invariant's, is not a numeric claim yet. A `fw_check` over the role a build chooses
against the sequences a standard makes normative for that role waits for records that say which (applicability).
