"""What the engineer's own atlas files say: circuit groups, features, interface items, modes, issues, answers, and the circuit claims
that a datasheet's pin records, a confirmed group's roles and a standard-function answer state.

An item keeps the strength its file gives it: a proposed one is `proposed`, a confirmed one keeps the engineer as its signer. A
link weaker than its item is a `rel` fact of its own, `proposed`, since a fact has one strength for all it says. No claim comes from
a name.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable, Iterator, Mapping

from .. import answers as an
from .. import boardfiles, hwissues
from . import store as st
from .ledger import Ledger

if TYPE_CHECKING:
    from .hwimport import Importer

GROUPS, FEATURES, STORY, BINDINGS = "groups.json", "features.json", "story.json", "boards/bindings.json"
ANSWERS = f"inventory/{an.ANSWERS_FILE}"
Claim = tuple[str, str, str]
ENGINEER = ("engineer-declared", "engineer-confirmed")
ROLE_CLAIMS = {"pull-up": "pulls", "pull-down": "pulls", "decoupling": "decouples", "bulk": "decouples"}
DONT_KNOW = "the engineer does not know"
UNUSED = ("fields", "fp")


def strength(row: Mapping[str, Any]) -> str:
    """An item's provenance: a draft is proposed whoever drafted it, a rule included."""
    from .hwimport import PROV
    prov = row.get("prov")
    return prov if prov in ENGINEER and row.get("status") != "proposed" else st.weakest(["proposed", PROV.get(prov, "proposed")])


def changed(link: Mapping[str, Any]) -> bool:
    """Whether the board changed under a link since the engineer confirmed it."""
    return any(not c.get("by") for c in link.get("changed") or [])


def basis_of(source: str, row: Mapping[str, Any], text: str) -> dict:
    said = row.get("basis")
    said = "; ".join(said) if isinstance(said, list) else said
    on = row.get("confirmed") or row.get("date") or row.get("declared") or ""
    return {"by": "engineer", "on": str(on), "text": str(said or text), "src": source}


class Product:
    def __init__(self, imp: "Importer"):
        self.imp = imp
        self.roles: list[tuple[dict, str, dict, dict]] = []                 # (the group's fact, its file, the group, a member)
        self.of_feature: dict[str, dict[str, tuple[dict, str]]] = {}        # feature -> group -> (the link, its file)

    # ---------------------------------------------------------------- writing

    def item(self, L: Ledger, address: str, v: dict, source: str, key: str, row: Mapping[str, Any], prov: str | None = None) -> dict:
        prov = prov or strength(row)
        return L.fact(address, v, [{"src": source, "key": key}], prov, deps=[source],
               basis=basis_of(source, row, f"stated in {self.imp.L.sources[source]['path']}") if prov in ENGINEER else None)

    def rest(self, plane: str, file: str, what: str, row: Mapping[str, Any], used: Iterable[str]) -> None:
        for k, x in row.items():
            if k not in used and x not in (None, "", [], {}):
                self.imp.L.unhome(plane, file, f"{what}.{k}", x)

    def link(self, L: Ledger, plane: str, file: str, what: str, prov: str, link: Mapping[str, Any], target: str | None, name: str,
             claim: Claim | None = None) -> bool:
        """Whether a link goes with its item, at the item's strength. A weaker one is the claim of a fact of its own."""
        if link.get("missing") or link.get("unresolved") or target is None:
            self.imp.L.unhome(plane, file, f"{what} (names nothing the import holds)", name)
            return False
        if claim and (st.rank(strength(link)) < st.rank(prov) or changed(link)):
            subject, predicate, obj = claim
            source = self.imp.declaration(file, "answer")
            board = next((a.split(":")[1] for a in (subject, obj) if a.startswith("grp:")), "product")
            L.fact(f"rel:{board}:{st.esc(f'{predicate}.{name}')}", {"subject": subject, "predicate": predicate, "object": obj},
                   [{"src": source, "key": name}], "proposed", deps=[source])
            return False
        if st.rank(strength(link)) > st.rank(prov):
            self.imp.L.unhome(plane, file, f"{what} (the engineer's, held no stronger than its proposed item)", name)
        return True

    # ---------------------------------------------------------------- circuit groups, one file a board revision

    def groups(self, L: Ledger, b: str, label: str, rev: str) -> None:
        imp = self.imp
        path = boardfiles.file(imp.atlas, label, GROUPS, rev)
        if not path.is_file():
            return
        doc = imp.json(path)
        file = imp.rel(path)
        for g in doc.get("groups") or []:
            source, address = imp.declaration(file, "answer"), f"grp:{b}:{st.esc(g['id'].split(':', 2)[2])}"
            prov, members = strength(g), []
            for m in g.get("members") or []:
                part = f"part:{b}:{st.esc(m['ref'])}"
                if self.link(L, "board", file, "groups.members", prov, m, part if L.get(part) else None, f"{g['id']} {m['ref']}",
                             (address, "contains", part)):
                    members.append((part, m))
            fact = self.item(L, address, {"name": g["name"], "members": [p for p, _ in members], "purpose": g.get("purpose")}, source, g["id"], g)
            self.rest("board", file, "groups", g, ("id", "name", "purpose", "members", "status", "prov", "confirmed", "basis", "home", "serves",
                                                   *UNUSED))
            if imp.quiet:
                continue
            self.roles += [(fact, file, g, m) for _, m in members]
            for x in [*([g["home"]] if g.get("home") else []), *(g.get("serves") or [])]:
                self.of_feature.setdefault(x["feature"], {}).setdefault(address, (x, file))      # the latest revision is drawn first
        imp.L.read("grp", f"board:{b}", len(doc.get("groups") or []))

    # ---------------------------------------------------------------- features and the story

    def product(self) -> None:
        imp, L = self.imp, self.imp.L
        path = imp.atlas / FEATURES
        rows = (imp.json(path).get("features") or []) if path.is_file() else []
        externals: dict[str, list[tuple[str, dict]]] = {}
        if rows:
            source = imp.declaration(FEATURES, "answer")
            for f in rows:
                prov, address = strength(f), f"feat:{st.esc(f['id'].partition(':')[2])}"
                reqs = [r["id"] for r in f.get("requirements") or []
                        if self.link(L, "product", FEATURES, "features.requirements", prov, r, r["id"] if L.get(r["id"]) else None,
                                     f"{f['id']} {r['id']}", (address, "meets", r["id"]))]
                grps = [g for g, (x, file) in sorted(self.of_feature.pop(f["id"], {}).items())
                        if self.link(L, "board", file, "groups.home", prov, x, g if g in imp.addresses else None, f"{g} {f['id']}",
                                     (address, "implemented-by", g))]
                self.item(L, address, {"name": f["name"], "requirements": sorted(set(reqs)), "groups": grps}, source, f["id"], f)
                for x in f.get("externals") or []:
                    externals.setdefault(x["id"], []).append((address, x))
                self.rest("product", FEATURES, "features", f, ("id", "name", "requirements", "externals", "status", "prov", "confirmed", "basis",
                                                               *UNUSED))
        for feature, links in sorted(self.of_feature.items()):
            for g, (_, file) in sorted(links.items()):
                L.unhome("board", file, "groups.home (a feature that is not in features.json)", f"{g} {feature}")
        self.story(externals)

    def story(self, externals: Mapping[str, list[tuple[str, dict]]]) -> None:
        imp, L = self.imp, self.imp.L
        path = imp.atlas / STORY
        used = set()
        if path.is_file():
            doc, source = imp.json(path), imp.declaration(STORY, "answer")
            if doc.get("purpose"):
                self.item(L, "says:story:purpose", {"text": doc["purpose"]["text"], "about": []}, source, "purpose", doc["purpose"])
            for side in ("inputs", "outputs"):
                for x in doc.get(side) or []:
                    prov, about, name = strength(x), [], x["id"].partition(":")[2]
                    for feat, link in externals.get(x["id"], []):
                        if self.link(L, "product", FEATURES, "features.externals", prov, link, feat, f"{feat} {x['id']}",
                                     (f"ifc:{st.esc(name)}", "about", feat)):
                            about.append(feat)
                    used.add(x["id"])
                    text = x["what"] + (f", to {x['to']}" if x.get("to") else "")
                    self.item(L, f"ifc:{st.esc(name)}", {"name": name, "text": text, "about": about}, source, f"{side}.{x['id']}", x)
                    self.rest("product", STORY, side, x, ("id", "what", "to", "prov", "confirmed", "basis"))
            for m in doc.get("modes") or []:
                reqs = [r for r in m.get("requirements") or [] if self.link(L, "product", STORY, "modes.requirements", "proposed", {},
                                                                             r if L.get(r) else None, f"{m['id']} {r}")]
                self.item(L, f"mode:{st.esc(m['id'].partition(':')[2])}", {"name": m["name"], "requirements": reqs}, source, m["id"], m)
                self.rest("product", STORY, "modes", m, ("id", "name", "requirements", "prov", "status", "basis"))
            for q, a in sorted((doc.get("answers") or {}).items()):
                said = DONT_KNOW if a.get("dont_know") else a.get("text") or f"choice {a.get('choice')}"
                self.item(L, f"says:story:{st.esc(q)}", {"text": f"{a['question']}: {said}", "about": []}, source, f"answers.{q}", a)
                self.rest("product", STORY, "answers", a, ("question", "text", "choice", "dont_know", "prov", "date", "basis"))
            for c in doc.get("chains") or []:
                imp.leave("product", STORY, c["id"], "chains (no kind of the contract holds a chain)")
            for feat in doc.get("tiers") or {}:
                imp.leave("product", STORY, f"tiers.{feat}", "tiers (no kind of the contract holds a tier)")
        for x in sorted(set(externals) - used):
            L.unhome("product", FEATURES, "features.externals (not an input or output of story.json)", x)

    # ---------------------------------------------------------------- the board's own remarks

    def issues(self) -> None:
        from .hwimport import board_id
        imp = self.imp
        rows = imp.json(hwissues.path(imp.atlas)).get("issues") or [] if hwissues.path(imp.atlas).is_file() else []
        file = f"boards/{hwissues.FILE}"
        for i in rows:
            b = board_id(i["board"])
            if b not in imp.board_labels:
                imp.leave("board", file, i["id"], "issues (a board the target does not have)")
                continue
            about = []
            for s in i.get("subject") or []:
                kind, _, name = s.partition(":")
                label, _, ref = name.partition(":")
                to = {"hw": f"part:{board_id(label)}:{st.esc(ref)}", "net": f"net:{board_id(label)}:{st.esc(ref)}",
                      "pin": f"pin:{(imp.chip or ':').split(':', 1)[1]}:{st.esc(name)}"}.get(kind)
                if to in imp.addresses or (to and imp.L.get(to)):
                    about.append(to)
                else:
                    imp.L.unhome("board", file, "issues.subject (names nothing the import holds)", s)
            from .hwconfigs import rw_address
            about += [rw_address(r) for r in i.get("reworks") or [] if imp.L.get(rw_address(r))]
            source = imp.declaration(file, "answer")
            self.item(imp.L, f"note:{b}:{st.esc(i['id'])}", {"text": i["title"], "about": about}, source, i["id"], i)
            self.rest("board", file, "issues", i, ("id", "title", "board", "subject", "reworks", "prov", "status", "basis"))

    def feeds(self, system: Mapping[str, Any], file: str) -> None:
        """`power_feeds`: where the engineer says a net is fed from. The text of a note, since its `from` may be no part of a board."""
        from .hwimport import PROV, board_id
        imp = self.imp
        for f in system.get("power_feeds") or []:
            label, net = (f["board"], str(f.get("net"))) if f.get("board") else feed_net(str(f.get("net")))
            b = board_id(label) if label else next(iter(imp.board_labels)) if len(imp.board_labels) == 1 else ""
            address, key = f"net:{b}:{st.esc(net)}", feed_key(f)
            if address not in imp.addresses or not f.get("from"):
                imp.leave("board", file, key, "power_feeds (a net the import does not hold, or no source)", f"{label}:{net}")
                continue
            source = imp.declaration(file, "answer")
            text = (f"{net} is fed from {f['from']}" + (f" through {f['via']}" if f.get("via") else "")
                    + (", and from nothing else" if f.get("only") else ""))
            prov = PROV.get(f["prov"], "proposed") if f.get("prov") else "engineer-declared"
            self.item(imp.L, f"note:{b}:{st.esc(f'feed.{net}.{f["from"]}')}", {"text": text, "about": [address]}, source, key, f, prov)
            self.rest("board", file, "power_feeds", f, ("board", "net", "from", "via", "only", "prov", "basis"))

    # ---------------------------------------------------------------- answers.toml

    def answers(self, configs: Mapping[str, Mapping[str, dict]]) -> None:
        imp = self.imp
        parts = {}
        for rows in configs.values():
            for f in rows.values():
                if f["kind"] == "part" and f["v"].get("mpn"):
                    parts.setdefault(an.norm(f["v"]["mpn"]), set()).add(f["a"])
        for mpn, a in sorted(imp.answers.items()):
            said = {"supplied": "its document is supplied", "not-needed": f"no document is needed: {a.get('why')}",
                    "standard-function": f"it is a {a.get('function')}, " + ", ".join(f"pin {k} is {v}" for k, v in (a.get("pins") or {}).items()),
                    "document": f"its document is {a.get('file')}"}.get(a.get("answer"))
            text = "; ".join(x for x in (said, *(f"{r['file']} is not its document" for r in a.get("rejected") or [])) if x)
            about = sorted(parts.get(an.norm(mpn), ()))
            boards = sorted({x.split(":")[1] for x in about})
            if not boards:
                imp.leave("board", ANSWERS, f"parts.{mpn}", "parts (no board part has this MPN)")
            for b in boards:
                self.item(imp.L, f"note:{b}:{st.esc(f'answer.{mpn}')}",
                          {"text": f"{mpn}: {text}", "about": [x for x in about if x.split(":")[1] == b]},
                          imp.declaration(ANSWERS, "answer"), f"parts.{mpn}", {}, "engineer-declared")
        for sha, d in sorted(imp.answered_docs.items()):
            text = "; ".join(x for x in (f"it is a {d['kind']}" if d.get("kind") else "",
                                         "it is not the MCU's reference manual" if d.get("not_reference_manual") else "") if x)
            self.item(imp.L, f"says:answers:{sha}", {"text": f"{d.get('file') or sha}: {text}", "about": []}, imp.declaration(ANSWERS, "answer"),
                      f"documents.{sha}", {}, "engineer-declared")

    # ---------------------------------------------------------------- circuit claims

    def claims(self, L: Ledger, rows: Mapping[str, dict], bare: Mapping[str, dict]) -> None:
        """The `rel` facts one configuration's parts and pads give. A part that is not fitted states none."""
        fitted = {a: f for a, f in rows.items() if f["kind"] == "part" and f["v"].get("fitted") is not False}
        pads: dict[str, list[dict]] = {}
        for f in rows.values():
            if f["kind"] == "pad" and f["v"].get("net") and f["v"]["part"] in fitted:
                pads.setdefault(f["v"]["part"], []).append(f)
        for part, held in sorted(pads.items()):
            for pad, said in self.pin_records(fitted[part], held):
                found = {stated(s["rec"], part, pad) for s in said}
                if len(found) > 1:
                    self.imp.once("board", "docs/*/records", "pin (two records of one pad say different things of it: no claim)", pad["a"])
                    continue
                [claim], s = found, said[0]
                if claim:
                    self.claim(L, claim, [fitted[part], pad], s, f"{fitted[part]['v']['ref']}.{pad['v']['number']}")
        for role in self.roles:
            self.role_claim(L, rows, bare, pads, fitted, *role)

    def claim(self, L: Ledger, claim: Claim, facts: list[dict], said: Mapping[str, Any], name: str) -> None:
        subject, predicate, obj = claim
        L.fact(f"rel:{subject.split(':')[1]}:{st.esc(f'{predicate}.{name}')}", {"subject": subject, "predicate": predicate, "object": obj},
               said["cites"], st.weakest(["deterministic", said["prov"], *(f["prov"] for f in facts)]),
               premises=[*(f["a"] for f in facts), *said["facts"]], deps={*said["deps"], *(d for f in facts for d in f.get("deps") or [])})

    def role_claim(self, L: Ledger, rows: Mapping[str, dict], bare: Mapping[str, dict], pads: Mapping[str, list[dict]], fitted: Mapping[str, dict],
                   group: dict, file: str, g: Mapping[str, Any], m: Mapping[str, Any]) -> None:
        role = m.get("role") or {}
        predicate = ROLE_CLAIMS.get(role.get("kind"))
        if predicate is None or rows.get(group["a"]) is not group:
            return
        b, name = group["a"].split(":")[1], f"{g['id']} {m['ref']}"
        part, net = f"part:{b}:{st.esc(m['ref'])}", f"net:{b}:{st.esc(str(role.get('net')))}"
        on = [p for p in pads.get(part, []) if p["v"]["net"] == net]
        if strength(g) not in ENGINEER or role.get("prov") not in ENGINEER:
            self.imp.once("board", file, "groups.members.role (no engineer confirmed it: no claim)", name)
        elif not on or any(rows[f["a"]] is not bare.get(f["a"]) for f in (fitted[part], *on)):
            self.imp.once("board", file, "groups.members.role (not fitted, off its net, or changed by a rework: no claim there)", name)
        else:
            said = {"cites": group["cites"], "deps": group["deps"], "prov": role["prov"], "facts": []}
            self.claim(L, (part, predicate, net), [group, fitted[part], *on], said, f"{m['ref']}.{role['net']}")

    def pin_records(self, part: Mapping[str, Any], pads: list[dict]) -> Iterator[tuple[dict, list[dict]]]:
        """Each pad with the pin records that speak of it: the datasheet's, by number and with no other name for it, else an answer's."""
        imp, v = self.imp, part["v"]
        said = imp.pin_said.get(v.get("chip") or v.get("type") or "", [])
        if said:
            declared = imp.bindings.get("packages") or {}
            package = declared.get(f"{imp.board_labels[part['a'].split(':')[1]]}:{v['ref']}", declared.get(v["ref"]))
            for pad in pads:
                number, name = pad["v"]["number"], pad["v"].get("name")
                every = [s for s in said if number in s["numbers"]]
                mine = [s for s in every if s["rec"].get("package") in (None, package)]
                if every and not mine:
                    imp.once("board", BINDINGS, "packages (the datasheet names this pin per package and the part's is not declared: no claim)",
                             f"{v['ref']}-{number}")
                agreed = [s for s in mine if not name or an.norm(name) == an.norm(s["rec"].get("name"))]
                if mine and not agreed:
                    imp.once("board", "docs/*/records", "pin (the schematic names the pad otherwise than the datasheet: no claim)",
                             f"{v['ref']}-{number} {name} / {mine[0]['rec'].get('name')}")
                if agreed:
                    yield pad, agreed
            return
        answer = an.find(imp.answers, v.get("mpn")) if not v.get("type") else None
        if answer and answer["answer"] == "standard-function":
            source = imp.declaration(ANSWERS, "answer")
            key = next(k for k in imp.answers if an.norm(k) == an.norm(v["mpn"]))
            got = an.pin_records(answer, {"pins": {p["v"]["number"]: {"name": p["v"].get("name")} for p in pads}})
            for pad in pads:
                if pad["v"]["number"] in got:
                    yield pad, [{"rec": got[pad["v"]["number"]], "cites": [{"src": source, "key": f"parts.{key}"}], "deps": [source],
                                 "prov": "engineer-declared", "facts": []}]


def feed_net(text: str) -> tuple[str, str]:
    """`<board>:<net>`, or a bare net."""
    label, colon, net = text.partition(":")
    return (label, net) if colon else ("", text)


def feed_key(f: Mapping[str, Any]) -> str:
    return f"power_feeds.{f.get('board') or ''}.{f.get('net')}.{f.get('from')}"


def stated(rec: Mapping[str, Any], part: str, pad: Mapping[str, Any]) -> Claim | None:
    """The claim a pin record states of its pad. `flow` says which way power moves through a supply pin, `dir` which way a signal does."""
    net = pad["v"]["net"]
    if rec.get("control") and rec.get("type") == "enable":
        return net, "enables", part
    if rec.get("type") == "supply" and (rec.get("flow") == "sink" or rec.get("generic")):
        return net, "powers", pad["a"]
    if rec.get("flow") == "source" or rec.get("dir") == "out":
        return part, "drives", net
    return None
