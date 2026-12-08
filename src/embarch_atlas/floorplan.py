from __future__ import annotations

import collections
import itertools
import math
import re
from pathlib import Path

from embarch_atlas import netalias
from embarch_atlas.common import read_json, sha256_file
from embarch_atlas.prov import weakest

SCHEMA = 3
LAYOUT_ENGINE = 7
ENGINE_CHANGE = {4: "firmware strip added", 5: "firmware strip set to one row; block names capped at 24 characters",
                 6: "each peripheral block sized by its own name, so the block rows were packed again",
                 7: "blocks outside the origin tile pack with their tile's groups instead of a band of their own"}
LAYOUT_FILE = "map_layout.json"
INPUT_SCHEMA = 1

PART_GAP = 4
GROUP_PAD = 14
GROUP_HEAD = 24
GROUP_GAP = 18
GROUP_MIN_W = 96
FEATURE_PAD = 18
FEATURE_HEAD = 34
FEATURE_GAP = 46
FEATURE_MIN_W = 220
FEATURE_MIN_H = 120
FEATURE_MIN_SHARE = 0.08
REF_VIEW_W = 1076
REF_VIEW_H = 704
NAME_CHAR_PX = 7.2
NAME_PAD_PX = 24
HEAD_LINE_PX = 17
HEAD_PAD_PX = 12
GENERIC_NAME_CHARS = 12
LABEL_ROUNDS = 3
UPP_SETTLE = 0.04
WEST_CAPS = (1.0, 2.0, 3.0)
TILE_ASPECTS = (0.6, 0.8, 1.0, 1.3, 1.7, 2.2, 2.8, 3.4, 4.2, 5.0, 6.5, 8.0)
FEATURE_HEAD_MAX = 260
FEATURE_MIN_W_MAX = 720
STRIP_MIN_W = 220
FLOOR_ASPECT = 1.6
FEATURE_ASPECT = 1.3
GROUP_ASPECT = 1.6
STRIP_ASPECT = 3.0
FLOOR_SLACK = 1.15
STRIP_SLACK = 2.2
BLOCK_CAP = 420
TEST_POINT_RADIUS = 5
TEST_POINT_LABEL_GAP = 3
PAGE_SCALE_MIN = 1.0
PAGE_SCALE_MAX = 2.5
PAGE_SCALE_QUANTILE = 0.4
PAGE_SHARE = 0.7
PAGE_MAX_PARTS = 160
PAGE_VOID = 14
EXTENT_MODULE = 20
FW_JOIN = " · "
FLOOR_WIDTHS = (0.8, 1.0, 1.25)
FLOOR_ASPECT_WEIGHT = 0.6
ROW_NARROWING = (0.5, 0.6, 0.7, 0.8, 0.9)
SPLIT_EXHAUSTIVE_UPTO = 12
LINK_BEND_COST = 2 * 46
KEEP_SHARE = 0.5
SNAP_SLACK = 1.25
TOMBSTONE_BUILDS = 5
STRIP_ASPECT_FREE = 1.6
PITCH_SLACK = 10
PERIPH_W = 120
STRIP_ROWS = 1
STRIP_ROW_OF_HEAD = 0.5
ORIGIN_SPARE_BLOCKS = 1
CARD_GAP_UNITS = 4
LANE_GAP = 18.0
OUTSIDE_W = 220.0
OUTSIDE_H = 96.0
OUTSIDE_SHARE = 0.12
OUTSIDE_ASPECT = 0.45
SOURCE_X = 8.0
OUTSIDE_NAME_MAX = 26
OUTSIDE_LINES = 4
SHORT_NAME_WORDS = 3
IDLE_FOLD = "map:idle"
BLOCK_CHAR_UNITS = 10
BLOCK_PAD_UNITS = 24
SIDE_NAMES = 3
SIDE_ZONE = {"w": "west-core", "e": "transport", "n": "interface", "s": "platform"}
BLOCK_FAMILIES = (("clock", r"CLOCK|OSC|GRTC|HFXO|LFXO|POWER|REGULATOR|RESET|RCC|PWR"), ("gpio", r"^P\d+$|^GPIO(?!TE)|^PORT"),
                  ("bus", r"SPI|TWI|I2C|UART|USART|QSPI|I2S|PDM|CAN|USB|SDMMC|SAI"), ("timer", r"TIMER|PWM|RTC|WDT|LPTIM|^TIM\d"),
                  ("analog", r"SAADC|ADC|COMP|DAC|OPAMP"), ("event", r"DPPI|PPI|EGU|GPIOTE|EXTI|DMA"),
                  ("radio", r"RADIO|AAR|ECB|CCM|NFC"), ("security", r"CRACEN|KMU|TAMP|MPC|SPU|UICR|FICR|CRYP|RNG|HASH"))
BLOCKS_PER_LINE = 4
PERIPH_H = 56
CARD_BODY = 40
CHIP_W = 220
CHIP_H = 60
PORTAL_W = 440
RIBBON_ROW_GAP = 8
PORTAL_H = 120
STRIPS = ("map:unassigned", "map:no-home")
FACING = {"west-core": "r", "east-core": "l", "transport": "l", "interface": "b", "auxiliary": "b", "platform": "t",
          "power": "t", "service": "t", "dormant": "t", "untiered": "t", "origin": "t"}
ZONE_FACE = {"west-core": "w", "east-core": "e", "transport": "e", "interface": "n", "auxiliary": "n"}
STRIP_KIND = {"map:unassigned": "unassigned", "map:no-home": "no-home"}
STRIP_WIDTH_TRIES = (0.8, 1.0, 1.25, 1.6, 2.0, 2.5, 3.2)
BANDS_OF_THREE_FROM = 4
ROW_OF_ONE_UPTO = 4
LINK_OFFSET = {"rail": -6, "bus": 0, "signal": 6}
RAIL_AFFINITY = 0.25
BUS_FEATURES = 3
READ_BY_RUNGS = 6
CHAIN_READERS = {"driver": "driver of", "user": "takes the device of", "caller": "calls into"}
TOP_FEATURES = range(5, 13)
BUDGET_FEATURES = 12
BUDGET_BLOCKS = 15
BUDGET_PARTS = 60
FILL_WIDE = 0.6
FILL_PART = 0.25

ANCHOR_KINDS = ("ic", "connector", "transistor")
PASSIVE_KINDS = ("resistor", "capacitor", "inductor", "ferrite")
PROPOSED = ("deterministic", "llm-unverified")
ORIGINS = ("deterministic", "llm-unverified", "engineer-declared")
STATUS_RANK = {"ok": 0, "info": 1, "unv": 2, "warn": 2, "mis": 3}
BUS_USE = re.compile(r"I2C|SPI|UART|USART|CAN|USB|SDA|SCL|MOSI|MISO|SCK|QSPI|I2S|SAI|SDMMC|SDIO", re.I)
DT_PATH = re.compile(r"(/[\w@,.+-]+(?:/[\w@,.+-]+)*)")

PROV_VOCAB = {
    "deterministic": {"name": "rule", "outline": "dotted", "tag": None, "proposed": True},
    "llm-unverified": {"name": "drafted by LLM", "outline": "dashed", "tag": "proposed", "proposed": True},
    "engineer-confirmed": {"name": "engineer-confirmed", "outline": "solid", "tag": None, "proposed": False},
    "engineer-declared": {"name": "engineer-declared", "outline": "solid", "tag": None, "proposed": False},
}
ITEM_STATUS = {"proposed": "proposed", "confirmed": "confirmed", "confirmed-members-changed": "confirmed, members changed"}
ROLE_PHRASE = {
    "pull-up": "pull-up", "pull-down": "pull-down", "series": "series resistor", "decoupling": "decoupling",
    "bulk": "bulk capacitor", "divider": "divider", "shunt": "shunt", "bootstrap": "bootstrap", "strap": "strap",
    "esd": "ESD protection", "test-point": "test point", "feedback": "feedback network", "filter": "filter",
    "load-cap": "load capacitor", "ac-coupling": "AC coupling", "current-limit": "current limit",
    "matching": "matching network", "protection": "protection", "jumper": "jumper", "indicator": "indicator",
    "soft-start": "soft-start capacitor", "compensation": "compensation", "timing": "timing capacitor",
    "reset": "reset filter", "setting": "setting resistor", "power-inductor": "power inductor",
    "supply-filter": "supply filter", "clock": "clock source", "button": "button",
    "temperature-sense": "temperature sense",
}
PORT_DIRS = {"in": "input", "out": "output", "bidir": "both ways", "power": "supply", "ground": "ground"}
PORT_SIDE = {"in": "l", "power": "l", "out": "r"}
ENTITY_KINDS = {
    "part": ("Part", "hw:", "nodes"), "net": ("Net", "net:", "nets"), "pad": ("Part pin", "pad:", "nodes[].sym.pins"),
    "pin": ("MCU pin", "pin:", "nodes"), "periph": ("Peripheral", "periph:", "nodes"),
    "module": ("Module", "code:", "nodes"), "ext": ("External system", "ext:", "nodes"),
    "group": ("Circuit group", "grp:", "groups"), "feature": ("Feature", "feat:", "features"),
    "dt": ("Devicetree node", "dt:", "entities"), "req": ("Requirement", "req:", "entities"),
    "problem": ("Problem", "prob:", "problems"), "trail": ("Trail", "trail:", "trails"),
}
PLANES = [
    {"id": "sch", "name": "Schematic", "layers": ["hw"], "source": "hardware", "stage": 1},
    {"id": "feat", "name": "Features", "layers": [], "source": "design", "stage": 1},
    {"id": "bind", "name": "Binding", "layers": ["soc"], "source": "firmware", "stage": 2},
    {"id": "code", "name": "Code", "layers": ["drv", "mw", "app"], "source": "firmware", "stage": 2},
    {"id": "prod", "name": "Product", "layers": ["ext"], "source": "design", "stage": 2},
]
SOURCE_PLANE = {"Firmware": "firmware", "Build": "firmware", "Schematic": "hardware", "Datasheet": "specifications",
                "Atlas": "hardware"}


def _level(draw: list[str], label: list[str]) -> dict:
    return {"draw": draw, "label": label}


LEVELS = [
    {"id": "Z0", "name": "Product", "container": "floor", "fill": FILL_WIDE, "budget": BUDGET_FEATURES, "planes": {
        "sch": _level(["feature-outline", "group-block", "periph-block", "feature-link", "strip"], ["feature-name", "feature-roll", "periph-name"]),
        "feat": _level(["feature-tile", "feature-link", "strip"],
                       ["feature-name", "feature-purpose", "feature-prov", "feature-roll"])}},
    {"id": "Z1", "name": "Feature", "container": "feature", "fill": FILL_WIDE, "budget": BUDGET_BLOCKS, "planes": {
        "sch": _level(["feature-outline", "group-block", "periph-block", "group-port", "test-point-dot", "strip"],
                      ["feature-name", "group-name", "group-purpose", "group-roll", "port-net", "periph-name"]),
        "feat": _level(["feature-tile", "feature-link", "group-outline", "periph-block"],
                       ["feature-name", "feature-purpose", "feature-prov", "feature-roll", "group-name", "group-purpose", "group-roll",
                        "periph-name"])}},
    {"id": "Z2", "name": "Group", "container": "group", "fill": FILL_WIDE, "budget": BUDGET_PARTS, "planes": {
        "sch": _level(["feature-outline", "group-outline", "periph-block", "group-port", "part-symbol", "test-point-dot"],
                      ["group-name", "port-net", "refdes", "value", "role", "net-name", "periph-name"]),
        "feat": _level(["feature-tile", "group-outline", "periph-block"], ["feature-name", "group-name", "group-purpose", "periph-name"])}},
    {"id": "Z3", "name": "Part", "container": "part", "fill": FILL_PART, "budget": None, "planes": {
        "sch": _level(["group-outline", "periph-block", "part-symbol", "test-point-dot", "pin-stub"],
                      ["refdes", "value", "role", "net-name", "pin-name", "pin-net", "pin-fw", "cite", "periph-name"]),
        "feat": _level(["feature-tile", "group-outline"], ["feature-name", "group-name"])}},
]


def read_inputs(ad: Path, boards: list[str], log=print) -> dict:
    def load(path: Path):
        if not path.is_file():
            return None
        try:
            data = read_json(path)
        except (OSError, ValueError) as e:
            log(f"graph: {path.name} is not readable ({e}); drawn as if absent")
            return None
        if not isinstance(data, dict) or data.get("schema") != INPUT_SCHEMA:
            log(f"graph: {path} has no schema {INPUT_SCHEMA}; drawn as if absent")
            return None
        return data

    def key(path: Path) -> str | None:
        return sha256_file(path)[:12] if path.is_file() else None

    out = {"ad": ad, "roles": {}, "groups": {}, "keys": {}, "features": load(ad / "features.json"),
           "features_key": key(ad / "features.json"), "previous": None, "chains": None, "net_aliases": {}}
    for b in boards:
        d = ad / "boards" / b
        out["net_aliases"][b] = netalias.load(ad, b)
        out["roles"][b] = load(d / "roles.json")
        out["groups"][b] = load(d / "groups.json")
        out["keys"][b] = {"groups": key(d / "groups.json"), "roles": key(d / "roles.json")}
    from embarch_atlas import portals as portals_mod
    out["portals"] = portals_mod.build(ad, out["groups"])
    out["portal_claims"] = portals_mod.claimed_groups(out["portals"], out["groups"])
    prev = ad / LAYOUT_FILE
    if prev.is_file():
        try:
            out["previous"] = read_json(prev)
        except (OSError, ValueError):
            out["previous"] = None
    return out


def keeps_layout(ad: Path, atlas: Path) -> bool:
    if not (Path(ad) / "current.json").is_file():
        return True
    from embarch_atlas.query import current_atlas
    cur = current_atlas(Path(ad))
    return cur is None or Path(cur).resolve() == Path(atlas).resolve()


def empty_inputs(boards: list[str]) -> dict:
    return {"roles": {b: None for b in boards}, "groups": {b: None for b in boards},
            "keys": {b: {"groups": None, "roles": None} for b in boards}, "features": None, "features_key": None,
            "previous": None, "chains": None, "net_aliases": {}}


def ref_order(ref: str):
    m = re.fullmatch(r"([A-Za-z_]*)(\d+)(.*)", ref)
    return (m[1], int(m[2]), m[3]) if m else (ref, 0, "")


def strip_h(head: float) -> float:
    return grid_up(STRIP_ROWS * head * STRIP_ROW_OF_HEAD)


def periph_name(label: str) -> str:
    return re.sub(r"_(S|NS)$", "", re.sub(r"^GLOBAL_", "", str(label)))


def block_order(name: str, key: str) -> tuple:
    for rank, (_kind, pattern) in enumerate(BLOCK_FAMILIES):
        if re.search(pattern, name):
            return rank, name, key
    return len(BLOCK_FAMILIES), name, key


def short_label(label: str) -> str:
    text = re.sub(r"\s*\([^)]*\)\s*$", "", str(label)).strip() or str(label)
    return " ".join(text.split()[:SHORT_NAME_WORDS])


def name_chars(name: str) -> tuple[int, int]:
    words = str(name).split()
    best = len(name)
    for k in range(1, len(words)):
        best = min(best, max(len(" ".join(words[:k])), len(" ".join(words[k:]))))
    return len(name), best


def grid(v: float) -> float:
    return float(round(v))


def module_up(v: float) -> float:
    return float(math.ceil(round(v, 6) / EXTENT_MODULE) * EXTENT_MODULE)


def grid_up(v: float) -> float:
    return float(math.ceil(v - 1e-9))


def hit(a: tuple, b: tuple) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def nearest_free(want: tuple, extent: tuple, taken: list[tuple], least: tuple | None) -> tuple:
    l, t, r, b = extent
    wx, wy = want
    if least:
        wx, wy = max(wx, least[0] - l), max(wy, least[1] - t)

    def box(x, y):
        return (x + l, y + t, x + r, y + b)

    def free(x, y):
        if least and (x + l < least[0] or y + t < least[1]):
            return False
        me = box(x, y)
        return not any(hit(me, q) for q in taken)

    if free(wx, wy):
        return wx, wy
    me = box(wx, wy)
    blockers = [q for q in taken if hit(me, q)]
    xs = {q[2] - l for q in taken} | {q[0] - r for q in taken}
    ys = {q[3] - t for q in taken} | {q[1] - b for q in taken}
    near_x = {q[2] - l for q in blockers} | {q[0] - r for q in blockers} | {wx}
    near_y = {q[3] - t for q in blockers} | {q[1] - b for q in blockers} | {wy}
    cands = {(x, wy) for x in xs} | {(wx, y) for y in ys} | {(x, y) for x in near_x for y in near_y}
    for x, y in sorted(cands, key=lambda c: (math.hypot(c[0] - wx, c[1] - wy), c[1], c[0])):
        if free(x, y):
            return x, y
    return max(q[2] for q in taken) - l, wy


def settle(order: list[str], want: dict, ext: dict, taken: list[tuple] | None = None,
           least: tuple | None = None) -> dict:
    taken = list(taken or [])
    at = {}
    for i in order:
        l, t, r, b = ext[i]
        x, y = nearest_free(want[i], ext[i], taken, least)
        at[i] = (x, y)
        taken.append((x + l - PART_GAP, y + t - PART_GAP, x + r + PART_GAP, y + b + PART_GAP))
    return at


def page_scale(centres: dict, ext: dict) -> float:
    ids = sorted(centres)
    need = []
    for i in ids:
        worst = 0.0
        for j in ids:
            if i == j:
                continue
            dx, dy = abs(centres[i][0] - centres[j][0]), abs(centres[i][1] - centres[j][1])
            wide = max(ext[i][2] - ext[j][0], ext[j][2] - ext[i][0]) + PART_GAP
            tall = max(ext[i][3] - ext[j][1], ext[j][3] - ext[i][1]) + PART_GAP
            sx = wide / dx if dx > 1e-6 else math.inf
            sy = tall / dy if dy > 1e-6 else math.inf
            s = min(sx, sy)
            if s != math.inf:
                worst = max(worst, s)
        need.append(worst)
    if not need:
        return PAGE_SCALE_MIN
    need.sort()
    q = need[min(len(need) - 1, int(len(need) * PAGE_SCALE_QUANTILE))]
    return round(min(PAGE_SCALE_MAX, max(PAGE_SCALE_MIN, q)), 2)


def squeeze(at: dict, ext: dict, void: float) -> dict:
    out = dict(at)
    for axis in (0, 1):
        spans = sorted((out[i][axis] + ext[i][axis], out[i][axis] + ext[i][axis + 2], i) for i in out)
        shift, reach = 0.0, spans[0][1] if spans else 0.0
        moved = {}
        for lo, hi, i in spans:
            if lo - reach > void:
                shift += lo - reach - void
            moved[i] = shift
            reach = max(reach, hi)
        for i, d in moved.items():
            x, y = out[i]
            out[i] = (x - d, y) if axis == 0 else (x, y - d)
    return out


def orthogonal_route(a: dict, b: dict, tiles: list[dict]) -> list[list[float]] | None:
    half = FEATURE_GAP / 2
    ca = (a["x"] + a["w"] / 2, a["y"] + a["h"] / 2)
    cb = (b["x"] + b["w"] / 2, b["y"] + b["h"] / 2)
    xs = sorted({ca[0], cb[0]} | {t["x"] - half for t in tiles} | {t["x"] + t["w"] + half for t in tiles})
    ys = sorted({ca[1], cb[1]} | {t["y"] - half for t in tiles} | {t["y"] + t["h"] + half for t in tiles})
    walls = [(t["x"], t["y"], t["x"] + t["w"], t["y"] + t["h"]) for t in tiles if t["id"] not in (a["id"], b["id"])]

    def open_between(p, q):
        x0, x1 = sorted((p[0], q[0]))
        y0, y1 = sorted((p[1], q[1]))
        for wx0, wy0, wx1, wy1 in walls:
            if p[1] == q[1]:
                if wy0 < p[1] < wy1 and x0 < wx1 and wx0 < x1:
                    return False
            elif wx0 < p[0] < wx1 and y0 < wy1 and wy0 < y1:
                return False
        return True

    start = (xs.index(ca[0]), ys.index(ca[1]))
    goal = (xs.index(cb[0]), ys.index(cb[1]))
    best = {(start, None): 0.0}
    came: dict = {}
    frontier = [(0.0, start, None)]
    done = None
    while frontier:
        frontier.sort(key=lambda f: (f[0], f[1], str(f[2])))
        cost, node, heading = frontier.pop(0)
        if best.get((node, heading), math.inf) < cost:
            continue
        if node == goal:
            done = (node, heading)
            break
        for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nxt = (node[0] + step[0], node[1] + step[1])
            if not (0 <= nxt[0] < len(xs) and 0 <= nxt[1] < len(ys)):
                continue
            p, q = (xs[node[0]], ys[node[1]]), (xs[nxt[0]], ys[nxt[1]])
            if not open_between(p, q):
                continue
            c = cost + abs(p[0] - q[0]) + abs(p[1] - q[1]) + (LINK_BEND_COST if heading not in (None, step) else 0.0)
            if c < best.get((nxt, step), math.inf):
                best[(nxt, step)] = c
                came[(nxt, step)] = (node, heading)
                frontier.append((c, nxt, step))
    if done is None:
        return None
    path = []
    cur = done
    while cur is not None:
        path.append((xs[cur[0][0]], ys[cur[0][1]]))
        cur = came.get(cur)
    path.reverse()

    def inside(box, pt):
        return box["x"] <= pt[0] <= box["x"] + box["w"] and box["y"] <= pt[1] <= box["y"] + box["h"]

    def leave(box, pts):
        k = 0
        while k + 1 < len(pts) and inside(box, pts[k + 1]):
            k += 1
        if k + 1 >= len(pts):
            return pts
        p, q = pts[k], pts[k + 1]
        if p[1] == q[1]:
            edge = (box["x"] + box["w"] if q[0] > p[0] else box["x"], p[1])
        else:
            edge = (p[0], box["y"] + box["h"] if q[1] > p[1] else box["y"])
        return [edge] + pts[k + 1:]

    path = leave(a, path)
    path = list(reversed(leave(b, list(reversed(path)))))
    out = [path[0]]
    for k in range(1, len(path)):
        if k + 1 < len(path) and ((path[k - 1][0] == path[k][0] == path[k + 1][0]) or (path[k - 1][1] == path[k][1] == path[k + 1][1])):
            continue
        out.append(path[k])
    return [[grid(x), grid(y)] for x, y in out] if len(out) >= 2 else None


def shelf_pack(items: list[tuple], cap: float, gap: float, by_height: bool = True) -> tuple[dict, float, float]:
    if by_height:
        items = sorted(items, key=lambda it: (-it[2], -it[1], str(it[0])))
    at = {}
    x = y0 = shelf_h = 0.0
    col_x = col_w = col_y = 0.0
    wmax = 0.0
    column_open = False
    for key, w, h in items:
        if by_height and column_open and col_y + h <= shelf_h and w <= col_w:
            at[key] = (col_x, y0 + col_y)
            col_y += h + gap
            continue
        if x > 0 and x + w > cap:
            y0 += shelf_h + gap
            x, shelf_h = 0.0, 0.0
        at[key] = (x, y0)
        col_x, col_w, col_y, column_open = x, w, h + gap, True
        x += w + gap
        wmax = max(wmax, x - gap)
        shelf_h = max(shelf_h, h)
    return at, wmax, (y0 + shelf_h if items else 0.0)


def keep_and_place(children: list[tuple], kept: dict, least: tuple, room: tuple, gap: float) -> dict:
    at, taken = {}, []

    def box(x, y, w, h):
        return (x, y, x + w, y + h)

    def blocked(me):
        return [q for q in taken if hit(me, q)]

    size = {k: (w, h) for k, w, h in children}
    for k in sorted((k for k, _w, _h in children if k in kept), key=lambda k: (kept[k][1], kept[k][0], str(k))):
        w, h = size[k]
        x, y = max(kept[k][0], least[0]), max(kept[k][1], least[1])
        while True:
            over = blocked(box(x, y, w, h))
            if not over:
                break
            y = max(q[3] for q in over)
        at[k] = (x, y)
        taken.append((x - gap, y - gap, x + w + gap, y + h + gap))
    for k, w, h in children:
        if k in at:
            continue
        xs = sorted({least[0]} | {q[2] for q in taken})
        ys = sorted({least[1]} | {q[3] for q in taken})
        spot = None
        for y in ys:
            for x in xs:
                if x + w <= least[0] + room[0] and y + h <= least[1] + room[1] and not blocked(box(x, y, w, h)):
                    spot = (x, y)
                    break
            if spot:
                break
        if spot is None:
            spot = (least[0], max([q[3] for q in taken], default=least[1]))
        at[k] = spot
        taken.append((spot[0] - gap, spot[1] - gap, spot[0] + w + gap, spot[1] + h + gap))
    return at


class Plan:
    def __init__(self, graph: dict, inputs: dict, dt: dict | None, requirements, log):
        self.g = graph
        self.ad = inputs.get("ad")
        self.inp = inputs
        self.dt = dt or {}
        self.requirements = list(requirements or [])
        self.log = log
        self.nodes = {n["id"]: n for n in graph["nodes"]}
        self.parts = {i: n for i, n in self.nodes.items() if n["kind"] == "part"}
        self.nets = graph["nets"]
        self.boards = [b["board"] for b in graph["layout"].get("bands", [])] or sorted({n["board"] for n in self.parts.values()})
        self.portals = [p for p in inputs.get("portals") or [] if p["board"] in self.boards]
        self.portal_by = {p["id"]: p for p in self.portals}
        self.portal_claim = {g: p for g, p in (inputs.get("portal_claims") or {}).items() if p in self.portal_by}
        self.mcu = next((i for i, n in self.parts.items() if n.get("mcu")), None)
        self.net_parts: dict[str, list[str]] = {}
        for nid, n in self.nets.items():
            self.net_parts[nid] = sorted({f"hw:{n['board']}:{p.rsplit('-', 1)[0]}" for p in n.get("pins", [])} & set(self.parts))
        self.ext: dict[str, tuple] = {}
        self.group_of: dict[str, str] = {}
        self.groups: list[dict] = []
        self.group_by: dict[str, dict] = {}
        self.present: dict[str, list[str]] = {}
        self.features: list[dict] = []
        self.feature_by: dict[str, dict] = {}
        self.top_of: dict[str, str] = {}
        self.entities: list[dict] = []
        self.warnings: list[dict] = []
        self.footprints: dict[str, dict] = {}
        self.pos: dict[str, dict] = {}
        self.page: dict[str, dict | None] = {}
        self.fresh = True
        self.head, self.min_w = float(FEATURE_HEAD), float(FEATURE_MIN_W)
        self.upp: float | None = None
        self.heads: dict[str, float] = {}
        self.min_ws: dict[str, float] = {}
        self.outside_at: dict[str, dict] = {}
        self.block_w: dict[str, float] = {}
        self.west_cap = 1.0
        self.snapped: set[str] = set()
        self.blocks: dict[str, dict] = {}
        self.block_parent: dict[str, str] = {}
        self.chips: set[str] = set()
        self.mcu_feature: str | None = None
        self.origin: dict | None = None
        self.hearth = False
        self.restage: set[str] = set()
        self.zone: dict[str, str] = {}
        self.rel: dict[str, tuple] = {}
        self.zone_rects: dict[str, dict] = {}
        self.key: str | None = None
        self.tier: dict[str, str | None] = {}
        self.tier_prov: dict[str, str] = {}
        self.core: set[str] = set()
        self.side: dict[str, str | None] = {}
        self.stage_rank: dict[str, int] = {}
        self.chain_rows: list[list[str]] = []
        self.chain_views: list[dict] = []
        self.stage_groups: dict[str, list[str]] = {}
        self.block_side: dict[str, str] = {}
        self.moved_ids: list[str] = []
        self.floor_mode = "none"
        self.prev_ext: dict = {}
        self.tombs: dict[str, dict] = {}
        self.caps: dict[str, float | None] = {}
        self.prev_caps: dict[str, float | None] = {}

    def read_derived(self) -> None:
        from embarch_atlas import supply
        derived = self.inp.get("derived") or {}
        lifts = supply.enables(derived.get("supplies") or [])
        for g in self.groups:
            g["enables"] = [e for e in lifts.get(g["id"], []) if e["net"][4:] in self.nets and (e["to"] is None or e["to"] in self.feature_by)]
        reach: dict[str, list[dict]] = collections.defaultdict(list)
        for p in derived.get("peripherals") or []:
            if p["scope"] == "none" or p["id"] not in self.nodes:
                continue
            for f in p["features"]:
                if f["id"] in self.feature_by:
                    reach[f["id"]].append({"id": p["id"], "scope": p["scope"], "prov": f["prov"], "via": f["via"]})
        for f in self.features:
            f["peripherals"] = reach.get(f["id"], [])

    def read_story(self) -> None:
        doc, org = self.inp.get("story") or {}, self.inp.get("organize") or {}
        tops = {f["id"] for f in self.features if not f["parent"]}
        alias = {a: f["id"] for f in self.features for a in f["aliases"]}
        self.tier: dict[str, str | None] = {f: None for f in tops}
        self.tier_prov: dict[str, str] = {}
        for fid, t in (doc.get("tiers") or {}).items():
            fid = fid if fid in tops else alias.get(fid)
            if fid in tops:
                self.tier[fid], self.tier_prov[fid] = t.get("tier"), t.get("prov", "llm-unverified")
        self.core = {alias.get(f, f) for f in org.get("core") or []} & tops
        for f in self.core:
            self.tier[f] = self.tier.get(f) or "core"
        self.side: dict[str, str | None] = {}
        self.stage_rank: dict[str, int] = {}
        self.chain_rows: list[list[str]] = []
        self.chain_views = org.get("chains") or []
        primacy = {c["id"]: c.get("primacy") for c in doc.get("chains") or []}
        for n, c in enumerate(sorted(self.chain_views, key=lambda c: primacy.get(c["id"]) != "primary")):
            row = []
            for k, st in enumerate(c["stages"]):
                f = st.get("home")
                if f in tops:
                    self.stage_rank.setdefault(f, n * 1000 + k)
                    if f not in row:
                        row.append(f)
            self.chain_rows.append(row)
            for f, sd in (c.get("side") or {}).items():
                if f in tops and (f not in self.side or sd == "west"):
                    self.side[f] = sd
        self.stage_groups: dict[str, list[str]] = collections.defaultdict(list)
        for c in self.chain_views:
            for st in c["stages"]:
                r = st.get("resolved")
                if r in self.group_by and self.group_by[r]["home"]:
                    fam = self.group_by[r]["home"]["feature"]
                    if r not in self.stage_groups[fam]:
                        self.stage_groups[fam].append(r)

    def origin_ladder(self) -> dict | None:
        if not self.mcu:
            return None
        n = self.parts[self.mcu]
        twins = sorted(i for i, x in self.parts.items() if x.get("mpn") and x.get("mpn") == n.get("mpn") and x["kind"] == "part")
        cfg = {}
        try:
            from embarch_atlas.build import load_toml
            cfg = load_toml(self.ad).get("mcu") or {} if self.ad else {}
        except Exception:
            cfg = {}
        if len(twins) > 1 and not cfg.get("part"):
            return {"rung": 3, "entity": self.mcu, "tile": "map:origin",
                    "reason": f"two parts match the MCU rule ({', '.join(t.rsplit(':', 1)[1] for t in twins)}) and atlas.toml names neither"}
        gid = self.group_of.get(self.mcu)
        if not gid:
            return {"rung": 3, "entity": self.mcu, "tile": "map:origin", "reason": "no circuit group holds the MCU yet"}
        home = self.group_by[gid]["home"]
        if not home or home["feature"] not in self.top_of:
            return {"rung": 3, "entity": self.mcu, "tile": "map:origin", "reason": "the MCU's group has no feature yet"}
        top = self.top_of[home["feature"]]
        if top in self.core:
            return {"rung": 2, "entity": gid, "tile": "map:origin",
                    "reason": f"the MCU's group is homed in {self.feature_by[top]['name']}, a core feature: give the MCU's own circuits a feature (G11)"}
        return {"rung": 1, "entity": gid, "tile": top,
                "reason": f"the MCU's group is homed in {self.feature_by[top]['name']}, a {self.tier.get(top) or 'not yet tiered'} feature"}

    def plan_blocks(self) -> None:
        self.blocks: dict[str, dict] = {}
        self.block_parent: dict[str, str] = {}
        self.read_story()
        self.origin = self.origin_ladder()
        self.mcu_feature = self.origin["tile"] if self.origin and self.origin["rung"] == 1 else None
        self.hearth = bool(self.core) and self.origin is not None
        self.zone: dict[str, str] = {}
        for f in self.features:
            if not f["parent"]:
                from embarch_atlas.hearth import zone_of
                self.zone[f["id"]] = "origin" if f["id"] == self.mcu_feature else zone_of(self.tier.get(f["id"]), self.side.get(f["id"]))
        self.block_side: dict[str, str] = {}
        derived = (self.inp.get("derived") or {}).get("peripherals") or []
        host = self.mcu_feature or ("map:origin" if self.origin else None)
        idle = []
        for p in derived:
            pid = p["id"]
            if pid not in self.nodes:
                continue
            feats = [f["id"] for f in p["features"] if f["id"] in self.feature_by]
            if p["scope"] == "dedicated" and feats and feats[0] != self.mcu_feature:
                parent = feats[0]
                self.block_side[pid] = FACING.get(self.zone.get(feats[0], "untiered"), "t")
            elif host:
                if p["scope"] == "none" and not p.get("warn") and not p.get("change"):
                    idle.append(pid)
                    continue
                parent = host
                self.block_side[pid] = self._origin_side(feats if p["scope"] != "none" else [])
            else:
                continue
            self.blocks[pid] = {"id": pid, "kind": "periph", "of": pid, "aliases": []}
            self.block_parent[pid] = parent
        if idle and host:
            self.blocks[IDLE_FOLD] = {"id": IDLE_FOLD, "kind": "periph-fold", "of": None, "aliases": [], "members": sorted(idle)}
            self.block_parent[IDLE_FOLD] = host
            self.block_side[IDLE_FOLD] = "b"
        for f in self.features:
            if f["parent"]:
                continue
            for per in f.get("peripherals") or []:
                if per["scope"] == "shared" and per["id"] in self.blocks and self.block_parent.get(per["id"]) != f["id"]:
                    rid = f"ref:{f['id'][5:]}:{per['id'][7:]}"
                    self.blocks[rid] = {"id": rid, "kind": "periph-ref", "of": per["id"], "aliases": []}
                    self.block_parent[rid] = f["id"]
        for f in self.features:
            fam = [f["id"], *f["children"]]
            f["_card"] = not f["parent"] and not f["children"] and not any(g["home"] and g["home"]["feature"] in fam for g in self.groups) \
                and not any(self.block_parent.get(b) in fam for b in self.blocks)

    def _origin_side(self, users: list[str]) -> str:
        if not users:
            return "b"
        votes = collections.Counter(ZONE_FACE.get(self.zone.get(u, "untiered"), "s") for u in users)
        best = max(votes.values())
        core_side = {"w": 0, "e": 1, "n": 2, "s": 3}
        side = sorted((v for v in votes if votes[v] == best), key=lambda v: core_side[v])[0]
        return {"w": "l", "e": "r", "n": "t", "s": "b"}[side]

    def net_aliases(self) -> None:
        for board, doc in (self.inp.get("net_aliases") or {}).items():
            for net, olds in (doc or {}).get("aliases", {}).items():
                n = self.nets.get(f"{board}:{net}")
                if n is not None:
                    n["aliases"] = sorted(f"{board}:{o}" for o in olds)

    def extents(self) -> None:
        from embarch_atlas import graph as G
        net_text = {nid: n["name"] for nid, n in self.nets.items()}
        for i, n in self.parts.items():
            if n["sym_kind"] == "testpoint":
                reach = TEST_POINT_RADIUS + TEST_POINT_LABEL_GAP + G.text_w(n["ref"])
                self.ext[i] = (-float(TEST_POINT_RADIUS), -float(TEST_POINT_RADIUS), grid_up(reach), float(TEST_POINT_RADIUS))
                continue
            text = G.part_label(n)
            lab, (l, t, r, b) = G.place_label(n["sym"], text, net_text)
            n["sym"]["lab"] = {**lab, "t": text}
            self.ext[i] = (-module_up(-l), -module_up(-t), module_up(r), module_up(b))

    def fw_slots(self) -> dict[str, float]:
        from embarch_atlas import graph as G
        prev = (self.inp.get("previous") or {}).get("fw_slots") or {}
        out = {k: float(v) for k, v in prev.items() if isinstance(v, (int, float))}
        for nid, n in self.nets.items():
            if n.get("fw") and n["fw"].get("text"):
                out[nid] = max(out.get(nid, 0.0), grid_up(G.text_w(FW_JOIN + n["fw"]["text"])))
        return dict(sorted(out.items()))

    def read_features(self) -> None:
        file = self.inp.get("features") or {}
        raw = [f for f in file.get("features", []) if isinstance(f, dict) and f.get("id")]
        ids = {f["id"] for f in raw}
        alias = {a: f["id"] for f in raw for a in f.get("aliases", [])}
        self.feature_alias = alias
        for f in raw:
            parent = alias.get(f.get("parent"), f.get("parent"))
            parent = parent if parent in ids and parent != f["id"] else None
            item = {"id": f["id"], "aliases": list(f.get("aliases", [])), "name": f.get("name") or f["id"],
                    "purpose": f.get("purpose"), "kind": f.get("kind") if f.get("kind") in ("product", "commons") else "product",
                    "parent": parent, "children": [], **self._state(f), "groups": [], "served_by": [],
                    "variant": f.get("variant") or None, "elsewhere": list(f.get("elsewhere") or [])}
            for kind in ("modules", "dt", "requirements", "externals"):
                item[kind] = [{"id": l["id"], "prov": l.get("prov", "deterministic"), "basis": l.get("basis"),
                               "cite": l.get("cite"), "missing": bool(l.get("missing")),
                               **({"unresolved": True} if l.get("unresolved") else {})}
                              for l in f.get(kind, []) if isinstance(l, dict) and l.get("id")]
            self.features.append(item)
            self.feature_by[item["id"]] = item
        for f in self.features:
            top, seen = f, {f["id"]}
            while top["parent"] and top["parent"] not in seen:
                seen.add(top["parent"])
                top = self.feature_by[top["parent"]]
            self.top_of[f["id"]] = top["id"]
            if f["parent"] and f["parent"] != top["id"]:
                self.warnings.append({"code": "sub-feature-depth", "entity": f["id"],
                                      "text": f"{f['name']} sits two levels down; the map draws one sub-level, so it is drawn under {top['name']}"})
                f["parent"] = top["id"]
        for f in self.features:
            if f["parent"]:
                self.feature_by[f["parent"]]["children"].append(f["id"])

    @staticmethod
    def _state(item: dict) -> dict:
        prov = item.get("prov") if item.get("prov") in PROV_VOCAB else "deterministic"
        status = item.get("status")
        if prov in PROPOSED:
            status = "proposed"
        elif status not in ("confirmed", "confirmed-members-changed"):
            status = "confirmed"
        origin = item.get("origin") if item.get("origin") in ORIGINS else (prov if prov in ORIGINS else "llm-unverified")
        fields = {k: v for k, v in (item.get("fields") or {}).items() if v in PROV_VOCAB} if prov in PROPOSED else {}
        return {"status": status, "prov": prov, "origin": origin, "drafted": item.get("drafted"),
                "confirmed": item.get("confirmed"), "basis": list(item.get("basis") or []),
                "cites": list(item.get("cites") or []), **({"fields": fields} if fields else {})}

    def _feature_link(self, link) -> dict | None:
        if not isinstance(link, dict):
            return None
        fid = self.feature_alias.get(link.get("feature"), link.get("feature"))
        if fid not in self.feature_by:
            return None
        return {"feature": fid, "prov": link.get("prov", "deterministic"), "basis": link.get("basis")}

    def read_groups(self) -> None:
        overrides: dict[str, dict] = {}
        for board in self.boards:
            file = self.inp["groups"].get(board) or {}
            for g in file.get("groups", []):
                if not isinstance(g, dict) or not g.get("id") or g["id"] in self.group_by:
                    continue
                gid = g["id"]
                members, present = [], []
                for m in g.get("members", []):
                    pid = f"hw:{board}:{m['ref']}"
                    if pid in self.group_of:
                        self.log(f"graph: {pid} is listed in {self.group_of[pid]} and in {gid}; the first holds it")
                        continue
                    gone = bool(m.get("missing")) or pid not in self.parts
                    members.append({"id": pid, "prov": m.get("prov", "deterministic"), "basis": m.get("basis"), "missing": gone,
                                    **({"changed": list(m["changed"])} if m.get("changed") and not gone else {})})
                    if not gone:
                        self.group_of[pid] = gid
                        present.append(pid)
                        if m.get("role"):
                            overrides[pid] = m["role"]
                home = self._feature_link(g.get("home"))
                lost = None
                if isinstance(g.get("home"), dict) and g["home"].get("feature") and not home:
                    self.log(f"graph: {gid} names a home feature that features.json does not hold; drawn unassigned")
                    lost = {"feature": g["home"]["feature"], "prov": g["home"].get("prov", "deterministic"),
                            "basis": g["home"].get("basis"), "missing": True}
                serves = [s for s in (self._feature_link(l) for l in g.get("serves", [])) if s and (not home or s["feature"] != home["feature"])]
                item = {"id": gid, "aliases": list(g.get("aliases", [])), "board": board, "revision": file.get("revision"),
                        "name": g.get("name") or gid, "purpose": g.get("purpose"), **self._state(g),
                        "anchors": [f"hw:{board}:{a}" for a in g.get("anchors", []) if f"hw:{board}:{a}" in present],
                        "members": members, "ports": [], "internal_nets": [], "template": g.get("template"),
                        "instance": g.get("instance"), "home": home, "serves": serves, "layout": "packed", "page": None}
                item["_ports"] = [p for p in g.get("ports", []) if isinstance(p, dict) and f"{board}:{p.get('net')}" in self.nets]
                item["_lost_home"] = lost
                item["empty"] = not present
                self.groups.append(item)
                self.group_by[gid] = item
                self.present[gid] = present
        for i, n in self.parts.items():
            board = n["board"]
            gid = self.group_of.get(i)
            member = next((m for m in self.group_by[gid]["members"] if m["id"] == i), None) if gid else None
            role = overrides.get(i) or ((self.inp["roles"].get(board) or {}).get("roles") or {}).get(n["ref"])
            n["group"] = gid
            n["member_prov"] = member["prov"] if member else None
            n["role"] = self._role(board, role) if isinstance(role, dict) and role.get("kind") and role.get("text") else None

    def _role(self, board: str, role: dict) -> dict:
        of = f"hw:{board}:{role['of']}" if role.get("of") else None
        net = f"net:{board}:{role['net']}" if role.get("net") else None
        return {"kind": role["kind"], "of": of if of in self.parts else None,
                "net": net if net and net[4:] in self.nets else None, "text": role["text"],
                "prov": role.get("prov", "deterministic"), "basis": role.get("basis"), "cite": role.get("cite")}

    def link_nets(self) -> None:
        touching: dict[str, set[str]] = collections.defaultdict(set)
        for nid, parts in self.net_parts.items():
            gs = sorted({self.group_of[p] for p in parts if p in self.group_of})
            n = self.nets[nid]
            n["groups"] = gs
            inside = len(gs) == 1 and all(p in self.group_of for p in parts)
            n["group"] = gs[0] if inside else None
            for gid in gs:
                touching[gid].add(nid)
        mcu_group = self.group_of.get(self.mcu) if self.mcu else None
        sources: dict[str, set[str]] = collections.defaultdict(set)
        for g in self.groups:
            for p in g["_ports"]:
                if p.get("dir") == "out":
                    sources[f"{g['board']}:{p['net']}"].add(g["id"])
        for g in self.groups:
            gid = g["id"]
            g["internal_nets"] = sorted(f"net:{nid}" for nid in touching[gid]
                                        if self.nets[nid]["group"] == gid and not self.nets[nid].get("ground"))
            for p in g["_ports"]:
                nid = f"{g['board']}:{p['net']}"
                reach = [nid] + list(self.nets[nid].get("mates", []))
                if self.nets[nid].get("rail"):
                    to = sorted({s for r in reach for s in sources.get(r, ())} - {gid})
                else:
                    to = sorted({x for r in reach if r in self.nets for x in self.nets[r].get("groups", [])} - {gid})
                if gid != mcu_group:
                    pins = sorted({f"pin:{port}" for r in reach for port in (self.nets.get(r, {}).get("fw") or {}).get("port", [])})
                    to += [pin for pin in pins if pin in self.nodes]
                g["ports"].append({"net": f"net:{nid}", "dir": p.get("dir") if p.get("dir") in PORT_DIRS else None,
                                   "prov": p.get("prov", "deterministic"), "to": to, "x": 0.0, "y": 0.0,
                                   "side": PORT_SIDE.get(p.get("dir"), "b")})
            del g["_ports"]
        for f in self.features:
            f["groups"] = [{"id": g["id"], "prov": g["home"]["prov"], "basis": g["home"].get("basis"), "cite": None}
                           for g in self.groups if g["home"] and g["home"]["feature"] == f["id"]]
            f["served_by"] = [{"id": g["id"], "prov": s["prov"], "basis": s.get("basis"), "cite": None}
                              for g in self.groups for s in g["serves"] if s["feature"] == f["id"]]

    def read_entities(self) -> None:
        dt_nodes = self.dt.get("nodes") or {}
        by_label = {lab: path for path, n in sorted(dt_nodes.items()) for lab in (n.get("labels") or [])}
        wanted: dict[str, str] = {}

        def want(path: str | None) -> None:
            if path in dt_nodes:
                labels = dt_nodes[path].get("labels") or []
                wanted.setdefault(f"dt:{labels[0]}" if labels else f"dt:{path}", path)

        for n in self.nodes.values():
            for u in n.get("uses") or []:
                want(u.get("node"))
            want(n.get("node") if n["kind"] == "periph" else None)
        for e in self.g["edges"]:
            want(e.get("node"))
        linked: dict[str, list[str]] = collections.defaultdict(list)
        for f in self.features:
            for l in f["dt"]:
                key = l["id"][3:]
                path = by_label.get(key) or (key if key in dt_nodes else None)
                if path:
                    wanted.setdefault(l["id"], path)
                linked[l["id"]].append(f["id"])
            for l in f["requirements"]:
                linked[l["id"]].append(f["id"])
        for eid, path in sorted(wanted.items()):
            n = dt_nodes[path]
            self.entities.append({"id": eid, "kind": "dt", "label": eid[3:], "node": path,
                                  "compat": (n.get("compats") or [None])[0], "okay": bool(n.get("okay", n.get("status") == "okay")),
                                  "features": sorted(set(linked.get(eid, []))), "status": "ok"})
        seen = set()
        for doc, r in self.requirements:
            rid = r.get("rid")
            if not rid or f"req:{rid}" in seen:
                continue
            seen.add(f"req:{rid}")
            page = r.get("p")
            page = page[0] if isinstance(page, list) and page else page
            self.entities.append({"id": f"req:{rid}", "kind": "req", "label": str(rid), "rid": str(rid),
                                  "text": str(r.get("text") or rid),
                                  "cite": {"t": "doc", "doc": r.get("doc") or doc, "p": page if isinstance(page, int) and page > 0 else None},
                                  "features": sorted(set(linked.get(f"req:{rid}", []))), "status": "ok"})
        self.entity_by = {e["id"]: e for e in self.entities}
        history = {(h["doc"], h.get("p")) for h in ((self.inp.get("story") or {}).get("history") or [])}
        if history:
            for f in self.features:
                for l in f["requirements"]:
                    e = self.entity_by.get(l["id"])
                    cite = (e or {}).get("cite") or {}
                    if (cite.get("doc"), cite.get("p")) in history or (cite.get("doc"), None) in history:
                        l["historic"] = True
        for f in self.features:
            for kind, known in (("modules", self.nodes), ("externals", self.nodes), ("dt", self.entity_by),
                                ("requirements", self.entity_by)):
                for l in f[kind]:
                    if l["id"] not in known:
                        l["missing"] = True
        feats: dict[str, list[dict]] = collections.defaultdict(list)
        for f in self.features:
            for l in f["modules"]:
                if not l["missing"]:
                    feats[l["id"]].append({"id": f["id"], "prov": l["prov"]})
        for i, n in self.nodes.items():
            if n["kind"] == "module":
                n["features"] = feats.get(i, [])

    def mark_problems(self) -> None:
        by_path = collections.defaultdict(list)
        for e in self.entities:
            if e["kind"] == "dt":
                by_path[e["node"]].append(e)
        for p in self.g["problems"]:
            text = " ".join([str(p.get("key") or ""), p.get("title") or ""] + [str(r.get("says") or "") for r in p.get("rows", [])])
            marks = list(p.get("nodes", []))
            for path in DT_PATH.findall(text):
                for e in by_path.get(path, []):
                    if e["id"] not in marks:
                        marks.append(e["id"])
                    if STATUS_RANK[p["sev"]] > STATUS_RANK[e["status"]]:
                        e["status"] = p["sev"]
            p["marks"] = marks
            planes = []
            for r in p.get("rows", []):
                plane = SOURCE_PLANE.get(r.get("src"))
                if plane and plane not in planes:
                    planes.append(plane)
            if p.get("cls") == "second-look":
                planes = ["specifications", "hardware"]
            elif len(planes) == 1:
                planes = planes * 2
            elif not planes:
                planes = ["hardware", "firmware"]
            p["planes"] = planes[:2]

    def rolls(self) -> None:
        marked: dict[str, dict[str, set[str]]] = collections.defaultdict(lambda: collections.defaultdict(set))
        for p in self.g["problems"]:
            for i in p.get("marks", p.get("nodes", [])):
                marked[i][p["sev"]].add(p["id"])
        for cls, items in (self.g.get("info") or {}).items():
            for k, p in enumerate(items):
                for i in p.get("nodes", []):
                    marked[i]["info"].add(f"{cls}#{k}")

        def roll(entities: list[str], parts: list[str], proposed: int, ngroups: int | None) -> dict:
            hits = {sev: set().union(*(marked[i][sev] for i in entities if i in marked)) for sev in ("mis", "unv", "info")}
            out = {"mis": len(hits["mis"]), "unv": len(hits["unv"]), "info": len(hits["info"]), "proposed": proposed,
                   "not_grouped": 0, "parts": len(parts),
                   "test_points": sum(1 for i in parts if self.parts[i]["sym_kind"] == "testpoint")}
            if ngroups is not None:
                out["groups"] = ngroups
            return out

        def worst(r: dict) -> str:
            return "mis" if r["mis"] else ("unv" if r["unv"] else ("info" if r["info"] else "ok"))

        for g in self.groups:
            parts = self.present[g["id"]]
            proposed = len(parts) if g["status"] == "proposed" else sum(
                1 for m in g["members"] if m["prov"] in PROPOSED and not m["missing"])
            g["roll"] = roll(parts, parts, proposed, None)
            g["worst"] = worst(g["roll"])
            pending = (g["prov"] in PROPOSED or g.get("fields") or g["status"] == "confirmed-members-changed"
                       or any(m["prov"] in PROPOSED or m["missing"] or m.get("changed") for m in g["members"])
                       or any(p["prov"] in PROPOSED for p in g["ports"])
                       or (g["home"] and g["home"]["prov"] in PROPOSED) or any(x["prov"] in PROPOSED for x in g["serves"]))
            g["confirm_cmd"] = f"embarch-atlas declare-group {g['board']} {g['id'].split(':', 2)[2]} --confirm" \
                if pending and parts else None
        for f in self.features:
            family = [f["id"]] + f["children"]
            own = [g for g in self.groups if g["home"] and g["home"]["feature"] in family]
            parts = [i for g in own for i in self.present[g["id"]]]
            links = [l for x in family for kind in ("modules", "dt", "requirements", "externals")
                     for l in self.feature_by[x][kind] if not l["missing"]]
            proposed = sum(1 for g in own if g["status"] == "proposed" or g["home"]["prov"] in PROPOSED) + sum(
                1 for l in links if l["prov"] in PROPOSED)
            f["roll"] = roll(parts + [l["id"] for l in links], parts, proposed, len(own))
            f["worst"] = worst(f["roll"])
            mine = [l for kind in ("modules", "dt", "requirements", "externals") for l in f[kind] if not l["missing"]]
            pending = (f["prov"] in PROPOSED or f.get("fields") or any(l["prov"] in PROPOSED for l in mine)
                       or any(g["home"] and g["home"]["feature"] == f["id"] and g["home"]["prov"] in PROPOSED for g in self.groups)
                       or any(x["feature"] == f["id"] and x["prov"] in PROPOSED for g in self.groups for x in g["serves"]))
            f["confirm_cmd"] = f"embarch-atlas declare-feature --confirm {f['id']}" if pending else None

    def _page_centre(self, i: str) -> tuple | None:
        n = self.parts[i]
        box, pages = n.get("box"), n.get("pages") or []
        if not box or not pages:
            return None
        return pages[0], (box[0] + box[2]) / 2, (box[1] + box[3]) / 2

    def _blocks(self, ids: list[str], heads: list[str]) -> list[tuple[str | None, list[str]]]:
        idset = set(ids)
        heads = [h for h in heads if h in idset] or [i for i in ids if self.parts[i]["sym_kind"] in ANCHOR_KINDS]
        headset = set(heads)
        owned: dict[str | None, list[str]] = collections.defaultdict(list)
        for i in ids:
            if i in headset:
                continue
            n = self.parts[i]
            cands = [(n.get("role") or {}).get("of"), n.get("of")]
            head = next((c for c in cands if c in headset), None)
            if head is None and heads:
                mine = {p.get("net") for p in n["sym"]["pins"] if p.get("net") and not self.nets.get(p["net"], {}).get("rail")}
                share = [(sum(1 for p in self.parts[h]["sym"]["pins"] if p.get("net") in mine), h) for h in heads]
                best = max(s for s, _h in share)
                head = next(h for s, h in share if s == best) if best else None
            owned[head].append(i)
        out = [(h, owned.get(h, [])) for h in heads]
        if owned.get(None):
            out.append((None, owned[None]))
        return out

    def _block(self, head: str | None, sats: list[str]) -> tuple[float, float, dict]:
        from embarch_atlas import graph as G
        nodes = _Nodes(self.parts)

        def order(s):
            dot = self.parts[s]["sym_kind"] == "testpoint"
            return (dot, G._sat_order(nodes, head, s) if head else (1, 0, ref_order(self.parts[s]["ref"])))

        at = {}
        y = 0.0
        width = 0.0
        if head:
            l, t, r, b = self.ext[head]
            at[head] = (-l, -t)
            width, y = r - l, b - t + PART_GAP + 2
        sats = sorted(sats, key=order)
        total = sum(self.ext[s][2] - self.ext[s][0] + PART_GAP for s in sats)
        cap = max(width, min(BLOCK_CAP, total if head else math.sqrt(max(total, 1) * 70 * GROUP_ASPECT)))
        x = rowh = 0.0
        for s in sats:
            l, t, r, b = self.ext[s]
            w, h = r - l, b - t
            if x > 0 and x + w > cap:
                x, y, rowh = 0.0, y + rowh + PART_GAP, 0.0
            at[s] = (x - l, y - t)
            x += w + PART_GAP
            width = max(width, x - PART_GAP)
            rowh = max(rowh, h)
        height = y + rowh if sats else y - PART_GAP - 2
        return width, max(height, 0.0), at

    def _packed(self, ids: list[str], heads: list[str], aspect: float, cap: float | None = None,
                ordered: bool = False) -> tuple[dict, float, float]:
        blocks = []
        for k, (head, sats) in enumerate(self._blocks(ids, heads)):
            w, h, at = self._block(head, sats)
            blocks.append((k, w, h, at))
        area = sum((w + GROUP_GAP) * (h + GROUP_GAP) for _k, w, h, _at in blocks)
        widest = max((w for _k, w, _h, _at in blocks), default=0.0)
        cap = max(widest, cap if cap else math.sqrt(area * aspect))
        spots, w, h = shelf_pack([(k, bw, bh) for k, bw, bh, _at in blocks], cap, GROUP_GAP, by_height=not ordered)
        at = {}
        for k, _bw, _bh, inner in blocks:
            for i, (x, y) in inner.items():
                at[i] = (spots[k][0] + x, spots[k][1] + y)
        return at, w, h

    def _paged(self, ids: list[str]) -> tuple[dict, dict] | None:
        centres = {i: c for i in ids if (c := self._page_centre(i))}
        if len(ids) < 2 or len(ids) > PAGE_MAX_PARTS or not centres:
            return None
        pages = collections.Counter(c[0] for c in centres.values())
        page = sorted(pages, key=lambda p: (-pages[p], p))[0]
        on_page = {i: (c[1], c[2]) for i, c in centres.items() if c[0] == page}
        solid = [i for i in ids if self.parts[i]["sym_kind"] != "testpoint"] or ids
        if sum(1 for i in solid if i in on_page) < PAGE_SHARE * len(solid) or len(on_page) < 2:
            return None
        scale = page_scale(on_page, self.ext)
        boxes = [self.parts[i]["box"] for i in on_page]
        box = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]
        want = {i: (grid((x - box[0]) * scale), grid((y - box[1]) * scale)) for i, (x, y) in on_page.items()}
        order = sorted(on_page, key=lambda i: (-(self.ext[i][2] - self.ext[i][0]) * (self.ext[i][3] - self.ext[i][1]),
                                               ref_order(self.parts[i]["ref"])))
        at = squeeze(settle(order, want, self.ext), self.ext, PAGE_VOID)
        rest = sorted((i for i in ids if i not in on_page), key=lambda i: ref_order(self.parts[i]["ref"]))
        if rest:
            bottom = max(at[i][1] + self.ext[i][3] for i in at) + PART_GAP
            left = min(at[i][0] + self.ext[i][0] for i in at)
            x = left
            for i in rest:
                want[i] = (x - self.ext[i][0], bottom - self.ext[i][1])
                x += self.ext[i][2] - self.ext[i][0] + PART_GAP
            taken = [(at[i][0] + self.ext[i][0] - PART_GAP, at[i][1] + self.ext[i][1] - PART_GAP,
                      at[i][0] + self.ext[i][2] + PART_GAP, at[i][1] + self.ext[i][3] + PART_GAP) for i in at]
            at.update(settle(rest, want, self.ext, taken))
        sheet = self.parts[next(iter(sorted(on_page)))].get("sheet")
        board = self.parts[ids[0]]["board"]
        return at, {"doc": f"sch:{board}", "p": int(page), "sheet": sheet, "box": [round(v, 1) for v in box], "scale": scale}

    def _frame(self, at: dict, pad: float, head: float, min_w: float) -> tuple[dict, float, float]:
        if not at:
            return {}, min_w, head + 2 * pad
        x0 = min(x + self.ext[i][0] for i, (x, y) in at.items())
        y0 = min(y + self.ext[i][1] for i, (x, y) in at.items())
        x1 = max(x + self.ext[i][2] for i, (x, y) in at.items())
        y1 = max(y + self.ext[i][3] for i, (x, y) in at.items())
        out = {i: (grid(x - x0 + pad), grid(y - y0 + pad + head)) for i, (x, y) in at.items()}
        return out, max(min_w, grid_up(x1 - x0) + 2 * pad), grid_up(y1 - y0) + head + 2 * pad

    def _kept_parts(self, container: str, ids: list[str]) -> dict:
        prev = (self.prev_pos or {})
        return {i: (prev[i]["x"], prev[i]["y"]) for i in ids if i in prev and prev[i].get("in") == container}

    def _grew(self, i: str) -> bool:
        was = self.prev_ext.get(i)
        return was is None or tuple(was) != tuple(self.ext[i])

    def _grow(self, container: str, ids: list[str], kept: dict) -> tuple[dict, float, float]:
        least = (GROUP_PAD, GROUP_PAD + GROUP_HEAD)
        order = sorted(kept, key=lambda i: (self._grew(i), kept[i][1], kept[i][0], i))
        at = settle(order, kept, self.ext, None, least)
        taken = [(at[i][0] + self.ext[i][0] - PART_GAP, at[i][1] + self.ext[i][1] - PART_GAP,
                  at[i][0] + self.ext[i][2] + PART_GAP, at[i][1] + self.ext[i][3] + PART_GAP) for i in at]
        bottom = max((q[3] for q in taken), default=least[1])
        want = {}
        for i in sorted((i for i in ids if i not in kept), key=lambda i: ref_order(self.parts[i]["ref"])):
            n = self.parts[i]
            near = next((c for c in ((n.get("role") or {}).get("of"), n.get("of")) if c in at), None)
            tomb = self.tombs.get(i)
            if tomb and tomb.get("in") == container:
                want[i] = (tomb["x"], tomb["y"])
            elif near:
                want[i] = (at[near][0], at[near][1] + self.ext[near][3] - self.ext[i][1] + PART_GAP)
            else:
                want[i] = (least[0] - self.ext[i][0], bottom - self.ext[i][1])
            spot = settle([i], want, self.ext, taken, least)[i]
            at[i] = spot
            taken.append((spot[0] + self.ext[i][0] - PART_GAP, spot[1] + self.ext[i][1] - PART_GAP,
                          spot[0] + self.ext[i][2] + PART_GAP, spot[1] + self.ext[i][3] + PART_GAP))
        old = self.prev_fp.get(container) or {}
        w, h = self._content(at)
        return at, grid_up(max(w, old.get("w", 0.0))), grid_up(max(h, old.get("h", 0.0)))

    def _content(self, at: dict) -> tuple[float, float]:
        w = max([GROUP_MIN_W] + [x + self.ext[i][2] + GROUP_PAD for i, (x, y) in at.items()])
        h = max([GROUP_HEAD + 2 * GROUP_PAD] + [y + self.ext[i][3] + GROUP_PAD for i, (x, y) in at.items()])
        return grid_up(w), grid_up(h)

    def _oversized(self, old_id: str | None, w: float, h: float) -> bool:
        was = self.prev_fp.get(old_id or "") or {}
        return bool(was) and not was.get("pinned") and was["w"] * was["h"] > SNAP_SLACK * w * h

    def _repacked(self, item_id: str) -> None:
        self.snapped.add(item_id)
        if item_id not in self.moved_ids:
            self.moved_ids.append(item_id)

    def lay_group(self, g: dict) -> tuple[float, float]:
        gid = g["id"]
        ids = self.present[gid]
        old_id = self._previous_id(g)
        kept = self._kept_parts(old_id, ids) if old_id else {}
        memo = (self.prev_groups or {}).get(old_id) if old_id else None
        if kept and memo:
            at, w, h = self._grow(old_id, ids, kept)
            g["layout"], g["page"] = memo.get("layout", "packed"), memo.get("page")
            if self._oversized(old_id, *self._content(at)):
                kept = {}
                self._repacked(gid)
        if not (kept and memo):
            paged = self._paged(ids)
            if paged:
                at, g["page"] = paged
                g["layout"] = "page"
            else:
                at, _w, _h = self._packed(ids, g["anchors"], GROUP_ASPECT)
                g["layout"], g["page"] = "packed", None
            at, w, h = self._frame(at, GROUP_PAD, GROUP_HEAD, GROUP_MIN_W)
        for i, (x, y) in at.items():
            self.pos[i] = {"in": gid, "x": x, "y": y}
        return w, h

    def lay_strip(self, board: str, cap: float | None) -> tuple[float, float]:
        sid = f"map:not-grouped:{board}"
        ids = sorted((i for i, n in self.parts.items() if n["board"] == board and i not in self.group_of),
                     key=lambda i: (self.parts[i].get("sheet") or "", ref_order(self.parts[i]["ref"])))
        heads = sorted((i for i in ids if self.parts[i]["sym_kind"] in ANCHOR_KINDS),
                       key=lambda i: (not self.parts[i].get("mcu"), self.parts[i].get("sheet") or "", ref_order(self.parts[i]["ref"])))
        at, _w, _h = self._packed(ids, heads, STRIP_ASPECT, cap, ordered=True)
        at, w, h = self._frame(at, GROUP_PAD, GROUP_HEAD, STRIP_MIN_W)
        for i, (x, y) in at.items():
            self.pos[i] = {"in": sid, "x": x, "y": y}
        return w, h

    def _previous_id(self, item: dict) -> str | None:
        if self.fresh:
            return None
        return next((i for i in [item["id"]] + item.get("aliases", []) if i in self.prev_fp), None)

    def _rel(self, child_old: str, parent_old: str) -> tuple | None:
        c, p = self.prev_fp.get(child_old), self.prev_fp.get(parent_old)
        if not c or not p or c.get("parent") != parent_old:
            return None
        return c["x"] - p["x"], c["y"] - p["y"]

    def lay_feature(self, fid: str, cap: float | None, sizes: dict, inner: dict, aspect: float = FEATURE_ASPECT) -> None:
        f = self.feature_by[fid]
        children = [(g["id"], *sizes[g["id"]]) for g in self.groups if g["home"] and g["home"]["feature"] == fid]
        children += [(b, *self._block_size(b)) for b in sorted(self.blocks) if self.block_parent[b] == fid]
        for c in f["children"]:
            self.lay_feature(c, None, sizes, inner, aspect)
            children.append((c, *sizes[c]))
        old = self._previous_id(f)
        head = self.heads.get(fid, self.head)
        least = (FEATURE_PAD, FEATURE_PAD + head + strip_h(head))
        repack = cap is None and old and (any(k in self.snapped for k, _w, _h in children) or fid in self.restage)
        if old and cap is None and not repack:
            was = self.prev_fp[old]
            mirror = self.zone.get(self.top_of.get(fid, fid)) == "west-core"
            kept = {}
            for k, cw, _h in children:
                item = self.group_by.get(k) or self.feature_by.get(k) or self.blocks[k]
                child_old = self._previous_id(item)
                rel = self._rel(child_old, old) if child_old else None
                if rel:
                    prev_w = self.prev_fp[child_old]["w"]
                    kept[k] = (was["w"] - rel[0] - prev_w, rel[1]) if mirror else rel
            at = keep_and_place(children, kept, least, (was["w"] - 2 * FEATURE_PAD, was["h"] - head - strip_h(head) - 2 * FEATURE_PAD),
                                GROUP_GAP)
            content_w = max([self._min_w(fid) + 2 * FEATURE_PAD] + [at[k][0] + cw + FEATURE_PAD for k, cw, _h in children])
            content_h = max([FEATURE_MIN_H + strip_h(head)] + [at[k][1] + ch + FEATURE_PAD for k, _w, ch in children])
            repack = self._oversized(old, grid_up(content_w), grid_up(content_h))
            w, h = max(was["w"], content_w), max(was["h"], content_h)
            if mirror:
                at = {k: (grid_up(w) - at[k][0] - cw, at[k][1]) for k, cw, _h in children}
        if repack:
            self._repacked(fid)
        if old and cap is None and not repack:
            self.caps[fid] = self.prev_caps.get(old)
        if not (old and cap is None) or repack:
            cap = cap or (self.prev_caps.get(old) if old else None)
            banded = fid == self.mcu_feature
            body = [c for c in children if c[0] not in self.blocks or not banded]
            edge = [c for c in children if c[0] in self.blocks and banded]
            area = sum((cw + GROUP_GAP) * (ch + GROUP_GAP) for _k, cw, ch in body)
            widest = max((cw for _k, cw, _h in body), default=0.0)
            room = max(widest, (cap - 2 * FEATURE_PAD) if cap else math.sqrt(area * aspect))
            self.caps[fid] = grid_up(room + 2 * FEATURE_PAD)
            spots, cw, ch = self._stage_pack(fid, body, room)
            spots, cw, ch = self._edge_blocks(fid, spots, cw, ch, edge)
            inner_w = max(cw, self._min_w(fid))
            head = self._head_for(fid, inner_w)
            at = {k: (FEATURE_PAD + x, FEATURE_PAD + head + strip_h(head) + y) for k, (x, y) in spots.items()}
            w = inner_w + 2 * FEATURE_PAD
            h = max(ch + head + strip_h(head) + 2 * FEATURE_PAD, FEATURE_MIN_H + strip_h(head))
            if f.get("_card"):
                h = head + strip_h(head) + 2 * FEATURE_PAD + CARD_BODY
        self.heads[fid] = head
        inner[fid] = at
        sizes[fid] = (grid_up(w), grid_up(h))

    def _block_name(self, b: str) -> str:
        return self._block_names(b)[0]

    def _block_names(self, b: str) -> tuple[str, str]:
        from embarch_atlas import planedata
        blk = self.blocks.get(b) or {}
        if blk.get("kind") == "periph-fold":
            return f"{len(blk['members'])} with no feature", ""
        of = blk.get("of") or b
        n = self.nodes.get(of) or {}
        return planedata.block_name(n.get("label") or of.split(":", 1)[-1], n.get("node"), self.dt.get("nodes") or {})

    def _block_full(self, of: str) -> str:
        from embarch_atlas import planedata
        n = self.nodes.get(of) or {}
        return planedata.block_full_name(n.get("label") or of.split(":", 1)[-1], n.get("node"), self.dt.get("nodes") or {})

    def _block_size(self, b: str) -> tuple[float, float]:
        if b in self.block_w:
            return self.block_w[b], float(PERIPH_H)
        return self._name_w(b), float(PERIPH_H)

    def _name_w(self, b: str) -> float:
        return max(float(PERIPH_W), grid_up(len(self._block_name(b)) * BLOCK_CHAR_UNITS + BLOCK_PAD_UNITS))

    def size_blocks(self) -> None:
        by_parent: dict[str, list[str]] = collections.defaultdict(list)
        for b, parent in self.block_parent.items():
            by_parent[parent].append(b)
        for parent, bs in by_parent.items():
            for b in bs:
                self.block_w[b] = self._name_w(b)

    def _name_px(self, fid: str) -> tuple[float, float]:
        one, two = name_chars(self.feature_by[fid]["name"])
        return one * NAME_CHAR_PX + NAME_PAD_PX, two * NAME_CHAR_PX + NAME_PAD_PX

    def _min_w(self, fid: str) -> float:
        if fid in self.min_ws:
            return self.min_ws[fid]
        if self.upp is None or fid not in self.feature_by:
            return self.min_w
        self.min_ws[fid] = grid_up(min(FEATURE_MIN_W_MAX, max(FEATURE_MIN_W, self._name_px(fid)[1] * self.upp)))
        return self.min_ws[fid]

    def _head_for(self, fid: str, inner_w: float) -> float:
        if self.upp is None or fid not in self.feature_by:
            return self.head
        lines = 1 if inner_w >= self._name_px(fid)[0] * self.upp else 2
        return grid_up(min(FEATURE_HEAD_MAX, max(FEATURE_HEAD, (lines * HEAD_LINE_PX + HEAD_PAD_PX) * self.upp)))

    def _stage_pack(self, fid: str, body: list[tuple], room: float) -> tuple[dict, float, float]:
        stages = [k for k in self.stage_groups.get(fid, []) if any(c[0] == k for c in body)] if self.tier.get(fid) == "core" else []
        if not stages:
            return shelf_pack(body, room, GROUP_GAP)
        size = {k: (w, h) for k, w, h in body}
        spots, x, row_h = {}, 0.0, 0.0
        for k in stages:
            spots[k] = (x, 0.0)
            x += size[k][0] + GROUP_GAP
            row_h = max(row_h, size[k][1])
        rest = [c for c in body if c[0] not in spots]
        sub, rw, rh = shelf_pack(rest, max(room, x - GROUP_GAP), GROUP_GAP)
        top = row_h + GROUP_GAP if rest else row_h
        spots.update({k: (sx, top + sy) for k, (sx, sy) in sub.items()})
        return spots, max(x - GROUP_GAP, rw), top + rh if rest else row_h

    def _edge_blocks(self, fid: str, spots: dict, cw: float, ch: float, edge: list[tuple]) -> tuple[dict, float, float]:
        if not edge:
            return spots, cw, ch
        sides: dict[str, list[tuple]] = collections.defaultdict(list)
        for b in edge:
            sides[self.block_side.get(b[0], "t")].append(b)
        cells = [w for k, w, _h in edge if k != IDLE_FOLD] or [float(PERIPH_W)]
        bw = max(cells)
        bh = max(h for _k, _w, h in edge)
        own = {k: w for k, w, _h in edge}
        self.block_w.update(own)
        per_col = max(BLOCKS_PER_LINE, int((ch + GROUP_GAP) // (bh + GROUP_GAP)))
        per_row = max(BLOCKS_PER_LINE, int((cw + GROUP_GAP) // (bw + GROUP_GAP)))
        spare = ORIGIN_SPARE_BLOCKS if fid == self.mcu_feature else 0
        cols = {s: math.ceil((len(sides.get(s, [])) + (spare if sides.get(s) else 0)) / per_col) for s in ("l", "r")}
        rows = {s: math.ceil((len(sides.get(s, [])) + (spare if sides.get(s) else 0)) / per_row) for s in ("t", "b")}
        ordered = {s: sorted(items, key=lambda it: (it[0] == IDLE_FOLD, block_order(self._block_name(it[0]), it[0])))
                   for s, items in sides.items()}
        colw: dict[tuple, float] = {}
        for s in ("l", "r"):
            for n, (k, w, _h) in enumerate(ordered.get(s, [])):
                colw[(s, n // per_col)] = max(colw.get((s, n // per_col), 0.0), w)

        def span(s: str, upto: int) -> float:
            return sum(colw.get((s, j), bw) + GROUP_GAP for j in range(upto))

        dx = span("l", cols["l"])
        dy = rows["t"] * (bh + GROUP_GAP)
        out = {k: (x + dx, y + dy) for k, (x, y) in spots.items()}
        right = dx + cw + (GROUP_GAP if cw else 0.0)
        bottom = dy + ch + (GROUP_GAP if ch else 0.0)
        for side, items in ordered.items():
            run = {}
            for n, (k, w, _h) in enumerate(items):
                if side in ("l", "r"):
                    c, r = divmod(n, per_col)
                    x = span("l", c) if side == "l" else right + span("r", c)
                    out[k] = (x, dy + r * (bh + GROUP_GAP))
                else:
                    r, c = divmod(n, per_row)
                    y = r * (bh + GROUP_GAP) if side == "t" else bottom + r * (bh + GROUP_GAP)
                    out[k] = (dx + run.get(r, 0.0), y)
                    run[r] = run.get(r, 0.0) + w + GROUP_GAP
        w = max([cw + dx] + [out[k][0] + own.get(k, bw) for k in out if k in own] + [x for x, _y in out.values()])
        h = max([ch + dy] + [out[k][1] + bh for k in out if k in own] + [y for _x, y in out.values()])
        return out, w, h

    def affinity(self) -> dict:
        home_top = {g["id"]: self.top_of[g["home"]["feature"]] for g in self.groups if g["home"]}
        aff: dict[tuple, float] = collections.defaultdict(float)
        for nid, n in self.nets.items():
            if n.get("ground"):
                continue
            tops = sorted({home_top[g] for g in n.get("groups", []) if g in home_top})
            weight = RAIL_AFFINITY if n.get("rail") else 1.0
            for a in range(len(tops)):
                for b in range(a + 1, len(tops)):
                    aff[(tops[a], tops[b])] += weight
                    aff[(tops[b], tops[a])] += weight
        return aff

    def bands(self, tops: list[str], area: dict) -> list[list[str]]:
        aff = self.affinity()
        commons = [f for f in tops if self.feature_by.get(f, {"kind": "commons"})["kind"] == "commons"]
        product = [f for f in tops if self.feature_by.get(f, {"kind": "commons"})["kind"] != "commons"]
        rank = {f: k for k, f in enumerate(tops)}

        def pull(f, others):
            return sum(aff.get((f, o), 0.0) for o in others)

        centre_out = sorted(commons, key=lambda f: (-pull(f, tops), rank[f]))
        middle: list[str] = []
        for k, f in enumerate(centre_out):
            if k % 2:
                middle.insert(0, f)
            else:
                middle.append(f)
        slot = {f: k for k, f in enumerate(middle)}

        def bary(f):
            w = [(aff.get((f, c), 0.0), slot[c]) for c in middle]
            total = sum(a for a, _s in w)
            return sum(a * s for a, s in w) / total if total else (len(middle) - 1) / 2

        ordered = sorted(product, key=lambda f: (bary(f), rank[f]))
        if not ordered:
            ordered, middle = middle, []
        out = [[b for b in (ordered, middle) if b]] if ordered else []
        if len(ordered) >= 2:
            top, bottom = self._split(ordered, area)
            out.append([b for b in (top, middle, bottom) if b])
        return out

    @staticmethod
    def _split(ordered: list[str], area: dict) -> tuple[list[str], list[str]]:
        if len(ordered) <= SPLIT_EXHAUSTIVE_UPTO:
            total = sum(area[f] for f in ordered)
            best = None
            for mask in range(1, 2 ** len(ordered) - 1):
                a_top = sum(area[f] for k, f in enumerate(ordered) if mask >> k & 1)
                key = (abs(total - 2 * a_top), mask)
                if best is None or key < best:
                    best = key
            mask = best[1]
            return ([f for k, f in enumerate(ordered) if mask >> k & 1], [f for k, f in enumerate(ordered) if not mask >> k & 1])
        top, bottom = [], []
        a_top = a_bottom = 0.0
        for f in ordered:
            if a_top <= a_bottom:
                top.append(f)
                a_top += area[f]
            else:
                bottom.append(f)
                a_bottom += area[f]
        return top, bottom

    def _try_floor(self, rows: list[list[str]], width: float, area: dict, base: dict) -> tuple:
        sizes, inner, place = dict(base), {}, {}
        least_w = max(self.min_w + 2 * FEATURE_PAD, FEATURE_MIN_SHARE * width)
        for row in rows:
            row_h = sum(area[f] for f in row) / max(width - FEATURE_GAP * (len(row) - 1), 1.0)
            caps = {f: max(least_w, area[f] / row_h) for f in row}
            for f in row:
                self.lay_feature(f, caps[f], sizes, inner)
            tallest = max(sizes[f][1] for f in row)
            for f in row:
                if sizes[f][1] == tallest:
                    continue
                for share in ROW_NARROWING:
                    self.lay_feature(f, max(least_w, caps[f] * share), sizes, inner)
                    if sizes[f][1] <= tallest:
                        break
                else:
                    self.lay_feature(f, caps[f], sizes, inner)
        width = max([sum(sizes[f][0] for f in row) + FEATURE_GAP * (len(row) - 1) for row in rows] + [0.0])
        y = float(FEATURE_GAP)
        for row in rows:
            row_h = max(sizes[f][1] for f in row)
            x = float(FEATURE_GAP)
            for f in row:
                place[f] = (grid(x), y)
                x += sizes[f][0] + FEATURE_GAP
            y += row_h + FEATURE_GAP
        height = y - FEATURE_GAP
        score = width * height * (1 + FLOOR_ASPECT_WEIGHT * abs(math.log((width / height) / FLOOR_ASPECT))) if rows else 0.0
        laid = [k for f in place for k in self._family(f)]
        memo = ({k: self.caps.get(k) for k in laid}, {k: self.heads[k] for k in laid if k in self.heads})
        return score, width, y, place, sizes, inner, memo

    def size_labels(self, kept: dict, sizes: dict) -> None:
        if kept:
            self.head, self.min_w = kept.get("head", FEATURE_HEAD), kept.get("min_w", FEATURE_MIN_W)
            self.upp = kept.get("upp")
            self.west_cap = float(kept.get("west_cap") or 1.0)
            self.heads = {k: float(v) for k, v in (kept.get("heads") or {}).items()}
            self.min_ws = {k: float(v) for k, v in (kept.get("min_ws") or {}).items()}
            return
        ground = sum((w + GROUP_GAP) * (h + GROUP_GAP) for w, h in sizes.values())
        width = math.sqrt(FLOOR_ASPECT * FLOOR_SLACK * ground)
        self.fit_labels(width, width / FLOOR_ASPECT)

    @staticmethod
    def upp_for(w: float, h: float) -> float:
        return max(w / REF_VIEW_W, h / REF_VIEW_H, 1e-6)

    def fit_labels(self, w: float, h: float) -> bool:
        upp = self.upp_for(w, h)
        if self.upp is not None and abs(upp - self.upp) <= UPP_SETTLE * self.upp:
            return False
        self.upp = upp
        self.min_ws, self.heads = {}, {}
        self.head = grid_up(min(FEATURE_HEAD_MAX, max(FEATURE_HEAD, (HEAD_LINE_PX + HEAD_PAD_PX) * upp)))
        self.min_w = grid_up(min(FEATURE_MIN_W_MAX, max(FEATURE_MIN_W, (GENERIC_NAME_CHARS * NAME_CHAR_PX + NAME_PAD_PX) * upp)))
        return True

    def _row_class(self, t: str) -> str:
        if self.origin and t == self.origin["tile"]:
            return "origin"
        from embarch_atlas import hearth as H
        zone = "west-core" if self.zone.get(t) == "origin" else self.zone.get(t, "untiered")
        return H.ROW.get(zone, "untiered")

    def _family(self, t: str) -> list[str]:
        return [t] + list(self.feature_by[t]["children"]) if t in self.feature_by else [t]

    def _hearth_search(self, tops: list[str], group_sizes: dict) -> tuple[dict, dict]:
        cls = {t: self._row_class(t) for t in tops}
        classes = sorted({c for c in cls.values() if c != "origin"})
        shapes: dict[str, list[tuple]] = {}
        for t in tops:
            seen = set()
            for a in (TILE_ASPECTS if cls[t] != "origin" else (FEATURE_ASPECT,)):
                s, i = dict(group_sizes), {}
                if t == "map:origin":
                    self._lay_origin_card(s, i)
                else:
                    self.lay_feature(t, None, s, i, a)
                if s[t] in seen:
                    continue
                seen.add(s[t])
                fam = self._family(t)
                shapes.setdefault(t, []).append((s[t][0], s[t][1], {k: s[k] for k in fam}, {k: i[k] for k in fam if k in i},
                                                 {k: self.caps.get(k) for k in fam}, {k: self.heads.get(k) for k in fam if k in self.heads}))
        options: dict[str, list[dict]] = {}
        for c in classes:
            mine = [t for t in tops if cls[t] == c]
            targets = sorted({sh[1] for t in mine for sh in shapes[t]})
            found: dict[tuple, tuple] = {}
            for tau in targets:
                pick = {}
                for t in mine:
                    fit = [sh for sh in shapes[t] if sh[1] <= tau]
                    pick[t] = min(fit, key=lambda sh: (sh[0], sh[1])) if fit else min(shapes[t], key=lambda sh: (sh[1], sh[0]))
                key = tuple((t, pick[t][0], pick[t][1]) for t in mine)
                found[key] = (sum(pick[t][0] for t in mine), max(pick[t][1] for t in mine), pick)
            front = [v for v in found.values() if not any(o[0] <= v[0] and o[1] <= v[1] and (o[0], o[1]) != (v[0], v[1]) for o in found.values())]
            options[c] = sorted(front, key=lambda v: (v[0], v[1]))
        fixed = {t: shapes[t][0] for t in tops if cls[t] == "origin"}
        caps = WEST_CAPS if len(self._west_rows(tops)) > 1 else WEST_CAPS[:1]
        best = None
        n = 0
        for west_cap in caps:
            for combo in itertools.product(*(options[c] for c in classes)):
                n += 1
                pick = dict(fixed)
                for opt in combo:
                    pick.update(opt[2])
                sizes = dict(group_sizes)
                for t in tops:
                    sizes.update(pick[t][2])
                self._hearth(tops, sizes, keyed=False, west_cap=west_cap)
                home = self.home_rect
                zoom = min(REF_VIEW_W / max(home["w"], 1.0), REF_VIEW_H / max(home["h"], 1.0))
                score = (-round(zoom, 6), round(home["w"] * home["h"]), n)
                if best is None or score < best[0]:
                    best = (score, pick, west_cap)
        pick, self.west_cap = best[1], best[2]
        sizes, inner = dict(group_sizes), {}
        for t in tops:
            _w, _h, s, i, c, h = pick[t]
            sizes.update(s)
            inner.update(i)
            self.caps.update(c)
            self.heads.update(h)
        return sizes, inner

    def _hearth_fresh(self, tops: list[str], group_sizes: dict) -> tuple[dict, dict, dict]:
        sizes, inner, place = dict(group_sizes), {}, {}
        for rnd in range(LABEL_ROUNDS):
            self.caps, self.heads, self.min_ws = {}, {}, {}
            sizes, inner = self._hearth_search(tops, group_sizes)
            place = self._hearth(tops, sizes)
            chosen = (self.upp, self.head, self.min_w, dict(self.heads), dict(self.min_ws), dict(self.caps))
            home = self.home_rect
            if rnd == LABEL_ROUNDS - 1 or not self.fit_labels(home["w"], home["h"]):
                self.upp, self.head, self.min_w, self.heads, self.min_ws, self.caps = chosen
                break
        return sizes, inner, place

    def lay_floor(self) -> None:
        prev = self.inp.get("previous") or {}
        usable = isinstance(prev, dict) and prev.get("engine") == LAYOUT_ENGINE and not self.relayout
        self.engine_was = prev.get("engine") if isinstance(prev, dict) and prev.get("engine") not in (None, LAYOUT_ENGINE) and not self.relayout else None
        self.prev_fp = {f["id"]: f for f in prev.get("footprints", [])} if usable else {}
        self.prev_pos = (prev.get("pos") or {}).get("sch", {}) if usable else {}
        self.prev_ext = (prev.get("ext") or {}) if usable else {}
        self.prev_groups = prev.get("groups", {}) if usable else {}
        self.tombs = dict(prev.get("tombstones") or {}) if usable else {}
        self.prev_caps = dict(prev.get("caps") or {}) if usable else {}
        items = self.groups + self.features
        known = sum(1 for it in items if any(i in self.prev_fp for i in [it["id"]] + it.get("aliases", [])))
        first_cut = bool(self.features) and not any(f.get("kind") == "feature" for f in self.prev_fp.values())
        self.fresh = first_cut or not (usable and items and known >= KEEP_SHARE * len(items))
        if self.fresh:
            self.prev_fp, self.prev_pos, self.prev_groups, self.prev_ext, self.tombs, self.prev_caps = {}, {}, {}, {}, {}, {}
            self.floor_mode = "all"

        sizes: dict[str, tuple] = {}
        inner: dict[str, dict] = {}
        for g in self.groups:
            sizes[g["id"]] = self.lay_group(g)
        self.size_labels(prev if not self.fresh else {}, sizes)
        tops = [f["id"] for f in self.features if not f["parent"]]
        place: dict[str, tuple] = {}

        from embarch_atlas import hearth as H
        prev_order = prev.get("stage_order") or {} if not self.fresh else {}
        self.restage = {f for f, order in (getattr(self, "stage_groups", {}) or {}).items()
                        if f in prev_order and prev_order[f] != order and self.tier.get(f) == "core"}
        if self.origin and self.origin["tile"] == "map:origin":
            tops = tops + ["map:origin"]
        if self.hearth:
            if self.fresh:
                sizes, inner, place = self._hearth_fresh(tops, dict(sizes))
            else:
                for f in tops:
                    if f == "map:origin":
                        self._lay_origin_card(sizes, inner)
                    else:
                        self.lay_feature(f, None, sizes, inner)
                place = self._hearth(tops, sizes)
            self._moved_tiles(prev, tops)
        elif self.fresh:
            group_sizes = dict(sizes)
            feats = [f for f in tops if f != "map:origin"]
            for last in (False, True):
                sizes, inner, place = dict(group_sizes), {}, {}
                for f in feats:
                    self.lay_feature(f, None, sizes, inner)
                area = {f: sizes[f][0] * sizes[f][1] for f in feats}
                total = sum(area.values())
                target = math.sqrt(FLOOR_ASPECT * total * FLOOR_SLACK) if total else 0.0
                tries = [self._try_floor(rows, target * k, area, sizes) for rows in self.bands(feats, area) for k in FLOOR_WIDTHS]
                width, height = 0.0, 0.0
                if tries:
                    _score, width, height, place, sizes, inner, memo = min(tries, key=lambda t: t[0])
                    self.caps.update(memo[0])
                    self.heads.update(memo[1])
                if last or not self.fit_labels(width + 2 * FEATURE_GAP, height + FEATURE_GAP):
                    break
            if "map:origin" in tops:
                self._lay_origin_card(sizes, inner)
                right = max((place[k][0] + sizes[k][0] for k in feats), default=0.0)
                place["map:origin"] = (grid(right + FEATURE_GAP), float(FEATURE_GAP))
        else:
            for f in tops:
                if f == "map:origin":
                    self._lay_origin_card(sizes, inner)
                else:
                    self.lay_feature(f, None, sizes, inner)
            kept = {}
            for k in tops:
                old = self._previous_id(self.feature_by[k]) if k in self.feature_by else (k if k in self.prev_fp else None)
                if old and self.prev_fp[old].get("parent") is None:
                    kept[k] = (self.prev_fp[old]["x"], self.prev_fp[old]["y"])
            if any(k in self.snapped for k in tops) or prev.get("key") not in (None, "packed"):
                place = self._arrange(tops, sizes)
                self.floor_mode = "refloor" if prev.get("key") not in (None, "packed") else "floor"
            else:
                room = (prev.get("w", 0.0) - 2 * FEATURE_GAP, prev.get("h", 0.0) - 2 * FEATURE_GAP)
                place = keep_and_place([(k, *sizes[k]) for k in tops], kept, (float(FEATURE_GAP), float(FEATURE_GAP)),
                                       room, FEATURE_GAP)
                if self.moved_ids:
                    self.floor_mode = "inside"
        self._lay_strips(tops, sizes, inner, place)
        self._emit(tops, sizes, inner, place)
        self._bury()

    def _lay_origin_card(self, sizes: dict, inner: dict) -> None:
        mine = [(b, *self._block_size(b)) for b in sorted(self.blocks) if self.block_parent[b] == "map:origin"]
        spots, cw, ch = self._edge_blocks("map:origin", {}, 0.0, 0.0, mine)
        least = (FEATURE_PAD, FEATURE_PAD + self.head)
        inner["map:origin"] = {k: (least[0] + x, least[1] + y) for k, (x, y) in spots.items()}
        sizes["map:origin"] = (grid_up(max(cw, self.min_w) + 2 * FEATURE_PAD),
                               grid_up(max(ch + self.head + 2 * FEATURE_PAD, self.head + 2 * FEATURE_PAD + CARD_BODY)))

    def _hearth(self, tops: list[str], sizes: dict, keyed: bool = True, west_cap: float | None = None) -> dict[str, tuple]:
        from embarch_atlas import hearth as H
        origin = self.origin["tile"]
        tiles = {t: sizes[t] for t in tops if t != origin}
        zone = {t: ("west-core" if self.zone.get(t) == "origin" else self.zone.get(t, "untiered")) for t in tiles}
        order = {t: self.stage_rank.get(t, (1 << 20) + k) for k, t in enumerate(tops)}
        rows = self._west_rows(tops)
        if west_cap is not None:
            self.west_cap = west_cap
        rel, zones = H.arrange(origin, sizes[origin], tiles, zone, rows, order, self.west_cap)
        core_ids = [t for t in rel if t == origin or zone.get(t) in ("west-core", "east-core")]
        bx0 = min(rel[t][0] for t in rel)
        by0 = min(rel[t][1] for t in rel)
        bx1 = max(rel[t][0] + sizes[t][0] for t in rel)
        by1 = max(rel[t][1] + sizes[t][1] for t in rel)
        axis_h = max(z["h"] for k, z in zones.items() if H.ROW[k] == "axis")
        outside = self._outside_rel(rel, sizes, (bx0, bx1), axis_h)
        for box in outside.values():
            bx0, bx1 = min(bx0, box["x"]), max(bx1, box["x"] + box["w"])
            by0, by1 = min(by0, box["y"]), max(by1, box["y"] + box["h"])
        cx0 = min(rel[t][0] for t in core_ids)
        cy0 = min(rel[t][1] for t in core_ids)
        cx1 = max(rel[t][0] + sizes[t][0] for t in core_ids)
        cy1 = max(rel[t][1] + sizes[t][1] for t in core_ids)
        hx0, hy0, hx1, hy1 = bx0 - FEATURE_GAP, by0 - FEATURE_GAP, bx1 + FEATURE_GAP, by1 + FEATURE_GAP
        if (hx0 + hx1) / 2 > cx1 - PITCH_SLACK:
            hx0 = 2 * (cx1 - PITCH_SLACK) - hx1
        if (hx0 + hx1) / 2 < cx0 + PITCH_SLACK:
            hx1 = 2 * (cx0 + PITCH_SLACK) - hx0
        if (hy0 + hy1) / 2 > cy1 - PITCH_SLACK:
            hy0 = 2 * (cy1 - PITCH_SLACK) - hy1
        if (hy0 + hy1) / 2 < cy0 + PITCH_SLACK:
            hy1 = 2 * (cy0 + PITCH_SLACK) - hy0
        home = (hx0, hy0, hx1 - hx0, hy1 - hy0)
        sx = float(FEATURE_GAP) - min(bx0 - H.MARGIN, home[0])
        sy = float(FEATURE_GAP) - min(by0 - H.CHIP_H - FEATURE_GAP, home[1])
        sx, sy = grid(sx), grid(sy)
        self.rel = {t: (grid(x), grid(y)) for t, (x, y) in rel.items()}
        self.outside_at = {k: {**b, "x": grid(b["x"] + sx), "y": grid(b["y"] + sy)} for k, b in outside.items()}
        self.zone_rects = {z: {**r, "x": r["x"] + sx, "y": r["y"] + sy} for z, r in zones.items()}
        self.home_rect = {"x": home[0] + sx, "y": home[1] + sy, "w": home[2], "h": home[3]}
        self.core_rect = {"x": cx0 + sx, "y": cy0 + sy, "w": cx1 - cx0, "h": cy1 - cy0}
        def canon(i: str) -> str:
            item = self.feature_by.get(i) or self.group_by.get(i)
            return (item["aliases"] or [i])[0] if item else i
        if keyed:
            tiers = {canon(t): self.tier.get(t) for t in sorted(tiles)}
            orders = [[canon(s.get("resolved") or s["at"]) for s in c["stages"]] for c in self.chain_views]
            self.key = H.layout_key(tiers, orders)
        return {t: (grid(x + sx), grid(y + sy)) for t, (x, y) in rel.items()}

    def _west_rows(self, tops: list[str]) -> list[list[str]]:
        origin = self.origin["tile"]
        order = {t: self.stage_rank.get(t, (1 << 20) + k) for k, t in enumerate(tops)}
        west = [t for t in tops if t != origin and (self.zone.get(t) in ("origin", "west-core"))]
        rows, seen = [], set()
        for row in self.chain_rows:
            mine = [t for t in row if t in west and t not in seen]
            if mine:
                rows.append(mine)
                seen.update(mine)
        rest = sorted((t for t in west if t not in seen), key=lambda t: order[t])
        if rest:
            rows.append(rest)
        return rows

    def _outside_specs(self) -> list[dict]:
        from embarch_atlas.story import fanins, sinks, sources
        doc = self.inp.get("story") or {}
        upp = self.upp or 1.0
        views = {c["id"]: c for c in self.chain_views}
        out, seen = [], set()
        for fan in fanins(doc):
            chains = [views[c] for c in fan["chains"] if c in views]
            if not chains:
                continue
            for role, eid, stage, said in (("source", fan["source"], chains[0]["stages"][0], sources(doc)),
                                           ("sink", fan["sink"], chains[0]["stages"][-1], sinks(doc))):
                if not eid or eid in seen:
                    continue
                seen.add(eid)
                what = (said.get(eid) or {}).get("what")
                name = what if what and len(what) <= OUTSIDE_NAME_MAX else short_label(stage["label"])
                one, two = name_chars(name)
                w = grid_up(max(OUTSIDE_W, (two * NAME_CHAR_PX + NAME_PAD_PX) * upp))
                h = grid_up(max(OUTSIDE_H, w * OUTSIDE_ASPECT, OUTSIDE_LINES * HEAD_LINE_PX * upp))
                out.append({"id": eid, "role": role, "name": name, "what": what, "w": w, "h": h, "fan": fan, "chains": chains})
        named = {e["id"]: e.get("what") for e in (doc.get("inputs") or []) + (doc.get("outputs") or [])}
        for f in self.features:
            top = self.top_of.get(f["id"], f["id"])
            for link in f.get("externals") or []:
                eid = link["id"]
                if eid in seen or eid in named or top not in self.feature_by:
                    continue
                seen.add(eid)
                what = named.get(eid)
                name = what if what and len(what) <= OUTSIDE_NAME_MAX else eid[4:].replace("-", " ")
                one, two = name_chars(name)
                w = grid_up(max(OUTSIDE_W, (two * NAME_CHAR_PX + NAME_PAD_PX) * upp))
                h = grid_up(max(OUTSIDE_H, w * OUTSIDE_ASPECT, OUTSIDE_LINES * HEAD_LINE_PX * upp))
                out.append({"id": eid, "role": "external", "name": name, "what": what, "w": w, "h": h, "feature": top,
                            "face": ZONE_FACE.get(self.zone.get(top, ""), "s")})
        return out

    def _top_box(self, at: str | None, rel: dict, sizes: dict) -> tuple | None:
        home = None
        if at in self.feature_by:
            home = at
        elif at in self.group_by and self.group_by[at]["home"]:
            home = self.group_by[at]["home"]["feature"]
        elif at in self.block_parent:
            home = self.block_parent[at]
        top = self.top_of.get(home, home) if home else None
        if top not in rel:
            return None
        return rel[top][0], rel[top][1], sizes[top][0], sizes[top][1]

    def _outside_rel(self, rel: dict, sizes: dict, xs: tuple, axis_h: float) -> dict[str, dict]:
        out = {}
        specs = self._outside_specs()
        for spec in specs:
            if spec["role"] == "external":
                continue
            fan, chains = spec["fan"], spec["chains"]
            if spec["role"] == "source":
                boxes = [self._top_box(c["stages"][1].get("home") or c["stages"][1]["at"], rel, sizes) for c in chains if len(c["stages"]) > 2]
            else:
                st = next((s for s in chains[0]["stages"] if s["at"] == fan["merge"]), None) if fan["merge"] else None
                boxes = [self._top_box((st.get("home") or st["at"]) if st else None, rel, sizes)]
            boxes = [b for b in boxes if b]
            cy = sum(b[1] + b[3] / 2 for b in boxes) / len(boxes) if boxes else axis_h / 2
            y = min(max(cy - spec["h"] / 2, 0.0), max(axis_h - spec["h"], 0.0))
            x = xs[0] - 2 * FEATURE_GAP - spec["w"] if spec["role"] == "source" else xs[1] + 2 * FEATURE_GAP
            out[spec["id"]] = {"x": x, "y": y, "w": spec["w"], "h": spec["h"], "role": spec["role"], "name": spec["name"],
                               "what": spec["what"]}
        bx0, bx1 = xs
        by0 = min(r[1] for r in rel.values())
        by1 = max(r[1] + sizes[t][1] for t, r in rel.items())
        for spec in (s for s in specs if s["role"] == "external"):
            box = self._top_box(spec["feature"], rel, sizes)
            if box is None:
                continue
            fx, fy, fw, fh = box
            face, w, h = spec["face"], spec["w"], spec["h"]
            if face in ("w", "e"):
                x, y, step = (bx0 - 2 * FEATURE_GAP - w if face == "w" else bx1 + 2 * FEATURE_GAP), fy + fh / 2 - h / 2, (0.0, h + FEATURE_GAP)
            else:
                x, y, step = fx + fw / 2 - w / 2, (by0 - 2 * FEATURE_GAP - h if face == "n" else by1 + 2 * FEATURE_GAP), (w + FEATURE_GAP, 0.0)
            while any(hit((x, y, x + w, y + h), (o["x"], o["y"], o["x"] + o["w"], o["y"] + o["h"])) for o in out.values()):
                x, y = x + step[0], y + step[1]
            out[spec["id"]] = {"x": x, "y": y, "w": w, "h": h, "role": "external", "name": spec["name"], "what": spec["what"],
                               "feature": spec["feature"], "face": face}
        return out

    def _moved_tiles(self, prev: dict, tops: list[str]) -> None:
        if self.fresh:
            self.floor_mode = "all"
            return
        before = prev.get("rel") or {}
        moved = []
        for t in tops:
            item = self.feature_by.get(t) or {"id": t, "aliases": []}
            old = next((i for i in [t] + item.get("aliases", []) if i in before), None)
            if old is not None and tuple(before[old]) != tuple(self.rel.get(t, before[old])):
                moved.append(t)
        for t in moved:
            if t not in self.moved_ids:
                self.moved_ids.append(t)
        if prev.get("key") != self.key:
            self.floor_mode = "refloor"
        elif moved:
            self.floor_mode = "floor"
        elif self.moved_ids:
            self.floor_mode = "inside"

    def _arrange(self, tops: list[str], sizes: dict) -> dict[str, tuple]:
        area = {f: sizes[f][0] * sizes[f][1] for f in tops}
        best = None
        for rows in self.bands(tops, area) or [[tops]]:
            y = float(FEATURE_GAP)
            spots, width = {}, 0.0
            for row in rows:
                x = float(FEATURE_GAP)
                for f in row:
                    spots[f] = (grid(x), y)
                    x += sizes[f][0] + FEATURE_GAP
                width = max(width, x)
                y += max(sizes[f][1] for f in row) + FEATURE_GAP
            score = width * y * (1 + FLOOR_ASPECT_WEIGHT * abs(math.log(max(width, 1.0) / max(y, 1.0) / FLOOR_ASPECT)))
            if best is None or score < best[0]:
                best = (score, spots)
        return best[1] if best else {}

    def _portal_ids(self) -> list[str]:
        order = {b: k for k, b in enumerate(self.boards)}
        return [p["id"] for p in sorted(self.portals, key=lambda p: (order.get(p["board"], 99), p["kind"] != "board", p["id"]))]

    def _strip_ids(self) -> list[str]:
        return list(STRIPS) + [f"map:not-grouped:{b}" for b in self.boards] + self._portal_ids()

    def _strip_groups(self, sizes: dict) -> dict[str, list[tuple]]:
        out: dict[str, list[tuple]] = {k: [] for k in list(STRIPS) + self._portal_ids()}
        for g in self.groups:
            if g["id"] in self.portal_claim:
                out[self.portal_claim[g["id"]]].append((g["id"], *sizes[g["id"]]))
            elif not g["home"]:
                out["map:no-home" if g["serves"] else "map:unassigned"].append((g["id"], *sizes[g["id"]]))
        return out

    def _lay_strips(self, tops: list[str], sizes: dict, inner: dict, place: dict) -> None:
        strips = self._strip_ids()
        held = self._strip_groups(sizes)
        orphans = [x for k in list(STRIPS) + self._portal_ids() for x in held[k]]
        feats = [k for k in tops if k in self.feature_by]
        left = min((place[k][0] for k in feats), default=float(FEATURE_GAP))
        right = max((place[k][0] + sizes[k][0] for k in feats), default=0.0)
        bottom = max((place[k][1] + sizes[k][1] for k in tops), default=0.0)
        width = right - left if feats else 0.0
        if not width:
            width = self._free_strip_width(orphans)
        self.chips: set[str] = set()
        for sid in list(STRIPS) + self._portal_ids():
            items = held[sid]
            if not items and sid in self.portal_by:
                sizes[sid] = (float(PORTAL_W), float(PORTAL_H))
                inner[sid] = {}
                continue
            if not items:
                sizes[sid] = (float(CHIP_W), float(CHIP_H))
                inner[sid] = {}
                self.chips.add(sid)
                continue
            spots, ow, oh = shelf_pack(items, max(width - 2 * FEATURE_PAD, max(w for _k, w, _h in items)), GROUP_GAP)
            inner[sid] = {k: (FEATURE_PAD + x, FEATURE_PAD + self.head + yy) for k, (x, yy) in spots.items()}
            floor_w = PORTAL_W if sid in self.portal_by else max(STRIP_MIN_W, self.min_w)
            sizes[sid] = (grid_up(max(ow, floor_w - 2 * FEATURE_PAD) + 2 * FEATURE_PAD),
                          grid_up(oh + self.head + 2 * FEATURE_PAD))
        for b in self.boards:
            sid = f"map:not-grouped:{b}"
            if any(n["board"] == b and i not in self.group_of for i, n in self.parts.items()):
                sizes[sid] = self.lay_strip(b, width - 2 * GROUP_PAD)
            else:
                sizes[sid] = (float(CHIP_W), float(CHIP_H))
                self.chips.add(sid)
        spots, _sw, _sh = shelf_pack([(k, *sizes[k]) for k in strips], max(width, max(sizes[k][0] for k in strips)),
                                     FEATURE_GAP, by_height=False)
        top = bottom + FEATURE_GAP if tops else float(FEATURE_GAP)
        for k in strips:
            place[k] = (left + spots[k][0], top + spots[k][1])

    def _free_strip_width(self, orphans: list[tuple]) -> float:
        content = sum((w + GROUP_GAP) * (h + GROUP_GAP) for _k, w, h in orphans) + sum(self._strip_area(b) for b in self.boards)
        base = math.sqrt(STRIP_ASPECT_FREE * max(content, 1.0))
        best = None
        for k in STRIP_WIDTH_TRIES:
            width = max(STRIP_MIN_W, base * k)
            if orphans:
                _spots, w, h = shelf_pack(orphans, max(width - 2 * FEATURE_PAD, max(w for _k, w, _h in orphans)), GROUP_GAP)
                h += self.head
            else:
                saved = dict(self.pos)
                w, h = self.lay_strip(self.boards[0], width - 2 * GROUP_PAD) if self.boards else (width, width)
                self.pos = saved
            off = abs(math.log(max(w, 1.0) / max(h, 1.0) / STRIP_ASPECT_FREE))
            if best is None or off < best[0]:
                best = (off, width)
        return best[1]

    def _emit(self, tops: list[str], sizes: dict, inner: dict, place: dict) -> None:
        strips = self._strip_ids()

        def emit(fid: str, x: float, y: float, parent: str | None) -> None:
            kind = "feature" if fid in self.feature_by else ("origin-card" if fid == "map:origin" else (
                "portal" if fid in self.portal_by else STRIP_KIND.get(fid, "not-grouped")))
            board = fid.rsplit(":", 1)[1] if kind == "not-grouped" else (self.portal_by[fid]["board"] if kind == "portal" else None)
            fp = {"id": fid, "kind": kind, "parent": parent, "board": board, "x": grid(x), "y": grid(y),
                  "w": sizes[fid][0], "h": sizes[fid][1]}
            if kind == "feature":
                fp["card"] = bool(self.feature_by[fid].get("_card"))
                if parent is None:
                    fp["tier"] = self.tier.get(fid)
            elif fid in getattr(self, "chips", ()):
                fp["chip"] = True
            self.footprints[fid] = fp
            if kind == "feature":
                head = self.heads.get(fid, self.head)
                sid = "strip:" + fid[5:]
                self.footprints[sid] = {"id": sid, "kind": "strip", "parent": fid, "board": None, "x": grid(x + FEATURE_PAD),
                                        "y": grid(y + FEATURE_PAD + head), "w": sizes[fid][0] - 2 * FEATURE_PAD, "h": strip_h(head)}
            for k, (dx, dy) in sorted(inner.get(fid, {}).items()):
                if k in self.group_by:
                    self.footprints[k] = {"id": k, "kind": "group", "parent": fid, "board": self.group_by[k]["board"],
                                          "x": grid(x + dx), "y": grid(y + dy), "w": sizes[k][0], "h": sizes[k][1]}
                elif k in self.blocks:
                    b = self.blocks[k]
                    self.footprints[k] = {"id": k, "kind": b["kind"], "parent": fid, "board": None, "x": grid(x + dx),
                                          "y": grid(y + dy), "w": self.block_w.get(k, self._block_size(k)[0]), "h": float(PERIPH_H)}
                    if b["of"]:
                        name, vendor = self._block_names(b["of"] if b["kind"] == "periph-ref" else k)
                        full = self._block_full(b["of"])
                        self.footprints[k].update({"of": b["of"], "name": name, **({"full": full} if full != name else {}),
                                                   **({"vendor": vendor} if vendor != name else {})})
                    else:
                        self.footprints[k].update({"members": b["members"], "name": self._block_name(k)})
                else:
                    emit(k, x + dx, y + dy, fid)

        for k in tops + strips:
            emit(k, place[k][0], place[k][1], None)
        self.w = grid_up(max(f["x"] + f["w"] for f in self.footprints.values() if f["parent"] is None) + FEATURE_GAP)
        self.h = grid_up(max(f["y"] + f["h"] for f in self.footprints.values() if f["parent"] is None) + FEATURE_GAP)
        for i, at in self.pos.items():
            box = self.footprints[at["in"]]
            n = self.parts[i]
            n["x"], n["y"] = round(box["x"] + at["x"], 1), round(box["y"] + at["y"], 1)

    def _bury(self) -> None:
        tombs = {}
        for i, t in self.tombs.items():
            if i not in self.pos and i not in self.footprints and t.get("age", 0) + 1 < TOMBSTONE_BUILDS:
                tombs[i] = {**t, "age": t.get("age", 0) + 1}
        for i, at in self.prev_pos.items():
            if i not in self.pos:
                tombs[i] = {"in": at["in"], "x": at["x"], "y": at["y"], "age": 0}
        for i, f in self.prev_fp.items():
            if f.get("kind") == "group" and i not in self.footprints and not any(i in g["aliases"] for g in self.groups):
                tombs[i] = {"in": f.get("parent"), "x": f["x"], "y": f["y"], "w": f["w"], "h": f["h"], "age": 0}
        self.tombs = dict(sorted(tombs.items()))

    def _strip_area(self, board: str) -> float:
        ids = [i for i, n in self.parts.items() if n["board"] == board and i not in self.group_of]
        return sum((self.ext[i][2] - self.ext[i][0] + GROUP_GAP) * (self.ext[i][3] - self.ext[i][1] + GROUP_GAP) for i in ids)

    def lay_ports(self) -> None:
        for g in self.groups:
            box = self.footprints[g["id"]]
            pin_at: dict[str, tuple] = {}
            for i in self.present[g["id"]]:
                at = self.pos[i]
                for p in self.parts[i]["sym"]["pins"]:
                    if p.get("net"):
                        pin_at.setdefault(f"net:{p['net']}", (at["x"] + p["x"], at["y"] + p["y"]))
            sides: dict[str, list[dict]] = {"l": [], "r": [], "b": []}
            for p in g["ports"]:
                sides[p["side"]].append(p)
            for side, ports in sides.items():
                axis = 0 if side == "b" else 1
                ports.sort(key=lambda p: (pin_at.get(p["net"], (0.0, 0.0))[axis], p["net"]))
                for k, p in enumerate(ports):
                    t = (k + 1) / (len(ports) + 1)
                    if side == "b":
                        p["x"], p["y"] = grid(box["w"] * t), box["h"]
                    else:
                        p["x"], p["y"] = (0.0 if side == "l" else box["w"]), grid(GROUP_HEAD + (box["h"] - GROUP_HEAD) * t)

    def links(self) -> list[dict]:
        home_top = {g["id"]: self.top_of[g["home"]["feature"]] for g in self.groups if g["home"]}
        mcu_top = home_top.get(self.group_of.get(self.mcu)) if self.mcu else None
        sources: dict[str, set[str]] = collections.defaultdict(set)
        for g in self.groups:
            for p in g["ports"]:
                if p["dir"] == "out" and g["id"] in home_top:
                    sources[p["net"][4:]].add(home_top[g["id"]])
        seen: set[str] = set()
        tiles = [f for f in self.footprints.values() if f["parent"] is None]
        bundles: dict[tuple, list[str]] = collections.defaultdict(list)
        for nid in sorted(self.nets):
            n = self.nets[nid]
            if nid in seen or n.get("ground"):
                continue
            wire = [nid] + [m for m in n.get("mates", []) if m in self.nets]
            seen.update(wire)
            feats = sorted({home_top[g] for w in wire for g in self.nets[w].get("groups", []) if g in home_top})
            if len(feats) < 2:
                continue
            fw = any(self.nets[w].get("fw") for w in wire)
            if n.get("rail"):
                kind = "rail"
                src = sorted({s for w in wire for s in sources.get(w, ())})
                pairs = [(s, f) for s in src for f in feats if f != s]
            else:
                uses = " ".join(u for w in wire for u in (self.nets[w].get("fw") or {}).get("uses", []))
                kind = "bus" if len(feats) >= BUS_FEATURES or BUS_USE.search(uses) else "signal"
                if fw and mcu_top in feats:
                    pairs = [(mcu_top, f) for f in feats if f != mcu_top]
                else:
                    pairs = [(feats[a], feats[b]) for a in range(len(feats)) for b in range(a + 1, len(feats))]
            for a, b in pairs:
                key = (a, b, kind) if kind == "rail" else (*sorted((a, b)), kind)
                bundles[key] += [f"net:{w}" for w in wire]
        out = []
        for (a, b, kind), nets in sorted(bundles.items()):
            nets = sorted(set(nets))
            out.append({"id": f"link:{a[5:]}:{b[5:]}:{kind}", "a": a, "b": b, "kind": kind, "nets": nets, "n": len(nets),
                        "prov": weakest(self.feature_by[a]["prov"], self.feature_by[b]["prov"]),
                        "pts": self._route(self.footprints[a], self.footprints[b], LINK_OFFSET[kind], tiles)})
        self.link_list = out
        return out

    @staticmethod
    def _route(a: dict, b: dict, offset: float, tiles: list[dict]) -> list[list[float]]:
        def clear(pts):
            (px, py), (qx, qy) = pts
            for t in tiles:
                if t["id"] in (a["id"], b["id"]):
                    continue
                if px == qx and t["x"] < px < t["x"] + t["w"] and min(py, qy) < t["y"] + t["h"] and t["y"] < max(py, qy):
                    return False
                if py == qy and t["y"] < py < t["y"] + t["h"] and min(px, qx) < t["x"] + t["w"] and t["x"] < max(px, qx):
                    return False
            return True

        x0, x1 = max(a["x"], b["x"]), min(a["x"] + a["w"], b["x"] + b["w"])
        y0, y1 = max(a["y"], b["y"]), min(a["y"] + a["h"], b["y"] + b["h"])
        if x1 - x0 > 2 * abs(offset) + 2:
            x = grid((x0 + x1) / 2 + offset)
            ya, yb = (a["y"] + a["h"], b["y"]) if a["y"] < b["y"] else (a["y"], b["y"] + b["h"])
            if clear([(x, ya), (x, yb)]):
                return [[x, ya], [x, yb]]
        if y1 - y0 > 2 * abs(offset) + 2:
            y = grid((y0 + y1) / 2 + offset)
            xa, xb = (a["x"] + a["w"], b["x"]) if a["x"] < b["x"] else (a["x"], b["x"] + b["w"])
            if clear([(xa, y), (xb, y)]):
                return [[xa, y], [xb, y]]
        around = orthogonal_route(a, b, tiles)
        if around:
            return [[x + offset, y + offset] for x, y in around]
        ca = (a["x"] + a["w"] / 2, a["y"] + a["h"] / 2)
        cb = (b["x"] + b["w"] / 2, b["y"] + b["h"] / 2)

        def edge(box, c, toward):
            dx, dy = toward[0] - c[0], toward[1] - c[1]
            tx = (box["w"] / 2) / abs(dx) if dx else math.inf
            ty = (box["h"] / 2) / abs(dy) if dy else math.inf
            t = min(tx, ty, 1.0)
            return [grid(c[0] + dx * t), grid(c[1] + dy * t)]

        pa, pb = edge(a, ca, cb), edge(b, cb, ca)
        if pa == pb:
            return [[grid(ca[0]), grid(ca[1])], [grid(cb[0]), grid(cb[1])]]
        return [pa, pb]

    def budget_warnings(self) -> None:
        tops = [f for f in self.features if not f["parent"]]
        if len(tops) not in TOP_FEATURES:
            self.warnings.append({"code": "feature-count", "entity": None,
                                  "text": f"{len(tops)} top-level features; the map reads best with {TOP_FEATURES.start} to {TOP_FEATURES.stop - 1}"})
        for f in self.features:
            blocks = len(f["groups"]) + len(f["children"])
            if blocks > BUDGET_BLOCKS:
                self.warnings.append({"code": "level-budget", "entity": f["id"],
                                      "text": f"{f['name']} holds {blocks} blocks; the feature level shows {BUDGET_BLOCKS}: split it into sub-features"})
        for g in self.groups:
            n = len(self.present[g["id"]])
            if n > BUDGET_PARTS:
                self.warnings.append({"code": "level-budget", "entity": g["id"],
                                      "text": f"{g['name']} holds {n} parts; the group level shows {BUDGET_PARTS}: split it"})

    def lenses(self) -> list[dict]:
        proposed = sorted([g["id"] for g in self.groups if g["status"] == "proposed"]
                          + [f["id"] for f in self.features if f["status"] == "proposed"]
                          + [m["id"] for g in self.groups if g["status"] != "proposed" for m in g["members"]
                             if m["prov"] in PROPOSED and not m["missing"]])
        proposed += [g["id"] for g in self.groups if g["status"] != "proposed" and (
            (g["home"] and g["home"]["prov"] in PROPOSED) or any(x["prov"] in PROPOSED for x in g["serves"])
            or any(p["prov"] in PROPOSED for p in g["ports"]))]
        proposed += [f["id"] for f in self.features if f["status"] != "proposed" and any(
            l["prov"] in PROPOSED and not l["missing"] for k in ("modules", "dt", "requirements", "externals") for l in f[k])]
        proposed += [l["id"] for l in getattr(self, "link_list", []) if l.get("prov") in PROPOSED]
        proposed = sorted(set(proposed))
        loose = sorted(i for i in self.parts if i not in self.group_of) + [g["id"] for g in self.groups if not g["home"]]
        dots = sorted(i for i, n in self.parts.items() if n["sym_kind"] == "testpoint")
        return [{"id": "proposed", "name": "Proposed", "on": True, "marks": proposed, "count": len(proposed),
                 "note": "drafts no engineer has confirmed"},
                {"id": "not-grouped", "name": "Not grouped", "on": False, "marks": loose, "count": len(loose),
                 "note": "parts in no group, and groups no feature has taken"},
                {"id": "test-points", "name": "Test points", "on": False, "marks": dots, "count": len(dots), "note": "hidden by default; turn the lens on to draw each as a labelled dot in its net's group"}]

    def why(self) -> dict:
        def rung(kind, text, detail=None, prov=None, basis=None, cite=None, target=None, empty=False):
            return {"rung": kind, "text": text, "detail": detail, "prov": prov, "basis": basis, "cite": cite,
                    "target": target, "empty": empty}

        reader: dict[str, str] = {}
        periph_driver = {e["b"]: e["a"] for e in self.g["edges"] if e["kind"] == "periph"}
        for e in self.g["edges"]:
            if e["kind"] == "gpio":
                reader.setdefault(e["b"], e["a"])
        for e in self.g["edges"]:
            if e["kind"] == "pinctrl" and e["a"] in periph_driver:
                reader.setdefault(e["b"], periph_driver[e["a"]])

        def feature_rungs(fid, out, home=None):
            f = self.feature_by[fid]
            if home:
                out.append(rung("feature", f["name"], f["purpose"], weakest(home["prov"], f["prov"]),
                                home.get("basis") or f"its home is {f['name']} ({home['prov']})", (f["cites"] or [None])[0], fid))
            else:
                out.append(rung("feature", f["name"], f["purpose"], f["prov"], "; ".join(f["basis"]) or None,
                                (f["cites"] or [None])[0], fid))
            reqs = [l for l in f["requirements"] if not l["missing"]]
            for l in reqs:
                e = self.entity_by[l["id"]]
                out.append(rung("needed-by", f"{e['rid']} \"{e['text']}\"", None, l["prov"], l["basis"], e["cite"], e["id"]))
            if not reqs:
                out.append(rung("needed-by", "no requirement is linked to this feature", empty=True))
            top = self.top_of.get(fid, fid)
            tier = self.tier.get(top)
            if tier:
                out.append(rung("tier", f"{tier}: {self.feature_by[top]['name']}", None, self.tier_prov.get(top, "deterministic"),
                                "the product story", None, top))
            else:
                out.append(rung("tier", "no tier yet: the product story does not say what this feature is to the product", empty=True))
            purpose = (self.inp.get("story") or {}).get("purpose")
            if purpose:
                out.append(rung("product", purpose["text"], None, purpose["prov"], "the product story",
                                _plain_cite((purpose.get("cites") or [None])[0]), None))
            else:
                out.append(rung("product", "no purpose yet: `embarch-atlas story ask`", empty=True))

        def group_rungs(gid, out):
            g = self.group_by[gid]
            out.append(rung("group", g["name"], g["purpose"], g["prov"], "; ".join(g["basis"]) or None,
                            (g["cites"] or [None])[0], gid))
            for e in g.get("enables") or []:
                to = self.feature_by.get(e["to"] or "")
                text = f"enables {to['name']}, and among grouped parts only it ({e['net'][4:]})" if e["scope"] == "dedicated" and to \
                    else f"supplies {e['net'][4:]}, {e['scope']}"
                out.append(rung("enables", text, None, e["prov"], e["basis"], None, e["to"] or e["net"]))
            if g["home"]:
                feature_rungs(g["home"]["feature"], out, g["home"])
            elif g.get("_lost_home"):
                out.append(rung("feature", f"its home {g['_lost_home']['feature']} is not in features.json", empty=True))
            elif g["serves"]:
                out.append(rung("feature", f"no home: it serves {len(g['serves'])} features, below", empty=True))
            else:
                out.append(rung("feature", "unassigned: no feature has taken this group", empty=True))
            for s in g["serves"]:
                out.append(rung("serves", self.feature_by[s["feature"]]["name"], s.get("basis"), s["prov"], None, None, s["feature"]))
            read = 0
            if self.mcu not in self.present[gid]:
                for p in g["ports"]:
                    for t in p["to"]:
                        if not t.startswith("pin:") or read >= READ_BY_RUNGS:
                            continue
                        fw = self.nets[p["net"][4:]].get("fw") or next(
                            (self.nets[m]["fw"] for m in self.nets[p["net"][4:]].get("mates", []) if self.nets.get(m, {}).get("fw")), {})
                        who = reader.get(t)
                        label = next((f"dt:{d}" for d in fw.get("dt", []) if f"dt:{d}" in self.entity_by), None)
                        target = who or label or t
                        name = self.nodes[who]["label"] if who else (label or t)
                        use = ", ".join(fw.get("uses", [])) or "used"
                        out.append(rung("read-by", f"{name} → {use} ({t[4:]}) → {self.nets[p['net'][4:]]['name']}", None,
                                        "deterministic", "ELF, devicetree, netlist" if who else "devicetree, netlist", None, target))
                        read += 1
            shown = {r["target"] for r in out if r["rung"] == "read-by"}
            chains = self.inp.get("chains") or {}
            for l in next((chains[i] for i in [gid] + g["aliases"] if i in chains), []):
                if l["kind"] not in CHAIN_READERS or l["to"] in shown or read >= READ_BY_RUNGS:
                    continue
                shown.add(l["to"])
                n = self.nodes.get(l["to"])
                source = l["from"].split(":", 1)[1] if l["from"].startswith("dt:") else l["from"]
                out.append(rung("read-by", f"{n['label'] if n else l['to'].split(':', 2)[-1]} ({CHAIN_READERS[l['kind']]} {source})",
                                None, "deterministic", l["basis"], None,
                                l["to"] if n else (l["from"] if l["from"] in self.entity_by else None)))
                read += 1
            if not read:
                out.append(rung("read-by", "no firmware use reaches this group", empty=True))

        problems: dict[str, list[dict]] = collections.defaultdict(list)
        for p in self.g["problems"]:
            for i in p.get("nodes", []):
                problems[i].append(p)
        out = {}
        for i in sorted(self.parts):
            n = self.parts[i]
            rungs = []
            if n["role"]:
                r = n["role"]
                rungs.append(rung("role", r["text"], None, r["prov"], r.get("basis"), r.get("cite"), r["of"]))
            elif n["sym_kind"] in PASSIVE_KINDS:
                rungs.append(rung("role", "no role by rule", n.get("desc"), empty=True))
            else:
                rungs.append(rung("role", "anchor part", n.get("desc") or n.get("mpn")))
            if n["group"]:
                group_rungs(n["group"], rungs)
            else:
                rungs.append(rung("group", "not grouped yet", empty=True))
            for p in problems.get(i, []):
                cite = next((r.get("cite") for r in p.get("rows", []) if r.get("cite")), None)
                rungs.append(rung("problem", f"{p['id']} {p['title']}", None, None, None, _plain_cite(cite), f"prob:{p['id']}"))
            out[i] = rungs
        for g in self.groups:
            rungs = []
            group_rungs(g["id"], rungs)
            out[g["id"]] = rungs
        for f in self.features:
            rungs = []
            feature_rungs(f["id"], rungs)
            for kind in ("groups", "modules", "dt"):
                for l in f[kind]:
                    if l.get("missing"):
                        continue
                    label = self.group_by[l["id"]]["name"] if kind == "groups" else l["id"].split(":", 1)[1]
                    rungs.append(rung("implemented-by", label, None, l["prov"], l.get("basis"), l.get("cite"), l["id"]))
            out[f["id"]] = rungs
        return out

    def planes(self, stamp: dict) -> list[dict]:
        loose = sorted(i for i in self.parts if i not in self.group_of)
        orphans = [g["id"] for g in self.groups if not g["home"] and not g["serves"]]
        homeless = [g["id"] for g in self.groups if not g["home"] and g["serves"]]
        changed = [g["id"] for g in self.groups if g["status"] == "confirmed-members-changed"]
        lost = [g["id"] for g in self.groups if g.get("_lost_home")]
        reasons = []
        if loose:
            reasons.append(f"{len(loose)} parts not grouped")
        if orphans:
            reasons.append(f"{len(orphans)} groups used by no feature")
        if homeless:
            reasons.append(f"{len(homeless)} groups with no home that serve features")
        if changed:
            reasons.append(f"{len(changed)} confirmed groups whose members changed")
        if lost:
            reasons.append(f"{len(lost)} groups whose home feature is not in features.json")
        have_groups = any(self.inp["groups"].get(b) for b in self.boards)
        if not have_groups and not self.inp.get("features"):
            feat = ("not-read", [], "no groups.json and no features.json yet")
        else:
            feat = ("moved", loose + orphans + homeless + changed, "; ".join(reasons)) if reasons else ("fresh", [], None)
        revisions = {b: (self.inp["groups"].get(b) or {}).get("revision") for b in self.boards}
        sch_key = "; ".join(f"board {b}, {'rev ' + str(r) if r else 'no revision'}" for b, r in revisions.items()) or None
        commit = (stamp.get("commit") or "")[:12] or None
        prd = sorted(k for k, d in (self.g.get("docs") or {}).items() if d.get("kind") == "prd")
        keys = {"sch": sch_key, "feat": f"features#{self.inp['features_key'][:4]}" if self.inp.get("features_key") else None,
                "bind": commit, "code": commit, "prod": ", ".join(prd) or None}
        out = []
        for order, p in enumerate(PLANES):
            state, moved, reason = feat if p["id"] == "feat" else ("not-tracked", [], None)
            out.append({"id": p["id"], "name": p["name"], "order": order, "source": p["source"], "stage": p["stage"],
                        "drawn": p["stage"] == 1, "key": keys[p["id"]], "state": state, "moved": moved, "reason": reason})
        return out

    def organize(self, graph: dict) -> None:
        from embarch_atlas import story as storymod
        graph["vocab"]["tiers"] = [dict(t) for t in storymod.VOCAB_TIERS]
        doc, org = self.inp.get("story"), self.inp.get("organize") or {}
        graph["story"] = storymod.view(self.ad, doc, org) if self.ad else None
        graph.setdefault("changes", None)
        graph.setdefault("near", {})
        self._organizer_problems(graph, org)
        tiers = (doc or {}).get("tiers") or {}
        idle = set(org.get("unused") or [])
        stages: dict[str, list[dict]] = collections.defaultdict(list)
        for c in org.get("chains") or []:
            for k, s in enumerate(c["stages"]):
                if s.get("resolved"):
                    stages[s["resolved"]].append({"chain": c["id"], "index": k, "label": s["label"]})
        for f in self.features:
            t = tiers.get(self.top_of.get(f["id"], f["id"]))
            f["tier"] = {"id": t["tier"], "prov": t["prov"], "status": storymod.claim_view(self.ad, t) or t["status"],
                         "decided_by": t["decided_by"], "also": list(t.get("also") or []), "basis": t.get("basis"),
                         "cite": (t.get("cites") or [None])[0], "drafted": t["prov"] in PROPOSED} if t else None
            f["stage"] = stages.get(f["id"], [])
            f["unused"] = f["id"] in idle
            f.pop("_card", None)
        for g in self.groups:
            g["stage"] = stages.get(g["id"], [])
            g["unused"] = g["id"] in idle
        for pr in graph["problems"]:
            pr.setdefault("tier", None)
        m = graph["map"]
        tops = [f["id"] for f in self.features if not f["parent"]]
        strips = [k for k in self.footprints if self.footprints[k]["parent"] is None and k.startswith(("map:", "portal:")) and k != "map:origin"]
        drawer = self._bbox(strips)
        pad = float(FEATURE_GAP)
        m["drawer"] = drawer
        m["origin"] = self._origin_info()
        if self.hearth:
            from embarch_atlas import hearth as H
            zones = []
            for zid in H.ANCHOR:
                if zid == "drawer":
                    r, tiles = drawer or {"x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0}, strips
                else:
                    zr = self.zone_rects.get(zid) or {"x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0, "tiles": []}
                    r, tiles = zr, list(zr.get("tiles") or [])
                zones.append({"id": zid, "tier": H.ZONE_TIER[zid], "row": H.ROW[zid], "x": max(0.0, r["x"]), "y": max(0.0, r["y"]),
                              "w": r["w"], "h": r["h"], "anchor": H.ANCHOR[zid], "tiles": tiles, "name": H.NAMES[zid],
                              "drafted": sum(1 for t in tiles if self.tier_prov.get(t) in PROPOSED)})
            m["zones"] = zones
            m["home"] = {k: round(v, 1) for k, v in self.home_rect.items()}
            m["core"] = {k: round(v, 1) for k, v in self.core_rect.items()}
        else:
            home = (self._bbox(tops + (["map:origin"] if "map:origin" in self.footprints else [])) if tops else None) \
                or self._bbox(strips + (["map:origin"] if "map:origin" in self.footprints else [])) or {"x": 0.0, "y": 0.0, "w": self.w, "h": self.h}
            m["zones"] = [{"id": "untiered", "tier": None, "row": "untiered", **(self._bbox(tops) or {"x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0}),
                           "anchor": "tl", "tiles": tops, "drafted": 0, "name": "No tier yet"},
                          {"id": "drawer", "tier": None, "row": "drawer", **(drawer or {"x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0}),
                           "anchor": "tl", "tiles": strips, "drafted": 0, "name": "Drawer"}]
            m["home"] = {"x": max(0.0, home["x"] - pad), "y": max(0.0, home["y"] - pad), "w": home["w"] + 2 * pad, "h": home["h"] + 2 * pad}
            m["core"] = None
        m["chains"] = self._ribbons()
        chips = [c for ch in m["chains"] for c in ch["chips"]]
        if chips and m.get("home"):
            h = m["home"]
            x0 = min([h["x"]] + [c["x"] for c in chips])
            y0 = min([h["y"]] + [c["y"] for c in chips])
            x1 = max([h["x"] + h["w"]] + [c["x"] + c["w"] for c in chips])
            y1 = max([h["y"] + h["h"]] + [c["y"] + c["h"] for c in chips])
            core = m.get("core")
            if core:
                cx0, cx1 = core["x"], core["x"] + core["w"]
                if (x0 + x1) / 2 > cx1 - PITCH_SLACK:
                    x0 = max(0.0, 2 * (cx1 - PITCH_SLACK) - x1)
                if (x0 + x1) / 2 < cx0 + PITCH_SLACK:
                    x1 = 2 * (cx0 + PITCH_SLACK) - x0
                cy0, cy1 = core["y"], core["y"] + core["h"]
                if (y0 + y1) / 2 > cy1 - PITCH_SLACK:
                    y0 = max(0.0, 2 * (cy1 - PITCH_SLACK) - y1)
                if (y0 + y1) / 2 < cy0 + PITCH_SLACK:
                    y1 = 2 * (cy0 + PITCH_SLACK) - y0
            m["home"] = {"x": round(x0, 1), "y": round(y0, 1), "w": round(x1 - x0, 1), "h": round(y1 - y0, 1)}
            self.w = max(self.w, grid_up(x1 + FEATURE_GAP))
            m["w"] = self.w
        m["lanes"], outside = self._lanes()
        have = {f["id"] for f in outside}
        for eid, slot in sorted(self.outside_at.items()):
            if slot.get("role") == "external" and eid not in have:
                extra = {"feature": slot["feature"], "face": slot["face"], **({"what": slot["what"]} if slot.get("what") else {})}
                outside.append(self._outside_fp(eid, "external", {}, extra))
        m["footprints"] = [f for f in m["footprints"] if f["kind"] != "outside"] + outside
        if outside and m.get("home"):
            h, core = m["home"], m.get("core")
            x0 = max(0.0, min(h["x"], min(f["x"] for f in outside) - FEATURE_GAP / 2))
            x1 = max(h["x"] + h["w"], max(f["x"] + f["w"] for f in outside) + FEATURE_GAP / 2)
            y0 = min(h["y"], min(f["y"] for f in outside))
            y1 = max(h["y"] + h["h"], max(f["y"] + f["h"] for f in outside))
            if core and (x0 + x1) / 2 > core["x"] + core["w"] - PITCH_SLACK:
                x0 = max(0.0, 2 * (core["x"] + core["w"] - PITCH_SLACK) - x1)
            m["home"] = {"x": round(x0, 1), "y": round(y0, 1), "w": round(x1 - x0, 1), "h": round(y1 - y0, 1)}
        if outside:
            self.w = max(self.w, grid_up(max(f["x"] + f["w"] for f in outside) + FEATURE_GAP))
            self.h = max(self.h, grid_up(max(f["y"] + f["h"] for f in outside) + FEATURE_GAP))
            m["w"], m["h"] = self.w, self.h
        if m.get("core"):
            m["core"] = self._signal_core(m)
        m["panel"] = self._panel(graph, tops, strips)
        path = self._path_section(m)
        if path:
            at = 1 if m["panel"] and m["panel"][0]["kind"] == "purpose" else 0
            m["panel"].insert(at, path)
        m["levels"] = self._levels()

    def _origin_info(self) -> dict | None:
        if not self.origin:
            return None
        tile = self.origin["tile"]
        fp = self.footprints.get(tile)
        if fp is None:
            host = self.pos.get(self.mcu, {}).get("in") if self.mcu else None
            fp = self.footprints.get(host) if host else None
            tile = host or tile
        if fp is None:
            return None
        faces = []
        for b, parent in sorted(self.block_parent.items()):
            if b not in self.footprints or self.blocks[b]["kind"] != "periph":
                continue
            if parent == self.origin["tile"] and self.footprints[b].get("scope") == "shared":
                side = {"l": "w", "r": "e", "t": "n", "b": "s"}[self.block_side.get(b, "b")]
                users = [f for f in self.features if any(x["id"] == b for x in f.get("peripherals") or [])]
                faces.append((side, b, users[0]["id"] if users else None, b))
        out = []
        for side in ("w", "e", "n", "s"):
            mine = [f for f in faces if f[0] == side]
            axis = 1 if side in ("w", "e") else 0

            def centre(f):
                t = self.footprints.get(f[2]) if f[2] else self.footprints[f[3]]
                t = t or self.footprints[f[3]]
                return (t["y"] + t["h"] / 2) if axis else (t["x"] + t["w"] / 2)
            mine.sort(key=lambda f: (centre(f), f[1]))
            for k, (sd, pid, to, block) in enumerate(mine):
                t = (k + 1) / (len(mine) + 1)
                x = fp["x"] if sd == "w" else (fp["x"] + fp["w"] if sd == "e" else fp["x"] + fp["w"] * t)
                y = fp["y"] if sd == "n" else (fp["y"] + fp["h"] if sd == "s" else fp["y"] + fp["h"] * t)
                out.append({"periph": pid, "side": sd, "x": round(x, 1), "y": round(y, 1), "to": to, "block": block, "order": k})
        unused = sum(1 for n in self.nodes.values() if n["kind"] == "periph" and n["id"] not in self.blocks)
        return {"x": fp["x"], "y": fp["y"], "entity": self.origin["entity"], "tile": tile, "rung": self.origin["rung"],
                "reason": self.origin["reason"], "faces": out, "unused": unused, "sides": self._origin_sides(out),
                "folded": len((self.blocks.get(IDLE_FOLD) or {}).get("members") or [])}

    def _origin_sides(self, faces: list[dict]) -> list[dict]:
        staged = []
        for c in self.chain_views:
            for st in c["stages"]:
                for k in (st.get("resolved"), st.get("at")):
                    if k and k.startswith("periph:") and k not in staged:
                        staged.append(k)
        out = []
        for side in ("w", "e", "n", "s"):
            mine = [f for f in faces if f["side"] == side]
            if not mine:
                continue
            first = sorted(mine, key=lambda f: (staged.index(f["periph"]) if f["periph"] in staged else len(staged),
                                                block_order(self._block_name(f["block"]), f["block"])))
            users = [u["id"] for f in mine for u in self.features if any(x["id"] == f["periph"] for x in u.get("peripherals") or [])]
            zones = collections.Counter(z for z in (self.zone.get(self.top_of.get(u, u)) for u in users) if z and z != "origin")
            zone = max(sorted(zones), key=lambda z: zones[z]) if zones else SIDE_ZONE[side]
            out.append({"side": side, "zone": zone, "count": len(mine), "names": [self._block_name(f["block"]) for f in first[:SIDE_NAMES]],
                        "ids": [f["periph"] for f in first[:SIDE_NAMES]]})
        return out

    def _ribbons(self) -> list[dict]:
        from embarch_atlas import hearth as H
        doc = self.inp.get("story") or {}
        claims = {c["id"]: c for c in doc.get("chains") or []}
        out = []
        above = 0
        for c in self.chain_views:
            claim = claims.get(c["id"]) or {}
            pivot = c.get("pivot")
            mcu_stage = bool(pivot) and (pivot.startswith("periph:") or pivot in (self.mcu_feature, self.origin and self.origin["entity"]))
            route = "axis" if mcu_stage else "above"
            row = above if route == "above" else 0
            above += route == "above"
            chips, used = [], collections.Counter()
            axis = [f for f in self.footprints.values() if f["parent"] is None and not f["id"].startswith("map:")
                    and (not self.hearth or self.zone.get(f["id"]) in ("west-core", "origin", "east-core", "transport"))]
            top_y = min((f["y"] for f in axis), default=float(FEATURE_GAP))
            line_y = max(0.0, top_y - H.CHIP_H - 11 - row * (H.CHIP_H + RIBBON_ROW_GAP))
            for k, st in enumerate(c["stages"]):
                r = st.get("resolved")
                fp = self.footprints.get(r) if r else None
                if fp is None and r and r.startswith("dt:") and st.get("home"):
                    fp = self.footprints.get(st["home"])
                if route == "above" and fp is not None and self.origin and fp["id"] == self.origin["tile"]:
                    fp = None
                if fp is not None:
                    n = used[fp["id"]]
                    used[fp["id"]] += 1
                    x = fp["x"] + fp["w"] / 2 - H.CHIP_W / 2 + n * (H.CHIP_W + 6)
                    inside = fp["id"]
                else:
                    prev = chips[-1] if chips else None
                    x = (prev["x"] + prev["w"] + 12) if prev else 6.0
                    inside = None
                if chips and x < chips[-1]["x"] + chips[-1]["w"] + 6:
                    x = chips[-1]["x"] + chips[-1]["w"] + 6
                y = line_y
                chips.append({"stage": k, "at": st["at"], "label": st["label"], "x": round(max(x, 0.0), 1), "y": round(max(y, 0.0), 1),
                              "w": float(H.CHIP_W), "h": float(H.CHIP_H), "in": inside, "hop": st.get("hop")})
            first_real = next((ch for ch in chips if ch["in"]), None)
            if chips and chips[0]["in"] is None and first_real:
                chips[0]["x"] = round(max(first_real["x"] - H.CHIP_W - 12, 0.0), 1)
                chips[0]["y"] = first_real["y"]
            out.append({"id": c["id"], "name": claim.get("name") or c["id"], "primacy": claim.get("primacy") or "primary",
                        "status": claim.get("status") or "proposed", "prov": claim.get("prov") or "llm-unverified", "route": route,
                        "breaks": [k for k, st in enumerate(c["stages"]) if k and st.get("hop") is None],
                        "chips": chips, "pts": [[round(ch["x"] + ch["w"] / 2, 1), round(ch["y"] + ch["h"] / 2, 1)] for ch in chips]})
        return out

    def _stage_box(self, st: dict) -> dict | None:
        r = st.get("resolved")
        fp = self.footprints.get(r) if r else None
        if fp is None and st.get("home"):
            fp = self.footprints.get(st["home"])
        return fp

    def _landing(self, st: dict) -> dict | None:
        box = self._stage_box(st)
        fid = st.get("resolved") if st.get("resolved") in self.feature_by else st.get("home")
        if box is None or fid not in self.feature_by:
            return box
        mine = [fp for fp in self.footprints.values() if fp["kind"] == "periph" and fp["parent"] in (fid, box["id"])]
        by_node = {self.nodes[fp["of"]].get("node"): fp for fp in mine if fp["of"] in self.nodes and self.nodes[fp["of"]].get("node")}
        via = {p["via"]: p["id"] for p in self.feature_by[fid].get("peripherals") or [] if p.get("via")}
        for link in self.feature_by[fid]["dt"]:
            e = self.entity_by.get(link["id"]) or {}
            if e.get("node") in by_node:
                return by_node[e["node"]]
            fp = self.footprints.get(via.get(link["id"]) or "")
            if fp in mine:
                return fp
        return mine[0] if len(mine) == 1 else box

    def _outside_fp(self, eid: str, role: str, fallback: dict, extra: dict) -> dict:
        slot = self.outside_at.get(eid) or fallback
        note = "computed outside the product" if role == "sink" else "outside the product"
        return {"id": eid, "kind": "outside", "parent": None, "board": None, "x": slot["x"], "y": slot["y"], "w": slot["w"],
                "h": slot["h"], "name": slot["name"], "outside": {"role": role, "note": note, **extra}}

    def _lanes(self) -> tuple[list[dict], list[dict]]:
        from embarch_atlas.story import fanins, sinks, sources
        doc = self.inp.get("story") or {}
        fans = fanins(doc)
        views = {c["id"]: c for c in self.chain_views}
        claims = {c["id"]: c for c in doc.get("chains") or []}
        tops = [f for f in self.footprints.values() if f["parent"] is None]
        if not fans or not tops:
            return [], []
        right = max(f["x"] + f["w"] for f in tops)
        origin = self.footprints.get(self.origin["tile"]) if self.origin else None
        lanes, outside, made = [], [], {}
        for fan in fans:
            chains = [views[c] for c in fan["chains"] if c in views]
            if not chains:
                continue
            merge_box = next((self._stage_box(s) for s in chains[0]["stages"] if s["at"] == fan["merge"]), None) if fan["merge"] else None
            starts = [self._stage_box(c["stages"][1]) for c in chains if len(c["stages"]) > 1]
            starts = [b for b in starts if b]
            src_y = sum(b["y"] + b["h"] / 2 for b in starts) / len(starts) if starts else float(FEATURE_GAP)
            sink_cy = (merge_box["y"] + merge_box["h"] / 2) if merge_box else src_y
            sw = grid_up(max(OUTSIDE_W, right * OUTSIDE_SHARE))
            sh = grid_up(max(OUTSIDE_H, sw * OUTSIDE_ASPECT))
            fallback = {"x": round(right + 2 * FEATURE_GAP, 1), "y": round(max(0.0, sink_cy - sh / 2), 1), "w": sw, "h": sh,
                        "name": (sinks(doc).get(fan["sink"]) or {}).get("what") or fan["sink"][4:]}
            if fan["sink"] not in made:
                made[fan["sink"]] = self._outside_fp(fan["sink"], "sink", fallback, {"combines": fan["combines"]})
                outside.append(made[fan["sink"]])
            sink = made[fan["sink"]]
            src = None
            if fan["source"] and fan["source"] in self.outside_at:
                if fan["source"] not in made:
                    what = (sources(doc).get(fan["source"]) or {}).get("what")
                    made[fan["source"]] = self._outside_fp(fan["source"], "source", {}, {"what": what} if what else {})
                    outside.append(made[fan["source"]])
                src = made[fan["source"]]
            start = [src["x"] + src["w"], round(src["y"] + src["h"] / 2, 1)] if src else [SOURCE_X, round(src_y, 1)]
            end = [sink["x"], round(sink["y"] + sink["h"] / 2, 1)]
            n = len(chains)
            for k, c in enumerate(chains):
                off = (k - (n - 1) / 2) * LANE_GAP
                pts = [list(start)]
                first = c["stages"][0]
                marks = [{"i": 0, "at": first["at"], "label": (sources(doc).get(first["at"]) or {}).get("what") or first["label"],
                          "name": short_label(first["label"]), "hop": None}]
                breaks, merged, through = [], None, False
                for st in c["stages"][1:-1]:
                    box = self._landing(st)
                    if box is None:
                        continue
                    at_merge = merged is not None or st["at"] == fan["merge"]
                    if at_merge and not through and origin is not None and box["id"] != origin["id"] and box.get("parent") != origin["id"]:
                        pts.append([round(origin["x"] + origin["w"] / 2, 1), round(origin["y"] + origin["h"] / 2, 1)])
                        marks.append({"i": len(pts) - 1, "at": origin["id"], "label": "MCU", "name": "MCU", "hop": None})
                        merged = len(pts) - 1
                    through = through or at_merge or (origin is not None and box["id"] == origin["id"])
                    dy = 0.0 if at_merge else off
                    pts.append([round(box["x"] + box["w"] / 2, 1), round(box["y"] + box["h"] / 2 + dy, 1)])
                    marks.append({"i": len(pts) - 1, "at": st["at"], "label": st["label"], "name": short_label(st["label"]),
                                  "hop": st.get("hop")})
                    if st.get("hop") is None:
                        breaks.append(len(pts) - 2)
                    if st["at"] == fan["merge"] and merged is None:
                        merged = len(pts) - 1
                pts.append(end)
                last = c["stages"][-1]
                marks.append({"i": len(pts) - 1, "at": last["at"], "label": last["label"], "name": short_label(last["label"]),
                              "hop": last.get("hop")})
                if last.get("hop") is None:
                    breaks.append(len(pts) - 2)
                claim = claims.get(c["id"]) or {}
                lanes.append({"chain": c["id"], "name": claim.get("name") or c["id"], "lane": k, "source": fan["source"],
                              "sink": fan["sink"], "merge": merged, "status": claim.get("status") or "proposed",
                              "prov": claim.get("prov") or "llm-unverified", "pts": pts, "marks": marks, "breaks": breaks})
        return lanes, outside

    def _signal_core(self, m: dict) -> dict:
        doc = self.inp.get("story") or {}
        primary = {c["id"] for c in doc.get("chains") or [] if c.get("primacy", "primary") == "primary"}
        boxes = [m["core"]]
        for c in self.chain_views:
            if primary and c["id"] not in primary:
                continue
            for st in c["stages"]:
                box = self._stage_box(st)
                while box is not None and box.get("parent"):
                    box = self.footprints.get(box["parent"])
                if box is not None:
                    boxes.append(box)
        outs = {f["id"]: f for f in m["footprints"] if f["kind"] == "outside"}
        for lane in m.get("lanes") or []:
            boxes += [outs[i] for i in (lane["source"], lane["sink"]) if i in outs]
        x0, y0 = min(b["x"] for b in boxes), min(b["y"] for b in boxes)
        x1, y1 = max(b["x"] + b["w"] for b in boxes), max(b["y"] + b["h"] for b in boxes)
        return {"x": round(x0, 1), "y": round(y0, 1), "w": round(x1 - x0, 1), "h": round(y1 - y0, 1)}

    def _path_section(self, m: dict) -> dict | None:
        doc = self.inp.get("story") or {}
        claims = {c["id"]: c for c in doc.get("chains") or []}
        lines = []
        if m.get("lanes"):
            for lane in m["lanes"]:
                steps = [{"at": mk["at"], "name": mk["name"]} for mk in lane["marks"]]
                lines.append({"chain": lane["chain"], "name": lane["name"], "prov": lane["prov"], "steps": steps})
        else:
            for c in self.chain_views:
                claim = claims.get(c["id"]) or {}
                if claim.get("primacy", "primary") != "primary":
                    continue
                steps = [{"at": st["at"], "name": short_label(st["label"])} for st in c["stages"]]
                lines.append({"chain": c["id"], "name": claim.get("name") or c["id"], "prov": claim.get("prov") or "llm-unverified",
                              "steps": steps})
        if not lines:
            return None
        for line in lines:
            line["text"] = " → ".join(st["name"] for st in line["steps"])
        prov = lines[0]["prov"]
        for line in lines[1:]:
            prov = weakest(prov, line["prov"])
        return {"kind": "path", "tier": None, "title": "Signal path", "text": None, "prov": prov, "ids": [], "lines": lines}

    def _panel(self, graph: dict, tops: list[str], strips: list[str]) -> list[dict]:
        from embarch_atlas.story import PANEL_ORDER
        out = []
        purpose = ((graph.get("story") or {}).get("purpose") or None)
        if purpose:
            out.append({"kind": "purpose", "tier": None, "title": "What this product is for", "text": purpose["text"],
                        "prov": purpose["prov"], "ids": []})
        rank = {t: self.stage_rank.get(t, (1 << 20) + k) for k, t in enumerate(tops)}
        for tier in PANEL_ORDER:
            ids = sorted((t for t in tops if self.tier.get(t) == tier), key=lambda t: (rank[t], t))
            if ids:
                out.append({"kind": "tier", "tier": tier, "title": tier.capitalize(), "text": None, "prov": None, "ids": ids})
        rest = [t for t in tops if not self.tier.get(t)]
        if rest:
            out.append({"kind": "untiered", "tier": None, "title": "No tier yet", "text": None, "prov": None, "ids": rest})
        out.append({"kind": "drawer", "tier": None, "title": "Drawer", "text": None, "prov": None, "ids": strips})
        return out

    def _levels(self) -> list[dict]:
        import copy
        from embarch_atlas.story import TIERS
        levels = copy.deepcopy(LEVELS)
        core_groups = sum(1 for g in self.groups if g["home"] and self.tier.get(self.top_of.get(g["home"]["feature"])) == "core")
        z0 = levels[0]["planes"]
        core_draw = ["feature-tile", "group-block", "periph-block", "chain-ribbon", "feature-link"] if core_groups <= BUDGET_FEATURES \
            else ["feature-tile", "feature-outline", "periph-block", "chain-ribbon", "feature-link"]
        z0["feat"]["by_tier"] = {t: ({"draw": core_draw, "label": ["feature-name", "group-name", "tier-tag", "chip-label", "periph-name"]} if t == "core"
                                     else {"draw": ["feature-tile", "feature-link"], "label": ["feature-name", "feature-purpose", "feature-roll", "tier-tag"]})
                                 for t in TIERS}
        z0["sch"]["by_tier"] = {t: ({"draw": ["feature-outline", "group-block", "periph-block", "feature-link"], "label": ["feature-name", "group-name", "periph-name"]}
                                    if t == "core" else {"draw": ["feature-outline", "feature-link"], "label": ["feature-name", "feature-roll"]})
                                for t in TIERS}
        z1 = levels[1]["planes"]["feat"]
        z1["by_tier"] = {"core": {"draw": z1["draw"] + ["chain-ribbon"], "label": z1["label"] + ["chip-label"]}}
        return levels

    def dress_footprints(self) -> None:
        derived = {p["id"]: p for p in (self.inp.get("derived") or {}).get("peripherals") or []}
        names = {"map:unassigned": "Used by no feature", "map:no-home": "No home, serves features"}
        for fid, fp in self.footprints.items():
            if fp["kind"] == "feature":
                fp["head"] = float(self.heads.get(fid, self.head))
            elif fid in names:
                fp["name"] = names[fid]
            elif fp["kind"] == "not-grouped":
                fp["name"] = f"Not grouped · board {fp['board']}"
            elif fp["kind"] == "portal":
                p = self.portal_by[fid]
                fp["name"] = f"Board {p['board']} {', '.join(p['refs'])} {p['label']}"
                fp["mate"] = p["mate"]
            elif fp["kind"] == "origin-card" and self.origin:
                ent = self.origin["entity"]
                fp["name"] = f"MCU · {ent.rsplit(':', 1)[-1]}"
            elif fp["kind"] == "periph-fold":
                fp["scope"] = "none"
                fp["prov"] = "deterministic"
            elif fp["kind"] in ("periph", "periph-ref"):
                d = derived.get(fp["of"]) or {}
                mine = next((f for f in d.get("features") or [] if f["id"] == fp["parent"]), None)
                fp["scope"] = d.get("scope", "none")
                if fp["kind"] == "periph" and d.get("warn"):
                    fp["warn"] = True
                if fp["kind"] == "periph" and d.get("change"):
                    fp["change"] = {"status": d["change"]["status"], "overlay": d["change"].get("overlay")}
                fp["prov"] = (mine or {}).get("prov") or d.get("prov") or "deterministic"
                if fp["kind"] == "periph-ref" and fp["of"] in self.footprints:
                    real = self.footprints[fp["of"]]
                    fp["pts"] = [[round(fp["x"] + fp["w"] / 2, 1), round(fp["y"] + fp["h"] / 2, 1)],
                                 [round(real["x"] + real["w"] / 2, 1), round(real["y"] + real["h"] / 2, 1)]]

    def _organizer_problems(self, graph: dict, org: dict) -> None:
        from embarch_atlas.story import PANEL_ORDER
        rank = {t: k for k, t in enumerate(PANEL_ORDER)}
        from embarch_atlas.changes import problem_key
        for p in graph["problems"]:
            p["key"] = problem_key(p)
            tiers = []
            for a in p.get("marks", p.get("nodes", [])):
                feat = None
                if a in self.feature_by:
                    feat = a
                elif a in self.group_by or self.group_of.get(a):
                    g = self.group_by.get(a) or self.group_by[self.group_of[a]]
                    feat = g["home"]["feature"] if g["home"] and not g["home"].get("missing") else None
                top = self.top_of.get(feat) if feat else None
                if top and self.tier.get(top):
                    tiers.append(self.tier[top])
            p["tier"] = min(tiers, key=lambda t: rank.get(t, 99)) if tiers else None

    def _bbox(self, ids: list[str]) -> dict | None:
        boxes = [self.footprints[i] for i in ids if i in self.footprints]
        if not boxes:
            return None
        x0, y0 = min(b["x"] for b in boxes), min(b["y"] for b in boxes)
        return {"x": x0, "y": y0, "w": max(b["x"] + b["w"] for b in boxes) - x0, "h": max(b["y"] + b["h"] for b in boxes) - y0}

    def moved(self) -> dict:
        bump = getattr(self, "engine_was", None)
        reason = {"none": None, "all": "laid out afresh" + (" (graph --relayout)" if self.relayout else "") +
                  (f": layout engine {bump} to {LAYOUT_ENGINE}, " + "; ".join(ENGINE_CHANGE.get(e, "a new layout rule") for e in range(int(bump) + 1, LAYOUT_ENGINE + 1))
                   if bump else ""),
                  "inside": "containers whose kept footprint was more than 25 % larger than their content were re-packed",
                  "floor": "a top-level tile was re-packed, so the floor was re-arranged; nothing inside an unlisted tile moved",
                  "refloor": "the tiers or the chains' stage order changed, so the floor was laid again; nothing inside a tile moved"}
        ids = list(self.moved_ids)
        if self.floor_mode != "all":
            for fid, f in self.footprints.items():
                was = self.prev_fp.get(fid)
                if was and (was["x"], was["y"]) != (f["x"], f["y"]) and fid not in ids:
                    ids.append(fid)
        return {"mode": self.floor_mode, "ids": ids, "reason": reason[self.floor_mode]}

    def firmware_planes(self, graph: dict) -> None:
        from embarch_atlas import planedata, supply
        fl = self.inp.get("flow") or {}
        m = graph["map"]
        fps = {f["id"]: f for f in m["footprints"]}
        raw = {f["id"]: f for f in (self.inp.get("features") or {}).get("features") or [] if isinstance(f, dict) and f.get("id")}
        feats = {f["id"]: {**f, "activities": (raw.get(f["id"]) or {}).get("activities") or []} for f in self.features}
        children = {f["id"]: list(f.get("children") or []) for f in self.features}
        homed = {g["home"]["feature"] for g in self.groups if g["home"]}
        acts = {a["id"]: a for a in fl.get("activities") or []}
        quiet = {x["key"] for x in fl.get("findings") or [] if x["class"] == "handler-calls-nothing"}
        shared = planedata.shared_modules(self.features, self.top_of, self.origin["tile"] if self.origin else None)
        for e in graph["entities"]:
            if e["kind"] == "req":
                e["covered"] = planedata.requirement_cover(e, feats, children, homed, acts, quiet, shared)
        rows, owned = planedata.settings(self.inp.get("kconfig"), self.features, self.top_of)
        graph["settings"] = rows
        fmods = {}
        for f in self.features:
            for link in f["modules"]:
                if not link.get("missing"):
                    fmods.setdefault(link["id"], self.top_of.get(f["id"], f["id"]))
        graph["ifc"], ifc_rest = planedata.ifc_items(fl, fmods)
        graph["modes"] = planedata.modes(self.inp.get("story"))
        graph["counts"].update({"settings_unowned": owned, "ifc_counted": ifc_rest})
        blocks = {b: f for b, f in fps.items() if f["kind"] == "periph"}
        names = {f["of"][7:] for f in blocks.values() if f.get("of")}
        node_block = {(self.nodes.get(f["of"]) or {}).get("node"): b for b, f in blocks.items() if f.get("of")}
        node_block.pop(None, None)
        held: dict[str, list[str]] = collections.defaultdict(list)
        for i, n in sorted(self.nodes.items()):
            if n.get("kind") != "pin":
                continue
            uses = n.get("uses") or []
            port = n.get("label") or i[4:]
            pid = next((p for u in uses if u.get("func") for p in [supply.periph_of_pin(port, u["func"], names)] if p), None) \
                or (supply.periph_of_pin(port, None, names) if uses else None)
            if pid and f"periph:{pid}" in blocks:
                held[f"periph:{pid}"].append(i)
        dt_nodes = self.dt.get("nodes") or {}
        chains = self.inp.get("chains") or {}
        linked_by = collections.defaultdict(set)
        for f in self.features:
            for link in f.get("dt") or []:
                linked_by[link["id"]].add(f["id"])
        group_home = {g["id"]: (g["home"] or {}).get("feature") for g in self.groups}
        on_net: dict[str, set[str]] = collections.defaultdict(set)
        nets = graph.get("nets") or {}
        for gid, links in chains.items():
            for link in links:
                src = self.nodes.get(link.get("from") or "") or {}
                if link.get("kind") == "dt" and src.get("kind") == "pin" and gid in (nets.get(src.get("net") or "") or {}).get("groups", []):
                    on_net[link["to"]].add(gid)

        def home_of(eid: str, path: str | None) -> str | None:
            home = node_block.get(path)
            tied = [(link.get("kind"), g) for g in sorted(chains) if g in fps for link in chains[g] if link.get("to") == eid]
            tied.sort(key=lambda kg: (kg[1] not in on_net.get(eid, ()), kg[1]))
            for want in (("bind",), ("dt",)):
                if home is None:
                    home = next((g for k, g in tied if k in want and group_home.get(g) in linked_by[eid]), None)
            if home is None:
                home = next((g for k, g in tied if k == "bind"), None)
            if home is None:
                up = path
                while up and up not in node_block and "/" in up.strip("/"):
                    up = up.rsplit("/", 1)[0]
                home = node_block.get(up)
            return home

        by_label = {lab: p for p, n in sorted(dt_nodes.items()) for lab in n.get("labels") or []}
        known = {e["id"] for e in graph["entities"]}
        for d in fl.get("devices") or []:
            path = by_label.get(d["dt"][3:]) or (d["dt"][3:] if d["dt"][3:] in dt_nodes else None)
            if d["dt"] not in known and path and home_of(d["dt"], path):
                n = dt_nodes[path]
                graph["entities"].append({"id": d["dt"], "kind": "dt", "label": d["dt"][3:], "node": path,
                                          "compat": (n.get("compats") or [None])[0], "okay": bool(n.get("okay", n.get("status") == "okay")),
                                          "features": [], "status": "ok"})
                known.add(d["dt"])
        for e in graph["entities"]:
            if e["kind"] != "dt":
                continue
            home = home_of(e["id"], e.get("node"))
            if home:
                held[home].append(e["id"])
        node_home = {i: holder for holder, items in held.items() for i in items if i.startswith("dt:")}
        self.code_plane(graph, fps, node_home, fmods, quiet)
        pos_bind, out_blocks = {}, {}
        for holder, items in sorted(held.items()):
            pins = [i for i in items if i.startswith("pin:")]
            nodes = [i for i in items if i.startswith("dt:")]
            top = GROUP_HEAD + CARD_GAP_UNITS if fps[holder]["kind"] == "group" else PERIPH_H - planedata.CHIP_H - CARD_GAP_UNITS
            pos_bind.update(planedata.chips(fps[holder], nodes, top))
            count = " · ".join(x for x in (f"{len(pins)} pin{'s' if len(pins) != 1 else ''}" if pins else "",
                                            f"{len(nodes)} node{'s' if len(nodes) != 1 else ''}" if nodes else "") if x)
            out_blocks[holder] = {"mark": "◈" if nodes else "◦", "count": count, "items": sorted(items)}
        self.bind_and_product(graph, fps, pos_bind, out_blocks)

    def bind_and_product(self, graph: dict, fps: dict, pos_bind: dict, out_blocks: dict) -> None:
        import copy
        from embarch_atlas import codeplane as C, planedata
        from embarch_atlas.story import TIERS
        m = graph["map"]
        origin = self.mcu_feature if self.mcu_feature in fps else None
        tiles = [f["id"] for f in fps.values() if f["kind"] == "feature"]
        members = {g["id"]: {x["id"] for x in g.get("members") or [] if not x.get("missing")} for g in self.groups}
        pin_nodes = {i: n for i, n in self.nodes.items() if n.get("kind") == "pin"}
        net_groups = {k: list(v.get("groups") or []) for k, v in (graph.get("nets") or {}).items()}
        group_top = {g["id"]: self.top_of.get(g["home"]["feature"], g["home"]["feature"]) for g in self.groups if g["home"]}
        pin_feature = {}
        for i, n in pin_nodes.items():
            on = sorted(g for g in net_groups.get(n.get("net") or "", []) if g in group_top)
            pin_feature[i] = group_top[on[0]] if on else None
        tops = [f["id"] for f in self.features if f["id"] in fps and not fps[f["id"]].get("parent")]
        problems = graph.get("problems") or []
        pins_out = planedata.pinout(out_blocks, fps, pin_feature, tops)
        bind = planedata.bind_rows(tiles, fps, graph.get("settings") or [], out_blocks, problems, origin, pins_out, members)
        planedata.bind_detail(out_blocks, fps, pos_bind, problems, pin_nodes, net_groups, members,
                              lambda k: str(k or "").split(":", 1)[-1] or None)
        pos_bind.update(C.strip_positions(bind, fps, STRIP_ROWS))
        reqs = [e for e in graph["entities"] if e["kind"] == "req"]
        children = {f["id"]: list(f.get("children") or []) for f in self.features}
        prod = planedata.prod_rows(tiles, fps, reqs, children, origin, graph.get("modes") or [])
        m["pos"]["bind"] = pos_bind
        m["pos"]["prod"] = C.strip_positions(prod, fps, STRIP_ROWS)
        m.setdefault("blocks", {})["bind"] = out_blocks
        m.setdefault("rows", {}).update({"bind": bind, "prod": prod})
        m["levels"] = copy.deepcopy(m["levels"])
        planedata.levels(m["levels"], TIERS)
        drawn = {"bind": (bool((self.dt or {}).get("nodes")), "no dt.json: the join has not read the devicetree"),
                 "prod": (bool(reqs or graph.get("modes")), "no requirement record and no mode yet")}
        for p in graph["planes"]:
            if p["id"] in drawn:
                ok, why = drawn[p["id"]]
                p.update({"drawn": True, "state": "fresh", "reason": None} if ok else {"drawn": False, "state": "not-read", "reason": why})

    def code_plane(self, graph: dict, fps: dict, node_home: dict[str, str], fmods: dict[str, str], quiet: set[str]) -> None:
        from embarch_atlas import codeplane as C
        fl = self.inp.get("flow") or {}
        m = graph["map"]
        cover = fl.get("cover") or {}
        for f in graph["features"]:
            if f["id"] in cover:
                f["flow_cover"] = {k: int(cover[f["id"]].get(k) or 0) for k in ("entries", "unresolved_indirect", "bounded")}
        if not fl:
            for p in graph["planes"]:
                if p["id"] == "code":
                    p.update({"drawn": False, "state": "not-read", "reason": "no flow.json: the atlas has no ELF, or the join that reads it has not run"})
            return
        origin_tile = self.mcu_feature if self.mcu_feature in fps else None

        def top_of_fp(holder: str) -> str | None:
            cur = holder
            while cur in fps and fps[cur].get("parent"):
                cur = fps[cur]["parent"]
            return None if cur == origin_tile or cur not in self.feature_by else cur

        raw = {f["id"]: f for f in (self.inp.get("features") or {}).get("features") or [] if isinstance(f, dict) and f.get("id")}
        claims = {}
        for f in raw.values():
            for c in f.get("activities") or []:
                if isinstance(c, dict) and c.get("id"):
                    for k in [c["id"], *(c.get("aliases") or [])]:
                        claims.setdefault(k, c)
        home = {a["id"]: (a.get("feature") if a.get("feature") in self.feature_by and a.get("feature") != origin_tile else None)
                for a in fl.get("activities") or []}
        acts = C.activities(fl, claims, home)
        machs = C.machines(fl, fmods)
        objs = C.objects(fl, acts)
        stacks = {}
        for e in self.g.get("edges") or []:
            if e.get("kind") == "periph" and e.get("b") in fps and fps[e["b"]]["kind"] == "periph":
                stacks.setdefault(e["a"], e["b"])
        card_list = C.cards(fl, node_home, stacks, top_of_fp)
        graph.update({"activities": acts, "threads": C.threads(fl, acts), "machines": machs, "objects": objs, "apis": C.apis(fl),
                      "cards": card_list})
        tiles = [f["id"] for f in fps.values() if f["kind"] == "feature"]
        row_map = C.rows(tiles, acts, machs, fps, cover, quiet, origin_tile, STRIP_ROWS)
        pos = C.strip_positions(row_map, fps, STRIP_ROWS)
        heads = {f["id"]: (GROUP_HEAD + CARD_GAP_UNITS if f["kind"] == "group" else PERIPH_H - C.CARD_H - CARD_GAP_UNITS)
                 for f in fps.values() if f["kind"] in ("group", "periph")}
        card_pos, blocks = C.card_positions(card_list, fps, heads)
        pos.update(card_pos)
        chained = set()
        for ch in m.get("chains") or []:
            ins = [c.get("in") for c in ch.get("chips") or [] if c.get("in")]
            chained |= {frozenset(p) for p in zip(ins, ins[1:]) if p[0] != p[1]}
        m.setdefault("rows", {})["code"] = row_map
        m["pos"]["code"] = pos
        m.setdefault("blocks", {})["code"] = blocks
        m.setdefault("routes", {})["code"] = C.routes(fl, pos, fps)
        m.setdefault("plane_links", {})["code"] = C.plane_links(objs, acts, lambda f: self.top_of.get(f, f), fps, chained, origin_tile)
        for lane in m.get("lanes") or []:
            lane["hops"] = C.lane_hops(lane)
        m["roster"] = C.roster(graph["threads"], objs, acts)
        m["lenses"] = [x for x in m.get("lenses") or [] if x["id"] not in ("bench-only", "unreached")] + C.lenses(acts, card_list)
        from embarch_atlas.story import TIERS
        import copy
        m["levels"] = copy.deepcopy(m["levels"])
        C.levels(m["levels"], TIERS)
        for p in graph["planes"]:
            if p["id"] == "code":
                p.update({"drawn": True, "state": "fresh", "reason": None})

    def memory(self) -> dict:
        return {"schema": 1, "engine": LAYOUT_ENGINE, "w": self.w, "h": self.h, "head": self.head, "min_w": self.min_w,
                "upp": self.upp, "west_cap": self.west_cap, "heads": {k: v for k, v in sorted(self.heads.items()) if k in self.feature_by},
                "min_ws": {k: v for k, v in sorted(self.min_ws.items()) if k in self.feature_by},
                "footprints": list(self.footprints.values()), "pos": {"sch": self.pos}, "tombstones": self.tombs,
                "caps": {k: v for k, v in sorted(self.caps.items()) if v},
                "rel": {k: list(v) for k, v in sorted(self.rel.items())}, "key": self.key if self.hearth else "packed",
                "stage_order": {k: list(v) for k, v in sorted(self.stage_groups.items()) if v},
                "ext": {i: list(self.ext[i]) for i in sorted(self.pos)}, "fw_slots": self.fw_slots(),
                "groups": {g["id"]: {"layout": g["layout"], "page": g["page"]} for g in self.groups}}


class _Nodes:
    def __init__(self, nodes: dict):
        self.nodes = nodes


def _plain_cite(cite: dict | None) -> dict | None:
    if not isinstance(cite, dict):
        return None
    if cite.get("t") == "code" and cite.get("root") and cite.get("path"):
        return {"t": "code", "root": cite["root"], "path": cite["path"], "line": cite.get("line")}
    if cite.get("t") == "doc" and cite.get("doc"):
        return {k: cite.get(k) for k in ("t", "doc", "p", "sec", "file", "card", "box", "q") if k in cite}
    return None


def extend(graph: dict, inputs: dict, dt: dict | None = None, requirements=None, stamp: dict | None = None,
           relayout: bool = False, log=print) -> dict:
    stamp = stamp or {}
    plan = Plan(graph, inputs, dt, requirements, log)
    plan.relayout = relayout
    plan.net_aliases()
    plan.extents()
    plan.read_features()
    plan.read_groups()
    plan.read_derived()
    plan.plan_blocks()
    plan.size_blocks()
    plan.link_nets()
    plan.read_entities()
    plan.mark_problems()
    plan.rolls()
    plan.lay_floor()
    plan.lay_ports()
    plan.budget_warnings()
    links = plan.links()
    lenses = plan.lenses()
    plan.dress_footprints()
    roles = dict(ROLE_PHRASE)
    for n in plan.parts.values():
        if n["role"]:
            roles.setdefault(n["role"]["kind"], n["role"]["kind"].replace("-", " "))
    docs = graph.get("docs") or {}
    graph["schema"] = SCHEMA
    graph["product"] = {"name": (inputs.get("features") or {}).get("product") or stamp.get("target") or graph.get("target") or graph["atlas"]}
    graph["clusters_use"] = "draft-hint"
    graph["portals"] = [dict(p, claims=sorted(g for g, q in plan.portal_claim.items() if q == p["id"])) for p in plan.portals]
    graph["vocab"].update({
        "prov": PROV_VOCAB, "item_status": ITEM_STATUS, "roles": roles, "port_dirs": PORT_DIRS,
        "entity_kinds": {k: {"name": v[0], "prefix": v[1], "in": v[2]} for k, v in ENTITY_KINDS.items()},
        "planes": [{"id": p["id"], "name": p["name"], "layers": p["layers"]} for p in PLANES]})
    graph["boards"] = [{"label": b, "name": (docs.get(f"sch:{b}") or {}).get("title") or f"board {b}",
                        "revision": (inputs["groups"].get(b) or {}).get("revision"),
                        "groups_key": (inputs["keys"].get(b) or {}).get("groups"),
                        "roles_key": (inputs["keys"].get(b) or {}).get("roles"),
                        "not_grouped": sorted(i for i, n in plan.parts.items() if n["board"] == b and i not in plan.group_of)}
                       for b in plan.boards]
    graph["groups"] = plan.groups
    graph["features"] = plan.features
    graph["entities"] = plan.entities
    graph["planes"] = plan.planes(stamp)
    graph["map"] = {"w": plan.w, "h": plan.h, "footprints": list(plan.footprints.values()),
                    "pos": {"sch": plan.pos, "feat": {}}, "levels": LEVELS, "lenses": lenses, "links": links,
                    "warnings": plan.warnings, "moved": plan.moved()}
    graph["why"] = plan.why()
    for g in plan.groups:
        if g.get("_lost_home") and not g["home"]:
            g["home"] = g["_lost_home"]
        g.pop("_lost_home", None)
    graph["trails"] = []
    graph["layout"]["scene_w"] = max(graph["layout"].get("scene_w", 0.0), plan.w)
    graph["layout"]["depth"]["hw"] = plan.h
    graph["layout"]["bands"] = [{"board": b, "name": f"board {b}", "y0": 0.0, "y1": plan.h} for b in plan.boards]
    graph["counts"].update({"groups": len(plan.groups), "features": len(plan.features),
                            "not_grouped": sum(1 for i in plan.parts if i not in plan.group_of),
                            "unassigned": sum(1 for g in plan.groups if not g["home"] and not g["serves"]),
                            "no_home": sum(1 for g in plan.groups if not g["home"] and g["serves"])})
    plan.organize(graph)
    plan.firmware_planes(graph)
    log(f"graph: map {plan.w:.0f} x {plan.h:.0f}, {len(plan.groups)} groups, {len(plan.features)} features, "
        f"{graph['counts']['not_grouped']} parts not grouped, layout {'fresh' if plan.fresh else 'kept'}")
    return plan.memory()
