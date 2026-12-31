"""Optional generation adapter for a single public frame. No tool call or memory writes."""

import hashlib
import json
from pathlib import Path
from typing import Protocol

from .decode import frames
from .portable import label, number, path_check, receipt, require


class Describer(Protocol):
    revision: str

    def describe(self, image) -> str: ...


def observe(lib, key, n, provider: Describer):
    require(number(n))
    with lib.transaction() as (db, doc):
        token = receipt(doc)
        item = doc["items"][key]
        u = item["units"][n]
        require(u["channel"] in ("frame", "image"))
        a = item["assets"][0]
        blob = lib.asset(db, a)
    _, im = next(frames(a, blob, [u]))
    revision = provider.revision
    require(label(revision, 256))
    candidate = provider.describe(im)
    require(label(candidate, 512))
    with lib.transaction() as (_, current):
        require(
            receipt(current) == token and revision == provider.revision,
            "stale observation",
        )
        return dict(
            status="unverified",
            item=key,
            unit=n,
            span=u["span"],
            source=a["sha"],
            provider=revision,
            description=candidate,
        )


def verify_directory(folder, spec):
    folder = path_check(folder, True)
    require(
        {p.name for p in folder.iterdir()} == set(spec["files"]),
        "unexpected model package",
    )
    for name, (size, expected) in spec["files"].items():
        p = path_check(folder / name)
        require(p.stat().st_size == size, "unexpected model length")
        with p.open("rb") as f:
            require(
                hashlib.file_digest(f, "sha256").hexdigest() == expected,
                "model checksum",
            )
    return folder


class LocalCaption:
    """Fixed offline adapter. Only pinned safetensors and packaged processors."""

    def __init__(self, name, folder):
        require(name in ("florence", "smol"))
        spec = json.loads(
            Path(__file__).with_name("caption-models.json").read_text("utf-8")
        )[name]
        folder = verify_directory(folder, spec)
        self.revision = spec["source"] + "@" + spec["rev"]
        self.name = name
        import torch
        from transformers import (
            AutoProcessor,
            Florence2ForConditionalGeneration,
            SmolVLMForConditionalGeneration,
        )

        cls = (
            Florence2ForConditionalGeneration
            if name == "florence"
            else SmolVLMForConditionalGeneration
        )
        self.processor = AutoProcessor.from_pretrained(
            folder, local_files_only=True, trust_remote_code=False
        )
        if name == "smol":
            # Bound work to the model's video frame size, no 2048px image tiling.
            self.processor.image_processor.size = {"longest_edge": 512}
            self.processor.image_processor.do_image_splitting = False
            self.revision += "/frame512"
        self.model = cls.from_pretrained(
            folder,
            local_files_only=True,
            use_safetensors=True,
            dtype=torch.float32,
            attn_implementation="eager",
        ).eval()

    def describe(self, image):
        import torch

        if self.name == "florence":
            prompt = "<CAPTION>"
        else:
            messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "image"},
                        {
                            "type": "text",
                            "text": "Which sport is shown? Describe the scene in one short sentence.",
                        },
                    ],
                }
            ]
            prompt = self.processor.apply_chat_template(
                messages, add_generation_prompt=True, tokenize=False
            )
        inputs = self.processor(text=prompt, images=[image], return_tensors="pt")
        with torch.inference_mode():
            ids = self.model.generate(
                **inputs, max_new_tokens=36, do_sample=False, num_beams=1
            )
        if self.name == "smol":
            ids = ids[:, inputs["input_ids"].shape[1] :]
        return self.processor.batch_decode(ids, skip_special_tokens=True)[0].strip()
