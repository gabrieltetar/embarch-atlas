from __future__ import annotations

from pathlib import Path
from typing import Any

from . import circuits, features, groupfile, netalias, roles, supply
from .common import OwnedFileError, sha256_file


def rule_pass(ad: Path, J, log=print, date: str | None = None,
              save_aliases: bool = True) -> tuple[dict[str, dict], dict[str, set[str]], dict[str, Any]]:
    docs: dict[str, dict] = {}
    hubs: dict[str, set[str]] = {}
    stats: dict[str, Any] = {}
    for lab in sorted(J.boards):
        nl = Path(ad) / "boards" / lab / "netlist.json"
        V = roles.load_view(ad, J, lab, log)
        R = roles.board_roles(V)
        roles.write(ad, V, R)
        res = circuits.candidate_groups(V, R)
        doc = groupfile.load(ad, lab)
        aliases = netalias.load(ad, lab)
        renamed = netalias.update(aliases, V.net_pins)
        rep = groupfile.merge(doc, V, res, sha256_file(nl) if nl.is_file() else "none", date, R=R, nets=aliases)
        docs[lab], hubs[lab] = doc, res["hubs"]
        stats[lab] = {**circuits.stats(V, R, res), "merge": rep, "renamed_nets": renamed}
        if save_aliases:
            netalias.save(ad, lab, aliases)
        log(f"groups {lab}: {len(R)} roles, {len(doc['groups'])} groups "
            f"({rep['rewritten']} rule drafts, {rep['kept']} kept), {len(res['not_grouped'])} parts not grouped"
            + (f", empty: {', '.join(rep['empty'])}" if rep["empty"] else "")
            + (f", engineer links carried: {', '.join(f'{a} -> {b}' for a, b in rep['carried'])}" if rep["carried"] else "")
            + (f", ENGINEER LINKS WITH NO SUCCESSOR (kept nowhere): {', '.join(rep['dropped_links'])}" if rep["dropped_links"] else "")
            + (f", auto-named nets renamed: {', '.join(f'{a} -> {b}' for a, b in renamed)}" if renamed else ""))
    return docs, hubs, stats


def chains_of(J, pins: dict, code: dict | None, docs: dict[str, dict], hubs: dict[str, set[str]]) -> dict[str, list[dict]]:
    out = {}
    for lab, doc in docs.items():
        for g in doc["groups"]:
            out[g["id"]] = features.chain(J, pins, code, lab, g, hubs.get(lab, set()))
    return out


def known_ids(J, code: dict | None) -> set[str] | None:
    mods = set(((code or {}).get("modules") or {}).keys())
    if not mods:
        return None
    dts = set()
    for p, n in ((J.dt or {}).get("nodes") or {}).items():
        dts.add(f"dt:{p}")
        for lab in n.get("labels") or []:
            dts.add(f"dt:{lab}")
    return mods | dts


def requirement_ids(J) -> set[str]:
    return {f"req:{r['rid']}" for _doc, r in J.docs.all_records("requirement") if r.get("rid")}


def run(ad: Path, atlas: Path, J, stamp: dict, pins: dict, code: dict | None, log=print, date: str | None = None) -> dict:
    try:
        return _run(ad, atlas, J, stamp, pins, code, log, date)
    except OwnedFileError as e:
        raise SystemExit(f"map step stopped: {e}") from None


def _run(ad: Path, atlas: Path, J, stamp: dict, pins: dict, code: dict | None, log=print, date: str | None = None) -> dict:
    from . import flow
    fdoc = features.load(ad)
    docs, hubs, stats = rule_pass(ad, J, log, date)
    features.strip(docs, fdoc)
    chains = chains_of(J, pins, code, docs, hubs)
    fl = flow.read(atlas)
    flow.extend_chains(chains, fl)
    missing = features.refresh_missing(fdoc, known_ids(J, code), requirement_ids(J))
    derived, rep = features.assign(docs, fdoc, chains)
    derived["links"] = features.derive_links(fdoc, docs, chains, derived["homes"])
    derived["missing"] = missing
    derived["peripherals"] = supply.peripherals(J, pins, code, docs, fdoc, chains, derived["homes"], derived["links"], fl)
    features.strip(docs, fdoc)
    for lab, doc in docs.items():
        groupfile.save(ad, lab, doc)
    if fdoc is not None:
        features.save(ad, fdoc)
    view = {lab: {**doc, "groups": [dict(g) for g in doc["groups"]]} for lab, doc in docs.items()}
    features.overlay(view, None, derived)
    derived["supplies"] = supply.tree(J, view, fdoc, ad)
    modules = sorted(({"id": k, "layer": m.get("layer"), "label": m.get("label")}
                      for k, m in ((code or {}).get("modules") or {}).items()), key=lambda m: m["id"])
    dt_labels = sorted({(n.get("labels") or [p])[0] for p, n in ((J.dt or {}).get("nodes") or {}).items() if n.get("okay", True)})
    features.write_chains(atlas, stamp.get("id", atlas.name), chains, modules, dt_labels, derived)
    flow.place(atlas, flow.feature_view(ad, atlas))
    log(f"features: {len((fdoc or {}).get('features') or [])} features; {len(rep['homed'])} groups homed by their chain, "
        f"{len(rep['unassigned'])} unassigned; {len(derived['supplies'])} supply nets, "
        f"{sum(1 for x in derived['peripherals'] if x['scope'] != 'none')} peripherals reached by a feature")
    return {"boards": stats, "assign": rep, "derived": derived}
