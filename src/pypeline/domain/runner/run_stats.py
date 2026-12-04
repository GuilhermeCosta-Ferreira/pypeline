# ================================================================
# 0. Section: IMPORTS
# ================================================================
from pathlib import Path
from time import perf_counter
from collections import defaultdict
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field


# ================================================================
# 1. Section: Functions
# ================================================================
@dataclass
class RunStats:
    """What a run did and how long it took.

    Attributes:
        inputs: Input files of the run.
        steps: Step index to the seconds each of its runs took.
        overhead: Task outside the steps (e.g. `loading`, `saving`) to its total seconds.
        temp_bytes: Size of the temp files the run wrote; `None` if it did not finish.
    """

    inputs: list[Path] = field(default_factory=list)
    steps: defaultdict[int, list[float]] = field(
        default_factory=lambda: defaultdict(list)
    )
    overhead: defaultdict[str, float] = field(
        default_factory=lambda: defaultdict(float)
    )
    temp_bytes: int | None = None

    @contextmanager
    def time_step(self, idx: int) -> Generator[None]:
        start = perf_counter()
        yield
        self.steps[idx].append(perf_counter() - start)

    @contextmanager
    def time_overhead(self, name: str) -> Generator[None]:
        start = perf_counter()
        yield
        self.overhead[name] += perf_counter() - start

    def merge(self, worker: RunStats) -> None:
        """Add the times measured by `worker`."""
        for idx, seconds in worker.steps.items():
            self.steps[idx].extend(seconds)
        for name, total in worker.overhead.items():
            self.overhead[name] += total
