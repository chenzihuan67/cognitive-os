"""Launch the default private dashboard without a persistent console window."""
import os
from pathlib import Path
import subprocess
import sys
import webbrowser
from http.client import HTTPConnection
import json

from cognitive_os.queue import JobQueue
from cognitive_os.services import log_path, port_open


def main():
    if os.name != "nt":
        raise RuntimeError("this launcher is for Windows")
    checkout = Path(__file__).resolve().parent
    root = checkout.parent.parent
    instance = root / "Instances/personal/instance.toml"
    url = "http://127.0.0.1:8765/"
    if port_open(8765):
        connection = HTTPConnection("127.0.0.1", 8765, timeout=5)
        try:
            connection.request("GET", "/api/status")
            response = connection.getresponse()
            data = json.loads(response.read(1024 * 1024))
            if response.status != 200 or data.get("instance") != str(instance.parent):
                raise ValueError("port 8765 occupied by a different service")
        finally:
            connection.close()
        webbrowser.open(url)
        return
    JobQueue(instance)
    with log_path(instance, "dashboard").open("ab") as out:
        subprocess.Popen([sys.executable, "-u", "-m", "cognitive_os.cli",
                          "dashboard", str(instance), "--root", str(root),
                          "--disk", "C:/", "--disk", "D:/", "--disk", "E:/", "--open"],
                         cwd=checkout, stdin=subprocess.DEVNULL, stdout=out,
                         stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
                         shell=False)
    print("Dashboard launched. If the browser does not open, see", log_path(instance, "dashboard"))


if __name__ == "__main__":
    main()
