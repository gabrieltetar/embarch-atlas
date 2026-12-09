from __future__ import annotations

import sys
from pathlib import Path


def cmd_declare(args) -> int:
    from .build import resolve_atlas_dir, target_config
    from .platformbasis import declare
    from .project import resolve_fw
    ad = resolve_atlas_dir(args)
    cfg = target_config(ad, args.target or "")
    if not cfg.get("fw"):
        print("platform declare: the firmware repo is unknown (atlas.toml [project] fw)", file=sys.stderr)
        return 2
    try:
        e = declare(ad, resolve_fw(Path(cfg["fw"]).resolve()), args.range, args.manifest, args.note)
    except ValueError as err:
        print(f"platform declare: {err}", file=sys.stderr)
        return 2
    print(f"declared: firmware {e['range']} was built with manifest commit {e['manifest']}")
    return 0


def _target_cfg(args):
    from .build import load_toml, resolve_atlas_dir, target_config
    ad = resolve_atlas_dir(args)
    name = getattr(args, "target", None) or next((t.get("name") for t in load_toml(ad).get("targets") or []), "")
    return ad, target_config(ad, name or "")


def cmd_gc(args) -> int:
    from . import modstore as MS
    from .platform import store_of
    ad, cfg = _target_cfg(args)
    if not cfg.get("fw"):
        print("platform gc: the firmware repo is unknown (atlas.toml [project] fw)", file=sys.stderr)
        return 2
    store = store_of(Path(cfg["fw"]), cfg)
    keep = args.keep or int((cfg.get("platform") or {}).get("keep") or MS.KEEP)
    gone = MS.evict(store, keep) if (store / MS.INDEX).is_file() else []
    for x in gone:
        print(f"removed {x['entry']} (last used by {x.get('last_used_by')})")
    print(f"{store}: {len(gone)} entries removed; the {keep} most recent platform keys of each target kept")
    return 0


def cmd_restore(args) -> int:
    from . import modstore as MS
    from .build import resolve_atlas
    from .common import read_json
    from .platform import store_of
    ad, cfg = _target_cfg(args)
    atlas = resolve_atlas(ad, args.atlas)
    st = read_json(atlas / "atlas.json")
    plat = st.get("platform") or {}
    store = store_of(Path(cfg["fw"]), cfg)
    top = Path(cfg.get("west_topdir") or ".")
    paths = {x["name"]: x["path"] for x in plat.get("projects") or []}
    rc = 0
    for b in (plat.get("run") or {}).get("built") or []:
        if b.get("from") != "store":
            continue
        project, tree12 = b["entry"].split("/", 1)
        clone = top / paths.get(project, project)
        try:
            path = MS.restore(store, project, tree12, clone=clone if (clone / ".git").exists() else None)
            print(f"{b['entry']}: {path}")
        except MS.StoreError as e:
            print(f"platform restore: {e}", file=sys.stderr)
            rc = 1
    return rc


def cmd_lock(args) -> int:
    from .build import find_west, west_projects
    from .platform import clones_of, west_config
    from .platformbasis import LOCK_FILE, write_lock
    from .project import resolve_fw
    ad, cfg = _target_cfg(args)
    if not args.write:
        print("platform lock: pass --write to write the lock file of HEAD", file=sys.stderr)
        return 2
    if not cfg.get("fw") or not cfg.get("west_topdir"):
        print("platform lock: atlas.toml must name [project] fw and west_topdir", file=sys.stderr)
        return 2
    top = Path(cfg["west_topdir"]).resolve()
    west = find_west(cfg)
    fw = resolve_fw(Path(cfg["fw"]).resolve())
    try:
        out, doc = write_lock(ad, fw, top, clones_of(west_projects(west, top)), west_config(west, top))
    except ValueError as e:
        print(f"platform lock: {e}", file=sys.stderr)
        return 1
    print(f"wrote {out} (lock key {doc['lock_key']}, {len(doc['projects'])} projects); commit it with: "
          f"git add -f {LOCK_FILE} && git commit")
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("platform", help="the platform a firmware commit pins: declare a pairing with a manifest commit")
    ps = p.add_subparsers(dest="platform_verb", required=True)
    d = ps.add_parser("declare", help="pair a firmware commit or range (A..B) with the manifest repo's commit it was "
                                      "built with; a declaration wins over every other basis")
    d.add_argument("range")
    d.add_argument("--manifest", required=True, help="the manifest repo's commit")
    d.add_argument("--target", help="the target whose fw repo the range names (default: any)")
    d.add_argument("--note")
    d.set_defaults(func=cmd_declare)
    g = ps.add_parser("gc", help="remove store entries no longer used by the most recent platform keys of each target")
    g.add_argument("--keep", type=int, help="platform keys kept per target (default: [platform] keep, else 2)")
    g.add_argument("--target")
    g.set_defaults(func=cmd_gc)
    r = ps.add_parser("restore", help="put back the store entries an atlas was built from, from the atlas's object store "
                                      "and the workspace's clones")
    r.add_argument("atlas")
    r.add_argument("--target")
    r.set_defaults(func=cmd_restore)
    k = ps.add_parser("lock", help="write embarch/platform.lock: the platform HEAD pins, for the engineer to commit; from "
                                   "then on that commit's basis is lock")
    k.add_argument("--write", action="store_true")
    k.add_argument("--target")
    k.set_defaults(func=cmd_lock)
    from .platformpreview import register as preview
    preview(ps)
