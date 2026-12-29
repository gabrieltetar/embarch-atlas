---
name: atlas-use
description: How to use this firmware project's hardware atlas (the `embarch-atlas` lookups) - which pin, net, part, register, limit or timing, what the schematic or a datasheet says, whether the firmware agrees with the hardware. Use before writing or reviewing a driver, a devicetree node or board code, and whenever a question depends on the hardware.
---

# Using the hardware atlas

Ask a lookup before you open a schematic, a datasheet, the devicetree or a build output. Never answer a hardware question from
memory.

- **What you did not look up, say so.** So also for a row that is `proposed`: nobody has confirmed it.
- **Write no trust label.** Code computes it from the addresses and pages you cite, and shows it to the engineer.
- **A stale row** names the file that changed. Say so; the answer is current again after a build with the EmbArch build tool.
- **Not covered**: say the atlas does not hold it, then read by hand. Never fill the gap with a guess.
- **A finding is a candidate.** Give both its sides. Never change one side to match the other unless the engineer decides which is right.
- **No lookups, or no store**: `/atlas-build` when the project has no atlas, else `embarch-atlas update`, which says what is missing.

## What the engineer has to settle

- `embarch-atlas relay open` lists it, with the row each answer takes. Run it when your answer rests on a `proposed` row or a lapsed
  waiver, or when the engineer asks what is open. Put to them only what bears on the work at hand.
- `embarch-atlas relay draft '<json>'` proposes a claim you found, with its cites. It stays `proposed` until the engineer answers.
- `embarch-atlas relay answer '<json>'` stores their answer, and `relay waive '<json>'` their reason to accept a finding: only after they
  spoke, in their words, with `by`, `on` and `text`, and the whole row in the command so that they see what they approve.

**Never answer for the engineer**, and never waive a finding on your own judgment. No answer is an answer: leave the row open.
