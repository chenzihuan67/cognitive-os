"""Create a minimal private instance alongside the public checkout."""
import argparse
from pathlib import Path
from tempfile import NamedTemporaryFile
import os

from check_instance import check_instance


def initialize(directory):
    root = directory.resolve()
    checkout = Path(__file__).resolve().parent
    if root == checkout or checkout in root.parents or root in checkout.parents:
        raise ValueError("choose a private instance outside the checkout")
    root.mkdir(parents=True, exist_ok=True)
    config = root / "instance.toml"
    if not config.exists():
        with NamedTemporaryFile(dir=root, delete=False) as stream:
            pending = Path(stream.name)
            stream.write(b"schema_version = 1\n")
        try:
            try:
                os.link(pending, config)
            except FileExistsError:
                pass
        finally:
            pending.unlink()
    check_instance(config)
    for name in ("collections", "projects"):
        (root / name).mkdir(exist_ok=True)
    return config


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        print(initialize(args.directory))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")
