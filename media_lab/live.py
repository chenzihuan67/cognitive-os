"""Check the source of an owner-initiated analysis outside decoding and scoring."""

from .portable import label, require


def source_check(view, token):
    def checkpoint():
        require(view.current() == token, "stale media source")

    return checkpoint


def bind_encoder(model, checkpoint):
    """Keep one encoder identity across all scores in this review."""
    identity = model.identity
    require(label(identity, 256), "invalid encoder identity")

    def active():
        require(model.identity == identity, "changed review encoder")
        checkpoint()

    return identity, active


def checked(frames, checkpoint):
    """Do not expose another decoded picture after the active review has ended."""
    try:
        checkpoint()
        for frame in frames:
            checkpoint()
            yield frame
        checkpoint()
    finally:
        close = getattr(frames, "close", None)
        if close is not None:
            close()
