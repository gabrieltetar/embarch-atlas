import pytest


@pytest.fixture(autouse=True)
def _atlas_cache_in_tmp(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("EMBARCH_ATLAS_CACHE", str(tmp_path_factory.mktemp("atlas-cache")))


@pytest.fixture(autouse=True, scope="session")
def _no_user_git_config(tmp_path_factory):
    """The engineer's own git config stays out: with a `core.hooksPath` in it, a test that installs hooks writes them for every repository."""
    p = tmp_path_factory.mktemp("git-config") / "gitconfig"
    p.write_text("[user]\n\tname = t\n\temail = t@example.invalid\n[init]\n\tdefaultBranch = main\n")
    mp = pytest.MonkeyPatch()
    mp.setenv("GIT_CONFIG_GLOBAL", str(p))
    mp.setenv("GIT_CONFIG_NOSYSTEM", "1")
    yield
    mp.undo()
