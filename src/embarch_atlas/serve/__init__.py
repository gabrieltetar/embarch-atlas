from __future__ import annotations


def register(sub, groups) -> None:
    from . import server
    p = sub.add_parser("serve", help="the fact store as one MCP server over stdio: six read-only lookups, the store picked by HEAD")
    server.add_arguments(p)
    p.set_defaults(func=lambda a: server.serve(server.from_args(a)))
    from . import cache
    c = sub.add_parser("serve-cache", help=f"build the folder {cache.ENV} names: the index and the freshness check, keyed on all they read")
    cache.add_arguments(c)
    c.set_defaults(func=cache.run)
    from . import names
    n = sub.add_parser("names", help="every name the `about` lookup answers, with the address and the cite of each: for a chat that links a text")
    names.add_arguments(n)
    n.set_defaults(func=names.run)
