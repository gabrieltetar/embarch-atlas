from __future__ import annotations

import argparse
import json
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Mapping

import factstore_fixture as fx
from embarch_atlas.factstore.ledger import file_hash
from embarch_atlas.serve import server

FILES = {
    "app/src/beacon.c": "void beacon_start(void) {}\n",
    "app/boards/brinewatch_hull.dts": "/ { leds { lamp_en { gpios = <&gpiob 3 0>; }; }; };\n",
    "app/prj.conf": "CONFIG_BEACON=y\n",
    "app/src/sense.c": "int sense;\n",
}
WHEN = "2031-03-04T05:06:07+00:00"
GIT_ENV = {"GIT_AUTHOR_DATE": WHEN, "GIT_COMMITTER_DATE": WHEN, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
T6_ENV = {"ATLAS_ROWS": "12", "ATLAS_FOOTER": "full", "ATLAS_OFFERED": "about,net,fw,code,search,findings"}
SWITCH_ENV = ("ATLAS_CLAIM", "ATLAS_AMBIG", "ATLAS_ABSENT", "ATLAS_BYHAND")
G0 = fx.G0
CALLS: list[tuple[str, dict]] = [
    ("about", {"thing": "R7"}),
    ("about", {"thing": "U1"}),
    ("about", {"thing": "U1", "board": "mast"}),
    ("about", {"thing": "U4"}),
    ("about", {"thing": "PB3", "image": "img:app"}),
    ("about", {"thing": "LAMP_EN"}),
    ("about", {"thing": "MAST_WAKE"}),
    ("about", {"thing": "N$4"}),
    ("about", {"thing": "hull:J3-4"}),
    ("about", {"thing": "U4", "via": "power"}),
    ("about", {"thing": "N$4", "via": "signal"}),
    ("about", {"thing": f"periph:{G0}:I2C1", "via": "bus", "image": "img:app"}),
    ("about", {"thing": f"periph:{G0}:TIM3", "via": "clock"}),
    ("about", {"thing": f"irq:{G0}:TIM3", "via": "irq"}),
    ("about", {"thing": "QQ_NO_SUCH"}),
    ("about", {}),
    ("about", {"thing": "R7", "offset": 1}),
    ("net", {"net": "MAST_WAKE", "board": "hull"}),
    ("net", {"net": "*_EN"}),
    ("net", {"net": "U4-7"}),
    ("net", {"net": "U4-6"}),
    ("net", {"net": "SENSE_INT"}),
    ("net", {"net": "N$4"}),
    ("net", {"net": "GND"}),
    ("net", {"net": "LAMP_EN", "offset": 12}),
    ("pin", {"pin": "PB3"}),
    ("pin", {"pin": "I2C1_SCL"}),
    ("fw", {"name": "BEACON_PERIOD_MS"}),
    ("fw", {"name": "/leds/lamp_en"}),
    ("fw", {"name": ["sensor_bus", "I2C1"]}),
    ("code", {"symbol": "beacon_start", "image": "img:app"}),
    ("code", {"symbol": "tick_handler"}),
    ("register", {"name": "RCC.APBENR1"}),
    ("doc", {"part": "LPS22HB", "query": "SCL"}),
    ("search", {"text": "lamp"}),
    ("search", {"text": "lamp", "plane": "board"}),
    ("findings", {}),
    ("findings", {"scope": "R7"}),
    ("query", {"sql": "select kind, count(*) from facts group by kind order by kind"}),
    ("part", {"refs": "R6-R7", "board": "hull"}),
    ("nope", {}),
]


def git(repo: Path, *args: str) -> str:
    env = {**os.environ, **GIT_ENV}
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env).stdout.strip()


def make(root: Path, more: list[dict] | None = None) -> tuple[Path, Path]:
    repo = root / "fw"
    for rel, text in FILES.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    git(root, "init", "-q", str(repo))
    git(repo, "add", *FILES)
    git(repo, "commit", "-qm", "fixture")
    head = git(repo, "rev-parse", "HEAD")
    m, s, facts = fx.parts(label=head[:12])
    for src in s:
        if src["kind"] == "file" and src.get("root") == "fw" and src["path"] in FILES:
            src["version"] = file_hash(repo / src["path"])
    stores = root / "stores"
    fx.written(stores / fx.STORE_NAME, m, s, facts + list(more or []))
    return repo, stores


@contextmanager
def environment(env: Mapping[str, str]) -> Iterator[None]:
    names = set(env) | set(T6_ENV) | set(SWITCH_ENV)
    saved = {k: os.environ.get(k) for k in names}
    for k in names:
        os.environ.pop(k, None)
    os.environ.update(env)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def t6(repo: Path, stores: Path, **switches: str) -> server.Server:
    p = argparse.ArgumentParser()
    server.add_arguments(p)
    with environment({**T6_ENV, **switches}):
        return server.from_args(p.parse_args(["--stores", str(stores), "--repo", str(repo)]))


def render(s: server.Server, calls: list[tuple[str, dict]] = CALLS) -> list[str]:
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    msgs += [{"jsonrpc": "2.0", "id": 3 + n, "method": "tools/call", "params": {"name": name, "arguments": args}}
             for n, (name, args) in enumerate(calls)]
    return [json.dumps(server.handle(s, m), ensure_ascii=False) for m in msgs]


def text_of(reply: str) -> str:
    return json.loads(reply)["result"]["content"][0]["text"]
