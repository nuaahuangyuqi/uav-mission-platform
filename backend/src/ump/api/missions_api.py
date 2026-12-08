import asyncio
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from ump.core.models import FrameConfig, GeoTransformer, MissionIR, PlanGraph, PointENU, SpatialTaskItem
from ump.core.scheduler import PlanScheduler, SchedulerState
from ump.core.validator import UNAVAILABLE_DRONE_STATES, ValidationResult
from ump.interfaces import MonitorPlugin, PlannerPlugin, TaskPlugin

router = APIRouter(prefix="/api/missions")


class MonitorSelection(BaseModel):
    plugin_id: str
    config: dict[str, Any] = Field(default_factory=dict)


class MissionRequest(BaseModel):
    frame: FrameConfig | None = None
    items: list[SpatialTaskItem] = Field(default_factory=list)
    drone_ids: list[str] = Field(min_length=1)
    task_plugin_id: str
    task_config: dict[str, Any] = Field(default_factory=dict)
    planner_plugin_id: str
    planner_config: dict[str, Any] = Field(default_factory=dict)
    monitors: list[MonitorSelection] = Field(default_factory=list)


class Precheck(ValidationResult):
    mission: MissionIR | None = None


class StopRequest(BaseModel):
    mode: Literal["HOVER", "RTL"]


class RunStatus(BaseModel):
    run_id: str
    state: SchedulerState
    active_graph: PlanGraph | None
    failure_reason: str | None
    validation: ValidationResult | None


@dataclass
class MissionRun:
    scheduler: PlanScheduler
    mission: MissionIR
    task: asyncio.Task[SchedulerState]
    started_at: float

    def status(self, run_id: str) -> RunStatus:
        return RunStatus(
            run_id=run_id, state=self.scheduler.state, active_graph=self.scheduler.active_graph,
            failure_reason=self.scheduler.failure_reason,
            validation=self.scheduler.last_validation,
        )


@dataclass
class CompiledMission:
    mission: MissionIR
    planner: PlannerPlugin
    config: BaseModel
    monitors: tuple[tuple[MonitorPlugin, BaseModel], ...]
    task_plugin: TaskPlugin
    monitor_plugin_ids: tuple[str, ...]


def _compile(request: Request, body: MissionRequest) -> tuple[Precheck, CompiledMission | None]:
    platform = request.app.state.platform
    registry = platform.registry
    frame = body.frame or platform.frame
    result = Precheck()

    selections = [
        ("task", body.task_plugin_id, body.task_config, TaskPlugin),
        ("planner", body.planner_plugin_id, body.planner_config, PlannerPlugin),
        *((f"monitors[{index}]", entry.plugin_id, entry.config, MonitorPlugin)
          for index, entry in enumerate(body.monitors)),
    ]
    plugins = []
    for location, plugin_id, config, interface in selections:
        try:
            entry = registry.get(plugin_id)
        except KeyError:
            result.add("UNKNOWN_PLUGIN", location, f"插件不存在：{plugin_id}")
            continue
        if not isinstance(entry.plugin, interface) or (
            entry.manifest.supported_modes and frame.mode not in entry.manifest.supported_modes
        ):
            result.add("INCOMPATIBLE_PLUGIN", location, f"插件类别或场地模式不匹配：{plugin_id}")
            continue
        if location == "planner" and entry not in registry.planners_for_task(body.task_plugin_id, mode=frame.mode):
            result.add("INCOMPATIBLE_PLANNER_TASK", location, f"{plugin_id} 不支持任务类型 {body.task_plugin_id}")
            continue
        try:
            options = entry.plugin.get_config_model().model_validate(config)
        except ValidationError as exc:
            for issue in exc.errors():
                field = ".".join(str(part) for part in issue["loc"])
                result.add("INVALID_CONFIG", f"{location}.{field}", issue["msg"])
            continue
        plugins.append((entry.plugin, options))
    if not result.ok:
        return result, None
    (task, task_config), (planner, planner_config), *monitors = plugins
    try:
        mission = task.compile_task(task_config, frame, list(dict.fromkeys(body.drone_ids)), body.items)
        active = platform.maps.get(platform.active_map_id)
        if active is not None and active.obstacles:
            obstacles = [obstacle.model_dump(mode="json") for obstacle in active.obstacles]
            if active.frame.geo_origin and frame.geo_origin and active.frame.geo_origin != frame.geo_origin:
                source, target = GeoTransformer(active.frame), GeoTransformer(frame)
                for obstacle in obstacles:
                    points = [
                        source.project_enu(PointENU(x=x, y=y, z=0), target)
                        for x, y in obstacle["polygon"]
                    ]
                    obstacle["polygon"] = [[point.x, point.y] for point in points]
                    if obstacle["height"] is not None:
                        obstacle["height"] += max(point.z for point in points)
            mission.custom_params["obstacles"] = obstacles
    except ValueError as exc:
        result.add("INVALID_MISSION", "task", str(exc))
        return result, None
    result.mission = mission
    return result, CompiledMission(
        mission, planner, planner_config, tuple(monitors), task, tuple(entry.plugin_id for entry in body.monitors),
    )


async def _precheck(request: Request, body: MissionRequest) -> tuple[Precheck, CompiledMission | None]:
    result, compiled = _compile(request, body)
    if compiled is None:
        return result, None
    platform = request.app.state.platform
    await platform.check_heartbeats()
    world = await platform.world_in_frame(compiled.mission.frame)
    assessed = platform.validator.validate_mission(compiled.mission, world)
    result.issues.extend(assessed.issues)
    result.skill_mapping = assessed.skill_mapping
    for drone_id in compiled.mission.assigned_drone_ids:
        adapter = platform.drones.get(drone_id)
        if adapter is None:
            result.add("MISSING_ADAPTER", drone_id, "未接入无人机适配器")
            continue
        drone = world.drones.get(drone_id)
        if drone is None or drone.status in UNAVAILABLE_DRONE_STATES:
            continue
        try:
            limits = await adapter.operating_limits(compiled.mission.frame)
        except OSError as exc:
            result.add("OPERATING_LIMITS_UNAVAILABLE", drone_id, str(exc))
            continue
        if limits is not None:
            result.issues.extend(platform.validator.validate_operating_limits(compiled.mission, drone, limits))
    if result.ok:
        selected = {selection.plugin_id for selection in body.monitors}
        payloads = frozenset(
            payload for drone_id in compiled.mission.assigned_drone_ids for payload in world.drones[drone_id].payloads
        )
        for entry in platform.registry.by_category("monitor"):
            manifest, plugin = entry.manifest, entry.plugin
            if (manifest.id in selected or not isinstance(plugin, MonitorPlugin)
                    or manifest.supported_modes and compiled.mission.frame.mode not in manifest.supported_modes):
                continue
            options = plugin.default_payload_config(payloads)
            if options is not None:
                compiled.monitors += ((plugin, options),)
                compiled.monitor_plugin_ids += (manifest.id,)
    return result, compiled


def find_run(request: Request, run_id: str) -> MissionRun:
    run = request.app.state.platform.runs.get(run_id)
    if run is None:
        raise HTTPException(404, "任务运行不存在")
    return run


@router.post("/validate")
async def validate_mission(request: Request, body: MissionRequest) -> Precheck:
    async with request.app.state.platform.lock:
        result, _ = await _precheck(request, body)
        return result


@router.post("/start", status_code=202)
async def start_mission(request: Request, body: MissionRequest) -> dict[str, str]:
    platform = request.app.state.platform
    async with platform.lock:
        if platform.running:
            raise HTTPException(409, "已有任务运行中")
        if platform.manual.busy:
            raise HTTPException(409, "单机指令或遥控会话尚未释放")
        result, compiled = await _precheck(request, body)
        if not result.ok or compiled is None:
            raise HTTPException(422, result.model_dump(mode="json"))
        try:
            await platform.prepare_run(compiled.mission.frame)
        except OSError as exc:
            raise HTTPException(503, str(exc)) from exc
        run_id = uuid4().hex
        options = platform.config.scheduler
        plan_timeout, replan_timeout = platform.config.resolve_planner_timeouts(body.planner_plugin_id)
        scheduler = PlanScheduler(
            platform.clock, platform.world, platform.bus, platform.validator, platform.drones,
            recorder=platform.recorder if not platform.runs else platform.new_recorder(),
            monitors=compiled.monitors, task_plugin=compiled.task_plugin,
            plan_timeout=plan_timeout, replan_timeout=replan_timeout, cancel_timeout=options.cancel_timeout_sec,
            replan_failure_policy=options.replan_failure_policy, tick_interval=options.tick_interval_sec,
        )
        started_at = platform.clock.now()
        task = asyncio.create_task(
            scheduler.run(
                compiled.mission, compiled.planner, compiled.config, run_id=run_id,
                planner_plugin_id=body.planner_plugin_id, monitor_plugin_ids=compiled.monitor_plugin_ids,
            ),
            name=f"mission-{run_id}",
        )
        platform.runs[run_id] = MissionRun(scheduler, compiled.mission, task, started_at)
        platform.active_run_id = run_id
        task.add_done_callback(lambda finished: platform.report_completion(run_id, finished))
        return {"run_id": run_id}


@router.get("/{run_id}")
async def get_status(request: Request, run_id: str) -> RunStatus:
    platform = request.app.state.platform
    if (run := platform.runs.get(run_id)) is not None:
        return run.status(run_id)
    if (summary := platform.storage.get_run(run_id)) is not None:
        return RunStatus(
            run_id=run_id, state=summary.state, failure_reason=summary.failure_reason,
            active_graph=None, validation=None,
        )
    raise HTTPException(404, "任务运行不存在")


@router.post("/{run_id}/stop", status_code=202)
async def stop_mission(request: Request, run_id: str, body: StopRequest) -> dict[str, str]:
    run = find_run(request, run_id)
    if not run.task.done():
        # start 返回后，确保调度任务已完成订阅再发急停。
        if run.scheduler.state == "IDLE":
            await asyncio.sleep(0)
        await run.scheduler.stop(body.mode)
    return {"run_id": run_id}
