"""One ephemeral IPv4 loopback endpoint, explicit credential, bounded frames."""
import json
import secrets
import socket
import socketserver
import threading
from contextlib import contextmanager


def unique(items):
    data = dict(items)
    if len(data)!=len(items):
        raise ValueError("duplicate field")
    return data


def exchange(port, token, tool, args):
    with socket.create_connection(("127.0.0.1",port),timeout=8) as sock:
        payload = json.dumps([token, tool, args]).encode()+b"\n"
        if len(payload)>8192:
            raise ValueError("oversize")
        sock.sendall(payload)
        with sock.makefile("rb") as stream:
            return json.loads(stream.readline(32768))


@contextmanager
def serve(owner, token=None):
    import re
    if token is None:
        token = secrets.token_hex(32)
    if not re.fullmatch("[0-9a-f]{64}",token):
        raise ValueError("require a fresh random 256-bit lab secret")

    class Handler(socketserver.StreamRequestHandler):
        timeout = 2

        def handle(self):
            from .owner import result, uid
            reply = result(uid(),"denied","unauthorized")
            try:
                line = self.rfile.readline(8193)
                if len(line)<=8192 and line.endswith(b"\n"):
                    key,tool,args = json.loads(line.decode(),object_pairs_hook=unique)
                    if type(key) is str and secrets.compare_digest(token,key):
                        reply = owner.call(tool,args)
            except (ValueError,TypeError,RecursionError,OSError):
                pass
            try:
                self.wfile.write(json.dumps(reply).encode()+b"\n")
            except OSError:
                pass

    with socketserver.TCPServer(("127.0.0.1",0),Handler) as server:
        worker = threading.Thread(target=server.serve_forever,args=(0.05,),daemon=True)
        worker.start()
        try:
            yield server.server_address[1], token
        finally:
            server.shutdown()
            worker.join()
