"""Fixed synthetic qualification only. Never issue a model response to a caller."""

import json
from .portable import digest, encoded, require, unique

MAX_CLIP = 1 << 20
CHECKS = frozenset(
    {
        "appcontainer_token",
        "zero_capabilities",
        "positive_read",
        "job_membership",
        "single_process",
        "denied_read",
        "denied_write",
        "loopback_not_connected",
        "extra_process_denied",
    }
)


def cpu_session(weights):
    """Open only the pinned MobileNetV2 export, with the CPU provider."""
    from .real_vision import SIZE, SHA

    require(
        type(weights) is bytes and len(weights) == SIZE and digest(weights) == SHA,
        "unqualified weights",
    )
    import onnxruntime as ort

    ort.disable_telemetry_events()
    settings = ort.SessionOptions()
    settings.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    settings.intra_op_num_threads = 1
    settings.inter_op_num_threads = 1
    settings.enable_profiling = False
    provider = "CPUExecutionProvider"
    session = ort.InferenceSession(weights, sess_options=settings, providers=[provider])
    require(session.get_providers() == [provider])
    session.disable_fallback()
    return session


def qualify(blob, weights):
    """Compare a deterministic CPU run via a digest, without writable profile output."""
    from .decode import video
    from .real_vision import tensor
    import numpy as np

    require(
        type(blob) is bytes and 0 < len(blob) <= MAX_CLIP, "invalid synthetic input"
    )
    session = cpu_session(weights)
    provider = "CPUExecutionProvider"
    rows = []
    for time, frame in video(blob):
        require(len(rows) < 16 and frame.width <= 512 and frame.height <= 512)
        values = session.run(None, {"data": tensor(frame)})[0]
        require(values.shape == (1, 1000) and np.isfinite(values).all())
        rows.append((time, digest(values.astype("<f4").tobytes())))
    require(
        6 <= len(rows) <= 16 and len({x[1] for x in rows}) >= 2, "unvarying fixture"
    )
    return dict(
        frames=len(rows),
        classes=1000,
        provider=provider,
        clock=digest(encoded([x[0] for x in rows])),
        output=digest(encoded(rows)),
    )


def compare(payload, reference):
    """Only accept a complete typed receipt. Never echo worker-controlled data."""
    require(type(payload) is bytes and 0 < len(payload) <= 16384)
    rows = payload.splitlines()
    require(len(rows) == 2)
    try:
        probe, result = [json.loads(line, object_pairs_hook=unique) for line in rows]
    except (ValueError, RecursionError):
        raise ValueError("invalid isolation receipt") from None
    require(
        type(probe) is dict
        and set(probe) == {"checks", "limits", "network_error", "network_outcome"}
    )
    checks = probe["checks"]
    require(
        type(checks) is dict
        and set(checks) == CHECKS
        and all(x is True for x in checks.values())
    )
    from cognitive_os.worker_limits import MEMORY_BYTES, CPU_SECONDS

    require(
        encoded(probe["limits"])
        == encoded(
            dict(
                job_assigned=True,
                process_commit_bytes=MEMORY_BYTES,
                job_commit_bytes=MEMORY_BYTES,
                cpu_user_seconds=CPU_SECONDS,
                active_processes=1,
                kill_on_job_close=True,
                os_isolation_verified=False,
            )
        )
    )
    require(
        type(probe["network_error"]) is int
        and (probe["network_outcome"], probe["network_error"])
        in (("bounded_timeout", 0), ("access_denied", 10013))
    )
    if "lesson" in reference:
        require(
            reference.get("lesson_denied") is True
            and reference.get("lesson_read_only") is True
            and reference["lesson"].get("withdrawal_rejected") is True
        )
    if "notes" in reference:
        from project_lab.scratch import expected as notes_check

        require(
            "lesson" in reference
            and encoded(reference["notes"])
            == encoded(notes_check(reference["lesson"]["blue"]))
        )
    if "transition" in reference:
        from project_lab.transition_trial import validate

        require("lesson" in reference)
        validate(reference["transition"], reference["lesson"]["blue"])
    expected = dict(
        reference,
        post_inference_denied=True,
        source_read_only=True,
        other_subtitles_denied=True,
        subtitles_read_only=True,
    )
    require(
        type(result) is dict and encoded(result) == encoded(expected), "vision mismatch"
    )
    return dict(
        checks=checks,
        loopback=probe["network_outcome"],
        matched=reference["frames"],
        **(
            {
                "change_frames": reference["transition"]["encoded"],
                "change_orders": reference["transition"]["orders"],
                "change_withdrawal": reference["transition"]["withdrawn_refused"],
                "change_calls_after_index": reference["transition"]["post_index_calls"],
            }
            if "transition" in reference
            else {}
        ),
        **(
            dict(
                provisional_evidence=reference["notes"]["evidence"],
                blocked_after_withdrawal=reference["notes"]["stale_blocked"],
                temporary_closed=reference["notes"]["closed"],
            )
            if "notes" in reference
            else {}
        ),
        cpu_verified=True,
        reviewed_frames=reference["review"]["continuous"],
        correction_and_withdrawal=True,
        other_subtitles_denied=True,
        subtitles_read_only=True,
        post_inference_denied=True,
        source_read_only=True,
        **(
            {
                "in_memory_lessons": reference["lesson"]["images"],
                "lesson_read_only": True,
                "cross_lesson_denied": True,
                "lesson_withdrawal": True,
            }
            if "lesson" in reference
            else {}
        ),
    )


def exercise(video, subtitles):
    """Synthetic-only. Return no supplied text, identifiers, locations or embeddings."""
    from .locate import timeline
    from .transient import review

    with review(video, subtitles) as (lib, key):
        (row,) = lib.find("灯片段")
        require(row["channel"] == "subtitle" and row["item"] == key)
        old = lib.current()
        batch = timeline(
            lib, key, ["两盏灯谁先亮", "字幕和画面分别是什么颜色"], expected=old
        )
        order, check = batch["results"]
        require(order["answer"] in ("黄", "绿") and order["time"] == [0, 6000])
        color = order["answer"]
        require(
            check["answer"] == f"{color}|{color}|一致" and check["time"] == [1000, 2000]
        )
        require(check["evidence"]["frames"] == 8)
        new = lib.correct(key, row["unit"], 0, "复核记录")
        require(new != old and not lib.find("灯片段"))
        (edited,) = lib.find("复核记录")
        require(edited["revision"] == 1 and edited["status"] == "reviewed")
        lib.withdraw(key)
        require(not lib.find("复核记录"))
        with lib.transaction() as (db, doc):
            require(not doc["items"] and len(doc["denied"]) == 2)
            require(db.execute("SELECT count(*) FROM assets").fetchone() == (0,))
        return dict(
            first_yellow=color == "黄",
            continuous=batch["decoded"],
            checked=True,
            corrected=True,
            withdrawn=True,
        )
