#!/usr/bin/env python3
"""Measure `serve --data` on a store: the size of a reply as text and as data, the time of a call, the memory of the server, and `names`.

    scripts/serve_size.py --atlas-dir <fw>/embarch/atlas [--repo <fw>] [--each 20]

A developer-side tool. It prints numbers only, no name or address of the project. It starts a server of its own with no miss log, and a
server that sends data writes no record, so nothing of the project changes but the index a server keeps beside its stores.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
WALKS = ("signal", "power", "clock", "irq", "bus")
WALKED = ("part", "pad", "net", "pin", "periph", "clk", "irq", "grp")


class Client:
    """One server over stdio."""

    def __init__(self, args: list[str]):
        self.p = subprocess.Popen([sys.executable, "-m", "embarch_atlas.serve", *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, env={**os.environ, "PYTHONPATH": str(SRC)})
        self.n = 0

    def ask(self, method: str, **params) -> tuple[dict, float]:
        self.n += 1
        t = time.perf_counter()
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}).encode() + b"\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        if not line:
            raise SystemExit("the server ended")
        return json.loads(line)["result"], (time.perf_counter() - t) * 1000

    def memory(self) -> str:
        """Now and at its highest, where the system tells (Linux)."""
        try:
            held = dict(x.split(":", 1) for x in Path(f"/proc/{self.p.pid}/status").read_text().splitlines())
            return " MB, highest ".join(str(int(held[k].split()[0]) // 1024) for k in ("VmRSS", "VmHWM")) + " MB"
        except (OSError, KeyError):
            return "not known on this system"

    def close(self) -> None:
        self.p.stdin.close()
        self.p.wait(30)


def calls(rows: list[list], each: int) -> list[tuple[str, dict]]:
    """Every lookup, on facts spread evenly over each kind, and each walk from the kinds that start one."""
    kinds: dict[str, list[list]] = {}
    for r in rows:
        kinds.setdefault(r[0].partition(":")[0], []).append(r)
    out: list[tuple[str, dict]] = [("about", {"thing": ""}), ("findings", {}), ("net", {"net": "*"}), ("search", {"text": "e"}), ("search", {"text": "feat:", "plane": "product"})]
    for kind, held in kinds.items():
        for a, names, _ in held[::max(1, len(held) // each)][:each]:
            name = min(names, key=len, default=a)
            out += [("about", {"thing": a}), ("search", {"text": name}), ("findings", {"scope": a})]
            out += [("about", {"thing": a, "via": v}) for v in WALKS if kind in WALKED]
            out += [("net", {"net": a})] if kind in ("net", "pad") else []
            out += [("fw", {"name": name})] if kind in ("node", "sym", "periph") else []
            out += [("code", {"symbol": name})] if kind in ("symb", "const") else []
    return out


def spread(values: list[float]) -> str:
    v = sorted(values)
    return f"median {v[len(v) // 2]:.1f}, 95% under {v[int(len(v) * .95)]:.1f}, largest {v[-1]:.1f}"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--atlas-dir", type=Path, help="the atlas folder that holds states/")
    p.add_argument("--stores", type=Path, help="a folder of stores, in place of --atlas-dir")
    p.add_argument("--repo", type=Path, help="the firmware repository (default: two folders above --atlas-dir)")
    p.add_argument("--root", action="append", default=[], help="name=path, as `serve` takes it")
    p.add_argument("--each", type=int, default=20, help="facts asked of each kind")
    a = p.parse_args()
    if not (a.stores and a.repo or a.atlas_dir):
        p.error("give --atlas-dir, or --stores and --repo")
    stores = (a.stores or a.atlas_dir / "states").resolve()
    where = ["--stores", str(stores), "--repo", str((a.repo or a.atlas_dir.resolve().parents[1]).resolve())]
    t = time.perf_counter()
    got = subprocess.run([sys.executable, "-m", "embarch_atlas.cli", "names", "--json", *where], capture_output=True, env={**os.environ, "PYTHONPATH": str(SRC)})
    took = time.perf_counter() - t
    if got.returncode:
        raise SystemExit("`names` found no store that answers: run it by hand for the reason")
    rows = json.loads(got.stdout)
    print(f"names: {len(rows)} facts, {len(got.stdout) / 1024:.0f} KB, {len(got.stdout) / max(1, len(rows)):.0f} bytes a fact, {took:.1f} s")

    t = time.perf_counter()
    c = Client([*where, "--data", "--miss-log", "", *(x for r in a.root for x in ("--root", r))])
    c.ask("ping")
    started = time.perf_counter() - t
    first = c.ask("tools/call", name="about", arguments={"thing": ""})[0:2]
    print(f"start: {started * 1000:.0f} ms, then the first answer {first[1]:.0f} ms; memory {c.memory()}")
    text, sent, ms, by_tool, ends = [], [], [], {}, {}
    for tool, args in calls(rows, max(1, a.each)):
        result, took = c.ask("tools/call", name=tool, arguments=args)
        if result["isError"]:
            continue
        reply = result["structuredContent"]
        text.append(len(result["content"][0]["text"].encode()) / 1024)
        sent.append(len(json.dumps(reply, ensure_ascii=False).encode()) / 1024)
        ms.append(took)
        by_tool.setdefault(tool, []).append((sent[-1], took))
        ends[reply["end"]["state"]] = ends.get(reply["end"]["state"], 0) + 1
    print(f"{len(ms)} calls: " + ", ".join(f"{n} {k}" for k, n in sorted(ends.items())))
    print(f"text, KB: {spread(text)}\ndata, KB: {spread(sent)}\ntime, ms: {spread(ms)}")
    for tool, held in by_tool.items():
        print(f"  {tool}: {len(held)} calls; data, KB: {spread([x for x, _ in held])}; time, ms: {spread([x for _, x in held])}")
    print(f"memory after them: {c.memory()}")
    c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
