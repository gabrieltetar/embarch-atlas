import pytest


@pytest.fixture(autouse=True)
def _atlas_cache_in_tmp(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("EMBARCH_ATLAS_CACHE", str(tmp_path_factory.mktemp("atlas-cache")))
