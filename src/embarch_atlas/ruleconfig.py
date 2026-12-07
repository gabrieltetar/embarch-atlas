"""Per-project rule configuration: `[rules]` in atlas.toml. A rule set off still runs and its count is stored; a scope
needs a reason; an unknown rule or parameter is refused, naming its line."""
from __future__ import annotations

import re
from pathlib import Path

from embarch_atlas import rules

LEVELS = ("error", "warning", "info", "off")
FAIL_ON = ("error", "warning", "never")
PARAMS = {"power-input-through-resistor": {"warning_ohm": float, "error_ohm": float},
          "image-over-flash": {"warn_percent": float},
          "diode-or-leakage": {"leak_min_ua": float}}
WHERE = re.compile(r"^(feat|grp|board|hw|net|periph|dt|tier):[A-Za-z0-9_.:+-]+$")


class Config:
    def __init__(self, raw: dict, text: str):
        self.raw = raw.get("rules") or {}
        self.text = text
        self.refused: list[str] = []
        self.severity: dict[str, str] = {}
        self.scopes: list[dict] = []
        self.params: dict[str, dict] = {}
        self.fail_on = self.raw.get("fail_on", "error")
        self.hide = list(self.raw.get("hide_classes") or ["map"])
        self._read()

    def line(self, *needles: str) -> int | None:
        for i, l in enumerate(self.text.splitlines(), 1):
            if all(n in l for n in needles):
                return i
        return None

    def refuse(self, what: str, *needles: str) -> None:
        n = self.line(*needles)
        self.refused.append(f"atlas.toml{f':{n}' if n else ''}: {what}")

    def _read(self) -> None:
        if self.fail_on not in FAIL_ON:
            self.refuse(f"fail_on {self.fail_on!r} is not one of {', '.join(FAIL_ON)}", "fail_on")
        for rid, sev in (self.raw.get("severity") or {}).items():
            if rules.get(rid) is None:
                self.refuse(f"no rule {rid!r}: a typo would silence nothing in silence", rid)
            elif sev not in LEVELS:
                self.refuse(f"{rid}: severity {sev!r} is not one of {', '.join(LEVELS)}", rid)
            else:
                self.severity[rules.get(rid)["id"]] = sev
        for s in self.raw.get("scope") or []:
            rid, where = s.get("rule"), s.get("where")
            if rules.get(rid or "") is None:
                self.refuse(f"scope names no rule {rid!r}", f'"{rid}"')
            elif not s.get("reason"):
                self.refuse(f"scope of {rid} on {where} has no reason: a scope a reviewer cannot read is refused", f'"{rid}"')
            elif not where or not WHERE.match(where):
                self.refuse(f"scope of {rid}: where {where!r} is not one address (feat:, grp:, board:, hw:, net:, periph:, dt:, tier:)", f'"{rid}"')
            elif s.get("severity") not in LEVELS:
                self.refuse(f"scope of {rid}: severity {s.get('severity')!r} is not one of {', '.join(LEVELS)}", f'"{rid}"')
            else:
                self.scopes.append({"rule": rules.get(rid)["id"], "where": where, "severity": s["severity"], "reason": s["reason"]})
        for rid, ps in (self.raw.get("params") or {}).items():
            known = PARAMS.get(rid)
            if known is None:
                self.refuse(f"no parameters for rule {rid!r}", rid)
                continue
            for k, v in ps.items():
                if k not in known:
                    self.refuse(f"{rid}: no parameter {k!r} (known: {', '.join(sorted(known))})", k)
                else:
                    self.params.setdefault(rid, {})[k] = known[k](v)


def load(ad: Path) -> Config:
    p = Path(ad) / "atlas.toml"
    if not p.is_file():
        return Config({}, "")
    import tomllib
    text = p.read_text()
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        c = Config({}, text)
        c.refused.append(f"atlas.toml: {e}")
        return c
    return Config(raw, text)


def homes(ad: Path) -> dict[str, set[str]]:
    from embarch_atlas.common import read_json
    out: dict[str, set[str]] = {}
    for gp in sorted(Path(ad).glob("boards/*/groups.json")):
        lab = gp.parent.name
        for g in read_json(gp).get("groups") or []:
            fid = (g.get("home") or {}).get("feature")
            if not fid:
                continue
            refs = out.setdefault(fid, set())
            refs.add(g["id"])
            for m in g.get("members") or []:
                refs |= {f"hw:{lab}:{m.get('ref')}", f"pad:{lab}:{m.get('ref')}-"}
    return out


def tiers(ad: Path) -> dict[str, set[str]]:
    from embarch_atlas.common import read_json
    p = Path(ad) / "story.json"
    out: dict[str, set[str]] = {}
    if p.is_file():
        for fid, t in (read_json(p).get("tiers") or {}).items():
            out.setdefault(f"tier:{t.get('tier')}", set()).add(fid)
    return out


def in_scope(v: dict, where: str, home: dict[str, set[str]], tier: dict[str, set[str]]) -> bool:
    addrs = set(v.get("subject") or []) | set(v.get("marks") or []) | {v.get("entity") or "", v.get("feature") or ""}
    kind, _, rest = where.partition(":")
    if kind == "board":
        return any(a.split(":")[1:2] == [rest] for a in addrs if a.count(":") >= 2)
    feats = tier.get(where, set()) if kind == "tier" else ({where} if kind == "feat" else set())
    if feats:
        inside = set().union(*(home.get(f, set()) for f in feats)) | feats
        return bool(addrs & inside) or any(a.startswith(p) for a in addrs for p in inside if p.endswith("-"))
    pads = f"pad:{rest}-" if kind == "hw" else None
    return where in addrs or any(a.startswith(where + "-") or a.startswith(where + ".") or (pads and a.startswith(pads)) for a in addrs)


def apply(doc: dict, cfg: Config, ad: Path) -> dict:
    home, tier = (homes(ad), tiers(ad)) if cfg.scopes else ({}, {})
    keep, hidden = [], {}
    for v in doc["violations"]:
        sev, why = cfg.severity.get(v["rule"]), None
        for s in cfg.scopes:
            if s["rule"] == v["rule"] and in_scope(v, s["where"], home, tier):
                sev, why = s["severity"], f"{s['where']}: {s['reason']}"
        if sev == "off":
            hidden[v["rule"]] = hidden.get(v["rule"], 0) + 1
            continue
        if sev and sev != v["severity"]:
            v["severity_reason"] = f"atlas.toml: {why or 'rules.severity'}"
            v["severity"] = sev
        keep.append(v)
    doc["violations"] = keep
    for r in doc["rules"]:
        r["hidden"] = hidden.get(r["id"], 0)
        conf = cfg.severity.get(r["id"])
        sc = [s for s in cfg.scopes if s["rule"] == r["id"]]
        if conf:
            r["severity"] = conf
            r["configured"] = {"severity": conf, "reason": "rules.severity", "where": None}
        elif sc:
            r["configured"] = {"severity": sc[0]["severity"], "reason": sc[0]["reason"], "where": sc[0]["where"]}
    doc["counts"]["hidden"] = sum(hidden.values())
    doc["not_run"] += [{"rule": "atlas.toml", "why": r} for r in cfg.refused]
    return doc


def changed_line(doc: dict) -> str | None:
    conf = [r for r in doc.get("rules") or [] if r.get("configured")]
    if not conf:
        return None
    off = [r for r in conf if r["configured"]["severity"] == "off"]
    rest = len(conf) - len(off)
    hidden = sum(r.get("hidden") or 0 for r in off)
    parts = []
    if off:
        parts.append(f"{len(off)} rule{'s' if len(off) > 1 else ''} off ({hidden} hidden)")
    if rest:
        parts.append(f"{rest} changed")
    return ", ".join(parts) + " by atlas.toml"
