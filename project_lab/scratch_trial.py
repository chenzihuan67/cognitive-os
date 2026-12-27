"""Compare two temporary study sessions on the same public captioned videos."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import threading

from media_lab.pilot_fixtures import movie, scene, srt
from media_lab.portable import read, require
from project_lab.scratch import temporary


def inputs(base):
    media = base / "sample.mp4"
    side = base / "cue.srt"
    jobs = []
    for tag, text in zip(
        ("T01", "T02", "T03"),
        ("下一站蓝海站", "蓝海站到了", "去蓝海站换乘"),
        strict=True,
    ):
        movie(media, [scene(tag, n * 125, 0, 2000, None) for n in range(16)])
        srt(side, 125, 1750, text)
        jobs.append((read(media), read(side), text))
    return jobs


def study(book, fixtures, word):
    examples = []
    for n, (clip, side, text) in enumerate(fixtures):
        k = book.add("mp4", clip, subtitles=side, expected=book.current)
        (entry,) = book.find(text, expected=book.current)
        require(entry["item"] == k and entry["channel"] == "subtitle")
        if n < 2:
            book.edit(
                k,
                entry["unit"],
                0,
                text.replace("蓝海站", word),
                teach=True,
                expected=book.current,
            )
            examples.append(k)
    page = book.candidates(["蓝海站"], expected=book.current)
    require(len(page["rows"]) == 1 and page["rows"][0]["item"] == k)
    answer = book.inspect(["蓝海站"], page["page"], 0, expected=book.current)
    require(answer["text"] == "去" + word + "换乘")
    sources = book.locate(answer["sources"], expected=book.current)
    require(
        all(
            a["target"]["selector"]["value"] == "t=0.125000,1.750000"
            for a in sources["items"]
        )
    )
    return examples[0], answer["sources"]


def run():
    with TemporaryDirectory() as td:
        clips = inputs(Path(td).resolve())
    barrier = threading.Barrier(2, timeout=30)
    exchange = [None, None]

    def one(i):
        word = ("南海站", "北海站")[i]
        with temporary("schedule") as desk:
            source, packet = study(desk, clips, word)
            exchange[i] = packet
            barrier.wait()
            try:
                desk.locate(exchange[1 - i], expected=desk.current)
            except ValueError:
                pass
            else:
                raise AssertionError("cross-session reference")
            if i == 0:
                desk.withdraw(source, expected=desk.current)
            barrier.wait()
            try:
                page = desk.locate(packet, expected=desk.current)
            except ValueError:
                require(i == 0)
            else:
                require(i == 1 and len(page["items"]) == 3)
            view = desk.candidates(["蓝海站"], expected=desk.current)
            require(view["counts"]["total"] == i)
            require(not desk.find("去" + word, expected=desk.current))
            return len(view["rows"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        states = list(pool.map(one, [0, 1]))
    require(states == [0, 1] and not Path(td).exists())
    return dict(
        scratch_trial="parallel/1",
        sessions=2,
        shared_videos=3,
        cross_refs_blocked=2,
        remaining_proposals=states,
        automatic_edits=0,
        temporary_removed=True,
    )


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
