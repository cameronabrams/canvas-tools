"""A small Canvas REST client: bearer auth, Link-header pagination, backoff.

Standard library only. See docs/canvas-api-notes.md, sections 1-3, for the
behavior this follows.
"""

import json
import random
import re
import secrets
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

    def _open(self, request, follow=True):
        if follow:
            return urllib.request.urlopen(request, timeout=self.timeout)
        return urllib.request.build_opener(_NoRedirect).open(request, timeout=self.timeout)

    def _same_host(self, url):
        a, b = urllib.parse.urlsplit(url), urllib.parse.urlsplit(self.base_url)
        return (a.scheme, a.netloc) == (b.scheme, b.netloc)

    def request(self, method, path, params=None, data=None, json_body=None):
        """Send one request; return (parsed JSON body, response headers)."""
        url = self._url(path)
        query = encode_params(params)
        if query:
            url += ("&" if "?" in url else "?") + query
        body = encode_params(data).encode() if data else None
        if json_body is not None:
            body = json.dumps(json_body).encode()
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(url, data=body, method=method)
            if json_body is not None:
                req.add_header("Content-Type", "application/json")
            req.add_header("Authorization", f"Bearer {self._token}")
            req.add_header("Accept", "application/json")
            req.add_header("User-Agent", USER_AGENT)
            try:
                with self._open(req) as resp:
                    raw = resp.read().decode("utf-8")
                    self._pace(resp.headers.get("X-Rate-Limit-Remaining"))
                    return (json.loads(raw) if raw.strip() else None), resp.headers
            except urllib.error.HTTPError as e:
                text = e.read().decode("utf-8", "replace")
                retryable = _is_throttled(e.code, text) or (method == "GET" and e.code >= 500)
                if retryable and attempt < self.max_retries:
                    self._sleep(self._backoff(attempt, e.headers.get("Retry-After")))
                    continue
                raise self._error(e, text, url) from None
        raise AssertionError("unreachable")

    PACE_BELOW = 200.0

    def _pace(self, remaining):
        """Slow down as the rate-limit quota runs low, before Canvas starts refusing."""
        try:
            left = float(remaining)
        except (TypeError, ValueError):
            return
        if left < self.PACE_BELOW:
            self._sleep(min(5.0, (self.PACE_BELOW - left) / 40))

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

    def graphql(self, query, variables=None):
        """POST /api/graphql; returns its data, or raises on any GraphQL error."""
        out = self.request("POST", "/api/graphql", json_body={"query": query, "variables": variables or {}})[0]
        errors = (out or {}).get("errors")
        if errors:
            raise CanvasError(200, "GraphQL: " + "; ".join(e.get("message", str(e)) for e in errors),
                              self._url("/api/graphql"))
        return (out or {}).get("data") or {}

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

    def upload_file(self, endpoint, local_path, name, content_type, params=None):
        """Canvas's three-step file upload; returns the file object.

        Step 2 goes to the upload URL Canvas hands out, usually a storage
        service on another host: it gets the signed upload params and the file,
        never the token. Confirmation (step 3) is fetched with the token only
        from the Canvas host itself.
        """
        with open(local_path, "rb") as f:
            data = f.read()
        pre = self.post(endpoint, dict(params or {}, name=name, size=len(data), content_type=content_type))
        body, ctype = _multipart(pre.get("upload_params") or {}, pre.get("file_param") or "file",
                                 name, data, content_type)
        target = pre["upload_url"]
        req = urllib.request.Request(target, data=body, method="POST")
        req.add_header("Content-Type", ctype)
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", USER_AGENT)
        try:
            with self._open(req, follow=False) as resp:
                status, headers, raw = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            if not 300 <= e.code < 400:
                text = e.read().decode("utf-8", "replace")[:300]
                raise CanvasError(e.code, f"file upload failed: {text}", target.split("?", 1)[0]) from None
            status, headers, raw = e.code, e.headers, b""
        try:
            result = json.loads(raw) if raw.strip() else {}
        except ValueError:
            result = {}
        location = headers.get("Location") or (result.get("location") if isinstance(result, dict) else None)
        if location and self._same_host(urllib.parse.urljoin(target, location)):
            return self.get(urllib.parse.urljoin(target, location))
        if isinstance(result, dict) and "id" in result:
            return result
        raise CanvasError(status, "file upload gave neither a file nor a Canvas confirmation URL",
                          target.split("?", 1)[0])

    def download(self, url, max_redirects=5):
        """The bytes behind a Canvas file URL.

        The token is sent only to the Canvas host; redirects to file storage
        are followed without it.
        """
        for _ in range(max_redirects + 1):
            req = urllib.request.Request(url)
            req.add_header("User-Agent", USER_AGENT)
            if self._same_host(url):
                req.add_header("Authorization", f"Bearer {self._token}")
            try:
                with self._open(req, follow=False) as resp:
                    return resp.read()
            except urllib.error.HTTPError as e:
                if 300 <= e.code < 400 and e.headers.get("Location"):
                    url = urllib.parse.urljoin(url, e.headers["Location"])
                    continue
                raise self._error(e, e.read().decode("utf-8", "replace"), url) from None
        raise CanvasError(310, "too many redirects", url.split("?", 1)[0])


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Hand 3xx responses back as HTTPError, so headers are never carried to another host."""

    def redirect_request(self, *args, **kwargs):
        return None


def _multipart(fields, file_field, filename, data, content_type):
    boundary = "canvas-tools-" + secrets.token_hex(16)
    quote = lambda s: str(s).replace("\\", "\\\\").replace('"', '\\"')
    out = []
    for key, value in fields.items():
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{quote(key)}"\r\n\r\n'
                   f"{value}\r\n".encode())
    out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{quote(file_field)}"; '
               f'filename="{quote(filename)}"\r\nContent-Type: {content_type}\r\n\r\n'.encode()
               + data + b"\r\n")
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"
