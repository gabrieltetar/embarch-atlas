from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .common import read_json, write_json

FILE = "code.jsonl"
CONFIG_REF = re.compile(r"\bCONFIG_([A-Z0-9_]+)\b")
LABEL_REF = re.compile(r"\bDT_(?:NODELABEL|ALIAS)\(\s*([A-Za-z_]\w*)\s*\)")
API_CALL = re.compile(r"\b((?:i2c|spi|gpio_pin|gpio_port|adc|pwm|sensor|regulator|flash|uart|counter|led|charger|fuel_gauge)"
                      r"_[a-z_]+(?:_dt)?)\s*\(")
C_SUFFIXES = (".c", ".cc", ".cpp", ".S")


def units(cc: Path, fw: Path) -> list[str]:
    try:
        rows = json.loads(Path(cc).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    root = os.path.realpath(str(fw))
    out = []
    for r in rows:
        f = r.get("file") or ""
        p = os.path.realpath(f if os.path.isabs(f) else os.path.join(r.get("directory") or "", f))
        if p.startswith(root + os.sep) and p.endswith(C_SUFFIXES):
            out.append(os.path.relpath(p, root))
    return sorted(set(out))


def extract(fw: Path, tus: list[str], symbols: set[str], labels: set[str]) -> list[dict]:
    out = []
    for tu in tus:
        try:
            lines = (Path(fw) / tu).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        me = f"code:fw:{tu}"
        for n, ln in enumerate(lines, 1):
            code = ln.split("//", 1)[0]
            for m in CONFIG_REF.finditer(code):
                if m.group(1) in symbols:
                    out.append({"s": me, "p": "reads", "o": f"cfg:{m.group(1)}", "tu": tu, "line": n})
            for m in LABEL_REF.finditer(code):
                if m.group(1) in labels:
                    out.append({"s": me, "p": "reads", "o": f"dt:{m.group(1)}", "tu": tu, "line": n})
            for m in API_CALL.finditer(code):
                out.append({"s": me, "p": "calls", "o": f"api:{m.group(1)}", "tu": tu, "line": n})
    seen, uniq = set(), []
    for c in out:
        k = (c["s"], c["p"], c["o"], c["line"])
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    return uniq


def names_of(dt: dict, kconfig: dict) -> tuple[set[str], set[str]]:
    labels = {lab for n in (dt.get("nodes") or {}).values() for lab in n.get("labels") or []}
    labels |= set((dt.get("aliases") or {}).keys())
    return set((kconfig.get("symbols") or {}).keys()), labels


def project(b, ad: Path, atlas: Path) -> None:
    from . import project as P
    cc = Path(atlas) / "build" / "compile_commands.json"
    if not cc.is_file():
        return
    try:
        fw = P.fw_dir(ad, P.load_config(ad))
    except (FileNotFoundError, OSError, ValueError):
        return
    dt = read_json(Path(atlas) / "dt.json") if (Path(atlas) / "dt.json").is_file() else {}
    kc = read_json(Path(atlas) / "kconfig.json") if (Path(atlas) / "kconfig.json").is_file() else {}
    symbols, labels = names_of(dt, kc)
    for c in extract(fw, units(cc, fw), symbols, labels):
        b.add(c["s"], c["p"], c["o"], src={"kind": "tu", "path": f"fw:{c['tu']}", "line": c["line"]}, image="application")


def layer_cc(layer: Path) -> Path | None:
    from . import load as LD
    st = _json(Path(layer) / "atlas.json") or {}
    bdir = st.get("build_dir")
    if not bdir:
        return None
    try:
        zdir = LD.image_dir(Path(bdir))
    except (OSError, ValueError, RuntimeError):
        zdir = Path(bdir)
    for d in (zdir, Path(bdir)):
        if (d / "compile_commands.json").is_file():
            return d / "compile_commands.json"
    return None


def ensure(layer: Path, fw: Path) -> dict | None:
    cc = layer_cc(layer)
    if cc is None:
        return None
    out = Path(layer) / FILE
    st = cc.stat()
    key = f"{st.st_size}:{st.st_mtime_ns}"
    loaded = _json(Path(layer) / "loaded.json") or {}
    if out.is_file() and loaded.get("code_key") == key:
        return {"state": "loaded already", "claims": sum(1 for _ in out.open()), "seconds": (loaded.get("stages") or {}).get("code")}
    t0 = time.monotonic()
    dt = _json(Path(layer) / "dt.json") or {}
    kc = _json(Path(layer) / "kconfig.json") or {}
    symbols, labels = names_of(dt, kc)
    tus = units(cc, fw)
    rows = extract(fw, tus, symbols, labels)
    tmp = out.with_suffix(f".tmp-{os.getpid()}")
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    os.replace(tmp, out)
    secs = round(time.monotonic() - t0, 3)
    loaded.setdefault("stages", {})["code"] = secs
    loaded["code_key"] = key
    loaded["code_units"] = len(tus)
    write_json(Path(layer) / "loaded.json", loaded)
    return {"state": "loaded", "claims": len(rows), "units": len(tus), "seconds": secs}


def _json(p: Path):
    try:
        return read_json(p)
    except (OSError, ValueError):
        return None
