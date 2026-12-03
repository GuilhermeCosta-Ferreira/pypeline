# ================================================================
# 0. Section: IMPORTS
# ================================================================
from typing import Protocol


# ================================================================
# 1. Section: Functions
# ================================================================
class Progress(Protocol):
    """Shows how far a run is; the runner reports to it, phase by phase."""

    def start(self, phase: str, total: int) -> None:
        """Begin a phase made of `total` units: actors for singles, steps for
        globals."""

    def step(self, name: str) -> None:
        """Say which step of the phase is running now."""

    def advance(self) -> None:
        """Count one unit of the phase as done; no step is running until the next
        `step`."""


class NoProgress(Progress):
    """`Progress` that shows nothing, for the runners inside workers."""
