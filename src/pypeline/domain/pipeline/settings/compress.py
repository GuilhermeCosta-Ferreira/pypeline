# ================================================================
# 0. Section: IMPORTS
# ================================================================
from dataclasses import dataclass


# ================================================================
# 1. Section: Functions
# ================================================================
@dataclass(frozen=True)
class Compress:
    """Pack the outputs of a run into one archive next to `out_dir`.

    Attributes:
        fmt: Extension of the archive, dot included.
        keep_files: If False, the packed files are deleted once the archive is complete.
    """

    fmt: str
    keep_files: bool = True
