# ================================================================
# 0. Section: IMPORTS
# ================================================================
from pathlib import Path
from typing import Protocol, Self

from .actors import ActorRecord


# ================================================================
# 1. Section: Functions
# ================================================================
class TempStorage(Protocol):
    """Holds actors between the phases of a run."""

    def put(self, actor: ActorRecord) -> Path:
        """Write `actor.object` and return a path the `Loader` can read it back from."""
        ...

    def clear(self) -> int:
        """Delete everything `put` wrote during the run and return its size in bytes."""
        ...

    def for_worker(self) -> Self:
        """Return a storage for one worker, sharing nothing with this one but still
        deleted by this one's `clear`."""
        ...
