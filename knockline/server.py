"""Loopback-only, allowlisted static preview and read-only exported-session API."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

WEB = Path(__file__).resolve().parent.parent / "web"
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"), "/app.mjs": ("app.mjs", "text/javascript"),
          "/style.css": ("style.css", "text/css"), "/verify.mjs": ("verify.mjs", "text/javascript"),
          "/mark.svg": ("mark.svg", "image/svg+xml"), "/demo.json": ("demo.json", "application/json")}


def make_server(port=4220, session=None):
    # Snapshot is produced and verified before threads start; no cross-thread SQLite.
    snapshot = json.dumps(session, allow_nan=False).encode() if session else None

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/api/session" and snapshot:
                body, mime = snapshot, "application/json"
            elif path in ASSETS:
                file, mime = ASSETS[path]
                body = (WEB / file).read_bytes()
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                # Navigating away can close an in-flight static asset response.
                pass

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
