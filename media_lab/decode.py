"""Trusted public fixtures only. Inputs are bounded byte snapshots, never URLs."""

import io
import json
import time
from pathlib import Path

from .library import unit
from .portable import MAX_UNITS, digest, encoded, read, require

VIDEO = ("mp4", "mov")
PHOTO = ("jpg", "jpeg", "png")
AUDIO = ("wav", "flac")
SUB = ("srt", "vtt")
PINS = json.loads(Path(__file__).with_name("models.json").read_text(encoding="utf-8"))


def checked_model(folder, tag):
    spec = PINS[tag]
    for name, (size, sha) in spec["files"].items():
        b = read(Path(folder) / Path(name).name, size)
        require(len(b) == size and digest(b) == sha, "unqualified local model")
    return spec


SPEECH_PROFILES = {"tiny": "asr", "base": "asr-base", "small": "asr-small"}


def speech_tag(model):
    tag = "tiny" if model is None else model
    require(type(tag) is str and tag in SPEECH_PROFILES, "unsupported speech model")
    return SPEECH_PROFILES[tag]


def speech_model(folder, model=None):
    """Load precisely the verified snapshot. Never consult an accompanying program."""
    spec = PINS[speech_tag(model)]
    files = {}
    for name, (size, sha) in spec["files"].items():
        blob = read(Path(folder) / name, size)
        require(len(blob) == size and digest(blob) == sha, "unqualified speech model")
        files[name] = blob
    # Use the library defaults for these specific exports. In files mode
    # faster-whisper may otherwise read a local, unverified preprocessing file.
    files["preprocessor_config.json"] = b"{}"
    import onnxruntime as ort

    ort.disable_telemetry_events()
    from faster_whisper import WhisperModel

    return WhisperModel(
        "local-verified",
        files=files,
        device="cpu",
        compute_type="int8",
        cpu_threads=2,
        local_files_only=True,
    )


def profile(assets, *, speech=None, speech_model_id=None, scene_marks=False):
    from importlib.metadata import version

    kind = assets[0]["kind"]
    require(
        type(scene_marks) is bool and (not scene_marks or kind in VIDEO),
        "scene marks require video",
    )
    require(kind in (*VIDEO, *PHOTO, *AUDIO, *SUB, "txt"), "unsupported source")
    require(
        len(assets) == 1 or kind in VIDEO and assets[1]["kind"] in SUB,
        "only video plus captions",
    )
    deps = []
    if kind in VIDEO + AUDIO:
        deps.append("av")
    if kind in PHOTO:
        deps.append("Pillow")
    if kind in SUB or len(assets) == 2:
        deps.append("pysubs2")
    require(
        speech_model_id is None or speech, "a speech model needs its local directory"
    )
    if speech:
        require(kind in VIDEO + AUDIO)
        deps += ["faster-whisper", "ctranslate2"]
    if kind in AUDIO:
        require(speech, "explicit pinned local speech model required")
    return "media-extract/2:" + digest(
        encoded(
            [
                [(d, version(d)) for d in deps],
                PINS[speech_tag(speech_model_id)]["rev"] if speech else None,
                # Existing recipes stay byte-identical without the optional clock.
                *(["five-display-marks/1"] if scene_marks else []),
            ]
        )
    )


def captions(kind, blob, asset):
    require(len(blob) <= 1 << 20)
    text = blob.decode("utf-8-sig")
    if kind == "txt":
        return [unit("text", s) for s in text.splitlines() if s.strip()]
    import pysubs2

    subs = pysubs2.SSAFile.from_string(text, format_=kind)
    return [
        unit("subtitle", s.plaintext, [s.start, s.end, 1, 1000], asset)
        for s in subs
        if s.plaintext.strip()
    ]


def opened(blob, fmt):
    import av

    def reject(*args):
        raise ValueError("external media access denied")

    return av.open(
        io.BytesIO(blob),
        format=fmt,
        mode="r",
        io_open=reject,
        options={
            "enable_drefs": "0",
            "use_absolute_path": "0",
            "protocol_whitelist": "pipe",
        },
    )


def video(blob, *, targets=None, continuous=False, scene_marks=False):
    """Yield periodic and luminance-change samples or replay exactly selected PTS.
    The pilot accepts only zero-origin streams with trustworthy frame durations.
    """
    import numpy as np

    require(
        type(scene_marks) is bool
        and (not scene_marks or (targets is None and not continuous)),
        "incompatible frame selection",
    )
    start = time.monotonic()
    require(b"ftyp" == blob[4:8], "self-contained MP4/MOV required")
    with opened(blob, "mov") as c:
        require(len(c.streams) <= 4 and len(c.streams.video) == 1, "one video stream")
        s = c.streams.video[0]
        cc = s.codec_context
        require(
            s.start_time == 0 and s.duration and 0 < s.duration * s.time_base <= 120,
            "unknown origin or duration",
        )
        require(
            0 < cc.width <= 3840
            and 0 < cc.height <= 2160
            and cc.name in ("h264", "hevc", "mpeg4", "av1", "mjpeg")
        )
        cc.thread_count = 2
        last = -1
        last_sent = -1
        prev = None
        expected_start = 0
        mark = 1
        second = 0
        rotation = None
        pixels = 0
        for n, frame in enumerate(c.decode(s)):
            pixels += frame.width * frame.height
            require(
                n < 7200 and pixels <= 1_200_000_000 and time.monotonic() - start < 90,
                "decode budget",
            )
            require(
                frame.pts is not None
                and last < frame.pts
                and frame.duration
                and frame.duration > 0
                and frame.time_base == s.time_base
                and frame.rotation in (-180, -90, 0, 90, 180)
                and rotation in (None, frame.rotation)
                and frame.width == cc.width
                and frame.height == cc.height,
                "ambiguous frame clock, geometry or orientation",
            )
            rotation = frame.rotation
            last = frame.pts
            t = frame.pts * frame.time_base
            require(t < 120)
            span = [
                last,
                last + frame.duration,
                s.time_base.numerator,
                s.time_base.denominator,
            ]
            if continuous:
                require(targets is None)
                take = True
            elif targets is None:
                y = (
                    frame.reformat(width=64, height=36, format="gray")
                    .to_ndarray()
                    .astype(np.int16)
                )
                changed = prev is not None and np.abs(y - prev).mean() >= 25
                prev = y
                take = changed or t >= second
                if t >= second:
                    second = int(t) + 1
            else:
                take = last in targets
            if scene_marks:
                # Use integer stream ticks. Keep periodic and scene-change frames
                # in the same decode pass. Adjacent marks cannot share a frame.
                require(last == expected_start, "discontinuous scene clock")
                expected_start = span[1]
                if mark < 10 and mark * s.duration < 10 * expected_start:
                    require(10 * last <= mark * s.duration, "missing scene frame")
                    take = True
                    mark += 2
                    require(
                        mark >= 10 or mark * s.duration >= 10 * expected_start,
                        "scene marks share a frame",
                    )
            if take:
                yield span, displayed(frame)
                last_sent = last
        require(
            last >= 0 and (not s.frames or s.frames == n + 1),
            "empty or incomplete video",
        )
        if scene_marks:
            require(
                mark == 11 and expected_start == s.duration, "incomplete scene clock"
            )
        if targets is None and last_sent != last:
            yield span, displayed(frame)


def displayed(frame):
    if not frame.rotation:
        return frame
    import av
    import numpy as np

    # FFmpeg describes a counter-clockwise display transform. Keep the original
    # media clock separate. Never rotate a decoded frame a second time.
    pixels = np.rot90(frame.to_ndarray(format="rgb24"), frame.rotation // 90)
    return av.VideoFrame.from_ndarray(np.ascontiguousarray(pixels), format="rgb24")


def photo(blob, kind):
    from PIL import Image

    with Image.open(io.BytesIO(blob), formats=("JPEG", "PNG")) as p:
        require(
            p.format == ("PNG" if kind == "png" else "JPEG")
            and p.width * p.height <= 12_000_000
            and getattr(p, "n_frames", 1) == 1
            and p.getexif().get(274, 1) == 1,
            "unsupported image geometry",
        )
        return p.convert("RGB")


def frames(asset, blob, units):
    kind = asset["kind"]
    if kind in PHOTO:
        yield 0, photo(blob, kind)
    elif kind in VIDEO:
        todo = {
            u["span"][0]: (i, u["span"])
            for i, u in enumerate(units)
            if u["channel"] == "frame"
        }
        for span, f in video(blob, targets=todo):
            n, expected = todo.pop(span[0])
            require(expected == span, "replay clock drift")
            yield n, f.to_image()
        require(not todo, "missing frame")


def waveform(blob, kind):
    import av
    import numpy as np

    samples = []
    length = 0
    source_samples = 0
    source_rate = None
    with opened(blob, "mov" if kind in VIDEO else kind) as c:
        require(len(c.streams.audio) == 1, "one audio stream")
        s = c.streams.audio[0]
        require(s.start_time in (0, None))
        rs = av.AudioResampler(format="fltp", layout="mono", rate=16000)
        for f in c.decode(s):
            # The resampler can buffer samples. Check original timestamps
            # against the input sample count, never the emitted 16 kHz chunks.
            if source_rate is None:
                source_rate = f.sample_rate
            require(
                f.pts is not None
                and f.time_base is not None
                and f.time_base > 0
                and f.samples > 0
                and f.sample_rate == source_rate
                and source_rate > 0
                and f.pts * f.time_base * source_rate == source_samples,
                "audio gap or ambiguous sample clock",
            )
            source_samples += f.samples
            require(source_samples <= 120 * source_rate, "audio duration budget")
            for chunk in rs.resample(f):
                samples.append(chunk.to_ndarray().flatten())
                length += chunk.samples
                require(length <= 120 * 16000)
        samples.extend(p.to_ndarray().flatten() for p in rs.resample(None))
    require(samples)
    pcm = np.concatenate(samples)
    require(np.isfinite(pcm).all() and len(pcm) <= 121 * 16000)
    return pcm


def pcm16(pcm):
    import numpy as np

    return np.rint(np.clip(pcm * 32768, -32768, 32767)).astype("<i2").tobytes()


def transcribe(blob, kind, folder, *, model_id=None, track=None):
    import numpy as np

    pcm = waveform(blob, kind)
    if track is not None:
        # One canonical digest for the full track, independent of the mux,
        # model, language and transcript boundaries. No second decode.
        track.append(digest(pcm16(pcm)))
    if np.max(np.abs(pcm)) < 1e-6:
        return []
    model = speech_model(folder, model_id)
    segments, _ = model.transcribe(
        pcm,
        beam_size=1,
        temperature=0,
        vad_filter=True,
        condition_on_previous_text=False,
        word_timestamps=True,
    )
    result = []
    for segment in segments:
        a, b = round(segment.start * 16000), round(segment.end * 16000)
        require(0 <= a < b <= len(pcm), "transcription clock")
        if segment.text.strip():
            result.append(unit("speech", segment.text.strip(), [a, b, 1, 16000]))
    return result


def extract(
    assets, blobs, *, speech=None, speech_model_id=None, track=None, scene_marks=False
):
    kind = assets[0]["kind"]
    blob = blobs[0]
    require(
        type(scene_marks) is bool and (not scene_marks or kind in VIDEO),
        "scene marks require video",
    )
    result = []
    if kind in VIDEO:
        stream = video(blob, scene_marks=True) if scene_marks else video(blob)
        result = [unit("frame", span=span) for span, _ in stream]
        if len(blobs) == 2:
            subs = captions(assets[1]["kind"], blobs[1], 1)
            end = result[-1]["span"]
            require(
                subs
                and all(u["span"][1] * end[3] <= end[1] * end[2] * 1000 for u in subs),
                "caption mismatch",
            )
            result.extend(subs)
    elif kind in PHOTO:
        photo(blob, kind)
        result = [unit("image")]
    elif kind not in AUDIO:
        result = captions(kind, blob, 0)
    if speech:
        result.extend(
            transcribe(blob, kind, speech, model_id=speech_model_id, track=track)
        )
    require(0 < len(result) <= MAX_UNITS, "no evidence or over budget")
    return result
