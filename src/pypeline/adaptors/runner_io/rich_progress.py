# ================================================================
# 0. Section: IMPORTS
# ================================================================
from typing import Self

from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress as Bars,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)

from ...domain.runner import Progress


# ================================================================
# 1. Section: Functions
# ================================================================
class RichProgress(Progress):
    """`Progress` that draws one bar per phase in the terminal.

    Use it as a context manager: the bars are live only inside the `with`.

    Args:
        enabled: If False, nothing is drawn.
    """

    def __init__(self, enabled: bool = True) -> None:
        self._phase = ""
        self._task = TaskID(0)
        self._bars = Bars(
            SpinnerColumn(finished_text="✓"),
            TextColumn("{task.description}", markup=False),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            disable=not enabled,
        )

    def __enter__(self) -> Self:
        self._bars.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._bars.stop()

    def start(self, phase: str, total: int) -> None:
        self._phase = phase
        self._task = self._bars.add_task(phase, total=total)

    def step(self, name: str) -> None:
        self._bars.update(self._task, description=f"{self._phase} · {name}")

    def advance(self) -> None:
        self._bars.update(self._task, advance=1, description=self._phase)
