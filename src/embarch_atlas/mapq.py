from __future__ import annotations

import re
import urllib.parse
from pathlib import Path
from typing import Any

from . import features, groupfile, netalias, prov, roles
from .addresses import CHANNEL
from .common import OwnedFileError, read_json, read_jsonl

PORT_RE = re.compile(r"^(P[A-Z]\d{1,2}|P\d\.\d{1,2})$")
PROPOSED = "proposed"


class MapData:
    def __init__(self, atlas_dir: Path, atlas: Path | None):
        self.dir = Path(atlas_dir)
        self.atlas = atlas
        self.boards: dict[str, dict] = {}
        self.netlists: dict[str, dict] = {}
        self.roles: dict[str, dict] = {}
        for nl in sorted((self.dir / "boards").glob("*/netlist.json")):
            lab = nl.parent.name
            self.boards[lab] = groupfile.load(self.dir, lab)
            try:
                self.netlists[lab] = read_json(nl)
            except (OSError, ValueError):
                self.netlists[lab] = {}
            rp = roles.roles_path(self.dir, lab)
            try:
                self.roles[lab] = (read_json(rp).get("roles") or {}) if rp.is_file() else {}
            except (OSError, ValueError):
                self.roles[lab] = {}
        self.features = features.load(self.dir)
        self.chains = features.read_chains(atlas)
        features.overlay(self.boards, self.features, self.chains)
        self._dt = None
        self._pins = None
        self._problems = None

    def dt(self) -> dict:
        if self._dt is None:
            p = self.atlas / "dt.json" if self.atlas else None
            try:
                self._dt = read_json(p) if p and p.is_file() else {}
            except (OSError, ValueError):
                self._dt = {}
        return self._dt

    def pins(self) -> dict:
        if self._pins is None:
            p = self.atlas / "pins.json" if self.atlas else None
            try:
                self._pins = read_json(p) if p and p.is_file() else {}
            except (OSError, ValueError):
                self._pins = {}
        return self._pins

    def graph_ids(self) -> set[str]:
        if getattr(self, "_graph_ids", None) is None:
            p = self.atlas / "graph.json" if self.atlas else None
            try:
                g = read_json(p) if p and p.is_file() else {}
            except (OSError, ValueError):
                g = {}
            self._graph_ids = {n["id"] for n in g.get("nodes") or []} | {t["id"] for t in g.get("trails") or []}
        return self._graph_ids

    def problems(self) -> list[dict]:
        if self._problems is None:
            p = self.atlas / "graph.json" if self.atlas else None
            try:
                self._problems = (read_json(p).get("problems") or []) if p and p.is_file() else []
            except (OSError, ValueError):
                self._problems = []
        return self._problems

    def groups(self):
        for lab, doc in self.boards.items():
            for g in doc["groups"]:
                yield lab, g

    def group(self, ref: str) -> tuple[str, dict] | None:
        for lab, g in self.groups():
            if g["id"] == ref or ref in (g.get("aliases") or []):
                return lab, g
        return None

    def chain_of(self, g: dict) -> list[dict]:
        links = self.chains.get("groups", {})
        for i in [g["id"]] + list(g.get("aliases") or []):
            if i in links:
                return links[i]
        return []

    def group_of_part(self, lab: str, ref: str) -> dict | None:
        doc = self.boards.get(lab)
        return groupfile.owner_of(doc, ref) if doc else None

    def part(self, lab: str, ref: str) -> dict | None:
        return ((self.netlists.get(lab) or {}).get("components") or {}).get(ref)

    def net_exists(self, lab: str, net: str) -> bool:
        return self.net_name(lab, net) is not None

    def net_name(self, lab: str, net: str) -> str | None:
        nets = set((self.netlists.get(lab) or {}).get("nets") or {})
        return netalias.resolve(netalias.load(self.dir, lab), net, nets)

    def feature(self, ref: str) -> dict | None:
        return features.find(self.features, ref.removeprefix("feat:")) if self.features else None

    def role(self, lab: str, ref: str, g: dict | None = None) -> dict | None:
        if g:
            for m in g["members"]:
                if m["ref"] == ref and m.get("role"):
                    return m["role"]
        return self.roles.get(lab, {}).get(ref)

    def dt_labels(self) -> dict[str, str]:
        out = {}
        for path, n in (self.dt().get("nodes") or {}).items():
            out[path] = path
            for lab in n.get("labels") or []:
                out[lab] = path
        for lab in self.chains.get("dt") or []:
            out.setdefault(lab, lab)
        return out

    def modules(self) -> set[str]:
        return {m["id"] for m in self.chains.get("modules") or []}


def tag(prov: str | None) -> str:
    return f" ({PROPOSED}, {prov})" if prov in groupfile.DRAFT_PROV else (f" [{prov}]" if prov else "")


def resolve(M: MapData, query: str) -> list[str]:
    q = query.strip()
    if not q:
        return []
    kind, _, rest = q.partition(":")
    if kind in ("grp", "feat", "hw", "net", "pad", "pin", "periph", "code", "ext", "dt", "req", "prob", "trail"):
        if kind == "grp":
            hit = M.group(q)
            return [hit[1]["id"]] if hit else []
        if kind == "feat":
            f = M.feature(q)
            return [f["id"]] if f else []
        return [q] if exists(M, q) else []
    if q.count(":") == 1:
        lab, ref = q.split(":", 1)
        if lab in M.boards:
            if M.part(lab, ref):
                return [f"hw:{lab}:{ref}"]
            if M.net_exists(lab, ref):
                return [f"net:{lab}:{ref}"]
            hit = M.group(groupfile.gid(lab, ref))
            if hit:
                return [hit[1]["id"]]
    out = []
    for lab in M.boards:
        if M.part(lab, q):
            out.append(f"hw:{lab}:{q}")
        elif M.net_exists(lab, q):
            out.append(f"net:{lab}:{q}")
        else:
            hit = M.group(groupfile.gid(lab, q))
            if hit:
                out.append(hit[1]["id"])
    if not out:
        f = M.feature(q)
        if f:
            out.append(f["id"])
        elif PORT_RE.match(q) and exists(M, f"pin:{q}"):
            out.append(f"pin:{q}")
        elif q in M.dt_labels():
            out.append(f"dt:{q}")
    return out


def exists(M: MapData, addr: str) -> bool:
    kind, _, rest = addr.partition(":")
    if kind == "hw":
        lab, _, ref = rest.partition(":")
        return bool(M.part(lab, ref))
    if kind == "net":
        lab, _, net = rest.partition(":")
        return M.net_exists(lab, net)
    if kind == "pad":
        lab, _, key = rest.partition(":")
        ref, _, pin = key.rpartition("-")
        return bool(M.part(lab, ref)) and pin in ((M.part(lab, ref) or {}).get("pins") or {})
    if kind == "grp":
        return M.group(addr) is not None
    if kind == "feat":
        return M.feature(addr) is not None
    if kind == "pin":
        return any(r.get("port") == rest for r in M.pins().get("pins") or [])
    if kind == "dt":
        return rest in M.dt_labels()
    if kind == "code":
        return addr in M.modules() or addr in M.graph_ids()
    if kind == "prob":
        return any(p.get("id") == rest for p in M.problems())
    if kind == "req":
        return any(r.get("rid") == rest or r.get("id") == rest for r in requirement_records(M.dir))
    if kind == "periph":
        return addr in M.graph_ids() or any(p["id"] == addr for p in M.chains.get("peripherals") or [])
    if kind in ("ext", "trail"):
        return addr in M.graph_ids()
    return False


def requirement_records(ad: Path) -> list[dict]:
    out = []
    for f in sorted(Path(ad).glob("docs/*/records/*.jsonl")):
        try:
            for r in read_jsonl(f):
                if r.get("kind") == "requirement":
                    out.append({**r, "_doc": f.parent.parent.name})
        except ValueError:
            continue
    return out


def link(M: MapData, entities: list[str], note: str | None = None) -> tuple[str | None, list[str], list[str]]:
    good, bad = [], []
    for e in entities:
        r = resolve(M, e)
        if r:
            good.append(r[0])
        else:
            bad.append(e)
    if not good:
        return None, good, bad
    params = [("focus", good[0])]
    if len(good) > 1:
        params.append(("mark", ",".join(good[1:])))
    if M.atlas:
        params.append(("atlas", M.atlas.name))
    if note:
        params.append(("note", note))
    q = "&".join(f"{k}={urllib.parse.quote(v, safe=':/,@')}" for k, v in params)
    return f"#atlas?{q}", good, bad


def focus_link(addr: str) -> str:
    return f"#atlas?focus={urllib.parse.quote(addr, safe=':/,@')}"


def _home(g: dict, M: MapData) -> str:
    h = g.get("home")
    if not h:
        out = "no home, serves the features below" if g.get("serves") else "unassigned (no feature reaches it)"
    else:
        f = M.feature(h["feature"])
        out = f"{h['feature']} ({f['name'] if f else 'not in features.json'}){tag(prov.weakest(h['prov'], (f or {}).get('prov')))}" \
            + (f" home{tag(h['prov'])}" if f and h["prov"] != f["prov"] else "")
    if g.get("serves"):
        out += "; serves " + ", ".join(f"{s['feature']}{tag(s['prov'])}" for s in g["serves"])
    return out


def _cite(c: dict | None) -> str:
    if not c:
        return ""
    return f"{c.get('doc')}" + (f" p{c['p']}" if c.get("p") else "") + (f" ({c['sec']})" if c.get("sec") else "")


def group_block(M: MapData, lab: str, g: dict) -> list[str]:
    nl = (M.netlists.get(lab) or {}).get("components") or {}
    L = [f"{g['id']} — {g['name']}{tag(g['prov'])} status={g['status']}"
         + (f" confirmed {g['confirmed']}" if g.get("confirmed") else "")
         + (f", aliases {', '.join(g['aliases'])}" if g.get("aliases") else "")]
    if g.get("purpose"):
        L.append(f"purpose: {g['purpose']}{tag(g['prov']) if g['prov'] in groupfile.DRAFT_PROV else ''}")
    L.append(f"feature: {_home(g, M)}")
    if g.get("basis"):
        L.append("basis: " + "; ".join(g["basis"]))
    if g.get("cites"):
        L.append("cites: " + "; ".join(_cite(c) for c in g["cites"]))
    if g.get("template"):
        L.append(f"repeats: {g['template']} ({g.get('instance')})")
    L.append("members:")
    for m in g["members"]:
        c = nl.get(m["ref"]) or {}
        what = c.get("mpn") or c.get("value") or ""
        r = M.role(lab, m["ref"], g)
        anchor = " anchor" if m["ref"] in g["anchors"] else ""
        L.append(f"  {m['ref']:6} {what:18} {(r or {}).get('text') or ('' if anchor else 'role unknown')}{anchor}"
                 f"  [member {m['prov']}{', missing' if m.get('missing') else ''}]")
    chains = M.chain_of(g)
    to = {}
    for l in chains:
        if l["kind"] == "pin":
            to.setdefault(l["from"].split(":", 2)[-1], []).append(l["to"])
    if g.get("ports"):
        L.append("ports: " + ", ".join(f"{p['net']} ({p['dir'] or '?'})" + (f" -> {', '.join(to[p['net']])}" if p["net"] in to else "")
                                       for p in g["ports"]))
    if chains:
        L.append("chain (deterministic):")
        L += [f"  {l['from']} -> {l['to']} [{l['kind']}] {l['basis']}" for l in chains]
    cmd = groupfile.confirm_cmd(g, lab)
    if cmd:
        L.append(f"confirm: {cmd}")
    L.append(f"map: {focus_link(g['id'])}")
    return L


def group_answer(M: MapData, query: str, board: str | None = None) -> tuple[str | None, str]:
    if not M.boards or not any(d["groups"] for d in M.boards.values()):
        return None, "No circuit groups yet: `join` (or `embarch-atlas groups rules`) drafts them from the netlists."
    hits = [h for h in resolve(M, query) if not board or h.split(":")[1] == board]
    if not hits:
        hits = [g["id"] for lab, g in M.groups() if (not board or lab == board)
                and query.lower() in g["name"].lower()]
    if not hits:
        names = [g["id"] for _lab, g in M.groups()][:20]
        return None, f"No group, part or net {query!r}. Groups: {', '.join(names)}"
    out: list[str] = []
    for h in hits:
        kind, _, rest = h.partition(":")
        if kind == "grp":
            lab, g = M.group(h)
            out += group_block(M, lab, g) + [""]
        elif kind == "hw":
            lab, ref = rest.split(":", 1)
            g = M.group_of_part(lab, ref)
            r = M.role(lab, ref, g)
            out.append(f"{h}: {(r or {}).get('text') or 'no role (an anchor, or no rule fits)'}"
                       + (f" [{r['prov']}]" if r else ""))
            out += (group_block(M, lab, g) if g else [f"{h} is not grouped yet (`declare-group {lab} <group> --move {ref}`)"]) + [""]
        elif kind == "net":
            lab, net = rest.split(":", 1)
            touch = [g for g in M.boards[lab]["groups"] if any(p["net"] == net for p in g.get("ports") or [])
                     or any(net in (((M.netlists[lab].get("components") or {}).get(m["ref"]) or {}).get("pins") or {}).values()
                            for m in g["members"]) or net in _member_nets(M, lab, g)]
            out.append(f"{h}: in {len(touch)} group(s)")
            for g in touch:
                out += group_block(M, lab, g) + [""]
        else:
            out.append(f"{h}: not a part, net or group")
    src = "boards/" + ",".join(sorted(M.boards)) + "/groups.json + roles.json" + (f" + {M.atlas.name} chain.json" if M.atlas else "")
    return src, "\n".join(out).rstrip() + "\n"


def _member_nets(M: MapData, lab: str, g: dict) -> set[str]:
    comps = (M.netlists.get(lab) or {}).get("components") or {}
    nets = set()
    for m in g["members"]:
        for p in ((comps.get(m["ref"]) or {}).get("pins") or {}).values():
            if p.get("net"):
                nets.add(p["net"])
    return nets


def feature_answer(M: MapData, name: str | None) -> tuple[str | None, str]:
    fdoc = M.features
    if not fdoc or not fdoc.get("features"):
        un = sum(1 for _lab, g in M.groups() if not g.get("home") and not g.get("serves"))
        return None, (f"No features yet ({un} groups unassigned). Draft them in a session: `embarch-atlas features worklist`, "
                      "then `features ingest`; or `declare-feature <slug> --new`.")
    if not name:
        L = [f"product: {fdoc.get('product')}", "", "| feature | kind | status | groups | modules | requirements |", "|---|---|---|---|---|---|"]
        for f in sorted(fdoc["features"], key=lambda x: (x.get("parent") or x["id"], x.get("parent") is not None, x["id"])):
            ng = sum(1 for _lab, g in M.groups() if (g.get("home") or {}).get("feature") == f["id"])
            ind = "  ↳ " if f.get("parent") else ""
            L.append(f"| {ind}{f['id']} {f['name']}{tag(f['prov'])} | {f['kind']} | {f['status']} | {ng} | {len(f.get('modules') or [])} "
                     f"| {len(f.get('requirements') or [])} |")
        un = [g["id"] for _lab, g in M.groups() if not g.get("home") and not g.get("serves")]
        nh = [g["id"] for _lab, g in M.groups() if not g.get("home") and g.get("serves")]
        loose = sum(1 for lab in M.boards for _r in not_grouped(M, lab))
        L += ["", f"used by no feature ({len(un)}): {', '.join(un[:20])}{' ...' if len(un) > 20 else ''}",
              f"no home, serves features ({len(nh)}): {', '.join(nh[:20])}{' ...' if len(nh) > 20 else ''}",
              f"parts in no group: {loose}"]
        L += [f"warning: {w['text']}" for w in features.warnings(fdoc)]
        return "features.json + boards/*/groups.json", "\n".join(L) + "\n"
    f = M.feature(name)
    if f is None:
        low = name.lower()
        cand = [x for x in fdoc["features"] if low in x["name"].lower() or low in x["id"]]
        if len(cand) == 1:
            f = cand[0]
    if f is None:
        return None, f"No feature {name!r}. Features: {', '.join(x['id'] for x in fdoc['features'])}"
    L = [f"{f['id']} — {f['name']}{tag(f['prov'])} kind={f['kind']} status={f['status']}"
         + (f", parent {f['parent']}" if f.get("parent") else "")]
    kids = [x["id"] for x in fdoc["features"] if x.get("parent") == f["id"]]
    if kids:
        L.append("sub-features: " + ", ".join(kids))
    if f.get("purpose"):
        L.append(f"purpose: {f['purpose']}{tag(f['prov']) if f['prov'] in groupfile.DRAFT_PROV else ''}")
    if f.get("variant"):
        L.append(f"variant: {f['variant']['text']}{tag(f['variant']['prov'])}")
    for e in f.get("elsewhere") or []:
        L.append(f"driven by {e['target']}" + (f" ({e['board']})" if e.get("board") else "") + ", not this build"
                 + (f": {e['what']}" if e.get("what") else "") + tag(e["prov"]))
    if f.get("cites"):
        L.append("cites: " + "; ".join(_cite(c) for c in f["cites"]))
    home = [(lab, g) for lab, g in M.groups() if (g.get("home") or {}).get("feature") == f["id"]]
    served = [(lab, g) for lab, g in M.groups() if any(s["feature"] == f["id"] for s in g.get("serves") or [])]
    L.append(f"groups ({len(home)}):")
    for lab, g in home:
        L.append(f"  {g['id']} {g['name']}{tag(g['prov'])} home{tag(g['home']['prov'])}: "
                 + ", ".join(a for a in g["anchors"]) + (f" — {g['purpose']}" if g.get("purpose") else ""))
    if served:
        L.append("served by: " + ", ".join(f"{g['id']} {g['name']}{tag(g['prov'])} serves"
                                             f"{tag(next(s['prov'] for s in g['serves'] if s['feature'] == f['id']))}" for _lab, g in served))
    reqs = {r.get("rid"): r for r in requirement_records(M.dir)}
    for k in features.LINK_KINDS:
        if f.get(k):
            L.append(f"{k}:")
            for l in f[k]:
                extra = ""
                if k == "requirements":
                    r = reqs.get(l["id"][4:])
                    extra = f" — {str(r.get('text'))[:160]} ({r.get('_doc')} p{r.get('p')})" if r else " (no requirement record)"
                L.append(f"  {l['id']}{tag(l['prov'])}{' MISSING' if l.get('missing') else ''}"
                         + (f" ({l['basis']})" if l.get("basis") and l["prov"] == "deterministic" else "") + extra)
    cmd = features.confirm_cmd(f, M.boards)
    if cmd:
        L.append(f"confirm: {cmd}")
    L.append(f"map: {focus_link(f['id'])}")
    return "features.json + boards/*/groups.json" + (f" + {M.atlas.name} chain.json" if M.atlas else ""), "\n".join(L) + "\n"


def why_answer(M: MapData, entity: str) -> tuple[str | None, str]:
    hits = resolve(M, entity)
    if not hits:
        return None, f"Nothing in the atlas is called {entity!r} (a part, net, group, feature, MCU pin, devicetree label or module)."
    out = []
    for h in hits:
        out += [f"why {h}:"] + _ladder(M, h) + [f"map: {focus_link(h)}", ""]
    return "boards/*/roles.json + groups.json + features.json" + (f" + {M.atlas.name} chain.json" if M.atlas else ""), \
        "\n".join(out).rstrip() + "\n"


def _feature_rungs(M: MapData, g: dict) -> list[str]:
    L = []
    h = g.get("home")
    if h:
        f = M.feature(h["feature"])
        L.append(f"  feature: {h['feature']} {f['name'] if f else '(not in features.json)'}{tag(prov.weakest(h['prov'], (f or {}).get('prov')))}"
                 + (f" — {f['purpose']}{tag(f['prov'])}" if f and f.get("purpose") else "")
                 + f" [home {h['prov']}" + (f": {h['basis']}]" if h.get("basis") else "]"))
        if f and f.get("requirements"):
            L.append("  needed by: " + ", ".join(f"{r['id']}{tag(r['prov'])}" for r in f["requirements"]))
    elif g.get("serves"):
        L.append("  feature: no home — it serves the features below; an engineer or the feature draft picks its home")
    else:
        L.append("  feature: none — unassigned (no feature reaches this group; nothing is guessed)")
    for s in g.get("serves") or []:
        L.append(f"  serves: {s['feature']}{tag(s['prov'])}")
    reads, seen = [], set()
    for l in M.chain_of(g):
        if l["kind"] in ("driver", "caller", "user") and (l["to"], l["kind"]) not in seen:
            seen.add((l["to"], l["kind"]))
            reads.append(l)
    if reads:
        L.append("  read by: " + "; ".join(f"{l['to']} ({l['kind']})" for l in reads[:8]))
    else:
        L.append("  read by: no firmware path found from its ports")
    return L


def _ladder(M: MapData, h: str) -> list[str]:
    kind, _, rest = h.partition(":")
    L: list[str] = []
    if kind == "hw":
        lab, ref = rest.split(":", 1)
        g = M.group_of_part(lab, ref)
        r = M.role(lab, ref, g)
        if r:
            L.append(f"  role: {r['text']}{tag(r['prov'])}" + (f" — rule: {r['basis']}" if r.get("basis") else "")
                     + (f" — cite {_cite(r.get('cite'))}" if r.get("cite") else ""))
        else:
            L.append("  role: none (an anchor, or no rule fits: unknown stays unknown)")
        if g:
            m = next(x for x in g["members"] if x["ref"] == ref)
            L.append(f"  group: {g['id']} {g['name']}{tag(g['prov'])}" + (f" — member by {m['basis']}" if m.get("basis") else "")
                     + f" [member {m['prov']}]")
            L += _feature_rungs(M, g)
        else:
            L.append("  group: not grouped yet")
        L += _problem_rungs(M, [h])
    elif kind == "grp":
        lab, g = M.group(h)
        L.append(f"  group: {g['name']}{tag(g['prov'])}" + (f" — {g['purpose']}" if g.get("purpose") else ""))
        L += _feature_rungs(M, g)
        L += _problem_rungs(M, [f"hw:{lab}:{m['ref']}" for m in g["members"]])
    elif kind == "net":
        lab, net = rest.split(":", 1)
        for g in M.boards[lab]["groups"]:
            if net in _member_nets(M, lab, g):
                inner = net not in {p["net"] for p in g.get("ports") or []}
                L.append(f"  {'inside' if inner else 'port of'} {g['id']} {g['name']}{tag(g['prov'])}")
        for l in [l for links in M.chains.get("groups", {}).values() for l in links if l["from"] == h]:
            L.append(f"  reaches {l['to']}: {l['basis']}")
    elif kind == "feat":
        f = M.feature(h)
        L.append(f"  feature: {f['name']}{tag(f['prov'])}" + (f" — {f['purpose']}" if f.get("purpose") else ""))
        if f.get("parent"):
            L.append(f"  part of: {f['parent']}")
        if f.get("requirements"):
            L.append("  needed by: " + ", ".join(f"{r['id']}{tag(r['prov'])}" for r in f["requirements"]))
    else:
        feats = [f for f in (M.features or {}).get("features") or []
                 if any(l["id"] == h for k in features.LINK_KINDS for l in f.get(k) or [])]
        for f in feats:
            l = next(l for k in features.LINK_KINDS for l in f.get(k) or [] if l["id"] == h)
            L.append(f"  feature: {f['id']} {f['name']}{tag(l['prov'])}")
        reached = sorted({gid for gid, links in M.chains.get("groups", {}).items() for l in links if l["to"] == h or l["from"] == h})
        if reached:
            L.append("  circuits: " + ", ".join(reached))
        if not feats and not reached:
            L.append("  no feature lists it and no group's chain reaches it")
    return L


def _problem_rungs(M: MapData, ids: list[str]) -> list[str]:
    want = set(ids)
    hits = [p for p in M.problems() if want & (set(p.get("nodes") or []) | set(p.get("marks") or []))]
    return [f"  problem: prob:{p['id']} {p['title']}" for p in hits[:5]]


def entity_of(c: dict, boards: set[str]) -> str | None:
    key = str(c.get("key") or "")
    if key.startswith(("grp:", "feat:", "net:", "req:", "dt:", "hw:", "pin:")):
        return key
    if PORT_RE.match(key):
        return f"pin:{key}"
    m = re.match(r"^([A-Za-z0-9_]+):([A-Z]+\d+\w*" + CHANNEL + ")$", key)
    if m and m[1] in boards:
        return f"hw:{m[1]}:{m[2]}"
    return None


def not_grouped(M: MapData, lab: str) -> list[str]:
    held = {m["ref"] for g in M.boards[lab]["groups"] for m in g["members"] if not m.get("missing")}
    return sorted(r for r in ((M.netlists.get(lab) or {}).get("components") or {}) if r not in held)


def purpose_block(ad: Path, atlas: Path | None, story_doc: dict | None) -> list[str]:
    from . import organize, story as storymod
    if not story_doc:
        return ["## What this product is for", "", "No product story yet: `embarch-atlas story worklist`, then `story ingest`.", ""]
    org = organize.read(atlas) or {}
    view = storymod.view(ad, story_doc, org) or {}
    L = ["## What this product is for", ""]
    p = view.get("purpose")
    if p:
        cite = p["cites"][0] if p.get("cites") else None
        L.append(f"{story_doc.get('product')}: {p['text']} ({p['status']}, {p['prov']}" + (f" · {cite['doc']} p{cite['p']}" if cite else "") + ")")
    else:
        L.append(f"{story_doc.get('product')}: no purpose yet (gap G1).")
    for c in view.get("chains") or []:
        stages = "".join(("" if not k else (" ▸ " if s.get("hop") else " ⌿ ")) + s["label"] for k, s in enumerate(c["stages"]))
        L.append(f"Chain {c['name']} ({c['primacy']}, {c['status']}): {stages}   ⌿ = no hop found")
    from .flightq import map_md_line
    line = map_md_line(atlas)
    if line:
        L.append(line + " (`q flight`)")
    q = view.get("questions") or {}
    L += [f"Open questions: {q.get('open', 0)}" + (f" (`{q['cmd']}`)" if q.get("cmd") else ""), ""]
    return L


def map_table(ad: Path, atlas: Path | None = None) -> list[str]:
    from . import story as storymod
    try:
        fdoc = features.load(ad)
        docs = {p.parent.name: groupfile.load(ad, p.parent.name) for p in sorted(Path(ad).glob("boards/*/netlist.json"))}
        features.overlay(docs, fdoc, features.read_chains(atlas))
        story_doc = storymod.load(ad)
    except OwnedFileError as e:
        return ["## Features and circuit groups", "", f"Not read: {e}", ""]
    groups = [g for d in docs.values() for g in d["groups"]]
    if not groups and not fdoc:
        return []
    un = [g for g in groups if not g.get("home") and not g.get("serves")]
    drafted = sum(1 for g in groups if g["prov"] in groupfile.DRAFT_PROV)
    L = purpose_block(ad, atlas, story_doc) + ["## Features and circuit groups", ""]
    if not fdoc or not fdoc.get("features"):
        L += [f"No features yet; {len(groups)} circuit groups drafted ({drafted} proposed), all unassigned. "
              "`group <refdes|net|id>` says what a circuit is for; `groups worklist` / `features worklist` start the LLM drafts.", ""]
        return L
    tiers = ((story_doc or {}).get("tiers") or {})
    L += ["| feature | tier | groups | binding | code | requirements | status |", "|---|---|---|---|---|---|---|"]
    tops = [f for f in fdoc["features"] if not f.get("parent")]
    order = {t: k for k, t in enumerate(("core", "transport", "interface", "auxiliary", "power", "platform", "service", "dormant"))}
    for f in sorted(tops, key=lambda x: (order.get((tiers.get(x["id"]) or {}).get("tier"), 99), x["id"])):
        fam = {f["id"]} | {x["id"] for x in fdoc["features"] if x.get("parent") == f["id"]}
        home = [g for g in groups if (g.get("home") or {}).get("feature") in fam]
        drafts_g = sum(1 for g in home if g["prov"] in groupfile.DRAFT_PROV or g["home"]["prov"] in groupfile.DRAFT_PROV)
        links = {k: [l for x in fdoc["features"] if x["id"] in fam for l in x.get(k) or [] if not l.get("missing")]
                 for k in ("dt", "modules", "requirements")}

        def cell(items, drafts):
            return f"{len(items)}" + (f" ({drafts} {PROPOSED})" if drafts else "")
        t = tiers.get(f["id"])
        tier = (t["tier"] + ("" if t["prov"] in groupfile.ENGINEER_PROV else f" ({PROPOSED})")) if t else "-"
        st = f["status"] if f["prov"] not in groupfile.DRAFT_PROV else f"{PROPOSED} ({f['prov']})"
        name = f["name"] + ("" if f["prov"] in groupfile.ENGINEER_PROV else f" ({PROPOSED})")
        L.append(f"| {name} | {tier} | {cell(home, drafts_g)} | "
                 f"{cell(links['dt'], sum(1 for l in links['dt'] if l['prov'] in groupfile.DRAFT_PROV))} | "
                 f"{cell(links['modules'], sum(1 for l in links['modules'] if l['prov'] in groupfile.DRAFT_PROV))} | "
                 f"{cell(links['requirements'], sum(1 for l in links['requirements'] if l['prov'] in groupfile.DRAFT_PROV))} | {st} |")
    nh = [g for g in groups if not g.get("home") and g.get("serves")]
    L += ["", f"{len(groups)} circuit groups, {drafted} proposed, {len(un)} used by no feature, {len(nh)} with no home that serve features. "
          "`feature <name>` lists everything to read before changing one; `why <part|net|group>` climbs from a part to its feature.", ""]
    return L
