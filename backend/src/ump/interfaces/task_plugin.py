from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Any, ClassVar

from pydantic import BaseModel

from ump.core.models import FrameConfig, MissionIR, SpatialTaskItem, WorldKB


class TaskPlugin(ABC):
    goal_triggers_replan: ClassVar[bool] = False

    @abstractmethod
    def get_config_model(self) -> type[BaseModel]: ...

    @abstractmethod
    def compile_mission(
        self, config: BaseModel, frame: FrameConfig, drone_ids: list[str]
    ) -> MissionIR: ...

    def compile_task(
        self, config: BaseModel, frame: FrameConfig, drone_ids: list[str],
        items: Sequence[SpatialTaskItem] = (),
    ) -> MissionIR:
        mission = self.compile_mission(config, frame, drone_ids)
        if items:
            return mission.model_copy(update={"items": [item.model_copy(deep=True) for item in items]})
        return mission

    @abstractmethod
    def evaluate_goal(self, mission: MissionIR, kb: WorldKB) -> tuple[bool, float, dict[str, Any]]: ...
