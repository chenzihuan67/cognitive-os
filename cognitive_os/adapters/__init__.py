"""Execution adapter interface; applications remain independent."""
from typing import Protocol

from .external import run_external


class Adapter(Protocol):
    def __call__(self, plan: dict, argv: list[str]) -> int: ...


ADAPTERS: dict[str, Adapter] = {"external": run_external}
