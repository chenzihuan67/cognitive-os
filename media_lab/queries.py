"""Public lab: typed evidence operators selected by a narrow Chinese query grammar.

No case names, answer key, expected times or fallback generation. Unsupported
questions explicitly abstain. Callers must restrict input channels themselves.
"""

import io
import re
from fractions import Fraction
from .motion import groups, extent, crossing, intervals


def millis(span):
    return [round(t * span[2] * 1000 / span[3]) for t in span[:2]]


def found(span, text, route, **evidence):
    return dict(
        status="candidate",
        answer=text,
        time=millis(span),
        route=route,
        evidence=evidence,
    )


def abstain(reason="insufficient"):
    return {"status": reason}


def shots(rows, pictures):
    """Consecutive runs with visible content. Split on a strong change, even on cuts."""
    import numpy as np

    prev = None
    start = 0
    for n, pic in enumerate(pictures):
        sample = np.asarray(pic.resize((64, 36)), dtype=np.int16)
        if prev is not None and (
            abs(sample - prev).mean() > 7 or (abs(sample - prev) > 48).sum() >= 6
        ):
            yield start, n
            start = n
        prev = sample
    if start < len(rows):
        yield start, len(rows)


def ocr(img, language, directory, crop=None, *, alphabet=None):
    """Single line evidence. Bound the glyph region on a plain public sign."""
    import numpy as np
    from cognitive_os.file_ocr import worker_extract
    from PIL import ImageOps

    left, top, right, bottom = crop or (0, 0, img.width, img.height)
    mono = img.crop((left, top, right, bottom)).convert("L")
    pix = np.asarray(mono, dtype=np.int16)
    if np.median(pix) < 150:
        mono = ImageOps.invert(mono)
    if crop and alphabet:
        # Ignore a printed border when the whole scan column is dark.
        fixed = np.array(mono)
        fixed[:, (fixed < 135).mean(axis=0) > 0.95] = 255
        from PIL import Image

        mono = Image.fromarray(fixed)
    yy, xx = (np.asarray(mono) < 135).nonzero()
    if len(yy) < 12:
        return None
    # Printed signs are one line. Discard isolated corner specks outside its
    # horizontal band. Preserve a multi-line ambiguity as an abstention.
    if alphabet:
        lines = np.unique(yy)
        bands = np.split(lines, np.flatnonzero(np.diff(lines) > 3) + 1)
        sizes = [int(np.sum((yy >= s[0]) & (yy <= s[-1]))) for s in bands]
        index = int(np.argmax(sizes))
        if sum(sizes) - sizes[index] > 0.48 * sizes[index]:
            return None
        keep = (yy >= bands[index][0]) & (yy <= bands[index][-1])
        yy, xx = yy[keep], xx[keep]
    box = (int(xx.min()), int(yy.min()), int(xx.max()) + 1, int(yy.max()) + 1)
    small = ImageOps.autocontrast(mono.crop(box))
    if small.height < 10:
        return None
    zoom = min(5, max(1, 80 // small.height))
    padded = ImageOps.expand(
        small.resize((small.width * zoom, small.height * zoom)), border=22, fill=255
    )
    out = io.BytesIO()
    padded.save(out, format="PNG")
    font = None
    if isinstance(directory, tuple):
        directory, font = directory
    r = worker_extract(
        "png",
        out.getvalue(),
        language,
        directory,
        granularity="word",
        region=[0, 0, padded.width, padded.height],
    )
    text = "".join(x["text"].replace(" ", "") for x in r["words"])
    constrained = None
    if font and alphabet:
        from .glyphs import recognize

        constrained = recognize(small, font, alphabet)
    if not text and not constrained:
        return None
    return dict(
        quote=constrained["symbols"] if constrained else text,
        ocr=text,
        constrained=constrained,
        region=[left + box[0], top + box[1], left + box[2], top + box[3]],
    )


def colors(m):
    return [k for k in ("red", "blue", "yellow", "green") if k in m]


def visible_structure(image):
    """Reject almost uniform candidates whose variance is just a corner mark.

    Compare channel percentiles rather than a mean across RGB: a uniformly
    saturated panel should not count as a detailed reference match either.
    """
    import numpy as np

    thumbnail = np.asarray(image.convert("RGB").resize((96, 54)))
    lo, hi = np.percentile(thumbnail, (0.5, 99.5), axis=(0, 1))
    return bool(np.max(hi - lo) >= 12)


# A bounded interval contains only complete source observations. Never join
# records across edges, use future frames, or change the original time base.
_NUMBER = r"[0-9]{1,3}(?:\.[0-9]{1,3})?"
_WINDOW = re.compile(
    rf"(?:从?第?({_NUMBER})秒(?:到|至)第?({_NUMBER})秒|前({_NUMBER})秒)(?:内|之间)?[，, ]*(.+)"
)
_TRAJECTORY = re.compile(
    r"(?:紫色)?方块(?:(进入|离开)(?:了)?(?:盒子|框)(几次|的时间|是什么时候)|(?:第([1-9][0-9]?)次|最后一次)(进入|离开)(?:盒子|框)(?:的时间|是什么时候|在哪一段))"
)
_CUE = re.compile(r"听到「([^「」\r\n]{1,48})」后[，, ]?(.+)")
_LIGHTS = ("哪盏灯先亮", "先出现哪种灯", "黄灯和绿灯谁先亮", "绿灯和黄灯谁先亮")


def cue_query(q):
    match = _CUE.fullmatch(q)
    if match and (match[2] in _LIGHTS or _TRAJECTORY.fullmatch(match[2])):
        return match
    return None


_TIMED = re.compile(
    r"(?:紫色)?方块进入还是离开(?:盒子|框)|背包是否(?:已)?放进汽车|(?:出发后)?哪段把包放进车内|"
    r"(?:两盏灯|黄灯和绿灯|绿灯和黄灯)谁先亮|(?:结束播报后)?先出现哪种灯|"
    r"(?:这时)?字幕和画面分别是什么颜色|字幕说门外时箱子什么颜色|"
    r"(?:正常显示时)?右边是什么颜色的盒子|红圆什么时候出现"
)


def parse_window(question):
    from decimal import Decimal

    text = question.strip().rstrip("？?").strip()
    match = _WINDOW.fullmatch(text)
    if not match:
        return text, None
    begin, end, first, text = match.groups()
    a = int(Decimal(begin or "0") * 1000)
    b = int(Decimal(end or first) * 1000)
    return text, (a, b)


def measurements_only(question):
    q, _ = parse_window(question)
    return bool(_TRAJECTORY.fullmatch(q) or _TIMED.fullmatch(q) or cue_query(q))


def windowed(obs, bounds):
    a, b = bounds

    def included(span):
        start, end, num, den = span
        return a * den <= start * num * 1000 and end * num * 1000 <= b * den

    result = {}
    for name in ("speech", "subs", "records", "spoken"):
        if name in obs:
            result[name] = [row for row in obs[name] if included(row["span"])]
            if name in ("subs", "spoken"):
                # Out-of-window text must never become evidence. Retain only
                # boundary times so a clipped overlapping cue can veto a claim.
                result["partial_" + name] = [
                    r["span"]
                    for r in obs[name]
                    if not included(r["span"])
                    and clock(r["span"], 0) * 1000 < b
                    and clock(r["span"], 1) * 1000 > a
                ]
    if "rows" in obs:
        rows = obs["rows"]
        indices = [i for i, row in enumerate(rows) if included(row[0])]
        result["rows"] = [rows[i] for i in indices]
        if obs.get("pics"):
            result["pics"] = [obs["pics"][i] for i in indices]
    if "reference" in obs:
        result["reference"] = obs["reference"]
    return result


def motion_question(match, rows):
    kind, request, number, ordinal_kind = match.groups()
    target = "enter" if (kind or ordinal_kind) == "进入" else "exit"
    events = [
        e
        for e in crossing(rows, "purple", "cyan", complete=True)
        if e["direction"] == target
    ]
    # Absence of a full marker path is insufficient even for a count.
    if not events:
        return abstain()
    if request == "几次":
        return found(
            extent(rows),
            str(len(events)),
            "observed_crossings",
            direction=target,
            crossings=[millis(e["transition"]) for e in events],
        )
    if kind and len(events) != 1:
        return abstain()
    index = int(number) if number else len(events)
    if index > len(events):
        return abstain()
    event = events[index - 1]
    return found(
        event["transition"],
        target,
        "calibrated_track",
        anchors=event["anchors"],
        occurrence=index,
        frames=event["frames"],
        context=millis(event["span"]),
    )


def clock(span, i):
    return Fraction(span[i] * span[2], span[3])


def overlaps(span, start, end):
    return clock(span, 0) < end and clock(span, 1) > start


def caption_alignment(q, rows, obs, terms):
    """Require one unambiguous cue and complete frame coverage on the exact clock."""
    compare = "分别" in q
    captions = obs.get("subs", [])
    candidates = [
        s
        for s in captions
        if compare or s["raw"].strip().rstrip("。！？!?，,.") == "门外"
    ]
    if len(candidates) != 1:
        return abstain()
    sub = candidates[0]
    start, end = (clock(sub["span"], i) for i in (0, 1))
    if (
        start >= end
        or any(overlaps(s["span"], start, end) for s in captions if s is not sub)
        or any(overlaps(span, start, end) for span in obs.get("partial_subs", []))
    ):
        return abstain()
    # Count every frame visible for a nonzero portion of the subtitle.
    # Decimal rounding must occur only when presenting the final timestamp.
    previous = None
    visible = set()
    count = 0
    for span, m in rows:
        if not overlaps(span, start, end):
            continue
        left, right = clock(span, 0), clock(span, 1)
        if left >= right or (left > start if previous is None else left != previous):
            return abstain()
        palette = colors(m)
        if len(palette) != 1:
            return abstain()
        visible.add(palette[0])
        count += 1
        previous = right
    if previous is None or previous < end or len(visible) != 1:
        return abstain()
    answer = terms[visible.pop()]
    if compare:
        words = [x for x in terms.values() if x in sub["raw"]]
        if len(words) != 1:
            return abstain()
        verdict = "冲突" if words[0] != answer else "一致"
        answer = f"{words[0]}|{answer}|{verdict}"
    return found(sub["span"], answer, "channel_check", frames=count)


def after_speech(match, rows, spoken, partial=()):
    """A complete transcript segment anchors a local, time-ordered visual query."""

    # Never count a substring inside a negated or merged phrase as a cue.
    candidates = [
        s
        for s in spoken
        if s["text"].strip().rstrip("。！？!?，,.") == match[1]
        or s.get("suggestion") == match[1]
    ]
    if len(candidates) != 1 or not rows:
        return abstain()
    cue = candidates[0]
    start, end = (clock(cue["span"], i) for i in (0, 1))
    if start < clock(rows[0][0], 0) or end >= clock(rows[-1][0], 1):
        return abstain()
    if any(overlaps(span, start, end) for span in partial) or any(
        s is not cue and overlaps(s["span"], start, end) for s in spoken
    ):
        return abstain()
    # scan() checks continuity. Keep only complete frames after the cue.
    following = [r for r in rows if clock(r[0], 0) >= end]
    if len(following) < 3:
        return abstain()
    trajectory = _TRAJECTORY.fullmatch(match[2])
    if trajectory:
        result = motion_question(trajectory, following)
        if result["status"] != "candidate":
            return result
    else:
        # Require visible unlit frames after speech. Do not silently skip an
        # already-lit lamp, a flash, or an ambiguous simultaneous onset.
        spans = sorted(
            [
                (run["span"], col, run["frames"])
                for col in ("green", "yellow")
                for run in intervals(following, col)
            ],
            key=lambda s: s[0][0],
        )
        if not spans:
            return abstain()
        first, color, count = spans[0]
        if (
            count < 2
            or first[0] < following[1][0][0]
            or (len(spans) > 1 and first[1] > spans[1][0][0])
        ):
            return abstain()
        if "谁先亮" in match[2] and (
            len(spans) != 2 or spans[1][1] == color or spans[1][2] < 2
        ):
            return abstain()
        result = found(
            first,
            {"green": "绿", "yellow": "黄"}[color],
            "signal_onset",
            frames=count,
            first_span=first,
        )
        if "谁先亮" in match[2]:
            result["evidence"]["second_span"] = spans[1][0]
    result["evidence"]["cue"] = dict(
        channel="speech",
        unit=cue["unit"],
        revision=cue["revision"],
        basis="correction" if cue["revision"] else "transcript",
        span=cue["span"],
    )
    if cue.get("suggestion") == match[1]:
        result["status"] = "suggestion"
        result["evidence"]["cue"].update(basis="suggestion", support=cue["support"])
    return result


def solve(q, obs, encoder=None, ocr_dir=None):
    q, bounds = parse_window(q)
    if bounds:
        if not 0 <= bounds[0] < bounds[1] <= 120000:
            return abstain("invalid_window")
        obs = windowed(obs, bounds)
    result = _query(q, obs, encoder, ocr_dir)
    if bounds:
        result["window"] = list(bounds)
    return result


def _query(q, obs, encoder, ocr_dir):
    from .vision import normalized
    from .glyphs import CODES, ORDINALS

    rows = obs.get("rows", [])
    pics = obs.get("pics", [])
    speech = obs.get("speech", [])
    records = obs.get("records", [])
    trigger = cue_query(q)
    if trigger:
        return after_speech(
            trigger, rows, obs.get("spoken", []), obs.get("partial_spoken", [])
        )
    terms = {"red": "红", "blue": "蓝", "yellow": "黄", "green": "绿"}
    if re.fullmatch(
        r"(?:人工确认|最新版|目前可用)的(?:站名|编号|标题|标注)是什么|当前甲库的标注是什么|关于名称有哪些分歧",
        q,
    ):
        if not records:
            return abstain()
        if "分歧" in q:
            items = sorted({r["text"] for r in records})
            if len(items) < 2:
                return abstain()
            return found(
                records[0]["span"],
                "冲突|" + "|".join(items),
                "review",
                sources=len(records),
            )
        if len(records) != 1:
            return abstain()
        r = records[0]
        if ("人工确认" in q or "最新版" in q) and r["revision"] < 1:
            return abstain()
        return found(
            r["span"],
            r["text"],
            "record",
            revision=r["revision"],
            reviewed=r["status"] == "reviewed",
        )
    phrase = re.fullmatch(
        r"哪一段听到了(.{1,48})|(.{1,48})在哪一秒|第二次说(.{1,48})是什么时候|"
        r"找到(.{1,48})这句原话|(?:语音里说)?几点开门",
        q,
    )
    if phrase:
        word = next((w for w in phrase.groups() if w), None)
        matches = [
            r
            for r in speech
            if r["match"]
            and (
                r["match"]["candidate"] == word
                or (word is None and r["match"]["candidate"].endswith("开门"))
            )
        ]
        pos = 1 if phrase.group(3) else 0
        if len(matches) <= pos:
            return abstain()
        s = matches[pos]
        return found(
            s["span"],
            s["match"]["candidate"],
            "spoken_example",
            match=s["match"],
            occurrence=pos + 1,
        )
    track = _TRAJECTORY.fullmatch(q)
    if track:
        return motion_question(track, rows)
    timed = bool(_TIMED.fullmatch(q))
    if not rows and not timed:
        return abstain() if "rows" in obs else abstain("unsupported_intent")
    if timed and ("进入还是离开" in q or "放进" in q):
        tracks = crossing(rows, "purple", "cyan")
        if "放进" in q:
            tracks = [e for e in tracks if e["direction"] == "enter"]
        if "出发后" in q:
            tracks = [
                ev
                for ev in tracks
                if any(
                    s["match"]
                    and s["match"]["candidate"] == "出发"
                    and millis(s["span"])[1] <= millis(ev["span"])[0]
                    for s in speech
                )
            ]
        if len(tracks) != 1:
            return abstain()
        tr = tracks[0]
        return found(
            tr["span"],
            tr["direction"],
            "calibrated_track",
            anchors=tr["anchors"],
            frames=tr["frames"],
        )
    if timed and ("谁先亮" in q or "先出现哪种灯" in q):
        signals = sorted(
            [
                (s["span"], col)
                for col in ("yellow", "green")
                for s in intervals(rows, col)
            ],
            key=lambda x: x[0][0],
        )
        if "播报后" in q:
            ends = [
                millis(s["span"])[1]
                for s in speech
                if s["match"] and s["match"]["candidate"] == "结束"
            ]
            if not ends:
                return abstain()
            signals = [x for x in signals if millis(x[0])[0] >= max(ends)]
        elif (
            len(signals) != 2
            or signals[0][0][1] > signals[1][0][0]
            or signals[0][1] == signals[1][1]
        ):
            return abstain()
        if not signals or (len(signals) > 1 and signals[0][0][1] > signals[1][0][0]):
            return abstain()
        a, col = signals[0]
        return found(
            [a[0], signals[-1][0][1], *a[2:]],
            terms[col],
            "signal_order",
            ordered=signals,
        )
    if timed and "字幕" in q:
        return caption_alignment(q, rows, obs, terms)
    if timed and "右边" in q:
        for run in groups(rows, lambda m: len(colors(m)) >= 2):
            choices = set()
            for _, m in run:
                ordered = sorted(colors(m), key=lambda k: m[k][0])
                if m[ordered[-2]][2] >= m[ordered[-1]][0]:
                    return abstain()
                choices.add(ordered[-1])
            if len(choices) != 1:
                return abstain()
            c = choices.pop()
            return found(
                extent(run), terms[c], "display_geometry", region=run[0][1][c][:4]
            )
        return abstain()
    if timed and "红圆" in q:
        for run in groups(rows, lambda m: "red" in m and 0.67 < m["red"][-1] < 0.87):
            return found(
                extent(run), "红圆", "color_and_fill", region=run[0][1]["red"][:4]
            )
        return abstain()
    if re.fullmatch(
        r"(?:画面中的)?编号在哪段出现|(?:角落的)?完整编号是什么|蓝色站牌写的什么|(?:最后)?显示的数字是多少|画面上写了什么|纸条指定的柜子在哪个位置",
        q,
    ):
        import numpy as np

        if not ocr_dir:
            return abstain("missing_ocr")
        output = []
        for i, j in shots(rows, pics):
            img = pics[(i + j) // 2]
            if np.asarray(img.convert("L")).std() < 3:
                continue
            w, h = img.size
            if "蓝色站牌" in q:
                m = rows[(i + j) // 2][1]
                if "blue" not in m:
                    continue
                a, b, c, d = m["blue"][:4]
                rect = (int(a * w) + 6, int(b * h) + 6, int(c * w) - 6, int(d * h) - 6)
                answer = ocr(img, "chi_sim", ocr_dir, rect, alphabet=ORDINALS)
            elif "柜子" in q:
                # A centre note and two cabinets in the calibrated three-column layout.
                note = ocr(
                    img,
                    "chi_sim",
                    ocr_dir,
                    (int(0.38 * w), int(0.43 * h), int(0.61 * w), int(0.76 * h)),
                )
                if not note:
                    continue
                matching = []
                for location, x in (("左", 0.21), ("右", 0.79)):
                    door = ocr(
                        img,
                        "chi_sim",
                        ocr_dir,
                        (
                            int((x - 0.10) * w),
                            int(h * 0.13),
                            int((x + 0.10) * w),
                            int(h * 0.52),
                        ),
                        alphabet=ORDINALS,
                    )
                    if door and door["quote"] in note["quote"]:
                        matching.append((location, door))
                if len(matching) == 1:
                    location, door = matching[0]
                    return found(
                        extent(rows[i:j]),
                        location,
                        "screen_relation",
                        note=note,
                        label=door,
                    )
                continue
            else:
                answer = ocr(
                    img,
                    "chi_sim" if "写了什么" in q else "eng",
                    ocr_dir,
                    alphabet=CODES if ("编号" in q or "数字" in q) else None,
                )
            if answer:
                if "编号" in q and any(c in answer["quote"] for c in "O0I1l"):
                    answer["verify_glyphs"] = True
                output.append(
                    found(extent(rows[i:j]), answer["quote"], "screen_text", **answer)
                )
        if output:
            return output[-1] if "最后" in q else output[0]
        return abstain()
    if not re.fullmatch(
        r"(?:这张)?参考图对应哪段视频|(?:找到|查找|寻找)(?:黄信封|红背包)|(?:黄信封|红背包)在哪一段|背包和车在哪段同框",
        q,
    ):
        return abstain("unsupported_intent")
    if encoder is None:
        return abstain("missing_encoder")
    if "参考图" in q and obs.get("reference") is None:
        return abstain("missing_reference")
    if "同框" in q and "背包" in q and "车" in q:
        return side_by_side(rows, pics, encoder, "a backpack", "a car")
    if any(v in q for v in ("参考图", "黄信封", "红背包")):
        import numpy as np

        def norm(v):
            return normalized(v, encoder.dimension)

        reference = obs.get("reference") if "参考图" in q else None
        rivals = []
        if reference is not None:
            if not visible_structure(reference):
                return abstain()
            query = norm(encoder.image(reference))
        else:
            # A nearest neighbour always exists. Demand positive support
            # over plausible same-colour alternatives, including an empty view.
            names = (
                ("a red backpack", "a red mug", "a red box")
                if "红背包" in q
                else ("a yellow envelope", "a yellow sign", "a yellow box")
            )
            query = norm(encoder.text(names[0]))
            rivals = [
                norm(encoder.text(name))
                for name in (*names[1:], "a plain colored shape", "an empty background")
            ]
        ranked = []
        for i, j in shots(rows, pics):
            img = pics[(i + j) // 2]
            if np.asarray(img.convert("L")).std() < 3:
                continue
            if reference is not None and not visible_structure(img):
                continue
            masks = rows[(i + j) // 2][1]
            if "黄信封" in q and "yellow" not in masks:
                continue
            if "红背包" in q and "red" not in masks:
                continue
            v = norm(encoder.image(img))
            cosine = float(query @ v)
            margin = (
                cosine - max(float(other @ v) for other in rivals) if rivals else None
            )
            if margin is not None and margin <= 0:
                continue
            ranked.append((cosine, i, j, margin))
        if not ranked:
            return abstain()
        score, i, j, margin = max(ranked)
        if reference is not None and score < 0.75:
            return abstain()
        return found(
            extent(rows[i:j]),
            "候选片段",
            "reference" if reference is not None else "semantic_search",
            cosine=score,
            margin=margin,
            frame=rows[(i + j) // 2][0],
        )
    return abstain("unsupported_intent")


def side_by_side(rows, pictures, encoder, first, second):
    """Two non-overlapping views. Unknown or overlapping layout can abstain."""
    import numpy as np
    from .vision import normalized
    from .portable import require, label

    require(first != second and label(first, 64) and label(second, 64))

    def norm(x):
        return normalized(x, encoder.dimension)

    labels = [norm(encoder.text(s)) for s in (first, second, "an empty background")]
    candidates = []
    for i, j in shots(rows, pictures):
        img = pictures[(i + j) // 2]
        w, h = img.size
        edge = round(w * 0.42)
        regions = [[0, 0, edge, h], [w - edge, 0, w, h]]
        views = [img.crop(box) for box in regions]
        if any(np.asarray(v.convert("L")).std() < 6 for v in views):
            continue
        scores = np.stack([norm(encoder.image(x)) for x in views]) @ np.stack(labels).T
        for a, b in ((0, 1), (1, 0)):
            delta = [
                float(scores[a, 0] - max(scores[a, 1], scores[a, 2])),
                float(scores[b, 1] - scores[b, 0]),
            ]
            if min(delta) <= 0:
                continue
            candidates.append((min(delta), i, j, [regions[a], regions[b]]))
    if not candidates:
        return abstain()
    gap, i, j, locations = max(candidates)
    return found(
        extent(rows[i:j]),
        "候选片段",
        "spatial_comparison",
        regions=locations,
        margin=gap,
        frame=rows[(i + j) // 2][0],
        action_confirmed=False,
    )
