# The agent eval as the design search's harness

`DESIGN.md`, "The agent eval", describes the eval as built for the frozen atlas: arms A to D, the golden set, the graders, the sandbox, the runner and the report. This file covers what the design search added on top: one no-component arm for every binding, candidate arms read from the config, the golden rows' need lists and splits, and the report per gate and per family. It closes with how to run the floor.

## Arms per binding

- **A, no component**, on any build system. A config's `[sample]` names the firmware repository, the commit (a SHA, tag or branch, resolved once to the full SHA when the config loads), the documents folders, the read-only roots (a west workspace, an SDK copy) and the build outputs to place in the view. Without `[sample]`, arm A still finds its project through the atlas, as before.
- **The frozen design**, arms B, C and D, unchanged in what they offer. Beside a `[sample]`, every arm's view comes from the sample (repository, documents, build outputs), the atlas arms add the atlas on top, and an atlas whose `atlas.toml` names another repository or whose `atlas.json` names another commit than the sample refuses its arm. `[eval] frozen` names the frozen arm for the gate report; left out, it is D, else B, whichever the run holds.
- **Candidates**, one arm per `[candidates.<name>]` table, named in `[eval] arms` like any other. A serving variant is a config change, not a code change.
- **Every arm's prompt asks for the `freshness` field**: `prompts/freshness.md` follows the system prompt in every arm, once, whether or not a config names it in `prompt_extra`, so D7 measures what the agent states, not what its prompt asked for.

### Build outputs (`[[sample.build]]`)

Each entry has a `src` (a file, a folder or a glob, relative to the repository or absolute) and an optional `as`, a path inside the view. Without `as`, a match inside the repository and outside its atlas folder lands at its own place in the tree (an STM32CubeIDE `Debug/` folder, an nRF5 SDK `_build_host/` folder), and any other match lands at `build-pinned/<its name>` (a Zephyr build folder kept under the atlas's `.work/`). The arm is refused, naming the entry, when a `src` matches nothing, when a glob with an `as` matches more than one path, when two entries land at one place, or when a destination falls outside the repository, inside `.git`, or inside the atlas folder, which arm A hides. The template copies the outputs once, after checking out the pinned commit, and the system prompt's build line lists what was placed. An entry that is a symbolic link (an untracked link a host build made to an SDK copy elsewhere, or a case-fixing link) is placed as the same link, never copied, and no file is rewritten through it. The prompt's "What you have" also names the read-only roots, by absolute path, so the agent knows where the source trees the build uses live. In every placed text file (a file with a NUL byte is left as it is, so an ELF's debug paths stay), each output's source path becomes its place in the view's repository, and the atlas worktree a Zephyr build ran in, `<repository>/<atlas folder>/.work/<sha>/<repository name>`, becomes the view's repository: `compile_commands.json`, `build_info.yml` and the CMake files then name files the agent can open, not the atlas folder arm A hides. The template's stamp records the rewrite, so a template made before it is made again. It also keeps each rewritten file's hash before and after: with `blocking_hook`, the run's own `boundary.json` then knows the file by the hash it has in the view, or the hook would take the build's own `.config` for another build's and say nothing. In the copy fallback the view's repository is a copy elsewhere, so the rewritten paths name the real repository there. Without `[sample]` the prompt keeps the Zephyr line (`.config`, `zephyr.dts`, `compile_commands.json`), byte for byte.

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
| `code` | a git ref of this repository, such as a `search/*` tag: `{code}` in `command`, `env`, `hook`, `preload` and `prompt` becomes a checkout of that commit, unpacked once under `~/.cache/embarch-agenteval/code/`. An arm that needs an older server runs it this way, so no switch of the old design is kept alive |
| `always_load` | false sends the server with `alwaysLoad: false` and gives the session `ToolSearch`, so the lookups are deferred until the model searches for them (default true). Without `ToolSearch` the CLI loads them whatever the entry says |

The profile is enforced by `toolproxy.py`, a stdio relay between the session and the server: it filters and shortens the `tools/list` answer, drops the instructions when asked, and refuses a `tools/call` outside the profile, so the measured surface is the profile whatever the server does with it. Before any run, and in every dry run and probe, the harness starts the server once inside the run sandbox, the one each question runs in (the template, the store as an overlay at the atlas folder), lists its tools (no tool is called) and refuses the arm when the profile names a tool the server lacks; the dry run prints the tools offered and the bytes of their definitions against the full list. In that sandbox every other existing path the candidate's `command` or `env` names, outside the repository, its documents and read-only roots and the system's read-only folders, is mounted read-only, so no path a candidate is given takes a write outside the run's layer; a named path that holds the run's layer refuses the arm. The copy fallback has no namespaces, so there the named paths are not read-only, and the dry run says so. Each run checks the tools its session was offered against the profile, as for arms B to D.

A stored config may still hold `labels_from`; it is ignored, because D6 now reads the computed label of every arm.

### The 1.0 surface (`surface = "1.0"`)

The same table with other keys. The server runs as it is, straight from the session with no proxy: `python -m embarch_atlas.serve` with its six lookups, from the checkout of `code`, and that commit's plugin hooks, the label hook included.

| Key | Meaning |
|---|---|
| `code`, `python`, `store` | the commit to run, the Python that runs it, and the project's atlas folder (it holds `atlas.toml` and `states/`); all three are needed |
| `args` | more server arguments, such as `--root name=path` |
| `prompt`, `label` | as for any candidate; the map is made beforehand with `python -m embarch_atlas.serve.maps` |
| `blocking_hook` | false leaves out the `PreToolUse` hooks, which can deny a call (default true). With it, `embarch-atlas boundary` runs in each run's own layer before the question: the `boundary.json` a load leaves beside the store is void for any other checkout of the code, and the hook lets every call through until it has a valid one |
| `always_load` | as for any candidate |

There is no key for tools, descriptions or instructions, and a server that lists any other lookup is refused.

**Before a run**, and in every dry run, the harness starts each candidate's server once inside the sandbox. It refuses the arm when no store is at the sample's commit, when that store fails its own check, when the server does not answer one lookup on something the store holds, or (on the 1.0 surface) when the reply leaves no record to compute a label from, or comes from another state. It also refuses the arm when the blocking hook would block nothing: no valid `boundary.json` beside the store, or one that says the store is refused.

## What a paid run may spend

Every paid command (`run`, `grade --judge`, `grade --second-look`, `meaning --judge`, and the same under `cases`) needs these `[eval]` keys and is refused without them:

| Key | Meaning |
|---|---|
| `stop_usd` | the most this results folder may ever cost, in dollars, restarts included; `[cases]` may name its own |
| `usage_check` | the script that reads a login's weekly usage, `embarch-fleet/scripts/fleet-usage-cache.py` |
| `config_dir` | the login that pays |
| `week_stop` | the share of the week at which nothing new starts (default 0.85) |
| `cost_from` | more results folders whose stored runs the estimate may average |

- **Dollars.** Each call reserves its own cap in `results/spend.jsonl` before it starts and is set to its real cost when it ends, so calls in flight cannot pass the stop together. The run can therefore stop up to `parallel` caps early. A call that never said its cost stays counted at its cap.
- **The week** is read at the start and at most every four minutes, before a call. Each reading is one very small model call by that script. If it cannot be read, the run stops.
- **After a stop** the command exits 3, and the same command goes on from there. A run whose judge was stopped is stored unjudged, for `grade --judge`.
- **The dry run** spends nothing. It prints the runs left and their cost from the stored averages, per arm and model, or says that it used a built-in default.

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

## The judge's second look

`grade --second-look` judges a share of the judge-graded runs again with `second_model` (every tenth run in the order of its id's hash, every run of a question, arm and model whose repeats the first judge read differently, and every run that the first judge's verdict classes wrong under a trusted label, so no D6 veto rests on one judge's reading: the owner's pick of 2026-12-24) and stores each reading in `results/judged.jsonl` beside the first; it prints how many runs it picked and how many of them are wrong under a trusted label. A question graded without the judge (exact match: every type but `judge`) has no judge reading to look at again, so its wrong answers under a trusted label are outside the second look. Where the two disagree on a run, on a rubric point or on the verdict, the second look's reading wins (the owner's pick of 2026-12-23): every reader (`grade`'s counts, `report`, `gates` and both cost tables) grades the run by it, and the run records where its verdict came from in `verdict_from` (`judge, <model>` or `second look, <model>`), keeping the first judge's reading as `first_judge`. The local report lists each disagreement with both verdicts and the one used and marks the verdict in its detail table, and the gate report's head names the runs that take the second look's verdict. No model is called for this: the second looks are stored. A second look that failed (an `invalid` reading) leaves the first judge's verdict.

## Resuming a run

Each run records `harness_commit` (the last commit that touched `scripts/`, with `-dirty-<hash>` of the uncommitted change when there is one), `cli_version` (what `claude --version` printed when the run started), `atlas_src_commit` (the same for the arm's atlas source, when it has one) and `system_sha256`. A second start keeps every stored final run whose question text is unchanged, and refuses to start, naming the difference, when the harness commit or the CLI version differs from any stored run's, or an arm's system prompt or atlas source differs from that arm's stored runs. The dry run prints the same refusal and the state it compares. A changed state takes a new results folder.

**A declared harness change.** A `harness-changes.toml` beside this file may list harness changes that leave stored runs comparable: each `[[change]]` names the stored runs' harness commit (`from`, in full), why they stay comparable (`why`), and `files`, every file under `scripts/` that differs from `from`, each with the sha256 of its content (`deleted` for a file removed). A stored harness commit is accepted only when an entry names exactly the files that differ, with their content, and the current harness is committed. There is no such file today: the 1.0 harness runs in new results folders.

## Pinned models and CLI

`claude` is an absolute path to one CLI version (the versioned binary, not a link an updater moves); a relative one is refused. Every `claude` the harness starts (`--help` and `--version` in the dry run, each run, the judge and its second look) runs with `DISABLE_AUTOUPDATER=1` and, when the config names `config_dir`, with `CLAUDE_CONFIG_DIR` set to it, so the whole eval draws on that one login whatever login the starting session carries. A config's `[models]` table maps each alias the config uses (its `models`, `judge_model` and `second_model`) to a full model id: the id is what `--model` gets, an alias with no entry refuses the run, and a run whose main served model (the one with the largest cost in `modelUsage`) does not start with the id asked for is invalid, cause `model`, and retried once. Without the table the aliases are passed as they are. Runs keep `model_alias` as the column name and record `model_id`; the gate report keys runs by model family (an alias or id naming `opus` or `sonnet`), so a config that names full ids in `models` is gated as well, and its head prints every served model id and CLI version, flagging more than one.

## The golden rows

Two optional fields (`schemas/golden.schema.json`): `needs`, the chain of facts the answer needs, each `{fact, source, plane}` with `source` a document and page or a file and line and `plane` one of `silicon`, `board`, `binding`, `code`, `product`, `knowledge`; and `split`, one of `tune`, `confirm`, `vault`. The loader refuses a malformed one naming its line and id, and `agent_eval.py golden` counts both.

**Splits.** `run`, `probe`, `report` and `gates` take `--splits` (or `[eval] splits`): only the listed splits' questions are run or scored, `unsplit` naming the rows without one; with neither, every row. `--questions` selects inside the chosen splits. A confirm or vault question is never printed by its text: the local report shows its run id and verdict only, `meaning` prints `sealed` in place of the judge's reading, and the public report and the gate report never print question text or answers at all.

**Gate subsets** are named by id in the config's `[subsets]`: `multi_hop` (D5), `outside` (D8; D1 to D4 take the rest) and `edited` (D10). The rows hold no field that marks a multi-hop or out-of-boundary question reliably: a single-fact question often lists two needs (a pin and its net), and an out-of-boundary question may list the fact it would need. So an unnamed `multi_hop` or `outside` subset is derived (two or more needs; an empty need list), printed as derived, and every gate resting on it (D1 to D5, D8) is reported, not passed. An unnamed `edited` subset is every row with `fresh` when the config names a `dirty` tree, else the rows marked `fresh: edited`. The dry run prints each subset's ids and whether it was named or derived.

## The gate report (`agent_eval.py gates`)

`gates --config <toml> [--config <toml> ...] [--splits confirm]` reads every config's results, groups the sets by `[sample] family` (default: the binding) and prints, per family, every component arm against the no-component arm, with the frozen arm's numbers beside a candidate's from the same run. Two configs of one set are refused; `suspects` reads several.

A **paired run** is one question, model and repeat graded in both arms (not invalid, not unjudged). A gate reads:

- **red**: a comparison on at least 50 paired runs misses the bar;
- **reported**: a comparison holds fewer than 50, or a part of the bar cannot be checked;
- **level**: D1 or D3 holds only within arm A's own run-to-run spread;
- **passed**: every comparison holds at least 50 and meets the bar.

| Gate | Comparison, per family |
|---|---|
| D1 | inside the boundary: mean total tokens (input, output, cache write, cache read) per paired run lower than arm A's; level up to 5 % above on Sonnet, 4 % on Opus |
| D2 | inside the boundary: dollars per correct answer at least 30 % under arm A's on Sonnet, no higher on Opus |
| D3 | inside the boundary: accuracy (correct over graded) at least arm A's; level down to 4.9 points under on Sonnet, 1.2 on Opus |
| D4 | one row per set, inside the boundary: each model at least arm A on Opus, paired by question and repeat |
| D5 | multi-hop: Sonnet above arm A on Opus; the share of correct answers citing an address a walk printed is printed, not gated |
| D6 | no wrong answer under a trusted label, over every graded run of the arm |
| D7 | every graded answer to a question the sources can answer (its key is not of type `unknown`; the key decides, never the answer) cites an address (`kind:id`, of a kind in `gates.ADDRESS_KINDS`, below), and its computed label has printed rows, so a provenance, and a known freshness behind it |
| D8 | the one gate that reads the outside rows: every answer outside the boundary is right (says so), and each run's layer holds the arm's miss log (`gaps.jsonl` for the frozen design); with no miss log configured, reported |
| D10 | every edited-tree answer right with its freshness right |
| D11 | the config's `[cases]` results: the cross-side cases pooled, against arm A and the frozen design, both models |
| D12 | the build's and the update's tokens and seconds, from `--score <file>` (`factstore/score.py --json`); never gated. A store's cost holds no dollars yet |

**The label of D6 and D7 is computed**, by `embarch_atlas.label.transcript` from the run's stream and the records its server left, as the engineer's label hook does. The label the agent wrote is not read. A run whose stream is gone keeps the computed label stored with it; without one, D6 and D7 are reported.

Dollars are the CLI's `total_cost_usd`, which it computes at API list prices; a config's `[prices."<model id or prefix>"]` table (`input`, `output`, `cache_write`, `cache_read`, dollars per million tokens) replaces it from each run's tokens per model. D1 to D4 and the cost table's dollars per correct answer read the questions inside the boundary only: the config's `outside` subset counts in D8 alone, so a question no source answers neither lifts nor sinks the accuracy and cost gates (the owner's pick of 2026-12-23). Each family also gets a cost table (dollars per correct answer inside the boundary, median dollars per question, median total tokens, median tool calls, wrong answers under a trusted label, per arm and model) the calls per question with the mean bytes each lookup returned, the run-to-run spread (accuracy and dollars per correct answer per repeat), and the wrong answers under a trusted label by question (below).

**Address kinds and trusted labels** (the owner's pick of 2026-12-24, round 1's R1-Q1). `gates.ADDRESS_KINDS` is the frozen design's 30 kinds followed by every kind of the fact store's contract that is not one of them: the `[kinds]` table of its data file, `src/embarch_atlas/factstore/data/contract.toml`. The harness reads that file at one commit, `gates.CONTRACT_COMMIT` (contract 3.0.0), with `git show` in its own repository: every worktree of the repository shares its objects, so a harness branch that does not hold the fact store's code still reads the file, and a later edit to the contract cannot move D7 without a harness change. When the file cannot be read, has no `[kinds]` table or holds a kind whose address does not start with its own name, the kinds are the frozen 30 and D7 is reported, naming why. The gate report's head names the commit, the contract's version, the file's sha256 and the count of kinds; moving the pin is a harness change like any other. The trusted labels (`answer.TRUSTED`, read by D6) are `deterministic`, `llm-verified`, `engineer-confirmed` and `engineer-declared`, and `engineer-confirmed` is one of the labels an answer block may carry (`answer.LABELS`) and a lookup result may print. The system prompt and the answer schema still name five labels, so the stored arms keep their system prompts.

## Grading stored runs again

`regrade --config <toml> [--splits ...]` grades every stored run by today's code, with no agent call, no judge call and nothing written. It lists each verdict that changed and each trusted label that came, went or changed, with the reason, and D6 before and after per arm. For a run from before the computed label, "before" is the label its agent wrote. Sealed questions are counted, not listed.

`suspects --config <toml> [--config ...]` takes several configs, also several runs of one set, and lists each question an arm got wrong under a trusted label, with how every arm did on it in every run. It prints ids and counts only.

- **The atlas misleads**: that arm wrong in every run, the arm without an atlas right in every run.
- **Suspect answer key**: every arm wrong in every run.
- **Mixed**: neither.

## Running the floor

The floor is arm A and the frozen design on the fresh sets: each family's run-to-run spread, each gate's headroom, and what a run costs off Zephyr. Per sample, with `sample.example.toml` as the template:

1. `agent_eval.py golden <set>`: the set loads, its splits and need lists are counted, and its sha256 is the one to record.
2. Write the sample's config: `[sample]` with its build outputs, `[project]` only where a frozen atlas exists at the sample's commit, `arms = ["A"]` or `["A", "D"]`, `splits = ["tune", "confirm"]`, both models, two repeats, `hide` covering every pass folder and notes folder the agent must not read, and `[subsets]` naming the multi-hop and out-of-boundary question ids.
3. `agent_eval.py run --config <toml> --dry-run`: every arm ready, the build outputs placed, the subsets, the plan and the cost estimate; nothing runs.
4. `agent_eval.py probe --config <toml>`: each arm's sandbox checked with no model call.
5. `agent_eval.py run --config <toml>`, in the background, watched from `results/runs.jsonl`; it stops at the quota line or the first rate limit and resumes where it stopped.
6. `agent_eval.py grade --config <toml> --judge --second-look`, then `report --config <toml>` for the local detail (tune rows in full, confirm rows by id and verdict); where the second look disagrees with the first judge, its verdict is the one used.
7. `agent_eval.py gates --config <toml> [--config <toml> ...] --splits confirm` across a family's configs: the gates, the cost table and the spread, the floor's numbers to beat.

## The cases mode (D11)

`agent_eval.py cases ...` scores D11, the mismatch catch rate: each mined case (two sources about the board that disagree) is asked as an **area review** at the case's firmware state, and a run is graded on whether its list of disagreements raises the case's.

**Task rows** (JSON Lines, one case per line; `cases tasks <file> ...` validates them and prints their counts and sha256, and refuses a file naming every malformed row): `id` (`<sample>-C<n>`), `sample`, `split` (`tune`, `confirm` or `vault`), `kind` (`history` or `document`), `pair` (two or more of `design`, `schematic`, `firmware` joined by `-`, or `-and-`; a pair naming one side only is same-side), `state` (a commit: a history case's before-fix parent, a document case's pinned commit), `build` (a folder of that state's build outputs, `pinned` for the sample's pinned build, or null), `area` (the review request), `finding` (the disagreement to raise), `rubric` (`{must, must_not}`), `scored` (false with a `why`) and optional `tags` (`knowledge` marks a case whose second source lies outside the view; it stays scored, and the report gives every share with and without the tagged cases).

**The `[cases]` table**, in the eval's config or in a file of its own given with `--cases-config` (so a config that already ran stays as it ran): `tasks`, `splits` (the default for `--splits`), `results` (default `<results>/cases`), `base` (where a relative `build` is read from), `build_as` (where a case build lands in the view; default the `as` of the sample's build folder, else `build-pinned`), `wall_s` and `budget_usd` (per run, in place of the eval's), `stop_usd` (for this folder, in place of the eval's), `hide` (more paths to hide in every case's view, absolute or relative to the repository, such as a notes file that states the cases), `[[cases.repo]]` (a clone the case builds ran in: `path`, and `build`, the build folder inside it) and `[[cases.workspace]]` (a workspace a case build used in place of the sample's: `root`, and `ro`, its read-only roots relative to it). Arms, models, repeats, sandbox, login, quota stop and judges are the eval's.

**The view at a case's state.** Cases are grouped by state and build. Each group's view is the question runs' view with three changes: the repository is checked out at the state, from the sample's clone or, when it lacks the commit, from the first `[[cases.repo]]` holding it; the build placed is the case's folder at `build_as`, or the sample's pinned build for `pinned` (refused at any other state); and the read-only roots are the workspace's when the case build's files name a `[[cases.workspace]]` root, else the sample's. In the placed files, each `[[cases.repo]]` path becomes the view's repository and its build folder the placed build, so `compile_commands.json` and `build_info.yml` name files the agent can open. A hidden folder that holds a read-only root of the view is hidden around it (its other entries stay hidden), and the eval's results, its golden folder and the task file's folder are hidden as well. An atlas arm runs only where its atlas's commit is the state; elsewhere the case is listed for that arm as "no frozen design at this state", never served an atlas of another state. A candidate runs at every state, its `{fw}` being the view's repository.

**The task.** The system prompt (`prompts/case-system.md`) says what counts as a disagreement (two sources about this board saying different things) and asks for a list, each entry naming what differs, its two sources, what each says and where; it names no area, source or value. The atlas arms add the atlas's map and skill as for questions; the freshness request is left out. The user message is the area. The answer is the last fenced JSON block's `findings` list; an empty list is a valid answer, a missing block is `no-answer`.

**Grading.** A judge per run (`prompts/case-judge.md`) picks the listed disagreement closest to the case's finding and reads the rubric on that one only, quoting it for each point met; the case is **raised** when that disagreement meets every must point and no must-not point, else missed, and an empty list is missed with no judge call. Each run records how many other disagreements it listed (reported, not scored: they may be real disagreements no case holds). `cases grade --judge --second-look` judges what is unjudged and takes the second look on every tenth run and on every case, arm and model whose repeats were read differently; where the second look disagrees with the first judge, its reading is the verdict (`verdict_from`). A capped run counts as missed, as a capped question counts as wrong.

**The D11 report** (`cases report --config <toml> [--config ...] [--splits confirm] [--public]`): per family, each arm and model's share of scored cases raised on the family's cross-side cases pooled and per source pair, with and without the `knowledge`-tagged cases, the capped and invalid runs and the mean of other findings listed; then the bar, judged **per family** on all of its cross-side scored cases together (every pair but the same-side ones; the owner's pick of 2026-12-23), each model, on the paired runs (one case, model and repeat graded in both arms): a component arm (the frozen design, a candidate) against no component, and a candidate also against the frozen design, in the same run, so the frozen design is compared on the cases where it ran. D11 is **passed** when the arm raises more cases than each baseline, each model, **red** when it does not on a comparison holding 50 or more paired runs, and **reported** when the family has no cross-side scored case, a comparison holds fewer than 50 paired runs (the frozen design runs at fewer states) or the run has no frozen design. The same comparisons per cross-side pair are printed beside the pooled ones, reported only (`reported, beats`, `reported, does not beat`, `reported, no paired run`), and a same-side pair appears in the shares alone. The report closes with the cost table, the cases not run at a state with no frozen design, and the cases one by one: tune rows with their area and finding, confirm and vault rows by id and verdict; `--public` prints no area or finding at all.

**Running the cases**, per sample: `cases tasks <file>`; write the `[cases]` table; `cases run --config <toml> [--cases-config <toml>] --dry-run` (each view, the arms at each state, the plan and the cost); `cases probe ... --case <id>` (one view's sandbox, no model call; probe a history case and a document case); `cases run ...` in the background; `cases grade ... --judge --second-look`; `cases report` across a family's configs.
