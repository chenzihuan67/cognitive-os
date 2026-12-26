"""Optional pinned public CPU encoder. No model hub, remote code, pickle or downloads."""

import json
import os
from pathlib import Path

from media_lab.portable import digest, read, require, unique
from .action import COUNT

PIN = "5e9d63ba3b0b51c2ddf06796713369df3c2cad57641169534fca3608e89b3be9"


def confine():
    """Dedicated Linux CLI process only. A syscall filter is not filesystem isolation."""
    from cognitive_os.linux_worker_policy import apply_linux_policy

    require(apply_linux_policy()["filter_loaded"])
    for k in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        os.environ[k] = "1"
    os.environ["TOKENIZERS_PARALLELISM"] = "false"


def manifest():
    data = read(Path(__file__).with_name("xclip.json"))
    require(digest(data) == PIN)
    return json.loads(data, object_pairs_hook=unique)


def checked(folder):
    assets = {}
    for name, (size, sha) in manifest()["files"].items():
        data = read(Path(folder) / name, size)
        require(len(data) == size and digest(data) == sha, "unexpected encoder file")
        assets[name] = data
    return assets


def positions(model, state):
    import torch

    for key in (
        "text_model.embeddings.position_ids",
        "vision_model.embeddings.position_ids",
    ):
        value = state.pop(key)
        expected = model.get_buffer(key)
        require(
            value.dtype == expected.dtype and torch.equal(value, expected),
            "position mismatch",
        )
    model.load_state_dict(state, strict=True, assign=True)


class XClip:
    """Use in a dedicated pre-confined process with trusted public inputs only."""

    identity = "xclip8-cpu-v1-" + PIN

    def __init__(self, folder):
        files = checked(folder)
        import torch
        from safetensors.torch import load
        from tokenizers import Tokenizer
        from transformers import XCLIPConfig, XCLIPModel

        params = json.loads(files["config.json"])
        config = XCLIPConfig.from_dict(params)
        require(
            config.vision_config.num_frames == COUNT
            and config.vision_config.image_size == 224
        )
        with torch.device("cpu"):
            model = XCLIPModel(config)
        state = load(files.pop("model.safetensors"))
        positions(model, state)
        self.model = model.eval()
        self.tokenizer = Tokenizer.from_str(files["tokenizer.json"].decode())
        self.tokenizer.enable_padding(pad_id=0)
        self.vision = json.loads(files["preprocessor_config.json"])

    def text(self, prompts):
        import torch

        rows = self.tokenizer.encode_batch(list(prompts))
        require(
            len(rows) == 2
            and all(0 < sum(e.attention_mask) <= len(e.ids) <= 77 for e in rows)
        )
        return dict(
            input_ids=torch.tensor([e.ids for e in rows], device="cpu"),
            attention_mask=torch.tensor([e.attention_mask for e in rows], device="cpu"),
        )

    def pixels(self, images):
        from torchvision.transforms import functional as ops
        import torch

        require(len(images) == COUNT)
        out = []
        for im in images:
            require(im.mode == "RGB" and max(im.size) <= 8 * min(im.size))
            x = ops.to_tensor(ops.center_crop(ops.resize(im, 256), 224))
            out.append(
                ops.normalize(x, self.vision["image_mean"], self.vision["image_std"])
            )
        return torch.stack(out).unsqueeze(0)

    def score(self, frames, prompts):
        import torch

        with torch.inference_mode():
            out = self.model(
                pixel_values=self.pixels(frames), **self.text(prompts)
            ).logits_per_video
            require(tuple(out.shape) == (1, 2))
            return tuple(out[0].tolist())
