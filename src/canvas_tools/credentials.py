"""Obtaining, storing and resolving the Canvas API token.

A token is resolved, first match wins, from:

1. ``CANVAS_API_TOKEN`` in the environment (for scripts and CI);
2. the OS keyring, if the optional ``keyring`` package is installed and has a
   working backend;
3. ``~/.config/canvas-tools/credentials.json``, readable only by its owner.

Tokens are stored per Canvas base URL, so a production and a beta/test
instance can each have their own. The base URL itself is resolved from
``--base-url``, then ``CANVAS_BASE_URL``, then the default saved at login.
"""

import json
import os
import stat
from pathlib import Path

KEYRING_SERVICE = "canvas-tools"
DEFAULT_BASE_URL = "https://drexel.instructure.com"


class CredentialError(Exception):
    pass


def config_dir():
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "canvas-tools"


def credentials_path():
    return config_dir() / "credentials.json"


def normalize_base_url(url):
    url = url.strip().rstrip("/")
    if not url.startswith(("https://", "http://")):
        url = "https://" + url
    return url


def mask(token):
    """Show just enough of a token to tell two apart."""
    if len(token) <= 8:
        return "*" * len(token)
    return f"{token[:4]}…{token[-4:]}"


# ── keyring (optional) ────────────────────────────────────────────────────────

def _keyring():
    """The keyring module if it has a usable backend, else None."""
    try:
        import keyring
        from keyring.backends import fail
    except ImportError:
        return None
    backend = keyring.get_keyring()
    if isinstance(backend, fail.Keyring) or getattr(backend, "priority", 0) <= 0:
        return None
    return keyring


# ── credentials file ──────────────────────────────────────────────────────────

def _read_file():
    path = credentials_path()
    if not path.exists():
        return {}
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise CredentialError(
            f"{path} is readable by other users (mode {stat.filemode(mode)}); "
            f"fix it with: chmod 600 {path}"
        )
    return json.loads(path.read_text())


def _write_file(data):
    path = credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    # Create with 0600 from the start, so the token is never briefly world-readable.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.chmod(path, 0o600)


# ── public API ────────────────────────────────────────────────────────────────

def resolve_base_url(cli_value=None):
    if cli_value:
        return normalize_base_url(cli_value)
    if os.environ.get("CANVAS_BASE_URL"):
        return normalize_base_url(os.environ["CANVAS_BASE_URL"])
    saved = _read_file().get("default_base_url")
    return normalize_base_url(saved) if saved else DEFAULT_BASE_URL


def resolve_token(base_url):
    """Return (token, source), or raise CredentialError with what to do."""
    token = os.environ.get("CANVAS_API_TOKEN")
    if token:
        return token.strip(), "environment (CANVAS_API_TOKEN)"
    kr = _keyring()
    if kr is not None:
        token = kr.get_password(KEYRING_SERVICE, base_url)
        if token:
            return token, f"keyring ({type(kr.get_keyring()).__name__})"
    token = _read_file().get("tokens", {}).get(base_url)
    if token:
        return token, str(credentials_path())
    raise CredentialError(
        f"no Canvas API token for {base_url}; run: canvas-tools auth login"
    )


def save_token(base_url, token, use_keyring=True):
    """Store the token and make base_url the default. Returns where it went."""
    data = _read_file()
    data["default_base_url"] = base_url
    kr = _keyring() if use_keyring else None
    if kr is not None:
        kr.set_password(KEYRING_SERVICE, base_url, token)
        data.get("tokens", {}).pop(base_url, None)
        where = f"keyring ({type(kr.get_keyring()).__name__})"
    else:
        data.setdefault("tokens", {})[base_url] = token
        where = str(credentials_path())
    _write_file(data)
    return where


def delete_token(base_url):
    """Remove any stored token for base_url. Returns the places it was removed from."""
    removed = []
    kr = _keyring()
    if kr is not None and kr.get_password(KEYRING_SERVICE, base_url):
        kr.delete_password(KEYRING_SERVICE, base_url)
        removed.append("keyring")
    data = _read_file()
    if data.get("tokens", {}).pop(base_url, None):
        _write_file(data)
        removed.append(str(credentials_path()))
    return removed
