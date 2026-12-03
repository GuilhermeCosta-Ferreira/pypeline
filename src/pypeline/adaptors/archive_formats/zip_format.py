# ================================================================
# 0. Section: IMPORTS
# ================================================================
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .archive_registry import ArchiveRegistry


# ================================================================
# 1. Section: Functions
# ================================================================
@ArchiveRegistry.register(".zip")
class ZipFormat:
    """`ArchiveFormat` writing a compressed `.zip`."""

    def write(self, files: list[Path], root: Path, path: Path) -> None:
        with ZipFile(path, "w", ZIP_DEFLATED) as archive:
            for file in files:
                archive.write(file, file.relative_to(root))
