"""Shared local fake HTTP servers for offline tests (no external network)."""

import json
import http.server
import threading


class FakeServer:
    """A 127.0.0.1 HTTP server on a random port serving canned JSON routes.

    routes: {path: payload} or {path: (status, payload)}. Unlisted paths
    get 404. Runs in a daemon thread; call close() (addCleanup) to stop it.
    """

    def __init__(self, routes):
        routes = self.routes = dict(routes)

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                route = routes.get(self.path)
                if route is None:
                    status, payload = 404, {"error": "not found"}
                elif isinstance(route, tuple):
                    status, payload = route
                else:
                    status, payload = 200, route
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def port(self):
        return self.server.server_address[1]

    @property
    def root(self):
        return f"http://127.0.0.1:{self.port}"

    @property
    def v1(self):
        return f"http://127.0.0.1:{self.port}/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class _models_only_server:
    """Base for servers whose only meaningful route is .../models, where the
    payload may change between calls. Requests to other paths get 404."""

    def __init__(self, responder):
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path.rstrip("/").endswith("/models"):
                    status, payload = responder()
                else:
                    status, payload = 404, {"error": "not found"}
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def root(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def v1(self):
        return f"{self.root}/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class FlakyModelsServer(_models_only_server):
    """.../models returns HTTP 500 on the FIRST call, then a fixed payload.

    Simulates a backend that recovers between two consecutive clients
    (e.g. a discovery pass and the main fetch hitting the same endpoint):
    the first caller fails while the second succeeds.
    """

    def __init__(self, payload):
        state = {"hits": 0}

        def responder():
            state["hits"] += 1
            if state["hits"] == 1:
                return 500, {"error": "boom"}
            return 200, payload

        super().__init__(responder)


class ShiftingModelsServer(_models_only_server):
    """.../models serves a sequence of payloads, one per call (the last
    one repeats). For multi-run tests where the served model set changes
    between installer runs against the same URL."""

    def __init__(self, payloads):
        payloads = list(payloads)
        state = {"n": 0}

        def responder():
            i = min(state["n"], len(payloads) - 1)
            state["n"] += 1
            return 200, payloads[i]

        super().__init__(responder)
