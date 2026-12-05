"""Contract for local text generation and model provenance."""
from typing import Protocol, TypedDict


class ModelRecord(TypedDict):
    provider: str
    name: str
    version: str | None
    source: str | None
    license: str | None
    capabilities: list[str]


class TextProvider(Protocol):
    def describe(self, model: str) -> ModelRecord: ...
    def generate_text(self, model: str, prompt: str) -> dict: ...
