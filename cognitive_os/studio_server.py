"""Separate opt-in owner session on an ephemeral loopback port."""
import base64
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sqlite3
import webbrowser

from init_instance import initialize
from .studio import Studio
from . import studio_tools as tools
from .vault_candidate import plain
from .private_state import state_database


def dispatch(app, action, args):
    if action == "diagnostics":
        return tools.diagnostics()
    if action == "submit" and args.get("kind") == "import":
        # Local desktop picker only. Reject any attempt to pass a client path.
        tools.require(not args.get("data"), "导入不得附带文件内容")
    if action == "submit":
        args["raw"] = base64.b64decode(args.pop("data"),validate=True)
    if action == "result":
        suffix, raw = app.result(**args)
        return dict(suffix=suffix,data=base64.b64encode(raw).decode())
    methods = dict(project=app.project, submit=app.submit, run=app.run, decide=app.decide,
                   close=app.close_project, draft=app.draft, snapshot=app.snapshot, describe=tools.describe)
    return methods[action](**args)


def server(app):
    key = secrets.token_urlsafe(32)
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(30)

        def log_message(self,*args):
            pass

        def send(self,status,body,mime="application/json"):
            self.send_response(status)
            self.send_header("Content-Type",mime+"; charset=utf-8")
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Security-Policy",
                "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                "img-src blob:; media-src blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)

        def valid(self):
            return self.headers.get_all("Host") == [host]

        def do_GET(self):
            assets = {"/":("studio.html","text/html"), "/studio.js":("studio.js","application/javascript"),
                      "/studio.css":("studio.css","text/css")}
            if not self.valid() or self.path not in assets:
                return self.send(404,b"{}")
            name,mime = assets[self.path]
            self.send(200,Path(__file__).with_name(name).read_bytes(),mime)

        def do_POST(self):
            if not (self.valid() and self.path == "/api" and self.headers.get_all("Origin")==["http://"+host]
                    and self.headers.get("Content-Type") == "application/json"
                    and secrets.compare_digest(self.headers.get("X-Session","").encode(),key.encode())
                    and "Transfer-Encoding" not in self.headers):
                return self.send(403,b"{}")
            try:
                length, = self.headers.get_all("Content-Length",[])
                tools.require(0 < int(length) <= 12<<20,"请求过大")
                request = json.loads(self.rfile.read(int(length)))
                result = dispatch(app,request["action"],request["args"])
                body = json.dumps(result,ensure_ascii=False).encode()
            except Exception as exc:
                msg = str(exc)[:180] if type(exc) in (ValueError, tools.FinishedTextError) else type(exc).__name__
                return self.send(400,json.dumps({"error":msg}).encode())
            self.send(200,body)
    http = ThreadingHTTPServer(("127.0.0.1",0), Handler)
    host = "127.0.0.1:"+str(http.server_port)
    return http,"http://"+host+"/#"+key


def main():
    base = plain(Path(os.environ.get("LOCALAPPDATA",Path.home())).absolute())
    root = base / "CognitiveOS-Studio-v1"
    if root.exists() or root.is_symlink():
        plain(root)
        plain(root/"instance.toml")
        plain(root/".cognitive-os"/"studio.sqlite3")
        config = root/"instance.toml"
    else:
        root.mkdir(mode=0o700)
        config = initialize(root)
    app = Studio(config)
    lock = state_database(config,"studio-session.sqlite3")
    with closing(sqlite3.connect(lock,timeout=0)) as lease:
        lease.execute("BEGIN IMMEDIATE")
        app.recover()
        http,url = server(app)
        with http:
            print("仅限本人和可信副本。关闭窗口会中断服务。请勿分享会话链接。",root,flush=True)
            print(url,flush=True)
            webbrowser.open(url)
            try:
                http.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
