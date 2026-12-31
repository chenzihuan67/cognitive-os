"""Replaceable encoders, isolated caches, bounded exact cosine search. No model downloads."""

from importlib.metadata import version
from pathlib import Path
from typing import Protocol

from .decode import PINS, checked_model, frames, photo
from .evidence import bounds
from .library import hit, search
from .portable import digest, encoded, label, number, read, receipt, require


class Encoder(Protocol):
    identity: str
    dimension: int

    def image(self, image): ...
    def text(self, query): ...


class Onnx:
    """The public CPU comparison uses only two specific locally approved exports."""

    def __init__(self, tag, folder):
        require(tag in ("siglip", "openclip32"))
        self.tag = tag
        self.folder = Path(folder)
        spec = checked_model(self.folder, tag)
        self.dimension = 768 if tag == "siglip" else 512
        runtime = {
            d: version(d)
            for d in ("numpy", "Pillow", "onnxruntime", "tokenizers", "av")
        }
        self.identity = digest(
            encoded(["cos-public-rgb-v1", spec, runtime, self.dimension, "L2", "CPU"])
        )
        self.sessions = {}

    def _run(self, mode, name, arr):
        import onnxruntime as ort

        ort.disable_telemetry_events()
        if mode not in self.sessions:
            opt = ort.SessionOptions()
            opt.intra_op_num_threads = 2
            opt.inter_op_num_threads = 1
            fname = mode + "_model_quantized.onnx"
            size, sha = PINS[self.tag]["files"]["onnx/" + fname]
            data = read(self.folder / fname, size)
            require(digest(data) == sha)
            self.sessions[mode] = ort.InferenceSession(
                data, sess_options=opt, providers=["CPUExecutionProvider"]
            )
        s = self.sessions[mode]
        out = "pooler_output" if self.tag == "siglip" else name
        return s.run([out], {s.get_inputs()[0].name: arr[None, ...]})[0][0]

    def image(self, image):
        import numpy as np
        from PIL import Image

        x = image.convert("RGB")
        if self.tag == "siglip":
            x = x.resize((224, 224), Image.Resampling.BILINEAR)
            mean, std = 0.5, 0.5
        else:
            w, h = x.size
            require(max(w, h) <= min(w, h) * 16, "aspect ratio")
            w, h = w * 224 // min(w, h), h * 224 // min(w, h)
            x = x.resize((w, h), Image.Resampling.BICUBIC)
            a, b = (w - 224) // 2, (h - 224) // 2
            x = x.crop((a, b, a + 224, b + 224))
            mean = [0.48145466, 0.4578275, 0.40821073]
            std = [0.26862954, 0.26130258, 0.27577711]
        pix = (
            np.asarray(x, dtype=np.float32) * np.float32(1 / 255)
            - np.asarray(mean, np.float32)
        ) / np.asarray(std, np.float32)
        return self._run(
            "vision", "image_embeds", np.ascontiguousarray(pix.transpose(2, 0, 1))
        )

    def text(self, query):
        import numpy as np
        from tokenizers import Tokenizer

        require(label(query, 128))
        if not hasattr(self, "tokenizer"):
            size, sha = PINS[self.tag]["files"]["tokenizer.json"]
            tok = read(self.folder / "tokenizer.json", size)
            require(digest(tok) == sha)
            self.tokenizer = Tokenizer.from_str(tok.decode())
            self.tokenizer.no_truncation()
            if self.tag == "openclip32":
                self.tokenizer.enable_padding(
                    length=77, pad_id=49407, pad_token="<|endoftext|>"
                )
        ids = self.tokenizer.encode(query.lower()).ids
        require(len(ids) == (64 if self.tag == "siglip" else 77), "query token budget")
        return self._run("text", "text_embeds", np.array(ids, np.int64))


def normalized(vec, dim):
    import numpy as np

    x = np.asarray(vec, dtype="<f4")
    require(
        number(dim, 1) and dim <= 4096 and x.shape == (dim,) and np.isfinite(x).all(),
        "bad embedding",
    )
    magnitude = np.linalg.norm(x)
    require(np.isfinite(magnitude) and magnitude > 0)
    return x / magnitude


def expected(doc):
    return [
        (key, n)
        for key, item in doc["items"].items()
        for n, u in enumerate(item["units"])
        if u["channel"] in ("frame", "image")
    ]


def profile(model):
    require(
        label(model.identity, 256)
        and number(model.dimension, 1)
        and model.dimension <= 4096
    )
    return digest(encoded([model.identity, model.dimension, "cosine-f32/1"]))


def build(lib, model: Encoder, *, limit=1024, cancel=lambda: False):
    """Commit each frame with its reference. A crash resumes at the first missing unit."""
    require(number(limit, 1) and limit <= 4096)
    ident = profile(model)
    with lib.transaction() as (db, doc):
        old = receipt(doc)
        keys = set(expected(doc))
        require(0 < len(keys) <= 4096, "no visual evidence or index budget")
        existing = set()
        for k, n, blob, h in db.execute(
            "SELECT item,n,vec,checksum FROM cache WHERE profile=?", (ident,)
        ):
            require(
                digest(blob) == h and len(blob) == model.dimension * 4, "damaged cache"
            )
            existing.add((k, n))
        require(existing <= keys)
        require(
            db.execute("SELECT count(*) FROM cache").fetchone()[0]
            + len(keys - existing)
            <= 16384,
            "cache budget",
        )
    missing = keys - existing
    made = 0

    def report(reason):
        return dict(
            profile=ident,
            total=len(keys),
            reused=len(existing),
            encoded=made,
            stop=reason,
        )

    for key, item in doc["items"].items():
        if not any(k == key for k, n in missing):
            continue
        with lib.transaction() as (db, current):
            require(receipt(current) == old, "stale index")
            asset = item["assets"][0]
            blob = lib.asset(db, asset)
        for n, img in frames(asset, blob, item["units"]):
            if (key, n) not in missing:
                continue
            if cancel():
                return report("cancelled")
            if made == limit:
                return report("limit")
            with lib.transaction() as (_, current):
                require(receipt(current) == old, "stale job")
            b = normalized(model.image(img), model.dimension).astype("<f4").tobytes()
            if cancel():
                return report("cancelled")
            with lib.transaction() as (db, current):
                require(
                    receipt(current) == old and profile(model) == ident, "stale result"
                )
                db.execute(
                    "INSERT INTO cache VALUES(?,?,?,?,?)", (key, ident, n, b, digest(b))
                )
            made += 1
            missing.remove((key, n))
    require(not missing, "incomplete index")
    return report("complete")


def rank(lib, model: Encoder, *, query=None, image=None, limit=5, after=None, window=8):
    import numpy as np

    require((query is None) != (image is None) and number(limit, 1) and limit <= 20)
    ident = profile(model)
    with lib.transaction() as (db, doc):
        stamp = receipt(doc)
        keys = expected(doc)
        require(keys and len(keys) <= 4096, "visual evidence required")
        rows = db.execute(
            "SELECT item,n,vec,checksum FROM cache WHERE profile=?", (ident,)
        ).fetchall()
        require(
            set(keys) == {(k, n) for k, n, b, h in rows},
            "missing or incomplete model index",
        )
        anchors = {}
        if after is not None:
            require(number(window, 1) and window <= 120)
            for row in search(doc, after, limit=100):
                if row["channel"] in ("speech", "subtitle", "ocr") and row["span"]:
                    anchors.setdefault(row["item"], []).append(row)
            if not anchors:
                return []
    if image is None:
        target = model.text(query)
    else:
        kind = Path(image).suffix[1:].lower()
        require(kind in ("jpg", "jpeg", "png"))
        target = model.image(photo(read(image), kind))
    q = normalized(target, model.dimension)
    ranked = []
    for k, n, b, h in rows:
        require(digest(b) == h)
        sim = float(q @ normalized(np.frombuffer(b, dtype="<f4"), model.dimension))
        u = doc["items"][k]["units"][n]
        row = hit(k, n, u, "", "candidate", similarity=round(sim, 7))
        if after is not None:
            if not row["span"]:
                continue
            t = bounds(row)[0]
            prior = [a for a in anchors.get(k, []) if 0 <= t - bounds(a)[1] <= window]
            if not prior:
                continue
            row["anchor"] = max(prior, key=lambda a: bounds(a)[1])
            row["action_confirmed"] = False
        ranked.append(row)
    ranked.sort(key=lambda row: (-row["similarity"], row["item"], row["unit"]))
    with lib.transaction() as (_, current):
        require(
            receipt(current) == stamp and profile(model) == ident, "revoked or changed"
        )
        return ranked[:limit]


def drop(lib, model):
    with lib.transaction() as (db, _):
        return db.execute(
            "DELETE FROM cache WHERE profile=?", (profile(model),)
        ).rowcount
