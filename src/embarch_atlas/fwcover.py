"""Firmware coverage on the ledger: a feature with hardware and no code in product reach, severities that follow the
feature's tier and the build's kind, and the declared exceptions, each stored with what it covered."""
from __future__ import annotations

import re
from pathlib import Path

from embarch_atlas import rules
from embarch_atlas.common import read_json

RAISED_TIERS = ("core", "safety")
PRODUCT = "product"
UNKNOWN = ("possible", "start-not-traced")
COVERAGE_EXCEPTED = ("driver-bench-only", "driver-unreached", "feature-no-activity", "feature-no-code", "feature-no-module",
                     "driver-self-only", "safety-function-not-in-product")


class Facts:
    def __init__(self, ad: Path, atlas: Path):
        fp, sp = Path(ad) / "features.json", Path(ad) / "story.json"
        self.features = {f["id"]: f for f in (read_json(fp).get("features") or [])} if fp.is_file() else {}
        self.tiers = {k: (v or {}).get("tier") for k, v in ((read_json(sp).get("tiers") or {}) if sp.is_file() else {}).items()}
        fl = Path(atlas) / "flow.json"
        self.reach = (read_json(fl).get("reach") or {}) if fl.is_file() else {}
        self.flow = fl.is_file()
        self.homed: set[str] = set()
        for gp in Path(ad).glob("boards/*/groups.json"):
            for g in read_json(gp).get("groups") or []:
                if (g.get("home") or {}).get("feature"):
                    self.homed.add(g["home"]["feature"])

    def tier(self, fid: str | None) -> str | None:
        seen = set()
        while fid and fid not in seen:
            seen.add(fid)
            if self.tiers.get(fid):
                return self.tiers[fid]
            fid = (self.features.get(fid) or {}).get("parent")
        return None

    def modules(self, fid: str) -> list[str]:
        return sorted(l["id"] for l in (self.features.get(fid) or {}).get("modules") or [] if not l.get("missing"))

    def classes(self, module: str) -> dict[str, str]:
        return {k: (v or {}).get("class") for k, v in self.reach.items() if k == module or k.startswith(module + "/")}

    def feature_of(self, module: str) -> str | None:
        best = None
        for fid, f in self.features.items():
            for l in f.get("modules") or []:
                if module == l["id"] or module.startswith(l["id"] + "/"):
                    if best is None or len(l["id"]) > best[1]:
                        best = (fid, len(l["id"]))
        return best[0] if best else None


def exception(F: Facts, fid: str, kind_build: str, core: bool) -> dict | None:
    f = F.features.get(fid) or {}
    now = {"modules": F.modules(fid)}
    if F.tier(fid) == "dormant":
        return {"kind": "dormant", "says": f"dormant by the story ({fid})", "covered": {"tier": "dormant"}, "changed": []}
    for e in f.get("elsewhere") or []:
        changed = [] if not e.get("covered") or e["covered"] == now else [{"field": "modules", "was": e["covered"].get("modules"), "now": now["modules"]}]
        where = e.get("target") or e.get("what")
        return {"kind": "elsewhere", "says": f"implemented by {where} ({e.get('basis') or e.get('prov')})", "covered": now, "changed": changed}
    b = f.get("bench_only")
    if b and not (kind_build == "production" and core):
        changed = [] if not b.get("covered") or b["covered"] == now else [{"field": "modules", "was": b["covered"].get("modules"), "now": now["modules"]}]
        return {"kind": "bench-only", "says": f"bench-only by declaration ({b.get('basis')})", "covered": now, "changed": changed}
    return None


def feature_no_code(L, F: Facts, kind_build: str) -> None:
    if not F.flow:
        L.not_run.append({"rule": "feature-no-code", "why": "no flow.json for this atlas: reach is unknown, which is not a pass"})
        return
    for fid, f in sorted(F.features.items()):
        if f.get("kind") == "commons" or fid not in F.homed:
            continue
        mods = F.modules(fid)
        classes = {m: c for mod in mods for m, c in F.classes(mod).items()}
        L.seen("feature-no-code", [fid])
        if PRODUCT in classes.values():
            continue
        tier = F.tier(fid)
        core = tier in RAISED_TIERS
        unknown = bool(set(classes.values()) & set(UNKNOWN))
        sev, why = ("warning", f"a {tier} feature") if core else ("info", None)
        if core and kind_build == "production":
            sev, why = "error", f"a {tier} feature in a production build"
        if unknown:
            sev, why = "info", "not traced: a module's reach is possible or waits on a start the image does not show"
        seen = ", ".join(f"{m} ({c})" for m, c in sorted(classes.items())[:4]) or "no module linked to it is in the image"
        row = L.emit("feature-no-code", [fid], f"{fid} has hardware and no code in product reach in this build: {seen}", severity=sev,
                     severity_reason=why, marks=[fid] + mods, planes=["firmware", "design"],
                     evidence=[{"src": "flow.json", "says": f"reach of {m}: {c}"} for m, c in sorted(classes.items())[:6]]
                     + [{"src": "searched", "says": "feature modules and their reach, activities, the devicetree uses of its groups"}],
                     settle="start it from product code, or declare it bench-only, elsewhere or dormant", source="coverage")
        if row:
            row["feature"], row["tier"] = fid, tier
            row["settle_cmd"] = f"embarch-atlas declare-feature {fid[5:]} --bench-only --basis \"<who, where>\""


def tier_moves(L, F: Facts, kind_build: str) -> None:
    for v in L.rows.values():
        if v["cls"] != "firmware-coverage":
            continue
        fid = v.get("feature")
        if fid is None and v["subject"] and v["subject"][0].startswith("code:"):
            fid = F.feature_of(v["subject"][0])
        if fid is None and v["subject"] and v["subject"][0].startswith("feat:"):
            fid = v["subject"][0]
        if fid is None:
            continue
        v["feature"], v["tier"] = fid, F.tier(fid)
        core = v["tier"] in RAISED_TIERS
        if v["rule"] == "driver-bench-only" and core and v["severity"] == "info":
            v["severity"], v["severity_reason"] = "warning", f"a {v['tier']} feature's driver"
        if v["rule"] in COVERAGE_EXCEPTED:
            ex = exception(F, fid, kind_build, core)
            if ex:
                v["exception"] = ex
                v["state"] = "exception-lapsed" if ex["changed"] else "excepted"


CALLBACK_SUBSYSTEMS = ("/console/", "/serial/", "/input/", "/logging/", "/shell/", "/clock_control/", "/pinctrl/", "/regulator/")
NOT_A_FUNCTION = re.compile(r"(_init|_shell|/shell)$")
SAFETY_ROLE = re.compile(r"(^|[/_-])(watchdog|wdt|iwdg|interlock|protect\w*|cut-?off|bq29\w*|failsafe|fail-safe|safety)($|[/_.-])", re.I)
SHALL = re.compile(r"\b(shall|must)\b", re.I)
FC_ACTIVE = ("product",)


def driver_self_only(L, F: Facts) -> None:
    for mod, r in sorted(F.reach.items()):
        if (r or {}).get("class") != "self-driven" or (r or {}).get("layer") != "drv":
            continue
        path = mod.split(":", 2)[-1]
        if any(s in f"/{path}/" for s in CALLBACK_SUBSYSTEMS) or NOT_A_FUNCTION.search(path):
            continue
        L.seen("driver-self-only", [mod])
        L.emit("driver-self-only", [mod], f"{mod} runs from its own start ({', '.join((r or {}).get('by') or []) or 'its init'}) and no "
               f"module outside it calls it: nothing in product reach consumes its output", severity="info",
               severity_reason="consumers are traced by the call graph only; a callback or a work queue is not followed",
               planes=["firmware", "firmware"], evidence=[{"src": "flow.json", "says": f"reach of {mod}: self-driven"}],
               settle="the product code that reads it, or declare the feature bench-only or dormant", source="coverage")


def requirement_no_activity(L, F: Facts, ad: Path, atlas: Path, kind_build: str) -> None:
    from embarch_atlas.join import Docs
    fl = Path(atlas) / "flow.json"
    acts = (read_json(fl).get("activities") or []) if fl.is_file() else []
    by_feat: dict[str, list[dict]] = {}
    for a in acts:
        if a.get("feature"):
            by_feat.setdefault(a["feature"], []).append(a)
    links = {l["id"]: fid for fid, f in F.features.items() for l in f.get("requirements") or []}
    for _d, r in Docs(Path(ad)).all_records("requirement"):
        text = " ".join(str(x) for x in [r.get("text")] + (r.get("q") if isinstance(r.get("q"), list) else [r.get("q")]) if x)
        rid = r.get("rid") or r["id"]
        fid = links.get(f"req:{rid}")
        if not r.get("fw_relevant") or not SHALL.search(text) or not fid:
            continue
        L.seen("requirement-no-activity", [f"req:{rid}"])
        mine = [a for f2, lst in by_feat.items() if f2 == fid or (F.features.get(f2) or {}).get("parent") == fid for a in lst]
        if any(a.get("reach") in FC_ACTIVE for a in mine):
            continue
        safety = F.tier(fid) == "safety" or bool(SAFETY_ROLE.search(text))
        sev = "warning" if safety and kind_build == "production" else "info"
        L.emit("requirement-no-activity", [f"req:{rid}"], f"req:{rid} is firmware-relevant and asks something the firmware must do, and "
               f"{fid} has no activity in product reach ({len(mine)} activity(ies) found, none in product)", severity=sev,
               severity_reason="a safety requirement in a production build" if sev == "warning" else
               "unmeasured: a requirement the translation marks firmware-relevant may be met by hardware", marks=[fid],
               planes=["design", "firmware"], evidence=[{"src": str(r.get("doc")), "says": text[:200]}],
               settle="the activity that performs it, or declare it elsewhere", source="coverage")


def safety_function_not_in_product(L, F: Facts, kind_build: str) -> None:
    for mod, r in sorted(F.reach.items()):
        path = mod.split(":", 2)[-1]
        if not SAFETY_ROLE.search(path) or NOT_A_FUNCTION.search(path):
            continue
        L.seen("safety-function-not-in-product", [mod])
        cls = (r or {}).get("class")
        if cls not in ("bench-only", "unreached"):
            continue
        sev = "error" if kind_build == "production" else "warning"
        L.emit("safety-function-not-in-product", [mod], f"{mod} looks like a safety function by its path and is {cls}: no product "
               f"code starts it", severity=sev, severity_reason="a production build" if sev == "error" else None,
               planes=["firmware", "firmware"], evidence=[{"src": "flow.json", "says": f"reach of {mod}: {cls}"}],
               settle="start it from product code, or say it is not a safety function", source="coverage")


def run(L, ad: Path, atlas: Path, kind_build: str) -> None:
    rules.require("feature-no-code")
    F = Facts(ad, atlas)
    feature_no_code(L, F, kind_build)
    if F.flow:
        driver_self_only(L, F)
        requirement_no_activity(L, F, ad, atlas, kind_build)
        safety_function_not_in_product(L, F, kind_build)
    tier_moves(L, F, kind_build)
