"""A measured fact that comes from a published Study or Test zip: written from the zip, verified each time it is used.

Write-back (`measured.write_back` with `via` `study` or `test`) opens the zip and records its SHA-256, the run id
its `report-data.json` names, the measurement it holds by name (the value is that row's `value`) and the run-log
entry of the zip's segment that holds the manifest's hash. A name the zip lacks, a zip that is no zip, or a zip
that names no run is refused and nothing is written. **No verify result is stored.**

On use, `check` runs `embarch-api verify <zip> --public-key <key>` from the firmware repo (which reads
`embarch/core-fingerprint` itself) and returns one of "verified, attested" (the check passed and the atlas is in
container mode, the read-only mount `/etc/embarch-agent/container.toml` as `embarch-api`'s `container::detect`
reads it), "verified, fingerprint not protected here" (it passed anywhere else) or "unverified: <reason>" (the zip
is absent or is not the one recorded, no Core key is configured, a check failed, or `embarch-api` could not be run).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import tomllib
import zipfile
from pathlib import Path
from typing import Any

CONTAINER_TOML = "etc/embarch-agent/container.toml"
MEASUREMENTS = "measurements.json"
REPORT_DATA = "report-data.json"
MANIFEST = "manifest.dsse.json"
SEGMENT = "run-log-segment.jsonl"
VERIFIED_ATTESTED = "verified, attested"
VERIFIED_UNPROTECTED = "verified, fingerprint not protected here"
UNVERIFIED = "unverified"
VIAS = ("study", "test")
VERIFY_TIMEOUT_S = 120.0


class ZipRefused(Exception):
    pass


def container_mode(root: Path = Path("/")) -> bool:
    p = Path(root) / CONTAINER_TOML
    if not p.is_file():
        return False
    try:
        return "name" in tomllib.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _json(z: zipfile.ZipFile, name: str) -> Any:
    try:
        return json.loads(z.read(name))
    except (KeyError, ValueError):
        return None


def _measurement_rows(z: zipfile.ZipFile) -> list[dict]:
    names = sorted((n for n in z.namelist() if n == MEASUREMENTS or n.endswith("/" + MEASUREMENTS)),
                   key=lambda n: (n != MEASUREMENTS, n))
    rows: list[dict] = []
    for n in names:
        doc = _json(z, n)
        rows += [r for r in (doc or {}).get("measurements") or [] if isinstance(r, dict)] if isinstance(doc, dict) else []
    return rows


def _run_log_entry(z: zipfile.ZipFile, manifest_sha256: str) -> dict[str, Any] | None:
    try:
        text = z.read(SEGMENT).decode("utf-8")
    except (KeyError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        entry = row.get("entry") if isinstance(row, dict) else None
        if isinstance(entry, dict) and manifest_sha256 in [v for v in entry.values() if isinstance(v, str)]:
            return {"seq": entry.get("seq"), "hash": row.get("hash"), "type": entry.get("type")}
    return None


def read(zip_path: Path, name: str) -> dict[str, Any]:
    """What a write-back records of the zip and of the measurement `name`; ZipRefused otherwise."""
    p = Path(zip_path)
    if not p.is_file():
        raise ZipRefused(f"no zip at {p}")
    try:
        with zipfile.ZipFile(p) as z:
            rows = _measurement_rows(z)
            report = _json(z, REPORT_DATA)
            manifest = z.read(MANIFEST) if MANIFEST in z.namelist() else None
            run_id = (report or {}).get("study_id") or (report or {}).get("run_id") if isinstance(report, dict) else None
            if manifest is None:
                raise ZipRefused(f"{p.name} has no {MANIFEST}: it is not a published zip")
            if not run_id:
                raise ZipRefused(f"{p.name}'s {REPORT_DATA} names no run id")
            row = next((r for r in rows if r.get("name") == name), None)
            if row is None:
                held = ", ".join(sorted(str(r.get("name")) for r in rows)) or "none"
                raise ZipRefused(f"{p.name} holds no measurement named {name!r} (it holds: {held})")
            if isinstance(row.get("value"), bool) or not isinstance(row.get("value"), (int, float, str)):
                raise ZipRefused(f"measurement {name!r} in {p.name} has no value")
            digest = hashlib.sha256(manifest).hexdigest()
            return {"zip": str(p.resolve()), "zip_sha256": sha256_file(p), "run_id": str(run_id),
                    "measurement": name, "manifest_sha256": digest,
                    "run_log_entry": _run_log_entry(z, digest), "value": row["value"], "unit": row.get("unit")}
    except zipfile.BadZipFile:
        raise ZipRefused(f"{p.name} is not a zip")
    except OSError as e:
        raise ZipRefused(f"{p} could not be read: {e}")


def _failed(out: dict[str, Any]) -> str:
    bad = [f"check {c.get('check')} ({c.get('name')}): {'; '.join(c.get('problems') or []) or c.get('status')}"
           for c in out.get("checks") or [] if c.get("status") == "FAIL" or c.get("problems")]
    return "; ".join(bad) or "a check failed"


def check(atlas_dir: Path, study: dict[str, Any]) -> str:
    """`verified, attested`, `verified, fingerprint not protected here`, or `unverified: <why>`; nothing stored."""
    from . import live
    from .project import fw_dir, load_config
    zp = Path(study.get("zip") or "")
    if not zp.is_file():
        return f"{UNVERIFIED}: the zip is absent ({zp})"
    if sha256_file(zp) != study.get("zip_sha256"):
        return f"{UNVERIFIED}: the zip at {zp} is not the one recorded (SHA-256 differs)"
    s = live.settings(atlas_dir)
    key = s.get("core_public_key")
    if not key:
        return f"{UNVERIFIED}: no Core public key: set [live] core_public_key in atlas.toml"
    try:
        cwd = fw_dir(atlas_dir, load_config(atlas_dir))
    except FileNotFoundError:
        cwd = Path(atlas_dir)
    try:
        p = subprocess.run([s["api"], "--json", "verify", str(zp), "--public-key", str(key)], capture_output=True,
                           text=True, timeout=VERIFY_TIMEOUT_S, cwd=cwd)
    except FileNotFoundError:
        return f"{UNVERIFIED}: {s['api']} not found"
    except subprocess.TimeoutExpired:
        return f"{UNVERIFIED}: embarch-api verify gave no answer in {VERIFY_TIMEOUT_S:.0f} s"
    try:
        out = json.loads(p.stdout)
    except ValueError:
        tail = (p.stderr or p.stdout).strip().splitlines()[-1:]
        return f"{UNVERIFIED}: embarch-api verify exited {p.returncode}: {' '.join(tail)}"
    if not out.get("success"):
        return f"{UNVERIFIED}: {out.get('error') or _failed(out)}"
    return VERIFIED_ATTESTED if out.get("attested") and container_mode() else VERIFIED_UNPROTECTED
