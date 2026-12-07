from __future__ import annotations

import hashlib
import json
import math

GAP = 46
ZONE_MODULE = 100
CHIP_W = 96
CHIP_H = 24
MARGIN = CHIP_W + GAP
NORTH = ("interface", "auxiliary")
SOUTH = ("platform", "power", "service", "dormant")
ANCHOR = {"west-core": "tr", "origin": "tl", "east-core": "tl", "transport": "tl", "interface": "bl", "auxiliary": "bl",
          "platform": "tl", "power": "tl", "service": "tl", "dormant": "tl", "untiered": "tl", "drawer": "tl"}
NAMES = {"west-core": "Core", "origin": "Platform · origin", "east-core": "Core", "transport": "Transport", "interface": "Interface",
         "auxiliary": "Auxiliary", "platform": "Platform", "power": "Power", "service": "Service", "dormant": "Dormant",
         "untiered": "No tier yet", "drawer": "Drawer"}
ZONE_TIER = {"west-core": "core", "east-core": "core", "origin": "platform", "transport": "transport", "interface": "interface",
             "auxiliary": "auxiliary", "platform": "platform", "power": "power", "service": "service", "dormant": "dormant",
             "untiered": None, "drawer": None}
ROW = {"west-core": "axis", "origin": "axis", "east-core": "axis", "transport": "axis", "interface": "north", "auxiliary": "north",
       "platform": "south", "power": "south", "service": "south", "dormant": "south", "untiered": "untiered", "drawer": "drawer"}


def module_up(v: float) -> float:
    return float(math.ceil(round(v, 6) / ZONE_MODULE) * ZONE_MODULE)


def zone_of(tier: str | None, side: str | None) -> str:
    if tier == "core":
        return "east-core" if side == "east" else "west-core"
    if tier in NORTH or tier in SOUTH or tier == "transport":
        return tier
    return "untiered"


def layout_key(tiers: dict[str, str | None], orders: list[list[str]]) -> str:
    return hashlib.sha256(json.dumps([sorted(tiers.items()), orders], sort_keys=True).encode()).hexdigest()[:12]


def row_width(row: list[str], tiles: dict[str, tuple]) -> float:
    return sum(tiles[t][0] for t in row) + GAP * max(len(row) - 1, 0)


def west_bands(rows: list[list[str]], tiles: dict[str, tuple], cap: float = 1.0) -> list[list[list[str]]]:
    rows = [r for r in rows if r]
    if not rows:
        return []
    widest = max(row_width(r, tiles) for r in rows)
    bands: list[list[list[str]]] = [[rows[0]]]
    for row in rows[1:]:
        w = row_width(row, tiles)
        last = bands[-1]
        used = sum(row_width(r, tiles) for r in last) + GAP * (len(last) - 1)
        short = cap > 1.0 or (all(row_width(r, tiles) <= widest / 2 for r in last) and w <= widest / 2)
        if len(bands) > 1 and short and used + GAP + w <= widest * cap:
            last.append(row)
        else:
            bands.append([row])
    return bands


def row_start(width: float, lo: float, hi: float, centre: float) -> float:
    x = centre - width / 2
    if width <= hi - lo:
        x = min(max(x, lo), hi - width)
    return x


def arrange(origin: str, origin_size: tuple, tiles: dict[str, tuple], zone: dict[str, str], west_rows: list[list[str]],
            order: dict[str, int], west_cap: float = 1.0) -> tuple[dict[str, tuple], dict[str, dict]]:
    rel: dict[str, tuple] = {origin: (0.0, 0.0)}
    ow, oh = origin_size
    zones: dict[str, dict] = {z: {"tiles": [], "x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0} for z in ANCHOR}
    zones["origin"].update({"tiles": [origin], "w": ow, "h": oh})
    y = 0.0
    west_left = -float(GAP)
    for band in west_bands(west_rows, tiles, west_cap):
        x = -float(GAP)
        band_h = 0.0
        for row in band:
            for t in reversed(row):
                w, h = tiles[t]
                x -= w
                rel[t] = (x, y)
                x -= GAP
                band_h = max(band_h, h)
        west_left = min(west_left, x + GAP)
        y += band_h + GAP
    west_h = max(y - GAP, 0.0)
    if any(west_rows):
        zones["west-core"].update({"tiles": [t for r in west_rows for t in r], "x": west_left, "y": 0.0,
                                   "w": -GAP - west_left, "h": west_h})
    x = ow + GAP
    axis_h = max(oh, west_h)
    for z in ("east-core", "transport"):
        mine = sorted((t for t in tiles if zone[t] == z), key=lambda t: (order.get(t, 1 << 20), t))
        x0 = x
        for t in mine:
            w, h = tiles[t]
            rel[t] = (x, 0.0)
            x += w + GAP
            axis_h = max(axis_h, h)
        if mine:
            zones[z].update({"tiles": mine, "x": x0, "y": 0.0, "w": module_up(x - GAP - x0), "h": max(tiles[t][1] for t in mine)})
            x = x0 + zones[z]["w"] + GAP
        else:
            zones[z].update({"x": x0, "y": 0.0})
    axis_right = max(x - GAP, ow)
    axis_h = module_up(axis_h)
    left = min(west_left, 0.0)
    east = zones["east-core"]
    core_right = east["x"] + east["w"] if east["tiles"] else ow
    centre = (left + core_right) / 2

    def members(z: str) -> list[str]:
        return sorted((t for t in tiles if zone[t] == z), key=lambda t: (order.get(t, 1 << 20), t))

    def span(row: tuple) -> float:
        widths = [module_up(row_width(members(z), tiles)) for z in row if members(z)]
        return sum(widths) + GAP * max(len(widths) - 1, 0)

    north_h = 0.0
    for z in NORTH:
        north_h = max([north_h] + [tiles[t][1] for t in members(z)])
    north_h = module_up(north_h) if north_h else 0.0
    nx = row_start(span(NORTH), left, axis_right, centre)
    for z in NORTH:
        mine = members(z)
        x0 = nx
        for t in mine:
            w, h = tiles[t]
            rel[t] = (nx, -GAP - h)
            nx += w + GAP
        zw = module_up(nx - GAP - x0) if mine else 0.0
        zones[z].update({"tiles": mine, "x": x0, "y": -GAP - north_h if mine else -GAP, "w": zw, "h": north_h if mine else 0.0})
        nx = x0 + zw + (GAP if mine else 0.0)
    sky = [(rel[t][0], rel[t][0] + (origin_size[0] if t == origin else tiles[t][0]), rel[t][1] + (oh if t == origin else tiles[t][1]))
           for t in rel]

    def floor_under(x0: float, x1: float) -> float:
        return module_up(max([oh] + [b for a0, a1, b in sky if a0 < x1 and x0 < a1])) + GAP

    sx = row_start(span(SOUTH), left, axis_right, centre)
    sy = axis_h + GAP
    south_bottom = sy
    for z in SOUTH:
        mine = members(z)
        x0 = sx
        zw = module_up(row_width(mine, tiles)) if mine else 0.0
        zy = floor_under(x0, x0 + zw) if mine else sy
        for t in mine:
            w, h = tiles[t]
            rel[t] = (sx, zy)
            sx += w + GAP
        zh = max([tiles[t][1] for t in mine], default=0.0)
        zones[z].update({"tiles": mine, "x": x0, "y": zy, "w": zw, "h": zh})
        if mine:
            south_bottom = max(south_bottom, zy + module_up(zh) + GAP)
        sx = x0 + zw + (GAP if mine else 0.0)
    south_h = south_bottom - sy
    uy = south_bottom
    mine = members("untiered")
    ux0 = row_start(row_width(mine, tiles), left, axis_right, centre) if mine else left
    ux = ux0
    for t in mine:
        w, h = tiles[t]
        rel[t] = (ux, uy)
        ux += w + GAP
    zones["untiered"].update({"tiles": mine, "x": ux0, "y": uy, "w": max(ux - GAP - ux0, 0.0) if mine else 0.0,
                              "h": max([tiles[t][1] for t in mine], default=0.0)})
    return rel, zones
