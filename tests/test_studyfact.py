"""A measured fact from a published zip: written from the zip, verified with a stub `embarch-api verify` on use."""
from __future__ import annotations

import hashlib
import json
import stat
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from embarch_atlas import measured, measuredview, records, studyfact  # noqa: E402
from embarch_atlas.common import write_jsonl  # noqa: E402
from test_live import make  # noqa: E402

STUB = """#!{python}
import json, sys
from pathlib import Path
here = Path(__file__).parent
args = sys.argv[1:]
assert args[:2] == ["--json", "verify"], args
assert "--public-key" in args and "--attested-fingerprint" not in args
mode = (here / "verify-mode").read_text().strip() if (here / "verify-mode").exists() else "attested"
if mode == "fail":
    print(json.dumps({{"success": False, "checks": [{{"check": 2, "name": "the measurements", "status": "FAIL",
                                                     "problems": ["load: recomputed 3, measurements.json says 4"]}}]}}))
    sys.exit(1)
print(json.dumps({{"success": True, "attested": mode == "attested", "fingerprint_source": "x"}}))
"""

KEY = "ab" * 32


def make_zip(path: Path, rows=None, manifest=b'{"manifest": 1}', run_id="run-1"):
    digest = hashlib.sha256(manifest).hexdigest()
    seg = json.dumps({"entry": {"seq": 7, "type": "published", "manifest_sha256": digest}, "hash": "hh"}) + "\n"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("measurements.json", json.dumps({"measurements": rows if rows is not None else
                                                      [{"name": "vmax", "value": 3.31, "unit": "V"}]}))
        z.writestr("report-data.json", json.dumps({"study_id": run_id}))
        z.writestr("manifest.dsse.json", manifest)
        z.writestr("run-log-segment.jsonl", seg)
    return path


def setup(tmp: Path):
    ad = make(tmp, {})
    api = ad / "fake-api"
    api.write_text(STUB.format(python=sys.executable))
    api.chmod(api.stat().st_mode | stat.S_IEXEC)
    write_jsonl(ad / "docs" / "demo-ds" / "records" / "limit.jsonl",
                [{"kind": "limit", "id": "demo.abs.vmax", "doc": "demo-ds@1", "p": 3, "src": "table",
                  "min": 0, "max": 3.6, "unit": "V"}])
    return ad


def configure(ad: Path, monkeypatch, container: bool):
    from embarch_atlas import live
    real = live.settings
    monkeypatch.setattr(live, "settings", lambda d: {**real(d), "core_public_key": KEY})
    monkeypatch.setattr(studyfact, "container_mode", lambda root=Path("/"): container)


def write(ad, z, **kw):
    return measured.write_back(ad, [], fact="demo.abs.vmax", via="study", zip_path=str(z), measurement="vmax", **kw)


def shown(ad):
    by = measuredview.load(ad)
    return [measuredview.line(m) for m in by["demo.abs.vmax"]]


def test_a_zip_and_a_measurement_it_holds_write_a_via_study_fact(tmp_path):
    ad = setup(tmp_path)
    z = make_zip(tmp_path / "a.zip")
    out = write(ad, z)
    assert out.startswith("Wrote measured.demo-abs-vmax.z") and "run run-1" in out
    (rec,) = measured.load(ad)
    assert records.validate(rec) == []
    assert rec["via"] == "study" and rec["src"] == "study" and rec["value"] == 3.31 and rec["unit"] == "V"
    st = rec["study"]
    assert st["zip_sha256"] == hashlib.sha256(z.read_bytes()).hexdigest() and st["run_id"] == "run-1"
    assert st["run_log_entry"] == {"seq": 7, "hash": "hh", "type": "published"}
    assert "receipt" not in rec and "verified" not in json.dumps(rec)


def test_a_name_the_zip_lacks_is_refused_and_nothing_is_written(tmp_path):
    ad = setup(tmp_path)
    z = make_zip(tmp_path / "a.zip")
    out = measured.write_back(ad, [], fact="demo.abs.vmax", via="test", zip_path=str(z), measurement="nope")
    assert out.startswith("Refused:") and "nope" in out and "Nothing was written" in out
    assert measured.load(ad) == []
    out = write(ad, tmp_path / "missing.zip")
    assert out.startswith("Refused:") and measured.load(ad) == []
    assert write(ad, z, value="9").startswith("Refused:") and measured.load(ad) == []


def test_a_passing_verify_is_attested_in_container_mode_and_unprotected_outside(tmp_path, monkeypatch):
    ad = setup(tmp_path)
    write(ad, make_zip(tmp_path / "a.zip"))
    configure(ad, monkeypatch, container=True)
    assert "verified, attested" in shown(ad)[0] and "development evidence" not in shown(ad)[0]
    configure(ad, monkeypatch, container=False)
    assert "verified, fingerprint not protected here" in shown(ad)[0]
    (ad / "verify-mode").write_text("plain")
    configure(ad, monkeypatch, container=True)
    assert "fingerprint not protected here" in shown(ad)[0]


def test_a_missing_zip_and_a_failing_verify_are_unverified_with_the_reason(tmp_path, monkeypatch):
    ad = setup(tmp_path)
    z = make_zip(tmp_path / "a.zip")
    write(ad, z)
    configure(ad, monkeypatch, container=True)
    (ad / "verify-mode").write_text("fail")
    assert "unverified: check 2 (the measurements): load: recomputed 3" in shown(ad)[0]
    z.unlink()
    assert "unverified: the zip is absent" in shown(ad)[0]
    make_zip(z, rows=[{"name": "vmax", "value": 1}])
    assert "unverified: the zip at" in shown(ad)[0] and "not the one recorded" in shown(ad)[0]


def test_no_core_key_is_unverified(tmp_path, monkeypatch):
    ad = setup(tmp_path)
    write(ad, make_zip(tmp_path / "a.zip"))
    assert "unverified: no Core public key" in shown(ad)[0]


def test_container_mode_reads_the_mount(tmp_path):
    assert not studyfact.container_mode(tmp_path)
    f = tmp_path / studyfact.CONTAINER_TOML
    f.parent.mkdir(parents=True)
    f.write_text("not toml [")
    assert not studyfact.container_mode(tmp_path)
    f.write_text('name = "dev"\n')
    assert studyfact.container_mode(tmp_path)
