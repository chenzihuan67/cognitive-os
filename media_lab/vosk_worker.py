"""One-shot Linux lab worker. Accept PCM16 only and return word timings."""

import importlib.util
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile


def main(folder):
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit(2)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from cognitive_os.linux_worker_policy import apply_linux_policy
    from media_lab.vosk_review import ENGINE, MODEL, LIMIT
    from media_lab.portable import digest, read, require

    info = apply_linux_policy()
    require(info["filter_loaded"] and info["architecture"] == "x86_64")
    clip = sys.stdin.buffer.read(LIMIT + 1)
    require(0 < len(clip) <= LIMIT and len(clip) % 2 == 0)
    wheel = read(folder / "runtime.whl", 7173758)
    archive = read(folder / "small.zip", 43898754)
    require(digest(wheel) == ENGINE and digest(archive) == MODEL)
    # The parent owns this fresh temporary cwd even on timeout. Only load the
    # exact upstream bindings and shared object, never package entry points.
    runtime = Path("engine")
    runtime.mkdir(mode=0o700)
    with ZipFile(BytesIO(wheel)) as z:
        for name in ("vosk_cffi.py", "libvosk.so"):
            (runtime / name).write_bytes(z.read("vosk/" + name))
    base = "vosk-model-small-cn-0.22"
    with ZipFile(BytesIO(archive)) as z:
        require(sum(x.file_size for x in z.infolist()) < 160 << 20)
        for entry in z.infolist():
            if entry.is_dir():
                continue
            path = Path(entry.filename)
            require(path.parts[0] == base and ".." not in path.parts)
            dest = runtime / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as f:
                f.write(z.read(entry))
    spec = importlib.util.spec_from_file_location("vosk_cffi", runtime / "vosk_cffi.py")
    bindings = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bindings)
    ffi = bindings.ffi
    lib = ffi.dlopen(str(runtime / "libvosk.so"))
    lib.vosk_set_log_level(-1)
    model = lib.vosk_model_new(str(runtime / base).encode())
    require(model != ffi.NULL)
    words = []

    def collect(raw):
        require(raw != ffi.NULL)
        result = json.loads(ffi.string(raw))
        for word in result.get("result", []):
            words.append(
                [round(word["start"] * 16000), round(word["end"] * 16000), word["word"]]
            )

    try:
        rec = lib.vosk_recognizer_new(model, 16000)
        require(rec != ffi.NULL)
        try:
            lib.vosk_recognizer_set_words(rec, 1)
            for i in range(0, len(clip), 4000):
                block = clip[i : i + 4000]
                done = lib.vosk_recognizer_accept_waveform(rec, block, len(block))
                require(done in (0, 1))
                if done:
                    collect(lib.vosk_recognizer_result(rec))
            collect(lib.vosk_recognizer_final_result(rec))
        finally:
            lib.vosk_recognizer_free(rec)
    finally:
        lib.vosk_model_free(model)
    sys.stdout.write(json.dumps(words, ensure_ascii=True))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(2)
    main(Path(sys.argv[1]))
