# ================================================================
# 0. Section: IMPORTS
# ================================================================
import shutil

from uuid import uuid4
from typing import Self
from pathlib import Path
from dataclasses import dataclass, field

from pypeline.types import FormatsMap

from ..actor_io import ActorIORegistry
from ...domain.runner import ActorRecord
from ...domain.pipeline import SavePoint
from ..archive_formats import ArchiveRegistry


# ================================================================
# 1. Section: Functions
# ================================================================
@dataclass
class FileSaver:
    """`Saver` that writes through `ActorIORegistry`, one file per output format.

    Files are named `{class name}_{n}{extension}` with one counter for the whole run,
    so outputs never overwrite each other.

    Attributes:
        out_dir: Folder save points write into, under their `subdir` if set.
        fmts: Output formats used when a save point sets none for the class.
        count: Outputs saved so far; one saved in several formats counts once.
        paths: Files written so far.
        staging: Folder a worker writes into until it is merged; `None` outside workers.
        staged: Final folder and class name of each output in `staging`.
    """

    out_dir: Path
    fmts: FormatsMap
    count: int = field(default=0, init=False)
    paths: list[Path] = field(default_factory=list, init=False)
    staging: Path | None = field(default=None, init=False)
    staged: list[tuple[Path, str]] = field(default_factory=list, init=False)

    def save(self, output: ActorRecord, point: SavePoint) -> None:
        """Write `output.object` once per output format of its class.

        Raises:
            ValueError: If neither `point.fmts` nor `fmts` has a format for the class.
        """
        # 1. The save point's formats win over the output section's
        exts = extensions(point.fmts, output.class_name) or extensions(
            self.fmts, output.class_name
        )
        if not exts:
            raise ValueError(f"No output format for {output.class_name}")

        # 2. Writes one file per format, all sharing a name
        folder = self.out_dir / point.subdir if point.subdir else self.out_dir
        if self.staging:
            self.staged.append((folder, output.class_name))
            folder = self.staging
        folder.mkdir(parents=True, exist_ok=True)
        io = ActorIORegistry.get(output.class_name)
        for ext in exts:
            path = folder / f"{output.class_name}_{self.count}{ext}"
            io.save(output.object, path)
            self.paths.append(path.resolve())
        self.count += 1

    def for_worker(self) -> Self:
        worker = type(self)(self.out_dir, self.fmts)
        worker.staging = self.out_dir.resolve() / f".pypeline_{uuid4().hex}"
        return worker

    def merge(self, worker: Self) -> None:
        """Move the worker's files to their final folders, numbered from `count` on."""
        if not worker.staging or not worker.staged:
            return

        for number, (folder, class_name) in enumerate(worker.staged):
            old, new = f"{class_name}_{number}", f"{class_name}_{self.count}"
            folder.mkdir(parents=True, exist_ok=True)

            # Also moves extra files the writer made next to the one it was given
            for staged in sorted(worker.staging.glob(f"{old}[!0-9]*")):
                target = folder / staged.name.replace(old, new, 1)
                if target.is_dir():
                    shutil.rmtree(target)
                staged.replace(target)
                if staged in worker.paths:
                    self.paths.append(target.resolve())
            self.count += 1
        shutil.rmtree(worker.staging)

    def discard(self, worker: Self) -> None:
        if worker.staging:
            shutil.rmtree(worker.staging, ignore_errors=True)

    def archive(self, ext: str, keep_files: bool) -> Path:
        """Pack what this run saved into one file next to `out_dir` and return its path;
        unless `keep_files`, delete the packed files.

        Anything else in `out_dir` is left alone.
        """
        out_dir = self.out_dir.resolve()
        target = out_dir.with_name(f"{out_dir.name}{ext}")
        partial = out_dir.with_name(f"{out_dir.name}.partial{ext}")

        # 1. Replaces an older archive only once the new one is complete
        try:
            files = list_files(self.paths)
            ArchiveRegistry.get(ext).write(files, out_dir.parent, partial)
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)

        # 2. Deletes only what was packed, then the folders left empty
        if not keep_files:
            for path in self.paths:
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
                remove_empty_folders(path.parent, out_dir)
        return target


# ──────────────────────────────────────────────────────
# 1.1 Subsection: Helper Functions
# ──────────────────────────────────────────────────────
def extensions(fmts: FormatsMap, class_name: str) -> list[str]:
    return [ext for ext, name in fmts.items() if name == class_name]


def list_files(paths: list[Path]) -> list[Path]:
    """`paths` with each folder replaced by the files inside it."""
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files.extend(sorted(p for p in path.rglob("*") if p.is_file()))
        else:
            files.append(path)
    return files


def remove_empty_folders(folder: Path, root: Path) -> None:
    """Remove `folder` and its parents up to `root`, stopping at one that is not
    empty."""
    while folder.is_relative_to(root) and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent
