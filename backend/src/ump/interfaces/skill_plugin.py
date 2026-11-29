from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel

from ump.core.models import DroneState, KBDelta, PartialProgress


class SkillPlugin(ABC):
    skill_name: str

    @abstractmethod
    def get_param_model(self) -> type[BaseModel]: ...

    def can_native_execute(self, drone_caps: list[str]) -> bool:
        return self.skill_name in drone_caps

    @abstractmethod
    def compile_fallback(
        self,
        params: dict[str, Any],
        drone_state: DroneState,
        resume_from: PartialProgress | None = None,
    ) -> list[dict[str, Any]]:
        """展开为 L0 微步，按 resume_from 跳过已完成的航段。"""

    def build_progress_delta(
        self,
        item_id: str | None,
        completed_steps: int,
        total_steps: int,
        completed_sub_cmds: list[dict[str, Any]],
    ) -> KBDelta | None:
        return None
