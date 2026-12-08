from __future__ import annotations

import bisect
import collections
import re
import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any

from . import flowread
from .common import read_json, write_json

SCHEMA = 1
MAX_BY = 4
MAX_SHARED_BLOCKS = 4
MAX_STEPS = 6
MAX_WALK = 20000
MAX_HOLDER = 512
TYPED_HOW = "the debug information types its local `api`"

THREAD_CREATE = {"z_impl_k_thread_create", "k_thread_create", "z_setup_new_thread"}
WORKQ_START = {"k_work_queue_start"}
SUBMIT = {"k_work_submit", "k_work_submit_to_queue", "z_work_submit_to_queue", "k_work_schedule", "k_work_reschedule",
          "k_work_schedule_for_queue", "k_work_reschedule_for_queue", "k_delayed_work_submit_to_queue"}
WORK_INIT = {"k_work_init", "k_work_init_delayable"}
TIMER_START = {"z_impl_k_timer_start", "k_timer_start"}
TIMER_INIT = {"k_timer_init"}
SYS_QUEUE = {"k_work_submit", "k_work_schedule", "k_work_reschedule"}
BINDING = {"z_impl_device_get_binding", "device_get_binding"}
SMF_RUN = {"smf_run_state"}

OBJ_TYPES = {"k_msgq": "msgq", "k_sem": "sem", "k_queue": "queue", "k_fifo": "fifo", "k_lifo": "lifo",
             "k_event": "event", "k_pipe": "pipe", "k_mutex": "mutex", "k_work": "work", "k_work_delayable": "work",
             "k_timer": "timer", "zbus_channel": "chan", "k_mbox": "mbox", "k_condvar": "condvar"}
OBJ_SECTIONS = {"k_msgq_area": "msgq", "k_sem_area": "sem", "k_queue_area": "queue", "k_fifo_area": "fifo",
                "k_lifo_area": "lifo", "k_event_area": "event", "k_pipe_area": "pipe", "k_mutex_area": "mutex",
                "k_timer_area": "timer", "zbus_channel_area": "chan", "k_mbox_area": "mbox",
                "k_condvar_area": "condvar"}
WRITE = {
    "msgq": {"z_impl_k_msgq_put", "k_msgq_put", "z_impl_k_msgq_put_front"},
    "queue": {"z_impl_k_queue_append", "z_impl_k_queue_prepend", "k_queue_append", "k_queue_prepend",
              "k_queue_insert", "z_impl_k_queue_alloc_append", "z_impl_k_queue_alloc_prepend", "k_queue_append_list"},
    "sem": {"z_impl_k_sem_give", "k_sem_give"},
    "event": {"z_impl_k_event_post", "z_impl_k_event_set", "z_impl_k_event_set_masked", "k_event_post", "k_event_set"},
    "pipe": {"z_impl_k_pipe_put", "z_impl_k_pipe_write", "k_pipe_put", "k_pipe_write"},
    "chan": {"zbus_chan_pub", "zbus_chan_notify", "zbus_chan_finish"},
    "mbox": {"k_mbox_put", "k_mbox_async_put"},
    "condvar": {"z_impl_k_condvar_signal", "z_impl_k_condvar_broadcast"},
}
READ = {
    "msgq": {"z_impl_k_msgq_get", "k_msgq_get", "z_impl_k_msgq_peek", "z_impl_k_msgq_peek_at"},
    "queue": {"z_impl_k_queue_get", "k_queue_get", "z_impl_k_queue_peek_head", "z_impl_k_queue_peek_tail"},
    "sem": {"z_impl_k_sem_take", "k_sem_take"},
    "event": {"z_impl_k_event_wait", "z_impl_k_event_wait_all", "k_event_wait", "k_event_wait_all"},
    "pipe": {"z_impl_k_pipe_get", "z_impl_k_pipe_read", "k_pipe_get", "k_pipe_read"},
    "chan": {"zbus_chan_read", "zbus_chan_claim", "zbus_sub_wait", "zbus_sub_wait_msg"},
    "mbox": {"k_mbox_get"},
    "condvar": {"z_impl_k_condvar_wait"},
}
WRITE["fifo"] = WRITE["lifo"] = WRITE["queue"]
READ["fifo"] = READ["lifo"] = READ["queue"]
GATE_VERBS = {"start", "stop", "enable", "disable", "resume", "suspend", "begin", "end", "on", "off", "run", "halt",
              "pause", "arm", "trigger"}
RATE_PROP_RE = re.compile(r"[-_](hz|khz|mhz|ms|us|ns|sec|seconds|s)$", re.I)
RATE_SYM_RE = re.compile(r"(PERIOD|RATE|INTERVAL|FREQ)\w*_(HZ|KHZ|MS|US|SEC|S)$|_(HZ|KHZ)$")
UNIT = {"hz": "Hz", "khz": "kHz", "mhz": "MHz", "ms": "ms", "us": "us", "ns": "ns", "sec": "s", "seconds": "s", "s": "s"}
PRIO_KCONFIG = {"main": "MAIN_THREAD_PRIORITY", "sysworkq": "SYSTEM_WORKQUEUE_PRIORITY", "idle": None}
ROOT_CLASS = {"thread": "product", "isr": "product", "callback": "product", "state": "product", "shell": "bench",
              "init": "init"}
DEFERRED = {"submit", "timer", "create", "ref"}
CLOCK_READS = {
    **{n: ("system-timer", "the kernel uptime") for n in ("k_uptime_get", "k_uptime_get_32", "k_uptime_ticks", "z_impl_k_uptime_ticks",
                                                          "sys_clock_tick_get", "sys_clock_tick_get_32", "k_uptime_delta")},
    **{n: ("system-timer", "the kernel cycle counter") for n in ("k_cycle_get_32", "k_cycle_get_64", "sys_clock_cycle_get_32",
                                                                 "sys_clock_cycle_get_64", "arch_k_cycle_get_32", "arch_k_cycle_get_64")},
    **{n: ("grtc", "the GRTC counter, read directly") for n in ("z_nrf_grtc_timer_read", "nrfx_grtc_syscounter_get")},
    **{n: ("rtc", "the RTC counter, read directly") for n in ("z_nrf_rtc_timer_read", "nrfx_rtc_counter_get")},
    "sensor_clock_get_cycles": ("sensor-clock", "the sensor subsystem's clock"),
}
COUNTER_APIS = ("api:counter_driver_api",)
CLASS_ORDER = ("product", "bench-only", "init-only", "possible", "self-driven", "start-not-traced", "unreached")
WALK_CLASS = {"product": "product", "bench": "bench-only", "init": "init-only", "possible": "possible"}
CLAIM_RANK = {"product": 0, "bench": 1, "init": 2, "possible": 3}
REACH_WORDS = {"product": "reached from a product entry", "bench-only": "reached from shell commands only",
               "init-only": "reached from init only", "possible": "possibly reached (only a bounded call or a held address leads to it)",
               "self-driven": "a driver run by its own entries", "start-not-traced": "waits on something the image shows no writer for",
               "unreached": "no entry point reaches it"}


def reach_words(cls: str | None) -> str:
    return REACH_WORDS.get(cls or "", cls or "")
DISPLAY_RANK = {"product": 0, "possible": 1, "start-not-traced": 2, "bench-only": 3, "init-only": 4, "self-driven": 5, "unreached": 6}
INFRA_MODULE = re.compile(r"^code:zephyr:(subsys/logging|lib/os/(printk|cbprintf\w*|assert|fdtable)|lib/libc|lib/utils/(hex|utf8)"
                          r"|drivers/timer|kernel/(fatal|timeout))(/|$)")
INFRA_FN = re.compile(r"^(z_log_|log_|z_impl_z_log|printk$|vprintk$|z_shell_fprintf|shell_v?fprintf|shell_print|shell_error|shell_warn"
                      r"|shell_info|shell_hexdump|z_cbprintf|cbv?printf|assert_post_action|__assert|z_fatal|k_panic|k_oops|sys_clock_"
                      r"|z_impl_k_uptime|k_uptime_|k_cycle_get|arch_k_cycle_get|mem(cpy|set|move|cmp|chr)$"
                      r"|str(len|nlen|cmp|ncmp|cpy|ncpy|chr|rchr|str|tol|toul|casecmp)$|v?sn?printf$)")
PERIOD_WORD = re.compile(r"period|rate|interval|poll", re.I)
NOT_PERIOD = re.compile(r"debounce|delay|timeout|startup|settle|residency|switching", re.I)
SHORT_NAME_MAX = 24
REPORTS = re.compile(r"^(input_report|sensor_|k_event_post|k_sem_give|z_impl_k_sem_give|k_msgq_put|z_impl_k_msgq_put|k_work_submit"
                     r"|k_fifo_put|zbus_chan_pub|gpio_pin_set|z_impl_gpio_pin_set|gpio_port_set)")
INIT_LEVELS = ("PRE_KERNEL_1", "PRE_KERNEL_2", "POST_KERNEL", "APPLICATION", "SMP")
TRIGGER = {"thread": "⟳", "isr": "⚡", "work": "✉", "timer": "⏱", "callback": "☎", "state": "⚑", "shell": "⌨",
           "init": "⏻"}


def path(atlas: Path) -> Path:
    return Path(atlas) / "flow.json"


def read(atlas: Path | None) -> dict | None:
    if not atlas or not path(atlas).is_file():
        return None
    try:
        return read_json(path(atlas))
    except (OSError, ValueError):
        return None


def slug(s: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return out or "x"


class Dumps:
    def __init__(self, nm: str, disasm: str, info_lines, image: flowread.Image, shell: dict | None):
        self.nm = nm
        self.disasm = disasm
        self.info_lines = info_lines
        self.image = image
        self.shell = shell or {}

    @classmethod
    def from_dir(cls, d: Path) -> "Dumps":
        import json
        d = Path(d)
        info = d / "info.txt.gz" if (d / "info.txt.gz").is_file() else d / "info.txt"
        shell = json.loads((d / "shell.json").read_text(encoding="utf-8")) if (d / "shell.json").is_file() else None
        return cls((d / "symbols.txt").read_text(encoding="utf-8"), (d / "disasm.txt").read_text(encoding="utf-8"),
                   flowread.open_text(info), flowread.Image.from_dump(json.loads((d / "rodata.json").read_text())), shell)


def _tool(stamp: dict, key: str, fallback: str) -> str | None:
    from .graph import _tool as gtool
    return gtool(stamp, key, fallback)


def dumps_for(atlas: Path, stamp: dict) -> tuple[Dumps | None, str | None]:
    elf = Path(atlas) / "build" / "zephyr.elf"
    if not elf.is_file():
        return None, "no ELF in the atlas's build dir"
    nm = _tool(stamp, "CMAKE_NM", "arm-zephyr-eabi-nm")
    od = _tool(stamp, "CMAKE_OBJDUMP", "arm-zephyr-eabi-objdump")
    re_ = None
    if od:
        cand = Path(od).with_name(Path(od).name.replace("objdump", "readelf"))
        re_ = str(cand) if cand.is_file() else None
    re_ = re_ or shutil.which("readelf") or shutil.which("arm-zephyr-eabi-readelf")
    if not nm or not od or not re_:
        return None, "no nm, objdump or readelf"
    nm_text = subprocess.run([nm, "-l", "--defined-only", "-S", str(elf)], capture_output=True, text=True).stdout
    od_text = subprocess.run([od, "-d", "--no-show-raw-insn", str(elf)], capture_output=True, text=True).stdout
    proc = subprocess.run([re_, "--debug-dump=info", str(elf)], capture_output=True, text=True, errors="replace")
    shell = read_json(Path(atlas) / "shell.json") if (Path(atlas) / "shell.json").is_file() else None
    if shell is None:
        from . import shellcmds
        try:
            shell = shellcmds.inventory(elf)
        except (OSError, ValueError, struct.error):
            shell = None
    return Dumps(nm_text, od_text, proc.stdout.splitlines(), flowread.Image.from_elf(elf), shell), None


class Fw:
    def __init__(self, d: Dumps, roots, names: dict[str, str]):
        from .graph import module_of, parse_nm
        self.image = d.image
        self.dw = flowread.Dwarf.parse(d.info_lines)
        self.dis = flowread.parse_disasm(d.disasm)
        self.shell = d.shell
        self.funcs: dict[int, dict] = {}
        self.data: dict[int, dict] = {}
        self.by_name: dict[str, list[int]] = collections.defaultdict(list)
        self.data_by_name: dict[str, list[int]] = collections.defaultdict(list)
        self.mod_meta: dict[str, dict] = {}
        for s in parse_nm(d.nm):
            where = roots.split(s["file"]) if s["file"] else None
            mod = module_of(where[0], where[1], names) if where else None
            if mod:
                self.mod_meta.setdefault(mod["id"], mod)
            rec = {"name": s["name"], "addr": s["addr"] & ~1, "size": s["size"], "file": s["file"], "line": s["line"],
                   "where": where, "module": mod["id"] if mod else None}
            if s["type"] in "TtWw":
                if rec["addr"] not in self.funcs or (s["size"] and not self.funcs[rec["addr"]]["size"]):
                    self.funcs[rec["addr"]] = rec
                if rec["addr"] not in self.by_name[s["name"]]:
                    self.by_name[s["name"]].append(rec["addr"])
            elif s["type"] in "DdRrBbVvGgSs":
                rec["addr"] = s["addr"]
                if s["addr"] not in self.data or (s["size"] and not self.data[s["addr"]]["size"]):
                    self.data[s["addr"]] = rec
                self.data_by_name[s["name"]].append(s["addr"])
        self._fstarts = sorted(self.funcs)
        self._dstarts = sorted(a for a, r in self.data.items() if r["size"])
        self.calls: dict[int, list[int]] = {}
        self.call_sites: dict[int, list[tuple[int, int]]] = {}
        self.refs_fn: dict[int, list[int]] = {}
        self.refs_data: dict[int, list[int]] = {}
        self.words: dict[int, list[int]] = {}
        self.indirect: dict[int, int] = {}
        for addr, body in self.dis.items():
            f = self.fn_at(addr)
            if f is None:
                continue
            calls = []
            for t in body["calls"]:
                g = self.fn_at(t)
                if g is not None and g != f and g not in calls:
                    calls.append(g)
            for pc, t in body["sites"]:
                g = self.fn_at(t)
                if g is not None and g != f:
                    self.call_sites.setdefault(f, []).append((pc, g))
            fref, dref = [], []
            for w in body["words"]:
                if (w & ~1) in self.funcs and (w & ~1) != f and (w & ~1) and self.funcs[w & ~1]["size"]:
                    if (w & ~1) not in calls and (w & ~1) not in fref:
                        fref.append(w & ~1)
                    continue
                o = self.data_at(w)
                if o is not None and o not in dref:
                    dref.append(o)
            self.calls.setdefault(f, []).extend(c for c in calls if c not in self.calls.get(f, []))
            self.refs_fn.setdefault(f, []).extend(fref)
            self.refs_data.setdefault(f, []).extend(dref)
            self.words.setdefault(f, []).extend(body["words"])
            self.indirect[f] = self.indirect.get(f, 0) + body["indirect"]

    def fn_at(self, pc: int | None) -> int | None:
        if pc is None:
            return None
        pc &= ~1
        i = bisect.bisect_right(self._fstarts, pc) - 1
        if i < 0:
            return None
        start = self._fstarts[i]
        return start if pc < start + max(self.funcs[start]["size"], 2) else None

    def data_at(self, v: int | None) -> int | None:
        if v is None:
            return None
        if v in self.data:
            return v
        i = bisect.bisect_right(self._dstarts, v) - 1
        if i < 0:
            return None
        start = self._dstarts[i]
        return start if v < start + self.data[start]["size"] else None

    def fname(self, f: int | None) -> str | None:
        return self.funcs[f]["name"] if f in self.funcs else None

    def fmod(self, f: int | None) -> str | None:
        return self.funcs[f]["module"] if f in self.funcs else None

    def fn_named(self, name: str, file_hint: str | None = None) -> int | None:
        cands = self.by_name.get(name) or []
        if len(cands) > 1 and file_hint:
            hit = [a for a in cands if self.funcs[a]["file"] and self.funcs[a]["file"].endswith(file_hint)]
            if len(hit) == 1:
                return hit[0]
        return cands[0] if cands else None

    def calls_named(self, f: int, names: set[str]) -> bool:
        return any(self.fname(c) in names for c in self.calls.get(f, []))

    def fn_ptr(self, v: int | None) -> int | None:
        if not v:
            return None
        return (v & ~1) if (v & ~1) in self.funcs else None

    def dtype(self, addr: int) -> int | None:
        rec = self.data.get(addr)
        return self.dw.type_at(addr, rec["name"] if rec else None)

    def where(self, f: int | None) -> dict | None:
        r = self.funcs.get(f) if f is not None else None
        if not r or not r["where"]:
            return None
        return {"root": r["where"][0], "path": r["where"][1], "line": r["line"]}

    def dwhere(self, a: int | None) -> dict | None:
        r = self.data.get(a) if a is not None else None
        if not r or not r["where"]:
            return None
        return {"root": r["where"][0], "path": r["where"][1], "line": r["line"]}

    def module_of_data(self, a: int | None) -> str | None:
        r = self.data.get(a) if a is not None else None
        return r["module"] if r else None


def _member(fw: Fw, struct: str, path: str, default: int | None) -> int | None:
    o = fw.dw.member_offset(struct, path)
    return o if o is not None else default


def _fref(fw: Fw, f: int | None) -> list | None:
    if f is None:
        return None
    return [fw.fmod(f), fw.fname(f)]


def _data_in(fw: Fw, lo_sym: str, hi_sym: str) -> list[int]:
    lo = (fw.data_by_name.get(lo_sym) or [None])[0]
    hi = (fw.data_by_name.get(hi_sym) or [None])[0]
    if lo is None or hi is None:
        return []
    return sorted(a for a, r in fw.data.items() if lo <= a < hi and r["size"])


def _typed(fw: Fw, names: set[str], sections: set[str] = frozenset()) -> list[tuple[int, str, int | None]]:
    out = []
    for a, r in sorted(fw.data.items()):
        if not r["size"]:
            continue
        tp = fw.dtype(a)
        sn = fw.dw.struct_name(tp)
        el, n = fw.dw.array(tp)
        if sn in names:
            out.append((a, sn, None))
        elif el is not None and fw.dw.struct_name(el) in names:
            out.append((a, fw.dw.struct_name(el), n))
        elif fw.image.section_at(a) in sections:
            out.append((a, fw.image.section_at(a), None))
    return out


def devices(fw: Fw, dt: dict) -> dict[int, dict]:
    nodes = (dt or {}).get("nodes") or {}
    by_ord = {n.get("ordinal"): (p, n) for p, n in nodes.items() if n.get("ordinal") is not None}
    off_cfg = _member(fw, "device", "config", fw.image.p)
    off_api = _member(fw, "device", "api", 2 * fw.image.p)
    off_init = fw.dw.member_offset("device", "ops.init")
    out = {}
    for a, r in sorted(fw.data.items()):
        m = re.fullmatch(r"__device_dts_ord_(\d+)", r["name"])
        if not m:
            continue
        ordn = int(m[1])
        p, n = by_ord.get(ordn, (None, {}))
        label = ((n.get("labels") or [None])[0]) if n else None
        name = fw.image.cstr(fw.image.ptr(a))
        api_ptr = fw.image.ptr(a + off_api)
        api_sym = fw.data_at(api_ptr) if api_ptr else None
        init_fn = fw.fn_ptr(fw.image.ptr(a + off_init)) if off_init is not None else None
        out[a] = {"addr": a, "ordinal": ordn, "node": p, "dt": f"dt:{label}" if label else (f"dt:{p}" if p else f"dev:{ordn}"),
                  "name": name, "config": fw.image.ptr(a + off_cfg), "api": api_ptr, "api_sym": api_sym, "init": init_fn,
                  "symbol": r["name"]}
    return out


def apis(fw: Fw, devs: dict[int, dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for a, d in devs.items():
        api = d["api_sym"]
        if api is None:
            continue
        tp = fw.dtype(api)
        tname = fw.dw.struct_name(tp)
        sec = fw.image.section_at(api) or ""
        if not tname and sec.endswith("_driver_api_area"):
            tname = sec[:-len("_area")]
        if not tname:
            continue
        rec = out.setdefault(tname, {"id": f"api:{tname}", "type": tname,
                                     "class": re.sub(r"(_driver)?_api$", "", tname), "slots": [], "devices": []})
        slots = [(nm, o) for nm, o, t in fw.dw.members(fw.dw.structs.get(tname) or fw.dw.strip(tp)) if fw.dw.is_fn_ptr(t)]
        if not slots:
            size = fw.data[api]["size"]
            slots = [(f"slot{o}", o) for o in range(0, size, fw.image.p)]
        if not rec["slots"]:
            rec["slots"] = [{"name": nm, "offset": o} for nm, o in slots]
        impl, impl_addr = {}, {}
        for nm, o in slots:
            f = fw.fn_ptr(fw.image.ptr(d["api"] + o))
            if f is not None:
                impl[nm] = [fw.fmod(f), fw.fname(f)]
                impl_addr[nm] = f
        mods = collections.Counter(v[0] for v in impl.values() if v[0])
        d["driver"] = mods.most_common(1)[0][0] if mods else fw.fmod(d["init"])
        d["api_type"] = tname
        d["impl"] = impl
        d["impl_addr"] = impl_addr
        rec["devices"].append({"dt": d["dt"], "device": d["name"], "driver": d["driver"], "impl": impl})
    for d in devs.values():
        d.setdefault("driver", fw.fmod(d["init"]))
        d.setdefault("api_type", None)
        d.setdefault("impl", {})
        d.setdefault("impl_addr", {})
    return out


def _api_prefixes(api_types: dict[str, dict]) -> list[tuple[str, str]]:
    return sorted(((r["class"] + "_", t) for t, r in api_types.items()), key=lambda x: -len(x[0]))


def wrappers(fw: Fw, api_types: dict[str, dict], index=None) -> dict[int, tuple[str, str, str]]:
    out: dict[int, tuple[str, str, str]] = {}
    prefixes = _api_prefixes(api_types)
    slot_names = {t: [s["name"] for s in r["slots"]] for t, r in api_types.items()}
    origins = {o for _pc, o in fw.dw.inlines}
    for off in origins:
        die = fw.dw.dies.get(off) or {}
        name = fw.dw.name(off)
        if not name:
            continue
        tname = None
        for _o, c in fw.dw.children(off):
            if c["t"] in ("variable", "formal_parameter"):
                ps = fw.dw.pointee_struct(c.get("type"))
                if ps in api_types:
                    tname = ps
                    break
        how = TYPED_HOW
        base = re.sub(r"^z_impl_", "", name)
        if tname is None:
            for pre, t in prefixes:
                if base.startswith(pre) and _slot_for(base[len(pre):], slot_names[t]):
                    tname = t
                    how = "its name"
                    break
        if tname is None:
            continue
        slot = _slot_from_source(index, name, slot_names[tname])
        if slot:
            how += "; the slot from its source"
        else:
            pre = api_types[tname]["class"] + "_"
            slot = _slot_for(base[len(pre):], slot_names[tname]) if base.startswith(pre) else None
            if slot:
                how += "; the slot from its name"
        if slot:
            out[off] = (tname, slot, how)
        del die
    return out


def _slot_for(rest: str, slots: list[str]) -> str | None:
    if rest in slots:
        return rest
    hits = [s for s in slots if rest.startswith(s + "_")]
    return max(hits, key=len) if hits else None


def _slot_from_source(index, name: str, slots: list[str]) -> str | None:
    if index is None:
        return None
    try:
        body = index.body(name)
    except Exception:
        return None
    if not body:
        return None
    hits = [s for s in re.findall(r"->\s*(\w+)\s*\(", body) if s in slots]
    return hits[-1] if len(set(hits)) == 1 else None


def _config_devices(fw: Fw, devs: dict[int, dict], dev: dict) -> list[int]:
    cfg = dev.get("config")
    sym = fw.data_at(cfg) if cfg else None
    if sym is None:
        return []
    size = fw.data[sym]["size"]
    out = []
    for o in range(0, size - fw.image.p + 1, fw.image.p):
        v = fw.image.ptr(cfg - (cfg - sym) + o)
        if v in devs and v != dev["addr"] and v not in out:
            out.append(v)
    return out


def api_calls(fw: Fw, devs: dict[int, dict], api_types: dict[str, dict], wraps: dict[int, tuple]) -> list[dict]:
    impl_devs: dict[str, list[int]] = collections.defaultdict(list)
    for a, d in devs.items():
        if d["api_type"]:
            impl_devs[d["api_type"]].append(a)
    names = {a: d["name"] for a, d in devs.items() if d.get("name")}
    mod_devs: dict[str, list[int]] = collections.defaultdict(list)
    for a, d in devs.items():
        if d.get("driver"):
            mod_devs[d["driver"]].append(a)
    sites: dict[tuple[int, str, str], dict] = {}
    for pc, origin in fw.dw.inlines:
        w = wraps.get(origin)
        f = fw.fn_at(pc) if pc else None
        if not w or f is None:
            continue
        s = sites.setdefault((f, w[0], w[1]), {"typed": set(), "named": set(), "ool": 0, "how": w[2]})
        typed = w[2].startswith(TYPED_HOW)
        (s["typed"] if typed else s["named"]).add(pc)
        if typed:
            s["how"] = w[2]
    wrapper_names = {fw.dw.name(o): w for o, w in wraps.items()}
    for f, cs in fw.call_sites.items():
        for pc, c in cs:
            w = wrapper_names.get(fw.fname(c))
            if w:
                s = sites.setdefault((f, w[0], w[1]), {"typed": set(), "named": set(), "ool": 0,
                                                       "how": w[2] + "; called out of line"})
                s["ool"] += 1
                s["named"].add(pc)
    callers: dict[int, list[tuple[int, int]]] = collections.defaultdict(list)
    for c, cs in fw.call_sites.items():
        for pc, g in cs:
            callers[g].append((c, pc))
    for _level in range(2):
        for (f, tname, slot), s in list(sites.items()):
            if fw.fmod(f) or not callers.get(f):
                continue
            for c, pc in callers[f]:
                t = sites.setdefault((c, tname, slot), {"typed": set(), "named": set(), "ool": 0,
                                                       "how": f"{s['how']}; through {fw.fname(f)}, called out of line"})
                t["named"].add(pc)
            s["moved"] = True
    for k in [k for k, s in sites.items() if s.get("moved")]:
        del sites[k]
    for s in sites.values():
        s["pcs"] = sorted(s["typed"] or s["named"])
        s["n"] = len(s["pcs"])
    out = []
    for (f, tname, slot), info in sorted(sites.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        cands = impl_devs.get(tname, [])
        held = [v for v in cands if v in fw.refs_data.get(f, [])]
        chosen, basis = None, None
        if len(held) == 1:
            chosen, basis = held, f"the device address of {devs[held[0]]['dt'][3:]} is in {fw.fname(f)}"
        elif len(held) > 1:
            chosen, basis = held, f"{fw.fname(f)} holds {len(held)} devices that implement {tname}"
        if chosen is None:
            inside: dict[int, str] = {}
            for dsym in fw.refs_data.get(f, []):
                if dsym in devs or fw.data[dsym]["size"] > MAX_HOLDER:
                    continue
                for o in range(0, fw.data[dsym]["size"] - fw.image.p + 1, fw.image.p):
                    v = fw.image.ptr(dsym + o)
                    if v in cands:
                        inside.setdefault(v, fw.data[dsym]["name"])
            if len(inside) == 1:
                v, holder = next(iter(inside.items()))
                chosen, basis = [v], f"{fw.fname(f)} holds {holder}, whose initial bytes hold the address of {devs[v]['dt'][3:]}"
        if chosen is None and fw.fmod(f):
            via_cfg = []
            for dv in mod_devs.get(fw.fmod(f), []):
                via_cfg += [v for v in _config_devices(fw, devs, devs[dv]) if v in cands and v not in via_cfg]
            if len(via_cfg) == 1:
                chosen, basis = via_cfg, (f"the ROM config of {fw.fmod(f)}'s device holds the address of "
                                          f"{devs[via_cfg[0]]['dt'][3:]}")
        if chosen is None and fw.calls_named(f, BINDING):
            strs = {fw.image.cstr(wd) for wd in fw.words.get(f, [])} - {None}
            named = [v for v in cands if names.get(v) in strs]
            if len(named) == 1:
                chosen, basis = named, f"{fw.fname(f)} looks up the device named \"{names[named[0]]}\""
        if chosen is None and len(cands) == 1:
            chosen, basis = cands, f"the only device with {tname}"
        scope = "exact" if chosen and len(chosen) == 1 else "class"
        if chosen is None:
            chosen = cands
            basis = (f"{len(cands)} devices implement {tname} and {fw.fname(f)} does not say which"
                     if cands else f"no device in the image implements {tname}")
        targets = []
        for v in chosen:
            fn = devs[v]["impl"].get(slot)
            targets.append({"dt": devs[v]["dt"], "to": fn})
        out.append({"from": _fref(fw, f), "api": f"api:{tname}", "slot": slot, "via": "api", "scope": scope,
                    "targets": targets, "sites": info["n"],
                    "basis": f"{fw.fname(f)} calls {api_types[tname]['class']}.{slot} ({info['how']}); {basis}",
                    "_f": f, "_targets": [devs[v]["impl_addr"].get(slot) for v in chosen], "_devs": chosen,
                    "_pcs": info["pcs"]})
    return out


def _thread_name(sym: str) -> str:
    n = re.sub(r"^(_k_thread_obj_|z_|k_)", "", sym)
    n = re.sub(r"(_thread_data|_threads|_thread|_data|_obj)$", "", n)
    return {"sys_work_q": "sysworkq", "main": "main", "idle": "idle"}.get(n, n) or sym


def _kval(kconfig: dict | None, sym: str | None):
    if not kconfig or not sym:
        return None
    rec = ((kconfig.get("symbols") or {}).get(sym) or {})
    v = rec.get("v")
    if v in (None, ""):
        return None
    try:
        return int(str(v), 0)
    except ValueError:
        return v


def threads(fw: Fw, kconfig: dict | None, devs: dict[int, dict] | None = None) -> list[dict]:
    out = []
    devs_of_module: dict[str, list[dict]] = collections.defaultdict(list)
    for dv in (devs or {}).values():
        if dv.get("driver"):
            devs_of_module[dv["driver"]].append(dv)
    p = fw.image.p
    offs = {k: _member(fw, "_static_thread_data", k, d) for k, d in
            (("init_thread", 0), ("init_stack", p), ("init_stack_size", 2 * p), ("init_entry", 3 * p),
             ("init_prio", 7 * p), ("init_name", 9 * p))}
    for a in _data_in(fw, "__static_thread_data_list_start", "__static_thread_data_list_end"):
        obj = fw.image.ptr(a + offs["init_thread"])
        stack = fw.data_at(fw.image.ptr(a + offs["init_stack"]))
        entry = fw.fn_ptr(fw.image.ptr(a + offs["init_entry"]))
        name = fw.image.cstr(fw.image.ptr(a + offs["init_name"])) or _thread_name(fw.data[a]["name"])
        out.append({"id": f"thr:{name}", "name": name, "entry": _fref(fw, entry), "prio": fw.image.sint(a + offs["init_prio"], 4),
                    "_created_at": None,
                    "prio_basis": "the static thread table", "stack_sym": fw.data[stack]["name"] if stack in fw.data else None,
                    "stack_bytes": fw.image.uint(a + offs["init_stack_size"], 4), "static": True, "created_in": None,
                    "object": fw.data[fw.data_at(obj)]["name"] if fw.data_at(obj) in fw.data else None,
                    "at": fw.dwhere(a), "_entry": entry})
    creators = THREAD_CREATE | WORKQ_START
    for f, cs in sorted(fw.calls.items()):
        if fw.fname(f) in creators | {"z_init_static_threads"}:
            continue
        hits = [c for c in cs if fw.fname(c) in creators]
        if not hits:
            continue
        workq = any(fw.fname(c) in WORKQ_START for c in hits)
        objs, stacks = [], []
        for d in fw.refs_data.get(f, []):
            sn = fw.dw.struct_name(fw.dtype(d))
            el, _n = fw.dw.array(fw.dtype(d))
            if sn in ("k_thread", "k_work_q") or fw.dw.struct_name(el) in ("k_thread", "k_work_q"):
                objs.append(d)
            elif "stack" in fw.data[d]["name"].lower() or fw.image.section_at(d) in ("noinit", ".noinit"):
                stacks.append(d)
        entries = list(fw.refs_fn.get(f, []))
        if workq and not entries:
            entries = [e for e in (fw.fn_named("work_queue_main"),) if e is not None]
        if not objs and not stacks:
            for c, cs2 in fw.calls.items():
                if f in cs2:
                    stacks += [x for x in fw.refs_data.get(c, []) if "stack" in fw.data[x]["name"].lower() and x not in stacks]
        if not objs and not stacks and fw.fmod(f):
            for dv in devs_of_module.get(fw.fmod(f), []):
                cfg = fw.data_at(dv.get("config")) if dv.get("config") else None
                if cfg is None:
                    continue
                for o in range(0, fw.data[cfg]["size"] - p + 1, p):
                    x = fw.data_at(fw.image.ptr(cfg + o))
                    if x is not None and "stack" in fw.data[x]["name"].lower() and x not in stacks:
                        stacks.append(x)
        units = [(o, re.sub(r"(_thread_data|_threads|_thread|_data|_q)$", "", fw.data[o]["name"])) for o in objs]
        if not objs:
            units = [(st, re.sub(r"(_stacks|_stack)(_\d+)?$", "", fw.data[st]["name"])) for st in stacks]
        for o, stem in units:
            st = [x for x in stacks if stem and stem in fw.data[x]["name"]] or (stacks if len(stacks) == 1 else [])
            en = _pick_entry(fw, entries, stem)
            name = _thread_name(fw.data[o]["name"]) if objs else stem
            name = re.sub(r"^(z_|k_)", "", name) or name
            if name in {t["name"] for t in out}:
                continue
            prio, pbasis = None, None
            ksym = PRIO_KCONFIG.get(name, "")
            cands = [ksym] if ksym else [f"{name.upper()}_THREAD_PRIORITY", f"{name.upper()}_THREAD_PRIO", f"{name.upper()}_PRIO",
                                         f"{name.upper()}_PRIORITY"]
            for k in cands:
                v = _kval(kconfig, k)
                if isinstance(v, int):
                    prio, pbasis = v, f"CONFIG_{k}, matched by name"
                    break
            out.append({"id": f"thr:{name}", "name": name, "entry": _fref(fw, en),
                        "prio": prio, "prio_basis": pbasis,
                        "stack_sym": fw.data[st[0]]["name"] if len(st) == 1 else None,
                        "stack_bytes": fw.data[st[0]]["size"] if len(st) == 1 else None, "static": False,
                        "created_in": _fref(fw, f), "object": fw.data[o]["name"] if objs else None, "workq": workq,
                        "at": fw.dwhere(o), "_entry": en, "_created_at": f})
    out.sort(key=lambda t: (t["prio"] is None, t["prio"] if t["prio"] is not None else 0, t["name"]))
    return out


ENTRY_WORDS = ("thread", "worker", "task", "loop", "main", "fn", "entry", "process", "handler")


def _pick_entry(fw: Fw, entries: list[int], stem: str) -> int | None:
    if len(entries) == 1:
        return entries[0]
    named = [e for e in entries if stem and stem.split("_")[-1] in (fw.fname(e) or "")] or list(entries)
    if len(named) == 1:
        return named[0]
    worded = [e for e in named if set((fw.fname(e) or "").lower().split("_")) & set(ENTRY_WORDS)]
    if len(worded) == 1:
        return worded[0]
    return None


def init_entries(fw: Fw, devs: dict[int, dict]) -> list[dict]:
    levels = []
    for i, lv in enumerate(INIT_LEVELS):
        a = (fw.data_by_name.get(f"__init_{lv}_start") or [None])[0]
        if a is not None:
            levels.append((a, i, lv))
    end = (fw.data_by_name.get("__init_end") or [None])[0]
    if not levels or end is None:
        return []
    levels.sort()
    p = fw.image.p
    off_dev = _member(fw, "init_entry", "dev", p)
    out = []
    rank: collections.Counter = collections.Counter()
    for a, r in sorted(fw.data.items()):
        if not (levels[0][0] <= a < end) or not r["name"].startswith("__init_") or not r["size"]:
            continue
        lv = [n for s, _i, n in levels if s <= a][-1]
        rank[lv] += 1
        fn = fw.fn_ptr(fw.image.ptr(a))
        dev = fw.image.ptr(a + off_dev)
        d = devs.get(dev)
        if fn is None and d is not None:
            fn = d.get("init")
        out.append({"symbol": r["name"], "level": lv, "order": rank[lv], "fn": fn, "device": d["dt"] if d else None})
    return out


def _state_name(prefix: str, sym: str) -> str:
    return sym[len(prefix):] or sym


def _machine_id(prefix: str, fallback: str) -> str:
    p = prefix.rstrip("_")
    toks = p.split("_")
    while toks and toks[-1].lower() in ("state", "states", "container", "obj", "def"):
        toks.pop()
    return "_".join(toks) or fallback


def machines(fw: Fw) -> list[dict]:
    st_off = fw.dw.structs.get("smf_state")
    if st_off is None:
        return []
    esz = fw.dw.size(st_off) or 3 * fw.image.p
    offs = {k: _member(fw, "smf_state", k, i * fw.image.p) for i, k in enumerate(("entry", "run", "exit"))}
    found: list[tuple[int, int, str, str, tuple, int | None, int | None]] = []
    for a, r in sorted(fw.data.items()):
        if not r["size"]:
            continue
        tp = fw.dtype(a)
        if tp is None:
            continue
        sn = fw.dw.struct_name(tp)
        el, n = fw.dw.array(tp)
        if sn == "smf_state":
            found.append((a, a, r["name"], r["name"], ("bare", r["module"]), None, None))
            continue
        if el is not None and fw.dw.struct_name(el) == "smf_state":
            for i in range(n or (r["size"] // esz)):
                found.append((a, a + i * esz, r["name"], f"{r['name']}[{i}]", ("array", r["name"]), None, None))
            continue
        inner = None
        base_type = el if el is not None else tp
        for nm, o, t in fw.dw.members(base_type):
            if fw.dw.struct_name(t) == "smf_state" and "." not in nm:
                inner = o
                break
        if inner is None:
            continue
        if el is not None:
            csz = fw.dw.size(el) or esz
            for i in range(n or (r["size"] // csz)):
                found.append((a, a + i * csz + inner, r["name"], f"{r['name']}[{i}]", ("array", r["name"]),
                              a + i * csz, base_type))
        else:
            found.append((a, a + inner, r["name"], r["name"], ("container", fw.dw.struct_name(base_type)), a, base_type))
    groups: dict[tuple, list] = collections.defaultdict(list)
    for item in found:
        groups[item[4]].append(item)
    out = []
    for key, items in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1]))):
        labels = [it[3] for it in items]
        if len(items) == 1:
            prefix = ""
        else:
            prefix = labels[0]
            for lbl in labels[1:]:
                while not lbl.startswith(prefix):
                    prefix = prefix[:-1]
        mods = collections.Counter(fw.module_of_data(it[0]) for it in items)
        mod = mods.most_common(1)[0][0]
        mid = _machine_id(prefix.split("[")[0] if "[" in prefix else prefix,
                          str(key[1]) if key[0] == "container" else Path(mod or "sm").stem)
        states = []
        for sym_addr, st_addr, sym, label, _k, cbase, ctype in items:
            fns = {k: fw.fn_ptr(fw.image.ptr(st_addr + o)) for k, o in offs.items()}
            extra = {}
            if cbase is not None:
                for nm, o, t in fw.dw.members(ctype):
                    if "." not in nm and fw.dw.is_fn_ptr(t):
                        f = fw.fn_ptr(fw.image.ptr(cbase + o))
                        if f is not None:
                            extra[nm] = f
            nm = _state_name(prefix, label) if "[" not in label else _array_state_name(fw, fns, label)
            states.append({"id": f"st:{mid}:{nm}", "name": nm, "addr": st_addr, "size": esz,
                           **{k: _fref(fw, v) for k, v in fns.items()}, "extra": {k: _fref(fw, v) for k, v in extra.items()},
                           "_fns": fns, "_extra": extra, "symbol": sym, "at": fw.dwhere(sym_addr)})
        modset = {fw.module_of_data(it[0]) for it in items} | {fw.fmod(f) for st in states for f in
                                                                 list(st["_fns"].values()) + list(st["_extra"].values()) if f}
        out.append({"id": f"sm:{mid}", "name": mid, "module": mod, "modules": sorted(m for m in modset if m),
                    "states": states, "transitions": []})
    for m in out:
        st_by = {}
        for s in m["states"]:
            st_by[s["addr"]] = s
        for s in m["states"]:
            for k, f in s["_fns"].items():
                if f is None:
                    continue
                for w in fw.words.get(f, []):
                    for a, t in st_by.items():
                        if a <= w < a + t["size"] and t is not s:
                            tr = {"from": s["id"], "to": t["id"], "basis": f"{s['name']}'s {k} function {fw.fname(f)} holds the address of {t['name']}"}
                            if tr not in m["transitions"]:
                                m["transitions"].append(tr)
        initial = []
        for f, ws in fw.words.items():
            if any(f == x for s in m["states"] for x in s["_fns"].values()):
                continue
            for a, t in st_by.items():
                if any(a <= w < a + t["size"] for w in ws) and t["id"] not in initial:
                    initial.append(t["id"])
                    m.setdefault("held_by", []).append({"state": t["id"], "fn": _fref(fw, f)})
    return out


def _array_state_name(fw: Fw, fns: dict, label: str) -> str:
    names = [fw.fname(f) for f in fns.values() if f is not None]
    if not names:
        return label.split("[")[-1].rstrip("]")
    stems = {re.sub(r"_(entry|run|exit|enter|leave)$", "", n) for n in names}
    if len(stems) == 1:
        return stems.pop()
    return label.split("[")[-1].rstrip("]")


def shell_entries(fw: Fw) -> list[dict]:
    out = []

    def walk(cmd: dict, path: str, root: str, hint: str | None):
        full = f"{path} {cmd['name']}".strip()
        hint = str(cmd.get("at") or "").rsplit(":", 1)[0] or hint
        h = cmd.get("handler")
        if h and not h.startswith("0x"):
            f = fw.fn_named(h, Path(hint).name if hint else None)
            if f is not None:
                out.append({"root": root, "command": full, "fn": f})
        for s in cmd.get("subcommands") or []:
            walk(s, full, root, hint)

    for name, cmd in sorted(((fw.shell or {}).get("commands") or {}).items()):
        walk(cmd, "", name, None)
    return out


def isr_entries(fw: Fw, devs: dict[int, dict]) -> list[dict]:
    a = (fw.data_by_name.get("_sw_isr_table") or [None])[0]
    if a is None:
        return []
    p = fw.image.p
    size = fw.data[a]["size"]
    out = []
    for i in range(size // (2 * p)):
        arg = fw.image.ptr(a + 2 * p * i)
        f = fw.fn_ptr(fw.image.ptr(a + 2 * p * i + p))
        if f is None or fw.fname(f) in ("z_irq_spurious", "z_arm_irq_spurious"):
            continue
        out.append({"irq": i, "fn": f, "device": devs[arg]["dt"] if arg in devs else None})
    return out


def table_entries(fw: Fw) -> tuple[list[dict], list[dict], dict]:
    callbacks, ifc = [], []
    p = fw.image.p
    obs = {}
    for a, sn, _n in _typed(fw, {"zbus_channel_observation"}):
        chan = fw.data_at(fw.image.ptr(a + _member(fw, "zbus_channel_observation", "chan", 0)))
        ob = fw.data_at(fw.image.ptr(a + _member(fw, "zbus_channel_observation", "obs", p)))
        if chan is not None and ob is not None:
            obs.setdefault(ob, []).append(chan)
    listeners: dict[int, list[int]] = collections.defaultdict(list)
    subscribers: dict[int, list[int]] = collections.defaultdict(list)
    for a, sn, _n in _typed(fw, {"zbus_observer"}):
        typ = fw.image.uint(a + _member(fw, "zbus_observer", "type", 0), 4)
        cb_off = _member(fw, "zbus_observer", "callback", 2 * p)
        val = fw.image.ptr(a + cb_off)
        f = fw.fn_ptr(val)
        chans = obs.get(a, [])
        if typ == 0 and f is not None:
            callbacks.append({"fn": f, "table": "zbus_observer", "detail": {"observer": fw.data[a]["name"],
                              "bus": [fw.data[c]["name"] for c in chans]}})
            for c in chans:
                listeners[c].append(f)
        else:
            q = fw.data_at(val)
            for c in chans:
                if q is not None:
                    subscribers[c].append(q)
    attr_t = fw.dw.structs.get("bt_gatt_attr")
    asz = fw.dw.size(attr_t) or (4 * p + 4)
    r_off, w_off = _member(fw, "bt_gatt_attr", "read", p), _member(fw, "bt_gatt_attr", "write", 2 * p)
    for a, sn, _n in _typed(fw, {"bt_gatt_service_static"}):
        attrs = fw.image.ptr(a + _member(fw, "bt_gatt_service_static", "attrs", 0))
        count = fw.image.uint(a + _member(fw, "bt_gatt_service_static", "attr_count", p), p) or 0
        name = fw.data[a]["name"]
        handlers = []
        for i in range(min(count, 512)):
            for op, o in (("read", r_off), ("write", w_off)):
                f = fw.fn_ptr(fw.image.ptr(attrs + i * asz + o)) if attrs else None
                if f is not None:
                    handlers.append(f)
                    callbacks.append({"fn": f, "table": "bt_gatt_attr", "detail": {"gatt": name, "attr": i, "op": op}})
        ifc.append({"id": f"ifc:gatt:{name}", "kind": "gatt", "name": name, "attrs": count,
                    "handlers": [_fref(fw, f) for f in dict.fromkeys(handlers)], "module": fw.module_of_data(a)})
    skip = {"device", "init_entry", "_static_thread_data", "k_timer", "zbus_observer", "zbus_channel",
            "zbus_channel_observation", "bt_gatt_service_static", "smf_state", "_isr_table_entry", "k_work",
            "k_work_delayable", "k_msgq", "k_sem", "k_mutex", "k_queue", "k_fifo", "k_event"}
    for a, r in sorted(fw.data.items()):
        sec = fw.image.section_at(a) or ""
        if not r["size"] or not sec.endswith("_area") or sec.endswith("_driver_api_area") or sec.startswith("shell"):
            continue
        tp = fw.dtype(a)
        sn = fw.dw.struct_name(tp)
        if not sn or sn in skip or sn.endswith("_api"):
            continue
        if any(fw.dw.struct_name(t) == "smf_state" for _n, _o, t in fw.dw.members(tp)):
            continue
        members = fw.dw.members(tp)
        blocked = [nm for nm, _o, t in members if fw.dw.struct_name(t) in skip]
        for nm, o, t in members:
            if any(nm == b or nm.startswith(b + ".") for b in blocked):
                continue
            if fw.dw.is_fn_ptr(t):
                f = fw.fn_ptr(fw.image.ptr(a + o))
                if f is not None:
                    callbacks.append({"fn": f, "table": sn, "detail": {"object": r["name"], "member": nm}})
    return callbacks, ifc, {"listeners": listeners, "subscribers": subscribers}


def objects(fw: Fw) -> list[dict]:
    out = []
    seen = set()
    for a, sn, _n in _typed(fw, set(OBJ_TYPES), set(OBJ_SECTIONS)):
        kind = OBJ_TYPES.get(sn) or OBJ_SECTIONS.get(sn)
        if not kind or a in seen:
            continue
        seen.add(a)
        r = fw.data[a]
        out.append({"id": f"obj:{kind}:{r['name']}", "kind": kind, "symbol": r["name"], "module": r["module"],
                    "at": fw.dwhere(a), "_addr": a, "_size": r["size"]})
    return out


def work_and_timers(fw: Fw, objs: list[dict]) -> tuple[list[dict], list[dict]]:
    works, timers = [], []
    p = fw.image.p
    h_off = _member(fw, "k_work", "handler", p)
    e_off = _member(fw, "k_timer", "expiry_fn", None)
    s_off = _member(fw, "k_timer", "stop_fn", None)
    for o in objs:
        a = o["_addr"]
        if o["kind"] == "work":
            f = fw.fn_ptr(fw.image.ptr(a + h_off))
            if f is not None:
                works.append({"object": o["id"], "fn": f, "static": True, "created_in": None})
        elif o["kind"] == "timer" and e_off is not None:
            for k, off in (("expiry", e_off), ("stop", s_off)):
                f = fw.fn_ptr(fw.image.ptr(a + off)) if off is not None else None
                if f is not None:
                    timers.append({"object": o["id"], "fn": f, "op": k, "static": True, "created_in": None})
    obj_at = {o["_addr"]: o for o in objs}
    have = {(w["object"], w["fn"]) for w in works} | {(t["object"], t["fn"]) for t in timers}
    for f, cs in fw.calls.items():
        names = {fw.fname(c) for c in cs}
        held = [obj_at[d] for d in fw.refs_data.get(f, []) if d in obj_at]
        for kind, inits, sink in (("work", WORK_INIT, works), ("timer", TIMER_INIT, timers)):
            if not names & inits:
                continue
            mine = [o for o in held if o["kind"] == kind]
            fns = fw.refs_fn.get(f, [])
            for o in mine:
                for h in (fns if len(mine) == 1 else []):
                    if (o["id"], h) not in have:
                        sink.append({"object": o["id"], "fn": h, "static": False, "created_in": _fref(fw, f),
                                     **({"op": "expiry"} if kind == "timer" else {})})
                        have.add((o["id"], h))
    return works, timers


def object_flows(fw: Fw, objs: list[dict], bus: dict) -> tuple[list[dict], dict[int, set], dict[int, set]]:
    writers: dict[str, list[int]] = collections.defaultdict(list)
    readers: dict[str, list[int]] = collections.defaultdict(list)
    obj_at = {o["_addr"]: o for o in objs}
    for f, ds in fw.refs_data.items():
        names = {fw.fname(c) for c in fw.calls.get(f, [])}
        for d in ds:
            o = obj_at.get(d)
            if not o:
                continue
            if names & WRITE.get(o["kind"], set()) or (o["kind"] == "work" and names & SUBMIT) or \
                    (o["kind"] == "timer" and names & TIMER_START):
                writers[o["id"]].append(f)
            if names & READ.get(o["kind"], set()):
                readers[o["id"]].append(f)
    for c, fns in bus["listeners"].items():
        o = obj_at.get(c)
        if o:
            readers[o["id"]] += [f for f in fns if f not in readers[o["id"]]]
    flows = []
    for o in objs:
        oid = o["id"]
        o["writers"] = [_fref(fw, f) for f in writers.get(oid, [])]
        o["readers"] = [_fref(fw, f) for f in readers.get(oid, [])]
        o["_w"], o["_r"] = list(writers.get(oid, [])), list(readers.get(oid, []))
        if o["kind"] in ("work", "timer", "mutex"):
            continue
        listen = set(bus["listeners"].get(o["_addr"], []))
        for w in writers.get(oid, []):
            for r in readers.get(oid, []):
                if fw.fmod(w) == fw.fmod(r) and w == r:
                    continue
                how = ("its listener runs in the publisher's thread" if r in listen else
                       "each function holds the object and calls the kernel's put or get on its kind (co-occurrence)")
                flows.append({"object": oid, "from": _fref(fw, w), "to": _fref(fw, r), "kind": "msg",
                              "basis": f"{fw.fname(w)} writes {o['symbol']}, {fw.fname(r)} reads it; {how}"})
    return flows, writers, readers


def callback_flows(fw: Fw) -> list[dict]:
    out = []
    for f, refs in sorted(fw.refs_fn.items()):
        mf = fw.fmod(f)
        for cb in refs:
            mc = fw.fmod(cb)
            if not mf or not mc or mf == mc:
                continue
            if not (mf.startswith("code:fw:") or mc.startswith("code:fw:")):
                continue
            out.append({"object": None, "from": _fref(fw, f), "to": _fref(fw, cb), "kind": "callback",
                        "basis": f"{fw.fname(f)} holds the address of {fw.fname(cb)} (a registration)"})
    return out


class Graph:
    def __init__(self, fw: Fw, calls: list[dict], works: list[dict], timers: list[dict], bus: dict,
                 objs: list[dict], thr: list[dict]):
        self.edges: dict[int, list[tuple[int, str, Any]]] = collections.defaultdict(list)
        for f, cs in fw.calls.items():
            for c in cs:
                self.edges[f].append((c, "call", None))
        for c in calls:
            for t in c["_targets"]:
                if t is not None:
                    self.edges[c["_f"]].append((t, "api", c))
        obj_by_id = {o["id"]: o for o in objs}
        for w in works:
            o = obj_by_id.get(w["object"])
            for s in (o or {}).get("_w", []):
                self.edges[s].append((w["fn"], "submit", w["object"]))
        for t in timers:
            o = obj_by_id.get(t["object"])
            for s in (o or {}).get("_w", []):
                self.edges[s].append((t["fn"], "timer", t["object"]))
        for o in objs:
            if o["kind"] != "chan":
                continue
            for lf in bus["listeners"].get(o["_addr"], []):
                for s in o["_w"]:
                    self.edges[s].append((lf, "listen", o["id"]))
        for f, refs in fw.refs_fn.items():
            for r in refs:
                self.edges[f].append((r, "ref", None))
        for t in thr:
            if t.get("_created_at") is not None and t.get("_entry") is not None:
                self.edges[t["_created_at"]].append((t["_entry"], "create", t["id"]))

    def walk(self, start: int, cls: str, stop: set[int] | None = None) -> dict[int, str]:
        seen: dict[int, str] = {start: cls}
        todo = [start]
        while todo and len(seen) < MAX_WALK:
            f = todo.pop()
            c = seen[f]
            for g, kind, x in self.edges.get(f, []):
                if kind == "ref" or (kind == "api" and isinstance(x, dict) and x.get("scope") == "class"):
                    gc = "possible"
                else:
                    gc = "product" if (kind in DEFERRED and c == "init") else c
                if stop and g in stop:
                    continue
                if g not in seen or (seen[g] != gc and _rank(gc) < _rank(seen[g])):
                    seen[g] = gc
                    todo.append(g)
        return seen


def _rank(cls: str) -> int:
    return {"product": 0, "bench": 1, "init": 2, "possible": 3}.get(cls, 4)


def infra_fns(fw: Fw) -> set[int]:
    return {f for f, r in fw.funcs.items() if INFRA_FN.match(r["name"] or "") or INFRA_MODULE.match(r["module"] or "")}


def weakest_reach(*classes: str | None) -> str:
    have = [c for c in classes if c]
    return max(have, key=lambda c: DISPLAY_RANK.get(c, len(DISPLAY_RANK))) if have else "unreached"


def short_name(e0: dict, thr_by: dict, group: list[dict] | None = None) -> str:
    k, d = e0["kind"], e0["detail"]
    if k == "thread":
        t = thr_by.get(d.get("thread")) or {}
        text = f"{t.get('name') or d.get('thread', '')[4:]} thread"
    elif k == "state":
        text = f"state {d.get('state', '').split(':')[-1]}"
    elif k == "shell":
        text = f"bench: {d.get('root')}"
    elif k in ("work", "timer"):
        text = f"{k} {d.get('object', '').split(':')[-1]}"
    elif k == "isr":
        text = "irq " + ", ".join(str(x["detail"].get("irq")) for x in (group or [e0]))
    else:
        text = re.sub(r"_(cb|callback|handler|fn|func|entry)$", "", e0["fn"] or k).replace("_", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= SHORT_NAME_MAX else text[:SHORT_NAME_MAX - 1].rstrip() + "…"


def build(d: Dumps, roots, dt: dict | None, kconfig: dict | None, fdoc: dict | None = None, atlas_id: str | None = None,
          index=None, log=print) -> dict:
    from .graph import driver_names
    fw = Fw(d, roots, driver_names(dt or {}))
    devs = devices(fw, dt or {})
    api_types = apis(fw, devs)
    wraps = wrappers(fw, api_types, index)
    calls = api_calls(fw, devs, api_types, wraps)
    thr = threads(fw, kconfig, devs)
    inits = init_entries(fw, devs)
    _drivers_from_init(fw, devs, inits)
    sms = machines(fw)
    shells = shell_entries(fw)
    isrs = isr_entries(fw, devs)
    cbs, ifc, bus = table_entries(fw)
    objs = objects(fw)
    works, timers = work_and_timers(fw, objs)
    flows, _writers, _readers = object_flows(fw, objs, bus)
    flows += callback_flows(fw)
    G = Graph(fw, calls, works, timers, bus, objs, thr)
    entries = _entries(fw, thr, inits, sms, shells, isrs, cbs, works, timers)
    reach, walks = _reach(fw, G, entries)
    rates = _rates(fw, dt or {}, kconfig, devs)
    fmods = _feature_modules(fdoc)
    infra = infra_fns(fw)
    skipped = [0]
    acts = _activities(fw, G, entries, walks, sms, objs, thr, devs, rates, fmods, calls, infra, skipped)
    _gate(fw, G, sms, acts, objs, infra)
    for a in acts:
        drv = reach.get(a["module"]) if (fw.mod_meta.get(a["module"]) or {}).get("layer") == "drv" else None
        gate = "start-not-traced" if a["gated"] == "unreached" else a["gated"]
        a["reach"] = weakest_reach(a["reach"], gate, drv["class"] if drv else None)
    for m in sms:
        m["note"] = None if m["transitions"] else "transitions not read"
    unresolved = _unresolved(fw, calls)
    for mid, rec in reach.items():
        rec["unresolved_indirect"] = unresolved.get(mid, 0)
    periphs = _peripherals(fw, dt or {}, entries, walks, acts, d.disasm)
    clocks = _clocks(fw, calls)
    resolved = sum(1 for _pc, o in fw.dw.inlines if o in wraps)
    stats = {"inline_records": len(fw.dw.inlines), "api_wrapper_records": resolved,
             "api_calls": len(calls), "api_exact": sum(1 for c in calls if c["scope"] == "exact"),
             "api_class": sum(1 for c in calls if c["scope"] == "class"), "devices": len(devs),
             "functions": len(fw.funcs), "cus": fw.dw.cus, "infra_calls": skipped[0]}
    out = {"schema": SCHEMA, "atlas": atlas_id, "elf_sha256": d.image.sha16, "stats": stats,
           "apis": sorted(api_types.values(), key=lambda a: a["id"]),
           "devices": [{"dt": v["dt"], "name": v["name"], "driver": v["driver"], "api": f"api:{v['api_type']}" if v["api_type"] else None}
                       for v in sorted(devs.values(), key=lambda v: v["ordinal"])],
           "entries": [{k: v for k, v in e.items() if not k.startswith("_")} for e in entries],
           "threads": [{k: v for k, v in t.items() if not k.startswith("_")} for t in thr],
           "machines": [{**{k: v for k, v in m.items() if k != "states"},
                         "states": [{k: v for k, v in s.items() if not k.startswith("_") and k not in ("addr", "size")}
                                    for s in m["states"]]} for m in sms],
           "objects": [{k: v for k, v in o.items() if not k.startswith("_")} for o in objs],
           "ifc": ifc,
           "calls": sorted(({k: v for k, v in c.items() if not k.startswith("_")} for c in calls),
                            key=lambda c: (c["from"][0] or "", c["from"][1] or "", c["api"], c["slot"] or "")),
           "flows": flows, "rates": [{k: v for k, v in r.items() if not k.startswith("_")} for r in rates],
           "reach": dict(sorted(reach.items())),
           "activities": [{k: v for k, v in a.items() if not k.startswith("_")} for a in acts],
           "peripherals": periphs, "clocks": clocks, "cover": _cover(entries, reach, calls, fmods)}
    built = {a["id"] for a in out["activities"]}
    out["absent_claims"] = sorted(c["id"] for f in (fdoc or {}).get("features") or [] for c in f.get("activities") or []
                                  if not ({c["id"], *(c.get("aliases") or [])} & built))
    out["findings"] = findings(out)
    log(f"flow: {len(entries)} entry points, {len(thr)} threads, {len(sms)} state machines, {len(objs)} kernel objects, "
        f"{len(calls)} API calls ({stats['api_exact']} exact), {len(acts)} activities")
    return out


def _drivers_from_init(fw: Fw, devs: dict[int, dict], inits: list[dict]) -> None:
    by_dt = {d["dt"]: d for d in devs.values()}
    for i in inits:
        d = by_dt.get(i["device"])
        if d is not None and not d.get("driver") and i["fn"] is not None:
            d["driver"] = fw.fmod(i["fn"])
            d["init"] = d.get("init") or i["fn"]


def _entries(fw: Fw, thr, inits, sms, shells, isrs, cbs, works, timers) -> list[dict]:
    out = []

    def add(kind, f, static=True, created_in=None, **detail):
        if f is None:
            return
        out.append({"id": f"ent:{kind}:{_stem(fw, f)}.{fw.fname(f)}", "kind": kind, "fn": fw.fname(f), "module": fw.fmod(f),
                    "static": static, "created_in": created_in, "detail": dict(detail), "at": fw.where(f), "_f": f})

    for t in thr:
        add("thread", t.get("_entry"), t["static"], t.get("created_in"), thread=t["id"], prio=t["prio"])
        if out and out[-1]["kind"] == "thread" and out[-1]["detail"].get("thread") == t["id"]:
            out[-1]["_creator"] = t.get("_created_at")
    for i in inits:
        add("init", i["fn"], True, None, level=i["level"], order=i["order"], device=i["device"], symbol=i["symbol"])
    for m in sms:
        for s in m["states"]:
            for k, f in list(s["_fns"].items()) + list(s["_extra"].items()):
                add("state", f, True, None, machine=m["id"], state=s["id"], role=k)
    for s in shells:
        add("shell", s["fn"], True, None, command=s["command"], root=s["root"])
    for i in isrs:
        add("isr", i["fn"], True, None, irq=i["irq"], device=i["device"])
    for c in cbs:
        add("callback", c["fn"], True, None, table=c["table"], **c["detail"])
    for w in works:
        add("work", w["fn"], w["static"], w["created_in"], object=w["object"])
    for t in timers:
        add("timer", t["fn"], t["static"], t["created_in"], object=t["object"], op=t.get("op"))
    _unique_ids(out)
    return out


def _stem(fw: Fw, f: int) -> str:
    rec = fw.funcs.get(f) or {}
    if rec.get("file"):
        return Path(rec["file"]).stem
    return slug((rec.get("module") or "x").rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]).replace("-", "_")


def _entry_qualifier(e: dict, deep: bool = False) -> str:
    d, k = e["detail"], e["kind"]
    if deep:
        more = next((str(d[x]) for x in ("role", "op", "symbol", "irq") if d.get(x) is not None), "")
        return _entry_qualifier(e) + (f".{more}" if more else "")
    if k == "thread":
        q = (d.get("thread") or "")[4:]
    elif k == "init":
        q = (d.get("device") or "")[3:] or d.get("symbol") or ""
    elif k == "state":
        q = (d.get("state") or "")[3:]
    elif k == "shell":
        q = (d.get("command") or "").replace(" ", "-")
    elif k == "isr":
        q = (d.get("device") or "")[3:] or f"irq{d.get('irq')}"
    elif k == "callback":
        q = ".".join(str(d[x]) for x in ("gatt", "attr", "op", "observer", "object", "member") if d.get(x) is not None)
    else:
        q = ".".join(str(x) for x in ((d.get("object") or "").split(":")[-1], d.get("op")) if x)
    return q or "x"


def _unique_ids(out: list[dict]) -> None:
    base = collections.Counter(e["id"] for e in out)
    for e in out:
        if base[e["id"]] > 1:
            e["id"] = f"{e['id']}@{_entry_qualifier(e)}"
    again = collections.Counter(e["id"] for e in out)
    for e in out:
        if again[e["id"]] > 1:
            e["id"] = f"{e['id'].split('@')[0]}@{_entry_qualifier(e, deep=True)}"
    seen = collections.Counter()
    for e in out:
        seen[e["id"]] += 1
        if seen[e["id"]] > 1:
            e["id"] = f"{e['id']}~{seen[e['id']]}"


def _thread_class(fw: Fw, G: Graph, e: dict, walks: dict) -> str | None:
    creator = e.get("_creator")
    if creator in fw.funcs and (fw.fmod(creator) or "code:zephyr:kernel").startswith(("code:zephyr:kernel", "code:zephyr:arch")):
        return "product"
    c = _derived_class(G, creator, walks)
    if c != "none":
        return "product" if c in ("product", "init") else c
    return None


def _reach(fw: Fw, G: Graph, entries: list[dict]) -> tuple[dict, dict]:
    walks: dict[str, dict[int, str]] = {}
    by_fn: dict[int, list[tuple[str, str, str]]] = collections.defaultdict(list)
    pending = []
    for e in entries:
        cls = ROOT_CLASS.get(e["kind"])
        if cls is None or e["_f"] is None:
            continue
        if e["kind"] == "thread" and not e["static"] and e.get("_creator") is not None:
            pending.append(e)
            continue
        e["_class"] = cls
        walks[e["id"]] = G.walk(e["_f"], cls)
    for _round in range(len(pending) + 1):
        left = []
        for e in pending:
            cls = _thread_class(fw, G, e, walks)
            if cls is None:
                left.append(e)
                continue
            e["_class"] = cls
            walks[e["id"]] = G.walk(e["_f"], cls)
        if len(left) == len(pending):
            break
        pending = left
    for e in pending:
        e["_class"] = "possible"
        walks[e["id"]] = G.walk(e["_f"], "possible")
    for e in entries:
        for f, c in walks.get(e["id"], {}).items():
            by_fn[f].append((e["id"], c, e["module"] or ""))
    kinds = {e["id"]: e["kind"] for e in entries}
    classes = {e["id"]: e["_class"] for e in entries if e.get("_class")}
    mods: dict[str, dict] = {}
    for f, rec in fw.funcs.items():
        m = rec["module"]
        if not m:
            continue
        r = mods.setdefault(m, {"classes": set(), "by": []})
        drv = (fw.mod_meta.get(m) or {}).get("layer") == "drv"
        for eid, c, emod in by_fn.get(f, []):
            if drv and emod == m and kinds[eid] != "shell":
                continue
            r["classes"].add(c)
            if eid not in [b for b in r["by"]] and len(r["by"]) < MAX_BY * 4:
                r["by"].append(eid)
    own_entries: dict[str, list[str]] = collections.defaultdict(list)
    for e in entries:
        if e["module"] and e["kind"] != "shell" and e["id"] in walks:
            own_entries[e["module"]].append(e["id"])
    out = {}
    for m, r in mods.items():
        cs = r["classes"]
        cls = ("product" if "product" in cs else "bench-only" if "bench" in cs else "init-only" if "init" in cs
               else "possible" if "possible" in cs else "unreached")
        meta = fw.mod_meta.get(m) or {}
        if cls == "unreached" and meta.get("layer") == "drv" and any(
                any(REPORTS.match(fw.fname(f) or "") for f in walks[eid]) for eid in own_entries.get(m, [])):
            cls = "self-driven"
            r["by"] = own_entries[m][:MAX_BY]
        want = {"product": "product", "bench-only": "bench", "init-only": "init"}.get(cls)
        by = sorted(r["by"], key=lambda e: (classes.get(e, ROOT_CLASS.get(kinds[e])) != want, e))[:MAX_BY]
        out[m] = {"class": cls, "by": by, "layer": meta.get("layer")}
    return out, walks


def _cover(entries: list[dict], reach: dict, calls: list[dict], fmods: dict[str, str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for m, fid in sorted(fmods.items()):
        c = out.setdefault(fid, {"entries": 0, "unresolved_indirect": 0, "bounded": 0})
        c["entries"] += sum(1 for e in entries if e["module"] == m)
        c["unresolved_indirect"] += (reach.get(m) or {}).get("unresolved_indirect", 0)
        c["bounded"] += sum(1 for x in calls if x["from"][0] == m and x["scope"] == "class")
    return dict(sorted(out.items()))


def _clocks(fw: Fw, calls: list[dict]) -> list[dict]:
    out = []
    for f, cs in sorted(fw.calls.items()):
        mod = fw.fmod(f)
        if not mod:
            continue
        for c in cs:
            hit = CLOCK_READS.get(fw.fname(c) or "")
            if hit:
                out.append({"module": mod, "fn": fw.fname(f), "reads": fw.fname(c), "clock": hit[0], "what": hit[1], "at": fw.where(f)})
    for c in calls:
        if c["api"] in COUNTER_APIS and c.get("slot") in ("get_value", "get_value_64"):
            for t in c["targets"]:
                out.append({"module": c["from"][0], "fn": c["from"][1], "reads": f"{c['api'][4:]}.{c['slot']}",
                            "clock": f"counter:{t.get('dt')}", "what": f"the counter {t.get('dt')}", "at": None})
    return sorted(out, key=lambda r: (r["module"], r["fn"], r["reads"]))


def _peripherals(fw: Fw, dt: dict, entries: list[dict], walks: dict, acts: list[dict], disasm: str = "") -> list[dict]:
    from . import regaccess
    mmio = dt.get("mmio") or {}
    blocks = dt.get("blocks") or []
    scanned = regaccess.charge(disasm, blocks) if blocks and disasm else {}
    found: dict[str, set[str]] = collections.defaultdict(set)
    for fn, hit in scanned.items():
        for b in hit:
            found[b].add(fn)
    sharing = {b["name"]: {o["name"] for o in blocks if o["base"] == b["base"] and o["name"] != b["name"]} for b in blocks}
    code_of: dict[str, set[str]] = {}
    for name in sorted(set(mmio) | set(found)):
        code = set((mmio.get(name) or {}).get("code") or [])
        if sharing.get(name):
            code = {n for n in code if not (n in scanned and name not in scanned[n] and scanned[n].keys() & sharing[name])}
        code_of[name] = code | found.get(name, set())
    from .dt import CORE_BLOCKS
    cpu = {n for n, _b, _s in CORE_BLOCKS}
    fn_blocks: dict[str, set[str]] = collections.defaultdict(set)
    for name, code in code_of.items():
        if name in cpu:
            continue
        for n in code:
            fn_blocks[n].add(name)
    by_fn: dict[int, set[str]] = collections.defaultdict(set)
    for eid, w in walks.items():
        for f, c in w.items():
            by_fn[f].add(f"{c}|{eid}")
    refs_to: dict[int, set[int]] = collections.defaultdict(set)
    for f, ds in fw.refs_data.items():
        for a in ds:
            refs_to[a].add(f)
    ent = {e["id"]: e for e in entries}
    act_of: dict[str, list[str]] = collections.defaultdict(list)
    for a in acts:
        for eid in a.get("entries") or []:
            act_of[eid].append(a["id"])
    out = []
    for name in sorted(code_of):
        h = mmio.get(name) or {}
        fns = {a for n in code_of[name] for a in fw.by_name.get(n, [])}
        fns |= {f for n in h.get("data") or [] for a in fw.data_by_name.get(n, []) for f in refs_to.get(a, ())}
        groups: dict[tuple, set[str]] = collections.defaultdict(set)
        for f in fns:
            for tag in by_fn.get(f, ()):
                c, eid = tag.split("|", 1)
                e = ent[eid]
                groups[(e["module"] or "", e["kind"], c)].add(eid)
        owners = {fw.module_of_data(a) for n in h.get("data") or [] for a in fw.data_by_name.get(n, [])}
        out.append({"periph": name, "fns": len(fns), "modules": sorted(({fw.fmod(f) for f in fns} | owners) - {None}),
                    "computed": len(found.get(name, set()) - set(h.get("code") or [])),
                    "with": sorted({b for n in code_of[name] if len(fn_blocks[n]) <= MAX_SHARED_BLOCKS for b in fn_blocks[n]} - {name}),
                    "entries": [{"module": m or None, "kind": k, "class": c, "n": len(ids),
                                 "activities": sorted({a for i in ids for a in act_of.get(i, [])})}
                                for (m, k, c), ids in sorted(groups.items())]})
    return out


def _rates(fw: Fw, dt: dict, kconfig: dict | None, devs: dict[int, dict]) -> list[dict]:
    out = []
    by_node = {d["node"]: d for d in devs.values() if d.get("node")}
    for p, n in sorted(((dt.get("nodes") or {}).items())):
        if not n.get("okay", True):
            continue
        for prop, v in sorted((n.get("props") or {}).items()):
            m = RATE_PROP_RE.search(prop)
            val = v.get("val") if isinstance(v, dict) else v
            if not m or not isinstance(val, (int, float)) or isinstance(val, bool):
                continue
            lab = (n.get("labels") or [None])[0]
            d = by_node.get(p)
            out.append({"on": f"dt:{lab}" if lab else f"dt:{p}", "prop": prop, "value": val, "unit": UNIT[m[1].lower()],
                        "loc": v.get("loc") if isinstance(v, dict) else None,
                        "applies_to": [x for x in ([d["driver"]] if d and d.get("driver") else [])], "_dev": d["addr"] if d else None})
    for sym, rec in sorted(((kconfig or {}).get("symbols") or {}).items()):
        at = rec.get("at") or []
        if not any(str(a).startswith("fw:") for a in at):
            continue
        m = RATE_SYM_RE.search(sym)
        val = _kval(kconfig, sym)
        if not m or not isinstance(val, int):
            continue
        unit = UNIT[(m[2] or m[3]).lower()]
        stems = {mid for mid, meta in fw.mod_meta.items() if mid.startswith("code:fw:") and
                 Path(meta.get("path", "").rstrip("/")).stem.upper().replace("-", "_") in sym}
        defdir = str(at[0]).split(":", 1)[1].rsplit("/", 1)[0] if ":" in str(at[0]) else ""
        for mid, meta in fw.mod_meta.items():
            if mid.startswith("code:fw:") and defdir and meta.get("path", "").startswith(defdir + "/") and meta.get("layer") != "app":
                stems.add(mid)
        out.append({"on": f"cfg:{sym}", "prop": None, "value": val, "unit": unit, "loc": str(at[0]),
                    "applies_to": sorted(stems), "_dev": None})
    return out


def _feature_modules(fdoc: dict | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if not fdoc:
        return out
    feats = {f["id"]: f for f in fdoc.get("features") or []}
    for f in fdoc.get("features") or []:
        for l in f.get("modules") or []:
            if l.get("missing"):
                continue
            prev = out.get(l["id"])
            if prev is None or (l["prov"] != "deterministic" and feats[prev].get("parent") == f["id"]):
                out[l["id"]] = f["id"]
    return out


def _trigger(e: dict, thr_by: dict, sm_by: dict, group: list[dict] | None = None) -> str:
    k, d = e["kind"], e["detail"]
    if k == "isr" and len(group or []) > 1:
        return "interrupts " + ", ".join(str(x["detail"].get("irq")) for x in group)
    if k == "thread":
        t = thr_by.get(d.get("thread")) or {}
        return f"thread {t.get('name') or d.get('thread')}" + (f" (prio {t['prio']})" if t.get("prio") is not None else "")
    if k == "state":
        st = d.get("state", "")
        return f"state {st.split(':')[-1]} of {d.get('machine', '')[3:]}"
    if k == "shell":
        return f"shell `{d.get('root')}`"
    if k == "init":
        return f"init {d.get('level')} #{d.get('order')}"
    if k == "isr":
        return f"interrupt {d.get('irq')}"
    if k == "work":
        return f"work {d.get('object', '').split(':')[-1]}"
    if k == "timer":
        return f"timer {d.get('object', '').split(':')[-1]}"
    if k == "callback":
        if d.get("gatt"):
            return f"GATT {d.get('op')} on {d['gatt']}"
        if d.get("bus"):
            return f"bus listener on {', '.join(d['bus'])}"
        return f"{d.get('table')} {d.get('member', '')}".strip()
    return k


def _obj_ops(objs: list[dict]) -> dict[int, list[tuple[dict, str, set[str]]]]:
    out: dict[int, list[tuple[dict, str, set[str]]]] = collections.defaultdict(list)
    for o in objs:
        k = o["kind"]
        put = WRITE.get(k, set()) | (SUBMIT if k == "work" else set()) | (TIMER_START if k == "timer" else set())
        for f in o["_w"]:
            out[f].append((o, "write", put))
        for f in o["_r"]:
            out[f].append((o, "read", READ.get(k, set())))
    return out


def _shown(o: dict, fw: Fw) -> bool:
    if o["kind"] in ("work", "timer"):
        return True
    mods = {fw.fmod(f) for f in o["_w"] + o["_r"]}
    return len(mods) > 1 or not o["_r"] or not o["_w"]


OP_WORD = {"msgq": ("put", "get"), "queue": ("put", "get"), "fifo": ("put", "get"), "lifo": ("put", "get"),
           "sem": ("give", "take"), "chan": ("publish", "read"), "event": ("post", "wait"), "pipe": ("write", "read"),
           "work": ("submit", "run"), "timer": ("start", "expire"), "mbox": ("put", "get"), "condvar": ("signal", "wait")}


STEP_LAYER = {"app": 0, "mw": 1, "drv": 2}


def _layer_rank(fw: Fw, mod: str | None) -> int:
    return STEP_LAYER.get((fw.mod_meta.get(mod or "") or {}).get("layer"), len(STEP_LAYER))


def _step_key(fw: Fw, s: dict) -> tuple:
    if s["via"] == "msg":
        return (2, 0, s["object"], s["op"], "")
    if s["via"] == "api":
        return (1, _layer_rank(fw, s["module"]), s["module"] or "", f"{s['api']}.{s['slot']}", ",".join(s["devices"]))
    return (1, _layer_rank(fw, s["module"]), s["module"] or "", s["fn"] or "", "")


def _steps(fw: Fw, start_fns: list[int], api_by_fn: dict[int, list[dict]], ops: dict[int, list], stop: set[int],
           infra: set[int] = frozenset(), skipped: list | None = None) -> tuple[list[dict], list[str], list[str], int]:
    own: list[str] = []
    found: list[dict] = []
    api_seen: set[tuple] = set()
    api_mods: set[str] = set()
    calls_into: dict[str, set[str]] = collections.defaultdict(set)
    msg_by: dict[tuple[str, str], tuple[dict, set[str]]] = {}
    reached: set[str] = set()
    visited: set[int] = set()

    def skip() -> None:
        if skipped is not None:
            skipped[0] += 1

    def visit(f: int, depth: int) -> None:
        if f in visited or depth > 16:
            return
        visited.add(f)
        for x in api_by_fn.get(f, []):
            devs_ = [t["dt"] for t in x["targets"]]
            tm = next((t["to"][0] for t in x["targets"] if t["to"]), None)
            if tm and INFRA_MODULE.match(tm):
                skip()
                continue
            key = (x["api"], x["slot"], x["scope"], tuple(devs_))
            if key not in api_seen:
                api_seen.add(key)
                found.append({"module": tm, "fn": x["targets"][0]["to"][1] if x["targets"] and x["targets"][0]["to"] else None,
                              "via": "api", "api": x["api"], "slot": x["slot"], "scope": x["scope"], "devices": devs_})
            if tm:
                reached.add(tm)
                api_mods.add(tm)
            for t in x["_targets"]:
                if t is not None:
                    visit(t, depth + 1)
        for g in dict.fromkeys(g for _pc, g in fw.call_sites.get(f, [])):
            if g in stop:
                continue
            if g in infra:
                skip()
                continue
            name = fw.fname(g)
            hit = [(o, op) for o, op, names in ops.get(f, []) if name in names]
            if hit:
                for o, op in hit:
                    if _shown(o, fw):
                        msg_by.setdefault((o["id"], op), (o, set()))[1].add(fw.fname(f) or "")
                continue
            m = fw.fmod(g)
            if m:
                reached.add(m)
                calls_into[m].add(name or "")
            if m and m.startswith("code:zephyr:subsys/"):
                continue
            visit(g, depth + 1)

    entries = []
    for f in start_fns:
        m = fw.fmod(f)
        if m and m not in own:
            own.append(m)
        entries.append({"module": m, "fn": fw.fname(f), "via": "entry"})
        visit(f, 0)
    for m, names in calls_into.items():
        if m not in own and m not in api_mods:
            found.append({"module": m, "fn": min(names), "via": "call"})
    for (oid, op), (o, fns) in msg_by.items():
        found.append({"module": None, "fn": min(fns), "via": "msg", "object": oid, "op": op,
                      "word": OP_WORD.get(o["kind"], ("put", "get"))[0 if op == "write" else 1]})
    found.sort(key=lambda s: _step_key(fw, s))
    every = entries + found
    sinks: list[str] = []
    for s in every:
        for x in (s.get("devices") or []) + ([s["object"]] if s["via"] == "msg" and s["op"] == "write" else []):
            if x not in sinks:
                sinks.append(x)
    mods = own + sorted(reached - set(own), key=lambda m: (_layer_rank(fw, m), m))
    return every[:MAX_STEPS], sinks, mods, max(0, len(every) - MAX_STEPS)


def _activities(fw: Fw, G: Graph, entries: list[dict], walks: dict, sms: list[dict], objs: list[dict], thr: list[dict],
                devs: dict, rates: list[dict], fmods: dict[str, str], calls: list[dict], infra: set[int] = frozenset(),
                skipped: list | None = None) -> list[dict]:
    thr_by = {t["id"]: t for t in thr}
    sm_by = {m["id"]: m for m in sms}
    ops = _obj_ops(objs)
    api_by_fn: dict[int, list[dict]] = collections.defaultdict(list)
    for c in calls:
        api_by_fn[c["_f"]].append(c)
    state_fns = {f for m in sms for s in m["states"] for f in list(s["_fns"].values()) + list(s["_extra"].values())
                 if f is not None}
    groups: dict[str, list[dict]] = collections.OrderedDict()
    for e in entries:
        if not (e["module"] or "").startswith("code:fw:"):
            continue
        k = e["kind"]
        if k == "init" and e["detail"].get("device"):
            continue
        if k == "state":
            key = f"{e['detail']['machine'][3:]}-{e['detail']['state'].split(':')[-1]}"
        elif k == "thread":
            key = e["detail"]["thread"][4:]
        elif k == "shell":
            key = f"shell-{e['detail']['root']}"
        else:
            key = e["fn"]
        groups.setdefault(slug(key), []).append(e)
    smf_run = {f for f in fw.funcs if fw.fname(f) in SMF_RUN}
    out = []
    for aid, es in groups.items():
        e0 = es[0]
        fns = [e["_f"] for e in es]
        steps, sinks, mods, more = _steps(fw, list(dict.fromkeys(fns)), api_by_fn, ops, state_fns - set(fns), infra, skipped)
        thread = None
        if e0["kind"] == "thread":
            thread = e0["detail"]["thread"]
        elif e0["kind"] == "work":
            subs = [s for s in G.edges.items() for g, kind, x in s[1] if kind == "submit" and g == e0["_f"]]
            if any(fw.calls_named(s[0], SYS_QUEUE) for s in subs) and "thr:sysworkq" in thr_by:
                thread = "thr:sysworkq"
        elif e0["kind"] == "state":
            mod = sm_by[e0["detail"]["machine"]]["module"]
            runners = [f for f in fw.funcs if fw.fmod(f) == mod and any(c in smf_run for c in fw.calls.get(f, []))]
            ts = [t["id"] for t in thr if t.get("_entry") is not None and
                  any(r in G.walk(t["_entry"], "product") for r in runners)]
            thread = ts[0] if len(ts) == 1 else None
        elif e0["kind"] == "shell":
            ts = [t["id"] for t in thr if (fw.fmod(t.get("_entry")) or "").startswith("code:zephyr:subsys/shell")]
            thread = ts[0] if ts else None
        elif e0["kind"] == "callback" and e0["detail"].get("bus"):
            pubs = {f for g, es_ in G.edges.items() for x, kind, _o in es_ if kind == "listen" and x == e0["_f"] for f in [g]}
            ts = [t["id"] for t in thr if t.get("_entry") is not None and pubs & set(walks.get(_thread_entry(entries, t), {}))]
            thread = ts[0] if len(ts) == 1 else None
        rate = None
        periodic = e0["kind"] in ("thread", "work", "timer")
        devset = {v["dt"] for v in devs.values() if v.get("driver") and v["driver"] == e0["module"]}
        devset |= {t["dt"] for c in calls if c["_f"] in fns and c["scope"] == "exact" for t in c["targets"]}
        devset |= {devs[d]["dt"] for f in fns for d in fw.refs_data.get(f, []) if d in devs}
        for r in (rates if periodic else []):
            word = r["prop"] or r["on"][4:]
            if not PERIOD_WORD.search(word) or NOT_PERIOD.search(word):
                continue
            if r["on"] in devset or (r["on"].startswith("cfg:") and set(r["applies_to"]) & {fw.fmod(f) for f in fns}):
                rate = {"value": r["value"], "unit": r["unit"], "on": r["on"], "prop": r["prop"], "loc": r["loc"]}
                break
        cls = None
        for e in es:
            rc = e.get("_class") or ROOT_CLASS.get(e["kind"])
            if rc is None:
                rc = _derived_class(G, e["_f"], walks)
            cls = rc if cls is None or CLAIM_RANK.get(rc, 9) < CLAIM_RANK.get(cls, 9) else cls
        feature = fmods.get(e0["module"])
        outside = [m for m in mods if m != e0["module"] and m.startswith("code:")]
        act = {"id": f"act:{aid}", "kind": e0["kind"], "entries": [e["id"] for e in es],
               "fns": [[e["module"], e["fn"]] for e in es], "module": e0["module"], "feature": feature,
               "trigger": _trigger(e0, thr_by, sm_by, es), "mark": TRIGGER.get(e0["kind"], ""), "thread": thread,
               "steps": steps, "more_steps": more, "sinks": sinks, "rate": rate, "states": [], "touches": [],
               "reach": WALK_CLASS.get(cls or "", "unreached"), "name": short_name(e0, thr_by, es),
               "calls_out": bool(outside), "at": e0["at"], "sentence": "", "_fs": fns, "modules": mods}
        waits = []
        for o in objs:
            if o["kind"] in ("sem", "msgq", "event", "queue", "fifo", "lifo", "condvar", "pipe") and set(o["_r"]) & set(fns):
                classes = {_derived_class(G, w, walks) for w in o["_w"] if w not in fns}
                waits.append({"object": o["id"], "writers": sorted(WALK_CLASS.get(c, "unreached") for c in classes)})
        act["waits_on"] = waits
        if waits and all(w["writers"] and set(w["writers"]) <= {"bench-only"} for w in waits):
            act["gated"] = "bench-only"
        elif waits and all(not w["writers"] for w in waits):
            act["gated"] = "unreached"
        else:
            act["gated"] = None
        touched = sorted({fmods[m] for m in mods if m in fmods and fmods[m] != feature})
        act["touches"] = touched
        act["sentence"] = _sentence(act)
        out.append(act)
    return out


def _thread_entry(entries: list[dict], t: dict) -> str | None:
    for e in entries:
        if e["kind"] == "thread" and e["detail"].get("thread") == t["id"]:
            return e["id"]
    return None


def _derived_class(G: Graph, f: int, walks: dict) -> str:
    best = None
    for w in walks.values():
        c = w.get(f)
        if c is not None and (best is None or CLAIM_RANK.get(c, 9) < CLAIM_RANK.get(best, 9)):
            best = c
    return best or "none"


def _step_text(s: dict) -> str:
    if s["via"] == "msg":
        return f"{s['word']} {s['object'].split(':')[-1]}"
    if s["via"] == "api":
        devs = s.get("devices") or []
        on = devs[0][3:] if len(devs) == 1 else f"one of {len(devs)} devices"
        return f"api {s['api'][4:].replace('_driver_api', '')}.{s['slot']} on {on}"
    if s["via"] == "entry":
        return s["fn"]
    return f"{s['module'].split('/')[-1].replace('.c', '')}.{s['fn']}" if s["module"] else s["fn"]


def _sentence(act: dict) -> str:
    parts = [_step_text(s) for s in act["steps"]]
    tail = f" ▸ +{act['more_steps']}" if act["more_steps"] else ""
    body = " ▸ ".join(parts) + tail if len(parts) > 1 else (parts[0] + ": calls nothing outside its module" if parts else "")
    rate = f"; declares {act['rate']['value']} {act['rate']['unit']}" if act.get("rate") else ""
    return f"{act['trigger']}: {body}{rate}"


def _gate(fw: Fw, G: Graph, sms: list[dict], acts: list[dict], objs: list[dict], infra: set[int] = frozenset()) -> None:
    state_fns = {f for m in sms for s in m["states"] for f in list(s["_fns"].values()) + list(s["_extra"].values())
                 if f is not None}
    entry_fn = {}
    for a in acts:
        for f in a["_fs"]:
            entry_fn[f] = a["id"]
    readers_of: dict[int, set[str]] = collections.defaultdict(set)
    for o in objs:
        if o["kind"] in ("sem", "msgq", "event", "queue", "fifo", "lifo", "condvar", "chan"):
            for r in o["_r"]:
                if r in entry_fn:
                    for w in o["_w"]:
                        readers_of[w].add((entry_fn[r], o["symbol"]))
    for m in sms:
        own = set(m["modules"])
        for s in m["states"]:
            starts, reaches_out = [], False
            roles = [(r, s["_fns"].get(r)) for r in ("entry", "exit", "run")] + sorted(s["_extra"].items())
            for role, f in roles:
                if f is None:
                    continue
                w = G.walk(f, "product", stop=(state_fns - {f}) | infra)
                exact, verbs = [], []
                for g in sorted(w):
                    gm = fw.fmod(g)
                    if gm and gm not in own and not INFRA_MODULE.match(gm) and w[g] != "possible":
                        reaches_out = True
                    if role == "run":
                        continue
                    if g in entry_fn and g != f:
                        exact.append((entry_fn[g], f"{s['name']} {role} {fw.fname(f)} reaches {fw.fname(g)}"))
                    for aid, sym in sorted(readers_of.get(g, ())):
                        exact.append((aid, f"{s['name']} {role} {fw.fname(f)} reaches {fw.fname(g)}, which writes {sym} "
                                           f"that the activity waits on"))
                    toks = set((fw.fname(g) or "").lower().split("_"))
                    if gm and gm not in own and toks & GATE_VERBS:
                        verbs += [(a["id"], f"{s['name']} {role} reaches {fw.fname(g)} in the activity's module "
                                            f"(a rule draft by the verb in its name)", sorted(toks & GATE_VERBS)[0])
                                  for a in acts if a["module"] == gm and a["kind"] in ("thread", "work", "timer")]
                for aid, basis in exact:
                    if aid not in [x["activity"] for x in starts]:
                        starts.append({"activity": aid, "role": role, "prov": "deterministic", "rule": "reach", "basis": basis})
                if not exact:
                    for aid, basis, verb in verbs:
                        if aid not in [x["activity"] for x in starts]:
                            starts.append({"activity": aid, "role": role, "prov": "deterministic", "rule": "verb",
                                           "verb": verb, "basis": basis})
            s["starts"] = starts
            s["reaches_out"] = reaches_out
            for x in starts:
                for a in acts:
                    if a["id"] == x["activity"] and s["id"] not in a["states"]:
                        a["states"].append(s["id"])


def _unresolved(fw: Fw, calls: list[dict]) -> dict[str, int]:
    resolved: collections.Counter = collections.Counter()
    for c in calls:
        resolved[c["from"][0]] += c["sites"]
    ind: collections.Counter = collections.Counter()
    for f, n in fw.indirect.items():
        m = fw.fmod(f)
        if m:
            ind[m] += n
    return {m: max(0, n - resolved.get(m, 0)) for m, n in ind.items()}


FINDINGS = {
    "driver-bench-only": ("a built driver is reached from the product, not only from the bench",
                          "the driver's API is called only from shell commands", "G13"),
    "state-starts-nothing": ("a state of the state machine starts something", "its entry, run and exit reach no module outside the machine's own", "G14"),
    "handler-calls-nothing": ("a subsystem callback or interface handler does something", "it reaches no other module", "G15"),
    "driver-unreached": ("a built driver is reached by an entry point", "no entry point outside the driver reaches it", "G16"),
    "api-ambiguous": ("an API call names its device", "several devices implement the API and the image does not say which", None),
    "object-no-reader": ("a queue, semaphore or bus that is written is also read", "something writes it and nothing reads it", None),
    "object-no-writer": ("a queue, semaphore or bus that is read is also written", "something waits on it and nothing writes it", None),
}


def findings(flow: dict) -> list[dict]:
    out = []
    for mid, r in sorted(flow["reach"].items()):
        if r.get("layer") != "drv":
            continue
        if not any(d["driver"] == mid for d in flow["devices"]):
            continue
        if r["class"] == "bench-only":
            out.append({"class": "driver-bench-only", "key": mid, "gap": "G13",
                        "summary": f"{mid} is reached from shell commands only", "evidence": [f"reached by {', '.join(r['by'])}"]})
        elif r["class"] == "unreached":
            out.append({"class": "driver-unreached", "key": mid, "gap": "G16",
                        "summary": f"{mid} is built and no entry point outside it reaches it",
                        "evidence": [f"devices {', '.join(d['dt'] for d in flow['devices'] if d['driver'] == mid)}"]})
    for m in flow["machines"]:
        if not (m.get("module") or "").startswith("code:fw:"):
            continue
        for s in m["states"]:
            if not any(s.get(k) for k in ("entry", "run", "exit")):
                continue
            if not s.get("reaches_out"):
                out.append({"class": "state-starts-nothing", "key": s["id"], "gap": "G14",
                            "summary": f"state {s['name']} of {m['name']} reaches no module outside {m['module']}",
                            "evidence": [f"{k} {s[k][1]}" for k in ("entry", "run", "exit") if s.get(k)]})
    for a in flow["activities"]:
        if a["kind"] == "callback" and not a["calls_out"]:
            out.append({"class": "handler-calls-nothing", "key": a["id"], "gap": "G15",
                        "summary": f"{a['trigger']} ({a['fns'][0][1]}) reaches no other module",
                        "evidence": [f"{a['module']} {a['fns'][0][1]}"]})
    for c in flow["calls"]:
        if c["scope"] == "class" and len(c["targets"]) > 1:
            out.append({"class": "api-ambiguous", "key": f"{c['from'][1]}:{c['api']}.{c['slot']}", "gap": None,
                        "summary": f"{c['from'][1]} calls {c['api'][4:]}.{c['slot']} on one of {len(c['targets'])} devices",
                        "evidence": [t["dt"] for t in c["targets"]]})
    for o in flow["objects"]:
        if o["kind"] in ("work", "timer", "mutex"):
            continue
        if o["writers"] and not o["readers"]:
            out.append({"class": "object-no-reader", "key": o["id"], "gap": None,
                        "summary": f"{o['symbol']} is written by {', '.join(w[1] for w in o['writers'])} and read by nothing",
                        "evidence": [f"{o['kind']} in {o['module']}"]})
        elif o["readers"] and not o["writers"]:
            out.append({"class": "object-no-writer", "key": o["id"], "gap": None,
                        "summary": f"{o['symbol']} is read by {', '.join(r[1] for r in o['readers'])} and written by nothing",
                        "evidence": [f"{o['kind']} in {o['module']}"]})
    return out


def run(ad: Path, atlas: Path, stamp: dict, dt: dict | None, log=print) -> dict | None:
    from .common import no_build
    from .graph import Roots
    if no_build(stamp):
        return None
    d, why = dumps_for(atlas, stamp)
    if d is None:
        log(f"flow: not read ({why}); the closed chain and the activities need the build's ELF")
        if path(atlas).is_file():
            path(atlas).unlink()
        return None
    kc = read_json(Path(atlas) / "kconfig.json") if (Path(atlas) / "kconfig.json").is_file() else None
    out = build(d, Roots(ad, stamp), dt, kc, feature_view(ad, atlas), stamp.get("id", Path(atlas).name), log=log)
    write_json(path(atlas), out)
    return out


def feature_view(ad: Path, atlas: Path | None) -> dict | None:
    from . import features as F
    fdoc = F.load(ad)
    F.overlay({}, fdoc, F.read_chains(atlas))
    return fdoc


def place(atlas: Path, fdoc: dict | None) -> None:
    fl = read(atlas)
    if not fl:
        return
    fmods = _feature_modules(fdoc)
    for a in fl.get("activities") or []:
        a["feature"] = fmods.get(a["module"])
        a["touches"] = sorted({fmods[m] for m in a.get("modules") or [] if m in fmods and fmods[m] != a["feature"]})
    write_json(path(atlas), fl)


CHAIN_KINDS = ("api", "entry", "msg", "callback")


def extend_chains(chains: dict[str, list[dict]], fl: dict | None) -> None:
    if not fl:
        return
    dev_driver = {d["dt"]: d["driver"] for d in fl.get("devices") or []}
    acts = fl.get("activities") or []
    readers_of: dict[tuple, list[str]] = collections.defaultdict(list)
    for o in fl.get("objects") or []:
        for r in o.get("readers") or []:
            readers_of[(o["id"], r[0], r[1])] = []
    act_by_fn: dict[tuple, list[str]] = collections.defaultdict(list)
    for a in acts:
        for m, fn in a["fns"]:
            act_by_fn[(m, fn)].append(a["id"])
    obj_readers: dict[str, list[str]] = {}
    for o in fl.get("objects") or []:
        obj_readers[o["id"]] = sorted({aid for r in o.get("readers") or [] for aid in act_by_fn.get((r[0], r[1]), [])})
    for gid, links in chains.items():
        seen = {(l["from"], l["to"]) for l in links}

        def add(a, b, kind, basis):
            if a and b and a != b and (a, b) not in seen:
                seen.add((a, b))
                links.append({"from": a, "to": b, "kind": kind, "prov": "deterministic", "basis": basis})

        dts = {x for l in links for x in (l["from"], l["to"]) if x.startswith("dt:")}
        mods = [l["to"] for l in links if l["to"].startswith("code:") and l["kind"] in ("driver", "caller", "user")]
        frontier = list(dict.fromkeys(mods))
        chain_mods = set(frontier)
        for depth in range(2):
            nxt = []
            for c in fl.get("calls") or []:
                caller = c["from"][0]
                if not caller:
                    continue
                for t in c["targets"]:
                    tm = (t.get("to") or [None])[0]
                    if tm not in frontier:
                        continue
                    if depth == 0 and t["dt"] not in dts and dev_driver.get(t["dt"]) != tm:
                        continue
                    how = "" if c["scope"] == "exact" else f" (one of {len(c['targets'])} candidate devices)"
                    add(tm, caller, "api", f"{c['from'][1]} calls {c['api'][4:]}.{c['slot']} on {t['dt'][3:]}{how}")
                    if caller not in chain_mods:
                        chain_mods.add(caller)
                        nxt.append(caller)
            frontier = nxt
        linked = []
        for a in acts:
            reach = a.get("modules") or [s["module"] for s in a["steps"] if s.get("module")]
            hit = [m for m in reach if m in chain_mods]
            if not hit:
                continue
            src = a["module"] if a["module"] in chain_mods else hit[0]
            add(src, a["id"], "entry", f"{a['trigger']} reaches {src}" + (f" ({a['reach']})" if a["reach"] != "product" else ""))
            linked.append(a)
        for a in linked:
            for sink in a["sinks"]:
                for b in obj_readers.get(sink, []):
                    if b != a["id"]:
                        add(a["id"], b, "msg", f"{a['id'][4:]} writes {sink.split(':')[-1]}, {b[4:]} reads it")
        for f in fl.get("flows") or []:
            if f["kind"] == "callback" and f["from"][0] in chain_mods and f["to"][0]:
                add(f["from"][0], f["to"][0], "callback", f["basis"])


REPORT = {
    "driver-bench-only": ("a built driver is reached from the product, not only from the bench (G13)",
                          "`activity worklist` names the bench commands; the engineer says whether the product code is not written yet"),
    "state-starts-nothing": ("a state of the state machine starts something (G14)", "not written yet, or it only waits by design"),
    "handler-calls-nothing": ("a subsystem callback or interface handler does something (G15)", "a stub by design, or not written yet"),
    "driver-unreached": ("a built driver is reached by an entry point (G16)", "remove it from the build, or its user is missing"),
    "api-ambiguous": ("an API call names its device", "expected where a device is chosen at run time; the map draws every candidate dashed"),
    "object-no-reader": ("a queue, semaphore or bus that is written is also read", "a reader is missing, or the object is a leftover"),
    "object-no-writer": ("a queue, semaphore or bus that is read is also written", "a writer is missing, or the object is a leftover"),
    "activity-no-requirement": ("an activity serves a requirement", "often true and fine: a requirement link is drafted with the feature's"),
    "feature-no-activity": ("a feature with a requirement has an activity", "the firmware does not do it yet, or its module belongs to another feature"),
}


def report(atlas: Path | None, fdoc: dict | None) -> dict:
    out = {"checks": [], "findings": [], "not_run": []}
    fl = read(atlas)
    if fl is None:
        why = "no flow.json (the atlas has no ELF, or the join that writes it has not run)"
        for cls, (name, _s) in REPORT.items():
            out["not_run"].append({"check": name, "why": why})
        return out
    counts = collections.Counter()
    for f in fl.get("findings") or []:
        counts[f["class"]] += 1
        out["findings"].append({"class": f["class"], "key": f["key"], "summary": f["summary"], "evidence": f["evidence"],
                                "check": REPORT[f["class"]][0], "severity": "info", "settle": REPORT[f["class"]][1]})
    ran = {"driver-bench-only": sum(1 for r in fl["reach"].values() if r.get("layer") == "drv"),
           "driver-unreached": sum(1 for r in fl["reach"].values() if r.get("layer") == "drv"),
           "state-starts-nothing": sum(len(m["states"]) for m in fl["machines"]),
           "handler-calls-nothing": sum(1 for a in fl["activities"] if a["kind"] == "callback"),
           "api-ambiguous": len(fl["calls"]),
           "object-no-reader": sum(1 for o in fl["objects"] if o["kind"] not in ("work", "timer", "mutex")),
           "object-no-writer": sum(1 for o in fl["objects"] if o["kind"] not in ("work", "timer", "mutex"))}
    feats = {f["id"]: f for f in (fdoc or {}).get("features") or []}
    if feats:
        reqs = {fid: [l["id"] for l in f.get("requirements") or []] for fid, f in feats.items()}
        claims = {c["id"]: c for f in feats.values() for c in f.get("activities") or []}
        ran["activity-no-requirement"] = ran["feature-no-activity"] = 0
        for a in fl["activities"]:
            ran["activity-no-requirement"] += 1
            c = claims.get(a["id"]) or {}
            if c.get("requirements") or reqs.get(a["feature"] or ""):
                continue
            counts["activity-no-requirement"] += 1
            out["findings"].append({"class": "activity-no-requirement", "key": a["id"],
                                    "summary": f"{a['id']} ({a['trigger']}) has no requirement, and neither has its feature",
                                    "evidence": [f"feature {a['feature'] or 'none'}"], "check": REPORT["activity-no-requirement"][0],
                                    "severity": "info", "settle": REPORT["activity-no-requirement"][1]})
        homes = collections.Counter(a["feature"] for a in fl["activities"] if a["feature"])
        for fid, f in sorted(feats.items()):
            if not reqs.get(fid):
                continue
            ran["feature-no-activity"] += 1
            kids = [k for k, x in feats.items() if x.get("parent") == fid]
            if homes.get(fid) or any(homes.get(k) for k in kids):
                continue
            counts["feature-no-activity"] += 1
            out["findings"].append({"class": "feature-no-activity", "key": fid,
                                    "summary": f"{fid} ({f['name']}) has a requirement and no activity in this build",
                                    "evidence": [", ".join(reqs[fid][:4])], "check": REPORT["feature-no-activity"][0],
                                    "severity": "info", "settle": REPORT["feature-no-activity"][1]})
    else:
        for cls in ("activity-no-requirement", "feature-no-activity"):
            out["not_run"].append({"check": REPORT[cls][0], "why": "no features yet"})
    for cls, n in ran.items():
        out["checks"].append({"check": REPORT[cls][0], "sources": "flow.json" + (", features.json" if "activity" in cls else ""),
                              "ran": n, "passed": max(0, n - counts[cls])})
    out["not_run"].append({"check": "a dormant feature has no driver",
                           "why": "not built yet: it will read the tiers of story.json"})
    return out
