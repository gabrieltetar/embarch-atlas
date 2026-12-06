from __future__ import annotations

import re

DT_LABEL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
DT_PATH = re.compile(r"^/([A-Za-z0-9,._+@-]+(/[A-Za-z0-9,._+@-]+)*)?$")
FORMS = {
    "code": re.compile(r"^code:[a-z0-9_-]+:[A-Za-z0-9_.+-][^\s]*$"),
    "req": re.compile(r"^req:[A-Za-z0-9][A-Za-z0-9_.:/-]*$"),
    "ext": re.compile(r"^ext:[A-Za-z0-9][A-Za-z0-9_.-]*$"),
    "feat": re.compile(r"^feat:[a-z0-9][a-z0-9-]*$"),
    "grp": re.compile(r"^grp:[A-Za-z0-9_]+:[a-z0-9][a-z0-9-]*$"),
    "hw": re.compile(r"^hw:[A-Za-z0-9_]+:[^\s:]+$"),
    "net": re.compile(r"^net:[A-Za-z0-9_]+:[^\s]+$"),
    "pin": re.compile(r"^pin:[A-Za-z0-9_.]+$"),
    "periph": re.compile(r"^periph:[A-Za-z0-9_]+$"),
    "chain": re.compile(r"^chain:[a-z0-9][a-z0-9-]*$"),
}
LINK_PREFIX = {"modules": "code:", "dt": "dt:", "requirements": "req:", "externals": "ext:"}


def well_formed(addr: str | None) -> bool:
    if not isinstance(addr, str) or ":" not in addr:
        return False
    kind, _, key = addr.partition(":")
    if kind == "dt":
        return bool(DT_LABEL.match(key) or DT_PATH.match(key))
    form = FORMS.get(kind)
    return bool(form and form.match(addr))


def link_target(kind: str, target: str) -> str:
    if kind not in LINK_PREFIX:
        raise ValueError(f"link kind is one of {', '.join(LINK_PREFIX)} (got {kind!r})")
    target = (target or "").strip()
    prefix = LINK_PREFIX[kind]
    if not target.startswith(prefix):
        target = prefix + target
    if target == prefix or not well_formed(target):
        raise ValueError(f"{target!r} is not a well-formed {kind} address")
    return target
