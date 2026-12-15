from __future__ import annotations

import re

CHANNEL = r"(?:\.[A-Za-z0-9_]+)?"
REFDES = r"[A-Za-z][A-Za-z0-9_]*" + CHANNEL
REF = re.compile("^" + REFDES + "$")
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
    "act": re.compile(r"^act:[a-z0-9][a-z0-9-]*$"),
    "thr": re.compile(r"^thr:[A-Za-z0-9_.-]+$"),
    "sm": re.compile(r"^sm:[A-Za-z0-9_.-]+$"),
    "st": re.compile(r"^st:[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+$"),
    "obj": re.compile(r"^obj:(msgq|sem|queue|fifo|lifo|event|pipe|mutex|work|timer|chan|mbox|condvar):[A-Za-z0-9_.]+$"),
    "api": re.compile(r"^api:[A-Za-z0-9_]+$"),
    "cfg": re.compile(r"^cfg:([A-Z0-9_]+|[a-z0-9][a-z0-9-]*)$"),
    "ifc": re.compile(r"^ifc:[a-z0-9_-]+:[^\s]+$"),
    "mode": re.compile(r"^mode:[a-z0-9][a-z0-9-]*$"),
    "sw": re.compile(r"^sw:[A-Za-z0-9_.-]+$"),
}
LINK_PREFIX = {"modules": "code:", "dt": "dt:", "requirements": "req:", "externals": "ext:"}
PLANE = {"hw": "sch", "net": "sch", "pad": "sch", "grp": "sch", "feat": "feat", "ext": "feat", "periph": "bind", "pin": "bind",
         "dt": "bind", "cfg": "bind", "code": "code", "act": "code", "thr": "code", "sm": "code", "st": "code", "obj": "code",
         "api": "code", "req": "prod", "ifc": "prod", "mode": "prod", "sw": "bind", "prob": None}
KCONFIG = re.compile(r"^cfg:[A-Z0-9_]+$")


def plane_of(addr: str | None) -> str | None:
    if not isinstance(addr, str) or ":" not in addr:
        return None
    kind = addr.partition(":")[0]
    if kind == "cfg" and not KCONFIG.match(addr):
        return None
    return PLANE.get(kind)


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
