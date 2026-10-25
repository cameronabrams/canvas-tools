"""A local HTTP server that imitates just enough of Canvas for the tests."""

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GOOD_TOKEN = "1234~goodtokenvalue"


class FakeCanvas:
    """Serve `routes` ({path: list-or-dict}); lists are paginated by per_page."""

    def __init__(self, routes, throttle_first=0):
        self.routes = routes
        self.throttle_remaining = throttle_first
        self.requests = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                fake.handle(self)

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
        for k, v in headers:
            h.send_header(k, v)
        h.send_header("Content-Length", str(len(raw)))
        h.end_headers()
        h.wfile.write(raw)

    def handle(self, h):
        parsed = urllib.parse.urlparse(h.path)
        query = urllib.parse.parse_qs(parsed.query)
        self.requests.append((parsed.path, query, h.headers.get("Authorization")))
        if h.headers.get("Authorization") != f"Bearer {GOOD_TOKEN}":
            return self._send(h, 401, {"errors": [{"message": "Invalid access token."}]},
                              [("WWW-Authenticate", 'Bearer realm="canvas-lms"')])
        if self.throttle_remaining:
            self.throttle_remaining -= 1
            return self._send(h, 429, {"message": "Rate Limit Exceeded"})
        path = parsed.path.removeprefix("/api/v1/")
        if path not in self.routes:
            return self._send(h, 404, {"errors": [{"message": "The specified resource does not exist."}]})
        data = self.routes[path]
        if callable(data):
            data = data(query)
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
