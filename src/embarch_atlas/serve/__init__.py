from __future__ import annotations


def register(sub, groups) -> None:
    from . import server
    p = sub.add_parser("serve", help="the fact store as one MCP server over stdio: eleven lookups, five walks, the store picked by HEAD")
    server.add_arguments(p)
    p.set_defaults(func=lambda a: server.serve(server.from_args(a)))
