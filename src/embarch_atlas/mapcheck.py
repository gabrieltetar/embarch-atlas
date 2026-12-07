from __future__ import annotations

import collections
import itertools
from pathlib import Path

from . import features, groupfile, roles
from .common import OwnedFileError, read_json, read_jsonl

CHECKS = {
    "part-not-grouped": ("every part is in a circuit group", "boards/*/groups.json, netlist.json"),
    "group-unassigned": ("every circuit group has a feature", "boards/*/groups.json, features.json"),
    "feature-no-module": ("a feature with circuits has a module", "features.json, boards/*/groups.json"),
    "feature-no-circuit": ("a feature with a requirement has a circuit", "features.json, boards/*/groups.json"),
    "requirement-no-feature": ("a firmware-relevant requirement belongs to a feature", "requirement records, features.json"),
    "link-crosses-features": ("a signal net stays inside one product feature", "boards/*/groups.json, features.json, netlist.json"),
    "periph-no-purpose": ("an MCU peripheral enabled in the devicetree serves a feature", "chain.json, dt.json, flow.json, boards/bindings.json"),
    "periph-change-decided": ("a devicetree change the engineer decided is in the build", "chain.json, boards/bindings.json dt_change"),
}
CHECKS["timebase-split"] = ("branches that meet at an outside sink stamp their samples from one clock",
                            "story.json, features.json, chain.json, flow.json")
CHECKS["timebase-shared"] = ("branches that meet at an outside sink: their common clock", "story.json, features.json, chain.json, flow.json")
CHECKS["placement-netlist-differ"] = ("the placement file and the netlist name the same parts", "boards/*/placement.json, netlist.json")
SEVERITY = {"periph-no-purpose": "warning", "timebase-split": "warning"}
SETTLE = {
    "part-not-grouped": "`declare-group <board> <group> --move <ref>`, or leave it: a part no rule placed is not placed by guessing",
    "group-unassigned": "`declare-group <board> <group> --home <feature>`, or the feature draft in a session",
    "feature-no-module": "`declare-feature <feature> --link modules=<code id>`; or the firmware does not touch it yet",
    "feature-no-circuit": "a group's home, or the requirement belongs to another feature",
    "requirement-no-feature": "`declare-feature <feature> --link requirements=req:<rid>`",
    "link-crosses-features": "expected where two features talk; otherwise one of the two groups sits in the wrong feature",
    "periph-no-purpose": "link its devicetree node to the feature that uses it, declare why it stays on (`boards/bindings.json` `dt_intent`), "
                         "or disable it in the devicetree; `story ask` puts it to the engineer",
    "periph-change-decided": "apply the overlay line in the firmware's devicetree; the next build closes it",
    "timebase-split": "stamp every branch's samples from one clock (the kernel uptime, one counter), or tell the sink how to align "
                      "them; a code-level reading: the atlas measures no alignment at run time",
    "timebase-shared": "a code-level reading: the atlas measures no alignment at run time",
    "placement-netlist-differ": "export the placement again from the board's current revision, or name the right file in atlas.toml "
                                "[[boards]] placement; a fiducial or a mechanical part has no net and is expected here",
}


def _finding(cls: str, key: str, summary: str, evidence: list[str]) -> dict:
    return {"class": cls, "key": key, "summary": summary, "evidence": evidence, "check": CHECKS[cls][0],
            "severity": SEVERITY.get(cls, "info"), "settle": SETTLE[cls]}


def periph_evidence(p: dict) -> list[str]:
    ev = [f"enabled at {p.get('enabled_at') or 'an unknown place in the devicetree'}"]
    ev.append("its registers are touched by code" if p.get("touched") else "no code touches its registers")
    if p.get("bench"):
        ev.append(f"used only by shell commands or by code no entry point reaches: {', '.join(p['bench'])}")
    ev.append("searched: feature devicetree nodes and their references, drivers, pins, register access, interrupts, activities")
    return ev


def periph_purpose(chain: dict, out: dict, ran: collections.Counter, passed: collections.Counter) -> None:
    for p in chain.get("peripherals") or []:
        if not p.get("enabled"):
            continue
        ran["periph-no-purpose"] += 1
        if p.get("change"):
            ran["periph-change-decided"] += 1
            name = p["label"] or p["id"][7:]
            out["findings"].append(_finding("periph-change-decided", p["id"],
                                            f"{p['id']} ({name}): the engineer decided status {p['change']['status']}, and this build still enables it",
                                            [p["change"].get("overlay") or "", p["change"].get("basis") or ""] + periph_evidence(p)[:1]))
        if not p.get("warn"):
            passed["periph-no-purpose"] += 1
            continue
        name = p["label"] or p["id"][7:]
        out["findings"].append(_finding("periph-no-purpose", p["id"], f"{p['id']} ({name}) is enabled in the devicetree and serves no feature",
                                        periph_evidence(p)))


def run(ad: Path, atlas: Path | None = None) -> dict:
    out = {"checks": [], "findings": [], "not_run": [], "folded": {}}
    labels = sorted(p.parent.name for p in Path(ad).glob("boards/*/netlist.json"))
    try:
        docs = {lab: groupfile.load(ad, lab) for lab in labels}
        fdoc = features.load(ad)
        features.overlay(docs, fdoc, features.read_chains(atlas))
    except OwnedFileError as e:
        out["not_run"] += [{"check": c[0], "why": str(e)} for c in CHECKS.values()]
        return out
    nls = {}
    for lab in labels:
        try:
            nls[lab] = read_json(Path(ad) / "boards" / lab / "netlist.json")
        except (OSError, ValueError):
            nls[lab] = {}
    ran = collections.Counter()
    passed = collections.Counter()
    chain = features.read_chains(atlas)
    if chain["present"]:
        periph_purpose(chain, out, ran, passed)
    else:
        for cls in ("periph-no-purpose", "periph-change-decided"):
            out["not_run"].append({"check": CHECKS[cls][0], "why": "no chain.json for this atlas yet (`join` writes it)"})
    timebase(ad, atlas, docs, fdoc, chain, out, ran, passed)
    placement_check(ad, labels, out, ran, passed)
    if not any(d["groups"] for d in docs.values()):
        out["not_run"].append({"check": CHECKS["part-not-grouped"][0], "why": "no circuit groups yet (`join` or `groups rules` drafts them)"})
    else:
        for lab in labels:
            held = {m["ref"] for g in docs[lab]["groups"] for m in g["members"] if not m.get("missing")}
            for ref, c in sorted((nls[lab].get("components") or {}).items(), key=lambda kv: roles._natural(kv[0])):
                ran["part-not-grouped"] += 1
                if ref in held:
                    passed["part-not-grouped"] += 1
                    continue
                nets = sorted({p.get("net") for p in (c.get("pins") or {}).values() if p.get("net")})
                if ref.upper().startswith("TP") and nets and all(_ground(n) for n in nets):
                    passed["part-not-grouped"] += 1
                    continue
                out["findings"].append(_finding("part-not-grouped", f"{lab}:{ref}",
                                                f"{lab}:{ref} ({c.get('mpn') or c.get('value') or 'no part number'}) is in no circuit group",
                                                [f"schematic {lab}:{ref} on {', '.join(nets[:4])}"]))
    groups = [(lab, g) for lab, d in docs.items() for g in d["groups"]]
    if not fdoc or not fdoc.get("features"):
        why = "no features yet (`features worklist` drafts them in a session, `declare-feature --new` declares one)"
        for cls in ("group-unassigned", "feature-no-module", "feature-no-circuit", "requirement-no-feature", "link-crosses-features"):
            out["not_run"].append({"check": CHECKS[cls][0], "why": why})
        return _close(out, ran, passed)
    for lab, g in groups:
        ran["group-unassigned"] += 1
        if g.get("home") or g.get("serves"):
            passed["group-unassigned"] += 1
        else:
            out["findings"].append(_finding("group-unassigned", g["id"], f"{g['id']} ({g['name']}) has no home feature and serves none",
                                            [f"{groupfile.path(ad, lab).relative_to(ad)} {g['id']}"]))
    homes = collections.defaultdict(list)
    served = collections.defaultdict(list)
    for lab, g in groups:
        if g.get("home"):
            homes[g["home"]["feature"]].append(g["id"])
        for s in g.get("serves") or []:
            served[s["feature"]].append(g["id"])
    for f in fdoc["features"]:
        kids = [x["id"] for x in fdoc["features"] if x.get("parent") == f["id"]]
        circuits = homes.get(f["id"], []) + [gid for k in kids for gid in homes.get(k, [])]
        if circuits:
            ran["feature-no-module"] += 1
            mods = list(f.get("modules") or []) + [l for x in fdoc["features"] if x["id"] in kids for l in x.get("modules") or []]
            if mods:
                passed["feature-no-module"] += 1
            else:
                out["findings"].append(_finding("feature-no-module", f["id"], f"{f['id']} ({f['name']}) has circuits and no module",
                                                [f"groups {', '.join(circuits[:5])}"]))
        if f.get("requirements"):
            ran["feature-no-circuit"] += 1
            if circuits or served.get(f["id"]):
                passed["feature-no-circuit"] += 1
            else:
                out["findings"].append(_finding("feature-no-circuit", f["id"], f"{f['id']} ({f['name']}) has a requirement and no circuit",
                                                [f"requirements {', '.join(l['id'] for l in f['requirements'][:5])}"]))
    owned = {l["id"] for f in fdoc["features"] for l in f.get("requirements") or []}
    for d, r in _requirements(ad):
        if not r.get("fw_relevant") or not r.get("rid"):
            continue
        ran["requirement-no-feature"] += 1
        if f"req:{r['rid']}" in owned:
            passed["requirement-no-feature"] += 1
        else:
            p = r.get("p")
            out["findings"].append(_finding("requirement-no-feature", f"req:{r['rid']}",
                                            f"req:{r['rid']} is firmware-relevant and no feature owns it",
                                            [f"{d} p{p[0] if isinstance(p, list) and p else p}: {str(r.get('text') or '')[:120]}"]))
    kind = {f["id"]: f["kind"] for f in fdoc["features"]}
    top = {f["id"]: (f.get("parent") or f["id"]) for f in fdoc["features"]}
    for lab in labels:
        owner = {}
        for g in docs[lab]["groups"]:
            h = (g.get("home") or {}).get("feature")
            if h and kind.get(top.get(h, h)) == "product":
                for m in g["members"]:
                    owner[m["ref"]] = (top.get(h, h), g["id"])
        rails = _rails(ad, lab)
        for net, n in sorted((nls[lab].get("nets") or {}).items()):
            if net in rails or _ground(net):
                continue
            feats = {}
            for key in n.get("pins") or []:
                ref = key.rsplit("-", 1)[0]
                if ref in owner:
                    feats.setdefault(owner[ref][0], set()).add(owner[ref][1])
            if not feats:
                continue
            ran["link-crosses-features"] += 1
            if len(feats) == 1:
                passed["link-crosses-features"] += 1
                continue
            out["findings"].append(_finding("link-crosses-features", f"net:{lab}:{net}",
                                            f"net:{lab}:{net} joins features {', '.join(sorted(feats))}",
                                            [f"{f}: {', '.join(sorted(gs))}" for f, gs in sorted(feats.items())]))
    return _close(out, ran, passed)


def branch_stage(c: dict) -> str | None:
    return next((s["at"] for s in c["stages"][1:] if not s["at"].startswith("ext:")), None)


def branch_feature(at: str | None, docs: dict[str, dict]) -> str | None:
    if not at:
        return None
    if at.startswith("feat:"):
        return at
    for d in docs.values():
        for g in d["groups"]:
            if g["id"] == at or at in (g.get("aliases") or []):
                return (g.get("home") or {}).get("feature")
    return None


def timebase(ad: Path, atlas: Path | None, docs: dict[str, dict], fdoc: dict | None, chain: dict, out: dict,
             ran: collections.Counter, passed: collections.Counter) -> None:
    from . import flow, story as storymod
    try:
        doc = storymod.load(ad)
    except OwnedFileError as e:
        for cls in ("timebase-split", "timebase-shared"):
            out["not_run"].append({"check": CHECKS[cls][0], "why": str(e)})
        return
    fans = storymod.fanins(doc)
    fl = flow.read(atlas)
    if not fans or fl is None:
        why = "no two primary chains meet at an outside sink" if not fans else "no flow.json (the build's ELF is not read)"
        for cls in ("timebase-split", "timebase-shared"):
            out["not_run"].append({"check": CHECKS[cls][0], "why": why})
        return
    feats = {f["id"]: f for f in (fdoc or {}).get("features") or []}
    derived = chain.get("links") or {}
    chains = {c["id"]: c for c in doc.get("chains") or []}
    for fan in fans:
        ran["timebase-split"] += 1
        branches = []
        for cid in fan["chains"]:
            at = branch_stage(chains[cid])
            fid = branch_feature(at, docs)
            mods = {l["id"] for l in (feats.get(fid) or {}).get("modules") or []} | \
                {l["id"] for l in (derived.get(fid) or {}).get("modules") or []}
            reads = [r for r in fl.get("clocks") or [] if r["module"] in mods]
            branches.append((cid, at, fid, reads))
        clocks = [sorted({r["clock"] for r in reads}) for _c, _a, _f, reads in branches]
        rows = []
        for cid, at, fid, reads in branches:
            row = [] if reads else [f"{cid} via {fid or at}: no clock read in its modules, so no stamp the atlas can see"]
            for r in reads[:4]:
                where = r.get("at") or {}
                spot = f" ({where.get('path')}, function from line {where.get('line')})" if where.get("path") else ""
                row.append(f"[read] {cid} via {fid}: {r['fn']}{spot} calls {r['reads']}: {r['what']} ({r['clock']})")
            rows.append(row)
        evidence = [line for turn in itertools.zip_longest(*rows) for line in turn if line]
        shared = all(len(c) == 1 for c in clocks) and len({c[0] for c in clocks}) == 1
        said = collections.Counter(chains[cid].get("name") for cid in fan["chains"])
        label = {cid: chains[cid]["name"] if chains[cid].get("name") and said[chains[cid]["name"]] == 1 else cid for cid in fan["chains"]}
        names = " and ".join(f"{label[cid]}: {', '.join(c) or 'no stamp'}" for (cid, *_rest), c in zip(branches, clocks))
        sink = (storymod.sinks(doc).get(fan["sink"]) or {}).get("what") or fan["sink"]
        if shared:
            passed["timebase-split"] += 1
            ran["timebase-shared"] += 1
            out["findings"].append(_finding("timebase-shared", f"timebase:{fan['sink']}",
                                            f"the branches that meet at {sink} stamp their samples from one clock, {clocks[0][0]} ({names}; "
                                            "a code-level reading, not a measured alignment)", evidence))
        else:
            out["findings"].append(_finding("timebase-split", f"timebase:{fan['sink']}",
                                            f"the branches that meet at {sink} are not stamped from one clock: {names}", evidence))


def placement_check(ad: Path, labels: list[str], out: dict, ran: collections.Counter, passed: collections.Counter) -> None:
    if not any((Path(ad) / "boards" / lab / "placement.json").is_file() for lab in labels):
        out["not_run"].append({"check": CHECKS["placement-netlist-differ"][0],
                               "why": "no board names a placement file (atlas.toml [[boards]] placement)"})
        return
    for lab in labels:
        p = Path(ad) / "boards" / lab / "placement.json"
        if not p.is_file():
            continue
        try:
            doc = read_json(p)
        except (OSError, ValueError):
            continue
        ran["placement-netlist-differ"] += 1
        extra, missing = doc.get("not_in_netlist") or [], doc.get("not_placed") or []
        if not extra and not missing:
            passed["placement-netlist-differ"] += 1
            continue
        src = (doc.get("source") or {}).get("file")
        ev = ([f"in {src}, not in the netlist: {', '.join(extra[:12])}" + (" …" if len(extra) > 12 else "")] if extra else []) + \
             ([f"in the netlist, not in {src}: {', '.join(missing[:12])}" + (" …" if len(missing) > 12 else "")] if missing else [])
        out["findings"].append(_finding("placement-netlist-differ", f"placement:{lab}",
                                        f"board {lab}: {len(extra)} placed part(s) the netlist lacks, {len(missing)} netlist part(s) not placed", ev))


def _close(out: dict, ran: collections.Counter, passed: collections.Counter) -> dict:
    for cls, (name, sources) in CHECKS.items():
        if ran[cls] or not any(n["check"] == name for n in out["not_run"]):
            out["checks"].append({"check": name, "sources": sources, "ran": ran[cls], "passed": passed[cls]})
    return out


def _ground(net: str) -> bool:
    from .join import GROUND_RE
    return bool(GROUND_RE.search(net))


def _rails(ad: Path, lab: str) -> set[str]:
    out = set()
    for g in groupfile.load(ad, lab)["groups"]:
        for p in g.get("ports") or []:
            if p.get("dir") == "power":
                out.add(p["net"])
    return out


def _requirements(ad: Path):
    for f in sorted(Path(ad).glob("docs/*/records/*.jsonl")):
        try:
            for r in read_jsonl(f):
                if r.get("kind") == "requirement":
                    yield f.parent.parent.name, r
        except ValueError:
            continue
