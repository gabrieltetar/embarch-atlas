---
name: atlas-hand-read
enabled: true
event: all
action: command
tools: ^(Read|Grep|Glob|Bash|Edit|Write|MultiEdit|NotebookEdit|mcp__embarch-atlas__\w+)$
command: $HOME/Github/embarch/embarch-atlas/.venv/bin/python -m embarch_atlas.steer
---

**The hardware atlas's hand-read hook.**

Runs the command above with the tool call on stdin. In a repo with no hardware atlas it does nothing. In one with an atlas it labels every hand read of a hardware source (devicetree, configuration fragment, datasheet or schematic, the atlas's own build output) in `<atlas dir>/usage.jsonl`, and denies once, with the exact lookup to make, a read the atlas would have answered and was not asked for (the habit class) or a read of the atlas's own build output. The same call repeated passes. A file the session edited, a read after a lookup, a read after a lookup that missed, a source changed since the build, code and anything outside the atlas all pass. `embarch-atlas bypass` reads the log; `[hook] mode = "log-only"` in `atlas.toml` (or `EMBARCH_ATLAS_HOOK_MODE=log-only`) keeps the labels and denies nothing.

This rule has no pattern: hookify's engine never matches it. It needs a `global-rules.py` that runs the `command` of a rule whose `tools` matches the call, and a PreToolUse matcher that sends Read, Grep, Glob, NotebookEdit and the atlas's tools to it.
