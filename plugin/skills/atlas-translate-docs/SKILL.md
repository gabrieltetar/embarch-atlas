---
name: atlas-translate-docs
description: Reads the document pages a script cannot - prose, mangled tables, figures of datasheets, reference manuals, standards and the PRD - and writes them as page-cited, checked records. Reads only the pages `embarch-atlas update` lists. Run when that list is not empty, or for sections of a standard the engineer asks for.
argument-hint: "[<doc_id>...] | standard <doc_id> <section>..."
---

# atlas-translate-docs

It converts documents and never interprets the firmware. Contract: `DESIGN.md` in the embarch-atlas repo.

**Rules**
- **Never fetch a document**, and send its content nowhere but this session.
- Read only the pages `embarch-atlas update` lists. They are in `update.json` too (`read`: `doc`, `pages`, `images`, `tokens`).
- Every number is on the page you cite, or tagged `(derived)`, `(figure)` or `(inference)`. Never invent a cite.
- Never delete a failing record: fix it, or leave it `llm-unverified`. Do not bend one to please the checker; report the checker.
- A datasheet's translation names no net and no board.

## Steps

1. `embarch-atlas update`, and tell the engineer the pages and tokens before reading. Schematics, the SVD and the preparation of
   each PDF are done by then; a script did them.
2. Take one document at a time, by its kind:

   | kind | procedure |
   |---|---|
   | datasheet, appnote, errata | `reference/datasheet-procedure.md` (an application note's card says which part it supports) |
   | reference-manual | `reference/rm-procedure.md`: only the items of `docs/<doc_id>/worklist.json` |
   | prd | `reference/prd-procedure.md` |
   | standard | `reference/standard-procedure.md`: the card, then only the sections asked for (`embarch-atlas doc sections <doc_id> --add <section>...`); the engineer says which ones the firmware implements |

3. **A document that changed**: `docs/<doc_id>/carried.json` says what is left.
   - `read`: the only pages to read.
   - `redo`: the records and sections that rested on a changed page. The old text is under `from`, in the same `file`: start from
     it, change what the new page says, and move its page numbers by `pages` (old to new; a page not listed kept its number).
     Drop what the document no longer says.
   - Everything else is already in place. Do not read or rewrite it.
4. Finish each document (a reference manual has its own check and freeze):

   ```
   embarch-atlas doc render <doc_id>
   embarch-atlas doc check  <doc_id>       # fix and repeat, until only llm-unverified records with a reason are left
   embarch-atlas doc freeze <doc_id> --model <model>
   ```
   A document not frozen is listed again by the next `update`.
5. `embarch-atlas update`: the list is empty, and the stores hold the new records.

A module's pad names the PDF does not print: view the symbol on its page, record each with `embarch-atlas declare-pin-name <board>
<ref> <pin> <name> --prov llm-unverified --note <sheet>`, and ask the engineer to confirm.

Report per document: records by kind, how many are `llm-unverified` and why, pages and images read. The second look is not here: it
is a fresh reader's, in `/atlas-build`.
