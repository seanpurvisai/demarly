import shutil

import pytest

from demarly.config import REPO_ROOT
from demarly.password_hash import PasswordHash
from demarly.scripts import init_env as script

PASSWORD = "a long enough password"


@pytest.fixture
def root(tmp_path):
    shutil.copy(REPO_ROOT / ".env.example", tmp_path / ".env.example")
    return tmp_path


def answer(monkeypatch, *replies):
    queue = list(replies)
    monkeypatch.setattr(script, "getpass", lambda _: queue.pop(0))


def values(root):
    lines = (root / ".env").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def test_fills_the_required_values_once(root, monkeypatch):
    answer(monkeypatch, PASSWORD, PASSWORD)
    assert script.init_env(root) == ["OWNER_PASSWORD_HASH", "SECRETS_KEY", "POSTGRES_PASSWORD"]
    first = values(root)
    hashed = first["OWNER_PASSWORD_HASH"]
    assert hashed[0] == hashed[-1] == "'"
    assert PasswordHash.parse(hashed.strip("'")).verify(PASSWORD)

    # A second run asks nothing and changes nothing.
    assert script.init_env(root) == []
    assert values(root) == first


def test_keeps_values_that_are_already_set(root, monkeypatch):
    (root / ".env").write_text("SECRETS_KEY=mine\nPOSTGRES_PASSWORD=\n", encoding="utf-8")
    answer(monkeypatch, PASSWORD, PASSWORD)
    assert script.init_env(root) == ["OWNER_PASSWORD_HASH", "POSTGRES_PASSWORD"]
    assert values(root)["SECRETS_KEY"] == "mine"


@pytest.mark.parametrize("replies", [(PASSWORD, "something else"), ("short", "short")])
def test_a_refused_password_writes_nothing(root, monkeypatch, replies):
    answer(monkeypatch, *replies)
    with pytest.raises(SystemExit):
        script.init_env(root)
    assert not (root / ".env").exists()


def test_prints_names_but_no_secrets(root, monkeypatch, capsys):
    answer(monkeypatch, PASSWORD, PASSWORD)
    original = script.init_env
    monkeypatch.setattr(script, "init_env", lambda: original(root))
    script.main()
    out = capsys.readouterr().out
    assert "SECRETS_KEY" in out
    assert not any(
        values(root)[k].strip("'") in out for k in ("OWNER_PASSWORD_HASH", "SECRETS_KEY", "POSTGRES_PASSWORD")
    )
