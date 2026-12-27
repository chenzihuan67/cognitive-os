"""Run an unmodified ImageNet MobileNetV2 graph on actual decoded test frames."""

import json
from pathlib import Path
import time
import tempfile
from .portable import require, digest, read
from .device import adapters, select

FRAMES = 32
NAME = "mobilenetv2-7.onnx"
SHA = "c1c513582d56afceff8516c73804e484c81c6a830712ab6d682253f4a3cd042f"
SIZE = 14246826
REV = "b055c14ebe95ca2df473547484e4d447867951ed"
URL = f"https://huggingface.co/onnxmodelzoo/mobilenetv2-7/resolve/{REV}/{NAME}"


def verify(path):
    data = read(path, SIZE)
    require(len(data) == SIZE and digest(data) == SHA, "unexpected vision weights")
    return data


def tensor(frame):
    import numpy as np
    from PIL import Image

    im = frame.to_image().resize((224, 224), Image.Resampling.BILINEAR)
    arr = np.asarray(im, dtype=np.float32) / 255
    arr = (arr - np.array([0.485, 0.456, 0.406], np.float32)) / np.array(
        [0.229, 0.224, 0.225], np.float32
    )
    return np.ascontiguousarray(arr.transpose(2, 0, 1)[None, ...])


def inputs(work):
    from .decode import video
    from .pilot_fixtures import movie, scene

    # A moving marker, a cup and a backpack. This only tests inference equivalence.
    batch = []
    for tag, start, end in (("T03", 0, 2000), ("V02", 1000, 2000)):
        path = work / (tag + ".mp4")
        movie(path, [scene(tag, t, start, end, None) for t in range(0, 2000, 125)])
        first = len(batch)
        for n, (span, frame) in enumerate(video(read(path), continuous=True)):
            a, b, num, den = span
            require(a * num * 8 == n * den and b * num * 8 == (n + 1) * den)
            batch.append(tensor(frame))
        require(len(batch) - first == 16)
    require(len(batch) == FRAMES)
    return batch


def verify_profile(events, provider):
    kernels = [
        e["args"].get("provider")
        for e in events
        if e.get("cat") == "Node" and e.get("args", {}).get("provider")
    ]
    require(
        len(kernels) >= 6 and set(kernels) == {provider},
        "missing device proof or CPU fallback",
    )
    return len(kernels)


def predict(data, batch, work, device=None):
    import numpy as np
    import onnxruntime as ort

    ort.disable_telemetry_events()
    provider = "CPUExecutionProvider" if device is None else "DmlExecutionProvider"
    require(provider in ort.get_available_providers(), "missing provider")
    opt = ort.SessionOptions()
    opt.enable_mem_pattern = False
    opt.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opt.intra_op_num_threads = 2
    opt.inter_op_num_threads = 1
    opt.enable_profiling = True
    opt.profile_file_prefix = str(work / provider)
    providers = [provider]
    if device is not None:
        opt.add_session_config_entry("session.disable_cpu_ep_fallback", "1")
        providers = [(provider, {"device_id": str(device)})]
    t = time.monotonic()
    session = ort.InferenceSession(data, sess_options=opt, providers=providers)
    require(session.get_providers()[0] == provider)
    session.disable_fallback()
    prep = time.monotonic() - t
    t = time.monotonic()
    pred = np.stack([session.run(None, {"data": x})[0][0] for x in batch])
    elapsed = time.monotonic() - t
    require(
        pred.shape == (FRAMES, 1000)
        and np.isfinite(pred).all()
        and np.max(np.ptp(pred, axis=0)) > 0.01
    )
    profile = Path(session.end_profiling())
    require(profile.parent == work)
    nodes = verify_profile(json.loads(read(profile, 16 << 20)), provider)
    require(nodes >= FRAMES, "missing runtime profile")
    stats = dict(
        provider=provider,
        profiled_nodes=nodes,
        frames=FRAMES,
        classes=1000,
        load_ms=round(prep * 1000),
        infer_ms=round(elapsed * 1000, 1),
    )
    if device is not None:
        from .windows_accept import inventory

        try:
            stats["free_mib_live"] = inventory().get("free_mib")
        except Exception:
            stats["free_mib_live"] = None
    return pred, stats


def check(path, use_gpu=False, *, projects=False):
    import numpy as np

    data = verify(path)
    with tempfile.TemporaryDirectory() as td:
        work = Path(td).resolve()
        batch = inputs(work)
        reference, base = predict(data, batch, work)
        result = dict(
            model="MobileNetV2 ImageNet", sha256=SHA, cpu=base, rtx3090="not_tested"
        )
        if use_gpu:
            idx = select(adapters())
            scores, gpu = predict(data, batch, work, idx)
            require(select(adapters()) == idx, "adapter changed")
            cosine = np.sum(scores * reference, axis=1) / (
                np.linalg.norm(scores, axis=1) * np.linalg.norm(reference, axis=1)
            )
            minimum = float(np.min(cosine))
            agreement = int(np.sum(scores.argmax(1) == reference.argmax(1)))
            result.update(
                adapter=idx,
                gpu=gpu,
                min_cosine=minimum,
                top1_matches=agreement,
                rtx3090="pass"
                if minimum >= 0.999 and agreement == FRAMES
                else "mismatch",
            )
        if projects:
            from project_lab.workbench_check import replay

            result["projects"] = {}
            for name, output in [("cpu", reference)] + (
                [("gpu", scores)] if result["rtx3090"] == "pass" else []
            ):
                try:
                    result["projects"][name] = replay(
                        work, batch, output, result[name]["provider"]
                    )
                except Exception as exc:
                    result["projects"][name] = dict(
                        status="unconfirmed", kind=type(exc).__name__
                    )
    require(not work.exists())
    return result


if __name__ == "__main__":
    import sys

    print(json.dumps(check(Path(sys.argv[1]).absolute()), indent=2))
