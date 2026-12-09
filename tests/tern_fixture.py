from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

TAGS = ("v4.3.0", "v4.4.2", "v4.5.0")
EPOCH = 1767225600

STUB_WEST = r'''#!{python}
import json, os, sys
from pathlib import Path
here = Path(__file__).resolve().parent
conf = json.loads((here / "stub_west.json").read_text())
argv = sys.argv[1:]
zbase = None
while argv and argv[0] in ("-z", "--zephyr-base"):
    zbase = argv[1]
    argv = argv[2:]
if not argv:
    sys.exit(2)
if conf.get("ignore_z"):
    zbase = None
cmd = argv[0]
top = Path(conf["topdir"])
if cmd == "list":
    fmt = argv[argv.index("-f") + 1] if "-f" in argv else "{name}"
    names = [x for i, x in enumerate(argv[1:], 1) if x != "-f" and argv[i - 1] != "-f"]
    for p in conf["projects"]:
        if names and p["name"] not in names:
            continue
        ap = top / p["path"]
        print(fmt.format(name=p["name"], path=p["path"], revision=p.get("revision", "main"), sha=p.get("sha", "N/A"),
                         abspath=str(ap), cloned="cloned" if (ap / ".git").exists() else "not-cloned",
                         url=p.get("url", "https://example.invalid/" + p["name"])))
elif cmd == "config":
    key = argv[-1]
    val = conf.get("config", {}).get(key)
    if val is None:
        sys.exit(1)
    print(val)
elif cmd == "topdir":
    print(top)
elif cmd == "build":
    rec = {"argv": sys.argv[1:], "cwd": os.getcwd(), "env": {k: v for k, v in os.environ.items()
                                                            if k.startswith(("ZEPHYR", "WEST", "GIT_"))}}
    with open(here / "stub_west_calls.jsonl", "a") as f:
        f.write(json.dumps(rec) + "\n")
    if conf.get("fail"):
        print("stub build failed")
        sys.exit(1)
    d = Path(argv[argv.index("-d") + 1]); s = Path(argv[argv.index("-s") + 1])
    mods = next(x for x in argv if x.startswith("-DZEPHYR_MODULES=")).split("=", 1)[1].split(";")
    fwmod = next((m for m in mods if (Path(m) / "boards").is_dir()), str(s))
    def workspace_of(start):
        cur = Path(os.path.abspath(start))
        while True:
            if (cur / ".west").is_dir():
                return cur
            if cur.parent == cur:
                return None
            cur = cur.parent
    found = workspace_of(s) or (workspace_of(zbase) if zbase else None)
    if found is None:
        print("FATAL ERROR: Could not find a west workspace in this or any parent directory")
        sys.exit(1)
    top = found
    wscfg = (found / ".west" / "config").read_text() if (found / ".west" / "config").is_file() else ""
    import re as _re
    mb = _re.search(r"^base = (\S+)", wscfg, _re.M)
    zb = Path(zbase) if zbase else found / (mb.group(1) if mb else "zephyr")
    edit = conf.get("edit_during_build")
    if edit:
        Path(edit[0]).write_text(edit[1])
    z = d / "zephyr"
    (z / "kconfig").mkdir(parents=True, exist_ok=True)
    board = fwmod + "/boards/tern/tern2_main"
    (d / "build_info.yml").write_text(
        "cmake:\n  application:\n    source-dir: '%s'\n  board:\n    name: 'tern2_main'\n    path:\n     - '%s'\n"
        "  zephyr:\n    zephyr-base: '%s'\n    version: '%s'\nwest:\n  topdir: '%s'\n"
        % (s, board, zb, conf.get("zephyr_version", "4.5.0"), top))
    (d / "zephyr_modules.txt").write_text("".join('"%s":"%s":"%s"\n' % (Path(m).name, m, m) for m in mods))
    tus = [{"directory": str(d), "file": str(s / "src" / "main.c"), "command": "cc -I%s/include -c main.c" % zb},
           {"directory": str(d), "file": str(zb / "kernel" / "sched.c"), "command": "cc -c sched.c"}]
    hal = next((m for m in mods if Path(m).name == "tern"), None)
    if hal:
        tus.append({"directory": str(d), "file": hal + "/src/hal_adc.c", "command": "cc -c hal_adc.c"})
    for extra in conf.get("extra_tus", []):
        tus.append({"directory": str(d), "file": extra, "command": "cc -c x.c"})
    (d / "compile_commands.json").write_text(json.dumps(tus))
    for f in ("edt.pickle", ".config", "zephyr.elf", "zephyr.dts"):
        (z / f).write_text(f)
    dts_in = [board + "/tern2_main.dts", str(zb / "dts" / "tern" / "tern.dtsi")] + conf.get("extra_dts", [])
    (z / "zephyr.dts.d").write_text("zephyr.dts.pre: " + " ".join(dts_in) + "\n")
    (z / "kconfig" / "sources.txt").write_text("\n".join([str(zb / "Kconfig"), fwmod + "/zephyr/Kconfig"]
                                                         + conf.get("extra_kconfig", [])) + "\n")
    bindings = [str(zb / "dts" / "bindings" / "adc" / "tern,saadc.yaml")] + conf.get("extra_bindings", [])
    (z / "edt_bindings.txt").write_text("\n".join(bindings) + "\n")
    (d / "CMakeCache.txt").write_text("CMAKE_NM:FILEPATH=/opt/tc/bin/nm\nZEPHYR_BASE:PATH=%s\n" % zb)
    headers = conf.get("headers", [str(zb / "include" / "zephyr" / "kernel.h")])
    write_ninja_deps(d / ".ninja_deps", {"CMakeFiles/app.dir/src/main.c.obj": headers})
else:
    sys.exit(2)
'''

NINJA_DEPS_WRITER = r'''
import struct
def write_ninja_deps(path, deps):
    out = bytearray(b"# ninjadeps\n") + struct.pack("<i", 4)
    ids = {}
    def pid(p):
        if p not in ids:
            raw = p.encode()
            pad = (4 - len(raw) % 4) % 4
            body = raw + b"\0" * pad + struct.pack("<I", ~len(ids) & 0xFFFFFFFF)
            out.extend(struct.pack("<I", len(body)) + body)
            ids[p] = len(ids)
        return ids[p]
    for o, ins in deps.items():
        oi = pid(o)
        ii = [pid(i) for i in ins]
        body = struct.pack("<i", oi) + struct.pack("<Q", 0) + struct.pack("<%di" % len(ii), *ii)
        out.extend(struct.pack("<I", len(body) | 0x80000000) + body)
    Path(path).write_bytes(bytes(out))
'''


def git_env(i: int = 0) -> dict:
    when = f"{EPOCH + i * 3600} +0000"
    return {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            "GIT_AUTHOR_NAME": "Tern Dev", "GIT_AUTHOR_EMAIL": "dev@tern.invalid", "GIT_COMMITTER_NAME": "Tern Dev",
            "GIT_COMMITTER_EMAIL": "dev@tern.invalid", "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when,
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


class Clock:
    def __init__(self) -> None:
        self.i = 0

    def tick(self) -> dict:
        self.i += 1
        return git_env(self.i)


def git(repo: Path, *argv: str, env: dict | None = None, input: bytes | None = None) -> str:
    r = subprocess.run(["git", "-C", str(repo), *argv], capture_output=True, env=env or git_env(), input=input)
    if r.returncode:
        raise RuntimeError(f"git {' '.join(argv)}: {r.stderr.decode()}")
    return r.stdout.decode().strip()


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        if text is None:
            if p.exists():
                p.unlink()
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def init(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-q", "-b", "main")


def commit(repo: Path, clock: Clock, msg: str, files: dict[str, str] | None = None, force: tuple[str, ...] = ()) -> str:
    if files:
        write(repo, files)
    git(repo, "add", "-A")
    for f in force:
        git(repo, "add", "-f", f)
    git(repo, "commit", "-q", "--allow-empty", "-m", msg, env=clock.tick())
    return git(repo, "rev-parse", "HEAD")


def binding(version: str) -> str:
    head = "description: Tern SAADC\ncompatible: \"tern,saadc\"\ninclude: base.yaml\nproperties:\n"
    if version == "v4.5.0":
        return (head + "  zephyr,resolution:\n    type: int\n    required: true\n"
                "child-binding:\n  description: a channel\n  properties:\n    vref-settle-us:\n      type: int\n")
    deprecated = "    deprecated: true\n" if version == "v4.4.2" else ""
    return head + "  vref-settle-us:\n    type: int\n" + deprecated + "  zephyr,resolution:\n    type: int\n"


def zephyr_files(tag: str, hal_sha: str, cmsis_sha: str) -> dict[str, str]:
    major, minor, patch = tag[1:].split(".")
    return {
        "VERSION": f"VERSION_MAJOR = {major}\nVERSION_MINOR = {minor}\nPATCHLEVEL = {patch}\nVERSION_TWEAK = 0\nEXTRAVERSION =\n",
        "SDK_VERSION": "1.0.1\n" if tag != "v4.3.0" else "0.17.4\n",
        "west.yml": ("manifest:\n  remotes:\n    - name: upstream\n      url-base: https://example.invalid/zephyrproject-rtos\n"
                     "  defaults:\n    remote: upstream\n  projects:\n"
                     f"    - name: hal_tern\n      path: modules/hal/tern\n      revision: {hal_sha}\n"
                     f"    - name: cmsis_6\n      path: modules/lib/cmsis_6\n      revision: {cmsis_sha}\n"),
        "CMakeLists.txt": f"project(zephyr)\nset(TERN_TAG {tag})\n",
        "Kconfig": "mainmenu \"Zephyr\"\n",
        ".gitignore": "*.swo\nbuild/\n",
        "kernel/sched.c": f"int z_sched_{tag[1:].replace('.', '_')}(void) {{ return 0; }}\n",
        "drivers/adc/adc_tern.c": "int adc_tern_read(int ch) {\n\treturn ch;\n}\n",
        "dts/bindings/adc/tern,saadc.yaml": binding(tag),
        "subsys/logging/Kconfig.swo": "config LOG_SWO\n\tbool\n",
        "samples/hello_world/CMakeLists.txt": "project(hello_world)\n",
        "samples/hello_world/src/main.c": "int main(void) { return 0; }\n",
        "scripts/dts/python-devicetree/src/devicetree/edtlib.py": f"EDTLIB = '{tag}'\n",
        "dts/tern/tern.dtsi": "/ {\n\tadc: adc@40007000 {\n\t\tcompatible = \"tern,saadc\";\n\t\treg = <0x40007000 0x1000>;\n\t};\n};\n",
        "dts/bindings/base/base.yaml": "properties:\n  compatible:\n    type: string-array\n  reg:\n    type: array\n  status:\n    type: string\n",
    }


ADC_SETTLE = """diff --git a/drivers/adc/adc_tern.c b/drivers/adc/adc_tern.c
--- a/drivers/adc/adc_tern.c
+++ b/drivers/adc/adc_tern.c
@@ -1,3 +1,4 @@
 int adc_tern_read(int ch) {
+\tch += 1;
 \treturn ch;
 }
"""

UART_FIX = """diff --git a/kernel/sched.c b/kernel/sched.c
--- a/kernel/sched.c
+++ b/kernel/sched.c
@@ -1 +1,2 @@
 int z_sched_4_4_2(void) { return 0; }
+int z_sched_fix(void) { return 1; }
"""


def west_sha256(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").replace("\r", "\n").encode()).hexdigest()


def patches_yml(entries: list[tuple[str, str, str]]) -> str:
    out = "patches:\n"
    for path, text, kind in entries:
        out += (f"  - path: {path}\n    sha256sum: \"{west_sha256(text) if kind != 'bad' else '0' * 64}\"\n"
                f"    module: zephyr\n    apply-command: git apply\n")
        out += ("    merge-status: true\n    merge-pr: https://example.invalid/pr/1\n" if kind == "backport" else
                "    merge-status: false\n    upstreamable: true\n")
    return out


def manifest_yml(tag: str, proto_sha: str) -> str:
    return ("manifest:\n  remotes:\n    - name: upstream\n      url-base: https://example.invalid/zephyrproject-rtos\n"
            "    - name: tern\n      url-base: https://example.invalid/tern\n"
            "  projects:\n"
            f"    - name: zephyr\n      remote: upstream\n      revision: {tag}\n      import: true\n"
            f"    - name: tern-proto\n      remote: tern\n      revision: {proto_sha}\n      path: tern-proto\n"
            "  self:\n    path: tern-fw\n")


@dataclass
class Tern:
    root: Path
    top: Path
    fw: Path
    zephyr: Path
    hal: Path
    cmsis: Path
    proto: Path
    west: Path
    tags: dict[str, str] = field(default_factory=dict)
    fw_commits: list[str] = field(default_factory=list)
    hal_shas: list[str] = field(default_factory=list)
    cmsis_sha: str = ""
    proto_sha: str = ""
    bad_hash: str = ""

    def stub(self, **over) -> None:
        conf = self.stub_conf()
        conf.update(over)
        (self.west.parent / "stub_west.json").write_text(json.dumps(conf))

    def stub_conf(self) -> dict:
        p = self.west.parent / "stub_west.json"
        return json.loads(p.read_text()) if p.is_file() else {}

    def calls(self) -> list[dict]:
        p = self.west.parent / "stub_west_calls.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.is_file() else []

    def checkout(self, repo: Path, rev: str) -> None:
        git(repo, "checkout", "-q", "--detach", rev)

    def cfg(self) -> dict:
        return {"target": "main", "fw": str(self.fw), "west_topdir": str(self.top), "west": str(self.west),
                "sources": "hw", "board": "tern2_main", "app": "app", "schematic_boards": [], "extra_args": [],
                "mcu": {"part": "NRF52840", "svd": None, "ref": None}, "boards": {}, "from_toml": False}


def make(root: Path) -> Tern:
    clock = Clock()
    top = root / "ws"
    hal, cmsis, proto, zephyr, fw = (top / "modules" / "hal" / "tern", top / "modules" / "lib" / "cmsis_6",
                                     top / "tern-proto", top / "zephyr", top / "tern-fw")
    init(hal)
    h1 = commit(hal, clock, "hal one", {"zephyr/module.yml": "name: hal_tern\nbuild:\n  cmake: .\n",
                                         "src/hal_adc.c": "int hal_adc(void) { return 1; }\n", "include/hal.h": "#define HAL 1\n"})
    h2 = commit(hal, clock, "hal two", {"src/hal_adc.c": "int hal_adc(void) { return 2; }\n"})
    init(cmsis)
    c1 = commit(cmsis, clock, "cmsis", {"zephyr/module.yml": "name: cmsis_6\nbuild:\n  cmake: .\n",
                                        "Include/core.h": "#define CORE 6\n"})
    init(proto)
    p1 = commit(proto, clock, "proto", {"zephyr/module.yml": "name: tern_proto\nbuild:\n  cmake: .\n",
                                        "src/proto.c": "int proto(void) { return 0; }\n"})
    init(zephyr)
    tags = {}
    for i, tag in enumerate(TAGS):
        files = zephyr_files(tag, h1 if i < 2 else h2, c1)
        sha = commit(zephyr, clock, f"release {tag}", files, force=("subsys/logging/Kconfig.swo",) if i == 0 else ())
        git(zephyr, "tag", tag, env=clock.tick())
        tags[tag] = sha
    init(fw)
    base = {"zephyr/module.yml": "name: tern_fw\nbuild:\n  settings:\n    board_root: .\n    dts_root: .\n",
            "zephyr/Kconfig": "config TERN\n\tbool\n",
            "boards/tern/tern2_main/board.yml": "board:\n  name: tern2_main\n  vendor: tern\n",
            "boards/tern/tern2_main/tern2_main.dts": "/dts-v1/;\n&adc { vref-settle-us = <10>; };\n",
            "app/src/main.c": "int main(void) { return 0; }\n", "app/CMakeLists.txt": "project(app)\n"}
    commits = [commit(fw, clock, "pin v4.3.0", {**base, "west.yml": manifest_yml("v4.3.0", p1)})]
    commits.append(commit(fw, clock, "pin v4.4.2", {
        "west.yml": manifest_yml("v4.4.2", p1),
        "zephyr/patches/zephyr/local/adc-settle.patch": ADC_SETTLE,
        "zephyr/patches.yml": patches_yml([("zephyr/local/adc-settle.patch", ADC_SETTLE, "local")])}))
    commits.append(commit(fw, clock, "pin v4.5.0", {"west.yml": manifest_yml("v4.5.0", p1)}))
    git(fw, "checkout", "-q", "-b", "bad-hash", commits[1])
    bad = commit(fw, clock, "a patch list with a wrong hash", {
        "zephyr/patches.yml": patches_yml([("zephyr/local/adc-settle.patch", ADC_SETTLE, "bad")])})
    git(fw, "checkout", "-q", "main")
    west = root / "bin" / "west"
    west.parent.mkdir(parents=True, exist_ok=True)
    west.write_text(STUB_WEST.replace("{python}", sys.executable).replace(
        "if cmd == \"list\":", NINJA_DEPS_WRITER + "\nif cmd == \"list\":", 1))
    west.chmod(west.stat().st_mode | stat.S_IEXEC)
    t = Tern(root=root, top=top, fw=fw, zephyr=zephyr, hal=hal, cmsis=cmsis, proto=proto, west=west, tags=tags,
             fw_commits=commits, hal_shas=[h1, h2], cmsis_sha=c1, proto_sha=p1, bad_hash=bad)
    (top / ".west").mkdir(parents=True, exist_ok=True)
    (top / ".west" / "config").write_text("[manifest]\npath = tern-fw\nfile = west.yml\n\n[zephyr]\nbase = zephyr\n")
    t.stub(topdir=str(top), config={"manifest.path": "tern-fw", "manifest.file": "west.yml", "zephyr.base": "zephyr"},
           projects=[{"name": "manifest", "path": "tern-fw", "revision": "HEAD"},
                     {"name": "zephyr", "path": "zephyr", "revision": TAGS[-1]},
                     {"name": "tern-proto", "path": "tern-proto", "revision": p1},
                     {"name": "hal_tern", "path": "modules/hal/tern", "revision": h2},
                     {"name": "cmsis_6", "path": "modules/lib/cmsis_6", "revision": c1}])
    t.checkout(zephyr, TAGS[-1])
    t.checkout(hal, h2)
    return t


def git_listing(repo: Path) -> list[tuple[str, int, int, str]]:
    out = []
    gd = repo / ".git"
    for p in sorted(gd.rglob("*")):
        if p.is_file() and not p.is_symlink():
            st = p.stat()
            out.append((str(p.relative_to(gd)), st.st_size, st.st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest()))
    return out


def separate_manifest_yml(tag: str, proto_sha: str) -> str:
    return ("manifest:\n  remotes:\n    - name: upstream\n      url-base: https://example.invalid/zephyrproject-rtos\n"
            "    - name: tern\n      url-base: https://example.invalid/tern\n"
            "  projects:\n"
            f"    - name: zephyr\n      remote: upstream\n      revision: {tag}\n      import: true\n"
            f"    - name: tern-proto\n      remote: tern\n      revision: {proto_sha}\n      path: tern-proto\n"
            "    - name: tern-fw\n      remote: tern\n      revision: main\n      path: tern-fw\n"
            "  self:\n    path: tern-manifest\n")


@dataclass
class Separate:
    t: Tern
    manifest: Path
    m_commits: list[str]
    f_commits: list[str]


def make_separate(root: Path) -> Separate:
    t = make(root)
    clock = Clock()
    clock.i = 100
    mrepo = t.top / "tern-manifest"
    init(mrepo)
    patch_files = {"zephyr/patches/zephyr/local/adc-settle.patch": ADC_SETTLE,
                   "zephyr/patches.yml": patches_yml([("zephyr/local/adc-settle.patch", ADC_SETTLE, "local")])}
    m1 = commit(mrepo, clock, "pin v4.4.2", {"west.yml": separate_manifest_yml("v4.4.2", t.proto_sha), **patch_files})
    f1 = commit(t.fw, clock, "firmware on v4.4.2", {"app/src/main.c": "int main(void) { return 4; }\n"})
    m2 = commit(mrepo, clock, "pin v4.5.0", {"west.yml": separate_manifest_yml("v4.5.0", t.proto_sha)})
    f2 = commit(t.fw, clock, "firmware on v4.5.0", {"app/src/main.c": "int main(void) { return 5; }\n"})
    (t.top / ".west" / "config").write_text("[manifest]\npath = tern-manifest\nfile = west.yml\n\n[zephyr]\nbase = zephyr\n")
    conf = t.stub_conf()
    conf["config"]["manifest.path"] = "tern-manifest"
    conf["projects"] = [{"name": "manifest", "path": "tern-manifest", "revision": "HEAD"},
                        {"name": "tern-fw", "path": "tern-fw", "revision": "main"}] + [
        p for p in conf["projects"] if p["name"] not in ("manifest",)]
    t.stub(**conf)
    return Separate(t=t, manifest=mrepo, m_commits=[m1, m2], f_commits=[f1, f2])
