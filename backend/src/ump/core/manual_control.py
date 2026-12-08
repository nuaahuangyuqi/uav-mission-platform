import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field
from math import cos, sin
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ump.core.models import DroneState, PlanNode, PointENU
from ump.interfaces import DronePlugin

if TYPE_CHECKING:
    from ump.main import Platform

logger = logging.getLogger(__name__)
DEADMAN_SEC = 0.6
WS_RELEASE_SEC = 3.0
StopMode = Literal["HOVER", "RTL"]


class ControlError(RuntimeError):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status


class ControlFrame(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")

    forward_mps: float = Field(0.0, ge=-3.5, le=3.5)
    right_mps: float = Field(0.0, ge=-3.5, le=3.5)
    up_mps: float = Field(0.0, ge=-1.6, le=2.2)
    yaw_rate_rps: float = Field(0.0, ge=-2.0, le=2.0)

    @property
    def moving(self) -> bool:
        return any(self.model_dump().values())


class SingleCommandRecord(BaseModel):
    cmd_id: str
    skill_name: str
    params: dict[str, Any]
    status: Literal["RUNNING", "SUCCEEDED", "FAILED", "PREEMPTED"] = "RUNNING"
    progress: float = 0.0
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    started_at: float
    finished_at: float | None = None


class SingleCommandHistory(BaseModel):
    active: SingleCommandRecord | None
    commands: list[SingleCommandRecord]


@dataclass
class ControlSession:
    owner: str
    updated_at: float
    last_frame_at: float
    watchdog: asyncio.Task[None]
    moving: bool = False
    wake_watchdog: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def release_after(self) -> float:
        return DEADMAN_SEC if self.owner == "rest" else WS_RELEASE_SEC


class ManualControl:
    def __init__(self, platform: "Platform") -> None:
        self.platform = platform
        self.commands: dict[str, deque[SingleCommandRecord]] = {}
        self.active: dict[str, SingleCommandRecord] = {}
        self.tasks: dict[str, asyncio.Task[None]] = {}
        self.sessions: dict[str, ControlSession] = {}

    @property
    def busy(self) -> bool:
        return bool(self.active or self.sessions)

    def is_busy(self, drone_id: str) -> bool:
        return drone_id in self.active or drone_id in self.sessions

    def adapter(
        self, key: str, *, stop: bool = False, inspect: bool = False, velocity: bool = False, land: bool = False,
    ) -> DronePlugin:
        platform = self.platform
        if platform.running and not (stop or inspect or land):
            raise ControlError(409, "全局任务运行中，单机控制已锁定")
        entry = platform.connections.get(key)
        if entry is None:
            raise ControlError(404, "无人机未接入")
        if not entry.activated or entry.auth_status != "AUTHENTICATED":
            raise ControlError(403, "无人机须先认证并激活")
        adapter = platform.drones.get(key)
        if adapter is None:
            raise ControlError(409, "无人机遥测不可用")
        if not inspect and not (land and adapter.supports_priority_land):
            status = platform.fleet.status(adapter).status
            if status == "OFFLINE" or (status == "FAULT" and not stop):
                raise ControlError(409, "无人机遥测不可用")
        if velocity and not adapter.supports_manual_control:
            raise ControlError(409, "当前适配器未开放虚拟遥控")
        if not (stop or inspect or velocity or adapter.supports_single_commands or adapter.supports_manual_control):
            raise ControlError(409, "当前适配器未开放单机控制")
        return adapter

    async def start(self, key: str, skill: str, params: dict[str, Any]) -> SingleCommandRecord:
        platform = self.platform
        adapter = self.adapter(key)
        if adapter.supports_priority_land and (existing := self.active.get(key)) is not None and existing.skill_name == "LAND":
            raise ControlError(409, "立即降落正在执行")
        history = self.commands.get(key)
        newest = history[0] if history else None
        if skill not in adapter.get_capabilities()[0]:
            raise ControlError(422, f"无人机不支持原生指令 {skill}")
        kb = await platform.world.snapshot()
        node = PlanNode(node_id="manual", drone_id=key, skill_name=skill, skill_params=params)
        validation = platform.validator.validate_manual_command(node, platform.frame, kb)
        if not validation.ok:
            raise ControlError(422, "; ".join(issue.message for issue in validation.issues))
        if (session := self.sessions.get(key)) is not None and session.moving:
            await self._send(adapter, ControlFrame())
            session.moving = False
        await self.cancel(key)
        if (history := self.commands.get(key)) and history[0] is not newest:
            raise ControlError(409, "立即降落已接管")
        record = self._record(key, skill, params)
        await platform.world.set_command(key, None, record.cmd_id)
        if self.active.get(key) is not record:
            record.status, record.finished_at = "PREEMPTED", platform.clock.now()
            return record.model_copy(deep=True)
        self.tasks[key] = asyncio.create_task(self._execute(key, adapter, record), name=record.cmd_id)
        await asyncio.sleep(0)
        return record.model_copy(deep=True)

    def supports_priority_land(self, key: str) -> bool:
        adapter = self.platform.drones.get(key)
        return adapter is not None and adapter.supports_priority_land

    async def land_now(self, key: str) -> SingleCommandRecord:
        adapter = self.adapter(key, land=True)
        if not adapter.supports_priority_land:
            raise ControlError(422, "当前适配器不支持立即降落")
        if (existing := self.active.get(key)) is not None and existing.skill_name == "LAND":
            return existing.model_copy(deep=True)
        # 降落绕过普通指令锁和刹停等待，旧的摇杆会话立即失效。
        self._end_session(key)
        record = self._record(key, "LAND", {})
        self.tasks[key] = asyncio.create_task(self._execute(key, adapter, record), name=record.cmd_id)
        await asyncio.sleep(0)
        platform = self.platform
        if platform.running and key in platform.runs[platform.active_run_id].mission.assigned_drone_ids:
            await platform.runs[platform.active_run_id].scheduler.stop("HOVER")
        return record.model_copy(deep=True)

    def _record(self, key: str, skill: str, params: dict[str, Any]) -> SingleCommandRecord:
        record = SingleCommandRecord(
            cmd_id=f"manual_{uuid4().hex}", skill_name=skill, params=params, started_at=self.platform.clock.now(),
        )
        self.commands.setdefault(key, deque(maxlen=50)).appendleft(record)
        self.active[key] = record
        return record

    async def _execute(self, key: str, adapter: DronePlugin, record: SingleCommandRecord) -> None:
        async def progress(value: float) -> None:
            record.progress = max(record.progress, value)

        try:
            result = await adapter.execute_skill(record.cmd_id, record.skill_name, record.params, progress)
            status = result.get("status")
            if status not in {"SUCCEEDED", "FAILED", "PREEMPTED"}:
                raise ValueError(f"适配器没有返回有效指令终态：{status}")
            record.status = status
            record.progress = result.get("progress", record.progress)
            record.result = result.get("result", {})
            record.error = result.get("error")
        except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
            record.status, record.error = "FAILED", str(exc)
        finally:
            record.finished_at = self.platform.clock.now()
            if self.active.get(key) is record:
                await self.platform.world.set_command(key, None, None)
                self.active.pop(key, None)
                self.tasks.pop(key, None)

    async def _finish_preemption(self, key: str) -> None:
        record = self.active.get(key)
        task = self.tasks.get(key)
        if record is None or task is None:
            return
        if record.skill_name == "LAND" and self.supports_priority_land(key):
            return
        if record.status == "RUNNING":
            self.active.pop(key)
            self.tasks.pop(key)
            record.status = "PREEMPTED"
            record.finished_at = self.platform.clock.now()
            task.cancel()
            await self.platform.world.set_command(key, None, None)
        await asyncio.gather(task, return_exceptions=True)

    async def cancel(self, key: str) -> bool:
        adapter = self.adapter(key)
        record = self.active.get(key)
        if record is None:
            return False
        if record.skill_name == "LAND" and adapter.supports_priority_land:
            raise ControlError(409, "立即降落正在执行")
        if not await adapter.cancel_skill(record.cmd_id, self.platform.config.scheduler.cancel_timeout_sec):
            if key not in self.active:
                return False
            raise ControlError(409, "执行端尚未确认刹停")
        await self._finish_preemption(key)
        return True

    def claim(self, key: str, owner: str) -> None:
        self.adapter(key, velocity=True)
        session = self.sessions.get(key)
        if session is not None and session.owner != owner:
            raise ControlError(409, "该无人机已有遥控会话")
        if session is None:
            now = self.platform.clock.now()
            task = asyncio.create_task(self._watchdog(key, owner), name=f"rc-watchdog-{key}")
            self.sessions[key] = ControlSession(owner, now, now, task)

    async def _send(self, adapter: DronePlugin, frame: ControlFrame) -> None:
        if not await adapter.set_manual_control(**frame.model_dump()):
            raise ControlError(409, adapter.manual_control_block_reason() or "执行端拒绝虚拟遥控指令")

    async def apply_frame(self, key: str, frame: ControlFrame, *, owner: str = "rest") -> None:
        if owner == "rest":
            self.claim(key, owner)
        session = self.sessions.get(key)
        if session is None or session.owner != owner:
            raise ControlError(409, "遥控会话已释放，请重新连接")
        now = self.platform.clock.now()
        if now - session.updated_at >= session.release_after:
            await self.release(key, owner=owner)
            raise ControlError(409, "遥控会话已超时，请重新连接")
        # 即使起降状态暂时拦截杆量，持续到达的遥控帧仍可为当前会话续租。
        session.updated_at = now
        adapter = self.adapter(key, velocity=True)
        if frame.moving:
            if reason := adapter.manual_control_block_reason():
                raise ControlError(409, reason)
            state = self.platform.fleet.status(adapter)
            pose = state.pose
            yaw = pose.yaw or 0.0
            forward = frame.forward_mps if pose.z > 0.05 else 0.0
            right = frame.right_mps if pose.z > 0.05 else 0.0
            dx = (forward * cos(yaw) + right * sin(yaw)) * DEADMAN_SEC
            dy = (forward * sin(yaw) - right * cos(yaw)) * DEADMAN_SEC
            end = PointENU(x=pose.x + dx, y=pose.y + dy, z=max(0.0, pose.z + frame.up_mps * DEADMAN_SEC))
            result = self.platform.validator.validate_manual_velocity(pose, end, self.platform.frame)
            if not result.ok:
                await self._send(adapter, ControlFrame())
                session.moving = False
                raise ControlError(422, result.issues[0].message)
            await self.cancel(key)
            if self.sessions.get(key) is not session:
                raise ControlError(409, "遥控会话已释放，请重新连接")
            # 刹停确认期间由当前请求持锁。确认后重新计时，再把非零帧交给飞控。
            session.updated_at = self.platform.clock.now()
        if self.platform.clock.now() - session.updated_at >= session.release_after:
            await self.release(key, owner=owner)
            raise ControlError(409, "遥控会话已超时，请重新连接")
        # 中立帧续租，只有从手控速度回中时才把零帧送到执行端。
        # 单步启动保留遥控连接，因此后续非零帧可随时请求抢占。
        if frame.moving or session.moving:
            await self._send(adapter, frame)
            session.last_frame_at = self.platform.clock.now()
            if frame.moving and not session.moving:
                session.wake_watchdog.set()
            session.moving = frame.moving

    async def _watchdog(self, key: str, owner: str) -> None:
        try:
            while True:
                session = self.sessions.get(key)
                if session is None or session.owner != owner:
                    return
                deadline = session.updated_at + session.release_after
                if owner != "rest" and session.moving:
                    deadline = min(deadline, session.last_frame_at + DEADMAN_SEC)
                remaining = deadline - self.platform.clock.now()
                if remaining > 0:
                    try:
                        async with asyncio.timeout(remaining / self.platform.clock.time_scale()):
                            await session.wake_watchdog.wait()
                    except TimeoutError:
                        continue
                    session.wake_watchdog.clear()
                    continue
                async with self.platform.lock:
                    if self.sessions.get(key) is not session:
                        return
                    now = self.platform.clock.now()
                    if now >= session.updated_at + session.release_after:
                        await self.release(key, owner=owner)
                        return
                    if owner != "rest" and session.moving and now >= session.last_frame_at + DEADMAN_SEC:
                        # 心跳只续租，不能延长最后一次非零杆量的有效期。
                        session.moving = False
                        if (adapter := self.platform.drones.get(key)) is not None:
                            try:
                                await self._send(adapter, ControlFrame())
                            except (ControlError, OSError) as exc:
                                logger.warning("遥控看门狗归零失败 drone_id=%s error=%s", key, exc)
        except (ControlError, OSError) as exc:
            logger.warning("遥控看门狗归零失败 drone_id=%s error=%s", key, exc)

    def _end_session(self, key: str) -> None:
        session = self.sessions.pop(key, None)
        if session is not None and session.watchdog is not asyncio.current_task():
            session.watchdog.cancel()

    async def release(self, key: str, *, owner: str | None = None) -> None:
        session = self.sessions.get(key)
        if session is None or (owner is not None and session.owner != owner):
            return
        try:
            if (adapter := self.platform.drones.get(key)) is not None:
                await self._send(adapter, ControlFrame())
        finally:
            if self.sessions.get(key) is session:
                self._end_session(key)

    async def emergency_stop(self, key: str, mode: StopMode) -> None:
        platform = self.platform
        adapter = self.adapter(key, stop=True)
        if platform.running and key in platform.runs[platform.active_run_id].mission.assigned_drone_ids:
            # 经过调度器终止任务，避免急停后调度器继续为该机下发动作。
            await platform.runs[platform.active_run_id].scheduler.stop(mode)
        else:
            if mode == "RTL" and not adapter.supports_manual_control:
                raise ControlError(409, "请通过现有返航入口操作")
            await adapter.emergency_stop(mode)
        self._end_session(key)
        await self._finish_preemption(key)

    async def close(self) -> None:
        for key in list(self.sessions):
            try:
                await self.release(key)
            except (ControlError, OSError) as exc:
                logger.warning("关停时遥控归零失败 drone_id=%s error=%s", key, exc)
        for key in list(self.active):
            try:
                await self.emergency_stop(key, "HOVER")
            except (ControlError, OSError) as exc:
                logger.warning("关停时单机指令刹停失败 drone_id=%s error=%s", key, exc)
                await self._finish_preemption(key)

    def history(self, key: str) -> SingleCommandHistory:
        self.adapter(key, inspect=True)
        return SingleCommandHistory(active=self.active.get(key), commands=list(self.commands.get(key, ())))
