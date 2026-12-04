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
    """What a run did, how long it took and how much RAM it used.

    Attributes:
        inputs: Input files of the run.
        steps: Step index to the seconds each of its runs took.
        overhead: Task outside the steps (e.g. `loading`, `saving`) to its total seconds.
        temp_bytes: Size of the temp files the run wrote; `None` if it did not finish.
        max_ram: Most bytes of RAM in use at once.
        step_ram: Step index to the most bytes in use while it ran; steps run by workers
            are missing.
        current_step: Index of the last step started, until it finishes.
    """

    inputs: list[Path] = field(default_factory=list)
    steps: defaultdict[int, list[float]] = field(
        default_factory=lambda: defaultdict(list)
    )
    overhead: defaultdict[str, float] = field(
        default_factory=lambda: defaultdict(float)
    )
    temp_bytes: int | None = None
    max_ram: int = 0
    step_ram: dict[int, int] = field(default_factory=dict)
    current_step: int | None = None

    @contextmanager
    def time_step(self, idx: int) -> Generator[None]:
        self.current_step = idx
        start = perf_counter()
        yield
        self.steps[idx].append(perf_counter() - start)
        self.current_step = None

    @contextmanager
    def time_overhead(self, name: str) -> Generator[None]:
        start = perf_counter()
        yield
        self.overhead[name] += perf_counter() - start

    def record_ram(self, size: int) -> None:
        """Count `size` bytes in use now, for the run and the current step."""
        step = self.current_step
        self.max_ram = max(self.max_ram, size)
        if step is not None:
            self.step_ram[step] = max(self.step_ram.get(step, 0), size)

    def merge(self, worker: RunStats) -> None:
        """Add the times measured by `worker`."""
        for idx, seconds in worker.steps.items():
            self.steps[idx].extend(seconds)
        for name, total in worker.overhead.items():
            self.overhead[name] += total
