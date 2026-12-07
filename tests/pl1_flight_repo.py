from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

SOURCE = Path(__file__).resolve().parent / "fixtures" / "pl1" / "fw" / "fw"
IDENT = {"GIT_AUTHOR_NAME": "PL-1 Dev", "GIT_AUTHOR_EMAIL": "dev@pl1.invalid",
         "GIT_COMMITTER_NAME": "PL-1 Dev", "GIT_COMMITTER_EMAIL": "dev@pl1.invalid"}
DTS_INPUTS = ["apps/pl1/boards/pl1.overlay", "boards/pl1/pl1.dts"]
ATLAS_DATE = "2026-11-20"

KCONFIG = """mainmenu "PL-1"

config APP_LOG_PERIOD_S
\tint "Seconds between two pH readings"
\tdefault 10

source "Kconfig.zephyr"
"""

KCONFIG_SYNC = KCONFIG.replace('source "Kconfig.zephyr"', """config APP_LOG_SYNC
\tbool "Send the stored log to the phone app"
\tdefault n
\tdepends on BT

source "Kconfig.zephyr\"""")

CMAKE = """cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(pl1)

target_sources(app PRIVATE src/main.c src/ph_logger.c src/power_mgr.c src/pl1_sm.c src/ble_svc.c)
"""

CMAKE_SYNC = CMAKE + "target_sources_ifdef(CONFIG_APP_LOG_SYNC app PRIVATE src/log_sync.c)\n"
CMAKE_CBOR = CMAKE_SYNC + "target_sources_ifdef(CONFIG_APP_LOG_SYNC app PRIVATE src/log_cbor.c)\n"

PRJ = "CONFIG_BT=y\nCONFIG_FLASH=y\nCONFIG_SPI_NOR=y\n"

OVERLAY = """&i2c1 {
\tstatus = "disabled";

\ttemp_sensor: tmp116@48 {
\t\tcompatible = "ti,tmp116";
\t\treg = <0x48>;
\t\tstatus = "disabled";
\t};
};
"""

OVERLAY_TEMP = OVERLAY.replace('status = "disabled"', 'status = "okay"')

BOARD_DTS = """/dts-v1/;

/ {
\tmodel = "PL-1 pocket pH logger";
};
"""

LOGSTORE_H = """#ifndef LOGSTORE_H_
#define LOGSTORE_H_

#include <pl1.h>

int logstore_read(long offset, struct ph_reading *out);

#endif
"""

BLE_SVC_H = """#ifndef BLE_SVC_H_
#define BLE_SVC_H_

#include <zephyr/bluetooth/gatt.h>

void ble_svc_start(void);
int ble_svc_notify(const void *data, uint16_t len);

#endif
"""

LOG_SYNC_C = """#include <zephyr/kernel.h>
#include "logstore.h"
#include "ble_svc.h"

static long sync_offset;

static void log_sync_main(void *a, void *b, void *c)
{
\tstruct ph_reading r;

\tfor (;;) {
\t\twhile (logstore_read(sync_offset, &r) == 0) {
\t\t\t(void)ble_svc_notify(&r, sizeof(r));
\t\t\tsync_offset += (long)sizeof(r);
\t\t}
\t\tk_sleep(K_SECONDS(5));
\t}
}

K_THREAD_DEFINE(log_sync, 1024, log_sync_main, NULL, NULL, NULL, 7, 0, 0);
#if 0
K_WORK_DEFINE(log_sync_retry, NULL);
#endif
"""

LOG_SYNC_C_OLD = """#include <zephyr/kernel.h>
#include "logstore.h"

static void log_sync_main(void *a, void *b, void *c)
{
\tk_sleep(K_FOREVER);
}

K_THREAD_DEFINE(log_sync, 1024, log_sync_main, NULL, NULL, NULL, 7, 0, 0);
"""

LOG_CBOR_C = """#include <stdint.h>
#include "logstore.h"

int log_cbor_encode(const struct ph_reading *r, uint8_t *out, int len)
{
\treturn len > 8 ? 8 : -1;
}
"""

SYNC_TEST_C = """#include <zephyr/ztest.h>
#include "logstore.h"

ZTEST(log_sync, test_reads_back)
{
\tzassert_true(1);
}
"""

SYNC_TESTCASE = "tests:\n  pl1.log_sync:\n    platform_allow: native_sim\n"

USB_MSC_C = """#include <zephyr/kernel.h>

int usb_msc_start(void)
{
\treturn 0;
}
"""


def _git(repo: Path, *args: str, env: dict | None = None, inp: str | None = None) -> str:
    full = {**os.environ, **IDENT, **(env or {}), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=full,
                          input=inp).stdout.strip()


class Repo:
    def __init__(self, path: Path):
        self.path = path

    def commit(self, parent: str | None, files: dict[str, str | None], message: str, date: str) -> str:
        if parent:
            _git(self.path, "read-tree", "--reset", "-u", parent)
        for rel, text in files.items():
            p = self.path / rel
            if text is None:
                if p.exists():
                    p.unlink()
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        _git(self.path, "add", "-A")
        tree = _git(self.path, "write-tree")
        stamp = f"{date}T12:00:00+00:00"
        args = ["commit-tree", tree, "-m", message] + (["-p", parent] if parent else [])
        return _git(self.path, *args, env={"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp})

    def ref(self, name: str, sha: str) -> None:
        _git(self.path, "update-ref", name if name.startswith("refs/") else f"refs/heads/{name}", sha)

    def show(self, sha: str, rel: str) -> str:
        return _git(self.path, "show", f"{sha}:{rel}")


def _base_files() -> dict[str, str]:
    out = {}
    for p in sorted(SOURCE.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(SOURCE))] = p.read_text()
    out.update({"apps/pl1/Kconfig": KCONFIG, "apps/pl1/CMakeLists.txt": CMAKE, "apps/pl1/prj.conf": PRJ,
                "apps/pl1/boards/pl1.overlay": OVERLAY, "boards/pl1/pl1.dts": BOARD_DTS,
                "lib/logstore/logstore.h": LOGSTORE_H, "apps/pl1/src/ble_svc.h": BLE_SVC_H,
                "README.md": "PL-1 pocket pH logger firmware.\n"})
    return out


def make(fw: Path) -> dict[str, str]:
    fw.mkdir(parents=True, exist_ok=True)
    _git(fw, "init", "-q", "-b", "scratch")
    (fw / ".git" / "info").mkdir(parents=True, exist_ok=True)
    (fw / ".git" / "info" / "exclude").write_text("embarch/\n")
    r = Repo(fw)
    root = r.commit(None, _base_files(), "Import the PL-1 firmware", "2026-06-20")
    ble = r.show(root, "apps/pl1/src/ble_svc.c")
    adc = r.show(root, "drivers/adc_afe/adc_afe.c")
    c = r.commit(root, {"apps/pl1/prj.conf": PRJ + "CONFIG_LOG=y\n"}, "Turn the log on", ATLAS_DATE)
    usb = r.commit(root, {"apps/pl1/src/usb_msc.c": USB_MSC_C}, "Start a USB mass-storage class", "2026-07-03")
    settle = adc + "\nint adc_afe_settle_us(void)\n{\n\treturn 200;\n}\n"
    fix = r.commit(c, {"drivers/adc_afe/adc_afe.c": settle}, "Wait for the AFE to settle", "2026-11-22")
    m1 = r.commit(c, {"drivers/adc_afe/adc_afe.c": settle}, "Wait for the AFE to settle (#12)", "2026-11-23")
    m2 = r.commit(m1, {"README.md": "PL-1 pocket pH logger firmware.\n\nBuild with west.\n"}, "Say how to build", "2026-11-24")
    charger = r.show(root, "drivers/charger/charger.c") + "\nint charger_limit_ma(void)\n{\n\treturn 150;\n}\n"
    m3 = r.commit(m2, {"drivers/charger/charger.c": charger}, "Cap the charge current", "2026-11-26")
    backup = r.commit(c, {"apps/pl1/src/log_sync.c": LOG_SYNC_C_OLD}, "WIP log sync", "2026-11-27")
    s1 = r.commit(c, {"apps/pl1/src/log_sync.c": LOG_SYNC_C, "apps/pl1/Kconfig": KCONFIG_SYNC,
                      "apps/pl1/CMakeLists.txt": CMAKE_SYNC}, "Send the stored log over BLE", "2026-11-28")
    notify = ble + "\nint ble_svc_notify(const void *data, uint16_t len)\n{\n\treturn bt_gatt_notify(NULL, NULL, data, len);\n}\n"
    s2 = r.commit(s1, {"apps/pl1/src/ble_svc.c": notify, "tests/log_sync/src/main.c": SYNC_TEST_C,
                       "tests/log_sync/testcase.yaml": SYNC_TESTCASE}, "Notify from the BLE service", "2026-11-30")
    cbor = r.commit(s2, {"apps/pl1/src/log_cbor.c": LOG_CBOR_C, "apps/pl1/CMakeLists.txt": CMAKE_CBOR},
                    "Encode the log as CBOR", "2026-12-01")
    temp = r.commit(c, {"apps/pl1/boards/pl1.overlay": OVERLAY_TEMP}, "Enable the temperature sensor", "2026-11-25")
    refs = {"main": m3, "feature/log-sync": s2, "feature/log-sync-cbor": cbor, "feature/temp-comp-v2": temp,
            "backup/log-sync-pre-rebase": backup, "feature/usb-msc": usb, "fix/adc-settle": fix}
    for name, sha in refs.items():
        r.ref(name, sha)
    r.ref("refs/remotes/origin/main", m3)
    r.ref("refs/remotes/origin/feature/log-sync", s2)
    _git(fw, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(fw, "read-tree", "--reset", "-u", m3)
    _git(fw, "update-ref", "-d", "refs/heads/scratch")
    return {"C": c, "root": root, **refs}


def rebase_log_sync(fw: Path, onto: str) -> str:
    r = Repo(fw)
    old = _git(fw, "rev-parse", "feature/log-sync")
    files = {p: r.show(old, p) for p in ("apps/pl1/src/log_sync.c", "apps/pl1/Kconfig", "apps/pl1/CMakeLists.txt",
                                          "apps/pl1/src/ble_svc.c")}
    new = r.commit(onto, files, "Send the stored log over BLE", "2026-12-02")
    r.ref("feature/log-sync", new)
    return new


def delete_ref(fw: Path, name: str) -> None:
    _git(fw, "update-ref", "-d", name if name.startswith("refs/") else f"refs/heads/{name}")


def stamp_atlas(atlas: Path, commit: str) -> None:
    import json
    st = json.loads((atlas / "atlas.json").read_text())
    st["commit"] = commit
    st.setdefault("build", {})["from_worktree"] = {"dts_inputs_in_worktree": DTS_INPUTS}
    st["app"] = "apps/pl1"
    (atlas / "atlas.json").write_text(json.dumps(st, indent=1) + "\n")


def link_log_sync_to_storage(ad: Path) -> None:
    import json
    p = ad / "features.json"
    doc = json.loads(p.read_text())
    for f in doc["features"]:
        if f["id"] == "feat:log-storage":
            f["modules"].append({"id": "code:fw:apps/pl1/src/log_sync.c", "prov": "engineer-declared",
                                 "basis": "planned on feature/log-sync", "cite": None})
    p.write_text(json.dumps(doc, indent=1) + "\n")


def clean(fw: Path) -> None:
    shutil.rmtree(fw / ".git", ignore_errors=True)


def flight_atlas(tmp: Path, state: str = "B", link: bool = True):
    from test_hearth import hearth
    ad, atlas, g = hearth(tmp, state=state)
    shas = make(tmp / "fw")
    stamp_atlas(atlas, shas["C"])
    if link:
        link_log_sync_to_storage(ad)
    return ad, atlas, g, shas
