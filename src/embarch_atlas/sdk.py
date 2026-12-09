from __future__ import annotations

import re
from pathlib import Path

SDK_GLOB = "zephyr-sdk-*"
DEFAULT_ROOTS = ("~", "/opt")
TOOLCHAIN_MISSING = "platform-toolchain-missing"


def version_tuple(text: str | None) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return tuple(int(x) for x in m.groups(default="0")) if m else None


def installed(roots: list[str | Path] | None = None) -> list[tuple[tuple[int, ...], Path]]:
    out = []
    for root in [Path(str(r)).expanduser() for r in (roots or DEFAULT_ROOTS)]:
        for d in sorted(root.glob(SDK_GLOB)) if root.is_dir() else []:
            f = d / "sdk_version"
            v = version_tuple(f.read_text(encoding="utf-8")) if f.is_file() else version_tuple(d.name)
            if v and d.is_dir():
                out.append((v, d.resolve()))
    return sorted(set(out))


def choose(wants: tuple[int, ...] | None, sdks: list[tuple[tuple[int, ...], Path]]) -> Path | None:
    if wants is None:
        return sdks[-1][1] if sdks else None
    same = [(v, d) for v, d in sdks if v[:2] == wants[:2]]
    exact = [d for v, d in same if v == wants]
    return exact[0] if exact else (same[-1][1] if same else None)


def wanted(zephyr_base: Path | None) -> str | None:
    f = zephyr_base / "SDK_VERSION" if zephyr_base else None
    return f.read_text(encoding="utf-8").strip() if f is not None and f.is_file() else None
