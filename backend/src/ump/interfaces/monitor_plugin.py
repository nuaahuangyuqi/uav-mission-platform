from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel

from ump.core.models import KBDelta, SystemEvent, WorldKB


class MonitorPlugin(ABC):
    @abstractmethod
    def get_config_model(self) -> type[BaseModel]: ...

    def default_payload_config(self, payloads: frozenset[str]) -> BaseModel | None:
        """按任务机群的载荷提供可自动启用的配置。"""
        return None

    @abstractmethod
    async def on_world_tick(
        self, kb: WorldKB, config: BaseModel
    ) -> tuple[KBDelta | None, list[SystemEvent]]: ...

    async def on_payload_packet(
        self, drone_id: str, packet: dict[str, Any], kb: WorldKB, config: BaseModel
    ) -> tuple[KBDelta | None, list[SystemEvent]]:
        return None, []
