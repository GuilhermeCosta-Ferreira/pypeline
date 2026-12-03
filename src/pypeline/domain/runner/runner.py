# ================================================================
# 0. Section: IMPORTS
# ================================================================
import logging

from typing import Any
from dataclasses import dataclass, replace
from concurrent.futures import BrokenExecutor, Executor, as_completed, wait

from pypeline.errors import RunnerError

from ..step import Step
from .saver import Saver
from .loader import Loader
from .progress import NoProgress, Progress
from ..pipeline import Pipeline
from ..pipeline.wave import Wave
from .temp_storage import TempStorage
from .actors import ActorRecord, Actors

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
    """

    loader: Loader
    saver: Saver
    temp_storage: TempStorage
    progress: Progress
    executor: Executor | None = None

    def run(self, pipeline: Pipeline) -> None:
        """Run every step of `pipeline` on the input files, wave by wave.

        Each wave runs its single steps actor by actor, then its global steps on all
        actors at once. Outputs are written only where save points ask for them.

        Raises:
            RunnerError: If a global step finds no actor of its input class, or a worker
                of `executor` dies.
        """
        actors = Actors.from_files(self.loader.files(pipeline.input_settings))
        if actors.table.is_empty():
            logger.warning("No input files to run on")

        for number, wave in enumerate(pipeline.waves, start=1):
            label = f"Wave {number}/{len(pipeline.waves)}"
            actors = self.run_singles(wave, actors, pipeline, label)
            actors = self.run_globals(wave, actors, pipeline, label)

        self.temp_storage.clear()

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
            objects = [self.loader.load(a).object for a in targets]
            result_record = self._apply(pipeline, idx, step, objects)
            del objects

            # 4. Updates the list
            live_actors = others if step.mutable else others + targets
            if result_record is not None:
                live_actors.append(self._store(result_record))
            self.progress.advance()

        return Actors.from_records(live_actors)

    # ──────────────────────────────────────────────────────
    # 1.1 Subsection: Singles main Foundation
    # ──────────────────────────────────────────────────────
    def run_stored(
        self, wave: Wave, pipeline: Pipeline, actor: ActorRecord
    ) -> list[ActorRecord]:
        return [self._store(a) for a in self.run_item(wave, pipeline, actor)]

    def run_worker(
        self, wave: Wave, pipeline: Pipeline, actor: ActorRecord
    ) -> tuple[list[ActorRecord], Saver]:
        """`run_stored` inside a worker; its saver may be a copy, so it is returned."""
        return self.run_stored(wave, pipeline, actor), self.saver

    def run_parallel(
        self, executor: Executor, wave: Wave, actors: Actors, pipeline: Pipeline
    ) -> Actors:
        # 1. Gives each actor a runner of its own, so nothing is shared
        runners = [self._for_worker() for _ in actors]
        futures = [
            executor.submit(runner.run_worker, wave, pipeline, actor)
            for runner, actor in zip(runners, actors)
        ]

        # 2. Merges in input order, each as soon as all the ones before it are done
        next_actors: list[ActorRecord] = []
        merged = 0
        try:
            for future in as_completed(futures):
                future.result()  # raises as soon as one actor fails
                self.progress.advance()
                while merged < len(futures) and futures[merged].done():
                    records, saver = futures[merged].result()
                    self.saver.merge(saver)
                    next_actors.extend(records)
                    merged += 1
        except BrokenExecutor as error:
            raise RunnerError(
                "A worker process died: see the error it printed above, or, if there is "
                "none, it may have run out of memory"
            ) from error
        finally:
            # 3. On failure, stops the rest and deletes what they saved
            for future in futures[merged:]:
                future.cancel()
            wait(futures)
            for runner in runners[merged:]:
                self.saver.discard(runner.saver)

        return Actors.from_records(next_actors)

    def run_item(
        self, wave: Wave, pipeline: Pipeline, actor: ActorRecord
    ) -> list[ActorRecord]:
        # 1. we start with only one actor, but we keep all of the actors
        live_actors = [self.loader.load(actor)]

        for idx, step in wave.single_steps:
            next_actors = []
            for live_actor in live_actors:
                if step.input_name != live_actor.class_name:
                    next_actors.append(live_actor)
                    continue

                result_record = self._apply(pipeline, idx, step, live_actor.object)

                if not step.mutable:
                    next_actors.append(live_actor)
                if result_record is not None:
                    next_actors.append(result_record)
            live_actors = next_actors

        return live_actors

    # ──────────────────────────────────────────────────────
    # 1.2 Subsection: Helper Functions
    # ──────────────────────────────────────────────────────
    def _for_worker(self) -> Runner:
        return replace(
            self,
            saver=self.saver.for_worker(),
            temp_storage=self.temp_storage.for_worker(),
            progress=NoProgress(),
            executor=None,
        )

    def _store(self, actor: ActorRecord) -> ActorRecord:
        if actor.path is not None:  # already on disk
            return replace(actor, object=None)
        return replace(actor, path=self.temp_storage.put(actor), object=None)

    def _apply(
        self, pipeline: Pipeline, idx: int, step: Step, data: Any
    ) -> ActorRecord | None:
        self.progress.step(pipeline.steps_names[idx])
        output = step.apply(data)
        if output is None:
            return None

        result_record = ActorRecord(
            path=None,
            step_idx=idx,
            class_name=step.output_name,
            object=output,
        )

        for save_point in pipeline.get_save_points_after(idx):
            self.saver.save(result_record, save_point)

        return result_record
