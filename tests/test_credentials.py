import io
import os
import stat

import pytest

from canvas_tools import cli, credentials

from fake_canvas import GOOD_TOKEN, FakeCanvas


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("CANVAS_API_TOKEN", raising=False)
    monkeypatch.delenv("CANVAS_BASE_URL", raising=False)
    monkeypatch.setattr(credentials, "_keyring", lambda: None)


@pytest.fixture
def fake():
    f = FakeCanvas({
        "users/self": {"id": 7, "name": "Prof"},
        "users/7/user_generated_tokens": [
            # The shape drexel.instructure.com returns: no hint, a visible prefix.
            {"token_hint": "", "visible_token": "9999~zzzzz...", "purpose": "other", "expires_at": None},
            {"token_hint": "", "visible_token": GOOD_TOKEN[:11] + "...", "purpose": "canvas-tools",
             "expires_at": "2027-06-30T00:00:00Z"},
        ],
    })
    yield f
    f.close()


def login(fake, monkeypatch, token):
    monkeypatch.setattr("sys.stdin", io.StringIO(token + "\n"))
    return cli.main(["--base-url", fake.base_url, "auth", "login", "--token-stdin"])


def test_login_saves_token_owner_only(fake, monkeypatch):
    assert login(fake, monkeypatch, GOOD_TOKEN) == 0
    path = credentials.credentials_path()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert credentials.resolve_base_url() == fake.base_url
    assert credentials.resolve_token(fake.base_url)[0] == GOOD_TOKEN


def test_login_rejects_bad_token_and_saves_nothing(fake, monkeypatch):
    assert login(fake, monkeypatch, "wrong") == 1
    assert not credentials.credentials_path().exists()


def test_status_shows_expiry_and_masks_token(fake, monkeypatch, capsys):
    login(fake, monkeypatch, GOOD_TOKEN)
    capsys.readouterr()
    assert cli.main(["auth", "status"]) == 0
    out = capsys.readouterr().out
    assert "2027-06-30" in out and "Prof" in out
    assert GOOD_TOKEN not in out


def test_environment_overrides_stored_token(fake, monkeypatch):
    login(fake, monkeypatch, GOOD_TOKEN)
    monkeypatch.setenv("CANVAS_API_TOKEN", "from-env")
    assert credentials.resolve_token(fake.base_url) == ("from-env", "environment (CANVAS_API_TOKEN)")


def test_world_readable_file_is_refused(fake, monkeypatch):
    login(fake, monkeypatch, GOOD_TOKEN)
    os.chmod(credentials.credentials_path(), 0o644)
    with pytest.raises(credentials.CredentialError, match="chmod 600"):
        credentials.resolve_token(fake.base_url)


def test_logout_forgets_token(fake, monkeypatch):
    login(fake, monkeypatch, GOOD_TOKEN)
    assert cli.main(["auth", "logout"]) == 0
    with pytest.raises(credentials.CredentialError, match="auth login"):
        credentials.resolve_token(fake.base_url)


def test_login_refuses_a_url_that_is_not_canvas(monkeypatch, tmp_path):
    # A plain web server standing in for a landing page such as canvas.drexel.edu.
    import http.server, threading
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr("sys.stdin", io.StringIO(GOOD_TOKEN + "\n"))
        url = f"http://127.0.0.1:{srv.server_port}"
        assert cli.main(["--base-url", url, "auth", "login", "--token-stdin"]) == 1
    finally:
        srv.shutdown()
    assert not credentials.credentials_path().exists()


def test_expiry_note():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 25, tzinfo=timezone.utc)
    assert "never" in cli._expiry_note(None, now)
    assert "in 6 days: make a new token" in cli._expiry_note("2026-12-31T05:00:00Z", now)
    assert "EXPIRED" in cli._expiry_note("2026-12-01T00:00:00Z", now)
