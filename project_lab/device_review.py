"""Fixed, public synthetic checks for an isolated user-initiated Windows run."""

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from media_lab import device, real_vision, vision
from media_lab.decode import PINS
from media_lab.portable import digest, read, require

GROUPS = {
    "grants": [
        "studio_lessons.Studio." + t
        for t in (
            "test_only_requested_live_vectors_ever_reach_the_reader",
            "test_pending_cannot_read_after_accept_or_cancel",
            "test_revoke_while_preview_is_returning",
            "test_expiry_shared_across_two_lesson_sessions",
            "test_closed_session_forgets_bindings_before_reuse",
        )
    ],
    "sampling": [
        "reel_coverage.Timeline.test_direct_equivalence_and_shared_revocation",
        "reel_coverage.Timeline.test_touching_cuts_and_grants_both_exclude_partial_frames",
    ],
    "recovery": [
        "indexes.Catalog.test_content_rebuild_never_reactivates_retirement",
        "indexes.Catalog.test_recovery_back_to_the_same_path_also_changes_the_binding",
        "lesson_preview.Preview.test_restore_does_not_revive_preview",
    ],
    "teaching": [
        "studio_lessons.Studio.test_paired_preview_decodes_each_source_once",
        "studio_lessons.Counters.test_shared_harm_is_one_case",
        "lesson_preview.Outcome.test_regression_even_if_net_correct_is_unchanged",
    ],
}


def run_tests(kind):
    suite = unittest.defaultTestLoader.loadTestsFromNames(
        ["project_lab.test_" + name for name in GROUPS[kind]]
    )
    r = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
    return dict(
        status="pass"
        if r.wasSuccessful() and not r.skipped and r.testsRun == len(GROUPS[kind])
        else "unconfirmed",
        total=r.testsRun,
        failed=len(r.errors) + len(r.failures),
        skipped=len(r.skipped),
    )


class Pictures(vision.Onnx):
    """Only the two pinned image graphs. No text model or tokenizer."""

    def __init__(self, tag, raw, folder, index):
        import onnxruntime as ort

        size, sha = PINS[tag]["files"]["onnx/vision_model_quantized.onnx"]
        require(len(raw) == size and digest(raw) == sha)
        self.tag = tag
        self.dimension = 768 if tag == "siglip" else 512
        ort.disable_telemetry_events()
        self.provider = (
            "CPUExecutionProvider" if index is None else "DmlExecutionProvider"
        )
        require(self.provider in ort.get_available_providers(), "provider unavailable")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.enable_mem_pattern = False
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.enable_profiling = True
        options.profile_file_prefix = str(folder / self.provider)
        providers = [self.provider]
        if index is not None:
            options.add_session_config_entry("session.disable_cpu_ep_fallback", "1")
            providers = [(self.provider, {"device_id": str(index)})]
        self.session = ort.InferenceSession(
            raw, sess_options=options, providers=providers
        )
        self.session.disable_fallback()
        require(self.session.get_providers()[0] == self.provider)
        (self.key,) = self.session.get_inputs()

    def _run(self, mode, name, arr):
        require(mode == "vision")
        output = "pooler_output" if self.tag == "siglip" else name
        return self.session.run([output], {self.key.name: arr[None, ...]})[0][0]

    def sample(self, folder, frames):
        import numpy as np

        vectors = np.stack([self.image(image) for image in frames])
        require(
            vectors.shape == (len(frames), self.dimension)
            and np.isfinite(vectors).all()
            and np.max(np.ptp(vectors, axis=0)) > 1e-4
        )
        norm = np.linalg.norm(vectors, axis=1)
        require(np.isfinite(norm).all() and np.all(norm > 0))
        profile = Path(self.session.end_profiling())
        require(profile.parent == folder)
        nodes = real_vision.verify_profile(
            json.loads(read(profile, 64 << 20)), self.provider
        )
        require(nodes >= len(frames))
        return vectors / norm[:, None], dict(
            provider=self.provider,
            nodes=nodes,
            frames=len(frames),
            dimension=self.dimension,
        )


def compare(tag, path, *, gpu):
    import numpy as np
    from media_lab.pilot_fixtures import scene

    require(type(gpu) is bool and tag in ("openclip32", "siglip"))
    raw = read(path, PINS[tag]["files"]["onnx/vision_model_quantized.onnx"][0])
    frames = [
        scene(name, t, 0, 2000, None)
        for name in ("T03", "V02")
        for t in (0, 500, 1000, 1500)
    ]
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        vectors, stats = Pictures(tag, raw, root, None).sample(root, frames)
        row = dict(status="cpu_only", cpu=stats)
        if gpu:
            from media_lab.windows_accept import inventory, quiet_sample

            index = device.select(device.adapters())
            require(quiet_sample(inventory, 0) is not None, "busy")
            actual, execution = Pictures(tag, raw, root, index).sample(root, frames)
            minimum = float(np.min(np.sum(vectors * actual, axis=1)))
            row.update(
                gpu=execution,
                min_cosine=minimum,
                status="pass" if minimum >= 0.995 else "mismatch",
            )
    require(not root.exists())
    return row


def worker(case, cache):
    if case in GROUPS:
        return run_tests(case)
    from media_lab.windows_accept import inventory, quiet_sample

    device.select(device.adapters())
    if quiet_sample(inventory, 0) is None:
        return dict(status="busy")
    if case == "project":
        data = real_vision.check(cache / real_vision.NAME, use_gpu=True, projects=True)
        from .one_windows import replayed

        ok = data["rtx3090"] == "pass" and all(
            replayed(data["projects"].get(k), provider)
            for k, provider in (
                ("cpu", "CPUExecutionProvider"),
                ("gpu", "DmlExecutionProvider"),
            )
        )
        return dict(status="pass" if ok else "unconfirmed", vision=data)
    return compare(case, cache / (case + ".onnx"), gpu=True)
