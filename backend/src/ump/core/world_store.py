import asyncio
import math
from collections.abc import Iterable
from uuid import uuid4

from .clock import ClockProvider
from .models import DroneState, KBDelta, SystemEvent, WorldKB

HEARTBEAT_TIMEOUT = 3.0


class WorldStore:
    def __init__(
        self, clock: ClockProvider, initial: WorldKB | None = None, *, heartbeat_timeout: float = HEARTBEAT_TIMEOUT,
    ) -> None:
        if not math.isfinite(heartbeat_timeout) or heartbeat_timeout <= 0:
            raise ValueError("heartbeat_timeout 须为正有限数")
        self._clock = clock
        self._heartbeat_timeout = heartbeat_timeout
        self._lock = asyncio.Lock()
        self._excluded_drones: set[str] = set()
        self._started_at = clock.now()
        self._kb = initial.model_copy(deep=True) if initial is not None else WorldKB(
            timestamp=self._started_at, elapsed_sec=0.0
        )

    async def begin_run(self) -> None:
        async with self._lock:
            self._started_at = self._clock.now()

    async def snapshot(self) -> WorldKB:
        async with self._lock:
            return self._kb.model_copy(deep=True, update=self._timestamps())

    def _timestamps(self) -> dict[str, float]:
        now = self._clock.now()
        return {"timestamp": now, "elapsed_sec": now - self._started_at}

    async def apply_delta(self, delta: KBDelta) -> None:
        if not isinstance(delta, KBDelta):
            raise TypeError("WorldStore.apply_delta 要求 KBDelta")
        delta = delta.model_copy(deep=True)
        async with self._lock:
            kb = self._kb
            targets = kb.targets | {target.target_id: target for target in delta.upsert_targets}
            for target_id in delta.confirm_target_ids:
                if target_id not in targets:
                    raise ValueError(f"待确认目标不存在：{target_id}")
                targets[target_id] = targets[target_id].model_copy(update={"confirmed": True})
            self._kb = kb.model_copy(update={
                "targets": targets,
                "completed_items": (kb.completed_items - delta.reset_item_progress).union(delta.mark_items_completed),
                "area_coverage_ratio": kb.area_coverage_ratio | delta.update_coverage,
                "area_last_visited_ts": kb.area_last_visited_ts | delta.update_last_visited,
                "partial_progress": {
                    key: value for key, value in kb.partial_progress.items() if key not in delta.reset_item_progress
                } | delta.upsert_partial_progress,
                "dynamic_nfz": kb.dynamic_nfz + delta.add_dynamic_nfz,
                "blackboard": kb.blackboard | delta.blackboard_patch,
            })

    async def update_telemetry(self, state: DroneState, *, received_at: float | None = None) -> None:
        heartbeat = self._clock.now() if received_at is None else received_at
        if not math.isfinite(heartbeat):
            raise ValueError("遥测心跳须为有限逻辑时间")
        async with self._lock:
            if state.drone_id in self._excluded_drones:
                return
            previous = self._kb.drones.get(state.drone_id)
            if previous is not None and (
                heartbeat < previous.last_heartbeat_ts
                or heartbeat == previous.last_heartbeat_ts and previous.status == "OFFLINE"
            ):
                return
            # 遥测可以更新姿态和状态，指令归属由调度器独立维护。
            self._kb.drones[state.drone_id] = state.model_copy(deep=True, update={
                "last_heartbeat_ts": heartbeat,
                "active_node_id": previous.active_node_id if previous is not None else None,
                "active_cmd_id": previous.active_cmd_id if previous is not None else None,
                "manual_standby": (
                    previous is not None and previous.manual_standby
                    and state.status == "HOVERING" and state.active_cmd_id is None
                ),
            })

    async def remove_drones(self, drone_ids: Iterable[str]) -> None:
        async with self._lock:
            for drone_id in drone_ids:
                # 解绑前已经排队的旧遥测也不能把已移除的无人机写回。
                self._excluded_drones.add(drone_id)
                self._kb.drones.pop(drone_id, None)

    async def admit_drone(self, state: DroneState) -> None:
        async with self._lock:
            self._excluded_drones.discard(state.drone_id)
            self._kb.drones[state.drone_id] = state.model_copy(
                deep=True, update={"active_node_id": None, "active_cmd_id": None, "manual_standby": False},
            )

    async def set_command(self, drone_id: str, node_id: str | None, cmd_id: str | None) -> None:
        async with self._lock:
            state = self._kb.drones[drone_id]
            self._kb.drones[drone_id] = state.model_copy(
                update={"active_node_id": node_id, "active_cmd_id": cmd_id,
                        "manual_standby": state.manual_standby and cmd_id is None}
            )

    async def set_manual_standby(self, drone_id: str, enabled: bool) -> None:
        async with self._lock:
            drone = self._kb.drones[drone_id]
            if enabled and (drone.status not in {"IDLE", "HOVERING"} or drone.active_cmd_id is not None):
                raise ValueError("无人机须在线、已停稳且无活动指令")
            # 平台接管许可独立于飞行状态，遥测仍显示真实的悬停和高度。
            self._kb.drones[drone_id] = drone.model_copy(update={
                "manual_standby": enabled and drone.status == "HOVERING",
            })

    async def is_active_command(self, drone_id: str, cmd_id: str) -> bool:
        async with self._lock:
            return self._kb.drones[drone_id].active_cmd_id == cmd_id

    async def check_heartbeats(self) -> list[SystemEvent]:
        events = []
        async with self._lock:
            now = self._clock.now()
            for drone_id, drone in self._kb.drones.items():
                if drone.status != "OFFLINE" and now - drone.last_heartbeat_ts > self._heartbeat_timeout:
                    self._kb.drones[drone_id] = drone.model_copy(update={"status": "OFFLINE", "manual_standby": False})
                    events.append(SystemEvent(
                        event_id=uuid4().hex, event_type="DRONE_OFFLINE", source=drone_id,
                        timestamp=now, severity="CRITICAL", trigger_replan=True,
                        payload={"drone_id": drone_id},
                    ))
        return events
