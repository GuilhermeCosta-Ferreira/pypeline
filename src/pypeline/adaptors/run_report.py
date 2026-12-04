# ================================================================
# 0. Section: IMPORTS
# ================================================================
import re
import logging
import platform
import traceback

from typing import Self
from pathlib import Path
from textwrap import indent
from importlib.metadata import version
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .runner_io import FileSaver
from ..domain.pipeline import Pipeline
from ..domain.runner import RunStats

logger = logging.getLogger(__name__)


# ================================================================
# 1. Section: Functions
# ================================================================
@dataclass
class RunReport:
    """Writes a `.log` file about a run into `out_dir`, also when the run fails.

    Use it as a context manager around the run. A report that cannot be written only
    logs a warning, so it never hides the result or the error of the run.

    Attributes:
        pipeline: Pipeline being run; nothing is written if its output settings turn the
            report off.
        path: Pipeline file.
        source: Text of the pipeline file when it was read.
        workers: Description of the workers used.
        stats: Filled by the `Runner` during the run.
        saver: Knows what was saved.
        verbose: If True, print where the report is.
        archive: Archive holding the outputs, if one was made.
        started: When the run started.
    """

    pipeline: Pipeline
    path: Path
    source: str
    workers: str
    stats: RunStats
    saver: FileSaver
    verbose: bool = True
    archive: Path | None = field(default=None, init=False)
    started: datetime = field(default_factory=datetime.now, init=False)

    def __enter__(self) -> Self:
        self.started = datetime.now()
        return self

    def __exit__(self, _: object, error: BaseException | None, __: object) -> None:
        if not self.pipeline.output_settings.report:
            return

        out_dir = self.saver.out_dir.resolve()
        name = re.sub(r"[^\w.-]", "_", self.pipeline.global_settings.pipeline_name)
        target = out_dir / f"{name}_{self.started:%Y-%m-%d_%H-%M-%S}.log"
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            target.write_text(self.text(error), encoding="utf-8")
        except OSError as problem:
            logger.warning("Could not write the run report: %s", problem)
            return
        if self.verbose:
            print(f"Report in {target}")

    # ──────────────────────────────────────────────────────
    # 1.1 Subsection: Contents
    # ──────────────────────────────────────────────────────
    def text(self, error: BaseException | None) -> str:
        sections = [self.summary(error), self.steps()]
        if error:
            lines = "".join(traceback.format_exception(error))
            sections.append(f"Error\n{indent(lines, '  ')}")
        sections.append(
            f"Pipeline file ({self.path.resolve()})\n{indent(self.source, '  ')}"
        )
        return "\n\n".join(section.rstrip() for section in sections) + "\n"

    def summary(self, error: BaseException | None) -> str:
        took = format_time((datetime.now() - self.started).total_seconds())
        name = self.pipeline.global_settings.pipeline_name
        temp_bytes = self.stats.temp_bytes
        saved_to = self.archive or self.saver.out_dir.resolve()
        outputs = [self.archive] if self.archive else self.saver.paths
        rows = {
            "Started": f"{self.started:%Y-%m-%d %H:%M:%S}",
            "Pypeline": f"{version('pypeline')}, Python {platform.python_version()}, "
            f"{platform.platform(terse=True)}",
            "Workers": self.workers,
            "Inputs": f"{len(self.stats.inputs)} file(s), "
            f"{format_size(size_of(self.stats.inputs))}",
            "Outputs": f"{self.saver.count} saved, {format_size(size_of(outputs))}, "
            f"in {saved_to}",
            "Temp files": (
                "not measured" if temp_bytes is None else format_size(temp_bytes)
            ),
            "Max RAM": format_size(self.stats.max_ram),
        }
        title = f"{name}: {'failed' if error else 'finished'} after {took}"
        return "\n".join([title, *(f"{key:<12}{row}" for key, row in rows.items())])

    def steps(self) -> str:
        # 1. One row per step, in pipeline order
        rows = [["Step", "Scope", "Runs", "Total", "Mean", "Slowest", "Max RAM"]]
        names, scopes = self.pipeline.steps_names, self.pipeline.steps_scope
        for idx, (name, scope) in enumerate(zip(names, scopes)):
            times = self.stats.steps.get(idx, [])
            numbers = [sum(times), sum(times) / len(times), max(times)] if times else []
            cells = [format_time(n) for n in numbers] or ["-"] * 3
            ram = self.stats.step_ram.get(idx)
            cells.append("-" if ram is None else format_size(ram))
            rows.append([f"{idx + 1} {name}", scope, str(len(times)), *cells])

        # 2. Pads every column to its widest cell
        widths = [max(len(cell) for cell in column) for column in zip(*rows)]
        lines = [
            "  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip()
            for row in rows
        ]

        # 3. Time spent around the steps, and how to read the numbers
        overhead = [f"{key} {format_time(s)}" for key, s in self.stats.overhead.items()]
        lines.append("")
        if overhead:
            lines.append("Outside the steps: " + ", ".join(overhead))
        lines.append(
            "Max RAM is what the whole program used during the step, not the step alone; "
            "very short steps have none."
        )
        if self.workers != "1":
            lines.append(
                "With several workers, these times overlap and add up to more, and only "
                "global steps have a Max RAM."
            )
        return "\n".join(lines)


# ──────────────────────────────────────────────────────
# 1.2 Subsection: Helper Functions
# ──────────────────────────────────────────────────────
def format_time(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.2f} s"
    return str(timedelta(seconds=round(seconds)))


def format_size(size: float) -> str:
    for unit in ("B", "kB", "MB", "GB"):
        if size < 1000:
            return f"{size:.0f} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1000
    return f"{size:.1f} TB"


def size_of(paths: list[Path]) -> int:
    """Total size in bytes; folders count with everything inside, missing files as 0."""
    total = 0
    for path in paths:
        files = path.rglob("*") if path.is_dir() else [path]
        total += sum(file.stat().st_size for file in files if file.is_file())
    return total
