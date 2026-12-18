"""Small loopback-only form server; each request owns a SQLite connection."""
import secrets
import sqlite3
from contextlib import closing
from html import escape
from pathlib import Path
from urllib.parse import parse_qsl
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer, make_server

ROOT = Path(__file__).resolve().parent
TOKEN = secrets.token_urlsafe(32)
HIDDEN = f'<input type="hidden" name="token" value="{TOKEN}">'


class LocalServer(ThreadingMixIn, WSGIServer):
    # Spare browser connections must not block page requests or shutdown.
    daemon_threads = True


def serve(port, filename, initialize, render, submit):
    dbpath = ROOT / filename
    with closing(sqlite3.connect(dbpath)) as db:
        initialize(db)

    def application(env, start):
        path = env["PATH_INFO"]
        status, mime, headers = "200 OK", "text/html; charset=utf-8", []
        try:
            if env.get("HTTP_HOST") != f"127.0.0.1:{port}":
                raise ValueError("Open the local address printed in the terminal.")
            with closing(sqlite3.connect(dbpath)) as db:
                db.execute("pragma foreign_keys=on")
                if env["REQUEST_METHOD"] == "GET" and path == "/style.css":
                    mime, body = "text/css", (ROOT / "style.css").read_text(encoding="utf-8")
                elif env["REQUEST_METHOD"] == "GET":
                    body = render(db, path)
                elif env["REQUEST_METHOD"] == "POST":
                    size = int(env.get("CONTENT_LENGTH") or 0)
                    if not 0 < size <= 32768:
                        raise ValueError("Invalid form size.")
                    form = dict(parse_qsl(env["wsgi.input"].read(size).decode(), keep_blank_values=True))
                    if form.pop("token", "") != TOKEN:
                        raise ValueError("Reload this page and try again.")
                    headers.append(("Location", submit(db, path, form)))
                    status, body = "303 See Other", ""
                else:
                    status, body = "405 Method Not Allowed", "Method not supported."
        except KeyError:
            status, body = "404 Not Found", '<p>Page not found. <a href="/">Return home</a></p>'
        except ValueError as exc:
            status = "400 Bad Request"
            body = ('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">'
                    '<link rel="stylesheet" href="/style.css"><main><h1>Could not save</h1>'
                    f'<p>{escape(str(exc))}</p><p>Go back to correct the form or <a href="/">return home</a>.</p></main>')
        start(status, headers + [("Content-Type", mime), ("Cache-Control", "no-store"),
                                 ("X-Frame-Options", "DENY")])
        return [body.encode("utf-8")]

    with make_server("127.0.0.1", port, application, server_class=LocalServer) as httpd:
        print(f"Open http://127.0.0.1:{port}  (Ctrl+C to stop)", flush=True)
        httpd.serve_forever()
