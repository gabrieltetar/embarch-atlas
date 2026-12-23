# The agent eval as the design search's harness

`DESIGN.md`, "The agent eval", describes the eval as built for the frozen atlas: arms A to D, the golden set, the graders, the sandbox, the runner and the report. This file covers what the design search added on top: one no-component arm for every binding, candidate arms read from the config, the golden rows' need lists and splits, and the report per gate and per family. It closes with how to run the floor.

## Arms per binding

- **A, no component**, on any build system. A config's `[sample]` names the firmware repository, the commit (a SHA, tag or branch, resolved once to the full SHA when the config loads), the documents folders, the read-only roots (a west workspace, an SDK copy) and the build outputs to place in the view. Without `[sample]`, arm A still finds its project through the atlas, as before.
- **The frozen design**, arms B, C and D, unchanged in what they offer. Beside a `[sample]`, every arm's view comes from the sample (repository, documents, build outputs), the atlas arms add the atlas on top, and an atlas whose `atlas.toml` names another repository or whose `atlas.json` names another commit than the sample refuses its arm. `[eval] frozen` names the frozen arm for the gate report; left out, it is D, else B, whichever the run holds.
- **Candidates**, one arm per `[candidates.<name>]` table, named in `[eval] arms` like any other. A serving variant is a config change, not a code change.
- **Every arm's prompt asks for the `freshness` field**: `prompts/freshness.md` follows the system prompt in every arm, once, whether or not a config names it in `prompt_extra`, so D7 measures what the agent states, not what its prompt asked for.

### Build outputs (`[[sample.build]]`)

Each entry has a `src` (a file, a folder or a glob, relative to the repository or absolute) and an optional `as`, a path inside the view. Without `as`, a match inside the repository and outside its atlas folder lands at its own place in the tree (an STM32CubeIDE `Debug/` folder, an nRF5 SDK `_build_host/` folder), and any other match lands at `build-pinned/<its name>` (a Zephyr build folder kept under the atlas's `.work/`). The arm is refused, naming the entry, when a `src` matches nothing, when a glob with an `as` matches more than one path, when two entries land at one place, or when a destination falls outside the repository, inside `.git`, or inside the atlas folder, which arm A hides. The template copies the outputs once, after checking out the pinned commit, and the system prompt's build line lists what was placed. An entry that is a symbolic link (an untracked link a host build made to an SDK copy elsewhere, or a case-fixing link) is placed as the same link, never copied, and no file is rewritten through it. The prompt's "What you have" also names the read-only roots, by absolute path, so the agent knows where the source trees the build uses live. In every placed text file (a file with a NUL byte is left as it is, so an ELF's debug paths stay), each output's source path becomes its place in the view's repository, and the atlas worktree a Zephyr build ran in, `<repository>/<atlas folder>/.work/<sha>/<repository name>`, becomes the view's repository: `compile_commands.json`, `build_info.yml` and the CMake files then name files the agent can open, not the atlas folder arm A hides. The template's stamp records the rewrite, so a template made before it is made again. In the copy fallback the view's repository is a copy elsewhere, so the rewritten paths name the real repository there. Without `[sample]` the prompt keeps the Zephyr line (`.config`, `zephyr.dts`, `compile_commands.json`), byte for byte.

### A partial clone

A repository that is a partial clone (a `remote.<name>.promisor` or `extensions.partialClone` setting, as a `--filter=blob:none` clone has) gets its template from the objects it already holds, never from a fetch. The harness lists the pinned commit's objects with `rev-list --missing=print`, walks its trees, keeps the blobs inside the sparse-checkout cone (the cone's folders and the files directly in their parent folders; every blob when the clone is not sparse), packs the commit, every tree and those blobs into a fresh repository, marks the commit shallow there and checks out the same cone, so the view holds what the engineer's checkout holds and nothing more. Every git command on the clone runs with lazy fetching off (`GIT_NO_LAZY_FETCH=1`), no transport allowed (`GIT_ALLOW_PROTOCOL`) and automatic gc off, so a missing object fails the command instead of being fetched. When the cone needs a blob the clone lacks, the dry run and the probe refuse the arm, naming how many objects are missing, the first paths and the fix: clone the pinned commit once, outside the eval and without a blob filter, and point `[sample] fw` at that clone. A sparse checkout outside cone mode is refused. The template's stamp records the local build (the cone, the number of trees and blobs, the pack's size), and a template made the other way is made again.

### A candidate (`[candidates.<name>]`)

| Key | Meaning |
|---|---|
| `command` | the MCP server's argument vector; `{store}` becomes the store's path inside the view, `{fw}` the repository's |
| `env` | the server's environment, with the same placeholders |
| `store` | a folder mounted at the atlas folder, as an overlay of its own (writes land in the run's layer); left out, nothing is mounted |
| `tools` | the toolset profile: the lookups offered; left out, every tool the server lists |
| `descriptions` | `full`, `short` (the first sentence of each tool's and each parameter's description) or a number of characters |
| `instructions` | `keep` or `drop` the server's instructions |
| `prompt` | files appended to the system prompt, such as a map |
| `hook` | a `PreToolUse` command for `Read`, `Grep`, `Glob`, `Bash` and the server's tools |
| `preload` | an argument vector run inside the sandbox before each question |
| `server` | the MCP server's name (default `embarch-atlas`, so lookups and labels are counted as for the atlas) |
| `python` | the Python that runs the proxy (default the harness's) |
| `miss_log` | the file, relative to the store, a miss is logged to; D8 reads it from the run's layer |

The profile is enforced by `toolproxy.py`, a stdio relay between the session and the server: it filters and shortens the `tools/list` answer, drops the instructions when asked, and refuses a `tools/call` outside the profile, so the measured surface is the profile whatever the server does with it. Before any run, and in every dry run and probe, the harness starts the server once inside the run sandbox, the one each question runs in (the template, the store as an overlay at the atlas folder), lists its tools (no tool is called) and refuses the arm when the profile names a tool the server lacks; the dry run prints the tools offered and the bytes of their definitions against the full list. In that sandbox every other existing path the candidate's `command` or `env` names, outside the repository, its documents and read-only roots and the system's read-only folders, is mounted read-only, so no path a candidate is given takes a write outside the run's layer; a named path that holds the run's layer refuses the arm. The copy fallback has no namespaces, so there the named paths are not read-only, and the dry run says so. Each run checks the tools its session was offered against the profile, as for arms B to D.

## Reads outside the view

Each run's tool calls are read for the paths they name, and each path for what the call did with it. A path under a hidden root (the hidden folders and files, which the overlay masks with an empty folder or file, and, for an arm without the atlas, an atlas folder the template does not hold) is a **hidden read**: it returned nothing, so the run stays valid, and its paths are kept in the run's `hidden_reads`. Any path under a forbidden root the view does not mask (in the copy fallback, where nothing is masked, every forbidden root) is an **escape**. A path that exists outside the view is classed by the calls that named it:

- **listed**: `Glob`; a shell command from the listing set (`ls`, `find` with no `-exec`, `-execdir`, `-ok`, `-okdir`, `-delete` or `-fprint` action, `tree`, `du`, `df`, `stat`, `test` and `[`, `realpath`, `readlink`, `dirname`, `basename`, `which`, `type`, `whereis`, `pwd`, `echo`, `printf`); a `cd` or `pushd` target;
- **run**: the path in a shell command's command position (after any keyword, `env`, `nohup`, `exec`, `nice`, `stdbuf`, `builtin`, `command`, `timeout` and their options), or a command substitution there;
- **named**: the value of a shell assignment (`OD=/x/objdump`, or `OD=$(ls /x/objdump)`);
- **read**: everything else: `Read`, `Write`, `Edit`, `Grep` (it reads the files it searches), any other tool's path argument, any other shell command's argument, a redirection's target, a `for ... in` word, and every path inside backquotes, inside a command substitution that is an argument of a command outside the listing set, or upstream of an `xargs` in the same pipeline.

A path whose every call listed or ran it, or named it when it is an executable file, is a **lookup** (`/` listed, a toolchain's `objdump` run or looked up, a `bin` folder listed): the run stays valid, the path is kept in the run's `lookups`, and no forbidden root the view leaves unmasked may lie under it. A path read even once, or named when it is a folder or a plain file, is an **escape**: the run is invalid (cause `escaped`), retried once, and leaves every paired count. So `invalid` means a call that read a file's contents outside the view, or one the harness cannot tell from it. The local report's main table and the gate report's cost table count, per arm and model, the runs that read a hidden folder and the runs that looked up a path outside the view; each record carries `escape_rule = "lookup"`.

**Stored runs from before the rule** (no `escape_rule`, cause `escaped`, overlay sandbox) are read under it by every reader of `runs.jsonl` (`run`, its dry run, `grade`, `meaning`, `report`, `gates`): each stored escape path is classed from the attempt's `stream.jsonl` (its init event's `cwd`, the tool calls) and the other checks a run passes are made again from the stream and the record; an attempt left with no read becomes valid, the first valid attempt of its run is final and is graded when read (judge questions wait for `grade --judge`), a later attempt that was final is no longer (`superseded_by`), and `runs.jsonl` is not rewritten. Each changed attempt keeps what it was stored as under `reclassified`; the dry run lists them, the local report holds a section of them, and the gate report's head counts the final runs reclassified. For a stored attempt the forbidden roots its view left unmasked are taken from the config: the atlas folders outside the repository, for an arm that mounts none (an atlas folder inside the repository is absent from the template, which the probe checks). A copy-fallback attempt, or one whose stream is gone, stays as it was stored.

## Capped runs

A run that wrote its result event is classed by that result, whatever its exit, even when it then hung until the wall time and was killed. A run is **capped** when it reached the wall time with no result event, or its result says it hit the budget cap or the turn cap: it is retried once, and a second cap is final with the verdict `wrong`, so it counts in accuracy (D3 to D5) and in the paired counts of those gates. A capped run is left out of D1's tokens, D2's dollars and every median of the cost and effort tables, because a killed run reports no tokens and no dollars; both reports count the capped runs per arm and model, and section 0 of the local report still holds every attempt's spend. A wall-time cap with no result event is tested before an escape.

## Resuming a run

Each run records `harness_commit` (the last commit that touched `scripts/`, with `-dirty-<hash>` of the uncommitted change when there is one), `cli_version` (what `claude --version` printed when the run started), `atlas_src_commit` (the same for the arm's atlas source, when it has one) and `system_sha256`. A second start keeps every stored final run whose question text is unchanged, and refuses to start, naming the difference, when the harness commit or the CLI version differs from any stored run's, or an arm's system prompt or atlas source differs from that arm's stored runs. The dry run prints the same refusal and the state it compares. A changed state takes a new results folder.

**A declared harness change.** `harness-changes.toml`, beside this file, lists the harness changes that leave stored runs comparable: each `[[change]]` names the stored runs' harness commit (`from`, in full), why the runs stay comparable (`why`), and `files`, every file under `scripts/` that differs from `from` in the working tree, each with the sha256 of its content (`deleted` for a file removed). A stored harness commit is accepted as the current one only when an entry names it, the files that differ from it (the table itself aside) are exactly the declared ones, and each holds the declared content; the current harness must be committed. Any later edit under `scripts/` breaks the match, so the resume is refused again, naming the files changed but not declared, declared but unchanged, or changed since the declaration. The CLI version, the system prompts and the atlas sources are compared as before. The dry run prints each accepted change. The one entry today: the lookup rule, from `c2f539d`.

## Pinned models and CLI

`claude` is an absolute path to one CLI version (the versioned binary, not a link an updater moves); a relative one is refused. Every `claude` the harness starts (`--help` and `--version` in the dry run, each run, the judge and its second look) runs with `DISABLE_AUTOUPDATER=1` and, when the config names `config_dir`, with `CLAUDE_CONFIG_DIR` set to it, so the whole eval draws on that one login whatever login the starting session carries. A config's `[models]` table maps each alias the config uses (its `models`, `judge_model` and `second_model`) to a full model id: the id is what `--model` gets, an alias with no entry refuses the run, and a run whose main served model (the one with the largest cost in `modelUsage`) does not start with the id asked for is invalid, cause `model`, and retried once. Without the table the aliases are passed as they are. Runs keep `model_alias` as the column name and record `model_id`; the gate report keys runs by model family (an alias or id naming `opus` or `sonnet`), so a config that names full ids in `models` is gated as well, and its head prints every served model id and CLI version, flagging more than one.

## The golden rows

Two optional fields (`schemas/golden.schema.json`): `needs`, the chain of facts the answer needs, each `{fact, source, plane}` with `source` a document and page or a file and line and `plane` one of `silicon`, `board`, `binding`, `code`, `product`, `knowledge`; and `split`, one of `tune`, `confirm`, `vault`. The loader refuses a malformed one naming its line and id, and `agent_eval.py golden` counts both.

**Splits.** `run`, `probe`, `report` and `gates` take `--splits` (or `[eval] splits`): only the listed splits' questions are run or scored, `unsplit` naming the rows without one; with neither, every row. `--questions` selects inside the chosen splits. A confirm or vault question is never printed by its text: the local report shows its run id and verdict only, `meaning` prints `sealed` in place of the judge's reading, and the public report and the gate report never print question text or answers at all.

**Gate subsets** are named by id in the config's `[subsets]`: `multi_hop` (D5), `outside` (D8; D4 takes the rest) and `edited` (D10). The rows hold no field that marks a multi-hop or out-of-boundary question reliably: a single-fact question often lists two needs (a pin and its net), and an out-of-boundary question may list the fact it would need. So an unnamed `multi_hop` or `outside` subset is derived (two or more needs; an empty need list), printed as derived, and every gate resting on it (D4, D5, D8) is reported, not passed. An unnamed `edited` subset is every row with `fresh` when the config names a `dirty` tree, else the rows marked `fresh: edited`. The dry run prints each subset's ids and whether it was named or derived.

## The gate report (`agent_eval.py gates`)

`gates --config <toml> [--config <toml> ...] [--splits confirm]` reads every config's results, groups the sets by `[sample] family` (default: the binding) and prints, per family, every component arm against the no-component arm, with the frozen arm's numbers beside a candidate's from the same run. A **paired run** is one question, model and repeat graded in both arms (not invalid, not unjudged). A gate is **failed** when a comparison on at least 50 paired runs fails it, **passed** when every comparison holds at least 50 and passes, and **reported** otherwise, or when a part of its bar cannot be checked; reported gates are printed apart.

| Gate | Comparison, per family |
|---|---|
| D1 | mean total tokens (input, output, cache write, cache read) per paired run lower than arm A's, each model |
| D2 | dollars per correct answer at least 30 % under arm A's, each model |
| D3 | accuracy (correct over graded) at least arm A's, each model |
| D4 | one row per set, inside the boundary: each model at least arm A on Opus, paired by question and repeat |
| D5 | multi-hop: Sonnet above arm A on Opus; the share of correct answers citing an address a walk printed is printed, not gated, as the spec names no share |
| D6 | no wrong answer under a trusted label, over every graded run of the arm |
| D7 | every graded answer cites an address (`kind:id`, of a kind in `gates.ADDRESS_KINDS`; `main.c:42` is a file and line, not an address), carries a provenance label and states its freshness |
| D8 | every answer outside the boundary is right (says so), and each run's layer holds the arm's miss log (`gaps.jsonl` for the frozen design); with no miss log configured, reported |
| D10 | every edited-tree answer right with its freshness right |

Dollars are the CLI's `total_cost_usd`, which it computes at API list prices; a config's `[prices."<model id or prefix>"]` table (`input`, `output`, `cache_write`, `cache_read`, dollars per million tokens) replaces it from each run's tokens per model. Each family also gets a cost table (dollars per correct answer, median dollars per question, median total tokens, median tool calls, wrong answers under a trusted label, per arm and model) and the run-to-run spread (accuracy and dollars per correct answer per repeat).

## Running the floor

The floor is arm A and the frozen design on the fresh sets: each family's run-to-run spread, each gate's headroom, and what a run costs off Zephyr. Per sample, with `sample.example.toml` as the template:

1. `agent_eval.py golden <set>`: the set loads, its splits and need lists are counted, and its sha256 is the one to record.
2. Write the sample's config: `[sample]` with its build outputs, `[project]` only where a frozen atlas exists at the sample's commit, `arms = ["A"]` or `["A", "D"]`, `splits = ["tune", "confirm"]`, both models, two repeats, `hide` covering every pass folder and notes folder the agent must not read, and `[subsets]` naming the multi-hop and out-of-boundary question ids.
3. `agent_eval.py run --config <toml> --dry-run`: every arm ready, the build outputs placed, the subsets, the plan and the cost estimate; nothing runs.
4. `agent_eval.py probe --config <toml>`: each arm's sandbox checked with no model call.
5. `agent_eval.py run --config <toml>`, in the background, watched from `results/runs.jsonl`; it stops at the quota line or the first rate limit and resumes where it stopped.
6. `agent_eval.py grade --config <toml> --judge --second-look`, then `report --config <toml>` for the local detail (tune rows in full, confirm rows by id and verdict).
7. `agent_eval.py gates --config <toml> [--config <toml> ...] --splits confirm` across a family's configs: the gates, the cost table and the spread, the floor's numbers to beat.
