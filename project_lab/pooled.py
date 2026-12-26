"""Order-invariant comparison adapter for the existing replaceable image encoders."""

from math import fsum

from media_lab.portable import digest, encoded, require
from media_lab.vision import normalized
from .action import COUNT


class Pooled:
    """Memoize identical public pixels only during one comparison."""

    def __init__(self, model):
        self.model = model
        self.identity = "mean-frame-v1-" + model.identity
        self._images = {}
        self._prompts = {}

    def score(self, frames, prompts):
        require(len(frames) == COUNT and len(prompts) == 2)
        dim = self.model.dimension
        for q in prompts:
            if q not in self._prompts:
                require(len(self._prompts) < 2)
                self._prompts[q] = normalized(self.model.text(q), dim)
        images = []
        for frame in frames:
            require(frame.mode == "RGB")
            key = digest(encoded(frame.size) + frame.tobytes())
            if key not in self._images:
                require(len(self._images) <= COUNT)
                self._images[key] = normalized(self.model.image(frame), dim)
            images.append(self._images[key])
        return tuple(
            fsum(float(x @ self._prompts[q]) for x in images) / COUNT for q in prompts
        )
