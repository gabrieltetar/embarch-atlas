import json
import os
import subprocess
from pathlib import Path

GIT_ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid"}
MAP = "# PL-1 pocket pH logger: hardware atlas\n\nlog flash on SPI1; chip select PA4\n"
DTS_A = "/ { flash0: flash@0 { compatible = \"jedec,spi-nor\"; cs = <&gpioa 4 0>; }; };\n"
DTS_B = DTS_A.replace("gpioa 4", "gpioa 5")


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=GIT_ENV).stdout


def make_project(base: Path) -> dict:
    ws = base / "ws"
    fw = ws / "fw"
    (fw / "boards" / "pl1").mkdir(parents=True)
    (fw / "src").mkdir()
    (ws / "zephyr" / "drivers").mkdir(parents=True)
    (ws / "zephyr" / "drivers" / "spi_nor.c").write_text("int spi_nor_init(void) { return 0; }\n")
    git(fw, "init", "-q", "-b", "main")
    (fw / "boards" / "pl1" / "pl1.dts").write_text(DTS_A)
    (fw / "src" / "main.c").write_text("int main(void) { return 0; }\n")
    (fw / "CLAUDE.md").write_text("# PL-1 firmware\n")
    git(fw, "add", "-A")
    git(fw, "commit", "-q", "-m", "a")
    pinned = git(fw, "rev-parse", "HEAD").strip()
    (fw / "boards" / "pl1" / "pl1.dts").write_text(DTS_B)
    git(fw, "commit", "-q", "-am", "b")
    (fw / ".git" / "info" / "exclude").write_text("embarch\nCLAUDE.local.md\n")
    (fw / "CLAUDE.local.md").write_text("@embarch/atlas/MAP.md\n")
    git(fw, "worktree", "add", "-q", "-b", "feature", str(ws / "fw-feature"))
    hw = fw / "embarch" / "hardware"
    hw.mkdir(parents=True)
    (hw / "pl1-main.pdf").write_text("%PDF-1.4 fake schematic\n")
    atlas = fw / "embarch" / "atlas"
    aid = f"pl1@{pinned[:12]}"
    at = atlas / "atlases" / aid
    (at / "build" / "zephyr").mkdir(parents=True)
    (atlas / "atlas.toml").write_text(
        f'[project]\nfw = "{fw}"\nwest_topdir = "{ws}"\nsources = "embarch/hardware"\n\n[mcu]\npart = "STM32WB55"\n')
    (at / "atlas.json").write_text(json.dumps({"id": aid, "commit": pinned}))
    (at / "MAP.md").write_text(MAP)
    (at / "build" / "zephyr" / ".config").write_text("CONFIG_SPI=y\n# CONFIG_PM_DEVICE is not set\n")
    (at / "build" / "zephyr" / "zephyr.dts").write_text(DTS_A)
    (at / "build" / "compile_commands.json").write_text("[]\n")
    (atlas / "current.json").write_text(json.dumps({"commit": pinned, "matches": []}))
    ev = base / "eval"
    ev.mkdir()
    (ev / "golden.jsonl").write_text('{"id": "secret"}\n')
    cfg = base / "cfg"
    (cfg / "projects" / "old").mkdir(parents=True)
    (cfg / "projects" / "old" / "t.jsonl").write_text("transcript\n")
    (cfg / "CLAUDE.md").write_text("owner memory\n")
    return {"base": base, "ws": ws, "fw": fw, "atlas": atlas, "atlas_id": aid, "pinned": pinned,
            "sibling": ws / "fw-feature", "hw": hw, "eval": ev, "cfg": cfg, "results": base / "results"}
