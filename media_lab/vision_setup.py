"""Stage one public, pinned model for the optional Windows check. No account or model APIs."""

import sys
from pathlib import Path
from .real_vision import NAME, SHA, SIZE, URL, verify
from .portable import require, digest
from .library import publish_file


def stage(target):
    import urllib.request

    target = Path(target).absolute()
    path = target / NAME
    if not path.exists():
        with urllib.request.urlopen(URL, timeout=90) as r:
            require(r.url.startswith("https://"))
            data = r.read(SIZE + 1)
        require(len(data) == SIZE and digest(data) == SHA)
        publish_file(path, data)
    verify(path)
    return path


if __name__ == "__main__":
    print(stage(sys.argv[1]).name)
