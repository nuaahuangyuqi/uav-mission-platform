import asyncio
import logging
import math
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass
from graphlib import TopologicalSorter
from time import perf_counter
from typing import Any, Literal, TypeVar
from uuid import uuid4

from pydantic import BaseModel, ValidationError

from ump.interfaces import DronePlugin, MonitorPlugin, PlannerPlugin, SkillPlugin, TaskPlugin

from .clock import ClockProvider
from .event_bus import EventBus
from .models import (
    EventType, GraphPatch, KBDelta, MissionIR, NodeStatus, PlanGraph, PlanNode, SpatialTaskItem, SystemEvent, WorldKB,
)
from .plan_updates import loop_path, patch_candidate, skip_dependents
from .recorder import ExperimentRecorder
from .validator import ACTIVE_STATUSES, UNAVAILABLE_DRONE_STATES, ValidationResult, Validator
from .world_store import WorldStore

SchedulerState = Literal[
    "IDLE", "PRECHECK", "PLANNING", "EXECUTING", "REPLANNING", "COMPLETED", "ABORTED",
]
StopMode = Literal["HOVER", "RTL"]
ALGORITHM_TIMEOUT = 5.0
MAX_PATCH_RETRIES = 2
TERMINAL_STATES = {"COMPLETED", "ABORTED"}
T = TypeVar("T")
logger = logging.getLogger(__name__)


def _elapsed_ms(started: float) -> float:
    return (perf_counter() - started) * 1000


@dataclass
class _Execution:
    node_id: str
    drone_id: str
    skill: SkillPlugin | None
    steps: list[dict[str, Any]]
    completed_steps: int
    completed_commands: list[dict[str, Any]]
    total_steps: int
    cmd_id: str | None = None
    current_step: dict[str, Any] | None = None
    command_started: float = 0.0
    task: asyncio.Task[None] | None = None
    braking: bool = False
    progress: float = 0.0


class PlanScheduler:
    def __init__(
        self,
        clock: ClockProvider,
        world_store: WorldStore,
        event_bus: EventBus,
        validator: Validator,
        drones: Mapping[str, DronePlugin],
        *,
        recorder: ExperimentRecorder | None = None,
        monitors: tuple[tuple[MonitorPlugin, BaseModel], ...] = (),
        tick_interval: float = 0.2,
        algorithm_timeout: float | None = None,
        replan_failure_policy: Literal["abort", "reject"] = "abort",
        task_plugin: TaskPlugin | None = None,
        plan_timeout: float | None = None,
        replan_timeout: float | None = None,
        cancel_timeout: float = 3.0,
    ) -> None:
        for name, value in (("tick_interval", tick_interval), ("cancel_timeout", cancel_timeout)):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} 须为正有限数")
        for name, value in (
            ("algorithm_timeout", algorithm_timeout), ("plan_timeout", plan_timeout), ("replan_timeout", replan_timeout),
        ):
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError(f"{name} 须为正有限数")
        if replan_failure_policy not in {"abort", "reject"}:
            raise ValueError("replan_failure_policy 须为 abort 或 reject")
        self.clock = clock
        self.world_store = world_store
        self.event_bus = event_bus
        self.validator = validator
        self.drones = dict(drones)
        self.recorder = recorder if recorder is not None else ExperimentRecorder(clock)
        self.monitors = monitors
        self.tick_interval = tick_interval
        self.algorithm_timeout = algorithm_timeout
        self.plan_timeout = plan_timeout
        self.replan_timeout = replan_timeout
        self.cancel_timeout = cancel_timeout
        self.replan_failure_policy = replan_failure_policy
        self.task_plugin = task_plugin
        self.state: SchedulerState = "IDLE"
        self.last_validation: ValidationResult | None = None
        self.failure_reason: str | None = None

        self._graph: PlanGraph | None = None
        self._microstep_revision = 0
        self._node_order: list[str] = []
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._stopping = asyncio.Event()
        self._executions: dict[str, _Execution] = {}
        self._node_failures: dict[str, str] = {}
        self._replan_in_progress = False
        self._event_in_progress = False
        self._goal_announced = False
        self._cmd_seq = 0

    @property
    def active_graph(self) -> PlanGraph | None:
        return self._graph.model_copy(deep=True) if self._graph is not None else None

    @property
    def graph_version(self) -> int | None:
        return self._graph.version if self._graph is not None else None

    @property
    def graph_stream_revision(self) -> tuple[int | None, int]:
        return self.graph_version, self._microstep_revision

    async def run(
        self, mission: MissionIR, planner: PlannerPlugin, config: BaseModel, *, run_id: str | None = None,
        planner_plugin_id: str | None = None, monitor_plugin_ids: tuple[str, ...] | None = None,
    ) -> SchedulerState:
        if self.state != "IDLE":
            raise RuntimeError("PlanScheduler 每个实例只运行一次任务")
        self.state = "PRECHECK"
        run_id = run_id if run_id is not None else uuid4().hex
        mission = mission.model_copy(deep=True)
        config = config.model_copy(deep=True)
        replans: asyncio.Queue[SystemEvent] = asyncio.Queue()
        recording = False
        with self.event_bus.subscribe() as events, ExitStack() as runtime:
            try:
                monitor_ids = (
                    tuple(type(plugin).__name__ for plugin, _ in self.monitors)
                    if monitor_plugin_ids is None else monitor_plugin_ids
                )
                self.recorder.start(run_id, {
                    "mission": mission, "planner": type(planner).__name__, "planner_config": config,
                    "planner_plugin_id": planner_plugin_id, "task_plugin_id": mission.task_plugin_id,
                    "drone_ids": mission.assigned_drone_ids,
                    "monitors": [
                        {"plugin": type(plugin).__name__, "plugin_id": plugin_id, "config": options}
                        for (plugin, options), plugin_id in zip(self.monitors, monitor_ids, strict=True)
                    ],
                    "algorithm_timeout": self._algorithm_budget(), "replan_failure_policy": self.replan_failure_policy,
                    "plan_timeout_sec": self._plan_budget(), "replan_timeout_sec": self._replan_budget(),
                    "cancel_timeout_sec": self.cancel_timeout, "tick_interval_sec": self.tick_interval,
                })
                recording = True
                runtime.enter_context(self.recorder.runtime_log())
                await self.world_store.begin_run()
                world = await self.world_store.snapshot()
                for drone_id in mission.assigned_drone_ids:
                    if drone_id not in world.drones and drone_id in self.drones:
                        latest = self.drones[drone_id].get_latest_state()
                        if latest.drone_id != drone_id:
                            raise ValueError(f"适配器 {drone_id} 返回了 {latest.drone_id} 的状态")
                        await self.world_store.update_telemetry(latest, received_at=latest.last_heartbeat_ts)
                await self._check_heartbeats()
                world = await self.world_store.snapshot()
                self._record_fleet(mission, world)
                self.last_validation = self.validator.validate_mission(mission, world)
                for drone_id in mission.assigned_drone_ids:
                    if drone_id not in self.drones:
                        self.last_validation.add("MISSING_ADAPTER", drone_id, "未接入无人机适配器")
                if not self.last_validation.ok:
                    self.failure_reason = "任务输入预检失败"
                    self.state = "ABORTED"
                    return self.state
                if self.state == "ABORTED":
                    return self.state

                await self._publish_task_areas(mission)
                self.state = "PLANNING"
                async with asyncio.TaskGroup() as group:
                    ticker = group.create_task(self._tick(mission))
                    consumer = group.create_task(self._consume_events(events, replans, mission))
                    solve_started = perf_counter()
                    initial_plan = group.create_task(self._call_algorithm(
                        planner.plan, mission.model_copy(deep=True), world, config.model_copy(deep=True),
                        timeout_sec=self._plan_budget(),
                    ))
                    stopping = group.create_task(self._stopping.wait())
                    try:
                        await asyncio.wait((initial_plan, stopping), return_when=asyncio.FIRST_COMPLETED)
                        if self._stopping.is_set():
                            initial_plan.cancel()
                            self.recorder.record_plan(
                                "plan", "FAILED", _elapsed_ms(solve_started), None, reason=self.failure_reason,
                            )
                            return self.state
                        graph, solve_time, failure = initial_plan.result()
                        async with self._lock:
                            if self.state != "ABORTED" and graph is not None:
                                self.last_validation = self.validator.validate_graph(
                                    graph, mission.frame, await self.world_store.snapshot(), mission=mission,
                                )
                                for node in graph.nodes.values():
                                    if node.status == "RUNNING":
                                        self.last_validation.add("INVALID_INITIAL_STATUS", node.node_id, "初始图不能含运行中节点")
                                self._check_assignments(graph, mission, self.last_validation)
                                if self.last_validation.ok:
                                    self._set_graph(graph.model_copy(deep=True))
                                    self.state = "EXECUTING"
                                    self.recorder.record_plan("plan", "APPLIED", solve_time, graph.version, graph=graph)
                                else:
                                    self.recorder.record_plan(
                                        "plan", "REJECTED", solve_time, graph.version, graph=graph,
                                        validation=self.last_validation, reason="初始执行图校验失败",
                                    )
                                    await self._abort_locked(mission, "初始执行图校验失败")
                            else:
                                self.recorder.record_plan(
                                    "plan", "FAILED", solve_time, graph.version if graph is not None else None,
                                    graph=graph, reason=failure or self.failure_reason or "初始规划未返回执行图",
                                )
                                if self.state != "ABORTED":
                                    await self._abort_locked(mission, "初始规划失败")
                        if self.state != "ABORTED":
                            worker = group.create_task(self._process_replans(replans, mission, planner, config))
                            try:
                                await self._drive(group, events, replans, mission, run_id)
                            finally:
                                worker.cancel()
                    finally:
                        stopping.cancel()
                        ticker.cancel()
                        consumer.cancel()
            finally:
                if self.state not in TERMINAL_STATES:
                    await self._abort(mission, "调度中止")
                if recording:
                    while not events.empty():
                        self.recorder.record_event(events.get_nowait())
                    final_world = await self.world_store.snapshot()
                    self._record_fleet(mission, final_world)
                    self.recorder.finalize(self.state, self.failure_reason, final_world)
        return self.state

    async def stop(self, mode: StopMode = "HOVER", *, source: Literal["operator", "shutdown"] = "operator") -> None:
        if self.state == "IDLE" or self.state in TERMINAL_STATES:
            return
        await self.event_bus.publish(self._event(
            "EMERGENCY_STOP", "scheduler", {"mode": mode, "requested_by": source}, severity="CRITICAL"
        ))

    def _algorithm_budget(self) -> float:
        return ALGORITHM_TIMEOUT if self.algorithm_timeout is None else self.algorithm_timeout

    def _plan_budget(self) -> float:
        return self._algorithm_budget() if self.plan_timeout is None else self.plan_timeout

    def _replan_budget(self) -> float:
        return self._algorithm_budget() if self.replan_timeout is None else self.replan_timeout

    async def _call_algorithm(
        self, algorithm: Callable[..., T], *args: Any, timeout_sec: float | None = None,
    ) -> tuple[T | None, float, str | None]:
        # 算法预算和求解耗时使用单调时钟，仿真倍速只影响任务逻辑时长。
        started = perf_counter()
        budget = self._algorithm_budget() if timeout_sec is None else timeout_sec
        try:
            output = await asyncio.wait_for(asyncio.to_thread(algorithm, *args), budget)
        except Exception as exc:
            # 算法线程只拿快照，超时后即使晚返回也无法修改运行中的图。
            logger.exception("规划算法 %s 异常或超时", algorithm.__name__)
            reason = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            return None, _elapsed_ms(started), reason
        return output, _elapsed_ms(started), None

    async def on_payload_packet(self, drone_id: str, packet: dict[str, Any]) -> None:
        async with self._lock:
            if self.state != "EXECUTING":
                return
            # 同一目标可能被多架无人机同时上报，下一包须看到上一包写入的目标。
            for monitor, config in self.monitors:
                delta, events = await monitor.on_payload_packet(
                    drone_id, deepcopy(packet), await self.world_store.snapshot(), config
                )
                await self._apply_monitor_output(delta, events)

    async def _drive(
        self,
        group: asyncio.TaskGroup,
        events: asyncio.Queue[SystemEvent],
        replans: asyncio.Queue[SystemEvent],
        mission: MissionIR,
        run_id: str,
    ) -> None:
        while True:
            self._wake.clear()
            async with self._lock:
                if self.state in TERMINAL_STATES:
                    return
                assert self._graph is not None
                await self._evaluate_goal(mission)
                loop_reset = await self._dispatch_ready(group, mission, run_id)
                if self.state in TERMINAL_STATES:
                    return
                if (
                    loop_reset or self._executions or self._replan_in_progress or self._event_in_progress
                    or not events.empty() or not replans.empty()
                ):
                    continue_driving = True
                else:
                    continue_driving = False
                    nodes = self._graph.nodes.values()
                    failed = next((node for node in nodes if node.status == "FAILED"), None)
                    if failed is not None:
                        reason = self._node_failures.get(failed.node_id, f"节点 {failed.node_id} 执行失败")
                        await self._abort_locked(mission, reason)
                    elif any(node.status in ACTIVE_STATUSES for node in nodes):
                        await self._abort_locked(mission, "执行图存在无法推进的节点")
                    elif not await self._evaluate_goal(mission):
                        await self._abort_locked(mission, "任务结束但未达成目标判据")
                    else:
                        self.state = "COMPLETED"
                if not continue_driving:
                    return
            if loop_reset:
                await asyncio.sleep(0)
            else:
                await self._wake.wait()

    async def _evaluate_goal(self, mission: MissionIR) -> bool:
        if self.task_plugin is None or mission.is_continuous:
            return True
        achieved, progress, details = self.task_plugin.evaluate_goal(
            mission.model_copy(deep=True), await self.world_store.snapshot(),
        )
        if achieved and not self._goal_announced:
            self._goal_announced = True
            await self.event_bus.publish(self._event(
                "GOAL_ACHIEVED", "scheduler", {"progress": progress, "details": details},
                replan=self.task_plugin.goal_triggers_replan,
            ))
        return achieved

    async def _dispatch_ready(self, group: asyncio.TaskGroup, mission: MissionIR, run_id: str) -> bool:
        assert self._graph is not None
        while True:
            advanced_barrier = False
            waiting_drones: set[str] = set()
            for node_id in self._node_order:
                node = self._graph.nodes[node_id]
                if node.status not in {"PENDING", "READY"}:
                    continue
                if node.drone_id is not None:
                    # 回环只重置同机技能，即使共用屏障已完成，也要先执行同机链上的首个待执行节点。
                    if node.drone_id in waiting_drones or node.drone_id in self._executions:
                        continue
                    waiting_drones.add(node.drone_id)
                if not all(self._graph.nodes[parent].status == "SUCCEEDED" for parent in node.depends_on):
                    continue
                if node.node_type == "SYNC_BARRIER":
                    await self._complete_node(node)
                    advanced_barrier = True
                    continue

                assert node.drone_id is not None
                kb = await self.world_store.snapshot()
                if kb.drones[node.drone_id].status in UNAVAILABLE_DRONE_STATES:
                    await self._fail_node(node, "无人机当前不可执行指令")
                    continue
                result, skill, steps = self.validator.prepare_execution(node, mission.frame, kb)
                if not result.ok:
                    self.last_validation = result
                    await self._abort_locked(mission, "下发前航点复核失败")
                    return False

                resume = kb.partial_progress.get(node.item_id) if skill and node.item_id is not None else None
                offset = resume.completed_steps if resume is not None else 0
                # 降级插件已跳过断点前的航段，进度仍按原任务的累计步数统计。
                previous_commands = [
                    {"skill_name": "GOTO", "params": point.model_dump(exclude_none=True)}
                    for point in resume.completed_waypoints
                ] if resume is not None else []
                execution = _Execution(
                    node.node_id, node.drone_id, skill, steps, offset, previous_commands, offset + len(steps)
                )
                if not steps:
                    await self._complete_node(node)
                    if node.loop_target_node_id is not None:
                        return True
                    advanced_barrier = True
                    continue
                if skill is not None:
                    node.progress = offset / execution.total_steps
                self._set_status(node, "RUNNING")
                self._executions[node.drone_id] = execution
                execution.task = group.create_task(self._execute(execution, run_id))
            if not advanced_barrier:
                return False

    async def _execute(self, job: _Execution, run_id: str) -> None:
        adapter = self.drones[job.drone_id]
        for step in job.steps:
            async with self._lock:
                if self._executions.get(job.drone_id) is not job:
                    return
                assert self._graph is not None
                drone = (await self.world_store.snapshot()).drones[job.drone_id]
                if drone.status in UNAVAILABLE_DRONE_STATES:
                    await self._finish_execution(job)
                    await self._fail_node(self._graph.nodes[job.node_id], "无人机当前不可执行微步")
                    return
                self._cmd_seq += 1
                cmd_id = f"{run_id}_{self._cmd_seq:06d}"
                job.cmd_id = cmd_id
                job.progress = 0.0
                await self.world_store.set_command(job.drone_id, job.node_id, cmd_id)
                job.current_step = step
                job.command_started = perf_counter()
                self._record_command(job, "dispatch", "DISPATCHED", latency_ms=0.0)

            async def progress_cb(progress: float, command: str = cmd_id) -> None:
                await self._update_progress(job, command, progress)

            try:
                reply = await adapter.execute_skill(
                    cmd_id, step["skill_name"], deepcopy(step["params"]), progress_cb
                )
            except OSError as exc:
                logger.warning("指令执行异常 drone_id=%s cmd_id=%s skill_name=%s",
                               job.drone_id, cmd_id, step["skill_name"], exc_info=True)
                reply = {"status": "FAILED", "error": str(exc)}
            latency_ms = _elapsed_ms(job.command_started)

            async with self._lock:
                if not await self._is_current(job, cmd_id):
                    return
                assert self._graph is not None
                node = self._graph.nodes[job.node_id]
                status = reply.get("status", "FAILED" if reply.get("success") is False else "SUCCEEDED")
                phase = {"SUCCEEDED": "succeeded", "PREEMPTED": "preempted"}.get(status, "failed")
                self._record_command(job, phase, status, reply.get("error"), latency_ms=latency_ms)
                if status != "SUCCEEDED":
                    await self._finish_execution(job)
                    await self._fail_node(node, str(reply.get("error") or status), skill=step["skill_name"])
                    return

                job.completed_steps += 1
                job.completed_commands.append(step)
                node.progress = job.completed_steps / job.total_steps
                await self._save_progress(job, node)
                if job.completed_steps == job.total_steps:
                    # 原生动作没有降级技能来回写完成项，由调度器统一登记。
                    if job.skill is None and node.item_id is not None:
                        await self.world_store.apply_delta(KBDelta(mark_items_completed=[node.item_id]))
                    await self._finish_execution(job)
                    await self._complete_node(node)
                else:
                    await self.world_store.set_command(job.drone_id, job.node_id, None)
                    job.cmd_id = None
                    # 微步完成只更新进度。补丁提交时单独检查涉及的无人机是否推进了微步。
                    self._microstep_revision += 1
                    self._wake.set()

    def _record_command(
        self, job: _Execution, phase: str, status: str, error: str | None = None, *, latency_ms: float | None = None,
    ) -> None:
        if job.cmd_id is None or job.current_step is None:
            return
        assert self._graph is not None
        self.recorder.record_command({
            "drone_id": job.drone_id, "node_id": job.node_id, "item_id": self._graph.nodes[job.node_id].item_id,
            "cmd_id": job.cmd_id, "skill_name": job.current_step["skill_name"],
            "phase": phase, "params": job.current_step["params"], "status": status, "error": error,
            "latency_ms": _elapsed_ms(job.command_started) if latency_ms is None else latency_ms,
        })

    async def _cancel_command(self, job: _Execution) -> bool:
        assert job.cmd_id is not None
        started = perf_counter()
        confirmed = await self.drones[job.drone_id].cancel_skill(job.cmd_id, timeout_sec=self.cancel_timeout)
        self._record_command(job, "cancel", "CONFIRMED" if confirmed else "UNCONFIRMED",
                             None if confirmed else "未收到刹停确认", latency_ms=_elapsed_ms(started))
        return confirmed

    async def _is_current(self, job: _Execution, cmd_id: str) -> bool:
        active = await self.world_store.is_active_command(job.drone_id, cmd_id)
        return active and self._executions.get(job.drone_id) is job and job.cmd_id == cmd_id

    async def _update_progress(self, job: _Execution, cmd_id: str, progress: float) -> None:
        # 适配器可能在刹停期间转发遥测，回调不能等待持有中的调度锁。
        if not await self._is_current(job, cmd_id) or job.braking:
            return
        if not math.isfinite(progress):
            raise ValueError("执行进度必须为有限数")
        if job.skill is None:
            assert self._graph is not None
            job.progress = max(job.progress, min(1.0, progress))
            self._graph.nodes[job.node_id].progress = job.progress

    async def _save_progress(self, job: _Execution, node: PlanNode) -> None:
        if job.skill is not None:
            delta = job.skill.build_progress_delta(
                node.item_id, job.completed_steps, job.total_steps, deepcopy(job.completed_commands)
            )
            if delta is not None:
                await self.world_store.apply_delta(delta)
                if delta.upsert_targets or delta.confirm_target_ids:
                    self.recorder.observe_targets(await self.world_store.snapshot())

    async def _finish_execution(self, job: _Execution) -> None:
        await self.world_store.set_command(job.drone_id, None, None)
        del self._executions[job.drone_id]
        job.cmd_id = None

    def _set_status(self, node: PlanNode, status: NodeStatus) -> None:
        assert self._graph is not None
        node.status = status
        self._graph.version += 1

    def _set_graph(self, graph: PlanGraph) -> None:
        self._node_order = list(TopologicalSorter({
            node_id: node.depends_on for node_id, node in graph.nodes.items()
        }).static_order())
        self._graph = graph

    async def _complete_node(self, node: PlanNode) -> None:
        node.progress = 1.0
        self._set_status(node, "SUCCEEDED")
        await self.event_bus.publish(self._event(
            "NODE_SUCCEEDED", node.node_id, {"node_id": node.node_id, "drone_id": node.drone_id}
        ))
        if node.loop_target_node_id is not None and self.state not in TERMINAL_STATES:
            assert self._graph is not None
            path = loop_path(self._graph, node.loop_target_node_id, node)
            # 清掉整段回环的断点，下一轮的降级插件才能从首个微步开始。
            await self.world_store.apply_delta(KBDelta(
                reset_item_progress={entry.item_id for entry in path if entry.item_id is not None},
            ))
            for entry in path:
                entry.progress = 0.0
                self._set_status(entry, "PENDING")
        self._wake.set()

    async def _fail_node(self, node: PlanNode, reason: str, *, skill: str | None = None) -> None:
        assert self._graph is not None
        self._node_failures[node.node_id] = f"{node.drone_id} 的 {skill or node.skill_name} 失败：{reason}"
        logger.warning("节点失败 node_id=%s %s", node.node_id, self._node_failures[node.node_id])
        self._set_status(node, "FAILED")
        skipped = skip_dependents(self._graph, [node.node_id])
        await self.event_bus.publish(self._event(
            "NODE_FAILED", node.node_id,
            {"node_id": node.node_id, "drone_id": node.drone_id, "reason": reason, "skipped": skipped},
            severity="WARN", replan=True,
        ))
        self._wake.set()

    async def _consume_events(
        self,
        events: asyncio.Queue[SystemEvent],
        replans: asyncio.Queue[SystemEvent],
        mission: MissionIR,
    ) -> None:
        while True:
            event = await events.get()
            self._event_in_progress = True
            try:
                self.recorder.record_event(event)
                if event.event_type == "EMERGENCY_STOP":
                    mode: StopMode = "RTL" if event.payload.get("mode") == "RTL" else "HOVER"
                    reason = "平台服务关闭" if event.payload.get("requested_by") == "shutdown" else "操作员急停"
                    await self._abort(mission, reason, mode=mode)
                elif self.state not in TERMINAL_STATES:
                    if event.event_type == "NEW_TASK_ITEM":
                        async with self._lock:
                            if self.state not in TERMINAL_STATES and await self._accept_task_item(mission, event):
                                replans.put_nowait(event.model_copy(update={"trigger_replan": True}))
                    elif event.trigger_replan:
                        replans.put_nowait(event)
            finally:
                self._event_in_progress = False
                self._wake.set()

    async def _accept_task_item(self, mission: MissionIR, event: SystemEvent) -> bool:
        try:
            item = SpatialTaskItem.model_validate(event.payload.get("item", event.payload))
        except ValidationError as exc:
            result = ValidationResult()
            for issue in exc.errors(include_context=False, include_input=False):
                field = ".".join(str(part) for part in issue["loc"])
                result.add("INVALID_TASK_ITEM", field or "payload", issue["msg"])
        else:
            result = self.validator.validate_mission(
                mission.model_copy(update={"items": [item]}), await self.world_store.snapshot(), in_flight=True,
            )
        if not result.ok:
            self.last_validation = result
            await self._publish_patch_rejected(event, "新增任务项预检失败", result)
            return False

        for index, previous in enumerate(mission.items):
            if previous.item_id == item.item_id:
                if previous == item:
                    return True
                mission.items[index] = item
                break
        else:
            mission.items.append(item)
        await self._publish_task_areas(mission)
        # 正在求解的线程持有旧任务项快照，让基于该快照的补丁重新求解。
        if self._graph is not None:
            self._graph.version += 1
        return True

    async def _publish_task_areas(self, mission: MissionIR) -> None:
        areas = {
            item.item_id: [[point.x, point.y] for point in item.geometry]
            for item in mission.items if item.kind == "area"
        }
        await self.world_store.apply_delta(KBDelta(blackboard_patch={
            "task_area_polygons": areas, "task_area_revision": uuid4().hex,
            "map_obstacles": mission.custom_params.get("obstacles", []),
        }))

    async def _process_replans(
        self, replans: asyncio.Queue[SystemEvent], mission: MissionIR, planner: PlannerPlugin, config: BaseModel
    ) -> None:
        while True:
            event = await replans.get()
            if self.state in TERMINAL_STATES:
                return
            self._replan_in_progress = True
            self.state = "REPLANNING"
            try:
                await self._replan(mission, planner, config, event)
            finally:
                self._replan_in_progress = False
                if self.state == "REPLANNING":
                    self.state = "EXECUTING"
                self._wake.set()

    async def _replan(
        self, mission: MissionIR, planner: PlannerPlugin, config: BaseModel, event: SystemEvent
    ) -> None:
        for attempt in range(MAX_PATCH_RETRIES + 1):
            async with self._lock:
                if self.state in TERMINAL_STATES:
                    return
                graph = self.active_graph
                assert graph is not None
                version = graph.version
                kb = await self.world_store.snapshot()
                completed_steps = {drone_id: job.completed_steps for drone_id, job in self._executions.items()}
            started = perf_counter()
            solve_time: float | None = None
            patch = None
            recorded = False
            try:
                patch, solve_time, failure = await self._call_algorithm(
                    planner.replan, mission.model_copy(deep=True), kb, event.model_copy(deep=True), graph,
                    config.model_copy(deep=True), timeout_sec=self._replan_budget(),
                )
                async with self._lock:
                    if self.state in TERMINAL_STATES:
                        self.recorder.record_plan(
                            "replan", "FAILED", solve_time, version, event_id=event.event_id, patch=patch,
                            reason=self.failure_reason,
                        )
                        return
                    assert self._graph is not None
                    if failure is not None:
                        self.recorder.record_plan(
                            "replan", "FAILED", solve_time, version, event_id=event.event_id, reason=failure,
                        )
                        recorded = True
                        await self._reject_replan(mission, event, failure, "重规划失败")
                        return
                    if patch is None:
                        self.recorder.record_plan("replan", "NO_OP", solve_time, version, event_id=event.event_id)
                        return
                    # 保留执行图版本校验，同时保护补丁会用到的续飞断点。
                    if (
                        patch.base_version != version
                        or version != self._graph.version
                        or self._patch_progress_changed(patch, completed_steps)
                    ):
                        if attempt == MAX_PATCH_RETRIES:
                            reason = "重规划补丁连续过期，当前计划继续执行"
                            self.recorder.record_plan(
                                "replan", "REJECTED", solve_time, self._graph.version,
                                event_id=event.event_id, patch=patch, reason=reason,
                            )
                            logger.warning("重规划事件 %s：%s", event.event_id, reason)
                            await self._publish_patch_rejected(event, reason)
                            return
                        self.recorder.record_plan(
                            "replan", "STALE_RETRY", solve_time, self._graph.version,
                            event_id=event.event_id, patch=patch,
                        )
                        continue
                    validation, committed = await self._commit_patch(patch, mission)
                    if not validation.ok:
                        self.recorder.record_plan(
                            "replan", "REJECTED", solve_time, self._graph.version,
                            event_id=event.event_id, patch=patch, validation=validation,
                            reason="重规划补丁校验失败",
                        )
                        recorded = True
                        await self._reject_replan(mission, event, "重规划补丁校验失败", "重规划补丁校验失败", validation)
                    else:
                        self.recorder.record_plan(
                            "replan", "APPLIED" if committed else "FAILED", solve_time, self._graph.version,
                            event_id=event.event_id, patch=patch, reason=None if committed else self.failure_reason,
                        )
                    return
            except asyncio.CancelledError:
                if not recorded:
                    self.recorder.record_plan(
                        "replan", "FAILED", _elapsed_ms(started) if solve_time is None else solve_time, version,
                        event_id=event.event_id, patch=patch, reason=self.failure_reason or "调度中止",
                    )
                raise

    def _patch_progress_changed(self, patch: GraphPatch, previous_steps: dict[str, int]) -> bool:
        assert self._graph is not None
        edited_ids = set(patch.remove_node_ids) | patch.loop_target_updates.keys()
        edited_ids.update(node.node_id for node in patch.upsert_nodes)
        previous_nodes = [self._graph.nodes[key] for key in edited_ids if key in self._graph.nodes]
        touched_nodes = patch.upsert_nodes + previous_nodes
        touched_drones = set(patch.cancel_drone_ids) | {node.drone_id for node in touched_nodes}
        touched_items = {node.item_id for node in touched_nodes if node.item_id is not None}
        return any(
            previous_steps.get(drone_id) != job.completed_steps
            and (drone_id in touched_drones or self._graph.nodes[job.node_id].item_id in touched_items)
            for drone_id, job in self._executions.items()
        )

    async def _publish_patch_rejected(
        self, event: SystemEvent, reason: str, validation: ValidationResult | None = None,
    ) -> None:
        issues = [issue.model_dump() for issue in validation.issues] if validation is not None else []
        warning = self._event(
            "PATCH_REJECTED", "scheduler", {"event_id": event.event_id, "reason": reason, "issues": issues},
            severity="WARN",
        )
        await self.event_bus.publish(warning.model_copy(update={"dedup_key": event.event_id}))

    async def _reject_replan(
        self, mission: MissionIR, event: SystemEvent, reason: str, abort_reason: str,
        validation: ValidationResult | None = None,
    ) -> None:
        await self._publish_patch_rejected(event, reason, validation)
        if self.replan_failure_policy == "abort":
            await self._abort_locked(mission, abort_reason)

    async def _commit_patch(self, patch: GraphPatch, mission: MissionIR) -> tuple[ValidationResult, bool]:
        assert self._graph is not None
        cancelled = [job for job in self._executions.values() if job.drone_id in patch.cancel_drone_ids]
        affected = set(patch.remove_node_ids) | {node.node_id for node in patch.upsert_nodes}
        result = ValidationResult()
        self.last_validation = result
        if any(
            job.node_id in affected and job.drone_id not in patch.cancel_drone_ids
            for job in self._executions.values()
        ):
            result.add("RUNNING_NODE_EDIT", "patch", "修改运行中节点须先声明取消其无人机")
            return result, False
        try:
            candidate, skipped = patch_candidate(self._graph, patch, [job.node_id for job in cancelled])
        except ValueError as exc:
            result.add("INVALID_PATCH", "patch", str(exc))
            return result, False

        result = self.validator.validate_graph(
            candidate, mission.frame, await self.world_store.snapshot(), mission=mission,
        )
        self.last_validation = result
        self._check_assignments(candidate, mission, result)
        if not result.ok:
            return result, False

        for job in cancelled:
            job.braking = True
        # cancel_skill 的 True 表示飞机已刹停，确认后才移交指令和节点。
        confirmations = await asyncio.gather(*(
            self._cancel_command(job) for job in cancelled if job.cmd_id is not None
        ))
        if not all(confirmations):
            await self._abort_locked(mission, "重规划接管未收到全部刹停确认")
            return result, False
        for job in cancelled:
            old_node = self._graph.nodes[job.node_id]
            self._record_command(job, "preempted", "PREEMPTED")
            await self._save_progress(job, old_node)
            await self._finish_execution(job)
            if job.task is not None:
                job.task.cancel()

        self._set_graph(candidate)
        if skipped:
            logger.warning("补丁未接管被抢占节点的下游，已跳过 %s", skipped)
        self._wake.set()
        return result, True

    @staticmethod
    def _check_assignments(graph: PlanGraph, mission: MissionIR, result: ValidationResult) -> None:
        assigned = set(mission.assigned_drone_ids)
        for node in graph.nodes.values():
            if node.node_type == "SKILL" and node.status in ACTIVE_STATUSES and node.drone_id not in assigned:
                result.add("UNASSIGNED_DRONE", node.node_id, "节点无人机不属于当前任务")

    async def _check_heartbeats(self) -> None:
        async with self._lock:
            for event in await self.world_store.check_heartbeats():
                await self.event_bus.publish(event)
                job = self._executions.get(event.source)
                if job is not None:
                    assert self._graph is not None
                    node = self._graph.nodes[job.node_id]
                    self._record_command(job, "failed", "FAILED", "遥测心跳超时")
                    await self._save_progress(job, node)
                    await self._finish_execution(job)
                    if job.task is not None:
                        job.task.cancel()
                    await self._fail_node(node, "遥测心跳超时")
        self._wake.set()

    async def _tick(self, mission: MissionIR) -> None:
        while True:
            await self.clock.sleep(self.tick_interval)
            await self._check_heartbeats()
            self._record_fleet(mission, await self.world_store.snapshot())
            for monitor, config in self.monitors:
                delta, events = await monitor.on_world_tick(await self.world_store.snapshot(), config)
                await self._apply_monitor_output(delta, events)

    def _record_fleet(self, mission: MissionIR, world: WorldKB) -> None:
        self.recorder.record_trajectories(world.model_copy(update={
            "drones": {key: world.drones[key] for key in dict.fromkeys(mission.assigned_drone_ids) if key in world.drones},
        }))

    async def _apply_monitor_output(self, delta: KBDelta | None, events: list[SystemEvent]) -> None:
        if delta is not None:
            await self.world_store.apply_delta(delta)
            if (delta.upsert_targets or delta.confirm_target_ids) and self.recorder.directory is not None:
                self.recorder.observe_targets(await self.world_store.snapshot())
        for event in events:
            await self.event_bus.publish(event)
        if delta is not None:
            self._wake.set()

    async def _abort(self, mission: MissionIR, reason: str, *, mode: StopMode = "HOVER") -> None:
        async with self._lock:
            if self.state not in TERMINAL_STATES:
                await self._abort_locked(mission, reason, mode=mode)

    async def _abort_locked(self, mission: MissionIR, reason: str, *, mode: StopMode = "HOVER") -> None:
        self.state = "ABORTED"
        self.failure_reason = reason
        logger.warning("任务 %s 已中止，原因 %s", mission.mission_id, reason)
        kb = await self.world_store.snapshot()
        jobs = self._executions.copy()
        for job in jobs.values():
            assert self._graph is not None
            node = self._graph.nodes[job.node_id]
            await self._save_progress(job, node)
            self._set_status(node, "PREEMPTED")
            skip_dependents(self._graph, [node.node_id])
            if job.task is not None:
                job.task.cancel()
        airborne = [
            self.drones[drone_id]
            for drone_id in dict.fromkeys(mission.assigned_drone_ids)
            if drone_id in self.drones and (drone := kb.drones.get(drone_id)) is not None
            and drone.status not in UNAVAILABLE_DRONE_STATES
            and (drone.pose.z > 0 or drone.status in {"EXECUTING", "HOVERING", "RTL"} or drone.active_cmd_id is not None)
        ]
        try:
            await asyncio.gather(*(self._stop_on_abort(adapter, mode, jobs.get(adapter.drone_id)) for adapter in airborne))
        finally:
            for job in jobs.values():
                await self._finish_execution(job)
            self._stopping.set()
            self._wake.set()

    async def _stop_on_abort(self, adapter: DronePlugin, mode: StopMode, job: _Execution | None) -> None:
        started = perf_counter()
        if job is not None:
            self._record_command(job, "cancel", f"EMERGENCY_{mode}_REQUESTED", latency_ms=0.0)
        try:
            await adapter.emergency_stop(mode)
        except OSError as exc:
            logger.warning("急停未确认 drone_id=%s mode=%s error=%s", adapter.drone_id, mode, exc)
            if job is not None:
                self._record_command(job, "cancel", f"EMERGENCY_{mode}_UNCONFIRMED", str(exc),
                                     latency_ms=_elapsed_ms(started))
        else:
            if job is not None:
                self._record_command(job, "preempted", "PREEMPTED", latency_ms=_elapsed_ms(started))

    def _event(
        self, event_type: EventType, source: str, payload: dict[str, Any], *,
        severity: Literal["INFO", "WARN", "CRITICAL"] = "INFO", replan: bool = False,
    ) -> SystemEvent:
        return SystemEvent(
            event_id=uuid4().hex, event_type=event_type, source=source, timestamp=self.clock.now(),
            severity=severity, trigger_replan=replan, payload=payload,
        )
