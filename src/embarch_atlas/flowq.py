from __future__ import annotations

import collections
from pathlib import Path

from . import activity, features, flow, groupfile
from .common import read_json

NO_FLOW = "No flow.json in this atlas: `join` writes it from the build's ELF (a target with no build has none)."


def _tag(c: dict | None) -> str:
    if not c:
        return " (rule sentence)"
    return f" (proposed, {c['prov']})" if c["prov"] in groupfile.DRAFT_PROV else ""


def _rate(r: dict | None) -> str:
    return f"declares {r['value']} {r['unit']}" if r else ""


def _label(a: dict, c: dict | None) -> str:
    return (c or {}).get("name") or a["trigger"]


def _resolve(fl: dict, cl: dict, ref: str) -> list[dict]:
    acts = fl["activities"]
    want = activity.aid(ref)
    hit = [a for a in acts if a["id"] == want]
    if hit:
        return hit
    claimed = cl.get(want)
    hit = [a for a in acts if claimed and a["id"] == claimed[1]["id"]]
    if hit:
        return hit
    low = ref.lower().strip()
    hit = [a for a in acts if ((cl.get(a["id"]) or (None, {}))[1].get("name") or "").lower() == low]
    if hit:
        return hit
    fid = features.fid(ref)
    hit = [a for a in acts if a["feature"] == fid]
    if hit:
        return hit
    return [a for a in acts if low and (low in a["id"] or low in (a["module"] or "") or
                                        any(low == fn.lower() for _m, fn in a["fns"]))]


def _renamed_to(atlas: Path | None, act: str) -> str | None:
    from . import changes
    p = changes.path(atlas) if atlas else None
    if p is None or not p.is_file():
        return None
    try:
        doc = read_json(p)
    except (OSError, ValueError):
        return None
    return next((r["now"] for r in (doc.get("activities") or {}).get("aliases") or [] if r["was"] == act), None)


def activity_answer(ad: Path, atlas: Path | None, name: str | None = None) -> tuple[str | None, str]:
    fl = flow.read(atlas)
    if fl is None:
        return None, NO_FLOW
    fdoc = features.load(ad)
    feats = {f["id"]: f for f in (fdoc or {}).get("features") or []}
    cl = activity.claims(fdoc)
    src = f"{atlas.name} flow.json + features.json"
    if not name:
        by: dict[str, list[dict]] = collections.defaultdict(list)
        for a in fl["activities"]:
            by[a["feature"] or ""].append(a)
        L = [f"{len(fl['activities'])} activities in this build (a rule sentence until named; `activity <id>` for one):"]
        for fid in sorted(by, key=lambda k: (k == "", k)):
            L.append(f"{fid} {feats[fid]['name']}" if fid in feats else "no feature yet (no feature links the module)")
            for a in by[fid]:
                c = (cl.get(a["id"]) or (None, None))[1]
                bits = [x for x in (a["trigger"] if c and c.get("name") else None, a["thread"], _rate(a["rate"]),
                                    flow.reach_words(a["reach"]) + (f", gated {a['gated']}" if a.get("gated") else "")) if x]
                L.append(f"  {a['mark']} {a['id']}  {_label(a, c)}{_tag(c)} | " + " | ".join(bits))
        if fl.get("absent_claims"):
            L.append("claimed and not in this build: " + ", ".join(fl["absent_claims"]))
        return src, "\n".join(L) + "\n"
    if activity.aid(name) in (fl.get("absent_claims") or []):
        now = _renamed_to(atlas, activity.aid(name))
        return src, f"{activity.aid(name)} is claimed in features.json and this build has no such entry point" + (
            f"; changes.json says it is now {now} (same entry functions): `embarch-atlas activity follow` moves its claim"
            if now else "") + ".\n"
    hits = _resolve(fl, cl, name)
    if not hits:
        return None, f"No activity matches {name!r}; `activity` with no name lists them."
    if len(hits) > 1:
        return src, f"{len(hits)} activities match {name!r}:\n" + "\n".join(f"  {a['id']}  {a['trigger']}" for a in hits) + "\n"
    a = hits[0]
    f, c = cl.get(a["id"]) or (None, None)
    home = feats.get(a["feature"] or "")
    L = [f"{a['id']}  {_label(a, c)}{_tag(c)}"]
    if c and c.get("purpose"):
        L.append(f"  purpose: {c['purpose']}{_tag(c)}")
    L.append(f"  rule sentence: {a['sentence']}")
    th = next((t for t in fl["threads"] if t["id"] == a["thread"]), None)
    L.append(f"  trigger: {a['trigger']}; thread: " + (f"{th['name']} (prio {th['prio']}, stack {th['stack_bytes']})" if th else "not known"))
    if a["rate"]:
        L.append(f"  {_rate(a['rate'])} ({a['rate']['on']}{' ' + a['rate']['prop'] if a['rate'].get('prop') else ''}, "
                 f"{a['rate'].get('loc') or 'no location'}); declared, not measured")
    L.append(f"  reach: {flow.reach_words(a['reach'])}" + (f"; gated {a['gated']}: it waits on "
                                        f"{', '.join(w['object'] for w in a.get('waits_on') or [])}" if a.get("gated") else ""))
    L.append("  steps (what the image allows, not what runs):")
    for s in a["steps"]:
        L.append("    " + flow._step_text(s) + (f"  [{s['module']}]" if s.get("module") and s["via"] != "msg" else "")
                 + (" (bounded: one of these devices)" if s.get("scope") == "class" else ""))
    if a["more_steps"]:
        L.append(f"    +{a['more_steps']} more")
    L.append(f"  sinks: {', '.join(a['sinks']) or 'none'}")
    starts = [(s, x) for m in fl["machines"] for s in m["states"] for x in s.get("starts") or [] if x["activity"] == a["id"]]
    for s, x in starts:
        L.append(f"  started by {s['id']} ({x['role']}, rule {x['rule']}{', verb ' + x['verb'] if x.get('verb') else ''}): {x['basis']}")
    if not starts and a["kind"] not in ("state", "init", "shell"):
        L.append("  started by: no state starts it")
    L.append(f"  feature: {home['id'] + ' ' + home['name'] if home else 'none yet'}"
             + (f"; touches {', '.join(a['touches'])}" if a["touches"] else ""))
    reqs = [f"{r['id']}{_tag(r) if r['prov'] in groupfile.DRAFT_PROV else ''}" for r in (c or {}).get("requirements") or []]
    if not reqs and home:
        reqs = [f"{l['id']} (the feature's)" for l in home.get("requirements") or []]
    L.append(f"  requirements: {', '.join(reqs) or 'none (no-requirement)'}")
    if a.get("at"):
        L.append(f"  code: {a['at']['root']}:{a['at']['path']}:{a['at'].get('line')}")
    if c and activity.confirm_cmd(c):
        L.append(f"  confirm: {activity.confirm_cmd(c)}")
    elif not c:
        L.append("  name it: `activity worklist` (LLM, proposed) or `declare-activity " + a["id"][4:] + " --name ...`")
    L.append(f"  map: #atlas?focus={a['id']}&plane=code")
    return src, "\n".join(L) + "\n"


def threads_answer(ad: Path, atlas: Path | None) -> tuple[str | None, str]:
    fl = flow.read(atlas)
    if fl is None:
        return None, NO_FLOW
    fmods = flow._feature_modules(flow.feature_view(ad, atlas))
    runs: dict[str, list[str]] = collections.defaultdict(list)
    for a in fl["activities"]:
        if a["thread"]:
            runs[a["thread"]].append(a["id"])
    rate = {a["thread"]: a["rate"] for a in fl["activities"] if a["kind"] == "thread" and a["rate"]}
    L = [f"{len(fl['threads'])} threads, by priority (the image's table or Kconfig; a dynamic thread's priority is "
         "only known when a symbol names it):", "  prio  stack  thread             declares   home                entry"]
    for t in fl["threads"]:
        mod = (t["entry"] or [None])[0]
        home = fmods.get(mod) or "origin"
        L.append(f"  {str(t['prio']) if t['prio'] is not None else '?':>4}  {str(t['stack_bytes'] or '?'):>5}  {t['name']:<18} "
                 f"{_rate(rate.get(t['id'])).replace('declares ', ''):<10} {home:<19} {(t['entry'] or [None, '?'])[1]}"
                 + (f"  runs {', '.join(runs[t['id']])}" if runs.get(t["id"]) else ""))
    for m in fl["machines"]:
        L.append(f"state machine {m['id']}: {' '.join(s['name'] for s in m['states'])}; "
                 f"{len(m['transitions'])} transitions read from the state functions")
        nothing = [s["name"] for s in m["states"] if not s.get("reaches_out")]
        if nothing:
            L.append(f"  starts nothing outside the machine: {', '.join(nothing)}")
    shared = [o for o in fl["objects"] if o["kind"] not in ("work", "timer", "mutex") and
              len({x[0] for x in o["writers"] + o["readers"]}) > 1]
    for o in shared:
        L.append(f"{o['id']}: {', '.join(w[1] for w in o['writers']) or 'no writer'} ▸ {', '.join(r[1] for r in o['readers']) or 'no reader'}")
    return f"{atlas.name} flow.json", "\n".join(L) + "\n"


def _graph(fl: dict) -> dict[str, list[tuple[str, str]]]:
    g: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)

    def link(a, b, kind):
        if a and b and a != b:
            g[a].append((b, kind))
            g[b].append((a, f"{kind} (back)"))

    for a in fl["activities"]:
        link(a["id"], a["module"], "entry")
        for s in a["steps"]:
            if s.get("module"):
                link(a["id"], s["module"], s["via"])
        for k in a["sinks"]:
            link(a["id"], k, "writes" if k.startswith("obj:") else "device")
    for c in fl["calls"]:
        for t in c["targets"]:
            link(c["from"][0], (t.get("to") or [None])[0], f"api {c['api'][4:]}.{c['slot']}")
            link((t.get("to") or [None])[0], t["dt"], "drives")
    for o in fl["objects"]:
        for w in o["writers"]:
            link(w[0], o["id"], "writes")
        for r in o["readers"]:
            link(o["id"], r[0], "read by")
    acts_by_mod = collections.defaultdict(list)
    for a in fl["activities"]:
        for m, fn in a["fns"]:
            acts_by_mod[(m, fn)].append(a["id"])
    for o in fl["objects"]:
        for r in o["readers"]:
            for aid in acts_by_mod.get((r[0], r[1]), []):
                link(o["id"], aid, "read by")
    for t in fl["threads"]:
        if t["entry"] and t["entry"][0]:
            link(t["id"], t["entry"][0], "runs")
    for f in fl["flows"]:
        if f["kind"] == "callback":
            link(f["from"][0], f["to"][0], "callback")
    return g


def _node(fl: dict, g: dict, ref: str) -> str | None:
    if ref in g:
        return ref
    for pre in ("act:", "obj:", "thr:", "dt:", "code:fw:", "code:zephyr:"):
        if pre + ref in g:
            return pre + ref
    for n in sorted(g):
        if n.endswith(":" + ref) or n.endswith("/" + ref) or n.split(":")[-1] == ref:
            return n
    return None


def flow_answer(ad: Path, atlas: Path | None, a: str, to: str | None = None) -> tuple[str | None, str]:
    fl = flow.read(atlas)
    if fl is None:
        return None, NO_FLOW
    g = _graph(fl)
    src = f"{atlas.name} flow.json"
    start = _node(fl, g, a)
    if not start:
        return None, f"{a!r} is not an activity, module, object, thread or devicetree node of this build's flow."
    if to is None:
        L = [f"{start}: what the image links it to (deterministic; co-occurrence for queues, said in each basis):"]
        for b, kind in sorted(set(g[start]), key=lambda x: (x[1], x[0])):
            L.append(f"  {kind:<28} {b}")
        r = fl["reach"].get(start)
        if r:
            L.append(f"  reach: {flow.reach_words(r['class'])}, by {', '.join(r['by']) or 'nothing'}; unresolved indirect calls: {r['unresolved_indirect']}")
        return src, "\n".join(L) + "\n"
    goal = _node(fl, g, to)
    if not goal:
        return None, f"{to!r} is not in this build's flow."
    prev = {start: None}
    q = collections.deque([start])
    while q:
        n = q.popleft()
        if n == goal:
            break
        for b, kind in g[n]:
            if b not in prev:
                prev[b] = (n, kind)
                q.append(b)
    if goal not in prev:
        return src, (f"No path from {start} to {goal} in the flow: {start} reaches {len(prev) - 1} nodes and {goal} is "
                     "not among them. The break is a fact of the image (no call, API call, queue or bus joins them).\n")
    path, n = [], goal
    while prev[n]:
        p, kind = prev[n]
        path.append((p, kind, n))
        n = p
    L = [f"{start} to {goal}, {len(path)} hops:"] + [f"  {p} ─{kind}→ {n}" for p, kind, n in reversed(path)]
    return src, "\n".join(L) + "\n"


def _kinds(acts: list[dict]) -> str:
    n = collections.Counter((a["mark"], a["kind"], a["reach"] if a["reach"] != "product" else "") for a in acts)
    return ", ".join(f"{m} {c} {k}" + (f" ({r})" if r else "") for (m, k, r), c in sorted(n.items(), key=lambda x: (x[0][1], x[0][2])))


def map_section(ad: Path, atlas: Path | None, compact: bool = False) -> list[str]:
    fl = flow.read(atlas)
    if fl is None:
        return []
    fdoc = features.load(ad)
    feats = {f["id"]: f for f in (fdoc or {}).get("features") or []}
    cl = activity.claims(fdoc)
    L = ["## What the firmware does", "",
         "What the image holds, read by rule from the ELF: an activity is an entry point with the path it allows, "
         "never a claim about run time. `activity <id>` for one, `threads`, `flow <a> --to <b>`.", ""]
    by: dict[str, list[dict]] = collections.defaultdict(list)
    for a in fl["activities"]:
        by[a["feature"] or ""].append(a)
    for fid in sorted(by, key=lambda k: (k == "", k)):
        head = f"- **{feats[fid]['name']}** (`{fid}`)" if fid in feats else "- **no feature yet**"
        if compact:
            rates = sorted({_rate(a["rate"]) for a in by[fid] if a["rate"]})
            L.append(f"{head}: {_kinds(by[fid])}" + (f"; {', '.join(rates)}" if rates else ""))
            continue
        L.append(head)
        for a in by[fid]:
            c = (cl.get(a["id"]) or (None, None))[1]
            bits = ", ".join(x for x in (_rate(a["rate"]), a["reach"] if a["reach"] != "product" else "") if x)
            L.append(f"  - {a['mark']} `{a['id']}` {_label(a, c)}{_tag(c) if c else ''}" + (f" ({bits})" if bits else ""))
    counts = collections.Counter(f["class"] for f in fl["findings"])
    if counts:
        L += ["", "Not done, by rule (info findings in checks.md): " +
              ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))]
    L.append("")
    return L
