# ================================================================
# 0. Section: IMPORTS
# ================================================================
import psutil
import multiprocessing

from typing import Self
from threading import Event, Thread

from ..domain.runner import RunStats


# ================================================================
# 1. Section: Functions
# ================================================================
class RamSampler:
    """Measures the RAM in use from a thread while the `with` block runs.

    Peaks shorter than `interval` seconds can be missed.
    """

    def __init__(
        self, stats: RunStats, enabled: bool = True, interval: float = 0.05
    ) -> None:
        self.stats = stats
        self.enabled = enabled
        self.interval = interval
        self._stop = Event()
        self._thread = Thread(target=self._sample, daemon=True)

    def __enter__(self) -> Self:
        if self.enabled:
            self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        if self.enabled:
            self._stop.set()
            self._thread.join()

    def _sample(self) -> None:
        self.stats.record_ram(ram_in_use())
        while not self._stop.wait(self.interval):
            self.stats.record_ram(ram_in_use())


# ──────────────────────────────────────────────────────
# 1.1 Subsection: Helper Functions
# ──────────────────────────────────────────────────────
def ram_in_use() -> int:
    """Bytes used by this process and its worker processes; memory they share counts
    once for each."""
    total = psutil.Process().memory_info().rss
    for worker in multiprocessing.active_children():
        try:
            total += psutil.Process(worker.pid).memory_info().rss
        except psutil.Error:  # it ended in the meantime
            continue
    return total
