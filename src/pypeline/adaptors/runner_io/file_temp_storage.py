# ================================================================
# 0. Section: IMPORTS
# ================================================================
import shutil

from uuid import uuid4
from typing import Self
from pathlib import Path
from dataclasses import dataclass, field

from ...domain.runner import ActorRecord, TempStorage
from ..temporary_formats import PickleFormat, TempFileFormat


# ================================================================
# 1. Section: Functions
# ================================================================
@dataclass
class FileTempStorage(TempStorage):
    """`TempStorage` that writes into one folder and deletes it on `clear`.

    Attributes:
        root: Folder for temp files; `clear` removes all of it, so never point it at
            a folder holding anything else.
        fmt: Must match the `FileLoader`'s `temp_fmt`.
    """

    root: Path
    fmt: TempFileFormat = field(default_factory=PickleFormat)
    _count: int = field(default=0, init=False)

    def put(self, actor: ActorRecord) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        path = (
            self.root
            / f"{actor.step_idx}_{actor.class_name}_{self._count}{self.fmt.extension}"
        )
        self._count += 1
        self.fmt.write(actor.object, path)
        return path

    def clear(self) -> int:
        size = sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file())
        shutil.rmtree(self.root, ignore_errors=True)
        return size

    def for_worker(self) -> Self:
        return type(self)(self.root / uuid4().hex, self.fmt)
