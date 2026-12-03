# ================================================================
# 0. Section: IMPORTS
# ================================================================
from pathlib import Path
from typing import Protocol


# ================================================================
# 1. Section: Functions
# ================================================================
class ArchiveFormat(Protocol):
    """Packs the saved outputs of a run into one file.

    Register it in `ArchiveRegistry`, which shows how to write one.
    """

    def write(self, files: list[Path], root: Path, path: Path) -> None:
        """Write `files` into a new archive at `path`, each named by its path relative
        to `root`.

        Raise if any cannot be added: the originals may be deleted after.
        """
        ...
