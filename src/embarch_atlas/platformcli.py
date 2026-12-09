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
