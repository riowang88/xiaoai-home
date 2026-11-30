import importlib
import os

import pytest


@pytest.fixture()
def control(monkeypatch):
    monkeypatch.setenv("CONTROL_ALLOWED_HOSTS", "10.0.0.5")
    monkeypatch.setenv("CONTROL_TOKEN", "t")
    import control as mod

    return importlib.reload(mod)


def test_musicnest_url_is_allowed(control):
    url = "http://10.0.0.5:8080/api/play/kuwo/228908?key=abc-123_X&quality=lossless"
    assert control.check_url(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.5:8080/a'; reboot; '",   # breaks out of the shell quote
        "http://10.0.0.5:8080/$(reboot)",
        "http://10.0.0.5:8080/`reboot`",
        'http://10.0.0.5:8080/a"b',                # breaks the JSON
        "http://10.0.0.5:8080/a b",
        "http://10.0.0.5:8080/a\\b",
        "http://evil.example/x.mp3",                     # host not allowed
        "file:///etc/shadow",
        "ftp://10.0.0.5/x",
        None,
        "http://10.0.0.5/" + "a" * 3000,
    ],
)
def test_dangerous_or_foreign_urls_are_refused(control, url):
    assert control.check_url(url) is not None


def test_empty_allowlist_refuses_everything(monkeypatch):
    monkeypatch.setenv("CONTROL_ALLOWED_HOSTS", "")
    import control as mod

    mod = importlib.reload(mod)
    assert mod.check_url("http://10.0.0.5/x") is not None


def test_token_file_wins(monkeypatch, tmp_path):
    f = tmp_path / "tok"
    f.write_text("from-file\n")
    monkeypatch.setenv("CONTROL_TOKEN_FILE", str(f))
    monkeypatch.setenv("CONTROL_TOKEN", "from-env")
    import control as mod

    assert importlib.reload(mod).TOKEN == "from-file"
    os.environ.pop("CONTROL_TOKEN_FILE", None)
