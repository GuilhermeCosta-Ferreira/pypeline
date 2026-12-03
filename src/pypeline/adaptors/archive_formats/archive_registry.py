# ================================================================
# 0. Section: IMPORTS
# ================================================================
from ...domain import Registry
from .archive_format import ArchiveFormat


# ================================================================
# 1. Section: Functions
# ================================================================
class ArchiveRegistry(Registry[ArchiveFormat]):
    """Registry of archive formats, by file extension; `.zip` is built in.

    Examples:
        `write` gets the files to pack, the folder their names are relative to, and the
        archive to create:

        >>> @ArchiveRegistry.register(".tar.gz")
        ... class TarGzFormat:
        ...     def write(self, files: list[Path], root: Path, path: Path) -> None:
        ...         with tarfile.open(path, "w:gz") as archive:
        ...             for file in files:
        ...                 archive.add(file, file.relative_to(root))

        The key is the extension the pipeline file names:

            output:
              compress:
                fmt: .tar.gz
    """
