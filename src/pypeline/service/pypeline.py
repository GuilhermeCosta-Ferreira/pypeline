# ================================================================
# 0. Section: IMPORTS
# ================================================================
import os
import logging
import pkgutil
import tempfile
import importlib
import multiprocessing

from pathlib import Path
from typing import get_args
from contextlib import nullcontext
from dataclasses import dataclass, field
from concurrent.futures import Executor, ProcessPoolExecutor, ThreadPoolExecutor

from pypeline.types import Backend
from pypeline.errors import PipelineError, RunnerError

from ..adaptors import (
    TempFileFormat,
    PickleFormat,
    ArchiveRegistry,
    FileLoader,
    FileSaver,
    FileTempStorage,
    RichProgress,
    RunReport,
    RamSampler,
    PipelineLoader,
)
from ..domain.runner import RunStats
from ..domain import Runner, Pipeline, PipelineBuilder

logger = logging.getLogger(__name__)


# ================================================================
# 1. Section: Functions
# ================================================================
@dataclass
class Pypeline:
    """One pipeline file, checked on creation and ready to run.

    Creating it imports `packages`, so their steps and `ActorIO`s get registered, then
    reads the pipeline file and checks that every section, step and save point is
    valid, so mistakes surface before any data is processed.

    Attributes:
        path: Pipeline YAML file to read.
        packages: Names of the modules that register your steps and `ActorIO`s, as you
            would write them in an `import`. A package also has every module inside it
            imported, so new steps are picked up without editing an `__init__.py`.
            Name the package that holds them, not your whole project, or scripts in it
            get imported (and run) too.
        temp_fmt: Format for the intermediate files written between steps.
        temp_root: Folder in which each run creates its own temporary folder; the
            system temp folder if `None`. Point it at a disk with enough space when
            intermediates are large. Only the per-run folder is deleted, never
            `temp_root` itself.
        workers: How many actors the single steps work on at once; `1` (default) runs
            them one by one and `-1` uses one worker per core. It is capped at the number
            of cores. The outputs are the same for any number, but memory grows with it,
            as each worker loads its own actor.
        backend: What the workers are when there are several. `"processes"` (default)
            also speeds up Python loops, but steps must be picklable and the script must
            call `run` under `if __name__ == "__main__":`, since every process imports
            the script again. `"threads"` needs neither and shares the steps, which
            suits one holding a large model, but `run` must then not change `self`, and
            steps that are mostly Python code get no faster.
        verbose: `1` (default) shows a progress bar for each phase and, at the end, how
            many outputs were saved and where. `0` shows neither; warnings still appear.
        pipeline: The validated pipeline built from `path`.

    Raises:
        ModuleNotFoundError: If a name in `packages` cannot be imported.
        FileNotFoundError: If `path` does not exist.
        PipelineError: If the file is not a mapping of sections, or a section, step or
            save point is invalid, or the steps cannot run in the given order, or the
            archive format is not registered.
        ValueError: If `workers` is neither `-1` nor at least `1`, or `backend` is
            unknown.

    Examples:
        >>> pypeline = Pypeline(Path("denoise.yaml"), packages=["my_project.steps"])
        >>> pypeline.run()

        Keeping intermediates on a scratch disk:

        >>> Pypeline(
        ...     Path("denoise.yaml"),
        ...     packages=["my_project.steps"],
        ...     temp_root=Path("/scratch"),
        ... ).run()
    """

    path: Path

    packages: list[str] = field(default_factory=list)
    temp_fmt: TempFileFormat = field(default_factory=PickleFormat)
    temp_root: Path | None = None
    workers: int = 1
    backend: Backend = "processes"
    verbose: int = 1

    pipeline: Pipeline = field(init=False)
    _source: str = field(init=False, repr=False)

    def __post_init__(self) -> None:
        check_workers(self.workers, self.backend)
        import_packages(self.packages)
        draft = PipelineLoader().read(self.path)
        self._source = self.path.read_text(encoding="utf-8", errors="replace")
        self.pipeline = PipelineBuilder().build(draft)
        check_archive_format(self.pipeline)

    def run(self) -> None:
        """Run every step on the input files and write the outputs the save points ask
        for.

        Shows progress and prints how many outputs were saved and where, unless
        `verbose` is `0`. Logs a warning if nothing was saved.
        If the pipeline file sets `compress`, the outputs are archived once every step
        has run.
        Unless the pipeline file sets `report: false`, a `.log` file with the times, RAM,
        sizes and pipeline file of the run is written into `out_dir`, including when it fails.
        Intermediate files are deleted when the run ends, including when it fails.
        Errors raised inside a step are not caught.

        Raises:
            RunnerError: If a source's path does not exist, or a global step finds no
                actor of its input class, or a worker process dies, or several processes
                are used without `if __name__ == "__main__":`.
            ValueError: If an actor class has no registered `ActorIO`, its `ActorIO`
                cannot read or write a needed extension, or a saved class has no output
                format.
        """
        check_main_guard()
        output = self.pipeline.output_settings
        compress = output.compress
        saver = FileSaver(output.out_dir, output.fmts)
        saved_to = output.out_dir.resolve()
        count = worker_count(self.workers)
        report = RunReport(
            pipeline=self.pipeline,
            path=self.path,
            source=self._source,
            workers=f"{count} ({self.backend})" if count > 1 else "1",
            stats=RunStats(),
            saver=saver,
            verbose=self.verbose > 0,
        )

        # 1. Runs with a temp folder that is removed even on failure
        with (
            report,
            RamSampler(report.stats, enabled=output.report),
            tempfile.TemporaryDirectory(prefix="pypeline_", dir=self.temp_root) as tmp,
            RichProgress(enabled=self.verbose > 0) as progress,
            worker_pool(count, self.backend, self.packages) as executor,
        ):
            runner = Runner(
                loader=FileLoader(temp_fmt=self.temp_fmt),
                saver=saver,
                temp_storage=FileTempStorage(root=Path(tmp), fmt=self.temp_fmt),
                progress=progress,
                executor=executor,
                stats=report.stats,
            )
            runner.run(self.pipeline)

            # 2. Packs the outputs once they are all saved
            if compress and saver.count:
                progress.start("Compressing", 1)
                with report.stats.time_overhead("compressing"):
                    saved_to = saver.archive(compress.fmt, compress.keep_files)
                report.archive = saved_to
                progress.advance()

        # 3. Says where the results are
        if not saver.count:
            logger.warning("The run finished but saved nothing")
        elif self.verbose > 0:
            print(f"Saved {saver.count} output(s) to {saved_to}")


# ──────────────────────────────────────────────────────
# 1.1 Subsection: Helper Functions
# ──────────────────────────────────────────────────────
def import_packages(names: list[str]) -> None:
    """Import each module in `names`; for a package, also every module under it."""
    for name in names:
        module = importlib.import_module(name)
        if hasattr(module, "__path__"):
            for info in pkgutil.walk_packages(module.__path__, prefix=f"{name}."):
                importlib.import_module(info.name)


def worker_count(workers: int) -> int:
    cores = os.process_cpu_count() or 1
    return cores if workers == -1 else min(workers, cores)


def worker_pool(
    count: int, backend: Backend, packages: list[str]
) -> Executor | nullcontext[None]:
    """Pool of processes or threads, or a context giving `None` if one is enough."""
    if count == 1:
        return nullcontext()
    if backend == "threads":
        return ThreadPoolExecutor(count)
    return ProcessPoolExecutor(
        count,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=import_packages,  # fills the registries, empty in a new process
        initargs=(packages,),
    )


def check_workers(workers: int, backend: Backend) -> None:
    """Raise `ValueError` if `workers` or `backend` is not an accepted value."""
    if workers < 1 and workers != -1:
        raise ValueError(f"workers must be -1 or at least 1, got {workers}")
    if backend not in get_args(Backend):
        raise ValueError(f"backend must be one of {get_args(Backend)}, got {backend!r}")


def check_main_guard() -> None:
    """Raise `RunnerError` if a starting worker process is running the user's script."""
    if getattr(multiprocessing.current_process(), "_inheriting", False):
        raise RunnerError(
            'To use several processes, call `run` under `if __name__ == "__main__":`'
        )


def check_archive_format(pipeline: Pipeline) -> None:
    """Raise `PipelineError` if `compress` names a format that is not registered; the
    domain cannot see the archive formats, so `PipelineBuilder` cannot check it."""
    compress = pipeline.output_settings.compress
    if compress and not ArchiveRegistry.has(compress.fmt):
        raise PipelineError(
            f"[output.compress] unknown format {compress.fmt!r}. "
            f"Registered: {sorted(ArchiveRegistry.known_keys())}"
        )
