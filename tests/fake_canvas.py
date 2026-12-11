"""A local HTTP server that imitates just enough of Canvas for the tests."""

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GOOD_TOKEN = "1234~goodtokenvalue"
OPEN_PATHS = ("/upload/", "/download/")   # file storage: no token expected, raw bodies


class Raw:
    """A non-JSON response from an app: status, headers, bytes."""

    def __init__(self, status, headers=(), body=b""):
        self.status, self.headers, self.body = status, list(headers), body


class Error(Exception):
    """Raised by an app for a Canvas error response."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


class FakeCanvas:
    """Serve `routes` ({path: list-or-dict}); lists are paginated by per_page.

    Or pass `app`, a callable (method, path, query, form) -> body, raising
    KeyError for an unknown route, for a fake that keeps state across requests.
    """

    def __init__(self, routes=None, throttle_first=0, app=None):
        self.routes = routes or {}
        self.app = app
        self.throttle_remaining = throttle_first
        self.rate_remaining = None          # sent as X-Rate-Limit-Remaining when set
        self.requests = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                fake.handle(self)

            do_POST = do_PUT = do_DELETE = do_GET

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()

    def _send(self, h, status, body, headers=()):
        raw = json.dumps(body).encode()
        h.send_response(status)
        h.send_header("Content-Type", "application/json")
        h.send_header("X-Request-Context-Id", "fake")
        if self.rate_remaining is not None:
            h.send_header("X-Rate-Limit-Remaining", str(self.rate_remaining))
        for k, v in headers:
            h.send_header(k, v)
        h.send_header("Content-Length", str(len(raw)))
        h.end_headers()
        h.wfile.write(raw)

    def handle(self, h):
        parsed = urllib.parse.urlparse(h.path)
        query = urllib.parse.parse_qs(parsed.query)
        length = int(h.headers.get("Content-Length") or 0)
        raw = h.rfile.read(length) if length else b""
        is_open = parsed.path.startswith(OPEN_PATHS)
        if is_open:
            form = {"_raw": raw, "_ctype": h.headers.get("Content-Type", "")}
        elif h.headers.get("Content-Type", "").startswith("application/json"):
            form = {"_json": json.loads(raw)}
        else:
            form = urllib.parse.parse_qs(raw.decode(), keep_blank_values=True) if raw else {}
        self.requests.append((parsed.path, query, h.headers.get("Authorization")))
        self.methods = getattr(self, "methods", []) + [h.command]
        if not is_open and h.headers.get("Authorization") != f"Bearer {GOOD_TOKEN}":
            return self._send(h, 401, {"errors": [{"message": "Invalid access token."}]},
                              [("WWW-Authenticate", 'Bearer realm="canvas-lms"')])
        if self.throttle_remaining:
            self.throttle_remaining -= 1
            return self._send(h, 429, {"message": "Rate Limit Exceeded"})
        path = parsed.path.removeprefix("/api/v1/")
        try:
            if self.app is not None:
                data = self.app(h.command, path, query, form)
            else:
                data = self.routes[path]
                if callable(data):
                    data = data(query)
        except KeyError:
            return self._send(h, 404, {"errors": [{"message": "The specified resource does not exist."}]})
        except Error as e:
            return self._send(h, e.status, {"errors": [{"message": e.message}]})
        if isinstance(data, Raw):
            h.send_response(data.status)
            for k, v in data.headers:
                h.send_header(k, v)
            h.send_header("Content-Length", str(len(data.body)))
            h.end_headers()
            h.wfile.write(data.body)
            return None
        if not isinstance(data, list):
            return self._send(h, 200, data)
        per_page = int(query.get("per_page", ["10"])[0])
        page = int(query.get("page", ["1"])[0])
        chunk = data[(page - 1) * per_page: page * per_page]
        links = []
        if page * per_page < len(data):
            q = dict(query, page=[str(page + 1)])
            links.append(f'<{self.base_url}{parsed.path}?{urllib.parse.urlencode(q, doseq=True)}>; rel="next"')
        return self._send(h, 200, chunk, [("Link", ", ".join(links))] if links else [])
