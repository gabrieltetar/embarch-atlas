from __future__ import annotations

import glob
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_ATLAS_REL = "embarch/atlas"
BUILD_PINNED = "build-pinned"
NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
GLOB_CHARS = re.compile(r"[*?\[]")
KEYS = {"name", "binding", "family", "fw", "commit", "docs", "build", "ro", "hide", "atlas_rel"}
BUILD_KEYS = {"src", "as"}


class SampleError(ValueError):
    pass


@dataclass
class Output:
    src: str
    dest: str | None = None


@dataclass
class Sample:
    name: str
    binding: str
    family: str
    fw: Path
    ref: str
    commit: str
    docs: list[Path] = field(default_factory=list)
    build: list[Output] = field(default_factory=list)
    ro: list[Path] = field(default_factory=list)
    hide: list[Path] = field(default_factory=list)
    atlas_rel: str = DEFAULT_ATLAS_REL

    def outputs(self) -> tuple[list[tuple[Path, str]], list[str]]:
        return resolve_outputs(self)


def _path(v, base: Path | None = None) -> Path:
    p = Path(os.path.expanduser(str(v)))
    return p if p.is_absolute() or base is None else base / p


def _git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def resolve_commit(fw: Path, ref: str) -> str:
    r = subprocess.run(["git", "-C", str(fw), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                       capture_output=True, text=True, env=_git_env())
    if r.returncode or not r.stdout.strip():
        raise SampleError(f"[sample] commit {ref!r} is not a commit of {fw}")
    return r.stdout.strip()


def _strings(raw: dict, key: str) -> list[str]:
    v = raw.get(key, [])
    if isinstance(v, str) or not isinstance(v, list) or not all(isinstance(x, str) and x for x in v):
        raise SampleError(f"[sample] {key} is a list of paths")
    return v


def load(raw: dict) -> Sample:
    unknown = sorted(set(raw) - KEYS)
    if unknown:
        raise SampleError(f"[sample] has no key {', '.join(unknown)}")
    for key in ("name", "binding", "fw", "commit"):
        if not isinstance(raw.get(key), str) or not raw[key]:
            raise SampleError(f"[sample] lacks {key}")
    for key in ("binding", "family"):
        if key in raw and not NAME.match(str(raw[key])):
            raise SampleError(f"[sample] {key} {raw[key]!r} is lower-case words joined by hyphens")
    fw = _path(raw["fw"])
    if not (fw / ".git").exists():
        raise SampleError(f"[sample] fw {fw} is not a git repository")
    builds = []
    for i, b in enumerate(raw.get("build", [])):
        if not isinstance(b, dict) or not isinstance(b.get("src"), str) or not b["src"]:
            raise SampleError(f"[sample] build entry {i + 1} has no src")
        extra = sorted(set(b) - BUILD_KEYS)
        if extra:
            raise SampleError(f"[sample] build entry {i + 1} has no key {', '.join(extra)}")
        builds.append(Output(b["src"], b.get("as")))
    rel = str(raw.get("atlas_rel") or DEFAULT_ATLAS_REL).strip("/")
    return Sample(name=raw["name"], binding=raw["binding"], family=str(raw.get("family") or raw["binding"]), fw=fw,
                  ref=raw["commit"], commit=resolve_commit(fw, raw["commit"]),
                  docs=[_path(d, fw) for d in _strings(raw, "docs")], build=builds,
                  ro=[_path(d) for d in _strings(raw, "ro")], hide=[_path(d) for d in _strings(raw, "hide")],
                  atlas_rel=rel)


def is_under(path: Path | str, root: Path | str) -> bool:
    p, r = os.path.normpath(str(path)), os.path.normpath(str(root))
    return p == r or p.startswith(r.rstrip("/") + "/")


def _dest_problem(dest: str, atlas_rel: str) -> str | None:
    p = Path(dest)
    if p.is_absolute() or ".." in p.parts or not p.parts:
        return "is not a path inside the repository"
    if p.parts[0] == ".git":
        return "is inside .git"
    if is_under(dest, atlas_rel):
        return f"is inside {atlas_rel}, which the no-component arm hides"
    return None


def default_dest(match: Path, fw: Path, atlas_rel: str) -> str:
    if is_under(match, fw) and not is_under(match, fw / atlas_rel):
        return os.path.relpath(match, fw)
    return f"{BUILD_PINNED}/{match.name}"


def resolve_outputs(s: Sample) -> tuple[list[tuple[Path, str]], list[str]]:
    out: list[tuple[Path, str]] = []
    problems: list[str] = []
    seen: dict[str, str] = {}
    for b in s.build:
        pattern = str(_path(b.src, s.fw))
        matches = sorted(Path(m) for m in glob.glob(pattern, recursive=True)) if GLOB_CHARS.search(pattern) else (
            [Path(pattern)] if Path(pattern).exists() else [])
        if not matches:
            problems.append(f"build output {b.src} matches nothing")
            continue
        if b.dest and len(matches) > 1:
            problems.append(f"build output {b.src} matches {len(matches)} paths but names one destination, {b.dest}")
            continue
        for m in matches:
            dest = os.path.normpath(b.dest) if b.dest else default_dest(m, s.fw, s.atlas_rel)
            why = _dest_problem(dest, s.atlas_rel)
            if why:
                problems.append(f"build output {m} lands at {dest}, which {why}")
                continue
            if dest in seen:
                problems.append(f"build outputs {seen[dest]} and {m} both land at {dest}")
                continue
            seen[dest] = str(m)
            out.append((m, dest))
    return out, problems


def outputs_line(outputs: list[tuple[Path, str]]) -> str:
    if not outputs:
        return "- No build output of that commit."
    shown = ", ".join(f"`{dest}/`" if src.is_dir() else f"`{dest}`" for src, dest in outputs)
    return f"- The build outputs of that commit: {shown}."
