"""Lookups for hardware configurations: every answer names the configuration it is for.

`hardware` lists the configurations or explains one, `rework` and `unit` describe one record, `connected` answers
whether two pins or nets are one net in a configuration and why. `--config` on any `q` lookup answers it on that
configuration's effective netlist (and its computed graph, when the join computed it).
"""
from __future__ import annotations

import shutil
from pathlib import Path

from embarch_atlas import boardfiles, configs, graphpatch, hw, hwview, overlay
from embarch_atlas.common import read_json, real_ad, write_json


def config_line(ad: Path, e: overlay.Expr, info: dict, target: str | None = None, compact: bool = False) -> str:
    ad = real_ad(ad)
    parts = []
    for lab, rev, rws in e.boards:
        if compact:
            parts.append(f"{lab} rev {rev}" + (f" + {len(rws)} rework{'s' if len(rws) != 1 else ''}" if rws else ""))
        else:
            parts.append(f"{lab} rev {rev}" + (" + " + ", ".join(rws) if rws else ""))
    var = e.variant or (hw.default_variant(ad) or "default").split(":", 1)[-1]
    try:
        primary = overlay.canon(hw.resolve(ad, None, target)[0])
    except hw.ConfigError:
        primary = None
    if info.get("why") == "unit":
        what = f"unit {info['id'].split(':', 1)[1]}"
    elif primary == overlay.canon(e):
        what = f"primary of {target or 'the target'}"
    else:
        what = f"not the primary ({primary}): the firmware was built for that one" if primary else "asked"
    proposed = [r for r in e.reworks() if (hw.rework(ad, r) or {}).get("status") == "proposed"]
    tail = (f" · preview: {len(proposed)} proposed, fixes nothing" if compact else f" · preview: {', '.join(proposed)} proposed, fixes nothing") if proposed else ""
    return f"config: {'; '.join(parts)} · variant {var} · {what}{tail}"


def view_for(ad: Path, atlas: Path | None, text: str, target: str | None = None) -> tuple[Path, str]:
    """A read-only view of the atlas for one configuration, with the configuration's computed graph when there is one.
    -> (the view's folder, the `config:` line)."""
    ad = real_ad(ad)
    e, info = hw.resolve(ad, text, target)
    eff = hw.effective(ad, e)
    dest = Path(ad) / hw.CACHE / "view" / f"q-{eff['key'][:12]}"
    if not (dest / hwview.MARK).is_file():
        hwview.make(ad, eff, dest, False)
    line = config_line(ad, e, info, target)
    if atlas is not None and (Path(atlas) / "atlas.json").is_file():
        out = dest / "atlases" / Path(atlas).name
        if not out.is_dir():
            out.mkdir(parents=True)
            for p in Path(atlas).iterdir():
                if p.is_file():
                    shutil.copyfile(p, out / p.name)
        got = configs.config_graph(Path(atlas), eff["expr"])
        if got:
            write_json(out / "graph.json", got[0])
            write_json(out / "violations.json", got[1])
        else:
            line += f"\nnot computed by the join: the netlist answers are this configuration's, the map's are the primary's " \
                    f"(`embarch-atlas config build \"{eff['expr']}\"`)"
    return dest, line


def hardware(ad: Path, atlas: Path | None, ident: str | None = None) -> str:
    ad = real_ad(ad)
    idx = configs.load_index(Path(atlas)) if atlas else None
    if not ident:
        L = []
        if not idx:
            return "One hardware configuration: nothing is declared beyond one revision per board.\n" if not hw.declared(ad) else \
                "No configuration computed yet: run `embarch-atlas join`.\n"
        for c in idx["configs"]:
            v = read_json(Path(atlas) / c["dir"] / "violations.json")
            n = v["counts"]
            L.append(f"{c['id']:28} {c['expr']:36} {c['why']:8} live {n['error']}e {n['warning']}w {n['info']}i, fixed {n['fixed']}"
                     + (f", units {', '.join(u['id'] for u in hw.units(ad) if c['id'] == u['id'])}" if c["why"] == "unit" else ""))
        L += [f"skipped past the cap: {s}" for s in idx.get("skipped") or []]
        return "\n".join(L) + "\n"
    e, info = hw.resolve(ad, ident)
    eff = hw.effective(ad, e)
    L = [config_line(ad, e, info), f"expression {eff['expr']}, content key {eff['key'][:12]}"]
    for lab, rev, rws in e.boards:
        for r in hw.ordered_reworks(ad, lab, rws):
            st, ch = hw.rework_status(ad, r)
            L.append(f"  {r['id']} {st} ({r.get('prov')}): {r['name']}" + (f"; changed {len(ch)}" if ch else ""))
    for s in eff["skipped"]:
        L.append(f"  overlay-not-applied: {s['by']} op {s['op']}: {s['why']}")
    got = configs.config_graph(Path(atlas), eff["expr"]) if atlas else None
    if got:
        n = got[1]["counts"]
        L.append(f"violations: {n['error']} errors, {n['warning']} warnings, {n['info']} info; {n['fixed']} fixed by rework, "
                 f"{n['not_evaluated']} not evaluated")
    else:
        L.append(f"not computed: embarch-atlas config build \"{eff['expr']}\"")
    try:
        primary = overlay.canon(hw.resolve(ad, None)[0])
        if primary != eff["expr"] and atlas:
            L += ["against the primary:"] + configs.diff(ad, Path(atlas), primary, eff["expr"])[1:]
    except hw.ConfigError:
        pass
    return "\n".join(L) + "\n"


def rework(ad: Path, atlas: Path | None, rid: str) -> str:
    from embarch_atlas import rework as rwmod
    ad = real_ad(ad)
    if hw.rework(ad, rid) is None:
        return f"no rework {rid}: `embarch-atlas q hardware` lists the configurations\n"
    r = hw.rework(ad, rid)
    with_on = fixes_of(Path(atlas), rid) if atlas else None
    L = [rwmod.card(ad, rid, with_on)]
    for rev, st in sorted((r.get("revisions") or {}).items()):
        L.append(f"rev {rev}: {st.get('state')}" + (f" ({st.get('prov')})" if st.get("prov") else ""))
    return "\n".join(L) + "\n"


def fixes_of(atlas: Path, rid: str) -> dict | None:
    idx = configs.load_index(atlas)
    if not idx:
        return None
    fixes, intro = set(), set()
    for c in idx["configs"]:
        v = read_json(atlas / c["dir"] / "violations.json")
        for row in v["violations"]:
            if rid in (row.get("fixed_by") or []):
                fixes.add(f"{row['rule']} @ {', '.join(row['subject'])}")
            if rid in (row.get("introduced_by") or []):
                intro.add(f"{row['rule']} @ {', '.join(row['subject'])}")
    return {"fixes": sorted(fixes), "introduces": sorted(intro)}


def unit(ad: Path, uid: str) -> str:
    ad = real_ad(ad)
    u = next((u for u in hw.units(ad) if uid in (u["id"], u.get("hardware_id")) or u["id"] == f"unit:{uid}"), None)
    if u is None:
        return f"no unit {uid} in boards/{hw.UNITS}\n"
    e, info = hw.resolve(ad, u["id"])
    L = [config_line(ad, e, info), f"{u['id']} {u['name']} (hardware id {u.get('hardware_id') or 'not seen'}, {u.get('prov')})"]
    for h in u.get("history") or []:
        L.append(f"  {h['date']}: {h['config']}" + (f" ({h['basis']})" if h.get("basis") else ""))
    L.append("a unit's configuration is declared, never measured: no measurement on it confirms a rework")
    return "\n".join(L) + "\n"


def _pin_or_net(nl: dict, ref: str) -> tuple[str | None, str]:
    ok, n = overlay.pin_net(nl, ref)
    if ok:
        return n, f"pin {ref}"
    n = overlay.net_named(nl, ref)
    return n, f"net {ref}"


def connected(ad: Path, a: str, b: str, config: str | None = None, unit_id: str | None = None, board: str | None = None) -> str:
    ad = real_ad(ad)
    text = unit_id and (unit_id if unit_id.startswith("unit:") else f"unit:{unit_id}") or config
    e, info = hw.resolve(ad, text)
    eff = hw.effective(ad, e)
    labels = [board] if board else sorted(eff["boards"])
    L = [config_line(ad, e, info)]
    for lab in labels:
        nl = eff["boards"][lab]["netlist"]
        na, wa = _pin_or_net(nl, a)
        nb, wb = _pin_or_net(nl, b)
        if na is None and nb is None and len(labels) > 1:
            continue
        yes = na is not None and na == nb
        L.append(f"{'yes' if yes else 'no'}: {wa} is on {na or 'no net'} and {wb} on {nb or 'no net'} ({lab})")
        net = nl["nets"].get(na or "", {})
        for by in sorted(set(net.get("by") or [])):
            r = hw.rework(ad, by) or {}
            L.append(f"  because: {by} ({r.get('status')}, {r.get('prov')}) changes {na}")
        bare = hw.effective(ad, e.base())["boards"][lab]["netlist"] if e.base() != e else None
        if bare is not None:
            ba, bb = _pin_or_net(bare, a)[0], _pin_or_net(bare, b)[0]
            L.append(f"  without its reworks ({overlay.canon(e.base())}): {'yes' if ba is not None and ba == bb else 'no'}")
        weakest = sorted({(hw.rework(ad, r) or {}).get("prov") or "" for r in e.reworks()} - {""}, key=PROV_ORDER.index)
        L.append(f"  weakest input: {weakest[0] if weakest else 'deterministic (the netlist)'}")
    if info.get("why") == "unit":
        L.append("  on this unit: the configuration is declared; no measurement confirms the connection")
    return "\n".join(L) + "\n"


PROV_ORDER = ["llm-unverified", "engineer-declared", "deterministic", "engineer-confirmed", ""]


def map_block(ad: Path, target: str | None, compact: bool = False) -> list[str]:
    ad = real_ad(ad)
    if not hw.declared(ad):
        return []
    try:
        e, info = hw.resolve(ad, None, target)
    except hw.ConfigError as err:
        return ["## Hardware configuration", str(err)]
    multi = [f"{lab} {'/'.join(boardfiles.revisions(ad, lab))}" for lab in boardfiles.labels(ad) if len(boardfiles.revisions(ad, lab)) > 1]
    on, rws = set(e.reworks()), hw.reworks(ad)
    bits = [f"{len(rws)} reworks ({sum(1 for r in rws if r['id'] in on)} on)" if rws else None,
            f"{len(hw.variants_doc(ad).get('variants') or [])} variants" if hw.variants_doc(ad).get("variants") else None,
            f"{len(hw.units(ad))} units" if hw.units(ad) else None, ("revisions " + ", ".join(multi)) if multi else None]
    if compact:
        return ["## Hardware configuration", config_line(ad, e, info, target, compact=True) + "; `embarch-atlas q hardware` lists the others."]
    L = ["## Hardware configuration", config_line(ad, e, info, target),
         "; ".join(b for b in bits if b) + ". Answers are for this configuration: `--config` (CLI) or `config` (MCP) for "
         "another, `embarch-atlas q hardware` lists them."]
    return L
