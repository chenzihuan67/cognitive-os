"""Offline paired short-speech diagnostic. No transcript or correction is written."""

import argparse
import json
from pathlib import Path
import unicodedata

from media_lab.decode import speech_model, waveform
from media_lab.portable import digest, read, require, unique
from .xclip import confine

PIN = "4d40a7d2c7c5e2f2ef3d87171aea441721db75ef44f79357bec378cd1ca99491"
TERMS = ("出发", "准备好了", "开始", "蓝色门牌", "九点开门", "结束", "甲站")


def samples(root):
    import numpy as np

    raw = read(Path(__file__).with_name("utterances.json"))
    require(digest(raw) == PIN)
    tracks = {}
    for key, sha in json.loads(raw, object_pairs_hook=unique).items():
        data = read(root / key, 512 << 10)
        require(digest(data) == sha, "changed synthetic source")
        tracks[key] = waveform(data, "wav")
    original = tracks.pop("suite/M01/sound.wav")
    cropped = original[16000:40000]
    require(
        len(cropped) == 24000
        and not original[:16000].any()
        and not original[40000:].any()
    )
    # Diagnostic only. The original sample count would be unknown in production.
    n = len(tracks["phrases/sample6.wav"])
    restored = np.interp(
        np.linspace(0, len(cropped) - 1, n), np.arange(len(cropped)), cropped
    )
    return [
        original,
        cropped,
        restored.astype("float32"),
        *tracks.values(),
        np.zeros(24000, dtype="float32"),
        np.random.default_rng(4841).normal(0, 0.01, 24000).astype("float32"),
    ]


def decode(model, pcm, mode):
    require(mode in ("standard", "short_zh"))
    short = mode == "short_zh"
    segments, _ = model.transcribe(
        pcm,
        language="zh" if short else None,
        beam_size=5 if short else 1,
        temperature=0,
        vad_filter=not short,
        word_timestamps=not short,
        condition_on_previous_text=False,
    )
    return "".join(s.text for s in segments)


def grade(lines):
    def clean(t):
        return "".join(
            c for c in t if not (c.isspace() or unicodedata.category(c).startswith("P"))
        )

    require(len(lines) == 19)
    answers = ("甲站",) * 3 + TERMS * 2
    values = list(map(clean, lines))
    score = [
        "exact" if s == a else "wrong" if s else "empty"
        for s, a in zip(values[:17], answers, strict=True)
    ]
    return dict(
        m01=score[:3],
        speaker_one=score[3:10],
        speaker_two=score[10:17],
        exact_originals=score[3:].count("exact"),
        false_alarms=[bool(t) for t in values[17:]],
    )


def run(root, tag, weights):
    tracks = samples(root)
    model = speech_model(weights, tag)
    return {
        mode: grade([decode(model, x, mode) for x in tracks])
        for mode in ("standard", "short_zh")
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_suite", type=Path)
    parser.add_argument("tag", choices=("tiny", "base", "small"))
    parser.add_argument("weights", type=Path)
    args = parser.parse_args()
    confine()
    print(json.dumps(run(args.public_suite, args.tag, args.weights)))
