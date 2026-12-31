"""Build a portable source trial from the Git index only, never from an instance."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED


def pack(output):
    root = Path(__file__).resolve().parents[1]
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root)

    entries = {"media_lab/models.json", "check_instance.py", "init_instance.py",
               "studio_kit/Start.cmd", "studio_kit/README.md", "studio_kit/ship_status.py"}
    names = git("ls-files", "-z", "--", "cognitive_os", "project_lab", "media_lab", "mini_center")
    for name in names.decode().split("\0"):
        p = Path(name)
        if p.suffix in (".py", ".js", ".css", ".html") and not p.name.startswith("test_"):
            entries.add(name)
    hashes = {}
    with ZipFile(output, "x") as archive:
        def add(name, raw):
            archive.writestr(ZipInfo(name), raw, compress_type=ZIP_DEFLATED)
            hashes[name] = hashlib.sha256(raw).hexdigest()
        for name in sorted(entries):
            data = git("show", ":" + name)
            if name == "studio_kit/Start.cmd":
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
                name = "Start.cmd"
            add(name, data)
        raw = json.dumps(hashes, sort_keys=True, indent=2).encode()
        add("manifest.json", raw)
        entry = git("show", ":studio_kit/start.py")
        if entry.count(b"@KIT_HASH@") != 1:
            raise ValueError("missing manifest anchor")
        add("studio_kit/start.py", entry.replace(b"@KIT_HASH@", hashlib.sha256(raw).hexdigest().encode()))


    # Run the extracted artifact without the checkout or site-packages.
    with tempfile.TemporaryDirectory() as tmp, ZipFile(output) as archive:
        folder = Path(tmp) / "独立 Studio"
        archive.extractall(folder)
        subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8",
                        "studio_kit/start.py", "--check"], cwd=folder, check=True,
                       stdin=subprocess.DEVNULL, timeout=60)


if __name__ == "__main__":
    pack(sys.argv[1])
