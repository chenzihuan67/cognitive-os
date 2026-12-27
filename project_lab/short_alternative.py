"""Replay the short synthetic phrases with the pinned isolated Vosk worker."""

import argparse
import json
from pathlib import Path

from media_lab.decode import pcm16
from media_lab.portable import digest, encoded, require
from media_lab.vosk_review import recognize
from project_lab.utterance_trial import samples, grade


def compare(tracks, folder):
    import numpy as np

    lines = []
    sources = []
    profiles = set()
    require(len(tracks) == 19)
    for pcm in tracks:
        # Half a second on either side keeps Vosk word boundaries inside the signal.
        data = pcm16(np.pad(pcm, 8000))
        sources.append(digest(data))
        profile, _, words = recognize(data, folder)
        profiles.add(profile)
        require(len(profiles) == 1, "worker changed")
        lines.append("".join(item["raw"] for item in words))
    return dict(
        profile=profiles.pop(),
        source=digest(encoded(sources)),
        zero_pad_each_end=8000,
        score=grade(lines),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_suite", type=Path)
    parser.add_argument("engine", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(samples(args.public_suite), args.engine)))
