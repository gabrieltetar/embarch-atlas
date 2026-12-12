from __future__ import annotations

from pathlib import Path

from . import common

FIELDS = ("id", "question", "derivable", "walk", "start", "expect")


def parse(path: Path) -> dict | None:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---"):
        return None
    front = text.split("---", 2)[1]
    out: dict = {}
    for line in front.strip().splitlines():
        k, sep, v = line.partition(":")
        if sep and k.strip() in FIELDS:
            out[k.strip()] = v.strip().strip('"')
    if "id" not in out:
        return None
    out["expect"] = [x.strip() for x in out.get("expect", "").split("|") if x.strip()]
    return out


def run(ad: Path, atlas: Path, folder: Path) -> list[dict]:
    from . import walks
    rows = []
    for f in sorted(Path(folder).glob("*.md")):
        c = parse(f)
        if c is None:
            continue
        if c.get("derivable") != "yes" or not c.get("walk") or not c.get("start"):
            rows.append({"id": c["id"], "state": "not replayed", "why": "not derivable, or no walk and start"})
            continue
        out = walks.run(ad, atlas, c["start"], c["walk"])
        missing = [e for e in c["expect"] if e not in out]
        rows.append({"id": c["id"], "state": "answers" if not missing else "fails", "missing": missing,
                     "walk": c["walk"], "start": c["start"]})
    return rows


def cmd_cases(args) -> int:
    from .query import current_atlas
    ad = common.atlas_dir(args.atlas_dir)
    atlas = current_atlas(ad, args.atlas)
    if atlas is None:
        print("cases: no atlas")
        return 2
    rows = run(ad, atlas, Path(args.folder))
    for r in rows:
        print(f"{r['id']}: {r['state']}" + (f" (missing {', '.join(r['missing'])})" if r.get("missing") else ""))
    answered = sum(1 for r in rows if r["state"] == "answers")
    replayed = sum(1 for r in rows if r["state"] != "not replayed")
    print(f"{answered} of {replayed} replayed cases answer through their walk")
    return 0 if answered == replayed else 1


def register(sub, groups) -> None:
    p = sub.add_parser("cases", help="replay the derivable use cases of a folder through their walks and say which answer")
    p.add_argument("folder")
    p.add_argument("--atlas", help="atlas id (default: current)")
    p.set_defaults(func=cmd_cases)
