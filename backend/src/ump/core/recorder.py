import csv
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from itertools import combinations
from math import dist
from pathlib import Path
from statistics import fmean, pstdev
from typing import Any, Literal

from pydantic import BaseModel

from .clock import ClockProvider
from .logging_setup import LOG_DATE_FORMAT, LOG_FORMAT
from .models import GraphPatch, PlanGraph, SystemEvent, WorldKB
from .validator import ValidationResult

PlanStage = Literal["plan", "replan"]
PlanOutcome = Literal["APPLIED", "NO_OP", "STALE_RETRY", "REJECTED", "FAILED"]
_runtime_run: ContextVar[object | None] = ContextVar("runtime_run", default=None)
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


class ExperimentRecorder:
    def __init__(self, clock: ClockProvider, root: str | Path = "experiments") -> None:
        self._clock = clock
        self._root = Path(root)
        self.directory: Path | None = None

    def start(self, run_id: str, config: dict[str, Any]) -> Path:
        if not run_id or Path(run_id).name != run_id:
            raise ValueError("run_id 须为单个非空路径组件")
        # 自然时间只用于目录名，记录内的时间统一走逻辑时钟。
        directory = self._root / f"{datetime.now():%Y%m%d_%H%M%S}_{run_id}"
        directory.mkdir(parents=True, exist_ok=False)
        payload = {"run_id": run_id, "timestamp": self._clock.now(), "config": config}
        with (directory / "config_snapshot.json").open("w", encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2, default=_encode_model)
        (directory / "events.jsonl").touch()
        (directory / "plans.jsonl").touch()
        (directory / "commands.jsonl").touch()
        with (directory / "trajectories.csv").open("w", encoding="utf-8", newline="") as file:
            csv.writer(file).writerow(("timestamp", "drone_id", "x", "y", "z", "yaw", "battery_pct", "status"))
        self.directory = directory
        self._run_id = run_id
        self._started_at = payload["timestamp"]
        self._last_positions: dict[str, tuple[float, float, float]] = {}
        self._distance: dict[str, float] = {}
        self._battery_start: dict[str, float] = {}
        self._battery_last: dict[str, float] = {}
        self._min_separation: float | None = None
        self._discovered: dict[str, float] = {}
        self._confirmed: dict[str, float] = {}
        self._solve_times: list[float] = []
        self._replans = self._applied = self._rejected = 0
        return directory

    @contextmanager
    def runtime_log(self) -> Iterator[None]:
        if self.directory is None:
            raise RuntimeError("记录实验前须调用 start()")
        root = logging.getLogger()
        handler = logging.FileHandler(self.directory / "runtime.log", mode="w", encoding="utf-8")
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT))
        run = object()
        # 排除其他任务及超时后仍在收尾的规划线程，同时保留后台遥测等进程日志。
        handler.addFilter(lambda record: _runtime_run.get() in (None, run))
        token = _runtime_run.set(run)
        root.addHandler(handler)
        try:
            logger.info("任务开始 run_id=%s", self._run_id)
            yield
        except Exception:
            logger.exception("任务 %s 调度异常", self._run_id)
            raise
        finally:
            root.removeHandler(handler)
            handler.close()
            _runtime_run.reset(token)

    def record_command(self, record: dict[str, Any]) -> None:
        if self.directory is None:
            raise RuntimeError("记录实验前须调用 start()")
        payload = {**record, "timestamp": self._clock.now()}
        with (self.directory / "commands.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(payload, ensure_ascii=False, default=_encode_model) + "\n")

    def record_event(self, event: SystemEvent) -> None:
        if self.directory is None:
            raise RuntimeError("记录实验前须调用 start()")
        with (self.directory / "events.jsonl").open("a", encoding="utf-8") as file:
            record = event.model_copy(update={"timestamp": self._clock.now()})
            exclude = {"dedup_key"} if event.dedup_key is None else None
            file.write(record.model_dump_json(exclude=exclude) + "\n")
        target_id = event.payload.get("target_id")
        if isinstance(target_id, str):
            if event.event_type == "TARGET_DETECTED":
                self._remember_first(self._discovered, target_id, event.timestamp)
            elif event.event_type == "TARGET_CONFIRMED":
                self._remember_first(self._confirmed, target_id, event.timestamp)
        if event.event_type == "PATCH_REJECTED":
            self._rejected += 1

    def record_trajectories(self, kb: WorldKB) -> None:
        if self.directory is None:
            raise RuntimeError("记录实验前须调用 start()")
        timestamp = self._clock.now()
        airborne = []
        with (self.directory / "trajectories.csv").open("a", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            for drone in kb.drones.values():
                pose = drone.pose
                writer.writerow((
                    timestamp, drone.drone_id, pose.x, pose.y, pose.z,
                    pose.yaw, drone.battery_pct, drone.status,
                ))
                position = (pose.x, pose.y, pose.z)
                last = self._last_positions.get(drone.drone_id, position)
                self._distance[drone.drone_id] = self._distance.get(drone.drone_id, 0.0) + dist(last, position)
                self._last_positions[drone.drone_id] = position
                self._battery_start.setdefault(drone.drone_id, drone.battery_pct)
                self._battery_last[drone.drone_id] = drone.battery_pct
                if pose.z > 0 and drone.status != "OFFLINE":
                    airborne.append(position)
        for first, second in combinations(airborne, 2):
            separation = dist(first, second)
            if self._min_separation is None or separation < self._min_separation:
                self._min_separation = separation
        self.observe_targets(kb)

    def observe_targets(self, kb: WorldKB) -> None:
        for target in kb.targets.values():
            self._remember_first(self._discovered, target.target_id, target.timestamp)
            if target.confirmed:
                self._remember_first(self._confirmed, target.target_id, kb.timestamp)

    @staticmethod
    def _remember_first(times: dict[str, float], key: str, timestamp: float) -> None:
        times[key] = min(times.get(key, timestamp), timestamp)

    def record_plan(
        self, stage: PlanStage, outcome: PlanOutcome, solve_time_ms: float, version: int | None, *,
        event_id: str | None = None, graph: PlanGraph | None = None, patch: GraphPatch | None = None,
        validation: ValidationResult | None = None, reason: str | None = None,
    ) -> None:
        if self.directory is None:
            raise RuntimeError("记录实验前须调用 start()")
        record = {
            "timestamp": self._clock.now(), "stage": stage, "event_id": event_id,
            "solve_time_ms": solve_time_ms, "outcome": outcome, "version": version,
            "graph": graph, "patch": patch, "issues": validation.issues if validation is not None else [],
            "reason": reason,
        }
        with (self.directory / "plans.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False, default=_encode_model) + "\n")
        self._solve_times.append(solve_time_ms)
        if stage == "replan":
            self._replans += 1
            self._applied += int(outcome == "APPLIED")

    def finalize(self, final_state: str, failure_reason: str | None, kb: WorldKB) -> None:
        if self.directory is None:
            raise RuntimeError("记录实验前须调用 start()")
        self.observe_targets(kb)
        latency = [
            max(0.0, confirmed_at - self._discovered[target_id])
            for target_id, confirmed_at in self._confirmed.items() if target_id in self._discovered
        ]
        metrics = {
            "run_id": self._run_id, "final_state": final_state, "failure_reason": failure_reason,
            "makespan_sec": self._clock.now() - self._started_at,
            "distance_by_drone_m": self._distance, "total_distance_m": sum(self._distance.values()),
            "distance_std_m": pstdev(self._distance.values()) if self._distance else 0.0,
            "battery_consumed_by_drone_pct": {
                key: max(0.0, start - self._battery_last[key]) for key, start in self._battery_start.items()
            },
            "targets_discovered": len(self._discovered), "targets_confirmed": len(self._confirmed),
            "avg_target_confirm_latency_sec": fmean(latency) if latency else None,
            "replan_count": self._replans, "patch_applied_count": self._applied,
            "patch_rejected_count": self._rejected,
            "avg_solve_time_ms": fmean(self._solve_times) if self._solve_times else None,
            "min_inter_drone_distance_m": self._min_separation,
        }
        with (self.directory / "metrics.json").open("w", encoding="utf-8") as file:
            json.dump(metrics, file, ensure_ascii=False, indent=2)
        logger.info("任务结束 run_id=%s state=%s reason=%s", self._run_id, final_state, failure_reason)


def _encode_model(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    raise TypeError(f"无法记录配置类型 {type(value).__name__}")
