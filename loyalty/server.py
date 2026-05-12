"""Minimal REST server built on the stdlib http.server.

Routes are registered as (METHOD, path-pattern) -> handler. Path patterns may
contain ``{name}`` placeholders that are passed to the handler.
Handlers receive (path_params, body, query_params) and return (status, result_dict).
"""
import argparse
import json
import logging
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from loyalty._router import router
from loyalty.exceptions import HTTPException

log = logging.getLogger("loyalty.server")


# ---- Request handler ------------------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    server_version = "loyalty/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: D401
        log.info("%s - %s", self.address_string(), fmt % args)

    def _dispatch(self) -> None:
        parsed = urlsplit(self.path)
        match = router.route(self.command, parsed.path)
        if match is None:
            self._write(HTTPStatus.NOT_FOUND, {"error": "invalid endpoint"})
            return
        handler, path_params = match

        body = b"{}"
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            body = self.rfile.read(length)

        query_params = dict(parse_qsl(parsed.query))

        try:
            status, payload = handler(path_params, body, query_params)
        except HTTPException as e:
            self._write(e.status_code, {"error": e.detail})
        except Exception:
            log.exception("unhandled error")
            self._write(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "internal error"})
        else:
            self._write(status, payload)

    def _write(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None: self._dispatch()
    def do_POST(self) -> None: self._dispatch()
    def do_PUT(self) -> None: self._dispatch()
    def do_DELETE(self) -> None: self._dispatch()


def serve(host: str, port: int) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    httpd = ThreadingHTTPServer((host, port), _Handler)
    log.info("listening on http://%s:%d", host, port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log.info("shutting down")
        httpd.server_close()


def main() -> None:
    import loyalty.handler  # noqa: F401 — registers all routes via decorators
    p = argparse.ArgumentParser(description="Loyalty points REST server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8080)
    args = p.parse_args()
    serve(args.host, args.port)


if __name__ == "__main__":
    main()
