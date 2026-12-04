# ================================================================
# 0. Section: IMPORTS
# ================================================================
import logging

from typing import Any
from dataclasses import dataclass, field, replace
from concurrent.futures import BrokenExecutor, Executor, Future, wait

from pypeline.errors import RunnerError

from ..step import Step
from .saver import Saver
from .loader import Loader
from .run_stats import RunStats
from ..pipeline import Pipeline
from ..pipeline.wave import Wave
from .temp_storage import TempStorage
from .actors import ActorRecord, Actors
from .progress import NoProgress, Progress

logger = logging.getLogger(__name__)


# ================================================================
# 1. Section: Functions
# ================================================================
@dataclass
class Runner:
    """Run a `Pipeline`, allowing for all optimizations and boilerplate code to be
    standardized across projects.

    Attributes:
        loader: Lists input files and reads actors from disk.
        saver: Writes step outputs for each save point.
        temp_storage: Holds actors between phases; cleared when the run ends.
        progress: Told which phase and step are running.
        executor: Runs single steps on several actors at once; one by one if `None`.
        stats: Filled during the run, also when it fails.
    """

    loader: Loader
    saver: Saver
    temp_storage: TempStorage
    progress: Progress
    executor: Executor | None = None
    stats: RunStats = field(default_factory=RunStats)

    def run(self, pipeline: Pipeline) -> None:
        """Run every step of `pipeline` on the input files, wave by wave.

        Each wave runs its single steps actor by actor, then its global steps on all
        actors at once. Outputs are written only where save points ask for them.

        Raises:
            RunnerError: If a global step finds no actor of its input class, or a worker
                of `executor` dies.
        """
        files = self.loader.files(pipeline.input_settings)
        self.stats.inputs = [path for _, path in files]
        actors = Actors.from_files(files)
        if actors.table.is_empty():
            logger.warning("No input files to run on")

        for number, wave in enumerate(pipeline.waves, start=1):
            label = f"Wave {number}/{len(pipeline.waves)}"
            actors = self.run_singles(wave, actors, pipeline, label)
            actors = self.run_globals(wave, actors, pipeline, label)

        self.stats.temp_bytes = self.temp_storage.clear()

    # ================================================================
    # 2. Section: Singles and Globals
    # ================================================================
    def run_singles(
        self, wave: Wave, actors: Actors, pipeline: Pipeline, label: str
    ) -> Actors:
        # 0. Makes sure we have singles to run
        if not wave.single_steps:
            return actors

        # 1. Runs all the steps on each actor, keeping only references
        self.progress.start(f"{label} · singles", len(actors.table))
        if self.executor:
            return self.run_parallel(self.executor, wave, actors, pipeline)

        next_actors = []
        for actor in actors:
            next_actors.extend(self.run_stored(wave, pipeline, actor))
            self.progress.advance()

        return Actors.from_records(next_actors)

    def run_globals(
        self, wave: Wave, actors: Actors, pipeline: Pipeline, label: str
    ) -> Actors:
        if not wave.global_steps:
            return actors

        # 1. Gets all actors, but only records (initial state)
        live_actors = list(actors)
        self.progress.start(f"{label} · globals", len(wave.global_steps))

        for idx, step in wave.global_steps:
            # 2. Checks nothing broke
            targets = [a for a in live_actors if a.class_name == step.input_name]
            others = [a for a in live_actors if a.class_name != step.input_name]
            if not targets:
                raise RunnerError(
                    f"Global step {type(step).__name__} has no {step.input_name} to run on"
                )

            # 3. Builds a new record from loaded actors
            with self.stats.time_overhead("loading"):
                objects = [self.loader.load(a).object for a in targets]
            result_record = self.apply(pipeline, idx, step, objects)
            del objects

            # 4. Updates the list
            live_actors = others if step.mutable else others + targets
            if result_record is not None:
                live_actors.append(self.store(result_record))
            self.progress.advance()

        return Actors.from_records(live_actors)

    # ──────────────────────────────────────────────────────
    # 1.1 Subsection: Singles main Foundation
    # ──────────────────────────────────────────────────────
    def run_stored(
        self, wave: Wave, pipeline: Pipeline, actor: ActorRecord
    ) -> list[ActorRecord]:
        return [self.store(a) for a in self.run_item(wave, pipeline, actor)]

    def run_worker(
        self, wave: Wave, pipeline: Pipeline, actor: ActorRecord
    ) -> tuple[list[ActorRecord], Saver, RunStats]:
        """`run_stored` inside a worker; its saver and stats may be copies, so they are
        returned."""
        return self.run_stored(wave, pipeline, actor), self.saver, self.stats

    def run_parallel(
        self, executor: Executor, wave: Wave, actors: Actors, pipeline: Pipeline
    ) -> Actors:
        # 1. Gives each actor a runner of its own, so nothing is shared
        runners = [self.for_worker() for _ in actors]
        futures = [
            executor.submit(runner.run_worker, wave, pipeline, actor)
            for runner, actor in zip(runners, actors)
        ]

        # 2. Merges in input order
        next_actors: list[ActorRecord] = []
        try:
            for future in futures:
                next_actors.extend(self.merge(*future.result()))
                self.progress.advance()
        except BrokenExecutor as error:
            raise RunnerError(
                "A worker process died: see the error it printed above, or, if there is "
                "none, it may have run out of memory"
            ) from error
        finally:
            self.stop_workers(futures, runners)

        return Actors.from_records(next_actors)

    def run_item(
        self, wave: Wave, pipeline: Pipeline, actor: ActorRecord
    ) -> list[ActorRecord]:
        # 1. we start with only one actor, but we keep all of the actors
        with self.stats.time_overhead("loading"):
            live_actors = [self.loader.load(actor)]

        for idx, step in wave.single_steps:
            next_actors = []
            for live_actor in live_actors:
                if step.input_name != live_actor.class_name:
                    next_actors.append(live_actor)
                    continue

                result_record = self.apply(pipeline, idx, step, live_actor.object)

                if not step.mutable:
                    next_actors.append(live_actor)
                if result_record is not None:
                    next_actors.append(result_record)
            live_actors = next_actors

        return live_actors

    # ──────────────────────────────────────────────────────
    # 1.2 Subsection: Helper Functions
    # ──────────────────────────────────────────────────────
    def for_worker(self) -> Runner:
        return replace(
            self,
            saver=self.saver.for_worker(),
            temp_storage=self.temp_storage.for_worker(),
            progress=NoProgress(),
            executor=None,
            stats=RunStats(),
        )

    def merge(
        self, records: list[ActorRecord], saver: Saver, stats: RunStats
    ) -> list[ActorRecord]:
        with self.stats.time_overhead("saving"):
            self.saver.merge(saver)
        self.stats.merge(stats)
        return records

    def stop_workers(self, futures: list[Future], runners: list[Runner]) -> None:
        # Does nothing to merged workers, so it only matters when one failed
        for future in futures:
            future.cancel()
        wait(futures)
        for runner in runners:
            self.saver.discard(runner.saver)

    def store(self, actor: ActorRecord) -> ActorRecord:
        if actor.path is not None:  # already on disk
            return replace(actor, object=None)
        with self.stats.time_overhead("temp files"):
            path = self.temp_storage.put(actor)
        return replace(actor, path=path, object=None)

    def apply(
        self, pipeline: Pipeline, idx: int, step: Step, data: Any
    ) -> ActorRecord | None:
        name = pipeline.steps_names[idx]
        self.progress.step(name)
        try:
            with self.stats.time_step(idx):
                output = step.apply(data)
        except Exception as error:
            error.add_note(f"Raised in step {idx + 1} ({name})")
            raise
        if output is None:
            return None

        result_record = ActorRecord(
            path=None,
            step_idx=idx,
            class_name=step.output_name,
            object=output,
        )

        for save_point in pipeline.get_save_points_after(idx):
            with self.stats.time_overhead("saving"):
                self.saver.save(result_record, save_point)

        return result_record
