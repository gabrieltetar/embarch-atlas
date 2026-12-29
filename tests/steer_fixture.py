"""The invented project of the hook's tests: a repository, its documents and its build, and the store of its commit where P4 puts it."""
from __future__ import annotations

import json
from pathlib import Path
from typing import NamedTuple

import factstore_fixture as fx
from embarch_atlas import steer
from embarch_atlas.factstore import store as st
from embarch_atlas.factstore.ledger import file_hash
from serve_calls import git

DTS = "app/boards/brinewatch_hull.dts"
CONF, PINS, IOC, CLOCK, BEACON = "app/prj.conf", "radio/config/pins.h", "probe/probe.ioc", "loader/src/clock.c", "app/src/beacon.c"
SCHEMATIC, DATASHEET = "hardware/hull-schematic-A.pdf", "hardware/datasheets/lps22hb.pdf"
OUT_DTS, OUT_CONF, OUT_ELF = (f"build/zephyr/{n}" for n in ("zephyr.dts", ".config", "zephyr.elf"))


def lines(count: int, **at: str) -> str:
    return "\n".join(at.get(f"l{n}", "") for n in range(1, count + 1)) + "\n"


FILES = {
    DTS: "/ {\n  leds {\n    lamp_en: lamp_en {\n      gpios = <&gpiob 3 0>;\n    };\n  };\n};\n"
         "&sensor_bus {\n  clock-frequency = <1000000>;\n};\n",
    CONF: lines(14, l1="CONFIG_BEACON=y", l12="CONFIG_BEACON_PERIOD_MS=500"),
    PINS: lines(12, l1="#pragma once", l9="#define MAST_WAKE_PIN 14"),
    IOC: lines(95, l89="PA5.GPIO_PuPd=GPIO_PULLUP"),
    BEACON: "\n".join(f"int line_{n};" for n in range(1, 60)) + "\n",
    CLOCK: "\n".join(f"int step_{n};" for n in range(1, 60)) + "\n",
    "app/src/sense.c": "int sense;\n",
    "app/src/new.c": "int fresh;\n",
    "app/Kconfig": "config BEACON\n\tbool\n",
    "probe/Core/Src/main.c": "int main(void) { return 0; }\n",
    "radio/src/legacy.h": "#pragma once\n",
    "radio/Makefile": "all:\n",
    ".gitignore": "build/\nembarch/\nhardware/\n",
}
UNTRACKED = {
    SCHEMATIC: "%PDF hull schematic", "hardware/mast-schematic-A.pdf": "%PDF mast schematic", DATASHEET: "%PDF pressure sensor",
    "hardware/datasheets/stm32g071rb.pdf": "%PDF mcu", "hardware/datasheets/other-part.pdf": "%PDF nobody read it",
    "hardware/brinewatch-prd.pdf": "%PDF prd", "hardware/hull-bom-A.csv": "ref\n",
    OUT_DTS: "/ {\n\tleds {\n\t\tlamp_en: lamp_en {\n\t\t\tgpios = < &gpiob 0x3 0x0 >;\n\t\t};\n\t};\n};\n",
    OUT_CONF: "CONFIG_BEACON_PERIOD_MS=500\nCONFIG_OTHER=y\n", OUT_ELF: "ELF", "build/native/zephyr/.config": "CONFIG_BEACON_PERIOD_MS=1\n",
}
TOML = '[project]\nname = "brinewatch"\n\n[[targets]]\nname = "radio"\nbuild = "make -C radio"\n'


class Site(NamedTuple):
    fw: Path
    atlas: Path
    stores: Path
    store: Path

    def event(self, tool: str, session: str = "s1", **inp) -> dict:
        return {"hook_event_name": "PreToolUse", "session_id": session, "cwd": str(self.fw), "tool_name": tool, "tool_input": inp}

    def run(self, event: dict) -> str | None:
        out = steer.hook(json.dumps(event))
        return json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"] if out else None

    def call(self, tool: str, session: str = "s1", **inp) -> str | None:
        return self.run(self.event(tool, session, **inp))

    def read(self, path: str, **more) -> str | None:
        return self.call("Read", file_path=str(self.fw / path), **more)

    def bash(self, command: str, session: str = "s1") -> str | None:
        return self.call("Bash", session, command=command)

    def miss(self, tool: str, session: str = "s1", end: str = "not covered: x", **args) -> None:
        """A lookup, as the hook sees it before it runs and the server logs it after."""
        assert self.call(f"mcp__embarch-atlas__{tool}", session, **args) is None
        with open(self.stores / "misses.jsonl", "a") as f:
            f.write(json.dumps({"time": steer.now(), "tool": tool, "args": args, "end": end}) + "\n")

    def rows(self, session: str = "s1") -> list[dict]:
        path = self.atlas / "session" / "hook" / f"{session}.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.is_file() else []

    def did(self, session: str = "s1") -> list[str]:
        return [r["did"] for r in self.rows(session)]

    def prepare(self) -> dict:
        return steer.write_boundary(self.store, self.fw)


def make(root: Path, more: list[dict] | None = None) -> Site:
    fw = root / "fw"
    for rel, text in {**FILES, **UNTRACKED}.items():
        (fw / rel).parent.mkdir(parents=True, exist_ok=True)
        (fw / rel).write_text(text)
    git(root, "init", "-q", str(fw))
    git(fw, "add", *FILES)
    git(fw, "commit", "-qm", "fixture")
    head = git(fw, "rev-parse", "HEAD")
    atlas = fw / "embarch" / "atlas"
    atlas.mkdir(parents=True)
    (atlas / "atlas.toml").write_text(TOML)
    manifest, sources, facts = fx.parts(label=head[:12])
    facts += more or []
    by_id = {s["id"]: s for s in sources}
    for s in sources:
        if s["kind"] in ("file", "document") and s.get("root") in (None, "fw"):
            s["version"] = file_hash(fw / s["path"]) or s["version"]
    for s in sources:
        if s["kind"] == "set":
            s["version"] = st.set_version(by_id, s)
    for s in sources:
        if s["kind"] == "output":
            s["version"] = st.output_version(s["role"], s["path"], by_id[s["from"]]["version"])
    store = atlas / "states" / f"product@{head[:12]}"
    outputs = {s["id"]: {"raw": file_hash(fw / "build" / s["path"]) or "0" * 64, "folder": str(fw / "build")}
               for s in sources if s["kind"] == "output"}
    from embarch_atlas.factstore import rules
    st.write(store, manifest, sources, facts, rules.run(st.Store(manifest, sources, facts)), fx.COST, {"outputs": outputs})
    site = Site(fw, atlas, atlas / "states", store)
    assert site.prepare()["refused"] is None
    return site
