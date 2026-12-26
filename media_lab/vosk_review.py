"""Optional offline second opinion. Fixed upstream Linux x86-64 archives only."""

from importlib.metadata import version
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from .library import unit
from .portable import (
    MAX_UNITS,
    digest,
    encoded,
    label,
    number,
    require,
    unique,
    path_check,
)

ENGINE = "25e025093c4399d7278f543568ed8cc5460ac3a4bf48c23673ace1e25d26619f"
MODEL = "3af8b0e7e0f835ae9d414ce5df580237a3cfb08d586c9fbbb0f7ff29ad5b14ba"
LIMIT = 121 * 16000 * 2


def decode_words(body, samples):
    require(type(body) is bytes and 0 < len(body) <= 262144)
    try:
        tokens = json.loads(body, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise ValueError("invalid speech result") from None
    require(type(tokens) is list and len(tokens) <= MAX_UNITS)
    rows = []
    prev = 0
    for token in tokens:
        require(type(token) is list and len(token) == 3)
        a, b, word = token
        require(
            number(a) and number(b) and prev <= a < b <= samples and label(word, 128)
        )
        rows.append(unit("speech", word, [a, b, 1, 16000]))
        prev = b
    return rows


def recognize(pcm, folder):
    """No model resolution from media, environment, manifests or command strings."""
    require(
        sys.platform == "linux"
        and type(pcm) is bytes
        and 0 < len(pcm) <= LIMIT
        and len(pcm) % 2 == 0
    )
    from cognitive_os.worker_transport import run_worker

    revision = digest(
        encoded(
            [
                "vosk-cn/1",
                ENGINE,
                MODEL,
                version("av"),
                version("numpy"),
                version("cffi"),
            ]
        )
    )
    with TemporaryDirectory(prefix="media-review-") as work:
        result = run_worker(
            [
                sys.executable,
                "-I",
                "-B",
                str(Path(__file__).with_name("vosk_worker.py").resolve()),
                str(path_check(folder, True)),
            ],
            cwd=Path(work),
            input=pcm,
            env=dict(
                HOME=work, TMPDIR=work, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1"
            ),
            timeout=60,
            stdout_limit=262144,
        )
        require(result.returncode == 0, "speech worker unavailable")
    return (
        "media-extract/2:" + revision,
        MODEL,
        decode_words(result.stdout, len(pcm) // 2),
    )
