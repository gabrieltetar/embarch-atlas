from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import rules, story as storymod
from .addresses import CHANNEL
from .organize import CONNECTOR_REF, ROUND_CAP, Facts

RANK = ("G1", "G10", "G2", "G12", "G11", "G9", "G3", "G4", "G5", "G13", "G14", "G15", "G16", "G7", "G6", "G8", "G17")
FW_GAPS = {"driver-bench-only": "G13", "state-starts-nothing": "G14", "handler-calls-nothing": "G15", "driver-unreached": "G16"}
FW_CAP = 3
FW_TIERS = {"core": 2, "transport": 1}
FW_PLANNED = "fw planned"
FW_BY_DESIGN = "fw by-design"
FIRMWARE_ROOT = "fw:"
DONT_KNOW = "I don't know yet"
POINT = "It exists, I will point to it"
SIZE_FIRST = ("G2", "G12")
EARLIER_BUILD = re.compile(r"\bdescrib\w*\b[^.;]{0,60}?\b(earlier|previous|prior|older|existing|first|initial|legacy|superseded|"
                           r"another|other|poc|proof of concept|prototype)\b", re.I)


def key_of(gap: str, about: list[str], facts: object) -> str:
    return hashlib.sha256(json.dumps([gap, sorted(about), facts], sort_keys=True, default=str).encode()).hexdigest()[:16]


def slug_of(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "feature"


def option(n: int, text: str, applies: list[str] | None = None, recommended: bool = False, why: str | None = None,
           prints: list[str] | None = None, revisit: str | None = None) -> dict:
    return {"n": n, "text": text, "recommended": recommended, "why": why, "applies": list(applies or []),
            "prints": list(prints or []), "revisit": revisit}


def finish(options: list[dict]) -> list[dict]:
    out = [dict(o, n=k + 1) for k, o in enumerate(options)]
    out.append(option(len(out) + 1, DONT_KNOW))
    return out


def question(gap: str, qid: str, about: list[str], ask: str, fact: str, evidence: list[dict], options: list[dict],
             changes: list[str], facts: object, size: int = 0, free_text: bool = False) -> dict:
    return {"id": qid, "gap": gap, "key": key_of(gap, about, facts), "rank": 0, "about": about, "ask": ask, "fact": fact,
            "evidence": evidence, "changes": changes, "options": finish(options), "free_text": free_text,
            "state": "open", "in_round": False, "_size": size}


def feature_size(F: Facts, fid: str) -> int:
    return sum(len(F.groups[g][1]["members"]) for g in F.feature_groups(fid))


def g1(F: Facts, doc: dict | None, ad: Path) -> list[dict]:
    if doc and doc.get("purpose"):
        return []
    reqs = len(_requirements(ad))
    return [question("G1", "q:purpose", ["product"], "In one sentence, what is this product for?",
                     f"No purpose is cited yet; the atlas holds {reqs} requirement records.",
                     [{"search": "requirement records and the PRD pages", "found": reqs}], [], ["the purpose line", "the core"],
                     {"requirements": reqs}, free_text=True)]


def g10_g9(F: Facts, doc: dict | None, org: dict) -> list[dict]:
    out = []
    views = {c["id"]: c for c in org.get("chains") or []}
    for c in (doc or {}).get("chains") or []:
        labels = [s["label"] for s in c["stages"]]
        if c.get("primacy") == "primary" and not c.get("made_at"):
            opts = [option(0, f"After \"{l}\"", [f"made_at {c['id']}={l}"]) for l in labels[1:-1]]
            out.append(question("G10", f"q:made-at:{c['id']}", [c["id"]], f"Chain {c['name']}: after which stage does the result only travel?",
                                f"{c['name']} names no made_at, so the core test cannot be asked.",
                                [{"chain": c["id"], "stages": labels}], opts, ["the core", "where each core tile sits"], {"stages": labels}))
        v = views.get(c["id"]) or {}
        if c.get("primacy") == "primary" and not v.get("pivot"):
            opts = [option(0, f"\"{s['label']}\" ({s['at']})", [f"pivot {c['id']}={s['at']}"]) for s in c["stages"][1:-1]]
            out.append(question("G9", f"q:pivot:{c['id']}", [c["id"]], f"Chain {c['name']}: which stage is where it crosses the MCU?",
                                f"No stage of {c['name']} is an MCU peripheral, the MCU's group or its feature, and none is named as the pivot.",
                                [{"search": "the chain's stages against the MCU's peripherals, group and feature"}], opts,
                                ["which side of the origin its tiles take"], {"stages": [s["at"] for s in c["stages"]]}))
    return out


def g2(F: Facts, doc: dict | None, org: dict) -> list[dict]:
    out = []
    tiers = (doc or {}).get("tiers") or {}
    for fid, t in (org.get("tiers") or {}).items():
        if fid in tiers and tiers[fid].get("cites") or fid in tiers and tiers[fid].get("prov") in storymod.ENGINEER:
            continue
        f = F.feats.get(fid) or {}
        hints = t.get("hints") or []
        firsts = [h["tier"] for h in hints]
        opts = []
        for k, tier in enumerate(dict.fromkeys(firsts + [x for x in ("core", "transport", "interface", "power", "platform", "service")
                                                      if x not in firsts])):
            rule = next((h["rule"] for h in hints if h["tier"] == tier), None)
            opts.append(option(0, f"{tier}: {storymod.VOCAB_TIERS[storymod.TIER_ORDER[tier] - 1]['test'].lower()}",
                               [f"tier {fid}={tier}"], recommended=k == 0 and bool(rule), why=rule))
        out.append(question("G2", f"q:tier:{fid}", [fid], f"{f.get('name', fid)}: which tier is it?",
                            f"{f.get('name', fid)} has no cited tier" + (f"; the rules hint {', '.join(firsts)}." if firsts else "."),
                            [{"hints": hints}], opts[:4], ["the zone its tile sits in"], {"feature": fid}, feature_size(F, fid)))
    return out


def g12(F: Facts) -> list[dict]:
    out = []
    shared = sorted(p["id"] for p in F.periphs.values() if p.get("scope") in ("shared", "none"))
    for f in F.fdoc["features"]:
        if f.get("parent"):
            continue
        fam = [f["id"]] + [x["id"] for x in F.fdoc["features"] if x.get("parent") == f["id"]]
        reached = any(any(x["id"] in fam for x in p.get("features") or []) for p in F.periphs.values())
        if F.feature_groups(f["id"]) or reached:
            continue
        opts = [option(0, f"{pid} carries it", [f"link {f['id']} dt={_node_label(F, pid)}"]) for pid in shared[:2] if _node_label(F, pid)]
        opts.append(option(0, POINT))
        out.append(question("G12", f"q:hardware:{f['id']}", [f["id"]],
                            f"The atlas found no hardware for {f['name']} in the devicetree and the build's peripherals. Which peripheral or part carries it?",
                            f"{f['name']} has no circuit group, no sub-feature with one, and reaches no MCU peripheral.",
                            [{"search": "its groups, its devicetree links and every peripheral in use"}], opts,
                            ["a block inside its tile instead of a card"], {"feature": f["id"]}, 0))
    return out


def _node_label(F: Facts, pid: str) -> str | None:
    node = (F.periphs.get(pid) or {}).get("node")
    return next((f"dt:{lab}" for lab, p in F.label_path.items() if p == node), None) if node else None


def g11(F: Facts, origin: dict | None) -> list[dict]:
    if not origin or origin["rung"] == 1 or "two parts" not in origin["reason"] and origin["rung"] != 2:
        return []
    if origin["rung"] == 2:
        prints = [f"embarch-atlas declare-feature mcu-platform --new --name \"MCU platform\" --kind commons",
                  f"embarch-atlas declare-group {origin['entity'].split(':')[1]} {origin['entity'].rsplit(':', 1)[1]} --home mcu-platform",
                  "embarch-atlas declare-story --tier feat:mcu-platform=platform"]
        opts = [option(0, "Give the MCU's own circuits a platform feature (prints the commands)", [], True,
                       "the origin is then a tile of its own", prints=prints),
                option(0, "Keep the MCU in its core feature: an origin card stands at the origin", ["note origin-card"])]
    else:
        opts = [option(0, "Name the MCU in atlas.toml [mcu] part", [], True, prints=["edit atlas.toml: [mcu] part = \"<part number>\""])]
    return [question("G11", "q:origin", [origin["entity"]], "Where does the map's origin go?", origin["reason"],
                     [{"rung": origin["rung"]}], opts, ["the origin of every position on the map"], {"rung": origin["rung"], "reason": origin["reason"]})]


def g3_g4(F: Facts, doc: dict | None, ad: Path) -> list[dict]:
    out = []
    history = {(h["doc"], h.get("p")) for h in (doc or {}).get("history") or []}
    product_docs = {r["doc"] for r in _requirements(ad)} | _product_docs(ad)
    stale: dict[tuple, list[dict]] = {}
    for r in _records(ad, "quirk"):
        if r.get("class") not in ("provenance", "doc-artefact") or r.get("doc") not in product_docs:
            continue
        if not EARLIER_BUILD.search(str(r.get("text") or "")):
            continue
        d, pages = r.get("doc"), _pages(r.get("p"))
        if pages and all((d, p) in history for p in pages):
            continue
        stale.setdefault((d, tuple(pages)), []).append(r)
    for (d, pages), recs in sorted(stale.items(), key=lambda x: (str(x[0][0]), x[0][1])):
        p = pages[0] if pages else None
        text = " ".join(str(r.get("text")).rstrip(".") + "." for r in recs)
        span = f"p.{p}" if len(pages) < 2 else f"p.{pages[0]}-{pages[-1]}"
        out.append(question("G3", f"q:stale:{d}:{p}", [f"{d}:{x}" for x in pages] or [d], f"{d} {span}: {text} Treat that section as history?",
                            text, [{"doc": d, "p": x} for x in pages],
                            [option(0, "Yes: it describes an earlier design", [f"history {d}:{x}" for x in pages] or [f"history {d}"], True,
                                    "a quirk record says so"),
                             option(0, "No: it holds for this product today", ["note holds"])],
                            ["requirement links drafted from it", "the coverage checks"],
                            {"doc": d, "p": p, "text": text if len(recs) > 1 else recs[0].get("text"), "key": storymod.doc_key(ad, d)}))
    req_feat = {}
    for f in F.fdoc["features"]:
        for l in f.get("requirements") or []:
            req_feat.setdefault(l["id"], set()).add(F.top.get(f["id"], f["id"]))
    tiers = (doc or {}).get("tiers") or {}
    for r in _records(ad, "conflict"):
        rids = [str(x).rsplit(":", 1)[-1].rsplit(".", 1)[-1] for x in r.get("refs") or []]
        feats = {f for rid in rids for f in req_feat.get(f"req:{rid}", ())}
        if not any(tiers.get(f, {}).get("tier") in ("core", "transport") for f in feats):
            continue
        out.append(question("G4", f"q:conflict:{r.get('id')}", [f"req:{x}" for x in rids], f"{r.get('doc')}: {r.get('text')}. Which holds today?",
                            str(r.get("text")), [{"doc": r.get("doc"), "p": _page(r.get("p")), "refs": r.get("refs")}],
                            [option(0, f"The statement on p.{_page(r.get('p'))}", ["note first"], revisit="the conflict record"),
                             option(0, "The other statement", ["note second"], revisit="the conflict record")],
                            ["the chains and tiers drafted from those pages"], {"text": r.get("text"), "key": storymod.doc_key(ad, str(r.get("doc")))}))
    return out


def _power_gap(F: Facts, c: dict, a: dict, b: dict) -> dict:
    ga, gb = set(F.stage_groups(a["resolved"])), set(F.stage_groups(b["resolved"]))
    rails = [s for s in F.chain.get("supplies") or [] if not s.get("source") and not s.get("bus")
             and set(s.get("consumers") or []) & ga
             and set(s.get("consumers") or []) & gb - set(s.get("one_way") or [])]
    names = [s["net"][4:] for s in rails]
    fact = f"The atlas found no supply net that a group of {a['at']} drives and a group of {b['at']} takes" + (
        f"; {', '.join(names)} {'joins' if len(names) == 1 else 'join'} them but"
        f" {'has' if len(names) == 1 else 'have'} no proven source." if names else ".")
    opts = [option(0, f"Yes, through {s['net'][4:]}: its source closes this hop (answer q:supply:{s['net']})", ["note exists"],
                   k == 0, "a rail with no proven source leaves the hop open" if k == 0 else None,
                   revisit=f"the source of {s['net'][4:]}")
            for k, s in enumerate(rails[:2])]
    if not opts:
        opts = [option(0, "Yes, through a rail the atlas does not see; I will name it", ["note exists"], True,
                       "a power path through a part with no datasheet is common", revisit="a supply between the two")]
    opts.append(option(0, f"No: drop the stage \"{b['label']}\" (prints the command)", [],
                       prints=[f"edit story.json: remove stage {b['at']} from {c['id']}"]))
    return question("G5", f"q:hop:{c['id']}:{b['label']}", [a["at"], b["at"]],
                    f"No supply the atlas proves runs from {a['at']} to {b['at']}. Does power pass from \"{a['label']}\" to \"{b['label']}\"?",
                    fact, [{"search": "supply nets: sources, drivers, consumers; containment"}, {"rails": names}], opts,
                    ["the break in the chain ribbon"], {"chain": c["id"], "from": a["at"], "to": b["at"]})


def flight_candidates(flight: dict | None, chain: str, stage: int) -> list[dict]:
    out = []
    for r in (flight or {}).get("refs") or []:
        for c in r.get("closes") or []:
            if c["chain"] == chain and c["stage"] == stage:
                out.append({"ref": r["ref"], "tip": r["tip"], "evidence": c["evidence"], "basis": c["basis"],
                            "_row": r})
    out.sort(key=lambda c: (c["evidence"] == "both-sides", c["_row"]["state"] != "in-flight",
                            "".join(chr(255 - ord(ch)) for ch in c["_row"]["last_commit"]), c["ref"]))
    return out


def _flight_sentence(c: dict) -> str:
    r = c["_row"]
    if r["state"] == "landed-unbuilt":
        return f"The trunk `{r['ref']}` ({r['ahead']} commits this atlas lacks, not built) closes it by text: {c['basis']}."
    built = "built" if c["evidence"] == "built" else "not built"
    return f"Branch `{r['ref']}` ({r['ahead']} commits, last {r['last_commit']}, {built}): {c['basis']}."


def g5(F: Facts, doc: dict | None, org: dict, flight: dict | None = None) -> list[dict]:
    out = []
    kinds = {c["id"]: c.get("kind") for c in (doc or {}).get("chains") or []}
    for c in org.get("chains") or []:
        for k in range(1, len(c["stages"])):
            a, b = c["stages"][k - 1], c["stages"][k]
            if b["hop"] is not None or b["missing"] or a["missing"]:
                continue
            if kinds.get(c["id"]) == "power":
                out.append(_power_gap(F, c, a, b))
                continue
            fact = f"The atlas found no shared net, no MCU pin, no devicetree link and no call in the call graph between {a['at']} and {b['at']}."
            cands = flight_candidates(flight, c["id"], k)
            strong = [x for x in cands if x["evidence"] in ("link", "built")]
            point = option(0, POINT, ["note exists"], not cands or not strong, "a link outside the atlas (a queue, a callback) is common",
                           revisit="a call or net between the two")
            drop = option(0, f"No: drop the stage \"{b['label']}\" (prints the command)", [],
                          prints=[f"edit story.json: remove stage {b['at']} from {c['id']}"])
            opts = [point, drop]
            if cands:
                top = strong[0] if strong else cands[0]
                fact += " " + _flight_sentence(top)
                fly = option(0, f"It is in flight on `{top['ref']}`", [f"flight {top['ref']} {top['tip']} {top['evidence']}"],
                             bool(strong), "the branch names both sides" if strong else None,
                             revisit="when a build has the hop, or the branch is gone")
                if strong:
                    opts = [fly, dict(point, recommended=False, why=None), drop]
                else:
                    opts = [point, fly, drop]
            q = question("G5", f"q:hop:{c['id']}:{b['label']}", [a["at"], b["at"]],
                         f"Nothing in the atlas links {a['at']} to {b['at']}. Does the result pass from \"{a['label']}\" to \"{b['label']}\"?",
                         fact, [{"search": "nets, mated connectors, MCU pins, devicetree uses, the call graph"}], opts,
                         ["the break in the chain ribbon"], {"chain": c["id"], "from": a["at"], "to": b["at"]})
            if cands:
                q["flight"] = [{k2: v for k2, v in x.items() if k2 != "_row"} for x in cands[:4]]
            out.append(q)
    return out


def g7(F: Facts, doc: dict | None) -> list[dict]:
    out = []
    for fid, t in ((doc or {}).get("tiers") or {}).items():
        for also in t.get("also") or []:
            if storymod.TIER_ORDER.get(also, 0) <= storymod.TIER_ORDER.get(t["tier"], 0):
                continue
            out.append(question("G7", f"q:double:{fid}:{also}", [fid], f"{fid} passes two tier tests, {t['tier']} and {also}. Split it?",
                                f"The draft tiers it {t['tier']} and records {also} as also.", [{"tier": t["tier"], "also": also}],
                                [option(0, f"Keep one feature, tier {t['tier']}", ["note keep"], True),
                                 option(0, f"Split the {also} part into a feature of its own (prints the commands)", [],
                                        prints=[f"embarch-atlas declare-feature {fid[5:]}-{also} --new --parent none",
                                                f"embarch-atlas declare-story --tier feat:{fid[5:]}-{also}={also}"])],
                                ["one tile, or two"], {"tier": t["tier"], "also": also}))
    return out


def g6(F: Facts) -> list[dict]:
    out = []
    for gid, (board, g) in sorted(F.groups.items()):
        if g.get("home") or g.get("serves") or not F.feats:
            continue
        links = F.group_chain(gid)
        pins = sorted({l["to"][4:] for l in links if l["kind"] == "pin"})
        nets = sorted(p["net"] for p in g.get("ports") or [] if p.get("dir") != "power")
        if not pins and not any(l["kind"] in ("dt", "driver") for l in links):
            continue
        roles = F.roles.get(board) or {}
        kinds = {((m.get("role") or roles.get(m["ref"]) or {}).get("kind")) for m in g["members"]}
        anchors = g.get("anchors") or []
        used = any(l["kind"] in ("dt", "bind") for l in links)
        connector = any(CONNECTOR_REF.match(a) for a in anchors)
        net_key = nets[0] if nets else (pins[0] if pins else gid.rsplit(":", 1)[1])
        base = slug_of(re.split(r"_", nets[0])[0] if connector and nets else (nets[0] if nets else net_key))
        slug = f"{base}-connector" if connector else base
        name = g.get("name") or gid
        opts = []
        if "indicator" in kinds or "button" in kinds:
            opts.append(option(0, f"A person sees or operates it: a new feature \"{slug}\", tier interface",
                               [f"new {slug}", f"home {gid}={slug}", f"tier feat:{slug}=interface"], True, "its role is a button or an indicator"))
        if not used:
            opts.append(option(0, f"The product does not use it: a new feature \"{slug}\", tier dormant",
                               [f"new {slug}", f"home {gid}={slug}", f"tier feat:{slug}=dormant"], not opts,
                               "no devicetree use reaches its pins"))
        opts.append(option(0, "Bring-up or factory only: a new feature, tier service",
                           [f"new {slug}", f"home {gid}={slug}", f"tier feat:{slug}=service"]))
        if not used:
            opts.append(option(0, POINT, ["note exists"], revisit="a devicetree use of its pins"))
        absence = "no devicetree use reaches its pins" if not used else "no feature lists what its chain reaches"
        pin_text = f", MCU pin {', '.join(pins[:3])}" if pins else ""
        out.append(question("G6", f"q:orphan:net:{board}:{net_key}", [gid],
                            f"{name} hangs on {', '.join(nets[:3]) or 'no signal net'}{pin_text}. What is it for?",
                            f"The atlas found {absence} in the devicetree and the call graph, and no feature takes it.",
                            [{"search": "devicetree uses of its MCU pins, the features' links"}, {"pins": pins}], opts[:4],
                            ["where it is drawn", "its tier"], {"members": sorted(m["ref"] for m in g["members"]), "nets": nets}))
    for s in F.chain.get("supplies") or []:
        if s.get("source") or s.get("bus") or s.get("fed_from") or s.get("off_board"):
            continue
        drivers = s.get("drivers") or []
        if s.get("onboard") is False:
            name = s["net"][4:]
            out.append(question("G6", f"q:supply:{s['net']}", [s["net"]], f"{name} has no on-board source. Is that intended?",
                                f"Only pass-through switches touch it ({', '.join(s['pass_through'])}), and their other sides leave the board; "
                                "no rail of this board and no power_feeds entry reaches it.",
                                [{"search": "datasheet pin records, power inductors, diodes and switches from this board's rails, power_feeds"},
                                 {"pass_through": s["pass_through"]}],
                                [option(0, "Intended: energy only enters from off the board (a neighbour), and nothing here drives it",
                                        [f"offboard {s['net']}"]),
                                 option(0, "Not intended: a part of this board should drive it (a design gap to track)", ["note gap"],
                                        revisit="a part of this board that drives it")],
                                ["the enables edges it carries", "whether the map shows it as a gap"], {"net": s["net"], "consumers": s.get("consumers")}))
            continue
        opts = []
        if len(drivers) > 1:
            opts.append(option(0, "Each of them drives it in turn: a shared bus with no single source", [f"bus {s['net']}"], True,
                               f"{len(drivers)} groups have a supply output on it"))
        opts += [option(0, f"{_group_name(F, gid)} ({gid}) makes it", [f"feed {s['net']}={gid}"]) for gid in s.get("candidates") or []]
        if not drivers:
            opts.append(option(0, "A connector feeds it (prints the power_feeds entry to add)", [],
                               prints=[f"boards/system.json power_feeds: {{\"net\": \"{s['net'].split(':', 2)[2]}\", \"from\": \"<connector>\"}}"]))
        fact = (f"{len(drivers)} groups have a supply output on it: {', '.join(drivers)}." if drivers else
                "No pin on it is a supply output by a datasheet record, by its name or past a power inductor, and power_feeds does not name it.")
        ask = (f"{s['net'][4:]} has several sources. Which one makes it?" if drivers else
               f"{s['net'][4:]} has no proven source. Which part makes it?")
        out.append(question("G6", f"q:supply:{s['net']}", [s["net"]], ask, fact,
                            [{"search": "datasheet pin records, pin names, power inductors, boards/system.json power_feeds"},
                             {"candidates": s.get("candidates") or []}],
                            opts[:4], ["the enables edges it carries"], {"net": s["net"], "consumers": s.get("consumers")}))
    return out


def _group_name(F: Facts, gid: str) -> str:
    hit = F.groups.get(gid)
    return (hit[1].get("name") if hit else None) or gid


def g8(F: Facts, doc: dict | None) -> list[dict]:
    out = []
    for e in (doc or {}).get("outputs") or []:
        if e.get("to") or e.get("role") == "sink":
            continue
        out.append(question("G8", f"q:receiver:{e['id']}", [e["id"]], f"Who receives {e.get('what') or e['id']}?",
                            f"{e['id']} names no receiver.", [{"output": e["id"]}],
                            [option(0, "A phone app", ["note phone app"]), option(0, "A PC tool", ["note PC tool"]),
                             option(0, "A gateway", ["note gateway"])], ["the last chip of the chain"], {"output": e["id"]}))
    return out


def _periph_name(p: dict) -> str:
    return p.get("label") or p["id"][7:]


def g17(F: Facts) -> list[dict]:
    from .mapcheck import periph_evidence
    warned = [p for _pid, p in sorted(F.periphs.items()) if p.get("warn")]
    own = [p for p in warned if str(p.get("enabled_at") or "").startswith(FIRMWARE_ROOT)]
    vendor = [p for p in warned if p not in own]
    out = []
    for p in own:
        name = _periph_name(p)
        out.append(question("G17", f"q:periph:{p['id'][7:]}", [p["id"]],
                            f"{name} ({p['id'][7:]}) is enabled in the devicetree and serves no feature the atlas can trace. Is it needed?",
                            "; ".join(periph_evidence(p)) + ".", [{"search": periph_evidence(p)[-1][10:]}],
                            [option(0, "Yes, a feature uses it: link its node to that feature (prints the command)", [],
                                    True, "the firmware's own devicetree turns it on, so someone meant it",
                                    prints=[f"embarch-atlas declare-feature <feature> --link dt=dt:{name}"]),
                             option(0, "Yes, with no feature of its own: record why it stays on", [f"intent {name}=needed with no feature of its own"]),
                             option(0, "No: disable it in the devicetree (records the decision, prints the overlay line)", [f"change {name}=disabled"],
                                    prints=[f"&{name} {{ status = \"disabled\"; }};"])],
                            ["its warning mark on the map", "the periph-no-purpose finding"], {"periph": p["id"]}))
    if vendor:
        names = [_periph_name(p) for p in vendor]
        out.append(question("G17", "q:periph:vendor-defaults", [p["id"] for p in vendor],
                            f"{len(vendor)} peripherals are enabled by the vendor's devicetree and serve no feature the atlas can trace: "
                            f"{', '.join(names)}. Are they needed?",
                            "Each is turned on outside the firmware's own devicetree; "
                            + ("none" if not any(p.get("touched") for p in vendor) else "only " + ", ".join(
                                _periph_name(p) for p in vendor if p.get("touched")))
                            + " has registers touched by code. Searched: feature devicetree nodes and their references, drivers, pins, "
                              "register access, interrupts, activities.",
                            [{"enabled_at": {_periph_name(p): p.get("enabled_at") for p in vendor}}],
                            [option(0, "Yes, the SoC or its toolchain needs them: record that they stay on",
                                    [f"intent {n}=a vendor default the SoC needs" for n in names], True,
                                    "turning off a vendor default needs the vendor's word"),
                             option(0, "Some are not needed: disable those in the devicetree (prints the overlay lines)", [],
                                    prints=[f"&{n} {{ status = \"disabled\"; }};" for n in names])],
                            ["their warning marks on the map", "the periph-no-purpose findings"], {"periphs": [p["id"] for p in vendor]}))
    return out


def _module_features(F: Facts) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    dev_driver = {d["dt"]: d.get("driver") for d in (getattr(F, "flow", None) or {}).get("devices") or []}
    for f in F.fdoc["features"]:
        top = F.top.get(f["id"], f["id"])
        for link in f.get("modules") or []:
            if not link.get("missing"):
                out.setdefault(link["id"], set()).add(top)
        for link in f.get("dt") or []:
            if dev_driver.get(link["id"]) and not link.get("missing"):
                out.setdefault(dev_driver[link["id"]], set()).add(top)
    for fid, kinds in ((F.chain or {}).get("links") or {}).items():
        for link in kinds.get("modules") or []:
            out.setdefault(link["id"], set()).add(F.top.get(fid, fid))
    for gid, (_b, g) in F.groups.items():
        home = (g.get("home") or {}).get("feature")
        if not home:
            continue
        for link in F.group_chain(gid):
            if link["to"].startswith("code:") and link["kind"] in ("driver", "user"):
                out.setdefault(link["to"], set()).add(F.top.get(home, home))
    for p in F.periphs.values():
        tops = {F.top.get(x["id"], x["id"]) for x in p.get("features") or []}
        if tops and p.get("scope") == "dedicated":
            for m in F.periph_modules(p["id"]):
                out.setdefault(m, set()).update(tops)
    return out


def _fw_tier(org: dict, fid: str | None) -> str | None:
    return ((org.get("tiers") or {}).get(fid) or {}).get("tier") if fid else None


def firmware_home(F: Facts, org: dict, finding: dict, mod_feats: dict[str, set[str]]) -> tuple[str | None, str | None, bool]:
    fl = getattr(F, "flow", None) or {}
    gap = FW_GAPS[finding["class"]]
    if gap == "G14":
        m = next((x for x in fl.get("machines") or [] if any(s["id"] == finding["key"] for s in x["states"])), None)
        if not m or not str(m.get("module") or "").startswith("code:" + FIRMWARE_ROOT):
            return None, None, False
        feats = sorted(mod_feats.get(m["module"]) or (), key=lambda f: (-FW_TIERS.get(_fw_tier(org, f) or "", 0), f))
        if not feats:
            return None, m["id"], True
        return feats[0], m["id"], _fw_tier(org, feats[0]) in FW_TIERS
    if gap == "G15":
        act = next((a for a in fl.get("activities") or [] if a["id"] == finding["key"]), None)
        fid = F.top.get(act["feature"], act["feature"]) if act and act.get("feature") else None
        return fid, None, _fw_tier(org, fid) in FW_TIERS
    feats = sorted(mod_feats.get(finding["key"]) or (), key=lambda f: (-FW_TIERS.get(_fw_tier(org, f) or "", 0), f))
    fid = feats[0] if feats else None
    return fid, None, _fw_tier(org, fid) in FW_TIERS


def _fw_name(F: Facts, key: str) -> str:
    if key.startswith("st:"):
        return key.rsplit(":", 1)[-1]
    if key.startswith("act:"):
        act = next((a for a in (getattr(F, "flow", None) or {}).get("activities") or [] if a["id"] == key), None)
        return (act or {}).get("name") or key[4:]
    return key.rstrip("/").rsplit("/", 1)[-1]


FW_TEXT = {
    "G13": ("{n} of {where} {verb} reached only from shell commands: {names}. Why?",
            "The image holds no product entry point that reaches {names}; each is reached from a bench command only.",
            [("The product code is not written yet", [FW_PLANNED], True, "a bench command written first is how bring-up usually starts", None),
             ("It is started from the application; I will point to it", ["note exists"], False, None, "a product entry that reaches it"),
             ("Bench only, by design", [FW_BY_DESIGN], False, None, None)], "driver"),
    "G14": ("{n} of {where} {verb} nothing: {names}. Why?",
            "The entry, run and exit functions of {names} reach no module outside the state machine's own.",
            [("Not written yet", [FW_PLANNED], True, "a state machine is often laid out before its states do anything", None),
             ("It only waits, by design", [FW_BY_DESIGN], False, None, None),
             ("It starts something I will point to", ["note exists"], False, None, "a call from the state to another module")], "state"),
    "G15": ("{n} of {where} {verb} nothing outside {its} module: {names}. Why?",
            "The image holds no call from {names} into another module.",
            [("Not written yet", [FW_PLANNED], True, "a handler is often registered before it is filled in", None),
             ("A stub, by design", [FW_BY_DESIGN], False, None, None)], "handler"),
    "G16": ("{n} of {where} {verb} built and no entry point reaches {them}: {names}. Is {its} user missing?",
            "No entry point in the image reaches {names}; each is linked into the build.",
            [("Its user is not written yet", [FW_PLANNED], True, "a driver is often brought up before the code that uses it", None),
             ("It is used from somewhere the atlas cannot follow; I will point to it", ["note exists"], False, None,
              "a call the image shows into it"),
             ("It is built for another target or configuration, on purpose", [FW_BY_DESIGN], False, None, None)], "driver"),
}
FW_VERB = {"G13": ("is", "are"), "G14": ("starts", "start"), "G15": ("calls", "call"), "G16": ("is", "are")}


def firmware_questions(F: Facts, doc: dict | None, org: dict) -> list[dict]:
    fl = getattr(F, "flow", None) or {}
    mod_feats = _module_features(F)
    folds: dict[tuple[str, str | None, str | None], list[str]] = {}
    for finding in fl.get("findings") or []:
        if finding["class"] not in FW_GAPS:
            continue
        fid, machine, ask = firmware_home(F, org, finding, mod_feats)
        if ask:
            folds.setdefault((FW_GAPS[finding["class"]], fid, machine), []).append(finding["key"])
    out = []
    for (gap, fid, machine), keys in sorted(folds.items(), key=lambda t: (t[0][0], t[0][1] or "", t[0][2] or "")):
        keys = sorted(set(keys))
        ask_t, fact_t, opts, noun = FW_TEXT[gap]
        n = len(keys)
        names = ", ".join(_fw_name(F, k) for k in keys)
        owner = (F.feats.get(fid) or {}).get("name", fid) if fid else (machine or "the firmware")[3:]
        counted = f"{n} {noun}{'s' if n > 1 else ''}"
        where = f"{owner}" if gap != "G14" or fid else f"the state machine {owner}"
        text = ask_t.format(n=counted, where=where, verb=FW_VERB[gap][n > 1], names=names, its="its" if n == 1 else "their",
                            them="it" if n == 1 else "them")
        text = text[0].upper() + text[1:]
        fact = fact_t.format(names=names) + " This is what the image holds, never a claim about run time."
        anchor = fid or machine
        q = question(gap, f"q:fw:{gap.lower()}:{(anchor or 'origin').split(':', 1)[1]}", [anchor] + keys, text, fact,
                     [{"search": "the image's entry points, the calls they reach and the reach class of each module"}, {"keys": keys}],
                     [option(0, t, applies, rec, why, revisit=rev) for t, applies, rec, why, rev in opts],
                     ["the mark on the map: not written yet turns it grey, by design removes it"], {"gap": gap, "keys": keys},
                     FW_TIERS.get(_fw_tier(org, fid) or "", 2 if machine else 0))
        out.append(q)
    return out


def fw_marks(F: Facts, doc: dict | None, qs: list[dict]) -> list[dict]:
    answers = (doc or {}).get("answers") or {}
    out = []
    for finding in (getattr(F, "flow", None) or {}).get("findings") or []:
        gap = FW_GAPS.get(finding["class"])
        if not gap:
            continue
        q = next((x for x in qs if x["gap"] == gap and finding["key"] in x["about"][1:]), None)
        applied = set((answers.get(q["key"]) or {}).get("applied") or []) if q and q["state"] == "answered" else set()
        mark = "planned" if FW_PLANNED in applied else "none" if FW_BY_DESIGN in applied else "warn"
        out.append({"key": finding["key"], "gap": gap, "class": finding["class"], "mark": mark, "question": q["id"] if q else None})
    return sorted(out, key=lambda m: (m["gap"], m["key"]))


def detect(F: Facts, doc: dict | None, org: dict, origin: dict | None, ad: Path, flight: dict | None = None) -> list[dict]:
    qs = g1(F, doc, ad) + g10_g9(F, doc, org) + g2(F, doc, org) + g12(F) + g11(F, origin) + g3_g4(F, doc, ad) + g5(F, doc, org, flight) \
        + firmware_questions(F, doc, org) + g7(F, doc) + g6(F) + g8(F, doc) + g17(F)
    return rank(qs, doc, flight)


LANDED_NOTE = "landed; update the atlas (`embarch-atlas update`)"
GONE_NOTE = "the branch that answered this no longer exists"


def rank(qs: list[dict], doc: dict | None, flight: dict | None = None) -> list[dict]:
    answers = (doc or {}).get("answers") or {}
    by_q = {a.get("question"): k for k, a in answers.items()}
    order = {g: k for k, g in enumerate(RANK)}
    fw = set(FW_GAPS.values())
    qs.sort(key=lambda q: (order[q["gap"]] if q["gap"] not in fw else order["G13"], -q["_size"] if q["gap"] in SIZE_FIRST or q["gap"] in fw else 0,
                           order[q["gap"]], q["id"]))
    shown = fw_shown = 0
    for k, q in enumerate(qs):
        q["rank"] = k + 1
        a = answers.get(q["key"])
        fl = ((flight or {}).get("answers") or {}).get(q["key"]) if a and a.get("state") == "in-flight" else None
        if a and fl and fl["state"] == "gone":
            q["state"] = "reopened"
            q["note"] = GONE_NOTE
        elif a:
            q["state"] = "dont-know" if a.get("dont_know") else "answered"
            if fl and fl["state"] == "landed":
                q["note"] = LANDED_NOTE
        elif q["id"] in by_q:
            q["state"] = "reopened"
        if q["state"] in ("open", "reopened") and shown < ROUND_CAP and (q["gap"] not in fw or fw_shown < FW_CAP):
            q["in_round"] = True
            shown += 1
            fw_shown += q["gap"] in fw
        del q["_size"]
    return qs


def checks(F: Facts, doc: dict | None, org: dict) -> list[dict]:
    out = []
    idle = set(org.get("unused") or [])
    for fid, t in ((doc or {}).get("tiers") or {}).items():
        if fid not in F.feats:
            continue
        if t.get("tier") == "dormant" and fid not in idle:
            out.append({"class": "dormant-in-use", "key": f"dormant-in-use:{fid}", "about": [fid],
                        "summary": f"{fid} is dormant by the story, and this build's devicetree uses its pins"})
    for fid in sorted(idle):
        if fid.startswith("feat:") and ((doc or {}).get("tiers") or {}).get(fid, {}).get("tier") not in ("dormant",):
            out.append({"class": "unused-not-dormant", "key": f"unused-not-dormant:{fid}", "about": [fid],
                        "summary": f"no devicetree use reaches {fid} in this build, and the story does not call it dormant"})
    return out


def _product_docs(ad: Path) -> set[str]:
    from .common import read_json
    out = set()
    for meta in Path(ad).glob("docs/*/doc.json"):
        try:
            if str(read_json(meta).get("kind") or "").lower() in ("prd", "design", "spec"):
                out.add(meta.parent.name)
        except (OSError, ValueError):
            continue
    return out


def _pages(p) -> list[int]:
    return sorted({x for x in (p if isinstance(p, list) else [p]) if isinstance(x, int)})


def _page(p) -> int | None:
    if isinstance(p, list):
        p = p[0] if p else None
    return p if isinstance(p, int) else None


def _records(ad: Path, kind: str) -> list[dict]:
    from .common import read_jsonl
    out = []
    for f in sorted(Path(ad).glob(f"docs/*/records/{kind}.jsonl")):
        try:
            out += [dict(r, doc=r.get("doc") or f.parent.parent.name) for r in read_jsonl(f) if r.get("kind") == kind]
        except ValueError:
            continue
    return out


def _requirements(ad: Path) -> list[dict]:
    return _records(ad, "requirement")


MPN_TOKEN = re.compile(r"\b([A-Z]{2,}[A-Z0-9-]*\d[A-Z0-9-]*)\b")
REFDES = re.compile(r"\b([A-Z]{1,3}\d{1,4}" + CHANNEL + r")\b")


def coverage(F: Facts, doc: dict | None, org: dict, ad: Path) -> list[dict]:
    out = []
    claims = {c["id"]: c for c in (doc or {}).get("chains") or []}
    for c in org.get("chains") or []:
        primary = (claims.get(c["id"]) or {}).get("primacy") == "primary"
        for k, s in enumerate(c["stages"]):
            if k and s["hop"] is None and not s["missing"] and not c["stages"][k - 1]["missing"]:
                out.append(_check("chain-broken-hop", f"{c['id']}:{s['label']}", [c["stages"][k - 1]["at"], s["at"]],
                                  f"{c['id']}: no hop from \"{c['stages'][k - 1]['label']}\" to \"{s['label']}\" in this build"))
            if primary and not s["at"].startswith("ext:") and not s["home"] and not s["at"].startswith("periph:"):
                out.append(_check("core-stage-no-circuit", f"{c['id']}:{s['label']}", [s["at"]],
                                  f"{c['id']}: stage \"{s['label']}\" ({s['at']}) lands in no feature"))
    for s in F.chain.get("supplies") or []:
        if not s.get("source"):
            out.append(_check("supply-no-source", s["net"], [s["net"]], f"{s['net'][4:]}: no part is proven to drive this supply"))
    for p in F.periphs.values():
        if p.get("warn"):
            out.append(_check("periph-no-purpose", p["id"], [p["id"]], f"{p['id']} is enabled in the devicetree and serves no feature"))
        elif p.get("scope") == "none":
            out.append(_check("periph-no-feature", p["id"], [p["id"]], f"{p['id']} is in use and no feature reaches it"))
    on_board = {m["ref"] for _gid, (_b, g) in F.groups.items() for m in g["members"]}
    mpns = set()
    for b in F.docs:
        try:
            from .common import read_json
            nl = read_json(Path(ad) / "boards" / b / "netlist.json")
        except (OSError, ValueError):
            continue
        on_board |= set(nl.get("components") or {})
        mpns |= {str(c.get("mpn") or "").upper() for c in (nl.get("components") or {}).values()}
    purpose = (doc or {}).get("purpose") or {}
    if purpose.get("prov") in storymod.ENGINEER:
        gone = sorted({r for r in REFDES.findall(purpose.get("text") or "") if r not in on_board})
        if gone:
            out.append(_check("purpose-names-missing-part", "purpose", ["product"],
                              f"the confirmed purpose names {', '.join(gone)}, which no board holds"))
    for r in _requirements(ad):
        for tok in MPN_TOKEN.findall(str(r.get("text") or "")):
            if len(tok) >= 5 and not any(tok in m for m in mpns if m):
                out.append(_check("doc-part-not-on-board", f"{r.get('rid')}:{tok}", [f"req:{r.get('rid')}"],
                                  f"requirement {r.get('rid')} names {tok}, which no board holds"))
    for gid, (_b, g) in sorted(F.groups.items()):
        links = F.group_chain(gid)
        if any(l["kind"] == "pin" for l in links) and not any(l["kind"] == "driver" for l in links):
            out.append(_check("group-no-driver", gid, [gid], f"{gid} reaches MCU pins and no driver binds what it reaches"))
    for fid, gone in (F.chain.get("missing") or {}).items():
        for i in gone:
            if i.startswith("req:"):
                out.append(_check("requirement-link-missing", f"{fid}:{i}", [fid], f"{fid} links {i}, which no requirement record holds"))
    return out


def _check(cls: str, key: str, about: list[str], summary: str) -> dict:
    rules.require(cls)
    return {"class": cls, "key": f"{cls}:{key}", "summary": summary, "about": about}
