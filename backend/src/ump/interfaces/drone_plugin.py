from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from ump.core.models import DroneState, FrameConfig

ProgressCallback = Callable[[float], Awaitable[None]]
PayloadCallback = Callable[[str, dict[str, Any]], Awaitable[None]]
L0_REQUIRED_SKILLS = ("TAKEOFF", "GOTO", "HOVER", "RTL", "LAND")


class DiscoveredDrone(BaseModel):
    plugin_id: str
    plugin_name: str = ""
    suggested_drone_id: str
    endpoint: str
    config: dict[str, Any]
    summary: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class DronePlugin(ABC):
    drone_id: str
    supports_single_commands = False
    supports_manual_control = False
    supports_priority_land = False
    default_manual_takeoff_altitude_m = 2.5
    # 在适配器内规划返航等航段时，需要拿到当前场地围栏与限高。
    uses_task_flight_limits = False

    @classmethod
    async def discover(cls, *, timeout_sec: float = 2.5) -> list[DiscoveredDrone]:
        """发现可接入端点。未提供发现功能的适配器返回空列表。"""
        return []

    def manual_control_block_reason(self) -> str | None:
        """返回当前无法接受非零杆量的原因，供平台在取消在途指令前检查。"""
        return None

    async def set_manual_control(
        self, forward_mps: float, right_mps: float, up_mps: float, yaw_rate_rps: float,
    ) -> bool:
        """发送机体水平系期望速度。未开放遥控的适配器返回 False。"""
        return False

    @abstractmethod
    def get_config_model(self) -> type[BaseModel]: ...

    @abstractmethod
    async def connect(self, config: BaseModel, frame: FrameConfig) -> None: ...

    def state_in_frame(self, frame: FrameConfig) -> DroneState | None:
        """为不同场地坐标系的预检提供遥测快照。"""
        return None

    async def operating_limits(self, frame: FrameConfig) -> FrameConfig | None:
        """返回执行端在任务 ENU 中声明的围栏与高度范围。"""
        return None

    async def fetch_camera_frame(self, kind: Literal["rgb", "depth"]) -> tuple[bytes, str] | None:
        return None

    async def fetch_camera_info(self) -> dict[str, Any] | None:
        return None

    async def fetch_world_map(self) -> dict[str, Any] | None:
        return None

    async def update_frame(self, frame: FrameConfig) -> DroneState | None:
        return None

    def bind_payload_handler(self, handler: PayloadCallback) -> None:
        """有载荷数据的适配器可将数据包送入任务监控器。"""

    @abstractmethod
    async def disconnect(self) -> None: ...

    @abstractmethod
    def get_capabilities(self) -> tuple[list[str], list[str]]:
        """返回原生技能、挂载载荷。原生技能必须包含全部 L0 原语。"""

    @abstractmethod
    async def execute_skill(
        self, cmd_id: str, skill_name: str, params: dict[str, Any], progress_cb: ProgressCallback
    ) -> dict[str, Any]:
        """执行至终态。同一 cmd_id 重复下发须幂等。"""

    @abstractmethod
    async def cancel_skill(self, cmd_id: str, timeout_sec: float = 3.0) -> bool:
        """确认刹停且进入 HOVERING 或 IDLE 后才返回 True。"""

    @abstractmethod
    async def emergency_stop(self, mode: Literal["HOVER", "RTL"] = "HOVER") -> None: ...

    @abstractmethod
    def get_latest_state(self) -> DroneState: ...
