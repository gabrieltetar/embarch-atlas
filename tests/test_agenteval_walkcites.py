import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval import multihop as M
from agenteval.metrics import ToolUse


def tu(name, text):
    return ToolUse("id", f"mcp__embarch-atlas__{name}", {}, json.dumps({"result": text}))


ABOUT = ("src: x\n\nhw:main:U8 (hw): main:U8 LSW801\n  enabled-by (2): net:main:SNS_EN, pin:P0.30\n"
         "  has-pin (4): pad:main:U8-1, pad:main:U8-2\nwalk power:\n  hw:main:U8 VIN (main:U8-1) on net:main:3V3; "
         "regulated by main:U4 BBR3300\n— lumen · pinned build\n  cites: hw:main:U8 net:main:3V3\n")
DT = ("src: atlas\n\n/regulator-sns\nlabels sns_switch\npins:\n  P0.30 enable-gpios[0]  (fw:boards/lumen/lumen.dts:32)\n"
      "walk identity from dt:sns_switch:\n  dt:sns_switch represents main:U8 LSW801, a type:LSW801\n")


def test_every_line_of_about_counts_and_path_nodes_count_bare():
    keys = M.walk_keys([tu("about", ABOUT)])
    assert {"part:main:u8", "net:main:sns_en", "pin:p0.30", "part:main:u4", "pad:main:u8-1", "net:main:3v3"} <= keys


def test_a_lookup_counts_only_from_its_walk_on():
    keys = M.walk_keys([tu("dt_node", DT)])
    assert "dt:sns_switch" in keys and "part:main:u8" in keys and "type:lsw801" in keys
    assert "pin:p0.30" not in keys


def test_a_cite_matches_with_or_without_its_prefix():
    uses = [tu("about", ABOUT)]
    assert M.cites_walk({"cites": ["main:U4"]}, uses)
    assert M.cites_walk({"cites": ["hw:main:U4", "lsw801@a p3"]}, uses)
    assert M.cites_walk({"cites": ["P0.30"]}, uses)
    assert not M.cites_walk({"cites": ["boards/lumen/lumen.dts:32", "lsw801@a p3"]}, uses)
    assert not M.cites_walk({"cites": ["hw:main:U4"]}, [ToolUse("id", "Read", {"file_path": "x"}, ABOUT)])


def test_text_addresses_are_normalised():
    assert M.address_keys("hw:main:U5 net:head:LED_K pad:main:J5-2 P1.07 main:J5 <-> head:J1 type:LXB6120") == {
        "part:main:u5", "net:head:led_k", "pad:main:j5-2", "part:main:j5", "pin:p1.07", "part:head:j1", "type:lxb6120"}
