"""A small Canvas REST client: bearer auth, Link-header pagination, backoff.

Standard library only. See docs/canvas-api-notes.md, sections 1-3, for the
behaviour this follows.
"""

import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "canvas-tools (+https://github.com/cameronabrams/canvas-tools)"


class CanvasError(Exception):
    def __init__(self, status, message, url=None):
        super().__init__(f"HTTP {status}: {message}" + (f" ({url})" if url else ""))
        self.status = status
        self.url = url


class AuthError(CanvasError):
    """The token was rejected: expired, deleted, or for another Canvas domain."""


def encode_params(params):
    """Encode params, expanding list values to repeated keys (include[]=a&include[]=b)."""
    if not params:
        return ""
    items = params.items() if isinstance(params, dict) else params
    pairs = []
    for key, value in items:
        if isinstance(value, (list, tuple)):
            pairs.extend((key, v) for v in value)
        elif isinstance(value, bool):
            pairs.append((key, "true" if value else "false"))
        elif value is not None:
            pairs.append((key, value))
    return urllib.parse.urlencode(pairs)


_LINK_RE = re.compile(r'<([^>]+)>\s*;\s*rel="([^"]+)"')


def parse_link_header(header):
    """{'next': url, 'last': url, ...} from an RFC 5988 Link header."""
    if not header:
        return {}
    return {rel: url for url, rel in _LINK_RE.findall(header)}


def looks_like_canvas(base_url, timeout=15):
    """True if base_url serves the Canvas API.

    Asked without a token, Canvas answers /api/v1/users/self with a JSON 401 and
    its own x-canvas-meta / x-request-context-id headers. A landing page or a
    vanity domain that only links to Canvas (canvas.drexel.edu) does not.
    """
    req = urllib.request.Request(base_url.rstrip("/") + "/api/v1/users/self",
                                 headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            headers = resp.headers
    except urllib.error.HTTPError as e:
        headers = e.headers
    except (urllib.error.URLError, OSError):
        return False
    return bool(headers.get("x-canvas-meta") or headers.get("x-request-context-id"))


def _is_throttled(status, body):
    # The docs say "429 Forbidden (Rate Limit Exceeded)"; older Canvas sent 403.
    return status == 429 or (status == 403 and "rate limit exceeded" in body.lower())


class Canvas:
    def __init__(self, base_url, token, max_retries=6, timeout=60, sleep=time.sleep):
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.max_retries = max_retries
        self.timeout = timeout
        self._sleep = sleep

    def __repr__(self):
        # Never let the token reach a log or traceback through repr().
        return f"Canvas({self.base_url!r})"

    def _url(self, path):
        if path.startswith(("https://", "http://")):
            return path
        if not path.startswith("/api/"):
            path = "/api/v1/" + path.lstrip("/")
        return self.base_url + path

    def _open(self, request):
        return urllib.request.urlopen(request, timeout=self.timeout)

    def request(self, method, path, params=None, data=None):
        """Send one request; return (parsed JSON body, response headers)."""
        url = self._url(path)
        query = encode_params(params)
        if query:
            url += ("&" if "?" in url else "?") + query
        body = encode_params(data).encode() if data else None
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(url, data=body, method=method)
            req.add_header("Authorization", f"Bearer {self._token}")
            req.add_header("Accept", "application/json")
            req.add_header("User-Agent", USER_AGENT)
            try:
                with self._open(req) as resp:
                    raw = resp.read().decode("utf-8")
                    return (json.loads(raw) if raw.strip() else None), resp.headers
            except urllib.error.HTTPError as e:
                text = e.read().decode("utf-8", "replace")
                retryable = _is_throttled(e.code, text) or (method == "GET" and e.code >= 500)
                if retryable and attempt < self.max_retries:
                    self._sleep(self._backoff(attempt, e.headers.get("Retry-After")))
                    continue
                raise self._error(e, text, url) from None
        raise AssertionError("unreachable")

    @staticmethod
    def _backoff(attempt, retry_after=None):
        if retry_after:
            try:
                return float(retry_after)
            except ValueError:
                pass
        return min(60.0, 2 ** attempt) + random.uniform(0, 1)

    @staticmethod
    def _error(e, text, url):
        try:
            payload = json.loads(text)
            errors = payload.get("errors") or payload.get("message") or text
            message = json.dumps(errors) if not isinstance(errors, str) else errors
        except (ValueError, AttributeError):
            message = text[:300]
        # Strip the query string: it may carry student IDs, and is never needed here.
        url = url.split("?", 1)[0]
        if e.code == 401 and e.headers.get("WWW-Authenticate"):
            return AuthError(
                401,
                "token rejected (expired, deleted, or issued for a different "
                "Canvas domain); run: canvas-tools auth login",
                url,
            )
        return CanvasError(e.code, message, url)

    def get(self, path, params=None):
        return self.request("GET", path, params)[0]

    def post(self, path, data=None):
        return self.request("POST", path, data=data)[0]

    def put(self, path, data=None):
        return self.request("PUT", path, data=data)[0]

    def delete(self, path, params=None):
        return self.request("DELETE", path, params)[0]

    def get_all(self, path, params=None, per_page=100):
        """GET every page of a list endpoint, following rel="next" exactly as given."""
        params = dict(params or {})
        params.setdefault("per_page", per_page)
        results = []
        url, query = path, params
        while url:
            page, headers = self.request("GET", url, query)
            if isinstance(page, dict):
                # A few endpoints wrap their list, e.g. {"quizzes": [...]}.
                raise CanvasError(200, f"expected a list from {path}, got an object")
            results.extend(page or [])
            url = parse_link_header(headers.get("Link")).get("next")
            query = None  # the next URL already carries every parameter
        return results

    def whoami(self):
        return self.get("users/self")
