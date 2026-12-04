# ================================================================
# 0. Section: IMPORTS
# ================================================================
from typing import Protocol, Self

from .actors import ActorRecord
from ..pipeline import SavePoint


# ================================================================
# 1. Section: Functions
# ================================================================
class Saver(Protocol):
    """Writes step outputs for save points."""

    def save(self, output: ActorRecord, point: SavePoint) -> None:
        """Write `output.object` where and how `point` says."""

    def for_worker(self) -> Self:
        """Return a saver for one worker, sharing nothing with this one; what it saves
        counts only once it is passed to `merge`."""
        ...

    def merge(self, worker: Self) -> None:
        """Take over what `worker` saved, as if it had been saved here now."""

    def discard(self, worker: Self) -> None:
        """Delete what `worker` saved; must do nothing if it was already merged."""
