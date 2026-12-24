from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..factstore import store as st
from .session import manifest, store_dirs
from .view import View

FILES_PATH = "embarch/atlas/files"
TYPES_SHOWN = 24

LAYOUT = """\
In that folder:
- `INDEX.txt`: one line a file, `path | thing | names`. Search it first for any name: part reference or number, net, pin, signal, devicetree label, function.
- `things/part/<board>/<ref>.txt` (each pad's net and the far end), `things/net/<board>/<net>.txt` (every pad, across connectors), `things/pin/<chip>/<pin>.txt` (pad, net, far-end parts, the image's chip-use lines and what set each).
- `things/node/<image>/<devicetree path>.txt`, `things/config/<image>.txt`, `things/periph|regs|clock/<chip>/<name>.txt`, `things/func/<image>/<function>.txt` (statements in order), `things/code/<image>/`.
- `things/doc/<part type or chip>/<kind>.txt`: what its documents say (type, limit, timing, tpin, treg, strap, quirk, says, trait); `things/product/req.txt`.
- `walks/power|clock|irq|bus/<start>.txt`; `findings.txt` (mismatch rules); `absent.txt` (searched in full); `STALE.txt` (facts whose source changed here; a file whose first line has no STALE mark holds none).

A line is `address | value | cite | prov`: cite the address; prov is the line's provenance label. `gap:` the sources do not give it; `absent:` searched in full, not there; `hop failed:` a walk hop that could not be made. Files end `-- weakest: <label> | config | image | state | stale`. An answer's label is the weakest prov of the lines it rests on; resting on more than those lines, llm-unverified."""


def map_text(stores_folder: Path, files_path: str = FILES_PATH) -> str:
    dirs = store_dirs(stores_folder)
    labels = sorted({str((manifest(p).get("state") or {}).get("label") or p.name) for p in dirs})
    images: dict[str, str] = {}
    for p in dirs:
        for i in manifest(p).get("images") or []:
            images.setdefault(i["name"], str(i.get("binding")))
    view = View([st.Store.load(dirs[-1])])
    boards = [f"{b['a'].partition(':')[2]} (rev {b['v'].get('revision')})" for b in view.kind("board")]
    chips = [f"{c['v'].get('part')} (`chip:{c['a'].partition(':')[2]}`)" for c in view.kind("chip")]
    types = sorted(t["a"].partition(":")[2] for t in view.kind("type"))
    lines = [
        "# Hardware atlas: files",
        "",
        f"This repository's hardware facts are text files under `{files_path}/`, written from the fact store of the firmware "
        "state at HEAD. Read and search them with your own tools. When they do not hold what you need, call `miss`.",
        "",
        LAYOUT,
        "",
        "This project: boards " + ", ".join(boards) + "; MCU " + ", ".join(chips) + "; images "
        + ", ".join(f"{n} ({b})" for n, b in sorted(images.items())) + f"; stores at {len(labels)} firmware states.",
        "Part types with documents: " + ", ".join(types[:TYPES_SHOWN]) + (f" and {len(types) - TYPES_SHOWN} more" if len(types) > TYPES_SHOWN else "") + ".",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m embarch_atlas.filesfirst.mapgen")
    ap.add_argument("--stores", type=Path, required=True)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--files-path", default=FILES_PATH)
    a = ap.parse_args(argv)
    text = map_text(a.stores, a.files_path)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_bytes(text.encode(st.UTF8))
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
