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
NAMES = {"west-core": "Core", "origin": "Origin", "east-core": "Core", "transport": "Transport", "interface": "Interface",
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


def arrange(origin: str, origin_size: tuple, tiles: dict[str, tuple], zone: dict[str, str], west_rows: list[list[str]],
            order: dict[str, int]) -> tuple[dict[str, tuple], dict[str, dict]]:
    rel: dict[str, tuple] = {origin: (0.0, 0.0)}
    ow, oh = origin_size
    zones: dict[str, dict] = {z: {"tiles": [], "x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0} for z in ANCHOR}
    zones["origin"].update({"tiles": [origin], "w": ow, "h": oh})
    y = 0.0
    west_left = -float(GAP)
    for row in west_rows:
        x = -float(GAP)
        row_h = 0.0
        for t in row:
            w, h = tiles[t]
            x -= w
            rel[t] = (x, y)
            x -= GAP
            row_h = max(row_h, h)
        west_left = min(west_left, x + GAP)
        y += row_h + GAP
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
    axis_h = module_up(axis_h)
    left = min(west_left, 0.0)
    nx = left
    north_h = 0.0
    for z in NORTH:
        mine = sorted((t for t in tiles if zone[t] == z), key=lambda t: (order.get(t, 1 << 20), t))
        north_h = max([north_h] + [tiles[t][1] for t in mine])
    north_h = module_up(north_h) if north_h else 0.0
    for z in NORTH:
        mine = sorted((t for t in tiles if zone[t] == z), key=lambda t: (order.get(t, 1 << 20), t))
        x0 = nx
        for t in mine:
            w, h = tiles[t]
            rel[t] = (nx, -GAP - h)
            nx += w + GAP
        zw = module_up(nx - GAP - x0) if mine else 0.0
        zones[z].update({"tiles": mine, "x": x0, "y": -GAP - north_h if mine else -GAP, "w": zw, "h": north_h if mine else 0.0})
        nx = x0 + zw + (GAP if mine else 0.0)
    sy = axis_h + GAP
    sx = left
    south_h = 0.0
    for z in SOUTH:
        mine = sorted((t for t in tiles if zone[t] == z), key=lambda t: (order.get(t, 1 << 20), t))
        x0 = sx
        for t in mine:
            w, h = tiles[t]
            rel[t] = (sx, sy)
            sx += w + GAP
            south_h = max(south_h, h)
        zw = module_up(sx - GAP - x0) if mine else 0.0
        zones[z].update({"tiles": mine, "x": x0, "y": sy, "w": zw, "h": max([tiles[t][1] for t in mine], default=0.0)})
        sx = x0 + zw + (GAP if mine else 0.0)
    uy = sy + (module_up(south_h) + GAP if south_h else 0.0)
    ux = left
    mine = sorted((t for t in tiles if zone[t] == "untiered"), key=lambda t: (order.get(t, 1 << 20), t))
    for t in mine:
        w, h = tiles[t]
        rel[t] = (ux, uy)
        ux += w + GAP
    zones["untiered"].update({"tiles": mine, "x": left, "y": uy, "w": max(ux - GAP - left, 0.0) if mine else 0.0,
                              "h": max([tiles[t][1] for t in mine], default=0.0)})
    return rel, zones
