"""Shared plumbing: paths, hashing, JSON Lines, stable writes."""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any, Iterable, Iterator


def _git_abs(cwd: Path, *args: str) -> Path | None:
    r = subprocess.run(["git", "-C", str(cwd), "rev-parse", "--path-format=absolute", *args],
                       capture_output=True, text=True)
    return Path(r.stdout.strip()).resolve() if r.returncode == 0 and r.stdout.strip() else None


def main_clone_atlas(start: Path | None = None) -> Path | None:
    """The main clone's `embarch/atlas`, when `start` is in a linked worktree of it and that folder exists."""
    here = start or Path.cwd()
    common = _git_abs(here, "--git-common-dir")
    top = _git_abs(here, "--show-toplevel")
    if common is None or top is None or common.name != ".git" or common.parent == top:
        return None
    cand = common.parent / "embarch" / "atlas"
    return cand if cand.is_dir() else None


def real_ad(ad: Path) -> Path:
    v = Path(ad) / "view.json"
    if v.is_file():
        return Path(json.loads(v.read_text(encoding="utf-8"))["atlas_dir"])
    return Path(ad)


def atlas_dir(explicit: str | None = None, start: Path | None = None) -> Path:
    """`explicit`, else `<git toplevel>/embarch/atlas`; when that folder is missing (a linked worktree does not
    carry the git-excluded atlas) and the main clone sharing the git common dir has one, the main clone's."""
    if explicit:
        return Path(explicit).resolve()
    top = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], cwd=start or Path.cwd(),
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    own = Path(top) / "embarch" / "atlas"
    if not own.is_dir():
        return main_clone_atlas(start) or own
    return own


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_json(path: Path, data: Any) -> None:
    """Byte-stable JSON: sorted keys, 2-space indent, trailing newline."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


class OwnedFileError(ValueError):
    pass


def read_owned_json(path: Path, kind: type = dict) -> Any:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise OwnedFileError(f"{path}: not valid JSON at line {e.lineno}, column {e.colno} ({e.msg}); "
                             f"fix the file by hand, nothing was written") from None
    except OSError as e:
        raise OwnedFileError(f"{path}: cannot be read ({e.strerror})") from None
    if not isinstance(data, kind):
        raise OwnedFileError(f"{path}: holds a {type(data).__name__}, not a JSON {kind.__name__}; fix the file by hand")
    return data


def write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")


def read_jsonl_lines(path: Path) -> Iterator[tuple[int, str, Any]]:
    """(1-based line number, the line as read without its newline, parsed value) for every non-blank line."""
    with open(path, encoding="utf-8", newline="") as f:
        for n, line in enumerate(f, 1):
            text = line.rstrip("\r\n")
            if text.strip():
                try:
                    yield n, text, json.loads(text)
                except json.JSONDecodeError as e:
                    raise ValueError(f"{path}:{n}: {e}") from e


def read_jsonl_numbered(path: Path) -> Iterator[tuple[int, Any]]:
    """(1-based line number, parsed value) for every non-blank line."""
    for n, _, v in read_jsonl_lines(path):
        yield n, v


def read_jsonl(path: Path) -> Iterator[dict]:
    for _, v in read_jsonl_numbered(path):
        yield v


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")


def count_tokens(text: str) -> int | None:
    """o200k_base count as a proxy (real Claude counts run ~1.4x). None if tiktoken is absent."""
    try:
        import tiktoken
    except ImportError:
        return None
    return len(tiktoken.get_encoding("o200k_base").encode(text))


def verb_group(sub, groups: dict, name: str, help: str):
    """Nested verbs shared by several modules (`doc prep`, `doc check`, `mcu svd`...).

    The first module to ask creates the group; later ones reuse it.
    """
    if name not in groups:
        p = sub.add_parser(name, help=help)
        groups[name] = p.add_subparsers(dest=f"{name}_verb", required=True)
    return groups[name]


def _manifest_docs(manifest_path: Path) -> list | None | bool:
    """The manifest's document list; False when there is no readable manifest, None when it holds no list."""
    if not manifest_path.is_file():
        return False
    try:
        data = read_json(manifest_path)
    except (OSError, ValueError):
        return False
    docs = data.get("documents") if isinstance(data, dict) else None
    return docs if isinstance(docs, list) else None


def source_files(manifest_path: Path) -> dict[str, str] | None:
    """file -> sha256 of every document in the manifest; None without a readable document list."""
    docs = _manifest_docs(manifest_path)
    if not isinstance(docs, list):
        return None
    return {str(d.get("file") or d.get("path") or ""): str(d.get("sha256") or "") for d in docs}


def sources_fingerprint(manifest_path: Path) -> str | None:
    """What an atlas depends on in the manifest: each document's name and content hash.

    Not the manifest file's bytes: a newer inventory tool that adds a field must not make
    every atlas stale when no document changed."""
    docs = _manifest_docs(manifest_path)
    if docs is False:
        return None
    if docs is None:
        return sha256_file(manifest_path)
    pairs = sorted((str(d.get("file") or d.get("path") or ""), str(d.get("sha256") or "")) for d in docs)
    return sha256_text("\n".join(f"{f}\t{h}" for f, h in pairs))


# ---------------------------------------------------------------- an atlas with no build

# What a target that states it has no Zephyr board yet (`no_board = true`) lacks, and what it keeps in a
# reduced form. One list: `MAP.md`, `status` and DESIGN.md's principle 6 all read it, so they cannot drift.
NO_BUILD_ABSENT = [
    ("build/", "the west build's artifacts (edt.pickle, .config, compile_commands.json, zephyr.elf, zephyr.dts)"),
    ("kconfig.json", "every Kconfig symbol: `config` has nothing to read"),
    ("dt.json, in_use.json", "the devicetree and the peripherals in use: `dt_node` has nothing to read"),
    ("codecheck.json, codecheck.md", "driver register constants vs the datasheet: no driver sources are built"),
    ("limits.json", "DT limit properties vs the datasheet: no devicetree"),
    ("the RM worklist (`worklist.json`)", "the reference-manual chapters in use come from the peripherals in use"),
    ("`footprint` and `stacks`", "they read the ELF"),
    ("`code` and `states`", "they read the sources compile_commands.json lists"),
]
NO_BUILD_DEGRADED = [
    ("pins.json, pins.md, pin_slice.txt",
     "the schematic side stands (package pin, net, far end, datasheet pin record); the DT use and driver columns are empty"),
    ("checks.md, mismatches.json",
     "the checks that read only the netlists, the BOM and the distillations run; every check that needs a devicetree, "
     "an ELF or driver sources is listed under Not run, never counted as passed"),
    ("MAP.md", "no peripherals-in-use or RM-chapter lines; the boards, parts and documents are as in any atlas"),
    ("graph.json", "the schematic, interface and document layers stand; the code layers are empty and `code_note` says why"),
    ("`register`", "the datasheet and SVD answer is whole; the Firmware references section is absent"),
    ("the second-look queue", "ranks the facts the join reads from the schematic and the datasheets; nothing from the DT"),
]
NO_BOARD_WHY = ("the target has no Zephyr board yet (`no_board = true` in atlas.toml), so there was no west build")


def no_build(stamp: dict | None) -> str | None:
    """Why this atlas has no build (its stamp says `build.built: false`), or None for an atlas that was built."""
    b = (stamp or {}).get("build")
    if isinstance(b, dict) and b.get("built") is False:
        return str(b.get("reason") or NO_BOARD_WHY)
    return None


def no_board_answer(what: str | None = None) -> str:
    """The sentence a query that needs a build answers with on an atlas that has none."""
    return (f"This target has no Zephyr board yet, so there is no build to read"
            f"{' ' + what if what else ''}. Its atlas holds the schematic and datasheet side only; when the target gains a "
            "board, set `board` in atlas.toml, drop `no_board`, and `build` supersedes this atlas.")


def board_phrase(stamp: dict) -> str:
    """"Zephyr board `X`", or the no-board wording for an atlas that has no build."""
    return "no Zephyr board yet (no build)" if no_build(stamp) else f"Zephyr board `{stamp.get('board')}`"
