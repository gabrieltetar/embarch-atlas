from __future__ import annotations

from collections import deque

from . import ontology
from .claims import EDGE_PROJECTION, claim_id

SCHEMA = 1


def _less(a, b) -> bool:
    return a is not None and b is not None and a < b


def _diff(m, n):
    return m - n if m is not None and n is not None else None


def _hub(n: dict) -> bool:
    return n.get("kind") == "periph" or bool(n.get("zephyr")) or bool(n.get("mcu"))


class View:
    def __init__(self, g: dict):
        lix = {l["id"]: i for i, l in enumerate((g.get("vocab") or {}).get("layers") or []) if isinstance(l, dict)}
        self.nodes = [dict(n, L=lix.get(n.get("layer"))) for n in g.get("nodes") or []]
        self.by = {n["id"]: n for n in self.nodes}
        self.edges = [e for e in g.get("edges") or [] if e.get("a") in self.by and e.get("b") in self.by]
        self.adj: dict[str, list[tuple[str, int]]] = {}
        for i, e in enumerate(self.edges):
            self.adj.setdefault(e["a"], []).append((e["b"], i))
            self.adj.setdefault(e["b"], []).append((e["a"], i))
        self.nets = g.get("nets") or {}
        self.pins_of: dict[str, list[list]] = {}
        for n in self.nodes:
            if n.get("kind") != "part":
                continue
            for k, p in enumerate((n.get("sym") or {}).get("pins") or []):
                if p.get("net"):
                    self.pins_of.setdefault(p["net"], []).append([n["id"], k])

    def chain(self, root: str) -> tuple[dict[str, int], dict[int, int]]:
        on, eon = {root: 1}, {}
        rn = self.by[root]
        for d in (1, -1):
            q, seen = deque([(root, 0)]), {root}
            while q:
                cur, same0 = q.popleft()
                cn = self.by[cur]
                for to, i in self.adj.get(cur, []):
                    m, e = self.by[to], self.edges[i]
                    dl = _diff(m["L"], cn["L"])
                    if (_less(dl, 0) if d > 0 else _less(0, dl)):
                        continue
                    if e.get("kind") == "pad" and not (rn.get("kind") == "pin" and cur == root) and not (rn.get("mcu") and cur == root):
                        continue
                    same = same0 + 1 if dl == 0 else same0
                    if same > 1:
                        continue
                    if dl == 0 and cn.get("kind") == "part" and cur != root:
                        continue
                    eon[i] = 1
                    on[to] = 1
                    if to in seen:
                        continue
                    seen.add(to)
                    if _hub(m) and not (cur == root and rn.get("kind") == "pin" and m.get("kind") == "periph"):
                        continue
                    if dl == 0 and m.get("kind") == "part":
                        continue
                    q.append((to, same))
        return on, eon

    def members(self, net: str) -> list[list]:
        out = list(self.pins_of.get(net, []))
        for m in (self.nets.get(net) or {}).get("mates") or []:
            out += self.pins_of.get(m, [])
        return out

    def neighbours(self, pid: str) -> list[str]:
        n = self.by.get(pid)
        out: dict[str, int] = {}
        if not n or n.get("kind") != "part":
            return []
        for p in (n.get("sym") or {}).get("pins") or []:
            if not p.get("net") or (self.nets.get(p["net"]) or {}).get("rail"):
                continue
            for part, _k in self.members(p["net"]):
                if part != pid:
                    out[part] = 1
        return list(out)


def map_walks(g: dict, v: View) -> tuple[dict, dict, dict]:
    m = g.get("map") or {}
    fp = {f["id"]: f for f in m.get("footprints") or [] if f.get("id")}

    def feat_chain(fid: str | None) -> list[str]:
        out, seen = [], set()
        while fid and fid in fp and fid not in seen:
            seen.add(fid)
            out.insert(0, fid)
            fid = fp[fid].get("parent")
        return out

    path = {fid: feat_chain(fid) for fid in fp}
    planes = sorted(g.get("planes") or [], key=lambda p: -(p.get("order") or 0))
    drawn = [p for p in planes if p.get("drawn")]
    first = ([p for p in drawn if p.get("stage") == 1] or drawn or planes or [{}])[0].get("id")
    part_plane = drawn[-1]["id"] if drawn else first
    parts = {}
    for pid, p in ((m.get("pos") or {}).get(part_plane) or {}).items():
        f, n = fp.get(p.get("in")), v.by.get(pid)
        if f and n and n.get("kind") == "part":
            parts[pid] = feat_chain(f["id"]) + [pid]
    periph_use: dict[str, list[str]] = {}
    for f in g.get("features") or []:
        for p in f.get("peripherals") or []:
            periph_use.setdefault(p.get("id"), []).append(f["id"])
    related: dict[str, list[str]] = {}

    def keep(ids) -> list[str]:
        return list(dict.fromkeys(i for i in ids if isinstance(i, str) and i in fp))

    for n in v.nodes:
        nid = n["id"]
        if not nid.startswith(("pin:", "periph:", "code:", "ext:")):
            continue
        if nid.startswith("ext:") and (fp.get(nid) or {}).get("kind") == "outside":
            continue
        ids = [x.get("id") for x in n.get("features") or [] if isinstance(x, dict)]
        if n.get("net") and n["net"] in v.nets:
            ids += list(v.nets[n["net"]].get("groups") or [])
        ids += [f["id"] for f in g.get("features") or [] if any(x.get("id") == nid for x in f.get("externals") or [])]
        ids += periph_use.get(nid, [])
        related[nid] = keep(ids)
    for e in g.get("entities") or []:
        if str(e.get("id", "")).startswith(("dt:", "req:")):
            related[e["id"]] = keep(e.get("features") or [])
    for key, net in v.nets.items():
        related[f"net:{key}"] = keep(net.get("groups") or [])
    return path, parts, {k: x for k, x in related.items() if x}


def walks(g: dict) -> dict:
    v = View(g)
    chain = {}
    for n in v.nodes:
        on, eon = v.chain(n["id"])
        chain[n["id"]] = {"on": sorted(on), "eon": sorted(eon)}
    neighbours = {n["id"]: sorted(v.neighbours(n["id"])) for n in v.nodes if n.get("kind") == "part"}
    members = {k: v.members(k) for k in sorted(v.nets)}
    path, parts, related = map_walks(g, v)
    return {"schema": SCHEMA, "chain": chain, "neighbours": {k: x for k, x in neighbours.items() if x}, "members": members,
            "path": path, "part_path": parts, "related": related}


def styles(pairs: list[tuple[str, str]] = ()) -> dict:
    out: dict[str, dict] = {}
    for kind, pred in list((ontology.load().get("edge_kinds") or {}).items()) + list(pairs):
        st = out.setdefault(str(pred), {"class": f"k-{kind}", "kinds": []})
        if kind not in st["kinds"]:
            st["kinds"].append(kind)
    return out


def annotate(g: dict) -> dict:
    pairs = []
    for e in g.get("edges") or []:
        f = EDGE_PROJECTION.get(str(e.get("kind")))
        if not f:
            continue
        s, p, o = f(e)
        e["p"] = p
        pairs.append((str(e.get("kind")), p))
        if s and o:
            e["claim"] = claim_id(s, p, o)
    voc = g.setdefault("vocab", {})
    preds = ontology.predicates()
    voc["predicates"] = {k: {"family": x.get("family"), "inverse": x.get("inverse")} for k, x in sorted(preds.items())}
    voc["styles"] = styles(sorted(set(pairs)))
    g["walks"] = walks(g)
    return g
