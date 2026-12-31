"""Tiny deterministic RGB projection. No private files or downloaded models."""

import base64
import json
import os
from pathlib import Path


def check(provider):
    import numpy as np
    import onnxruntime as ort

    ort.disable_telemetry_events()
    if provider not in ort.get_available_providers():
        raise ValueError("missing runtime")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    opts.inter_op_num_threads = 1
    opts.enable_mem_pattern = False
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    if provider != "CPUExecutionProvider":
        opts.add_session_config_entry("session.disable_cpu_ep_fallback", "1")
    weights = base64.b64decode(
        Path(__file__).with_name("rgb.onnx.b64").read_bytes().strip(), validate=True
    )
    session = ort.InferenceSession(weights, providers=[provider], sess_options=opts)
    if session.get_providers()[0] != provider:
        raise ValueError("fallback")
    session.disable_fallback()
    rgb = np.array([[1, 0, 0], [0, 0, 1], [0, 1, 0], [1, 1, 1]] * 4, dtype=np.float32)
    results = session.run(["scores"], {"rgb": rgb})[0]
    if not np.array_equal(
        results, np.array([[1, -1], [-1, 1], [0, 0], [0, 0]] * 4, dtype=np.float32)
    ):
        raise ValueError("projection mismatch")
    return {"provider": provider, "synthetic_rows": len(results), "matched": True}


if __name__ == "__main__":
    print(
        json.dumps(
            check("DmlExecutionProvider" if os.name == "nt" else "CPUExecutionProvider")
        )
    )
