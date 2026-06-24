from __future__ import annotations

import argparse
import json
import mimetypes
import os
import subprocess
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import APP_VERSION
from .db import add_comment, archive_project, connect, get_project, init_db, list_projects, mark_project_as_resource, patch_project, reconcile_para_locations, stats
from .scanner import DEFAULT_DB, DEFAULT_ROOTS, scan_roots

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
OPENABLE_ROOTS = [Path("/path/to/dev"), Path("/path/to/work")]


class App:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        conn = connect(db_path)
        init_db(conn)
        reconcile_para_locations(conn)
        conn.close()

    def conn(self):
        return connect(self.db_path)


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            print("%s - %s" % (self.address_string(), format % args))

        def send_json(self, payload, status=HTTPStatus.OK) -> None:
            body = json.dumps(payload, indent=2).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_error_json(self, message: str, status=HTTPStatus.BAD_REQUEST) -> None:
            self.send_json({"error": message}, status)

        def read_json(self):
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length == 0:
                return {}
            return json.loads(self.rfile.read(length).decode())

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/meta":
                with app.conn() as conn:
                    self.send_json({"version": APP_VERSION, **stats(conn)})
                return
            if parsed.path == "/api/projects":
                query = parse_qs(parsed.query)
                with app.conn() as conn:
                    projects = list_projects(conn)
                status_filter = query.get("status", [""])[0]
                text_filter = query.get("q", [""])[0].lower()
                if status_filter:
                    projects = [item for item in projects if item["status"] == status_filter]
                for excluded_status in query.get("exclude_status", []):
                    projects = [item for item in projects if item["status"] != excluded_status]
                if text_filter:
                    projects = [item for item in projects if text_filter in item["name"].lower() or text_filter in item["summary"].lower()]
                self.send_json({"projects": projects})
                return
            if parsed.path.startswith("/api/projects/"):
                project_id = parsed.path.rsplit("/", 1)[-1]
                with app.conn() as conn:
                    project = get_project(conn, project_id)
                if not project:
                    self.send_json({"error": "project not found"}, HTTPStatus.NOT_FOUND)
                    return
                self.send_json({"project": project})
                return
            self.serve_static(parsed.path)

        def do_PATCH(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/projects/"):
                project_id = parsed.path.rsplit("/", 1)[-1]
                with app.conn() as conn:
                    project = patch_project(conn, project_id, self.read_json())
                if not project:
                    self.send_json({"error": "project not found"}, HTTPStatus.NOT_FOUND)
                    return
                self.send_json({"project": project})
                return
            self.send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/open-path":
                body = self.read_json()
                path = Path(body.get("path", "")).expanduser()
                try:
                    resolved = path.resolve(strict=True)
                except (OSError, RuntimeError):
                    self.send_error_json(f"path does not exist: {path}")
                    return
                if not any(resolved == root or root in resolved.parents for root in OPENABLE_ROOTS):
                    self.send_error_json(f"path is outside allowed project roots: {resolved}")
                    return
                subprocess.run(["/usr/bin/open", str(resolved)], check=False)
                self.send_json({"opened": str(resolved)})
                return
            if parsed.path == "/api/scan":
                body = self.read_json()
                roots = [Path(item).expanduser() for item in body.get("roots", [])] or DEFAULT_ROOTS
                self.send_json(scan_roots(app.db_path, roots))
                return
            if parsed.path.startswith("/api/projects/") and parsed.path.endswith("/archive"):
                project_id = parsed.path.split("/")[-2]
                try:
                    with app.conn() as conn:
                        project = archive_project(conn, project_id, self.read_json().get("reason", ""))
                except ValueError as exc:
                    self.send_error_json(str(exc))
                    return
                if not project:
                    self.send_json({"error": "project not found"}, HTTPStatus.NOT_FOUND)
                    return
                self.send_json({"project": project})
                return
            if parsed.path.startswith("/api/projects/") and parsed.path.endswith("/resource"):
                project_id = parsed.path.split("/")[-2]
                try:
                    with app.conn() as conn:
                        moved = mark_project_as_resource(conn, project_id)
                except ValueError as exc:
                    self.send_error_json(str(exc))
                    return
                if not moved:
                    self.send_json({"error": "project not found"}, HTTPStatus.NOT_FOUND)
                    return
                self.send_json({"resource": moved})
                return
            if parsed.path.startswith("/api/projects/") and parsed.path.endswith("/comments"):
                project_id = parsed.path.split("/")[-2]
                with app.conn() as conn:
                    project = add_comment(conn, project_id, self.read_json().get("body", ""))
                if not project:
                    self.send_json({"error": "project not found"}, HTTPStatus.NOT_FOUND)
                    return
                self.send_json({"project": project})
                return
            self.send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def serve_static(self, path: str) -> None:
            rel = "index.html" if path in {"", "/"} else path.lstrip("/")
            file_path = (STATIC / rel).resolve()
            if STATIC.resolve() not in file_path.parents and file_path != STATIC.resolve():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            if not file_path.exists() or not file_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            body = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mimetypes.guess_type(str(file_path))[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Birds Eye.")
    parser.add_argument("--db", default=os.environ.get("BIRDS_EYE_DB", str(DEFAULT_DB)))
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    parser.add_argument("--scan", action="store_true")
    args = parser.parse_args()
    db_path = Path(args.db)
    if args.scan:
        result = scan_roots(db_path)
        print(f"seeded {result['project_count']} projects")
    server = ThreadingHTTPServer((args.host, args.port), make_handler(App(db_path)))
    print(f"Birds Eye listening on http://{args.host}:{args.port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
